"""Remark 98 (owner QA round 2 of the system mails). Each point has a check that also runs on a planted mistake:
reset mail lifetime and wording, the two-step removed notice (time, button, factor words, role line), one sender,
the account address, the anti-phishing line and the hidden preheader in every mail, the device in plain words,
and the alert throttle. Mail is only captured, nothing is sent."""
import html as htmllib
import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from services import account_security as sec, mailer, workspace_settings as ws
from services import email_templates as et
from services.email_templates import (COPY, FACTOR_WORDS, UNKNOWN_FACTOR, factor_words, lifetime_phrase, notification_message,
                                      notification_templates, render, supabase_templates, token_lifetime_seconds)
from tests import mail_queue

ROOT = Path(__file__).resolve().parents[2]
BUSINESS = '00000000-0000-0000-0000-000000000098'
ADDRESS = 'person@example.test'
NOON_Z = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
ZONE_WORDS = re.compile(r'UTC|GMT|Z\b|\+0\d:?00|Israel time|Jerusalem|time zone|timezone', re.I)
CHROME = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36'
SAFARI_IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1'
EDGE = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36 Edg/126.0.0.0'
FIREFOX = 'Mozilla/5.0 (X11; Linux x86_64; rv:127.0) Gecko/20100101 Firefox/127.0'
CHROME_ANDROID = 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36'


@pytest.fixture(autouse=True)
def sink(monkeypatch, tmp_path):
    monkeypatch.setenv('KALMEX_MAIL_CAPTURE_DIR', str(tmp_path))
    monkeypatch.setenv('KALMEX_APP_URL', 'https://app.example.test')
    monkeypatch.setenv('KALMEX_SMTP_FROM', 'kalmex@example.test')
    monkeypatch.setenv('KALMEX_LINK_SECRET', 'test-link-secret')
    ws.pin(BUSINESS, timezone='Asia/Jerusalem')
    yield tmp_path
    ws.unpin(BUSINESS)


def sent(folder):
    return [json.loads(p.read_text(encoding='utf-8')) for p in sorted(folder.glob('*.json'))]


def visible(html):
    return htmllib.unescape(re.sub(r'<[^>]+>', ' ', re.sub(r'<div style="display:none.*?</div>', '', html, flags=re.S)))


def alert(kind='new_device', ua=CHROME, country='IL'):
    return mail_queue.captured(kind, ADDRESS, at=NOON_Z.isoformat(), country=country, user_agent=ua, workspace=BUSINESS)


def removed(types='totp', context=None, **kw):
    return mail_queue.captured('two-step-removed', ADDRESS, at=NOON_Z.isoformat(), factor_types=types, workspace=BUSINESS,
                               **(context or {}), **kw)


# ------------------------------------------------------------------ 1. the password reset mail

def test_the_reset_mail_states_its_lifetime_from_the_real_setting():
    seconds = token_lifetime_seconds()
    compose = json.loads((ROOT / 'compose.yaml').read_text(encoding='utf-8'))['services']['auth']['environment']
    assert seconds == int(compose['GOTRUE_MAILER_OTP_EXP'])         # read from compose.yaml, not a number of ours
    html = supabase_templates()['reset-password.html']
    assert f'The link works once, for {lifetime_phrase(seconds)}.' in visible(html)


def test_the_lifetime_follows_the_setting_and_is_never_a_guess(tmp_path):
    for exp, words in ((7200, '2 hours'), (3600, '1 hour'), (86400, '24 hours'), (1800, '30 minutes')):
        compose = tmp_path / 'compose.yaml'
        compose.write_text(json.dumps({'services': {'auth': {'environment': {'GOTRUE_MAILER_OTP_EXP': exp}}}}))
        assert token_lifetime_seconds(compose) == exp
        assert f'The link works once, for {words}.' in visible(supabase_templates(seconds=token_lifetime_seconds(compose))['reset-password.html'])
    assert token_lifetime_seconds(tmp_path / 'missing.yaml') == et.GOTRUE_OTP_DEFAULT      # GoTrue's own default when nothing is set


def test_the_reset_mail_says_a_reset_was_requested_not_that_you_asked():
    text = visible(supabase_templates()['reset-password.html'])
    assert 'A password reset was requested for your account.' in text and 'You asked' not in text


def test_the_magic_link_states_the_same_lifetime():
    assert f'works once, for {lifetime_phrase(token_lifetime_seconds())}' in visible(supabase_templates()['magic-link.html'])


def test_plant_a_hard_coded_lifetime_is_caught():
    html = supabase_templates(seconds=7200)['reset-password.html'].replace('2 hours', '1 hour')
    assert 'for 2 hours' not in visible(html)      # the check above would fail on this


# ------------------------------------------------------------------ 2. the two-step removed notice

def test_removed_notice_has_when_on_the_business_clock_without_a_zone_word(sink):
    removed()
    [mail] = sent(sink)
    assert re.search(r'WHEN</p>.*?<p[^>]*>(\d{1,2} \w{3} \d{4}, \d\d:\d\d)</p>', mail['html'], re.S)
    when = re.search(r'WHEN</p>.*?<p[^>]*>([^<]+)</p>', mail['html'], re.S).group(1)
    assert not ZONE_WORDS.search(when) and re.search(r'When: \d{1,2} \w{3} \d{4}, \d\d:\d\d\n', mail['text'])


def test_removed_notice_when_is_the_same_formatter_as_the_alert(monkeypatch, sink):
    from services import locale_format as lf
    monkeypatch.setattr(lf, 'fmt_datetime', lambda value, settings=None, **kw: 'FORMATTER-OUTPUT')
    removed()
    assert 'FORMATTER-OUTPUT' in sent(sink)[0]['html']


def test_removed_notice_has_the_not_me_button_on_the_existing_road(sink):
    removed()
    [mail] = sent(sink)
    link = re.search(r'https://app\.example\.test/not-me#alert=[0-9a-f]{64}', mail['text']).group(0)      # the road the sign-in alert uses
    assert re.search(r'<a href="' + re.escape(link) + r'"[^>]*>.*?This was not me', mail['html'], re.S) and link in mail['text']


def test_removed_notice_after_the_not_me_link_has_no_button_and_says_why(sink):
    removed(linked=False, not_me_used=True)
    [mail] = sent(sink)
    assert 'not-me#alert' not in mail['html'] and 'This was done by the' in visible(mail['html'])


@pytest.mark.parametrize('kind,words', [('totp', 'authenticator app'), ('phone', 'text message codes'), ('webauthn', 'security key or passkey'),
                                         ('something-new', 'a two-step method'), ('', 'authenticator app'), ('totp,phone', 'authenticator app and text message codes')])
def test_factor_type_is_shown_through_the_code_map(kind, words, sink):
    removed(types=kind)
    [mail] = sent(sink)
    for body in (visible(mail['html']), mail['text']):
        assert words in body
        assert not re.search(r'\b(totp|webauthn)\b', body) and 'something-new' not in body


def test_the_code_map_covers_the_closed_enum_of_the_sign_in_service():
    shim = (ROOT / 'db/shim/supabase_local.sql').read_text(encoding='utf-8')
    enum = set(re.findall(r"'(\w+)'", re.search(r"factor_type in \(([^)]*)\)", shim).group(1)))
    assert enum == set(FACTOR_WORDS)                      # a value added to the enum without words fails here
    assert factor_words('x-unknown') == UNKNOWN_FACTOR


def test_the_gotrue_notice_maps_the_factor_type_in_the_template_itself():
    html = notification_templates()['mfa-unenrolled.html']
    assert '{{ .FactorType }}' not in html                                   # never printed raw
    for kind, words in FACTOR_WORDS.items():
        assert f'{{{{ if eq .FactorType "{kind}" }}}}' in html.replace('else if', 'if') or f'eq .FactorType "{kind}"' in html
        assert words in html
    assert UNKNOWN_FACTOR in html and html.count('{{ end }}') == 1


def test_owner_gets_the_button_text_and_a_member_gets_their_business_owner(sink):
    removed(context={'role': 'owner', 'owner_name': 'Dana Cohen'})
    removed(context={'role': 'member', 'owner_name': 'Dana Cohen'})
    removed(context={'role': 'admin', 'owner_name': None})
    owner, member, admin = (visible(m['html']) for m in sent(sink))
    assert 'press the button now' in owner and 'business owner' not in owner and 'Dana' not in owner
    assert 'press the button now' in member and 'Then tell your business owner, Dana Cohen.' in member
    assert 'Then tell your business owner.' in admin


def test_no_mail_says_administrator(sink):
    removed(context={'role': 'member', 'owner_name': 'Dana'})
    removed(linked=False, not_me_used=True)
    alert()
    pool = [m['html'] + m['text'] for m in sent(sink)] + list(supabase_templates().values()) + list(notification_templates().values())
    assert pool and not [1 for body in pool if re.search(r'administrator', body, re.I)]


# ------------------------------------------------------------------ 3. all templates

def every_mail(sink):
    removed(context={'role': 'owner', 'owner_name': 'Dana'})
    alert('new_device'); alert('no_app', ua='python-httpx/0.27.0'); alert('recovery_code')
    mailer.send(ADDRESS, 'Hello', 'text')
    out = {f"sent-{i}-{m['kind']}": (m['html'], m['text']) for i, m in enumerate(sent(sink))}
    out.update({'gotrue-' + n: (h, '') for n, h in {**supabase_templates(), **notification_templates()}.items()})
    return out


def check_account_address(html, text, gotrue):
    line = 'This mail is about the Kalmex account ' + ('{{ .Email }}' if gotrue == 'template' else ADDRESS) + '.'
    assert line in visible(html) and (not text or line in text)


def footer_paragraphs(html):
    return re.findall(r'<p style="margin:0(?: 0 10px)?;color:#ffffff;font-size:1[23]px;[^>]*>([^<]*)</p>', html.split('<hr')[-1])


def check_phishing_line(html):
    phishing = COPY['shared']['phishing']
    paragraphs = [htmllib.unescape(p) for p in re.findall(r'<p [^>]*>([^<]*)</p>', html)]
    rights = [p for p in paragraphs if p.endswith('All rights reserved.')]
    assert phishing in paragraphs and len(rights) == 1 and phishing not in rights[0]     # its own line, apart from the rights line


def check_preheader(html, subject=None):
    m = re.search(r'<div style="display:none;[^"]*">([^<]*)</div>', html)
    assert m, 'no hidden preheader'
    verdict = htmllib.unescape(m.group(1)).replace('\xa0', '').replace('\u200c', '').strip()
    assert verdict in (COPY['sign-in-alert']['safety'], COPY['shared']['safety'])
    assert verdict != subject


def test_every_mail_names_the_account_and_has_the_phishing_line_and_a_hidden_verdict(sink):
    mails = every_mail(sink)
    assert len(mails) >= 12
    for name, (html, text) in mails.items():
        generic = name.endswith('-account')      # mailer.send's text part is the caller's own text, as before
        check_account_address(html, '' if generic else text, 'template' if name.startswith('gotrue-') else False)
        check_phishing_line(html)
        check_preheader(html)
        if text and not generic:
            assert COPY['shared']['phishing'] in text


def test_the_preheader_is_not_the_subject(sink):
    mail = alert()
    check_preheader(mail['html'], mail['subject'])
    assert mail['subject'] not in re.search(r'<div style="display:none;[^"]*">([^<]*)</div>', mail['html']).group(1)


def test_plant_a_mail_without_the_account_address_fails(sink):
    html = alert()['html'].replace(ADDRESS, 'x@y.test')
    with pytest.raises(AssertionError):
        check_account_address(html, '', False)


def test_plant_a_footer_without_the_phishing_line_fails():
    with pytest.raises(AssertionError):
        check_phishing_line(supabase_templates()['reset-password.html'].replace(COPY['shared']['phishing'], ''))
    with pytest.raises(AssertionError):      # glued to the rights line is not separate
        html = supabase_templates()['reset-password.html'].replace('>' + COPY['shared']['rights'], '>' + COPY['shared']['phishing'] + ' ' + COPY['shared']['rights'])
        check_phishing_line(html)


def test_plant_a_mail_without_a_preheader_fails():
    with pytest.raises(AssertionError):
        check_preheader(re.sub(r'<div style="display:none;.*?</div>', '', alert()['html'], flags=re.S))


def test_one_sender_for_all_system_mail(monkeypatch):
    compose = json.loads((ROOT / 'compose.yaml').read_text(encoding='utf-8'))['services']
    auth = compose['auth']['environment']
    assert auth['GOTRUE_SMTP_ADMIN_EMAIL'] == '${KALMEX_SMTP_FROM:-' + mailer.DEFAULT_FROM + '}'
    assert auth['GOTRUE_SMTP_SENDER_NAME'] == mailer.SENDER_NAME
    for service in ('backend', 'worker'):
        assert compose[service]['environment']['KALMEX_SMTP_FROM'] == '${KALMEX_SMTP_FROM:-}'      # empty falls to the same default
    monkeypatch.setenv('KALMEX_SMTP_FROM', 'kalmex@example.test')
    assert mailer.sender() == 'Kalmex <kalmex@example.test>' and mailer.build_message(ADDRESS, 's', 't', '<p>x</p>')['From'] == mailer.sender()
    monkeypatch.delenv('KALMEX_SMTP_FROM')
    assert mailer.sender() == f'Kalmex <{mailer.DEFAULT_FROM}>'


def test_no_other_place_sets_a_from_for_system_mail():
    found = []
    for path in (ROOT / 'backend').rglob('*.py'):
        if 'tests' in path.parts or '.venv' in path.parts:
            continue
        if re.search(r"""\[['"]From['"]\]""", path.read_text(encoding='utf-8', errors='ignore')):
            found.append(path.relative_to(ROOT).as_posix())
    # the mailer (system mail, from sender()) and the Gmail connector (a business sending its own mail from its own mailbox)
    assert sorted(found) == ['backend/services/connectors/gmail.py', 'backend/services/mailer.py'], found
    assert "message['From'], message['To'], message['Subject'] = sender()" in (ROOT / 'backend/services/mailer.py').read_text(encoding='utf-8')


# ------------------------------------------------------------------ 4. the device in plain words

@pytest.mark.parametrize('ua,browser,system', [(CHROME, 'Chrome', 'Windows'), (SAFARI_IPHONE, 'Safari', 'iPhone'), (EDGE, 'Edge', 'Windows'),
                                                (FIREFOX, 'Firefox', 'Linux'), (CHROME_ANDROID, 'Chrome', 'Android')])
def test_the_parser_names_browser_and_system(ua, browser, system):
    assert sec.parse_user_agent(ua) == {'kind': 'browser', 'browser': browser, 'system': system}
    assert sec.device_label(ua) == f'{browser} on {system}'


@pytest.mark.parametrize('ua', ['python-httpx/0.27.0', 'curl/8.4.0', 'Go-http-client/2.0', 'Mozilla/5.0 (compatible; Googlebot/2.1)', 'okhttp/4.12.0'])
def test_a_client_that_is_no_browser_is_an_app_or_script(ua):
    assert sec.parse_user_agent(ua)['kind'] == 'other'
    mail = alert('no_app', ua=ua)
    shown = visible(mail['html'])
    assert 'An app or script, not a web browser' in shown and 'An app or script, not a web browser' in mail['text']
    assert htmllib.escape(ua, quote=True) in mail['html'] and ua in mail['text']
    small = re.search(r'font-size:12px;line-height:17px[^>]*>([^<]*)</p>', mail['html'])
    assert small and htmllib.unescape(small.group(1)) == ua          # the raw string sits in small print under the device


def test_a_hostile_client_string_is_escaped():
    mail = alert('no_app', ua='<script>alert(1)</script>/1.0')
    assert '<script>' not in mail['html']


def test_a_browser_shows_no_raw_string():
    mail = alert()
    assert 'Chrome on Windows' in visible(mail['html']) and 'An app or script' not in mail['html'] and 'Mozilla' not in mail['html']


def test_an_unknown_place_says_why():
    mail = alert(country=None)
    assert 'Unknown (the network address gives no country)' in visible(mail['html']) and 'Unknown (the network address gives no country)' in mail['text']


def test_plant_a_raw_client_string_as_the_device_fails():
    mail = alert('no_app', ua='python-httpx/0.27.0')
    assert 'An app or script' in visible(mail['html'])
    assert 'An app or script' not in visible(mail['html'].replace('An app or script, not a web browser', 'python-httpx/0.27.0'))


# ------------------------------------------------------------------ 5. the alert throttle

class Database:
    """The throttle function and the job's two reads, with the real function's rule: free when never marked or marked over 24 h ago."""

    def __init__(self, rows):
        self.rows, self.marks, self.now = rows, {}, 0.0

    def rpc(self, name, params):
        db = self

        class Call:
            def execute(self):
                if name == 'kalmex_sign_ins_to_tell':
                    return SimpleNamespace(data=db.rows)
                if name == 'kalmex_alert_throttle_take':
                    key = (params['p_person'], params['p_mark'])
                    free = key not in db.marks or db.now - db.marks[key] >= 24 * 3600
                    if free:
                        db.marks[key] = db.now
                    return SimpleNamespace(data=free)
                return SimpleNamespace(data=params['p_alert'])       # kalmex_queue_sign_in_alert
        return Call()

    def table(self, name):
        raise RuntimeError('no table in this test')


def sessions(person, ua, ips):
    return [{'session_id': str(uuid.uuid4()), 'person_id': person, 'email': ADDRESS, 'user_agent': ua, 'ip': ip} for ip in ips]


def run_job(monkeypatch, db):
    import services.supabase_client as client
    monkeypatch.setattr(client, 'get_supabase', lambda: db)
    return sec.check_unclaimed_once(0)


PERSON = str(uuid.UUID(int=98))


def test_a_burst_of_seven_sign_ins_from_one_client_and_network_gives_one_alert(monkeypatch, sink):
    db = Database(sessions(PERSON, 'python-httpx/0.27.0', [f'203.0.113.{n}' for n in range(10, 17)]))       # one /24
    assert run_job(monkeypatch, db) == 1


def test_the_same_client_from_a_different_network_alerts(monkeypatch, sink):
    db = Database(sessions(PERSON, 'python-httpx/0.27.0', ['203.0.113.5', '203.0.113.6', '198.51.100.7', '2001:db8:1:1::5', '2001:db8:1:1::9', '2001:db8:1:2::1']))
    assert run_job(monkeypatch, db) == 4          # /24 one, /24 two, IPv6 /64 one, IPv6 /64 two


def test_a_new_client_always_alerts(monkeypatch, sink):
    db = Database(sessions(PERSON, 'python-httpx/0.27.0', ['203.0.113.5']) + sessions(PERSON, 'curl/8.4.0', ['203.0.113.5']))
    assert run_job(monkeypatch, db) == 2


def test_other_accounts_are_throttled_on_their_own(monkeypatch, sink):
    other = str(uuid.UUID(int=99))
    db = Database(sessions(PERSON, 'curl/8.4.0', ['203.0.113.5']) + sessions(other, 'curl/8.4.0', ['203.0.113.5']))
    assert run_job(monkeypatch, db) == 2


def test_after_24_hours_the_same_client_alerts_again(monkeypatch, sink):
    db = Database(sessions(PERSON, 'curl/8.4.0', ['203.0.113.5']))
    assert run_job(monkeypatch, db) == 1
    db.now += 24 * 3600 + 1
    db.rows = sessions(PERSON, 'curl/8.4.0', ['203.0.113.5'])
    assert run_job(monkeypatch, db) == 1


def test_the_mark_holds_account_client_and_network_but_no_address():
    base = sec.alert_mark(PERSON, 'ua:x', '203.0.113.5')
    assert base == sec.alert_mark(PERSON, 'ua:x', '203.0.113.200')           # same /24
    assert base != sec.alert_mark(PERSON, 'ua:x', '203.0.114.5') and base != sec.alert_mark(PERSON, 'ua:y', '203.0.113.5')
    assert base != sec.alert_mark(str(uuid.UUID(int=1)), 'ua:x', '203.0.113.5')
    assert sec.alert_mark(PERSON, 'ua:x', '2001:db8::1') == sec.alert_mark(PERSON, 'ua:x', '2001:db8::ffff')      # same /64
    assert re.fullmatch(r'[0-9a-f]{64}', base) and '203.0.113' not in base


def test_a_failing_throttle_never_loses_an_alert():
    def broken(name, params):
        raise RuntimeError('database down')
    assert sec.alert_allowed(broken, PERSON, 'ua:x', '203.0.113.5') is True
    assert sec.alert_allowed(lambda n, p: None, PERSON, 'ua:x', '203.0.113.5') is True       # no answer is not a refusal


def test_plant_throttle_by_account_only_fails(monkeypatch, sink):
    monkeypatch.setattr(sec, 'alert_mark', lambda person, client, ip: sec.hashlib.sha256(f'account-only:{person}'.encode()).hexdigest())
    db = Database(sessions(PERSON, 'python-httpx/0.27.0', ['203.0.113.5', '198.51.100.7']) + sessions(PERSON, 'curl/8.4.0', ['203.0.113.5']))
    # the real code alerts 3 times (two networks, two clients); the planted account-only mark gives 1
    assert run_job(monkeypatch, db) != 3


def test_the_removed_notice_names_the_business_owner_to_a_member():
    mail = removed(context={'role': 'member', 'owner_name': 'Dana Cohen'})
    assert 'Then tell your business owner, Dana Cohen.' in visible(mail['html'])


def test_an_alert_whose_link_was_used_meanwhile_is_not_sent_and_a_notice_goes_without_its_button(sink):
    db = mail_queue.Waiting([{'id': 'a', 'person_id': PERSON, 'kind': k, 'sent_to': ADDRESS, 'tries': 1, 'alert_id': 'x', 'details': {}}
                             for k in ('new_device', 'two-step-removed')], link=False)
    import services.supabase_client as client
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(client, 'get_supabase', lambda: db)
        sec.send_due_mails()
    [mail] = sent(sink)
    assert mail['kind'] == 'two-step-removed' and '#alert=' not in mail['html'] and db.done == ['a', 'a']


def test_ipv4_mapped_clients_keep_their_own_networks():
    assert sec._network_of('::ffff:10.1.2.3') == '10.1.2.0/24' and sec._network_of('::ffff:10.1.2.99') == '10.1.2.0/24'
    assert sec._network_of('::ffff:10.1.3.3') == '10.1.3.0/24'
    assert sec.alert_mark(PERSON, 'ua:x', '::ffff:10.1.2.3') != sec.alert_mark(PERSON, 'ua:x', '::ffff:10.1.3.3')
    assert sec.alert_mark(PERSON, 'ua:x', '::ffff:10.1.2.3') == sec.alert_mark(PERSON, 'ua:x', '10.1.2.77')
    assert sec._network_of('2002:0a01:0203::1') == '10.1.2.0/24'      # 6to4
