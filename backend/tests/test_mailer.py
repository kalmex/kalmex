"""Mail content and transport tests: capture or fake HTTP only, never real delivery."""
import json
import re
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import Mock

import pytest
from services import mailer, email_templates
from tests import mail_queue
from services.email_templates import AUTH_LINKS, COPY, render, supabase_templates

ADDRESS = 'person@example.test'

ROOT = Path(__file__).resolve().parents[2]

class Tags(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.tags = []
        self.feed(html)
    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

@pytest.fixture(autouse=True)
def no_network(monkeypatch, tmp_path):
    import httpx
    monkeypatch.setattr(httpx, 'post', Mock(side_effect=AssertionError('real mail forbidden')))
    monkeypatch.setenv('KALMEX_MAIL_CAPTURE_DIR', str(tmp_path))
    monkeypatch.setenv('KALMEX_APP_URL', 'https://app.example.test/')

def captured(result):
    assert result['delivered'] == 'captured'
    return json.loads(Path(result['path']).read_text())

@pytest.mark.needs_source('deploy/supabase/templates')
@pytest.mark.parametrize('name,path,kind', [
    ('confirm-signup', '/confirm', 'signup'),
    ('reset-password', '/reset/new', 'recovery'),
    ('magic-link', '/confirm', 'email'),
    ('invite', '/confirm', 'invite'),
])
def test_supabase_links_layout_and_generated_file(name, path, kind):
    html = supabase_templates()[name + '.html']
    assert (ROOT / 'deploy/supabase/templates' / (name + '.html')).read_text(encoding='utf-8') == html
    tags = Tags(html).tags
    links = [attrs['href'] for tag, attrs in tags if tag == 'a']
    code = name == 'confirm-signup'
    assert links == ['{{ .SiteURL }}' + path + '?token_hash={{ .TokenHash }}&type=' + kind] * (1 if code else 2)
    assert ('{{ .Token }}' in html) == code
    assert '>{{ .SiteURL }}' not in html, 'the long address is never shown'
    assert '{{ .TokenHash }}' in html and '{{ .SiteURL }}/email/kalmex-head.png' in html and '{{ .SiteURL }}/email/kalmex-button.png' in html
    assert COPY[name]['action'] in html
    assert not any(tag in ('script', 'link', 'svg') for tag, _ in tags)
    assert [tag for tag, _ in tags].count('style') == 1 and 'u + .body .gm-s' in html      # only the Gmail blend rules
    images = [attrs for tag, attrs in tags if tag == 'img']
    assert len(images) == 1 and images[0]['alt'] == 'Kalmex'
    assert COPY['shared']['safety'] in html
    assert 'max-width:600px' in html and 'bgcolor=' in html

@pytest.mark.parametrize('kind', ['new_device', 'no_app', 'recovery_code'])
def test_sign_in_alert_preserves_security_instructions(kind):
    m = mail_queue.captured(kind, at='2026-01-01T00:00:00+00:00', user_agent='<script>bad()</script>')
    assert '<script>' not in m['html']
    link = re.search(r'https://app\.example\.test/not-me#alert=[0-9a-f]{64}', m['text']).group(0)
    for body in (m['html'], m['text']):
        assert link in body and 'puts your email address back' in body
        assert 'signs out every device' in body and '7 days' in body
        assert 'If this was you, there is nothing to do.' in body
        assert 'ignore this email' not in body
        assert 'e-mail' not in body.replace(COPY['shared']['phishing'], '')      # the alert's own sentences say "email"; the standard line is fixed text
    assert m['kind'] == 'sign-in-alert:' + kind

def test_generic_mail_also_uses_layout_and_plain_text():
    m = captured(mailer.send('person@example.test', 'Notice {literal}', '<b>user text</b>'))
    assert m['text'] == '<b>user text</b>'
    assert '&lt;b&gt;user text&lt;/b&gt;' in m['html']
    assert 'cid:kalmex-head' in m['html'] and m['inline'] == ['kalmex-head', 'kalmex-button']

def test_attribute_values_are_escaped():
    html = render('invite', 'https://example.test/?q=" onclick="bad', 'https://example.test/" bad="', address=ADDRESS)[2]
    assert not any('onclick' in attrs or 'bad' in attrs for _, attrs in Tags(html).tags)

def test_logo_is_a_two_times_transparent_png():
    import struct
    raw = (ROOT / 'frontend/public/email/kalmex-logo.png').read_bytes()
    assert raw[:8] == b'\x89PNG\r\n\x1a\n'
    width, height, depth, color = struct.unpack('>IIBB', raw[16:26])
    assert (width, height, depth, color) == (224, 224, 8, 6)


def test_confirmation_copy_and_leading_zeros():
    subject, text, html = render('confirm-signup', 'https://example.test', 'https://example.test', address=ADDRESS, code='001293')
    assert subject == 'Confirm your email'
    assert re.findall(r'bgcolor="#0b2036"[^>]*>(?:<div[^>]*><div[^>]*>)?(\d)(?:</div></div>)?</td>', html) == list('001293')
    assert html.count('width="14"') == 1
    assert html.count('width="6"') == 4
    assert text == (
        'ONE LAST STEP\n\nConfirm your email\n\nYou used this address to sign up for Kalmex.\n\n'
        'Confirm it to open your workspace.\n\nConfirm my address:\nhttps://example.test\n\n'
        'Or type this code on the Kalmex page:\n001293\n\n'
        'You did not ask for this? Then you can ignore this email.\n\nThis mail is about the Kalmex account person@example.test.\n\nKalmex never asks for your password or a code by e-mail.\n\nKalmex\u2122 \u00a9 2026 Reznikov Engineering. All rights reserved.'
    )
    for line in text.splitlines():
        if line and not line.isdigit() and not line.startswith('https:'):
            assert line.removesuffix(':') in html
    for message in [*supabase_templates().values(), html, text]:
        assert 'You received this' not in message and 'e-mail' not in message.replace(COPY['shared']['phishing'], '')
        assert message.count('Kalmex\u2122 \u00a9 2026 Reznikov Engineering. All rights reserved.') == 1


@pytest.mark.parametrize('code', ['012', '00123456', '<1234>'])
def test_other_codes_stay_whole(code):
    _, text, html = render('confirm-signup', '#', 'https://example.test', address=ADDRESS, code=code)
    assert html.count('bgcolor="#0b2036"') == 1
    assert ('&lt;1234&gt;' if code.startswith('<') else code) in html
    assert code in text


def test_guarded_slices_and_provider_fallback(monkeypatch):
    html = supabase_templates()['confirm-signup.html']
    boxes, fallback = html.split('{{ if eq (len .Token) 6 }}')[1].split('{{ else }}')
    assert re.findall(r'{{ slice .Token (\d) (\d) }}', boxes) == [(str(i), str(i + 1)) for i in range(6)]
    assert boxes.count('bgcolor="#0b2036"') == 6
    assert '{{ .Token }}' in fallback.split('{{ end }}')[0]
    monkeypatch.setattr(email_templates, 'SIX_BOXES', False)
    single = supabase_templates()['confirm-signup.html']
    assert 'slice' not in single and '{{ if' not in single
    assert single.count('{{ .Token }}') == single.count('bgcolor="#0b2036"') == 1
    assert '>001293</div></div></td>' in render('confirm-signup', '#', 'https://example.test', address=ADDRESS, code='001293')[2]

def test_core0_security_notices_are_current_and_plain():
    from services.email_templates import notification_templates, notification_subjects
    for name, html in notification_templates().items():
        assert (ROOT / 'deploy/self-host/mail' / name).read_text(encoding='utf-8') == html
        assert '<a ' not in html and '<img' not in html and 'SiteURL' not in html    # GoTrue gives these mails no SiteURL: the header is the brand in text
    assert len(notification_subjects()) == 4 and all('\u2013' not in s and '\u2014' not in s for s in notification_subjects().values())
    import json
    env = json.loads((ROOT / 'compose.yaml').read_text())['services']['auth']['environment']
    subjects = notification_subjects()
    for kind, name in (('PASSWORD_CHANGED', 'password-changed'),
                       ('MFA_FACTOR_ENROLLED', 'mfa-enrolled'), ('MFA_FACTOR_UNENROLLED', 'mfa-unenrolled')):
        assert env[f'GOTRUE_MAILER_SUBJECTS_{kind}_NOTIFICATION'] == subjects[name]


def test_core0_sign_in_mails_are_current():
    for name, html in supabase_templates().items():
        assert (ROOT / 'deploy/self-host/mail' / name).read_text(encoding='utf-8') == html
