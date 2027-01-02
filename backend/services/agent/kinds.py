"""The kinds of action the agent takes, and what each may be set to.

Every tool has one kind. The business sets a mode per kind (off, ask first, automatic) in its agent settings
(table kalmex_agent_settings, changed by owners and admins only); one switch pauses everything. Defaults: anything
that deletes or changes the business's records starts at "ask first"; reading and drafting are automatic, and may only be that or
off: nobody wants a card before each look (services/mind/tools.py holds them, and names the kind of each tool).
A kind is listed here only while a tool has it (services/mind/tools.py): there is no pay, money or schedule kind,
and a mode stored earlier for one of them is read and ignored (effective_modes). `post` is the kind of the acting
tools a developer added (services/agent/custom_tools.py), listed only when there is one: off or ask first, never
automatic. `send` (an e-mail that leaves the business) is never automatic: only off and ask first, so a stored "auto" is
read as the default.
"""
from __future__ import annotations

from dataclasses import dataclass

from services.agent import custom_tools

OFF, ASK, AUTO = 'off', 'ask', 'auto'
MODES = (OFF, ASK, AUTO)


@dataclass(frozen=True)
class Kind:
    key: str
    default: str
    modes: tuple
    outward: bool          # it leaves Kalmex or changes the business's own systems: an approval card first
    label: str             # English label of the settings screen (the screen translates by key)
    # the card of an action of this kind may offer "always allow": a kind that never leaves the business and
    # never moves money. The one place this is decided: the backend sends it with the card, the screen never decides
    standing: bool = False


KINDS: dict[str, Kind] = {k.key: k for k in (
    Kind('read', AUTO, (OFF, AUTO), False, 'Read mail, the calendar, tasks, customers and the web'),
    Kind('draft', AUTO, (OFF, AUTO), False, 'Draft mails, pictures and documents'),
    Kind('record', ASK, MODES, True, 'Change records (tasks, calendar blocks, customers)', standing=True),
    Kind('delete', ASK, MODES, True, 'Delete saved facts'),
    Kind('send', ASK, (OFF, ASK), True, 'Send e-mail'),
)}
if any(t.does == custom_tools.ACTS for t in custom_tools.TOOLS):
    KINDS['post'] = Kind('post', ASK, (OFF, ASK), True, 'Use the tools you added')


def default_modes() -> dict[str, str]:
    return {k.key: k.default for k in KINDS.values()}


def effective_modes(stored: dict | None) -> dict[str, str]:
    """The stored modes over the defaults; anything not allowed for its kind falls back to the default."""
    out = default_modes()
    for key, value in (stored or {}).items():
        kind = KINDS.get(key)
        if kind is not None and value in kind.modes:
            out[key] = value
    return out


def off(ctx, key: str) -> bool:
    """Whether the business switched this kind off, as its settings stood when the message came (`ctx.modes`, services/mind/context.py)."""
    return (getattr(ctx, 'modes', None) or {}).get(key) == OFF


def check_change(key: str, mode: str) -> None:
    kind = KINDS.get(key)
    if kind is None:
        raise ValueError(f'unknown kind of action {key!r}')
    if mode not in kind.modes:
        raise ValueError(f'{kind.label}: {mode!r} is not allowed (choose from {", ".join(kind.modes)})')
