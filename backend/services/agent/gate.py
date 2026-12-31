"""The names of an outward chat action: its approval prefix, the hash of exactly its content, the payload of its approval
card and the check for an earlier attempt that was not confirmed.
"""
from __future__ import annotations

from services.agent import receipts as receipts_mod

APPROVAL_PREFIX = 'agent.'


def content_hash(tool: str, content: dict) -> str:
    """The name of exactly this action (services/agent/receipts.py `action_hash`: every receipt keeps it)."""
    return receipts_mod.action_hash(tool, content)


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
