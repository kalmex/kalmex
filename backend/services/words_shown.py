"""The one question every place asks before it shows, or gives to the AI, words that came from a message: may they still
stand here for this person?

    shown(client, ws, [(message id, text), ...]) -> the same texts in the same order: None when the message's chat is in the
    trash or not theirs to read, else without the words of what was forgotten since. A text with no message stays.

The answer is the database's (kalmex_words_shown), asked with the caller's own client. The chat itself does not ask: a
forgotten fact can be restored, and until then the person still reads what they wrote where they wrote it."""
from __future__ import annotations

AT_ONCE = 1000


def shown(client, workspace_id, items) -> list:
    items = [(str(request or ''), None if text is None else str(text)) for request, text in items]
    ask = [n for n, (request, text) in enumerate(items) if request and text]
    out = [text for _, text in items]
    for start in range(0, len(ask), AT_ONCE):
        part = ask[start:start + AT_ONCE]
        got = client.rpc('kalmex_words_shown', {'p_user': str(workspace_id), 'p_items': [
            {'request': items[n][0], 'text': items[n][1]} for n in part]}).execute().data
        if not isinstance(got, list) or len(got) != len(part):
            raise RuntimeError('What may be shown could not be read')
        for n, text in zip(part, got):
            out[n] = text
    return out


def shown_in(client, workspace_id, request, value):
    """The same for every string of plain data that belongs to one message."""
    texts: list = []

    def walk(v, take):
        if isinstance(v, str):
            return take(v)
        if isinstance(v, dict):
            return {k: walk(x, take) for k, x in v.items()}
        return [walk(x, take) for x in v] if isinstance(v, list) else v
    walk(value, texts.append)
    got = iter(shown(client, workspace_id, [(request, t) for t in texts]))
    return walk(value, lambda _: next(got) or '')
