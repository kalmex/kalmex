"""Facts, corrections and forgetting.

Kalmex keeps the facts people state in chat in one store, and every answer and every job reads it (services/mind/facts.py).
The AI picks the facts up in its own turn (its remember tool, no second model) and forgets them only from an approved card.
The rules:

  - what the owner says directly wins: authority owner 4, admin 3, member 2, pasted or forwarded text 1; a lower
    statement never replaces a higher one (it is kept as unconfirmed, for the owner to confirm or drop);
  - pasted or forwarded text, a member's price or policy, and another person's personal detail told second-hand
    wait for the owner or an admin (unconfirmed, never a value);
  - every fact keeps where and when it came from: the exact words, the message, the date and the author; the words
    must stand in the person's own message of that turn (the database checks it);
  - a correction replaces the old value: the AI is given only the value in force. The messages of the chat stay as they
    were written, the old value too;
  - a forget removes the fact and linked values, records model hide provenance, and removes the source message
    when its own author forgets; a chat card runs only with the person who approved it;
  - personal facts belong to their person (private like their chats); business facts to the business.

    services/stated_facts/terms.py     quotes, pasted text, the whole-word match used for recall
    services/stated_facts/store.py     who may see what
    services/stated_facts/provider.py  the agent's memory provider (services/agent/memory.py): recall and remember
    routers/facts.py                   the Facts window's API: list with origin, correct, forget, confirm

(services/facts.py is a different, older module: the computed business numbers such as revenue.)

Keeping facts has no rollout switch. The facts_when_asked flag is the business's choice of when a fact is kept.
"""
from __future__ import annotations

WHEN_ASKED_FLAG = 'facts_when_asked'


def _flag(key: str, workspace_id) -> bool:
    if not workspace_id:
        return False
    try:
        from services.feature_flags import flag_on
        return bool(flag_on(key, str(workspace_id)))
    except Exception:  # noqa: BLE001 - a flag that cannot be read is off
        return False


def mode(workspace_id) -> str:
    """'when_asked' (a fact is kept only when the person asks) | 'automatic' (stated facts are kept). There is no
    rollout switch: every business keeps facts. The registry's live fact: the `settings` key
    facts.mode of services/registry/stores.json. The Facts window shows it; the chat does not read it yet."""
    return 'when_asked' if _flag(WHEN_ASKED_FLAG, workspace_id) else 'automatic'
