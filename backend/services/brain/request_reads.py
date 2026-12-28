"""What a request read, in its one home (kalmex_request_reads): a record names it and never carries it.

    part 'answer'   what an answer was made from: the notes that hold what was read, and the links it may open again.
                    The answer's row and its event hold a stub in the place of each such note (`whole`).

The home is read with the caller's own client, so its row rules decide: another business, a colleague who may not open
it, a chat in the trash and a forgotten message give nothing. A record written before the home existed holds its content
inline and is read as it is.
"""
from __future__ import annotations


TABLE = 'kalmex_request_reads'
ANSWER = 'answer'
APART = 'apart'                 # the key of a stub: the note itself is in the home
AT_ONCE = 100                   # requests named in one read

def of(client, workspace_id: str, request_ids, part: str, field: str) -> dict:
    """{request id: `field` of what it read}, for the requests whose home the caller may read."""
    ids, out = sorted({str(i) for i in request_ids if i}), {}
    for start in range(0, len(ids), AT_ONCE):
        rows = (client.table(TABLE).select(f'request_id,held:content->{field}').eq('user_id', str(workspace_id))
                .eq('part', part).in_('request_id', ids[start:start + AT_ONCE]).execute().data or [])
        out.update({str(r['request_id']): r['held'] for r in rows if r.get('held')})
    return out


def _stub(note) -> bool:
    return isinstance(note, dict) and APART in note


def whole(notes, apart) -> list:
    """The notes of an answer as they were written; a stub whose note is gone is left out."""
    held = {int(x['at']): x['note'] for x in apart or () if isinstance(x, dict) and 'at' in x}
    return [held.get(i, n) for i, n in enumerate(notes or ()) if i in held or not _stub(n)]


def answers(client, workspace_id: str, rows: list[dict], key: str = 'request_id') -> list[dict]:
    """Stored answers with their notes as they were written (one read of the home when any holds a stub)."""
    need = [r[key] for r in rows if any(_stub(n) for n in r.get('notes') or ())]
    held = of(client, workspace_id, need, ANSWER, 'notes') if need else {}
    return [{**r, 'notes': whole(r['notes'], held.get(str(r[key])))} if r.get(key) in need else r for r in rows]


def events(client, workspace_id: str, batch: list[dict]) -> list[dict]:
    """The chat's events with what they left to its own row: an answer's notes and its long parts."""
    notes, parts = set(), {}
    for e in batch:
        d = e['data']
        if e['type'] == 'answer.committed':
            if any(_stub(n) for n in d.get('notes') or ()):
                notes.add(e['request_id'])
            if d.get('in_row'):
                parts[e['request_id']] = d['in_row']
    ws, rows = str(workspace_id), {}
    if parts:
        rows = {str(r['request_id']): r for r in client.table('kalmex_request_answers')
                .select('request_id,text,form,cannot,control').eq('user_id', ws).in_('request_id', sorted(parts))
                .execute().data or []}
    held = of(client, ws, notes, ANSWER, 'notes') if notes else {}
    out = []
    for e in batch:
        d = e['data']
        if e['type'] == 'answer.committed' and (e['request_id'] in notes or e['request_id'] in parts):
            row = rows.get(str(e['request_id'])) or {}
            d = {**d, **{k: row[k] for k in d.get('in_row') or () if k in row},
                 'notes': whole(d.get('notes'), held.get(str(e['request_id'])))}
            d.pop('in_row', None)
        out.append({**e, 'data': d})
    return out
