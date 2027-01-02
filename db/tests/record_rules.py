"""Whether what was stored keeps "one request, one answer": read-only queries over the rows of the requests, and the rules
over those rows, so each rule is tested on rows, green and red (test_record_rules.py). Not a test file.

    answers per request    at most one row of kalmex_request_answers per request (the key proves it)
    answered, no answer    requests answered without an answer row
    receipts hold answers  receipts of a request whose detail holds answer text (nothing but the answer place may)
    outputs per request    outputs of a request against the documents its receipts made
    the mirror             for every request, turn.reply equals the answer; a request that failed before any word shows
                           its plain failure words, status failed
    one streamed answer    at most one answer.committed event per request (the stream never shows a second)
    events in order        the events of a chat have seq 1, 2, 3 ... with no gap (resume never misses one)

Each rule returns {name, held, offenders}.
"""
from __future__ import annotations

DOC_ACTION = 'Created a document'


def _norm(text) -> str:
    return ' '.join(str(text or '').split())


def _rule(name: str, offenders: list) -> dict:
    return {'name': name, 'held': not offenders, 'offenders': offenders}


def rules(requests, answers, receipts, outputs, turns, events=()) -> list[dict]:
    """requests: (id, state); answers: (request_id, text); receipts: (id, kind, request_id, holds_answer, action);
    outputs: (id, request_id); turns: (id, reply, status); events: (conversation_id, seq, type, request_id).
    -> the rules."""
    count: dict[str, int] = {}
    text: dict[str, str] = {}
    for a in answers:
        count[str(a[0])] = count.get(str(a[0]), 0) + 1
        text.setdefault(str(a[0]), a[1])
    made: dict[str, int] = {}
    for r in receipts:
        if r[2] is not None and str(r[4] or '').startswith(DOC_ACTION):
            made[str(r[2])] = made.get(str(r[2]), 0) + 1
    outs: dict[str, int] = {}
    for o in outputs:
        outs[str(o[1])] = outs.get(str(o[1]), 0) + 1
    reply = {str(t[0]): (t[1], t[2]) for t in turns}
    streamed: dict[str, int] = {}
    seqs: dict[str, list[int]] = {}
    for e in events:
        seqs.setdefault(str(e[0]), []).append(int(e[1]))
        if e[2] == 'answer.committed' and e[3] is not None:
            streamed[str(e[3])] = streamed.get(str(e[3]), 0) + 1

    def mirror_holds(q) -> bool:
        got, status = reply.get(str(q[0]), (None, None))
        answer = text.get(str(q[0]))
        if answer is not None:
            return got == answer
        return q[1] == 'failed' and status == 'failed' and bool(_norm(got))

    def gaps(conversation: str) -> bool:
        ordered = sorted(seqs[conversation])
        return ordered != list(range(1, len(ordered) + 1))

    return [
        _rule('record: at most one answer row per request',
              [{'request': k, 'answers': n} for k, n in count.items() if n > 1]),
        _rule('record: no request answered without an answer row',
              [{'request': str(q[0]), 'state': q[1]} for q in requests
               if q[1] == 'answered' and str(q[0]) not in count]),
        _rule('record: no receipt of a request holds answer text',
              [{'receipt': str(r[0]), 'kind': r[1]} for r in receipts if r[2] is not None and r[3]]),
        _rule('record: outputs of a request equal the documents its receipts made',
              [{'request': str(q[0]), 'outputs': outs.get(str(q[0]), 0), 'documents': made.get(str(q[0]), 0)}
               for q in requests if outs.get(str(q[0]), 0) != made.get(str(q[0]), 0)]),
        _rule('record: the turn mirrors the request (reply = answer)',
              [{'request': str(q[0]), 'turn_status': reply.get(str(q[0]), (None, None))[1]} for q in requests
               if q[1] != 'received' and not mirror_holds(q)]),
        _rule('record: at most one streamed answer per request',
              [{'request': k, 'answer_events': n} for k, n in streamed.items() if n > 1]),
        _rule('record: the events of a chat have no gap in seq',
              [{'chat': k, 'events': len(v), 'newest': max(v)} for k, v in seqs.items() if gaps(k)]),
    ]


def read(c, ws: str | None) -> list[dict]:
    w, args = ('where user_id = %s', (ws,)) if ws else ('', ())
    rows = lambda sql: c.execute(sql.format(w=w), args).fetchall()           # noqa: E731
    return rules(
        rows('select id, state from public.kalmex_requests {w}'),
        rows('select request_id, text from public.kalmex_request_answers {w}'),
        rows("select id, kind, request_id, detail ? 'answer', action from public.kalmex_agent_receipts {w}"),
        rows('select id, request_id from public.kalmex_request_outputs {w}'),
        rows('select t.id, t.reply, t.status from public.kalmex_chat_turns t where t.id in '
             '(select id from public.kalmex_requests {w})'),
        rows('select conversation_id, seq, type, request_id from public.kalmex_request_events {w}'))
