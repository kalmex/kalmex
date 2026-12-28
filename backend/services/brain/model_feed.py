"""Model-only visibility derives from the completed forgets in the database."""


def visible_ids(client, workspace_id, kind, ids) -> set[str]:
    candidates = sorted({str(i) for i in ids if i})
    if not candidates:
        return set()
    data = client.rpc('kalmex_model_visible_ids', {
        'p_user': str(workspace_id), 'p_kind': kind, 'p_ids': candidates,
    }).execute().data
    if not isinstance(data, list):
        raise RuntimeError('Model visibility was unavailable')
    return set(data)


def chat_rows(client, workspace_id, chat_id, limit=None, *, after_seq=0, before_seq=None) -> list[dict]:
    """Read model-visible exchanges oldest first. An explicit limit selects only the newest exchanges."""
    cursor = int(after_seq) if limit is None else None
    size = 200 if limit is None else int(limit)
    rows, gap, marks = [], 0, []
    if size <= 0:
        return rows
    while True:
        page = client.rpc('kalmex_chat_rows_for_model', {
            'p_user': str(workspace_id), 'p_chat': str(chat_id), 'p_limit': size,
            'p_after_seq': cursor, 'p_before_seq': before_seq,
        }).execute().data
        if not isinstance(page, dict) or not isinstance(page.get('rows'), list):
            raise RuntimeError('Model history was unavailable')
        marks.extend(page.get('forgotten_marks') or [])
        visible = page['rows']
        for row in visible:
            before = [m for m in marks if m['seq'] < row['seq']]
            if before:
                row['forgotten_marks'] = before
                marks = marks[len(before):]
        if visible:
            if gap:
                visible[0] = {**visible[0], 'hidden_before': gap + int(visible[0].get('hidden_before') or 0)}
            rows.extend(visible)
            gap = 0
        gap += int(page.get('hidden_after') or 0)
        next_after = page.get('next_after')
        if next_after is None:
            if marks and rows:
                rows[-1].setdefault('forgotten_marks', []).extend(marks)
            return rows
        if cursor is None or int(next_after) <= cursor:
            raise RuntimeError('Model history cursor did not advance')
        cursor = int(next_after)
