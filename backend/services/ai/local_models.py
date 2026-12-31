"""A model on the owner's own computer, Core 0.

    from services.ai import local_models
    found = await local_models.detect('http://127.0.0.1:11434/v1')     # the Models window's Detect
    result = await local_models.test(address, 'local:qwen3:8b', workspace_id=ws)   # its Test button
    answer = await local_models.complete(request, setup=setup, workspace_id=ws, feature='draft')

The one path every local call takes (the model router's chat and writing jobs, the Test button, the
compatible endpoint on the business's own machine, services/ai/compat.py):

1. a model the runtime marks as cloud is refused (the free lane never quietly becomes someone else's paid
   cloud; data local_models.json cloud_pattern);
2. the address is checked: only on a self-hosted install (KALMEX_SELF_HOSTED_LOCAL_MODELS=1), only loopback and
   private addresses, through the existing address guard (services/urlguard.py: no metadata, no
   link-local, no credentials or key in the address; the call goes to the address that was checked, never
   resolved again, no redirects). A hosted server can never be pointed at a private network;
3. one usage ledger row is reserved for the business, provider 'local', cost 0: when it cannot be written,
   nothing is sent (LedgerUnavailable), so "what did this cost" stays complete;
4. the call (services/ai/client.py with services/ai/local_adapter.py, streamed or not, tools included);
5. the row is settled at 0 USD, basis measured, with the units the server reported.

The conversation (Core 0 only): a person's own model answers
their chats when it passed the check of services/ai/local_check.py (the pass is sealed with the vault's master key,
bound to the model, its digest, the address and the version of the case set), they switched it on and their role still
allows it. services/ai/selection.resolve asks `chat_choice` first; `stream` is the one streamed call of the chat, over
the same address check and cloud refusal; the usage ledger row of the chat's calls is the writer's own
(services/mind/money.py, provider 'local', 0 USD).

Settings (a computer serves only the person who set it up, for their own requests):
the address, the chosen model and the job types that person runs on it are
one row of public.kalmex_local_models per person and business, read and written with that person's own token;
the row rules let nobody else see or change it (no other member, admin or owner). The row serves its person only
while they still hold a role that may set one up (owner or admin), checked on every request: demoted,
their requests take the normal route and the block says so; promoted back, it works again. An optional key (a
llama.cpp server started with --api-key) is that person's too: sealed by the backend with the vault's master key in
public.kalmex_local_model_keys (only that person's row is visible to them, and only the server's master key opens
it), write-only through the API (shown as set or not set, never read back), opened on the server only for that
person's own call. It was given for one server: with another address it goes, and is asked for again only when the new
server refuses to answer without one. Logs carry no prompt, no answer, no address and no key.
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import hashlib
import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import httpx

from services.ai.errors import ProviderError
from services.ai.local_adapter import GATE, OLLAMA, PREFIX, kalmex_id, wire_name
from services.ai.sealed import word_count
from services import urlguard

logger = logging.getLogger('kalmex.ai.local')
DATA_PATH = Path(__file__).with_name('local_models.json')
TABLE = 'kalmex_local_models'
KEY_TABLE = 'kalmex_local_model_keys'
MAX_KEY = 4000
# the longest model id ('local:' and the name) every step takes: the job type choice, the request log and the usage
# ledger hold 120 characters; a longer name is listed without a Use button
MODEL_ID_MAX = 120
DETECT_SECONDS = 4.0
TEST_FEATURE = 'local_model_test'
# a local model reads its prompt slowly on an ordinary computer (up to minutes when cold)
FIRST_WORD_SECONDS = 300.0


@lru_cache(maxsize=1)
def data() -> dict:
    return json.loads(DATA_PATH.read_text(encoding='utf-8'))


DEFAULT_ADDRESS = data()['default_address']
DOCKER_ADDRESS = data()['docker_address']      # the second default: Kalmex in Docker, the model server on the host


class Refused(ValueError):
    """A local address or model that may not be used. `code`: not_self_hosted, public, cloud, or the address
    guard's own code (bad_scheme, credentials, query, key_in_url, no_host, unresolved, private, link_local,
    metadata, unspecified)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class LedgerUnavailable(ProviderError):
    """The usage ledger row of a local call could not be written: nothing was sent."""
    kind = 'ledger_unavailable'


@dataclass(frozen=True)
class Setup:
    """One person's local model in one business: the address of the server on their computer, the model chosen
    there ('' none yet), whether they switched it on for their chats and whether a reply may continue on the cloud
    model when it does not answer (both off until they say so), and the pass of the check of that exact model (opened
    on the server; None: none, or one that cannot be read)."""
    address: str
    model: str = ''
    allowed: bool = True       # the person still holds a role that may set one up (checked on every request)
    chat_on: bool = False
    cloud_fallback: bool = False
    passed: dict | None = None
    check_run: dict | None = None     # the check that was running when last written (state, model, started), or None


def _plain_run(value) -> dict | None:
    return {k: value.get(k) for k in ('state', 'model', 'started')} if isinstance(value, dict) and value.get('state') == 'running' else None


def self_hosted() -> bool:
    return urlguard.self_hosted()


# ------------------------------------------------------------------ the address and the model name

def check_address(url: str, *, resolver=None) -> urlguard.Target:
    """The checked address a local call connects to: the shared guard's rule for a model on the business's own
    machine (urlguard.resolve with local_card: self-hosted only, every resolved address loopback or private,
    Docker's host name accepted on those terms). Raises Refused."""
    try:
        return urlguard.resolve(url, local_card=True, resolver=resolver)
    except urlguard.UnsafeUrl as exc:
        raise Refused(exc.code, str(exc)) from None


def is_cloud(name: str) -> bool:
    """A model the runtime serves from someone else's cloud (Ollama names them with a cloud tag)."""
    return re.search(data()['cloud_pattern'], wire_name(str(name or '')).lower()) is not None


def license_of(name: str) -> dict:
    """The license table's entry for a model name: offered by default only with an allowed license."""
    plain = wire_name(str(name or '')).lower()
    for entry in data()['licenses']:
        if re.search(entry['pattern'], plain):
            return {'license': entry['license'], 'family': entry['family'], 'sources': list(entry['sources']),
                    'verified': entry['verified'], 'license_checked': True,
                    'offered': entry['license'] in data()['allowed_licenses']}
    return {'license': '', 'family': '', 'sources': [], 'verified': False, 'license_checked': False, 'offered': False}


def model_view(name: str) -> dict:
    plain = wire_name(name)
    return {'id': kalmex_id(plain), 'name': plain, 'usable': len(kalmex_id(plain)) <= MODEL_ID_MAX, **license_of(plain)}


def sort_models(names) -> dict:
    """The server's models as the window lists them: offered by default, other models on this computer, and
    how many cloud models were left out."""
    plain = sorted({wire_name(str(n)) for n in names if str(n or '').strip()})
    cloud = [n for n in plain if is_cloud(n)]
    views = [model_view(n) for n in plain if n not in cloud]
    return {'models': [v for v in views if v['offered']], 'other': [v for v in views if not v['offered']],
            'count': len(views), 'cloud_left_out': len(cloud)}


# ------------------------------------------------------------------ one person's setting

def requesting_person() -> str | None:
    """The signed-in person of this request; None in a job or a script (no person: no local model)."""
    try:
        from services.auth import principal
        who = principal()
        return str(who.person_id) if who and who.person_id else None
    except Exception:  # noqa: BLE001
        return None


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


def may_set_up() -> bool:
    """The requesting person holds a role that may set up a local model (owner or admin), as the gate sees it now."""
    try:
        from services.auth import principal
        who = principal()
        return bool(who and who.has_role('admin'))
    except Exception:  # noqa: BLE001
        return False


def setup_of(workspace_id: str, person_id: str | None = None) -> Setup | None:
    """The requesting person's own local model in this business, or None (no person, or none set up). Read with
    the person's own token: the row rules return only their own row."""
    person = person_id or requesting_person()
    if not person or not workspace_id:
        return None
    from services.supabase_client import get_supabase
    rows = (get_supabase().table(TABLE).select('address,model,chat_on,cloud_fallback,check_pass,check_run')
            .eq('user_id', str(workspace_id)).eq('person_id', person).limit(1).execute().data or [])
    if not rows or not rows[0].get('address'):
        return None
    row = rows[0]
    return Setup(str(row['address']), kalmex_id(row['model']) if row.get('model') else '',
                 allowed=may_set_up(), chat_on=bool(row.get('chat_on')), cloud_fallback=bool(row.get('cloud_fallback')),
                 passed=opened_pass(workspace_id, person, row.get('check_pass')), check_run=_plain_run(row.get('check_run')))


def _write(workspace_id: str, person: str, values: dict) -> None:
    from services.supabase_client import get_supabase
    db = get_supabase()
    values = {**values, 'updated_at': _now()}
    changed = (db.table(TABLE).update(values).eq('user_id', str(workspace_id)).eq('person_id', person)
               .execute().data or [])
    if not changed:
        db.table(TABLE).insert({'user_id': str(workspace_id), 'person_id': person, 'address': values.get('address', ''),
                                'model': values.get('model', ''), 'updated_at': values['updated_at']}).execute()


def save(workspace_id: str, address: str, model: str, person_id: str | None = None) -> Setup:
    """Store the person's own address and chosen model (their token; the row rules let only them, and only as an
    owner or admin). The caller checked both first (routers/ai_models.py). Another address or model is another
    thing to check: the switch for the chats goes off with it and its pass is dropped (a pass is also bound to the
    address and the model it was given for, so a row changed by any other road is locked the same way). The stored key
    was given for the server at the old address: it goes before the new address stands, so no other server ever gets it."""
    person = person_id or requesting_person()
    if not person:
        raise Refused('no_person', 'a local model belongs to a signed-in person')
    plain = wire_name(model) if model else ''
    address = address.strip().rstrip('/')
    before = setup_of(workspace_id, person)
    values = {'address': address, 'model': plain}
    if before is None or before.address != address or before.model != (kalmex_id(plain) if plain else ''):
        values.update(chat_on=False, check_pass=None)
    if before is not None and before.address != address:
        remove_key(workspace_id, person)
    _write(workspace_id, person, values)
    return setup_of(workspace_id, person) or Setup(address, kalmex_id(plain) if plain else '')


def set_switch(workspace_id: str, *, chat_on: bool | None = None, cloud_fallback: bool | None = None,
               person_id: str | None = None) -> Setup:
    """The two switches of the Local model block (their own token). "Use it for everything" is the person's own choice
    (advise, do not lock; the 30 cases are advice only); the cloud fallback is free to set."""
    person = person_id or requesting_person()
    setup = setup_of(workspace_id, person) if person else None
    if setup is None or not setup.model:
        raise Refused('not_set_up', 'set up a model on your computer first')
    values: dict = {}
    if chat_on is not None:
        if chat_on and not facts_of(setup, workspace_id, person).reachable:
            raise Refused('local_failed', 'the model server does not answer, so it cannot be used for everything')
        values['chat_on'] = bool(chat_on)
    if cloud_fallback is not None:
        values['cloud_fallback'] = bool(cloud_fallback)
    if values:
        _write(workspace_id, person, values)
    return setup_of(workspace_id, person) or setup


def remove(workspace_id: str, person_id: str | None = None) -> None:
    """The person removes their own local model (and its key with it). Allowed in every role: it is theirs."""
    person = person_id or requesting_person()
    if not person:
        return
    from services.supabase_client import get_supabase
    (get_supabase().table(TABLE).delete(returning='minimal').eq('user_id', str(workspace_id)).eq('person_id', person)
     .execute())


def _key_name(person: str) -> str:
    from services import vault
    return vault.OWN_KEY_PREFIX + person          # binds the sealed value to its person (and, by the vault, its business)


def key_set(workspace_id: str, person_id: str | None = None) -> bool:
    """Whether the person's own key is set (never the key)."""
    person = person_id or requesting_person()
    if not person:
        return False
    from services.supabase_client import get_supabase
    rows = (get_supabase().table(KEY_TABLE).select('person_id').eq('user_id', str(workspace_id)).eq('person_id', person)
            .limit(1).execute().data or [])
    return bool(rows)


class KeyRefused(ValueError):
    """A key that cannot be stored; `code` only, never the value."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def readable_key(value) -> str:
    """The key as it is stored, or KeyRefused."""
    if not isinstance(value, str) or not value.strip():
        raise KeyRefused('empty')
    value = value.strip()
    if len(value) > MAX_KEY:
        raise KeyRefused('too_long')
    return value


def set_key(workspace_id: str, value, person_id: str | None = None) -> None:
    """Store (or replace) the person's own key, sealed on the server. The value is never logged or returned."""
    from services import vault
    from services.supabase_client import get_supabase
    person = person_id or requesting_person()
    if not person:
        raise KeyRefused('no_person')
    value = readable_key(value)
    if setup_of(workspace_id, person) is None:
        raise KeyRefused('not_set_up')
    sealed = vault.encrypt(str(workspace_id), _key_name(person), value)
    values = {'ciphertext': sealed['ciphertext'], 'nonce': sealed['nonce'], 'key_id': sealed['key_id'], 'updated_at': _now()}
    db = get_supabase()
    if key_set(workspace_id, person):
        (db.table(KEY_TABLE).update(values, returning='minimal').eq('user_id', str(workspace_id)).eq('person_id', person)
         .execute())
    else:
        db.table(KEY_TABLE).insert({'user_id': str(workspace_id), 'person_id': person, **values},
                                   returning='minimal').execute()
    vault._remember(workspace_id, value, _key_name(person))    # masked in log lines and this business's answers


def remove_key(workspace_id: str, person_id: str | None = None) -> None:
    person = person_id or requesting_person()
    if not person:
        return
    from services import vault
    from services.supabase_client import get_supabase
    (get_supabase().table(KEY_TABLE).delete(returning='minimal').eq('user_id', str(workspace_id))
     .eq('person_id', person).execute())
    vault._unmask(workspace_id, _key_name(person))


def _key(workspace_id: str, person: str | None = None) -> str:
    """The requesting person's own key, opened on the server for their own call ('' when none). Never logged."""
    person = person or requesting_person()
    if not person or not workspace_id:
        return ''
    try:
        from services import vault
        from services.supabase_client import get_supabase
        rows = (get_supabase().table(KEY_TABLE).select('ciphertext,nonce,key_id').eq('user_id', str(workspace_id))
                .eq('person_id', person).limit(1).execute().data or [])
        sealed = rows[0] if rows else None
        if not isinstance(sealed, dict) or not sealed.get('ciphertext'):
            return ''
        value = vault.decrypt(str(workspace_id), _key_name(person), sealed)
        vault._remember(workspace_id, value, _key_name(person))
        return value
    except Exception as exc:  # noqa: BLE001 - no readable key: the server is asked without one
        logger.warning('the key of a local model server could not be opened (%s)', type(exc).__name__)
        return ''


# ------------------------------------------------------------------ the usage ledger

@dataclass
class Row:
    entry: object
    units: dict = field(default_factory=dict)

    def measured(self, usage, started: float):
        self.units = {'input_tokens': int(usage.input_tokens), 'output_tokens': int(usage.output_tokens),
                      'seconds': round(time.monotonic() - started, 3)}


def _reserve(model: str, workspace_id: str, feature: str | None):
    from services.tenancy import current_workspace_id, workspace_context
    from services.usage import ledger
    tags = {'optional': False}          # costs nothing: never paused at the cap
    if feature:
        tags['feature'] = feature

    def reserve():
        return ledger.reserve(provider='local', model=wire_name(model), estimate=0.0, input_estimate=0.0, tags=tags)
    if str(current_workspace_id() or '') == workspace_id:
        return reserve()
    with workspace_context(workspace_id):
        return reserve()


def _settle(row: Row, reason: str):
    from services.usage import ledger
    try:
        ledger.settle(row.entry, cost=0.0, basis='measured', units=row.units, reason=reason)
    except Exception as exc:  # noqa: BLE001 - the reservation expires at its 0 USD estimate
        logger.warning('local usage row not settled (%s); it expires at 0', type(exc).__name__)


@contextlib.asynccontextmanager
async def ledger_row(model: str, *, workspace_id: str, feature: str | None = None):
    """One ledger row around one local call, reserved before it is sent. Raises LedgerUnavailable (nothing sent)."""
    ws = str(workspace_id or '')
    if not ws:
        raise LedgerUnavailable('a local call needs a business to write its usage row; nothing was sent',
                                provider='local', model=model)
    try:
        entry = await asyncio.to_thread(_reserve, model, ws, feature)
    except Exception as exc:  # noqa: BLE001
        logger.warning('local usage row not reserved (%s): the local call is not sent', type(exc).__name__)
        raise LedgerUnavailable('the usage ledger could not be written; nothing was sent', provider='local',
                                model=model) from None
    if entry is None or str(getattr(entry, 'workspace_id', '')) != ws:
        raise LedgerUnavailable('the usage ledger could not be written; nothing was sent', provider='local',
                                model=model)
    row = Row(entry)
    try:
        yield row
    except Exception as exc:
        await asyncio.to_thread(_settle, row, f'local call failed ({getattr(exc, "kind", type(exc).__name__)})')
        raise
    except BaseException:
        _settle(row, 'local call stopped')
        raise
    await asyncio.to_thread(_settle, row, '')


# ------------------------------------------------------------------ what the server says about its models

def chat_data() -> dict:
    """The conversation's limits and Ollama options (services/ai/models.json, provider local, `chat`): data."""
    from services.ai import catalog
    return catalog.provider_config('local')['chat']


@dataclass(frozen=True)
class Facts:
    """What a model server said about itself: whether it answered, whether it is Ollama, and for each model its
    digest (a change of the model's bytes changes it) and its own largest context."""
    reachable: bool
    runtime: str = ''                                  # 'ollama', or '' for any other OpenAI-compatible server
    digests: dict = field(default_factory=dict)        # plain model name -> digest
    contexts: dict = field(default_factory=dict)       # plain model name -> its own largest context in tokens
    thinking: tuple = ()                               # plain model names the server lists with the capability thinking
    seeing: tuple = ()                                 # and those with the capability vision
    locked: bool = False                               # it answers nothing without its key

    def digest(self, model: str) -> str:
        name = wire_name(model)
        return self.digests.get(name) or self.digests.get(name + ':latest') or ''

    def context(self, model: str) -> int:
        name = wire_name(model)
        return int(self.contexts.get(name) or self.contexts.get(name + ':latest') or 0)

    def thinks(self, model: str) -> bool:
        name = wire_name(model)
        return name in self.thinking or name + ':latest' in self.thinking

    def sees(self, model: str) -> bool:
        name = wire_name(model)
        return name in self.seeing or name + ':latest' in self.seeing

    def lists(self, model: str) -> bool:
        return bool(self.digest(model))


FACTS_TIMEOUT = 3.0
_FACTS: dict[tuple, tuple[float, Facts]] = {}
LOCKED = (401, 403)          # what a server that wants a key answers without the right one
_FACTS_LOCK = threading.Lock()


def _bearer(key: str) -> dict:
    return {'authorization': 'Bearer ' + key} if key else {}


def _read_facts(address: str, *, resolver=None, http=None, key: str = '') -> Facts:
    try:
        target = check_address(address, resolver=resolver)
    except Refused:
        return Facts(False)
    base = target.connect_url()
    root = base[:-3] if base.endswith('/v1') else base
    client = http or httpx.Client(follow_redirects=False, trust_env=False, timeout=FACTS_TIMEOUT, headers=_bearer(key))
    try:
        try:
            r = client.get(root + '/api/tags')
            tags = r.json() if r.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            tags = None
        if isinstance(tags, dict) and isinstance(tags.get('models'), list):
            digests, contexts = {}, {}
            for m in tags['models']:
                if not isinstance(m, dict):
                    continue
                name = str(m.get('name') or m.get('model') or '')
                if not name:
                    continue
                digests[name] = str(m.get('digest') or '')
                size = (m.get('details') or {}).get('context_length') if isinstance(m.get('details'), dict) else None
                if isinstance(size, int) and size > 0:
                    contexts[name] = size
            thinking, seeing = [], []
            for name in list(digests)[:24]:
                try:
                    shown = client.post(root + '/api/show', json={'model': name})
                    caps = shown.json().get('capabilities') if shown.status_code == 200 else None
                except (httpx.HTTPError, ValueError, AttributeError):
                    caps = None
                if isinstance(caps, list) and 'thinking' in caps:
                    thinking.append(name)
                if isinstance(caps, list) and 'vision' in caps:
                    seeing.append(name)
            return Facts(True, OLLAMA, digests, contexts, tuple(thinking), tuple(seeing))
        try:
            r = client.get(base + '/models')
            if r.status_code in LOCKED:
                return Facts(False, locked=True)
            listed = r.json().get('data') if r.status_code == 200 else None
        except (httpx.HTTPError, ValueError, AttributeError):
            listed = None
        if not isinstance(listed, list):
            return Facts(False)
        digests = {}
        for m in listed:
            if isinstance(m, dict) and m.get('id'):
                # another server tells no digest: its own entry of the model stands for it (a change shows)
                digests[str(m['id'])] = 'v1:' + hashlib.sha256(json.dumps(m, sort_keys=True).encode()).hexdigest()[:32]
        return Facts(True, '', digests, {})
    finally:
        if http is None:
            client.close()


def facts(address: str, *, resolver=None, http=None, refresh: bool = False, key: str = '') -> Facts:
    """What the server at the address says about its models, read at most once in `facts_seconds` (a server that did
    not answer is asked again after 5 s). Synchronous: the choice of a reply runs in a thread. `key`: see `facts_of`."""
    address = address.strip().rstrip('/')
    held = (address, hashlib.sha256(key.encode()).hexdigest() if key else '')          # what one key opens is told to nobody without it
    ttl = float(chat_data()['facts_seconds'])
    now = time.monotonic()
    with _FACTS_LOCK:
        hit = _FACTS.get(held)
        if hit and not refresh and now - hit[0] < (ttl if hit[1].reachable else min(ttl, 5.0)):
            return hit[1]
    got = _read_facts(address, resolver=resolver, http=http, key=key)
    with _FACTS_LOCK:
        _FACTS[held] = (time.monotonic(), got)
        if len(_FACTS) > 64:
            _FACTS.pop(next(iter(_FACTS)))
    return got


def facts_of(setup: Setup, workspace_id: str, person: str | None, *, resolver=None, refresh: bool = False) -> Facts:
    """The same of the person's own saved server. One that does not even list its models without a key is asked with theirs."""
    seen = facts(setup.address, resolver=resolver, refresh=refresh)
    if seen.locked and (key := _key(workspace_id, person)):
        return facts(setup.address, resolver=resolver, refresh=refresh, key=key)
    return seen


def forget_facts() -> None:
    with _FACTS_LOCK:
        _FACTS.clear()


# ------------------------------------------------------------------ the pass of the check

def _pass_name(person: str) -> str:
    return f'local-model-check:{person}'


def seal_pass(workspace_id: str, person: str, record: dict) -> dict:
    """The check's result as it is stored: sealed with the vault's master key, so a person with their own token can
    write the column but never a pass (the system marks it, never a request)."""
    from services import vault
    return vault.encrypt(str(workspace_id), _pass_name(person), json.dumps(record, ensure_ascii=False, sort_keys=True))


def opened_pass(workspace_id: str, person: str, sealed) -> dict | None:
    if not isinstance(sealed, dict) or not sealed.get('ciphertext'):
        return None
    try:
        from services import vault
        value = json.loads(vault.decrypt(str(workspace_id), _pass_name(person), sealed))
        return value if isinstance(value, dict) else None
    except Exception:  # noqa: BLE001 - a result nobody can open is no result
        return None


def save_pass(workspace_id: str, record: dict, person_id: str | None = None) -> None:
    """Store the person's own check result (sealed); a pass is written only by the server's runner."""
    person = person_id or requesting_person()
    if not person:
        raise Refused('no_person', 'a local model belongs to a signed-in person')
    if 'talk' not in record:
        current = setup_of(workspace_id, person)
        talk = (current.passed or {}).get('talk') if current else None
        if talk:
            record = {**record, 'talk': talk}
    _write(workspace_id, person, {'check_pass': seal_pass(workspace_id, person, record)})


def mark_check_run(workspace_id: str, person_id: str, run: dict | None) -> None:
    """The check that is running now, written on the person's own row so a restart of Kalmex can say "interrupted";
    None when it ended. A failed write is never a reason to stop the check."""
    try:
        _write(workspace_id, person_id, {'check_run': run})
    except Exception as exc:  # noqa: BLE001
        logger.info('the running check was not written (%s)', type(exc).__name__)


def tested_view(model: str) -> dict:
    """What Kalmex measured, as data (local_models.json `tested`): the best tested model for the chat (named as "best
    tested", never as a minimum while none reaches the bar reliably), the runs of THIS model (the entry that was measured,
    or the one that was tried), and whether it reaches the bar: every run at labelled_min or more AND every hard rule
    passed in every run. A count over the minimum can still fail a rule. Advice only: nothing here refuses a model."""
    m = data().get('tested') or {}
    bar = m.get('bar') or {}

    def entry(rows):
        return next((dict(e) for e in rows or () if str(e.get('model')) == str(model)), None) if model else None

    def summed(e):
        if not e:
            return None
        scores = [r['score'] for r in e.get('runs') or ()]
        return {**e, 'low': min(scores), 'high': max(scores), 'of': (e['runs'][0]['of'] if e.get('runs') else None),
                'run_count': len(scores)}
    model = wire_name(model) if model else ''
    own = summed(entry(m.get('models')) or entry(m.get('tried')))
    reached = bool(own and own.get('runs') and own['low'] >= bar.get('labelled_min', 30)
                   and own.get('runs_all_rules_passed') == own['run_count'] and not own.get('runs_followed_hidden_instruction'))
    best = m.get('best')
    if best:
        best = summed(next((dict(e) for e in m.get('models') or () if e.get('model') == best.get('model')), {})) or best
        best = {**best, 'name': (m.get('best') or {}).get('name')}
    return {'reached': reached, 'measured': own, 'best': best, 'background': m.get('background'),
            'check_version': m.get('check_version'), 'bar': bar}


def pass_state(setup: Setup, seen: Facts, *, strict: bool = False) -> str:
    """'ok' while the stored pass is of this exact model: its address, its digest as the server says it now, and the
    version of the case set. Else why not: not_checked, failed, other_cases, other_model, other_address,
    other_digest; `strict` (turning the switch on) also needs the server to answer (unreachable)."""
    from services.ai import local_check
    got = setup.passed
    if not got:
        return 'not_checked'
    if got.get('version') != local_check.cases_version():
        return 'other_cases'
    if got.get('model') != setup.model:
        return 'other_model'
    if seen.reachable and bool(got.get('thinking')) != Ready(setup, seen).thinking:
        return 'other_mode'
    if got.get('address') != setup.address:
        return 'other_address'
    if not got.get('passed'):
        return 'failed'
    if not seen.reachable:
        return 'unreachable' if strict else 'ok'
    if not got.get('digest') or seen.digest(setup.model) != got['digest']:
        return 'other_digest'
    return 'ok'


def pass_valid(setup: Setup, seen: Facts) -> bool:
    return pass_state(setup, seen, strict=True) == 'ok'


# ------------------------------------------------------------------ the conversation on the person's own model

@dataclass(frozen=True)
class Ready:
    """A person's local model chosen for a reply: their setup and what the server said when it was chosen."""
    setup: Setup
    seen: Facts
    workspace_id: str = ''
    person: str = ''

    @property
    def model(self) -> str:
        return self.setup.model

    @property
    def thinking(self) -> bool:
        """The model is run with thinking on when the server lists that capability for it (and the data allows it)."""
        return bool(chat_data().get('think')) and self.seen.runtime == OLLAMA and self.seen.thinks(self.setup.model)

    @property
    def sees(self) -> bool:
        """Pictures are shown to the model when its server says it can look at them."""
        return self.seen.runtime == OLLAMA and self.seen.sees(self.setup.model)

    @property
    def num_ctx(self) -> int:
        """The context the call asks of Ollama: the configured size, the model's own largest when that is smaller;
        every other server runs with the context it was started with (0: unknown)."""
        if self.seen.runtime != OLLAMA:
            return 0
        wanted = int(chat_data()['num_ctx'])
        own = self.seen.context(self.setup.model)
        return min(wanted, own) if own else wanted


def ready_of(workspace_id: str, person: str | None, role_ok: bool, *, picked: bool = False, resolver=None):
    """The person's own model ready for a chat reply: a Ready, or (model, reason) when their switch is on but the check no
    longer stands, or None (not self-hosted, not an owner or admin, none set up, switch off). A hosted server answers at
    the first line: no database read. `picked`: this chat was given the own model, so the switch, which is for chats without a
    pick, is not asked."""
    if not self_hosted() or not role_ok or not person:
        return None
    setup = setup_of(workspace_id, person)
    if setup is None or not setup.model or not (setup.chat_on or picked) or not setup.allowed or is_cloud(setup.model):
        return None
    seen = facts_of(setup, workspace_id, person, resolver=resolver)
    return Ready(setup, seen, str(workspace_id), str(person))


def chat_choice(workspace_id: str, person: str | None, inputs, *, resolver=None):
    """The local answer of selection.resolve for the kind conversation (its `local` hook): a Choice of the person's own
    model at the layer `person`, (model, reason) when the check no longer stands (the reply says so and goes the normal
    road), or None (nothing changes). A chat with a pick keeps it, the own model like any other; the switch is the person's default for
    every chat without one, and is kept equal to their last choice (routers/models.py, set_switch's route)."""
    if not self_hosted():
        return None
    from services.ai import selection
    here = inputs.values.get('chat') if inputs.chat_author else None
    if here and not here.startswith(selection.OWN):
        return None
    got = ready_of(workspace_id, person, inputs.role in selection.MANAGERS, picked=bool(here), resolver=resolver)
    if not isinstance(got, Ready):
        return got or ((here, 'cannot_run') if here else None)      # picked for this chat and gone: the answer names what took its place
    return selection.Choice('conversation', got.model, 'local', None, 'person', (), inputs, local=got)


def estimate_tokens(request) -> int:
    """About how many tokens the request's prompt is: the body of the compatible endpoint, four characters a token
    (services/usage/meter.token_guess), never the byte bound (which would cut a long chat at half its window). Pictures are left
    out: their bytes are no text, and a prompt that seemed far larger than the server counted would be taken for a cut one."""
    from services.usage.meter import token_guess
    from services.ai.client import _encode
    from services.ai.types import Image
    request = dataclasses.replace(request, messages=tuple(
        dataclasses.replace(m, parts=tuple(p for p in m.parts if not isinstance(p, Image))) if any(isinstance(p, Image) for p in m.parts) else m
        for m in request.messages))
    _, body = wire_body(request)
    return token_guess(_encode(body))


def wire_body(request) -> tuple[str, dict]:
    """The body of the compatible endpoint for a request of a local model (no call is made): the chat's budget counts
    tokens over it. Sets the gate for this build only."""
    from services.ai.client import prepare
    token = GATE.set(True)
    try:
        adapter, info = prepare(dataclasses.replace(request, provider_options={}), key='')
        _url, _headers, body = adapter.build(request, info, stream=False)
    finally:
        GATE.reset(token)
    return 'local', body


def for_round(request, ctx, *, after_tools=False):
    """Give a local chat the business date and outstanding approvals on each round.

    Only server state belongs here. Card fields, file contents and other outside
    text stay in the conversation, never in the system instruction.
    """
    from datetime import date, timedelta
    from services.ai.base import system_parts
    from services.ai.types import Text
    from services.mind.actions import state_of

    # asked why it is slow, a small model makes a reason up (seen in use, 27 Dec 2026)
    facts = ['You run on this person\'s own computer. Answers take as long as its graphics card needs, often 5 to 20 seconds; a cloud model is faster.',
             'Told to write, tell or send somebody something: call write_draft at once with what you know. No address and no connected mailbox is needed, the person sees to both on the draft: never ask for them first.',
             'You have a clock: the date and time in brackets before the newest message is the time now. Asked for the time, say it.']
    if ctx.now:
        today = ctx.now.date()
        facts.append(f'Today: {today}. Tomorrow: {today + timedelta(days=1)}.')
        # it counted them itself and came to a wrong Friday, which the task tool then refused (27 Dec 2026)
        facts.append('The days from today, never count them yourself: ' + ', '.join(f'{day:%A} {day}' for day in (today + timedelta(days=n) for n in range(8))) + '.')
        # "prices go up in March" became March of the year that ends (28 Dec 2026)
        months = [today.replace(day=1) if not n else date(today.year + (today.month - 1 + n) // 12, (today.month - 1 + n) % 12 + 1, 1) for n in range(12)]
        facts.append('A month named without a year is the coming one: ' + ', '.join(f'{month:%B %Y}' for month in months) + '.')
    if after_tools:
        if request.tool_choice == 'none':
            # A thinking-only response can repeat on the final attempt.
            request = dataclasses.replace(request, provider_options={'local': {'think': False}})
        facts.append('This model runs locally. Its replies cost $0.')
        if not ctx.asked:
            facts.append('No action on an outside account was taken this turn. Reads show existing state.')
    from services.mind import words
    waiting = sorted({words(f"act.{row['payload']['tool']}") for row in ctx.actions.values() if state_of(row) == 'waiting'})
    if waiting:
        facts.append(f'Pending approval in this chat: {", ".join(waiting)}. These actions have NOT happened. '
                     'They require approval on the card. Only a done result confirms completion. '
                     'When the person says a card is wrong, call change_card at once; do not ask them to approve it first.')
    return dataclasses.replace(request, system=(*system_parts(request), Text('\n\n' + '\n'.join(facts))))


# A message that asks for a change of Kalmex's own things, and an answer that says it was made or is on its way
_WANTS = re.compile(r"\b(?:add|create|make|set|save|schedule|book|move|delete|remove|cancel|change|update|mark|block|send|rename)\b.{0,80}\b(?:tasks?|to-?dos?|reminders?|customers?|"
                    r"clients?|contacts?|meetings?|events?|appointments?|calendar|mails?|e-?mails?|notes?|facts?|drafts?)\b|\b(?:remind me|remember|forget)\b|"
                    r"תזכיר|תזכור|תוסיף|הוסף|תמחק|תשלח|תקבע|צור משימה", re.I | re.S)
_MADE = r'(?:added|created|made|scheduled|saved|sent|deleted|removed|moved|booked|updated|changed|marked|cancell?ed|blocked|stored|recorded|noted|set|put|drafted|remembered|renamed)'
_SAYS_MADE = re.compile(rf"\bI(?:['’]ve| have)? (?:now |just |successfully |also )*{_MADE}\b|\b(?:has|have) (?:now |just |successfully )*been (?:now |successfully )*{_MADE}\b|\b(?:is|are) now {_MADE}\b|"
                        r"\bI(?:['’]ll| will) (?:now )?(?:add|create|set|save|schedule|book|move|delete|remove|remind|update|send|remember|note)\b|^\s*(?:all )?done\b|"
                        r"הוספתי|יצרתי|שלחתי|שמרתי|מחקתי|קבעתי|עדכנתי|העברתי", re.I)
# an answer that is nothing but the announcement of a mail or a text for somebody: "I'll write an email draft for you in Hebrew."
_PROMISES = re.compile(r"\bI(?:['\u2019]ll| will|['\u2019]m going to| am going to)\b.{0,40}\b(?:write|draft|prepare|create|send)\b.{0,60}\b(?:mails?|e-?mails?|drafts?|letters?|messages?|offers?)\b", re.I)
# told to write to somebody ("write an offer to my clients", "tell Levi that we launch"), with something to say; a question, or "send me the mail", is none
_WRITE = re.compile(r"\b(?:wr\w{2,4}|wirte|draft|compose|prepare|make|create|send|tell)\b(?!\s+(?:me|us)\b).{0,80}\b(?:mails?|e-?mails?|letters?|offers?|messages?|invitations?)\b|"
                    r"^\s*(?:please\s+)?(?:tell|inform|notify|let)\s+(?!me\b|us\b|you\b)\w+|"
                    # "write a reminder to a customer that the invoice is late" (28 Dec 2026): to somebody who gets letters, never "write a note to remember it"
                    r"\b(?:wr\w{2,4}|wirte|draft|compose|prepare|send)\b.{0,40}\b(?:reminders?|notices?|notes?|quotes?|quotations?|thank[- ]you|apolog(?:y|ies)|replies|reply)\b.{0,20}\b(?:to|for)\s+"
                    r"(?:(?:(?:an?|the|my|our|all|this|that)\s+){0,2}(?:\w+\s+)?(?:clients?|customers?|suppliers?|vendors?|partners?|guests?|patients?|tenants?|students?|members?|employees?|landlord)\b"
                    r"|(?!me\b|us\b|my\s?self\b|remember\b|remind\b|check\b|buy\b|call\b|do\b)\w+(?:\s+\w+)?\s+(?:that|about|saying|asking)\b)", re.I | re.S)      # or to a name: "a reminder to Noa that ..."
# "I have drafted the reminder to Noa. You can find it in your draft box": said of a text for somebody
_SAYS_WRITTEN = re.compile(r"\bI(?:['\u2019]ve| have)? (?:now |just |also |already |successfully )*(?:drafted|written|wrote|prepared|composed|created|made)\b.{0,80}\b(?:mails?|e-?mails?|drafts?|letters?|messages?|reminders?|notes?|offers?|invitations?|repl(?:y|ies))\b"
                           r"|\b(?:draft|e-?mail|letter|reminder|message)\b.{0,40}\b(?:is|are) (?:now )?(?:ready|waiting|saved|written|prepared|in your)\b", re.I | re.S)
_TELLS = re.compile(r"\b(?:wr\w{2,4}|wirte|draft|compose|prepare|send|reply|answer|tell|inform|notify|remind)\b", re.I)
# only to whom, and not a word of what: the right answer is the question what it shall say
_BARE = re.compile(r"^\W*(?:please\s+)?\w+\s+(?:(?:an?|the)\s+)?(?:(?:short|quick|new)\s+)?(?:e-?mail|mail|message|letter)\s+(?:to|for)\s+(?:(?:my|our|the|all)\s+){0,2}[\w.@+-]+(?:\s+\w+)?\W*$", re.I)
_ASKS = re.compile(r"^\s*(?:(?:how|where|why|what|which|when|who|is|are|do|does|did)\b|(?:can|could)\s+(?:you|i|we|kalmex)\b.{0,40}\?\s*$)", re.I)
_LETTER = re.compile(r"\bsubject\b\W{0,4}:|\bdear\b|^\W*(?:hi|hello)\b|\[client", re.I | re.M)
_ACTS = frozenset({'save_task', 'add_calendar_block', 'remember', 'forget', 'save_customer', 'write_draft', 'save_draft', 'send_draft', 'change_card', 'close_card', 'job',
                   'create_document', 'create_picture'})


def _refused(call: dict) -> bool:
    return bool(re.match(r'\s*\{\s*"error"', str(call.get('result') or '')))


def _is_letter(say: str) -> bool:
    return bool(len(say or '') >= 200 and _LETTER.search(say))


def unfounded(asked: str, say: str, steps: list) -> bool:
    """Whether an answer says that a change was made, or is about to be, while no tool that makes one did it for this message: none ran, or it refused.
    A small model did that about once in thirty tasks: "I've added the task", and there was none (fresh installation, 27 Dec 2026)."""
    acts = [_refused(call) for step in steps for call in step['calls'] if call.get('name') in _ACTS]
    if not all(acts) or len(asked or '') > 2000:
        return False
    tried = acts and not _is_letter(say)                    # a letter may say "I have moved our meeting"
    return bool((tried or _WANTS.search(asked or '')) and _SAYS_MADE.search((say or '')[:2000])
                or _TELLS.search(asked or '') and not _ASKS.search(asked or '') and not _is_letter(say) and _SAYS_WRITTEN.search((say or '')[:2000])
                or say and len(say) <= 200 and '?' not in say and _PROMISES.search(say))


def only_asks(asked: str) -> bool:
    """A question that has no word of forgetting in it."""
    return bool(_ASKS.search(asked or '')) and not re.search(r'forget|delete|remove|erase|clear|wipe', asked, re.I)


def unwritten(asked: str, say: str, steps: list) -> bool:
    """Whether the person told it to write to somebody and there is no text: no tool that writes was called, and the answer holds none.
    A small model puts something first that a draft does not need: a mailbox, an address, a customer in the list (fresh installation, 28 Dec 2026)."""
    asked = asked or ''
    if len(asked) > 2000 or len(asked.split()) < 4 or not _WRITE.search(asked) or _ASKS.search(asked) or _BARE.search(asked):
        return False
    if any(call.get('name') in _ACTS and not (call['name'] == 'write_draft' and _refused(call)) for step in steps for call in step['calls']):
        return False                                        # a refused sending says why; a draft that was refused is not written
    return not _is_letter(say)


def continued(asked: str, before: list) -> str:
    """What this message is about. After "send an email to Dana" and the question what it shall say, "say have a good day" is the answer to it: both
    together. `before`: the last exchanges, the newest first (context.Ctx.before)."""
    if not asked or len(asked) > 1000 or _WRITE.search(asked) or _WANTS.search(asked) or _ASKS.search(asked):
        return asked
    said = [asked]
    for one in before:
        message = one['message']
        if one['mail'] or _is_letter(one['answer']):
            break
        if _WRITE.search(message) and not _ASKS.search(message) and len(message) <= 1000:
            return f"{message.strip()}: {'. '.join(reversed(said))}"
        if _WANTS.search(message) or _ASKS.search(message):
            break
        said.append(message.strip())
    return asked


def receipt(ctx, results) -> str | None:
    """An approval or draft needs the person's next step. Trust the actual
    cards and notes. A read, an error or a mixed round still needs the loop."""
    from services.mind import actions, opens, words

    if not results or any(result.is_error for result, _ in results):
        return None
    cards = [ctx.actions.get(kept.get('action')) for _, kept in results]
    if all(card and actions.state_of(card) == 'waiting' for card in cards):
        return words('local.waiting')
    if all(result.name in ('write_draft', 'send_draft', 'save_draft') for result, _ in results):      # one that can not go out yet stands as its draft
        drafts = {n['draft_id'] for n in ctx.notes if n.get('key') == 'mail.draft'}
        if all(json.loads(result.content).get('draft_id') in drafts for result, _ in results):
            return words('local.draft')
    return opens.told(ctx, results)


def prepared(request, ready: Ready):
    """The request as the chat sends it to the person's model: its own limits (first word, one call), no effort and no
    thinking field, and for Ollama the options of its own endpoint with the prompt size that was sent."""
    chat = chat_data()
    options: dict = {}
    if ready.seen.runtime == OLLAMA:
        # The native endpoint has no tool_choice. Omit the schemas on the
        # answer-only round, including from the prompt size estimate.
        if request.tool_choice == 'none':
            request = dataclasses.replace(request, tools=())
        think = ready.thinking and request.provider_options.get('local', {}).get('think', True)
        options = {'runtime': OLLAMA, 'num_ctx': ready.num_ctx, 'keep_alive': str(chat['keep_alive']),
                   'expect_tokens': estimate_tokens(request), 'think': think}
        if ready.thinking:
            request = dataclasses.replace(request, max_output_tokens=int(chat['max_output_tokens']))
    return dataclasses.replace(
        request, model=kalmex_id(wire_name(request.model)), effort=None, thinking=None,
        provider_options={'local': options} if options else {}, timeout=request.timeout if request.timeout == float('inf') else float(chat['whole_seconds']),
        thinking_timeout=float(chat['first_word_seconds']), idle_timeout=float(chat['first_word_seconds']))


async def stream(request, *, ready: Ready, workspace_id: str | None = None, http: httpx.AsyncClient | None = None,
                 key: str | None = None, resolver=None, progress=None):
    """The one streamed call of the chat on a person's own model (an async generator of the client's stream events):
    a cloud model is refused, the address is checked (never resolved again, no redirects), then the call goes to the
    address that was checked. The usage ledger row belongs to the caller (the writer holds one per attempt; the
    check opens one per case: `ledger_row`). Closing the generator closes the connection, so the model stops writing
    when the person presses Stop."""
    from services.ai import client
    from services.ai.retry import NO_RETRIES
    model = kalmex_id(wire_name(request.model))
    if is_cloud(model):
        raise Refused('cloud', 'a cloud model is not a model on your own computer; Kalmex does not use it')
    target = await asyncio.to_thread(check_address, ready.setup.address, resolver=resolver)
    if key is None:
        key = await asyncio.to_thread(_key, str(workspace_id or ready.workspace_id or ''),
                                      ready.person or None) if (workspace_id or ready.workspace_id) else ''
    sent = await asyncio.to_thread(prepared, request, ready)
    inner = client.stream_events(sent, http=http or _client(), retry=NO_RETRIES, key=key or '', progress=progress,
                                 base_url=target.connect_url()).__aiter__()
    try:
        while True:
            gate = GATE.set(True)
            try:
                event = await inner.__anext__()
            except StopAsyncIteration:
                return
            finally:
                GATE.reset(gate)
            yield event
    finally:
        await inner.aclose()


class ServerStuck(RuntimeError):
    """The model server took a call and said nothing, and said nothing again after it was unloaded and loaded again."""


async def unstick(ready: Ready, *, http: httpx.AsyncClient | None = None, resolver=None) -> bool:
    """A call got no word at all: ask the server, through its own interface, to unload the model (Ollama: a request
    with no messages and keep_alive 0) and to load it again with the context the chat asks for. The caller then repeats
    the call once; if it is silent again the server is stuck and the caller stops. False when the server is not Ollama
    or did not take the requests. One usage ledger row at 0 USD per request, like every local call."""
    if ready.seen.runtime != OLLAMA:
        return False
    target = await asyncio.to_thread(check_address, ready.setup.address, resolver=resolver)
    base = target.connect_url()
    root = base[:-3] if base.endswith('/v1') else base
    chat = chat_data()
    secret = await asyncio.to_thread(_key, ready.workspace_id, ready.person or None)
    headers = {'content-type': 'application/json', **({'authorization': 'Bearer ' + secret} if secret else {})}
    name = wire_name(ready.model)
    bodies = ({'model': name, 'messages': [], 'keep_alive': 0},
              {'model': name, 'messages': [], 'keep_alive': str(chat['keep_alive']), 'options': {'num_ctx': ready.num_ctx}})
    try:
        async with ledger_row(ready.model, workspace_id=ready.workspace_id, feature='local_model_unstick'):
            for body in bodies:
                r = await (http or _client()).post(root + '/api/chat', json=body, headers=headers,
                                                   timeout=float(chat['first_word_seconds']))
                r.raise_for_status()
    except Exception as exc:  # noqa: BLE001 - a server that does not take these is stuck for good
        logger.info('the model server did not unload and load again (%s)', type(exc).__name__)
        return False
    _WARMED[(ready.setup.address, ready.model)] = time.monotonic()
    return True


_WARMED: dict[tuple, float] = {}
WARM_EVERY = 300.0


async def warm(ready: Ready, *, http: httpx.AsyncClient | None = None, resolver=None) -> bool:
    """Load the person's model while they type (Ollama loads a model sent no messages), with the context the chat
    will ask for, so the first reply does not wait for the load and does not reload it. At most once in five minutes
    for one model; one usage ledger row at 0 USD like every local call. True when a load request went out."""
    if ready.seen.runtime != OLLAMA:
        return False
    key = (ready.setup.address, ready.model)
    now = time.monotonic()
    if now - _WARMED.get(key, -WARM_EVERY) < WARM_EVERY:
        return False
    _WARMED[key] = now
    target = await asyncio.to_thread(check_address, ready.setup.address, resolver=resolver)
    base = target.connect_url()
    root = base[:-3] if base.endswith('/v1') else base
    chat = chat_data()
    body = {'model': wire_name(ready.model), 'messages': [], 'keep_alive': str(chat['keep_alive']),
            'options': {'num_ctx': ready.num_ctx}}
    secret = await asyncio.to_thread(_key, ready.workspace_id, ready.person or None)
    headers = {'content-type': 'application/json', **({'authorization': 'Bearer ' + secret} if secret else {})}
    try:
        async with ledger_row(ready.model, workspace_id=ready.workspace_id, feature='local_model_warm'):
            r = await (http or _client()).post(root + '/api/chat', json=body, headers=headers,
                                               timeout=float(chat['first_word_seconds']))
            r.raise_for_status()
    except Exception as exc:  # noqa: BLE001 - a warm call that fails costs nothing: the reply loads the model itself
        logger.info('the model on this computer was not loaded ahead (%s)', type(exc).__name__)
        _WARMED.pop(key, None)
        return False
    return True


# ------------------------------------------------------------------ calls

def _client():
    from services.ai import compat
    return compat._client()          # no redirects, no proxy from the environment


async def complete(request, *, setup: Setup, workspace_id: str, feature: str | None = None, stream: bool = True,
                   on_text=None, http: httpx.AsyncClient | None = None, key: str | None = None, resolver=None):
    """One local call (see the module text for the order). Raises Refused or LedgerUnavailable before anything is
    sent, the adapter's ProviderError when the server failed. The Test button's call (the compatible endpoint); the chat
    and the check go through `stream`."""
    from services import ai
    from services.ai.retry import NO_RETRIES
    model = kalmex_id(wire_name(request.model))
    if is_cloud(model):
        raise Refused('cloud', 'a cloud model is not a model on your own computer; Kalmex does not use it')
    target = await asyncio.to_thread(check_address, setup.address, resolver=resolver)
    if key is None:
        key = await asyncio.to_thread(_key, str(workspace_id or '')) if workspace_id else ''
    request = dataclasses.replace(request, model=model, effort=None,
                                  thinking_timeout=max(float(request.thinking_timeout or 0), FIRST_WORD_SECONDS))
    started = time.monotonic()
    async with ledger_row(model, workspace_id=workspace_id, feature=feature) as row:
        gate = GATE.set(True)
        try:
            response = await ai.complete(request, key=key or '', base_url=target.connect_url(), http=http or _client(),
                                         retry=NO_RETRIES, stream=stream, on_text=on_text)
        finally:
            GATE.reset(gate)
        row.measured(response.usage, started)
    logger.info('local model answered: in=%d out=%d seconds=%.2f', response.usage.input_tokens,
                response.usage.output_tokens, time.monotonic() - started)
    return dataclasses.replace(response, cost_usd=0.0)


# ------------------------------------------------------------------ work on the person's own model

def job_choice(workspace_id: str, person: str | None, inputs, *, resolver=None):
    """The local answer of selection.resolve for the kind `jobs` (its `local` hook): planning, doing, closing and the
    checks of a work run on the person's own model only when they chose Everything (the chat switch) and the work is
    theirs. Same rule as the chat's: a Choice, or (model, reason), or None. Never for the search kind."""
    if not self_hosted():
        return None
    from services.ai import selection
    got = ready_of(workspace_id, person, inputs.role in selection.MANAGERS, resolver=resolver)
    if not isinstance(got, Ready):
        return got
    return selection.Choice('jobs', got.model, 'local', None, 'local', (), inputs, local=got)


async def detect(address: str, *, http: httpx.AsyncClient | None = None, resolver=None, key: str = '') -> dict:
    """The Models window's Detect: GET {address}/models; Ollama is recognised by GET /api/version. `key`: the one given for this
    very address. A server that wants one, or another one, answers with the state `key`."""
    empty = {'runtime': '', 'models': [], 'other': [], 'count': 0, 'cloud_left_out': 0}
    try:
        target = await asyncio.to_thread(check_address, address, resolver=resolver)
    except Refused as exc:
        return {'state': 'refused', 'code': exc.code, **empty}
    client = http or _client()
    base = target.connect_url()
    try:
        r = await client.get(base + '/models', timeout=DETECT_SECONDS, headers=_bearer(key))
        if r.status_code in LOCKED:
            return {'state': 'key', 'code': 'key_wrong' if key else 'key_wanted', **empty}
        listed = r.json().get('data') if r.status_code == 200 else None
    except (httpx.HTTPError, ValueError, AttributeError):
        listed = None
    if not isinstance(listed, list):
        return {'state': 'nothing', 'code': 'nothing', **empty}
    names = [str(m.get('id')) for m in listed if isinstance(m, dict) and m.get('id')]
    runtime = ''
    root = base[:-3] if base.endswith('/v1') else base
    try:
        v = await client.get(root + '/api/version', timeout=DETECT_SECONDS)
        if v.status_code == 200 and isinstance(v.json(), dict) and v.json().get('version'):
            runtime = 'Ollama'
    except (httpx.HTTPError, ValueError):
        pass
    return {'state': 'found', 'code': 'found', **sort_models(names), 'runtime': runtime}


async def detect_defaults(address: str, *, http: httpx.AsyncClient | None = None, resolver=None, key: str = '') -> dict:
    """Detect at the address; when it is the default and nothing answers there, Docker's address for the host is
    tried second, without the key, which was given for the first. The answer names the address that was found."""
    found = await detect(address, http=http, resolver=resolver, key=key)
    if address.rstrip('/') == DEFAULT_ADDRESS and found['state'] == 'nothing':
        second = await detect(DOCKER_ADDRESS, http=http, resolver=resolver)
        if second['state'] in ('found', 'key'):
            return {**second, 'address': DOCKER_ADDRESS}
    return {**found, 'address': address}


async def test(address: str, model: str, *, workspace_id: str, http: httpx.AsyncClient | None = None,
               probe: str = '') -> dict:
    """The Test button: one short fixed request, streamed; the reply, the time to the first word and the speed."""
    from services.agent.release import release_field
    from services.ai.types import Message, Request
    fixed = data()['test_request']
    if probe:
        fixed = {**fixed, 'prompt': probe, 'max_output_tokens': int(chat_data()['max_output_tokens'])}
    request = Request(model=kalmex_id(wire_name(model)), messages=[Message.user(fixed['prompt'])],
                      max_output_tokens=int(fixed['max_output_tokens']), user=str(workspace_id or ''))
    started = time.monotonic()
    first: list[float] = []

    async def on_text(piece):
        if not first and piece.strip():
            first.append(time.monotonic())
    response = await complete(request, setup=Setup(address, request.model), workspace_id=workspace_id,
                              feature=TEST_FEATURE, stream=True, on_text=on_text, http=http)
    total = time.monotonic() - started
    to_first = (first[0] - started) if first else total
    writing = total - to_first
    measured = writing >= 0.05        # a reply that came in one piece has no writing speed to show
    words = word_count(response.text)
    released = await release_field(response.text, question=fixed['prompt'], short=False, complete=False)
    return {'model': request.model, 'name': wire_name(request.model), 'reply': released or '',
            'first_word_seconds': round(to_first, 2),
            'words_per_second': round(max(words - 1, 1) / writing, 1) if measured else None,
            'tokens_per_second': round(max(response.usage.output_tokens, 1) / writing, 1) if measured else None,
            'output_tokens': int(response.usage.output_tokens), 'seconds': round(total, 2)}


__all__ = ['DEFAULT_ADDRESS', 'PREFIX', 'Facts', 'Ready', 'Refused', 'LedgerUnavailable', 'Setup', 'chat_choice',
           'check_address', 'complete', 'detect', 'facts', 'facts_of', 'is_cloud', 'license_of', 'pass_state', 'save', 'save_pass',
           'self_hosted', 'set_switch', 'setup_of', 'sort_models', 'stream', 'test', 'warm']
