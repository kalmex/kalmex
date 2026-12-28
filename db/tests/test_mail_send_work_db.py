import pytest

RUTH = 'ruth@example.com'


@pytest.mark.parametrize('subject', ['Tuesday', 'Tuesday and the report'])
def test_a_send_asked_for_in_the_chat_reaches_its_card(app_stack, request, subject, monkeypatch):
    from db.tests.test_mind_db import MAIL, chat, decide, make_world, say, state
    w = make_world(app_stack, request)
    cid = chat(w)
    from services.mind import mail

    async def choices(ctx, body, drafting=False):
        return [MAIL['from']]

    monkeypatch.setattr(mail, '_choices', choices)
    content = {**MAIL, 'to': RUTH, 'subject': subject, 'text': 'We come on Tuesday.'}
    rid = say(w, cid, f'Send an e-mail to {RUTH} about {subject}', [('send_draft', {**content, 'to': [RUTH]})], 'On the card.')
    cards = state(w, cid)['actions']
    aid, = cards
    assert cards[aid]['request_id'] == rid and cards[aid]['state'] == 'waiting' and not w['mail'].runs
    for _ in range(2):
        assert decide(w, aid, 'approve').json()['state'] == 'done'
    assert w['mail'].runs == {aid: 1}
    assert all(w['mail'].sent[aid][k] == v for k, v in content.items())


def test_a_send_after_reading_a_mail_requires_its_own_approval(app_stack, request):
    from db.tests.test_mind_db import MAIL, ask, chat, decide, make_world, say
    w = make_world(app_stack, request)
    cid = chat(w)
    rid = say(w, cid, 'Write to Ruth that we come on Tuesday and send it')
    aid = ask(w, cid, rid, 'send_draft', {**MAIL, 'to': RUTH}, outside=[('inbox', 'Come on Tuesday')])['action_id']
    assert not w['mail'].runs
    assert decide(w, aid, 'reject').json()['state'] == 'rejected'
    assert decide(w, aid, 'approve').json()['state'] == 'rejected'
    assert not w['mail'].runs
