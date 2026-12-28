"""Remark 90, option A: every e-mail is a dark design that must survive a mail app's dark mode. Rules checked on every
template the generator writes (Supabase auth mails, Core 0 notices) and on the mails the backend renders itself."""
import re
from datetime import datetime, timezone
from html.parser import HTMLParser

import pytest

from services import mailer
from services.email_templates import notification_templates, render, supabase_templates

ADDRESS = 'person@example.test'

ALLOWED_TEXT = {'#ffffff', '#1fd4ff'}
WHITE_ELEMENTS = {'p', 'h1', 'a', 'font'}


def lum(hex_):
    h = hex_.lstrip('#')
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    f = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def contrast(a, b):
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


class Walk(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack, self.tags = [], []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        wrapped = any('gm-d' in (t[1].get('class') or '') for t in self.stack)
        self.tags.append((tag, a, wrapped))
        if tag not in ('img', 'meta', 'br', 'link'):
            self.stack.append((tag, a))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break


def problems(html):
    found, tags = [], Walk()
    tags.feed(html)
    if not re.search(r'<meta name="color-scheme" content="light only">', html) or 'name="supported-color-schemes" content="light only"' not in html:
        found.append('no light-only meta')
    for value in re.findall(r'(?<![\w-])color:\s*([^;"\s]+)', html):
        if value.lower() not in ALLOWED_TEXT:
            found.append('text colour ' + value)
    for tag, a, wrapped in tags.tags:
        for attr in ('text', 'link'):
            if tag == 'body' and a.get(attr, '').lower() not in ALLOWED_TEXT:
                found.append(f'body {attr}')
        if tag == 'font' and a.get('color', '').lower() not in ALLOWED_TEXT:
            found.append('font colour')
        style = a.get('style') or ''
        for dark in re.findall(r'background-color:\s*(#[0-9a-fA-F]{6})', style):
            if lum(dark) < 0.1 and 'gradient(' not in style:
                found.append('dark surface without gradient ' + dark)
        if tag in WHITE_ELEMENTS and re.search(r'(?<![\w-])color:\s*#ffffff', style) and not wrapped:
            found.append(f'white text outside the Gmail blend wrapper ({tag})')
        if tag == 'font' and not wrapped:
            found.append('font outside the Gmail blend wrapper')
    return found


def button_fill_stops(html):
    cell = re.search(r'<td[^>]*width="240"[^>]*style="([^"]*)"', html)
    return re.findall(r'#[0-9a-fA-F]{6}', re.search(r'linear-gradient\([^)]*\)', cell.group(1)).group(0))


def every_template():
    alert = render('sign-in-alert', 'https://app.example.test/not-me#alert=x', 'https://app.example.test', address=ADDRESS,
                   what='a new device', label='Safari on iPhone', place='Israel', when='2026-12-21 09:14')[2]
    account = render('account', 'https://app.example.test', 'https://app.example.test', address=ADDRESS, title='Hello', text='Line one\nLine two')[2]
    return {**supabase_templates(), **notification_templates(), 'sign-in-alert': alert, 'account': account}


@pytest.mark.parametrize('name', sorted(every_template()))
def test_every_template_follows_option_a(name):
    html = every_template()[name]
    assert problems(html) == [], name
    assert 'b9c8d6' not in html.lower() and '8298ab' not in html.lower() and 'eef6ff' not in html.lower()


@pytest.mark.parametrize('name', sorted(n for n in every_template() if n not in {k for k in notification_templates()}))
def test_the_button_label_contrast_meets_the_target(name):
    html = every_template()[name]
    stops = button_fill_stops(html)
    worst = min(contrast('#ffffff', stop) for stop in stops)
    assert worst >= 7, (name, worst)
    assert worst > contrast('#ffffff', '#3a2a10')       # brighter label contrast than the first draft of option A


def test_the_alert_shows_its_facts_as_labelled_fields_and_keeps_the_text():
    html = every_template()['sign-in-alert']
    assert re.findall(r'letter-spacing:2px;">([^<]+)</p>', html) == ['DEVICE', 'PLACE', 'WHEN']
    assert 'Safari on iPhone' in html and 'signs out every device' in html


def test_plant_an_old_grey_in_one_template_is_caught():
    html = every_template()['password-changed.html'].replace('color:#ffffff;font-size:16px', 'color:#b9c8d6;font-size:16px', 1)
    assert 'text colour #b9c8d6' in problems(html)
    html = re.sub(r'background-image:radial-gradient\(90% 46%.*?#04090f 100%\);', '', every_template()['mfa-unenrolled.html'], count=1)
    assert any(p.startswith('dark surface without gradient') for p in problems(html))
    html = every_template()['invite.html'].replace('<meta name="color-scheme" content="light only">', '')
    assert 'no light-only meta' in problems(html)
