"""The parts the chat's loop (services/mind) stands on. docs/ARCHITECTURE.md.

    services/agent/gate.py          the name of exactly one action, which its approval is bound to
    services/agent/kinds.py         the kinds of action and their modes (off, ask first, automatic)
    services/agent/receipts.py      one receipt per outcome
    services/agent/autonomy.py      the modes and the pause switch
    services/agent/connectors.py    what an approved card does outside the chat's own tables
    services/agent/custom_tools.py  the tools a developer adds
    services/agent/store.py         where receipts are kept
"""
