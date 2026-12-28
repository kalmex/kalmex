"""What the AI is told when a mail tool breaks in a way nobody foresaw (services/mind/mail.py)."""
import asyncio

from services.mind import mail


def test_an_unforeseen_break_blames_no_mailbox_and_tells_no_details(caplog):
    @mail._tool
    async def broken(args, ctx):
        raise KeyError('secret host db.internal')
    got = asyncio.run(broken({}, None))
    assert 'may be fine' in got['error'] and 'secret' not in str(got) and 'unavailable' not in str(got)
    assert 'broken broke (KeyError)' in caplog.text and 'secret' not in caplog.text
