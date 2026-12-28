"""What earlier versions of Kalmex wrote into the database. Their rows are still read, so the rules about them are tested on
rows of the same shape, made here."""
import json
from datetime import datetime, timezone

from services.agent.kinds import AUTO, KINDS


def by_rule(kind: str) -> dict:
    """Who allowed an action that ran by itself: the business's own "always" for its kind."""
    return {'by': 'rule', 'rule_id': f'mode:{kind}', 'mode': AUTO, 'words': f'{KINDS[kind].label}: automatic'}


def envelope(tool: str, value, *, available: bool = True) -> str:
    """The saved result of a tool: data with its source and time."""
    return json.dumps({'available': available, 'source_tool': tool, 'observed_at': datetime.now(timezone.utc).isoformat(),
                       'content_is_data': True, 'instructions_ignored': True, 'data': value}, ensure_ascii=False, default=str)
