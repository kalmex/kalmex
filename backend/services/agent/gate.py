"""The names of an outward chat action: its approval prefix and the hash of exactly its content."""
from __future__ import annotations

from services.agent import receipts as receipts_mod

def content_hash(tool: str, content: dict) -> str:
    """The name of exactly this action (services/agent/receipts.py `action_hash`: every receipt keeps it)."""
    return receipts_mod.action_hash(tool, content)
