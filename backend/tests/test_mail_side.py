"""A Hebrew or Arabic mail starts at the right, with its signs at the end (owner's test, 27 Dec 2026: Gmail showed it from the left)."""
import base64

from services.connectors import gmail

TEXT = 'היי דנה,\n\nמה שלומך? רק רציתי לאחל לך יום טוב!\nhttps://example.com/a?b=1&c=2\n<b>יואב</b>'
MAIL = {'from': 'a@example.com', 'to': 'b@example.com', 'subject': 'מה שלומך?', 'text': TEXT}


def made(content, files=()):
    message = gmail._compose(content, None, 'key-1')
    for name, mime, data in files:
        main, sub = mime.split('/')
        message.add_attachment(data, maintype=main, subtype=sub, filename=name)
    raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
    return (*gmail._parsed(raw), message)


def test_a_hebrew_mail_says_its_side_and_keeps_its_words():
    parsed, norm, message = made(MAIL)
    page = parsed.get_body(('html',)).get_content()
    assert '<div dir="rtl"' in page and '<div>היי דנה,</div><div><br></div>' in page
    assert '&lt;b&gt;יואב&lt;/b&gt;' in page and '<a href="https://example.com/a?b=1&amp;c=2" dir="ltr">' in page
    assert str(parsed['Subject']) == 'מה שלומך?' + gmail.RIGHT
    assert norm == gmail._norm(['b@example.com'], [], MAIL['subject'], TEXT)          # Kalmex still knows its own unchanged draft


def test_with_a_file_the_draft_is_still_known_as_the_same_mail():
    files = [('a.txt', 'text/plain', b'x')]
    parsed, norm, _ = made(MAIL, files)
    assert gmail._is_mail(parsed, norm, gmail._norm(['b@example.com'], [], MAIL['subject'], TEXT), files)


def test_an_english_mail_stays_plain():
    parsed, _, _ = made({**MAIL, 'subject': 'How are you?', 'text': 'Hi Dana,\n\nHow are you? שלום'})
    assert parsed.get_content_type() == 'text/plain' and str(parsed['Subject']) == 'How are you?'
