"""Every security mail follows the product's own rules.
Time in the business's own clock with no zone name, the header embedded (no remote fetch), one layout for every kind.
Planted mistakes at the end prove each check can fail."""
import email
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from services import locale_format as lf, mailer, workspace_settings as ws
from services.email_templates import notification_message
from tools.email_templates import notification_templates, supabase_templates

from tests import mail_queue, pinned_settings

CHROME_WINDOWS = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0 Safari/537.36'
SAFARI_IPHONE = ('Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) '
                 'Version/18.0 Mobile/15E148 Safari/604.1')
ROOT = Path(__file__).resolve().parents[2]
BUSINESS = '00000000-0000-0000-0000-000000000097'
NOON_Z = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
ZONE_WORDS = re.compile(r'UTC|GMT|Z\b|\+0\d:?00|Israel time|Jerusalem|time zone|timezone', re.I)
# the four mails the Auth server (GoTrue) sends from a template: it can attach nothing, so its header picture is fetched from the site
GOTRUE_PICTURE_SOURCE = '{{ .SiteURL }}/email/'


@pytest.fixture(autouse=True)
def sink(monkeypatch, tmp_path):
    monkeypatch.setenv('KALMEX_MAIL_CAPTURE_DIR', str(tmp_path))
    monkeypatch.setenv('KALMEX_APP_URL', 'https://app.example.test')
    pinned_settings.pin(BUSINESS, timezone='Asia/Jerusalem')
    yield
    pinned_settings.unpin(BUSINESS)


def captured(result):
    assert result['delivered'] == 'captured'
    return json.loads(Path(result['path']).read_text(encoding='utf-8'))


def alert(kind, **kw):
    agent = CHROME_WINDOWS if kind == 'no_app' else SAFARI_IPHONE
    return mail_queue.captured(kind, at=NOON_Z.isoformat(), country='IL', user_agent=agent, **kw)


# ------------------------------------------------------------------ the checks (also run on planted mistakes)

def when_value(html):
    return re.search(r'WHEN</p>.*?<p[^>]*>([^<]+)</p>', html, re.S).group(1)


def check_business_clock(mail, expected):
    for body in (mail['html'], mail['text']):
        assert expected in body, body
    assert not ZONE_WORDS.search(when_value(mail['html'])) and not ZONE_WORDS.search(expected)
    assert not re.search(r'When: .*(UTC|GMT|Z\b|[+-]\d\d:?\d\d)', mail['text'])


def remote_pictures(html):
    """Every address an e-mail would fetch a picture from: img src, CSS url(), background attributes."""
    found = re.findall(r'<img[^>]*\ssrc="([^"]*)"', html) + re.findall(r'url\(\s*["\']?([^)"\']*)', html) + re.findall(r'background="([^"]*)"', html)
    return [u for u in found if not u.startswith('cid:')]


def has_header(html):
    return 'cid:kalmex-head' in html or '{{ .SiteURL }}/email/kalmex-head.png' in html or '>KALMEX<' in html


def inline_device_rows(html):
    return bool(re.search(r'(Device|Place|When):\s', re.sub(r'<[^>]+>', ' ', html)))


# ------------------------------------------------------------------ 1. time

@pytest.mark.parametrize('kind', ['new_device', 'no_app', 'recovery_code'])
def test_when_is_the_business_clock_with_no_zone_name(kind):
    check_business_clock(alert(kind, workspace=BUSINESS), '21 Dec 2026, 14:00')      # 12:00Z is 14:00 in Asia/Jerusalem


def test_when_is_formatted_by_the_chats_own_helper():
    expected = lf.fmt_datetime(NOON_Z, ws.load(BUSINESS), language='en')
    assert expected == '21 Dec 2026, 14:00'
    assert when_value(alert('new_device', workspace=BUSINESS)['html']) == expected


def test_a_business_without_saved_settings_uses_the_default_clock_without_a_label():
    mail = alert('new_device')
    assert when_value(mail['html']) == lf.fmt_datetime(NOON_Z, ws.DEFAULT, language='en') and not ZONE_WORDS.search(when_value(mail['html']))


def test_an_alert_that_names_no_business_uses_the_persons_most_recently_used_one():
    chain = MagicMock()
    chain.table.return_value.select.return_value.eq.return_value.order.return_value.order.return_value.limit.return_value.execute.return_value.data = [{'workspace_id': BUSINESS}]
    check_business_clock(alert('no_app', table=chain.table), '21 Dec 2026, 14:00')
    chain.table.assert_called_with('workspace_members')


def test_plant_raw_utc_output_fails(monkeypatch):
    monkeypatch.setattr(lf, 'fmt_datetime', lambda value, settings=None, **kw: value.strftime('%Y-%m-%d %H:%M UTC'))
    with pytest.raises(AssertionError):
        check_business_clock(alert('new_device', workspace=BUSINESS), '21 Dec 2026, 14:00')


def test_plant_a_zone_label_fails(monkeypatch):
    monkeypatch.setattr(lf, 'fmt_datetime', lambda value, settings=None, **kw: '21 Dec 2026, 14:00 (Israel time)')
    with pytest.raises(AssertionError):
        check_business_clock(alert('new_device', workspace=BUSINESS), '21 Dec 2026, 14:00')


# ------------------------------------------------------------------ 2. nothing is fetched

def backend_mails():
    out = {f'alert-{k}': alert(k, workspace=BUSINESS)['html'] for k in ('new_device', 'no_app', 'recovery_code')}
    out['two-step-removed'] = notification_message('mfa-unenrolled', email='person@example.test', factor_type='totp')[2]
    for name in ('password-changed', 'email-changed', 'mfa-enrolled'):
        out[name] = notification_message(name, email='a@example.test', old_email='b@example.test', factor_type='totp')[2]
    out['account'] = captured(mailer.send('person@example.test', 'Hello', 'text'))['html']
    return out


@pytest.mark.parametrize('name', ['alert-new_device', 'alert-no_app', 'alert-recovery_code', 'two-step-removed', 'password-changed', 'email-changed', 'mfa-enrolled', 'account'])
def test_a_mail_the_backend_sends_fetches_nothing(name):
    assert remote_pictures(backend_mails()[name]) == []


@pytest.mark.parametrize('name', sorted(notification_templates()))
def test_a_notice_template_fetches_nothing(name):
    assert remote_pictures(notification_templates()[name]) == []


@pytest.mark.parametrize('name', sorted(supabase_templates()))
def test_the_auth_server_templates_fetch_only_from_the_site_placeholder(name):
    assert remote_pictures(supabase_templates()[name]) and all(u.startswith(GOTRUE_PICTURE_SOURCE) for u in remote_pictures(supabase_templates()[name]))
    assert not re.search(r'https?://[^"\')]*\.(png|jpe?g|gif|svg|webp)', supabase_templates()[name], re.I)


def test_the_sent_message_is_multipart_related_with_the_header_attached():
    mail = alert('new_device', workspace=BUSINESS)
    msg = email.message_from_string(mail['eml'])
    assert msg.get_content_type() == 'multipart/alternative'
    plain, related = msg.get_payload()
    assert plain.get_content_type() == 'text/plain' and related.get_content_type() == 'multipart/related'
    html, *pictures = related.get_payload()
    assert html.get_content_type() == 'text/html'
    assert [p['Content-ID'] for p in pictures] == ['<kalmex-head>', '<kalmex-button>'] and all(p.get_content_type() == 'image/png' for p in pictures)
    assert all(p.get_payload(decode=True)[:8] == b'\x89PNG\r\n\x1a\n' for p in pictures)


def test_the_attached_pictures_are_the_site_pictures():
    for cid, name in mailer.INLINE.items():
        assert (mailer.ASSETS / name).read_bytes() == (ROOT / 'frontend/public/email' / name).read_bytes(), cid


def test_an_unknown_inline_picture_is_refused():
    with pytest.raises(ValueError):
        mailer.build_message('a@example.test', 's', 't', '<img src="cid:nothing">')


def test_plant_a_remote_picture_fails():
    assert remote_pictures(alert('new_device')['html'].replace('cid:kalmex-head', 'https://app.example.test/email/kalmex-head.png'))
    assert remote_pictures('<td style="background-image:url(https://x.test/a.png)">')


# ------------------------------------------------------------------ 3. one layout, one header

def skeleton(html):
    html = re.sub(r'>[^<]+<', '><', html)                 # all text out: only the structure is left
    html = re.sub(r'#alert=[0-9a-f]+', '#alert=', html)
    return re.sub(r'<title>.*?</title>', '', html)


def test_both_alert_kinds_use_the_one_layout_with_their_own_sentence():
    a, b = alert('new_device', workspace=BUSINESS)['html'], alert('no_app', workspace=BUSINESS)['html']
    assert skeleton(a) == skeleton(b)
    assert re.findall(r'letter-spacing:2px;">([^<]+)</p>', a) == re.findall(r'letter-spacing:2px;">([^<]+)</p>', b) == ['DEVICE', 'PLACE', 'WHEN']
    assert 'a device that has not signed in to your account before' in a and 'somewhere that is not the Kalmex app' in b
    assert 'Chrome on Windows' in b and 'Safari on iPhone' in a
    assert 'somewhere that is not the Kalmex app' not in a


def test_the_alert_has_no_inline_label_rows_in_html():
    for kind in ('new_device', 'no_app', 'recovery_code'):
        assert not inline_device_rows(alert(kind, workspace=BUSINESS)['html'])


def test_every_security_mail_has_the_header():
    everything = {**backend_mails(), **{n: h for n, h in notification_templates().items()},
                  'reset-password': supabase_templates()['reset-password.html']}
    assert len(everything) >= 10
    for name, html in everything.items():
        assert has_header(html), name


def test_the_notice_and_the_reset_mail_use_the_same_layout_as_the_alert():
    layout = re.compile(r'max-width:600px.*?border-radius:20px', re.S)
    reference = layout.search(alert('new_device')['html']).group(0)
    for html in (backend_mails()['two-step-removed'], notification_templates()['mfa-unenrolled.html'], supabase_templates()['reset-password.html']):
        assert layout.search(html).group(0) == reference


def test_plant_inline_device_rows_are_caught():
    html = alert('new_device')['html'].replace('DEVICE', 'Device: Safari on iPhone<br>Place: Israel<br>When: 2026-12-21 14:00')
    assert inline_device_rows(html)


def test_plant_a_template_without_the_header_is_caught():
    html = notification_templates()['mfa-unenrolled.html']
    assert has_header(html)
    assert not has_header(re.sub(r'<div class="gm-s"><div class="gm-d"><p[^>]*>.{0,200}?KALMEX</font></p></div></div>', '', html, flags=re.S))
    assert not has_header(alert('no_app')['html'].replace('cid:kalmex-head', 'nothing'))
