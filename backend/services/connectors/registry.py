"""The providers a business can connect. A new provider is one adapter added here."""
from __future__ import annotations

from services.connectors.base import ConnectionAdapter
from services.connectors.google import GoogleAdapter

ADAPTERS: dict[str, ConnectionAdapter] = {a.provider: a for a in (GoogleAdapter(),)}


def adapter(provider: str) -> ConnectionAdapter:
    a = ADAPTERS.get(str(provider or ''))
    if a is None:
        raise KeyError(f'{provider!r} is not a provider Kalmex can connect')
    return a


def live_services(provider: str) -> dict[str, list[str]]:
    """{service: [tool, ...]}: the provider's services that give Kalmex at least one live tool on this build, each with
    those tools, from the abilities table (services/brain/abilities.py `connection_tools`, the one home of which tool
    a connection makes live). A service with no live tool is not offered."""
    from services.brain.abilities import connection_tools
    a = adapter(provider)
    found = connection_tools(a.provider)
    return {key: found[key] for key in a.services if found.get(key)}


def providers(rows: list | None = None, modes: dict | None = None, setup: bool = False) -> list[dict]:
    """For the Connections window: every provider by its key (the screen draws every name from its words file by
    key), whether this server has its app set up, and the services it can connect on this build, each with:
    `tools`, the live tools it gives Kalmex (the abilities table); `read_only`, no tool of it acts outward;
    `serves`, 'owner' when its tools read for the business's owners only (private_account_access, the door they run
    through), else 'everyone'; `reads`, the ids of the business's connections (`rows`, the store's order) its tools
    read, and `writes`, the one an acting tool of it writes to (None when it has no acting tool or no connection),
    each from the rule the tools themselves run by (google_tools.read_from and write_to); `asks`, the provider
    services its Connect asks for; `modes`, for each tool of it that acts, how the business's settings let it act
    now (ask, auto or off: the tool's kind in `modes`, the settings' modes, kinds.effective_modes), so its line says
    what the tool does under that setting (S23 - CONNECTIONS-LIST fix 3, L7). Never a name, a label or the server's own reason in words (S18 -
    CONNECTIONS-PROVIDER-NAMES; S23 - CONNECTIONS-LIST fixes 1 and 2: the window draws only lines that are true for
    this person and this account). `setup`: for whoever may change it, what the page needs that brings the business's own
    app on an own server (GoogleAdapter.setup)."""
    from services.agent import kinds, tools
    from services.brain.abilities import connection_asks
    from services.connectors import google_tools
    from services.private_account_access import OWNER_ONLY_SERVICES
    effective = kinds.effective_modes(modes)
    out = []
    for a in ADAPTERS.values():
        ok, _ = a.configured()
        mine = [r for r in (rows or []) if r.get('provider') == a.provider]
        services = []
        for key, names in live_services(a.provider).items():
            acting_tools = [n for n in names if tools.BY_NAME[n].outward]
            acting = bool(acting_tools)
            # the permission an acting tool writes by (a send: the drafts one), else the service's own
            wrote_by = next((google_tools.WRITES[n] for n in acting_tools if n in google_tools.WRITES), key)
            target = google_tools.write_to(mine, wrote_by) if acting else None
            services.append({'key': key, 'tools': names, 'read_only': not acting,
                             'serves': 'owner' if key in OWNER_ONLY_SERVICES else 'everyone',
                             'reads': [str(r['id']) for r in google_tools.read_from(mine, key)],
                             'writes': str(target['id']) if target else None,
                             'asks': connection_asks(a.provider, key),
                             'modes': {n: effective[tools.BY_NAME[n].kind] for n in names if tools.BY_NAME[n].outward}})
        out.append({'provider': a.provider, 'configured': ok, 'revocable': a.revocable, 'services': services,
                    **({'setup': made} if setup and (made := getattr(a, 'setup', lambda: None)()) else {})})
    return out
