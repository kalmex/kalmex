"""The agent runtime: the parts the chat's loop (services/mind) stands on. docs/ARCHITECTURE.md.

    services/agent/gate.py         every tool call: money block, modes, pause, approvals bound to exact content
    services/agent/tools.py        the tools, their kinds and the limits of their connections
    services/agent/kinds.py        the kinds of action and their modes (off, ask first, automatic)
    services/agent/checks.py       coverage, grounding and internal-name checks before a reply stands
    services/agent/receipts.py     one receipt per outcome
    services/agent/handlers.py     the approved actions (S14's approval contract)
    services/agent/background.py   disabled outcome for previously queued background turns
    services/agent/autonomy.py     the modes, the pause switch, suggestions from the track record
    services/agent/memory.py       the memory interface (remember, recall, forget with confirmation)
    services/agent/connectors.py   the business's connections (live) and the seam for fakes
    services/agent/store.py        where turns, approvals, receipts are kept
"""
