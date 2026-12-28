"""One answer for a chat item that cannot be opened (S14 - CHAT-TRASH-LAND-FIX, check M3; rules 6 and 17).

A chat item is a row of a table whose rows belong to a chat: the tables the chat trash's restrictive read policies
cover (supabase/migrations/20261213090700_chat_trash_row_policies.sql, `chat_trash_select`), as far
as a route names one by id (services/auth.py OBJECT_RULES). Every route that names one answers a missing item with the
one outcome below and never with words of its own: the workspace gate when the person may not read the row (another
business, no such row, or its chat in the trash), and the route itself through `unavailable()` for anything it finds
missing later. The same answer for everyone, so it says nothing about a row the person may not see (whose chat is in
the trash, or whether it ever existed). The screens draw it with the one register line (frontend
lib/chatOutcome.js, components/ChatOutcome.jsx); a screen that knows the chat itself (the chat screen, History's
?thread= view) says more from the person's own Trash.

Guard: backend/tests/test_chat_item_outcome.py finds every such route from the app and OBJECT_RULES (never a list).
"""
from __future__ import annotations

from services.refusals import Refused

UNAVAILABLE = 'unavailable'

# the tables of OBJECT_RULES whose rows belong to a chat (the guard test reads the policies and holds this set equal)
CHAT_ITEM_TABLES = frozenset({
    'kalmex_chat_approvals', 'kalmex_chat_directory', 'kalmex_chat_results',
    'kalmex_chat_turns', 'kalmex_conversation_sources', 'kalmex_requests',
    'kalmex_stated_facts',
})


def is_chat_item(table: str) -> bool:
    return table in CHAT_ITEM_TABLES


def unavailable() -> Refused:
    """The one 404 of a chat item a route cannot give: `unavailable`."""
    return Refused(404, UNAVAILABLE)
