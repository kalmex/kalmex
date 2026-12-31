"""When a provider that refuses requests for now takes them again, read from its own words."""
import re
from datetime import datetime

_REGAIN = re.compile(r'regain access (?:on|at|after) (\d{4}-\d{2}-\d{2})(?:(?:\s+at\s+|T)(\d{1,2}:\d{2}))?', re.I)


def resume_at_of(text: str) -> datetime | None:
    """The moment a provider's own words say it takes requests again, in UTC, else None."""
    m = _REGAIN.search(text or '')
    if not m:
        return None
    try:
        return datetime.fromisoformat(f'{m.group(1)}T{(m.group(2) or "00:00").zfill(5)}:00+00:00')
    except ValueError:
        return None
