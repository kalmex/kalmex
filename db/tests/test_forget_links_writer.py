"""Fact links and forgetting through real chat routes and a scripted model."""
from db.tests.chat_record_helpers import db
from db.tests.test_mind_db import chat, decide, say, state, world as world


def _row(w, fid, rid):
    with db(w) as conn:
        return conn.execute("""select a.text, q.routing, exists (
            select 1 from kalmex_private.fact_trail t where t.user_id=q.user_id and t.reader_id=q.id
              and t.fact_id=%s) as linked, kalmex_private.model_request_hidden(q.user_id, q.id) as hidden
            from public.kalmex_requests q
            join public.kalmex_request_answers a on a.request_id=q.id where q.id=%s""", (fid, rid)).fetchone()


def test_an_answer_that_says_a_fact_goes_with_it_and_one_that_does_not_stays(world):
    """The AI has every saved fact in front of it in every answer. Only an answer that says one belongs to it: linking all
    of them would take the whole chat away from the AI each time one fact is forgotten."""
    w = world
    secret = 'lilaccrane'
    cid = chat(w)
    fact = {'about': 'Gate word', 'value': secret, 'kind': 'business', 'quote': f'The gate word is {secret}'}
    saved = say(w, cid, fact['quote'], [('remember', fact)], 'Saved.')
    note = next(n for n in state(w, cid)['requests'][saved]['answer']['notes'] if n['key'] == 'fact.saved')
    fid = note['facts'][0]['id']
    rid = say(w, chat(w), 'What should we do today?', 'I have nothing more on that.')
    assert secret in str(w['ai'].asked[-1].system)
    history = chat(w)
    said = say(w, history, 'Which word opens the gate?', f'It is {secret}.')
    silent, told = _row(w, fid, rid), _row(w, fid, said)
    assert not silent['linked'] and secret not in silent['text']
    assert told['linked'] and secret in told['text'] and 'model_sources' not in told['routing']
    ref = fid.replace('-', '')[:8]
    say(w, cid, 'Forget the gate word', [('forget', {'ids': [ref]})], 'Please confirm.')
    card = next(a for a in state(w, cid)['actions'].values() if a['tool'] == 'forget')
    assert decide(w, card['action_id'], 'approve').json()['state'] == 'done'
    silent, told = _row(w, fid, rid), _row(w, fid, said)
    # Forget is reversible. Keep the stored answer but exclude it from the model's history.
    assert told['hidden'] and secret in told['text']
    assert not silent['hidden'] and silent['text'] == 'I have nothing more on that.'
    say(w, history, 'What is the gate word?', 'I do not know.')
    assert secret not in str(w['ai'].asked[-1].system)
    assert secret not in str(w['ai'].asked[-1].messages)
