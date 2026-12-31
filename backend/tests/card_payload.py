"""What an approval card keeps, for tests that put a card up without a turn."""
from services.agent.gate import content_hash


def approval_payload(tool, content, *, repeats=None):
    return {'tool': tool, 'content': content, 'content_hash': content_hash(tool, content),
            **({'repeats': repeats} if repeats else {})}
