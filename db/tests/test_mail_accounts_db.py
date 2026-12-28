"""Which account a mail leaves through (services/mind/mail.ACCOUNTS): the opening for a host where two accounts can have one address. The
real loop, card, database and routes; Google is a stand-in, the AI a script."""
import pytest

from db.tests import connections_helpers as google_side
from db.tests.test_mind_db import a_new_minute as a_new_minute, chat, decide, make_world, say, sql, state  # noqa: PLC0414

BOX, TO = 'opening@example.test', 'dana@y.example'


@pytest.fixture(scope='module')
def world(app_stack, request):
    from services.mind import mail
    real = mail.execute, mail.ended
    w = make_world(app_stack, request)
    mail.execute, mail.ended = real                       # this time the whole way, to the connection
    google = google_side.standin(app_stack)
    request.addfinalizer(lambda: google_side.stop(google))
    google_side.enable(app_stack, w['ws'])
    google_side.account(google, BOX)
    done, _ = google_side.connect(app_stack, w['owner'], w['ws'], google, '', ['mail', 'drafts'], BOX)
    assert done.status_code == 200, done.text
    return {**w, 'google': google, 'account': done.json()['connection']['id']}


class Host:
    """What a host sets: each question it is asked, and its answer to the last one."""

    def __init__(self, same=True):
        self.asked, self.answer = [], same

    async def card(self, ctx, names):
        self.asked.append(('card', ctx.workspace_id, list(names)))
        return {name: 'the first account' for name in names}

    def line(self, kept, name):
        self.asked.append(('line', kept, name))
        return kept[name]

    def same(self, ctx, kept, name, row):
        self.asked.append(('same', kept, name, str(row['id'])))
        return self.answer


def gone(w):
    return len(w['google'].admin('GET', 'sent', params={'email': BOX})['sent'])


def ask(w, cid, tool='send_draft'):
    """-> (the card's id, its row's payload, its fields)."""
    rid = say(w, cid, f'Write to {TO}', [(tool, {'to': [TO], 'subject': 'Offer', 'text': 'Here it is.'})], 'On the card.')
    (aid, payload), = sql(w, "select id, payload from kalmex_chat_approvals where turn_id=%s and status='pending'", rid)
    return str(aid), payload, state(w, cid)['actions'][str(aid)]['fields']


@pytest.fixture
def handed(monkeypatch):
    """What the connection is given beside the mail itself."""
    from services.connectors import gmail
    given, real = [], gmail.send_mail

    async def send_mail(ctx, content, key, **more):
        given.append(sorted(more))
        return await real(ctx, content, key, **more)
    monkeypatch.setattr(gmail, 'send_mail', send_mail)
    return given


@pytest.mark.parametrize('tool', ['send_draft', 'save_draft'])
def test_unset_nothing_is_asked_and_nothing_changes(world, handed, tool):
    from services.mind import mail
    assert getattr(mail, 'ACCOUNTS', None) is None        # this test passed before there was an opening, word for word
    w, before = world, gone(world)
    aid, payload, fields = ask(w, chat(w), tool)
    assert payload['shown'] == {} and payload['choices'] == {'from': [BOX]} and payload['content']['mailbox'] == BOX
    assert [(f['key'], f['value'], f['choices']) for f in fields] == [
        ('from', BOX, [BOX]), ('to', TO, None), ('subject', 'Offer', None), ('text', 'Here it is.', None)]
    assert decide(w, aid, 'approve').json()['state'] == 'done'
    assert handed == [['files', 'reply', 'save', 'saved']] and gone(w) == before + (tool == 'send_draft')


@pytest.mark.parametrize('tool, said', [('send_draft', 'sent'), ('save_draft', 'saved')])
def test_set_it_is_asked_at_the_card_at_the_field_and_when_the_mail_would_leave(world, handed, monkeypatch, tool, said):
    from services.mind import mail
    w, host, before = world, Host(same=False), gone(world)
    monkeypatch.setattr(mail, 'ACCOUNTS', host)
    aid, payload, fields = ask(w, chat(w), tool)
    kept = {BOX: 'the first account'}
    assert host.asked[0] == ('card', w['ws'], [BOX]) and payload['shown'] == {'mailbox': kept}
    assert [f['key'] for f in fields] == ['from', 'through', 'to', 'subject', 'text']
    assert (fields[1]['label'], fields[1]['value'], fields[1]['choices']) == ('Through', 'the first account', None)
    assert ('line', kept, BOX) in host.asked
    # another account by now: nothing leaves, and the card says so
    got = decide(w, aid, 'approve').json()
    assert got['state'] == 'failed' and f'not the one connected now, so nothing was {said}' in got['result']['text'] and gone(w) == before
    assert [a for a in host.asked if a[0] == 'same'] == [('same', kept, BOX, w['account'])]
    # the same one: it is carried out, once
    host.answer = True
    assert decide(w, aid, 'approve').json()['state'] == 'done' and gone(w) == before + (tool == 'send_draft')
    assert len([a for a in host.asked if a[0] == 'same']) == 2 and handed[-1] == ['approved', 'files', 'reply', 'save', 'saved']
