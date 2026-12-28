"""The facts a person's chat is given, read as the chat reads them (services/mind/facts.py)."""
from __future__ import annotations

from datetime import date


def facts_of(client, ws, person_id) -> list[dict]:
    from services.mind import facts
    return [{'what': r['label'], 'value': r['value'], **({'from': str(r['valid_from'])} if r.get('valid_from') else {})}
            for r in facts.read(client, ws, person_id, date.today())]


def facts_text(client, ws, person_id) -> str:
    from services.mind import facts
    return facts.block(facts.read(client, ws, person_id, date.today()), person_id, 'UTC')
