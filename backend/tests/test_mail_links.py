"""The links and the layout of the mails the Auth server sends."""
from __future__ import annotations

import pytest

from services.email_templates import COPY
from tools.email_templates import supabase_templates
from tests.test_mailer import Tags, no_network  # noqa: F401 (fixtures)


@pytest.mark.parametrize('name,path,kind', [
    ('confirm-signup', '/confirm', 'signup'),
    ('reset-password', '/reset/new', 'recovery'),
    ('magic-link', '/confirm', 'email'),
])


def test_supabase_links_and_layout(name, path, kind):
    html = supabase_templates()[name + '.html']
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
