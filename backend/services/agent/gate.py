"""The names of an outward chat action: its approval prefix, the hash of exactly its content, the payload of its approval
card and the check for an earlier attempt that was not confirmed.

The older agent runtime's `Gate` class (every tool call of the agent passed it) was removed in S18.330: nothing in the
shipped backend built one. It stays retrievable at the tag `dead-code-before-cut`.
"""
from __future__ import annotations

from services.agent import receipts as receipts_mod

APPROVAL_PREFIX = 'agent.'


def content_hash(tool: str, content: dict) -> str:
    """The name of exactly this action (services/agent/receipts.py `action_hash`: every receipt keeps it)."""
    return receipts_mod.action_hash(tool, content)


def approval_payload(tool: str, content: dict, *, repeats: dict | None = None,
                     recipients: list | None = None) -> dict:
    """What an approval card keeps. `repeats`: the earlier receipt of exactly this action whose
    result was not confirmed (its id and its key); the approved repeat is carried out with that receipt's key, so a
    provider that takes an idempotency key does it once. `recipients`: the card's recipient list (services/agent/
    card_recipients.py): each value exactly as the action sends it, with where the person's words have it."""
    return {'tool': tool, 'content': content, 'content_hash': content_hash(tool, content),
            **({'repeats': repeats} if repeats else {}),
            **({'recipients': recipients} if recipients else {})}


def unconfirmed_before(earlier) -> dict:
    """content hash -> the newest earlier receipt of exactly that action that may have happened and is not confirmed
    (unknown, handed over, still in flight), unless a later receipt of the same action says it was sent or done
    since. `earlier`: receipts as the store tells them, oldest first (for one action: `store.same_action`, asked of
    the database). The one answer to "may it have happened" decides (services/agent/receipts.py `happened`)."""
    out: dict[str, dict] = {}
    for r in earlier or ():
        digest = receipts_mod.hash_of(r)
        if digest is None:
            continue
        said = receipts_mod.told(r)
        how = receipts_mod.happened(said)
        if how == 'unconfirmed':
            out[digest] = {'receipt_id': r.get('id'), 'key': r.get('key'), 'action': r.get('action'),
                           'what': r.get('summary'), 'at': r.get('updated_at') or r.get('created_at'),
                           'outcome': said.outcome}
        elif how == 'confirmed':
            out.pop(digest, None)
    return out
