"""The conversation's self-model, from fresh gate inputs (B5 P2-SPEC)."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import threading
import time

from services.agent import kinds, tools

DATA = Path(__file__).with_name('data')


def _data(name):
    return json.loads((DATA / name).read_bytes())


CONFIG = _data('abilities.json')
# the ability words live in en.json since B5 piece P3a took them in (P2-SPEC 3, CONTRACT 18.18 item 5)
WORDS = {k: v for k, v in _data('en.json').items() if k.startswith('ability.')}
# a tool a developer added is an ability of its own, named by its own label
for _spec in tools.CATALOG:
    if _spec.custom:
        CONFIG['abilities'].append({'key': _spec.ability, 'time_class': _spec.time_class})
        WORDS[f'ability.label.{_spec.ability}'] = _spec.label
PLANNED = _data('planned.json')


class LiveSources:
    async def permissions(self, ws):
        from services.agent import autonomy
        from services.supabase_client import get_supabase
        return await autonomy.ability_settings(ws, get_supabase())

    async def absent(self, ws, person, chat):
        from services.agent.connectors import for_workspace
        from services.agent import tool_context
        # no tool runs and no fact of the business is read here: which connections are missing (BR3's NO_BUSINESS)
        return await asyncio.to_thread(for_workspace(ws).absent,
                                       tool_context.build(ws, person, 'chat' if chat else '', availability_only=True))

    async def flags(self, ws):
        from services.feature_flags import flag_on
        return await asyncio.to_thread(lambda: {k: bool(flag_on(k, ws))
                                                for k in _data('abilities.json')['flags_read']})

    async def connections(self, ws):
        from services.auth import principal
        from services.registry import reads
        from services.tenancy import author_role_now, current_workspace

        def read():
            who = principal()
            scope = current_workspace()
            author = scope.person_id if scope else None
            same_author = who is not None and str(who.workspace_id) == ws and str(who.person_id) == str(author)
            role = who.role if same_author else author_role_now(ws, author)
            return reads.connections_accounts(None, ws, 'screen', role=role, person_id=author)

        return await asyncio.to_thread(read)

    async def owner(self, ws, person):
        from services.private_account_access import is_owner
        return await asyncio.to_thread(is_owner, ws, person)

    async def plan(self, ws):
        return None  # Billing has no plan source yet. Do not invent entitlements.


async def read_inputs(workspace_id, person_id, *, chat=True, sources=None):
    from services.tenancy import workspace_context
    src = sources if sources is not None else LiveSources()
    with workspace_context(workspace_id, person_id=person_id):
        permissions = (src.permissions(workspace_id) if hasattr(src, 'permissions') else
                       asyncio.gather(src.settings(workspace_id), src.paused(workspace_id)))
        (settings, paused), absent, flags, connections, plan = await asyncio.gather(
            permissions,
            src.absent(workspace_id, person_id, chat), src.flags(workspace_id),
            src.connections(workspace_id), src.plan(workspace_id))
        check_owner = getattr(src, 'owner', None)
        owner = bool(await check_owner(workspace_id, person_id)) if check_owner else False
    return {'owner': owner, 'modes': dict(settings['modes']), 'paused': bool(paused), 'absent': sorted(absent),
            'flags': {k: bool(flags[k]) for k in _data('abilities.json')['flags_read']},
            'connections': sorted([[r['id'], r['provider'], sorted(r.get('services') or []),
                                    _mail_state(r), r.get('updated_at')] for r in connections]),
            'accounts': connected_accounts(connections, owner=owner),
            'plan': plan, 'chat': bool(chat)}


ACCOUNTS_NOTE = ('When more than one account of a service is connected, name the account on every email or event '
                 'you show. When you ask which account, give these accounts as the options of the question.')


def connected_accounts(rows, owner: bool = True) -> dict:
    """Which accounts are connected, per service, from the connection rows the ability read already holds (no second
    read): {service: [account label]} for every service whose own state on the connection is connected, plus
    `needs_reconnecting` ({service: [account label]}) and `has_a_problem` for the accounts whose service is not
    connected (so "which accounts are connected" can name both), `new_calendar_blocks_go_to` (the one connection a
    calendar write uses, google_tools.write_to) and a short note when more than one account of a service is
    connected. For a person who is not an owner the rows are only the accounts they connected themselves, and
    `not_shown` says, in the one sentence the Connections window shows, that only an owner sees which accounts are
    connected: the same whether or not any exists. {} when nothing is connected and nothing is hidden. The one builder
    of the chat's context and the work's system text."""
    from services.connectors import store, use
    from services.connectors.google_tools import write_to
    out: dict = {}
    off: dict = {'needs_reconnecting': {}, 'has_a_problem': {}}
    for row in rows or ():
        label = store.called(row) or str(row.get('provider') or '').strip()
        for service in sorted(row.get('services') or ()):
            try:
                state = use.state(row, service)
            except Exception:  # noqa: BLE001 - an unknown provider or service is simply not listed
                continue
            if state == 'connected':
                if label not in out.setdefault(service, []):
                    out[service].append(label)
            else:
                lane = off['needs_reconnecting' if state == 'needs_reconnect' else 'has_a_problem'].setdefault(service, [])
                if label not in lane:
                    lane.append(label)
    out = {k: v for k, v in out.items() if v}
    target = write_to([r for r in rows if r.get('provider') == 'google'], 'calendar') if 'calendar' in out else None
    if target:
        out['new_calendar_blocks_go_to'] = store.called(target)
    if any(len(v) > 1 for k, v in out.items() if isinstance(v, list)):
        out['note'] = ACCOUNTS_NOTE
    out.update({k: v for k, v in off.items() if v})
    if not owner:
        out['not_shown'] = _data('en.json')['connected_accounts.owner_only']
    return out


class Rows(list):
    """The ability rows, carrying the connected accounts read with them (`accounts`)."""
    accounts: dict = {}


def _mail_state(row):
    """The state of the connection's mail service by its own scopes (base.service_state), the account's state when it
    holds no mail: what the read_email row's reconnect list reads."""
    from services.connectors import registry
    try:
        a = registry.adapter(row['provider'])
    except KeyError:
        return row.get('status')
    if 'mail' in (row.get('services') or []) and 'mail' in a.services:
        return a.service_state(row, 'mail')[0]
    return row.get('status')


def _owners_only():
    """The tools only the owner may use: the one table of the connected mailbox and calendar tools."""
    from services.connectors.google_tools import OWNER_TOOLS
    return OWNER_TOOLS


def _status(spec, inputs, config):
    """The only tool-status decision, in the gate's precedence order."""
    if spec.name in _owners_only() and not inputs.get('owner', False):
        return 'switched_off', 'owner_only', None
    if not spec.internal and inputs['modes'].get(spec.kind, kinds.KINDS[spec.kind].default) == kinds.OFF:
        return 'switched_off', 'mode_off', None
    if spec.name in inputs['absent']:
        if any(not inputs['flags'].get(f, False) for f in config['operator_flags'].get(spec.name, [])):
            return 'switched_off', 'operator_off', None
        if spec.name in config['connectable']:
            return 'needs_connection', 'not_connected', config['connectable'][spec.name]
        if spec.custom:
            return 'switched_off', 'not_set_up', None
        return 'planned', 'not_built', None
    if inputs['paused'] and spec.outward:
        return 'switched_off', 'paused', None
    return 'yes', None, None


def connection_tools(provider):
    """{service: [tool, ...]} for one provider: the tools a connection of that service makes live on this build, in
    catalog order, read from the abilities table only (`connectable`, `connection_extends` and
    `connection_services`). The Connections window lists a service only when it has a tool here, with one line per
    tool."""
    extends = CONFIG.get('connection_extends') or {}
    out = {}
    for spec in tools.CATALOG:
        if CONFIG['connectable'].get(spec.name) == provider or extends.get(spec.name) == provider:
            out.setdefault(CONFIG['connection_services'][spec.name], []).append(spec.name)
    return out


def connection_asks(provider, service):
    """The provider services a Connect of this row asks for: the row's own and its `connection_needs` (Gmail: mail
    and its reply drafts, one consent)."""
    return [service] + [n for n in (CONFIG.get('connection_needs') or {}).get(service, []) if n != service]


def _needs(names):
    """The conversation's needs table today (B5-P2's interim, read by the front prompt): a recipient for a tool that
    goes out to a recipient. A task's assignee is optional (dry run of 13 Dec: "Add a task" asked who it is for instead
    of showing its card). S18 - B6-P5 generates the table from the declared needs (`contract_needs`) and removes this."""
    return ['recipient'] if any(tools.BY_NAME[n].recipients and tools.BY_NAME[n].kind == 'send' for n in names) else []


def _tools_of(key):
    """The tools of an ability row: those whose ToolSpec names it, in catalog order (B6-P1, one source)."""
    return [t.name for t in tools.CATALOG if t.ability == key]


def derive(inputs):
    config = CONFIG
    words = WORDS
    definitions = [dict(r, tools=_tools_of(r['key'])) for r in config['abilities']] + \
        [dict(key=k, tools=[], time_class='instant') for k in config['builtins']] + PLANNED['rows']
    priority = {'never': 0, 'planned': 1, 'not_in_plan': 2, 'needs_connection': 3,
                'switched_off': 4, 'yes': 5}
    ways = {'owner_only': 'owner_only', 'not_connected': 'connect', 'mode_off': 'switch_on', 'paused': 'unpause',
            'operator_off': 'not_now', 'not_in_plan': 'upgrade', 'not_built': 'planned', 'never': 'never',
            'not_set_up': 'not_set_up'}
    rows = []
    for definition in definitions:
        names = definition.get('tools', [])
        if names:
            status, reason, connection = min((_status(tools.BY_NAME[n], inputs, config) for n in names),
                                             key=lambda value: priority[value[0]])
        else:
            status = definition.get('status', 'yes')
            reason = 'not_built' if status == 'planned' else ('never' if status == 'never' else None)
            connection = None
        key = definition['key']
        reconnect = []
        if status == 'needs_connection' and key == 'read_email':
            reconnect = [cid for cid, provider, services, state, _ in inputs.get('connections', [])
                         if provider == connection and 'mail' in services and state == 'needs_reconnect']
        rows.append({'key': key, 'label': words[f'ability.label.{key}'], 'status': status,
                     'reason_code': reason, 'way_forward_key': 'ability.way.' + ways[reason] if reason else None,
                     'no_referral': status in ('planned', 'never'), 'tools': list(names),
                     'time_class': definition['time_class'], 'needs': _needs(names), 'connection': connection,
                     **({'reconnect': reconnect} if reconnect else {})})
    return rows


def tool_facts():
    """The facts of every tool of an ability row, read from its ToolSpec and from nothing else (CONTRACT 8.1, O15).
    `needs` is the conversation's needs table today (`_needs`); `contract_needs` the needs the tool declares."""
    return {t.name: {'kind': t.kind, 'ability': t.ability, 'time_class': t.time_class, 'stop_point': t.stop_point,
                     'outputs': list(t.outputs), 'failures': dict(t.failures), 'needs': _needs([t.name]),
                     'contract_needs': [{'key': n.key, 'label_key': n.label_key, 'kind': n.kind, 'look': list(n.look),
                                         'ask': n.ask} for n in t.needs]}
            for t in tools.CATALOG if t.ability != tools.TURN}


def version(inputs):
    files = {name: sha256((DATA / name).read_bytes()).hexdigest()
             for name in ('abilities.json', 'planned.json', 'en.json')}
    catalog = json.dumps([(s.name, s.kind) for s in tools.CATALOG], separators=(',', ':')).encode()
    payload = {'inputs': inputs, 'files': files, 'catalog': sha256(catalog).hexdigest()}
    return sha256(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


class Cache:
    def __init__(self, ttl=60.0, clock=time.monotonic):
        self.ttl, self.clock = ttl, clock
        self._values = {}
        self._lock = threading.RLock()

    async def get(self, workspace_id, person_id, *, chat=True, sources=None):
        inputs = await read_inputs(workspace_id, person_id, chat=chat, sources=sources)
        key = (workspace_id, version(inputs))
        with self._lock:
            now = self.clock()
            self._values = {k: v for k, v in self._values.items() if now - v[0] < self.ttl}
            if key not in self._values:
                rows = Rows(derive(inputs))
                rows.accounts = deepcopy(inputs.get('accounts') or {})
                self._values[key] = (now, rows)
            return deepcopy(self._values[key][1])

    def invalidate(self, workspace_id=None):
        with self._lock:
            self._values = {k: v for k, v in self._values.items()
                            if workspace_id is not None and k[0] != workspace_id}


CACHE = Cache()


async def build(workspace_id, person_id, *, chat=True, sources=None):
    return await CACHE.get(workspace_id, person_id, chat=chat, sources=sources)


def _normal(value):
    return '_'.join(''.join(c if c.isalnum() else ' ' for c in value.lower()).split())


ALL = '*'          # the structural query for every row (B5-P3B DESIGN S9: an overview needs the whole list)


def lookup_ability(rows, query):
    if query == ALL:
        return {'known': True, 'rows': [{'key': r['key'], 'label': r['label'], 'status': r['status']} for r in rows]}
    if not isinstance(query, str) or not query.strip():
        return {'known': False, 'error': 'query_empty'}
    if len(query.strip()) > 200:
        return {'known': False, 'error': 'query_too_long'}
    query = _normal(query.strip())
    tokens = {t for t in query.split('_') if len(t) >= 4}
    matches = []
    for index, item in enumerate(rows):
        names = [item['key'], *item['tools']]
        if query and query in [_normal(n) for n in names + [item['label']]]:
            score = 100
        else:
            score = len(tokens & {t for n in names for t in _normal(n).split('_') if len(t) >= 4})
        if score:
            matches.append((-score, index, item))
    return {'known': True, 'rows': deepcopy([x[2] for x in sorted(matches)[:5]])} if matches else {'known': False}


def row(rows, key):
    return next((deepcopy(r) for r in rows if r['key'] == key), None)


SCREENS = _data('local_guide.json')['screens']


CUES = _data('local_guide.json')['window_cues']


def _says(text, cues, name):
    """Does the normalised `text` hold one of `cues` (a phrase), and, with `name`, one of the cues right before it
    (words between them: only "the")?"""
    if name is not None:
        return any(f' {c} {name} ' in text or f' {c} the {name} ' in text for c in cues)
    return any(f' {c} ' in text for c in cues)


def window_note(question, screen=None, answer=None):
    """A destination comes only from the shipped guide, never from a model URL. `window`: a plain link to a window, not
    the local model's guide. The button stands only when it is needed: the whole message is the window's
    name; or the person asked where or how to change something and named the window; or the answer tells them to go
    there ("Open <window>"). A window named in passing (compared, quoted, read from) gets none; the cues are data
    (local_guide.json `window_cues`)."""
    query = ' ' + _normal(question).replace('_', ' ') + ' '
    if not screen:
        asked = _says(query, CUES['ask'], None)
        told = ' ' + _normal(answer or '').replace('_', ' ') + ' '
        matches = []
        for k, info in SCREENS.items():
            name = _normal(info['name']).replace('_', ' ')
            if _normal(question) == _normal(info['name']) or (asked and f' {name} ' in query):
                matches.append(k)
        matches = matches or [k for k, info in SCREENS.items()
                              if _says(told, CUES['go'], _normal(info['name']).replace('_', ' '))]
        screen = max(matches, key=lambda k: len(SCREENS[k]['name']), default=None)
    if screen in SCREENS:
        entry = SCREENS[screen]
        return {'key': 'local.guide', 'screen': screen, 'label': entry['name'], 'where': entry['where'],
                'window': True}


def features(rows):
    """The guide, the askable registry and the caller's live tool permissions."""
    from services.registry import look
    from services.ai import local_guide
    guide = local_guide.guide()
    services = ', '.join(local_guide.connectable())
    for key, screen in SCREENS.items():
        yield dict(name=screen['name'], purpose=screen['what'].format(services=services),
                   mode='open', screen=key, needs=screen['needs'])
    for key in look.askable():
        yield dict(name=key, purpose=look.words()['items'][key], mode='do')
    for row in rows:
        detail = guide['abilities'].get(row['key'], {})
        yield dict(name=row['label'], purpose=detail.get('what') or row['label'],
                   mode='do' if row['status'] == 'yes' else 'only you',
                   status=row['status'], tools=row.get('tools', []))
