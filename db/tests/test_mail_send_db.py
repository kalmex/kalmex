"""S18.333 MAIL-SEND at the Gmail door: an approved e-mail is really sent, once, through the real connection store and
the local Google stand-in (never Google). The engine's card, claim and receipt are tested in test_mail_send_work_db.py.

  S1  one send in the thread of the mail it answers, every header, the mark X-Kalmex-Action, the exact text
  S2  a new mail: several recipients, a copy, letters outside ASCII, an own address; header injection is refused
  S3  the draft of this very mail is sent as the draft (no copy stays); an edited draft is never sent
  S4  what Google answers: 4xx not sent, 429 not sent and may be asked again, 5xx or no answer not known, found in Sent
  S5  not connected, no send right, not the owner, a name instead of an address, another mailbox: not sent, the reason
  S6  no test can reach the real Google
"""
import asyncio
import base64
import re
from email import policy
from email.parser import BytesParser

import httpx
import pytest

from db.tests import test_connections as support
from db.tests.test_connections import closed_network, google  # noqa: F401
from db.tests.test_gmail_calendar import _drafts, mailbox, owner
from tools.oauth_standin.google_apis import unb64

pytestmark = pytest.mark.isolation


def sent(g, email) -> list:
    return g.admin('GET', f'sent?email={email}')['sent']


def raws(g, email) -> list:
    return g.admin('GET', f'sent?email={email}')['raw']


def fault(g, email, mode, **more):
    g.admin('POST', 'send-fault', json={'email': email, 'mode': mode, **more})


def parsed(raw: str):
    return BytesParser(policy=policy.default).parsebytes(unb64(raw))


def world(app_stack, google, services=('mail', 'drafts'), name='Mail send'):
    s, g = app_stack, google
    person, ws = support.new_business(s, g, name)
    email = f'{name.lower().replace(" ", "-")}@example.test'
    cid, mail = mailbox(s, g, person, ws, email, 'Business mail', list(services), prefix='second')
    return s, g, person, ws, cid, email


def content_of(prep: dict, text: str, **more) -> dict:
    out = {'from': prep['from'], 'to': ', '.join(prep['to'])}
    if prep['cc']:
        out['cc'] = ', '.join(prep['cc'])
    out['subject'] = prep['subject']
    out['text'] = text
    if prep['reply_to']:
        out['reply_to'] = prep['reply_to']
    return {**out, **more}


def prepare(ctx, **args):
    from services.connectors import gmail
    return asyncio.run(gmail.prepare_mail(ctx, {'to': [], 'cc': [], 'subject': '', 'reply_to': '', **args}))


def act(ctx, content, key):
    from services.agent.connectors import LIVE
    return asyncio.run(LIVE.act('send_email', content, key, ctx))


def test_s1_a_reply_goes_once_in_its_thread_with_every_header_and_the_exact_text(app_stack, google):
    from services.agent.connectors import LIVE
    s, g, person, ws, cid, email = world(app_stack, google)
    with owner(person, ws) as ctx:
        prep = prepare(ctx, reply_to=f'{cid}:second0')
        assert prep['from'] == email and prep['to'] == ['second@example.test']
        assert prep['subject'] == 'Re: second topic 0' and prep['trusted'] == ['second@example.test']
        text = 'Thank you for the note.\nSee you on Monday at 10:00.\n\nDaniel'
        content = content_of(prep, text)
        done = act(ctx, content, 'key-1')
        assert done.outcome == 'sent' and done.answer['sent'] is True
        assert done.answer['to'] == 'second@example.test' and done.answer['mailbox'] == email
        assert done.answer['thread_id'] == f'{cid}:second0' and done.answer['internal_ms'].isdigit()
        mails = sent(g, email)
        assert len(mails) == 1 and len(raws(g, email)) == 1
        msg = parsed(raws(g, email)[0])
        assert msg['To'] == 'second@example.test' and msg['Subject'] == 'Re: second topic 0'
        assert msg['From'] == email
        assert msg['In-Reply-To'] == '<second0@standin.example>' and msg['References'] == '<second0@standin.example>'
        assert msg['X-Kalmex-Action'] == 'key-1'
        assert msg.get_content().replace('\r\n', '\n') == text + '\n'
        assert mails[0]['thread'] == 'second0'
        # the earlier engine's claim is looked up in Sent by the mark, never sent again
        found = asyncio.run(LIVE.lookup('send_email', 'key-1', ctx))
        assert found is not None and found.outcome == 'sent' and found.answer['found_in_sent'] is True
        assert asyncio.run(LIVE.lookup('send_email', 'key-other', ctx)) is None
        from dataclasses import replace
        foreign = replace(ctx, person_id=s.sign_up().user_id)
        assert asyncio.run(LIVE.lookup('send_email', 'key-1', foreign)) is None
    assert len(sent(g, email)) == 1


def test_s2_a_new_mail_with_several_recipients_a_copy_other_letters_and_header_injection(app_stack, google):
    from services.agent.connectors import ToolFailed
    s, g, person, ws, cid, email = world(app_stack, google, name='Mail new')
    with owner(person, ws) as ctx:
        prep = prepare(ctx, to=['Dana@Example.com', 'dana@example.com', email, 'lev@example.org'],
                       cc=['accounts@example.net'], subject='Quote for the cabinet door')
        assert prep['to'] == ['dana@example.com', email, 'lev@example.org'], 'one address once; an own address stays'
        assert prep['cc'] == ['accounts@example.net'] and prep['reply_to'] == '' and prep['from'] == email
        text = 'Shalom Dana, the door costs 120 USD.\nשלום, תודה רבה. Café crème.'
        done = act(ctx, content_of(prep, text), 'key-new')
        assert done.outcome == 'sent' and done.answer['thread_id'], 'Gmail puts a new mail in a thread of its own'
        msg = parsed(raws(g, email)[0])
        assert [a.addr_spec for a in msg['To'].addresses] == ['dana@example.com', email, 'lev@example.org']
        assert [a.addr_spec for a in msg['Cc'].addresses] == ['accounts@example.net']
        assert msg.get('In-Reply-To') is None
        assert msg.get_content().replace('\r\n', '\n') == text + '\n'
        # letters outside ASCII in the subject
        other = prepare(ctx, to=['dana@example.com'], subject='הצעת מחיר - Café')
        act(ctx, content_of(other, 'Hello'), 'key-heb')
        assert str(parsed(raws(g, email)[1])['Subject']) == 'הצעת מחיר - Café'
        before = len(raws(g, email))
        # header injection: a line break or a control character in an address, a subject or a name goes nowhere
        for bad in ({'to': ['dana@example.com\nBcc: evil@example.org']}, {'to': ['dana@example.com\r\nX: y']},
                    {'to': ['dana@example.com'], 'subject': 'Hello\nBcc: evil@example.org'},
                    {'to': ['dana@example.com'], 'cc': ['a@example.com b@example.com']},
                    {'to': ['dana@example.com'], 'subject': 'bell\x07'}):
            with pytest.raises(ToolFailed):
                prepare(ctx, **{'subject': 'ok', **bad})
        # and a card whose content was changed to hold one is refused again at the send itself
        tampered = content_of(prep, 'Hello', subject='Quote\nBcc: evil@example.org')
        with pytest.raises(ToolFailed):
            act(ctx, tampered, 'key-bad')
        tampered = content_of(prep, 'Hello', to='dana@example.com, evil@example.org\nBcc: x@example.org')
        with pytest.raises(ToolFailed):
            act(ctx, tampered, 'key-bad2')
        # a name is never a recipient, and a new mail needs a subject and an address
        for bad in ({'to': ['Dana']}, {'to': ['dana at example']},
                    {'to': [], 'subject': 'x'}, {'to': ['dana@example.com'], 'subject': ''}):
            with pytest.raises(ToolFailed):
                prepare(ctx, **bad)
        assert len(raws(g, email)) == before


def test_s3_the_draft_of_this_mail_is_sent_as_the_draft_and_an_edited_draft_is_never_sent(app_stack, google):
    from services.agent.connectors import LIVE, ToolFailed
    s, g, person, ws, cid, email = world(app_stack, google, name='Mail draft')
    reply = f'{cid}:second0'
    text = 'Thank you, we will come on Monday.'
    with owner(person, ws) as ctx:
        asyncio.run(LIVE.save_draft({'reply_to': reply, 'text': text}, ctx))
        assert len(_drafts(g, email)) == 1
        prep = prepare(ctx, reply_to=reply)
        done = act(ctx, content_of(prep, text), 'key-draft')
        assert done.outcome == 'sent'
        assert _drafts(g, email) == [], 'sent as the draft: no copy stays behind'
        calls = g.admin('GET', f'calls?grant_type=send&email={email}')['calls']
        assert [c['endpoint'] for c in calls] == ['drafts']
        assert parsed(raws(g, email)[0])['X-Kalmex-Action'] == 'key-draft'
        # Kalmex's own older draft that nobody changed, and a different approved text: the approved text is sent
        asyncio.run(LIVE.save_draft({'reply_to': reply, 'text': 'An older text.'}, ctx))
        done = act(ctx, content_of(prep, 'A new approved text.'), 'key-new-text')
        assert done.outcome == 'sent'
        assert parsed(raws(g, email)[1]).get_content().strip() == 'A new approved text.'
        assert len(_drafts(g, email)) == 1, 'the older draft is not touched'
        # the draft was changed in Gmail after the card was made: nothing is sent, and it says why
        draft = _drafts(g, email)[0]
        g.admin('POST', 'draft-edit', json={'email': email, 'id': draft['draftId'], 'text': 'Edited by a person.'})
        before = len(raws(g, email))
        with pytest.raises(ToolFailed, match='changed after the card'):
            act(ctx, content_of(prep, 'A third text.'), 'key-edited')
        assert len(raws(g, email)) == before
        assert len(_drafts(g, email)) == 1


def test_s4_what_google_answers_is_what_is_told(app_stack, google, monkeypatch):
    from services.agent.connectors import LIVE, ToolFailed
    from services.connectors import gmail
    s, g, person, ws, cid, email = world(app_stack, google, name='Mail answers')
    with owner(person, ws) as ctx:
        prep = prepare(ctx, reply_to=f'{cid}:second0')
        content = content_of(prep, 'Hello.')
        # A general Google client would refresh and issue the same POST again.
        fault(g, email, 'refuse', status=401, count=1)
        with pytest.raises(ToolFailed):
            act(ctx, content, 'k401')
        assert len(g.admin('GET', f'calls?grant_type=send&email={email}')['calls']) == 1
        # 4xx: not sent, failed
        fault(g, email, 'refuse', status=400, count=1)
        with pytest.raises(ToolFailed, match='nothing was sent'):
            act(ctx, content, 'k400')
        # 429: not sent, and it may be asked again
        fault(g, email, 'refuse', status=429, count=1)
        with pytest.raises(ToolFailed, match='asked again'):
            act(ctx, content, 'k429')
        assert sent(g, email) == []
        # 5xx and Gmail did not keep it: not known, and Sent was searched and holds nothing
        fault(g, email, 'error_before', count=1)
        with pytest.raises(gmail.NoAnswer, match='not found in Sent'):
            act(ctx, content, 'k503')
        assert sent(g, email) == []
        # 5xx but Gmail did send it (the answer was lost): found in Sent by its mark, told as sent, once
        fault(g, email, 'error_after', count=1)
        done = act(ctx, content, 'k503-after')
        assert done.outcome == 'sent' and done.answer['found_in_sent'] is True and done.answer['to'] == prep['to'][0]
        assert len(sent(g, email)) == 1
        # the line dropped after Gmail kept it, and before it kept it
        real = gmail._deliver
        lines = {'n': 0}

        async def lost_after(box, client, raw, thread, draft_id):
            lines['n'] += 1
            await real(box, client, raw, thread, draft_id)
            raise httpx.ReadTimeout('no answer')

        async def lost_before(box, client, raw, thread, draft_id):
            lines['n'] += 1
            raise httpx.ConnectError('no line')
        monkeypatch.setattr(gmail, '_deliver', lost_after)
        assert act(ctx, content, 'k-lost-after').answer['found_in_sent'] is True
        assert len(sent(g, email)) == 2
        monkeypatch.setattr(gmail, '_deliver', lost_before)
        with pytest.raises(gmail.NoAnswer):
            act(ctx, content, 'k-lost-before')
        assert len(sent(g, email)) == 2 and lines['n'] == 2, 'asked once each: nothing sends again by itself'


def test_s5_not_connected_no_send_right_not_the_owner_and_another_mailbox(app_stack, google):
    from services.agent.connectors import LIVE, ToolFailed
    from services.connectors.base import NotConnected
    s, g = app_stack, google
    person, ws = support.new_business(s, g, 'Mail rights')
    with owner(person, ws) as ctx:
        with pytest.raises(NotConnected):
            prepare(ctx, to=['dana@example.com'], subject='x')
    mailbox(s, g, person, ws, 'rights-read@example.test', 'Read only', ['mail'], prefix='ro')
    with owner(person, ws) as ctx:
        with pytest.raises(NotConnected):
            prepare(ctx, to=['dana@example.com'], subject='x')
        with pytest.raises(ToolFailed, match='Connect Gmail'):
            asyncio.run(LIVE.act('send_email', {'from': 'x@example.test', 'to': 'dana@example.com', 'subject': 's',
                                                'text': 't'}, 'k', ctx))
    assert sent(g, 'rights-read@example.test') == []
    # the mailbox connected now is not the one the card was approved to go from
    s2, g2, person2, ws2, cid2, email2 = world(app_stack, google, name='Mail other box')
    with owner(person2, ws2) as ctx:
        prep = prepare(ctx, to=['dana@example.com'], subject='x')
        wrong = content_of(prep, 't', **{'from': 'someone-else@example.test'})
        with pytest.raises(ToolFailed) as refused:
            act(ctx, wrong, 'k-wrong')
        assert wrong['from'] in str(refused.value) and email2 in str(refused.value)
    assert not g.admin('GET', f'calls?grant_type=send&email={email2}')['calls']
    assert sent(g, email2) == []
    # Google without the send right: the compose permission was removed in the account
    s3, g3, person3, ws3, cid3, email3 = world(app_stack, google, name='Mail no compose')
    with owner(person3, ws3) as ctx:
        prep = prepare(ctx, to=['dana@example.com'], subject='x')
        fault(g, email3, 'refuse', status=403)
        with pytest.raises(ToolFailed):
            act(ctx, content_of(prep, 't'), 'k-403')
    assert sent(g, email3) == []


def test_s6_no_test_can_reach_the_real_google(monkeypatch):
    from services.connectors import gmail
    monkeypatch.delenv('KALMEX_GOOGLE_BASE', raising=False)
    monkeypatch.setenv('PYTEST_CURRENT_TEST', 'x')
    with pytest.raises(RuntimeError, match='real Google'):
        asyncio.run(gmail._deliver(None, None, 'raw', None, None))


def test_mail_large_mime(app_stack, google):
    s, g, person, ws, cid, email = world(app_stack, google, name='Mail size')
    addresses = [f'reader{n}@example.test' for n in range(20)]
    subject = '\u05e9\u05dc\u05d5\u05dd'
    text = 'x' * (100 * 1024)
    with owner(person, ws) as ctx:
        prep = prepare(ctx, to=addresses, subject=subject)
        result = act(ctx, content_of(prep, text), 'large')
    assert result.outcome == 'sent'
    assert len(g.admin('GET', f'calls?grant_type=send&email={email}')['calls']) == 1
    message = parsed(raws(g, email)[0])
    assert message['Subject'] == subject
    assert [a.addr_spec for a in message['To'].addresses] == addresses
    assert message.get_content().rstrip('\r\n') == text
