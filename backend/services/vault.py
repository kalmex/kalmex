"""The key vault: a workspace's API keys and connection tokens, encrypted by the backend.

    from services import vault
    vault.put('TELEGRAM_BOT_TOKEN', value)        # owners and admins (the route checks the role,
                                                  #   the database row rules refuse anyone else)
    vault.read('TELEGRAM_BOT_TOKEN')              # the plain value, for the SERVER to use; never
                                                  #   put it in a response, a log or an error
    vault.listing()                               # names, hints and status only (what screens show)
    vault.remove('TELEGRAM_BOT_TOKEN')

Encryption: AES-256-GCM with a fresh 96-bit nonce per value; the associated data binds each value to
its workspace, its name and the master key id, so a value copied to another row or business does not
decrypt. The master keys live in the server environment, outside the database:

    KALMEX_VAULT_KEYS=2026-10:<32 bytes, base64>,2026-01:<older key, base64>   (first = the active key)
    KALMEX_VAULT_KEY=<32 bytes, base64>                                          (one key, id "k1")

New values use the active key; older keys still decrypt their values until `rotate()` re-encrypts
them (POST /admin/vault/rotate, or automatically at start-up when the active key changed). A value
that no master key decrypts (a wrong or lost master key) is never lost and never crashes anything:
it is marked "needs_reentry" (`check_all`, at start-up), reads as not configured, and decrypts again
when the right master key is back; else an owner or admin enters it again.

Every decrypted value is registered with the log redaction (voice_worker/log_security.py) and the
response guard (`SecretScrubber`), so a key that slips into a log line, an error report or an answer to its
own business is masked before it leaves the process. Connection tokens (feature 5.1, conn:<id>:...) are
registered in a bounded set of the newest (RECENT_TOKENS) and masked by their provider's token shape.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import re
import secrets
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)

TABLE = 'workspace_secrets'
VALUES_FUNCTION = 'kalmex_vault_values'
PUT_FUNCTION = 'kalmex_vault_put'
FORMAT = 'v1'
CACHE_SECONDS = 60.0
NAME = re.compile(r'^[A-Za-z][A-Za-z0-9_.:-]{0,79}$')
MAX_VALUE = 8000
META_COLUMNS = 'name,key_id,hint,status,created_at,updated_at,updated_by'


class VaultError(Exception):
    pass


class VaultUnavailable(VaultError):
    """No master key is configured on this server: keys cannot be stored or read."""


@dataclass(frozen=True)
class MasterKey:
    key_id: str
    key: bytes


# ------------------------------------------------------------------ master keys (server environment)

_ring_cache: dict = {'raw': None, 'ring': ()}


def _decode_key(text: str) -> bytes:
    text = text.strip()
    try:
        raw = base64.b64decode(text + '=' * (-len(text) % 4), altchars=b'-_' if ('-' in text or '_' in text) else None,
                               validate=False)
    except Exception as exc:  # noqa: BLE001
        raise VaultError('a vault master key is not valid base64') from exc
    if len(raw) != 32:
        raise VaultError('a vault master key must be 32 bytes (base64 of 32 random bytes)')
    return raw


def key_ring() -> tuple[MasterKey, ...]:
    """The master keys from the environment, the active one first. Never logged."""
    raw = (os.getenv('KALMEX_VAULT_KEYS') or '').strip(), (os.getenv('KALMEX_VAULT_KEY') or '').strip()
    if raw == _ring_cache['raw']:
        return _ring_cache['ring']
    ring: list[MasterKey] = []
    many, one = raw
    if many:
        for item in [x for x in many.split(',') if x.strip()]:
            if ':' not in item:
                raise VaultError('KALMEX_VAULT_KEYS entries are <id>:<base64 key>')
            key_id, value = item.split(':', 1)
            key_id = key_id.strip()
            if not re.fullmatch(r'[A-Za-z0-9._-]{1,32}', key_id):
                raise VaultError('a vault key id is 1 to 32 letters, digits, dots, dashes or underscores')
            ring.append(MasterKey(key_id, _decode_key(value)))
    elif one:
        ring.append(MasterKey('k1', _decode_key(one)))
    if len({k.key_id for k in ring}) != len(ring):
        raise VaultError('two vault master keys share one id')
    _ring_cache.update(raw=raw, ring=tuple(ring))
    return _ring_cache['ring']


def configured() -> bool:
    try:
        return bool(key_ring())
    except VaultError:
        return False


def ring_problem() -> Optional[str]:
    """Why this server cannot use its vault, in words for operators and screens; None when it can.
    A malformed setting is named as such (never its value), not reported as a missing key."""
    try:
        ring = key_ring()
    except VaultError as exc:
        return f'the vault master key setting (KALMEX_VAULT_KEYS) is malformed: {exc}'
    return None if ring else 'no vault master key is configured on this server (KALMEX_VAULT_KEYS)'


def active_key() -> MasterKey:
    ring = key_ring()
    if not ring:
        raise VaultUnavailable('no vault master key is configured on this server (KALMEX_VAULT_KEYS)')
    return ring[0]


def new_master_key() -> str:
    """A fresh master key in the KALMEX_VAULT_KEYS format (for operators; printed by scripts only)."""
    return base64.b64encode(secrets.token_bytes(32)).decode()


# ------------------------------------------------------------------ the cipher

def _aad(workspace_id: str, name: str, key_id: str) -> bytes:
    return f'kalmex-vault:{FORMAT}:{workspace_id}:{name}:{key_id}'.encode()


def encrypt(workspace_id: str, name: str, value: str, key: Optional[MasterKey] = None) -> dict:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    key = key or active_key()
    nonce = secrets.token_bytes(12)
    sealed = AESGCM(key.key).encrypt(nonce, value.encode('utf-8'), _aad(str(workspace_id), name, key.key_id))
    return {'ciphertext': base64.b64encode(sealed).decode(), 'nonce': base64.b64encode(nonce).decode(),
            'key_id': key.key_id}


def decrypt(workspace_id: str, name: str, row: dict) -> str:
    """The plain value of one stored row; VaultError when no master key of this server opens it."""
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    key = next((k for k in key_ring() if k.key_id == row.get('key_id')), None)
    if key is None:
        raise VaultError('the master key of this value is not on this server')
    try:
        plain = AESGCM(key.key).decrypt(base64.b64decode(row['nonce']), base64.b64decode(row['ciphertext']),
                                        _aad(str(workspace_id), name, key.key_id))
    except (InvalidTag, ValueError, KeyError, TypeError) as exc:
        raise VaultError('the value does not decrypt with this server\'s master key') from exc
    return plain.decode('utf-8')


class ResumeError(VaultError):
    """Saved work could not be resumed."""


def _resume_name(kind: str, row_id: str, field: str) -> str:
    return f'resume:{kind}:{row_id}:{field}'


def seal_resume(workspace_id: str, kind: str, row_id: str, field: str, value: dict) -> dict:
    """Keep the state opaque to row readers and bound to its intended consumer."""
    import json

    from services.ai.sealed import open_tree

    name = _resume_name(kind, row_id, field)
    # the resume codec (design review 4): resume state is encrypted, never shown; the model's words in it (a round's
    # text) are read here only to be encrypted, and come back sealed when the work goes on
    return {'resume_version': 1, **encrypt(workspace_id, name, json.dumps(open_tree(value), allow_nan=False))}


def seal_job_checkpoint(workspace_id: str, kind: str, job_id: str, context: dict | None) -> dict:
    """A saved job's context with its resume checkpoint sealed (the agent's task and run jobs, the only kinds that
    resume from one): a copy, the caller's dict untouched. Kalmex code beside the resume codec, so the old job store
    (services/durable_jobs.py) only calls it."""
    context = dict(context or {})
    if kind in ('agent_task', 'agent_run') and 'checkpoint' in context:
        context['checkpoint'] = seal_resume(workspace_id, 'job', job_id, 'context', context['checkpoint'])
    return context


def open_resume(workspace_id: str, kind: str, row_id: str, field: str, envelope: dict) -> dict:
    """Refuse legacy plaintext, misplaced envelopes, and corrupt or unreadable state."""
    import json

    if not isinstance(envelope, dict) or envelope.get('resume_version') != 1:
        raise ResumeError('Saved work could not be resumed.')
    try:
        payload = json.loads(decrypt(workspace_id, _resume_name(kind, row_id, field), envelope))
    except (VaultError, ValueError) as exc:
        raise ResumeError('Saved work could not be resumed.') from exc
    if not isinstance(payload, dict):
        raise ResumeError('Saved work could not be resumed.')
    return payload


def lookup_hashes(name: str, value: str) -> list[str]:
    """The keyed hashes of a presented value under every master key of this server (a callback looks
    its workspace up by them; the active key's hash is the one stored for new values)."""
    out = []
    for key in key_ring():
        lk = hmac.new(key.key, b'kalmex-vault-lookup-v1', hashlib.sha256).digest()
        out.append(hmac.new(lk, f'{name}\0{value}'.encode(), hashlib.sha256).hexdigest())
    return out


def hint(value: str) -> str:
    """What a screen may show of a stored key: its last four characters, only for long values."""
    v = value.strip()
    return ('...' + v[-4:]) if len(v) >= 16 else ''


# ------------------------------------------------------------------ redaction of every decrypted value

# The answers of a business are masked with that business's own keys and with nobody else's: what one business saves
# can never change what another one reads. A key belongs to its name, so a replaced or removed one leaves the list.
_known: dict[str, dict[str, str]] = {}          # workspace -> {key name: value}
_known_lock = threading.Lock()
OWN_KEY_PREFIX = 'local-model-key:'            # a person's own key, kept in its own table (services/ai/local_models.py)
_patterns: dict = {}                            # workspace -> its compiled pattern (None: nothing to mask)
# A shorter value is not masked in answers: it can be an ordinary word (a field name, "true", a placeholder), and
# masking that would break the answer. Real keys and tokens are longer.
MASKED_FROM = 16
# Connection tokens (feature 5.1, names conn:<id>:access and conn:<id>:refresh) change every hour per
# connection: they are not kept for good (a list that grew with every refresh rebuilt its pattern for every
# new token, about 3 s per response at 20,000). The RECENT_TOKENS newest are masked exactly; every token of
# a known provider is masked by its shape (voice_worker/log_security.TOKEN_SHAPE) however old it is.
TRANSIENT_PREFIX = 'conn:'
RECENT_TOKENS = 256
_recent: 'OrderedDict[tuple[str, str], None]' = OrderedDict()       # (workspace, token), the newest last


def _token_shape():
    try:
        from voice_worker.log_security import TOKEN_SHAPE
        return TOKEN_SHAPE
    except Exception:  # noqa: BLE001 - the exact values still apply
        return ''


_SHAPE = _token_shape()
_SHAPE_BYTES = re.compile(_SHAPE.encode('ascii')) if _SHAPE else None


def _remember(workspace_id: str, value: str, name: str):
    """Mask this value in every log line, and in the answers of its own business: a pasted key while it is stored
    under this name, a connection token (`name` conn:...) while it is one of the RECENT_TOKENS newest (and by its
    shape for good)."""
    if not value:
        return
    ws = str(workspace_id)
    transient = name.startswith(TRANSIENT_PREFIX)
    with _known_lock:
        if transient:
            if (ws, value) in _recent:
                _recent.move_to_end((ws, value))
            else:
                _recent[(ws, value)] = None
                _patterns.pop(ws, None)
                while len(_recent) > RECENT_TOKENS:
                    _patterns.pop(_recent.popitem(last=False)[0][0], None)
        elif _known.setdefault(ws, {}).get(name) != value:
            _known[ws][name] = value
            _patterns.pop(ws, None)
    try:
        from voice_worker.log_security import register_recent, register_secret
        (register_recent if transient else register_secret)(value)
    except Exception:  # noqa: BLE001 - the response guard below still has it
        pass


def _unmask(workspace_id: str, name: str):
    """A removed key is no longer masked in the answers of its business."""
    with _known_lock:
        if _known.get(str(workspace_id), {}).pop(name, None) is not None:
            _patterns.pop(str(workspace_id), None)


def _pattern_of(workspace_id: str):
    ws = str(workspace_id)
    with _known_lock:
        if ws not in _patterns:
            values = {*_known.get(ws, {}).values(), *(token for owner, token in _recent if owner == ws)}
            ordered = sorted((v for v in values if len(v) >= MASKED_FROM), key=len, reverse=True)
            _patterns[ws] = re.compile('|'.join(map(re.escape, ordered)).encode('utf-8')) if ordered else None
        return _patterns[ws]


def known_count() -> int:
    return sum(len(held) for held in _known.values())


def recent_count() -> int:
    return len(_recent)


# ------------------------------------------------------------------ reading (server use only)

def _rows(workspace_id: str, names: Optional[list[str]] = None) -> list[dict]:
    """The encrypted rows of one workspace. Inside a person's request: first the key NAMES with the
    person's own token (members may see names), and only when the workspace holds keys the encrypted
    values through the reviewed vault scope (supabase_client.VaultRequest, service role bound to the
    request's workspace). A workspace without keys never touches the service key."""
    from services.supabase_client import VaultRequest, get_supabase, in_request
    if in_request():
        held = (get_supabase().table(TABLE).select('name').eq('user_id', str(workspace_id)).execute().data or [])
        if not held:
            return []
        return VaultRequest(workspace_id).rows(names)
    return get_supabase().rpc(VALUES_FUNCTION, {'p_user': str(workspace_id), 'p_names': names}).execute().data or []


_values: dict[str, tuple[float, dict[str, Optional[str]]]] = {}
_values_lock = threading.Lock()


def fresh(workspace_id: Optional[str]) -> bool:
    hit = _values.get(str(workspace_id)) if workspace_id else None
    return bool(hit) and time.monotonic() - hit[0] < CACHE_SECONDS


def load(workspace_id: str, *, force: bool = False, strict: bool = False) -> dict[str, Optional[str]]:
    """Read one workspace. Strict diagnostics raise on unreadable storage or ciphertext.

    Other callers retain cached values on storage errors and None for keys needing re-entry.
    """
    ws = str(workspace_id)
    hit = _values.get(ws)
    if hit and not force and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    try:
        rows = _rows(ws)
    except Exception as exc:  # noqa: BLE001 - a read failure means "not configured", never a crash
        if strict:
            raise VaultError('vault unavailable') from None
        logger.warning('vault values unavailable for one workspace: %s', type(exc).__name__)
        return hit[1] if hit else {}
    out: dict[str, Optional[str]] = {}
    for row in rows:
        try:
            value = decrypt(ws, row['name'], row)
            _remember(ws, value, row['name'])
            out[row['name']] = value
        except VaultError:
            if strict:
                raise VaultError('vault unreadable') from None
            out[row['name']] = None
    for name in [n for n in list(_known.get(ws, {})) if n not in out and not n.startswith(OWN_KEY_PREFIX)]:
        _unmask(ws, name)               # removed through another server process
    with _values_lock:
        _values[ws] = (time.monotonic(), out)
    return out


async def warm(workspace_id: Optional[str]):
    if workspace_id and not fresh(workspace_id):
        import asyncio
        await asyncio.to_thread(load, workspace_id)


def forget(workspace_id: Optional[str] = None):
    with _values_lock:
        if workspace_id is None:
            _values.clear()
        else:
            _values.pop(str(workspace_id), None)


def _workspace(workspace_id: Optional[str]) -> str:
    if workspace_id:
        return str(workspace_id)
    from services.tenancy import current_workspace_id
    ws = current_workspace_id()
    if not ws:
        raise VaultError('no workspace: the vault holds keys per workspace')
    return ws


def read(name: str, workspace_id: Optional[str] = None) -> Optional[str]:
    """The plain value of one key of the workspace (None when missing or needing re-entry)."""
    return load(_workspace(workspace_id)).get(name)


def held_names(workspace_id: Optional[str] = None) -> set[str]:
    """Names of the workspace's usable keys. Reads names and status only: nothing is decrypted and no
    value enters the cache, so it is safe on every prompt build."""
    from services.supabase_client import get_supabase
    ws = _workspace(workspace_id)
    rows = get_supabase().table(TABLE).select('name,status').eq('user_id', ws).execute().data or []
    return {r['name'] for r in rows if (r.get('status') or 'ok') == 'ok'}


# ------------------------------------------------------------------ writing (owners and admins)

def check_name(name: str):
    if not isinstance(name, str) or not NAME.match(name):
        raise VaultError('a key name is a letter, then up to 79 letters, digits, _ . : or -')


def put(name: str, value: str, workspace_id: Optional[str] = None, person_id: Optional[str] = None,
        lookup: bool = False) -> dict:
    """Store (or replace) one key, encrypted with the active master key. Returns its listing row."""
    from datetime import datetime, timezone
    from services.supabase_client import get_supabase
    check_name(name)
    if not isinstance(value, str) or not value.strip():
        raise VaultError('the value is empty')
    value = value.strip()
    if len(value) > MAX_VALUE:
        raise VaultError(f'the value is longer than {MAX_VALUE} characters')
    ws = _workspace(workspace_id)
    sealed = encrypt(ws, name, value)
    shown = hint(value)
    # the database checks the role (owners and admins) and stores it with who stored it
    get_supabase().rpc(PUT_FUNCTION, {'p_user': ws, 'p_name': name, 'p_ciphertext': sealed['ciphertext'],
                                      'p_nonce': sealed['nonce'], 'p_master': sealed['key_id'], 'p_hint': shown,
                                      'p_lookup': lookup_hashes(name, value)[0] if lookup else None}).execute()
    _remember(ws, value, name)
    forget(ws)
    return {'name': name, 'hint': shown, 'status': 'ok', 'key_id': sealed['key_id'],
            'updated_at': datetime.now(timezone.utc).isoformat()}


def remove(name: str, workspace_id: Optional[str] = None) -> bool:
    from services.supabase_client import get_supabase
    check_name(name)
    ws = _workspace(workspace_id)
    get_supabase().table(TABLE).delete(returning='minimal').eq('user_id', ws).eq('name', name).execute()
    _unmask(ws, name)
    forget(ws)
    return True


def listing(workspace_id: Optional[str] = None, names: Optional[list[str]] = None, *, client=None) -> list[dict]:
    """Names, hints, master key ids and status of the workspace's keys; never a value. `names`: only these keys, for
    a caller that shows a fixed set (S18.317: the database is asked for the rows that are used)."""
    from services.supabase_client import get_supabase
    ws = _workspace(workspace_id)
    db = client if client is not None else get_supabase()
    query = db.table(TABLE).select(META_COLUMNS).eq('user_id', ws)
    if names is not None:
        query = query.in_('name', names)
    rows = query.order('name').execute().data or []
    return [{k: r.get(k) for k in ('name', 'hint', 'status', 'key_id', 'updated_at', 'updated_by')} for r in rows]


# ------------------------------------------------------------------ callbacks find their workspace

def workspace_for(name: str, presented: str) -> Optional[str]:
    """The workspace whose stored key `name` equals the value a callback presented, found by its keyed
    hash (nothing is decrypted). None when no workspace or more than one holds it (fail closed)."""
    from services.supabase_client import lookup_client
    if not presented or not configured():
        return None
    rows = (lookup_client('vault').table(TABLE).select('user_id,status').eq('name', name)
            .in_('lookup_hash', lookup_hashes(name, presented)).limit(2).execute().data or [])
    rows = [r for r in rows if r.get('status') == 'ok']
    return str(rows[0]['user_id']) if len(rows) == 1 else None


# ------------------------------------------------------------------ start-up check and rotation

def check_all() -> dict:
    """Mark every stored value that no master key of this server opens "needs_reentry" (and every one
    that opens again "ok"). Runs at start-up in its trusted scope; never raises."""
    from services.supabase_client import get_supabase
    counts = {'ok': 0, 'needs_reentry': 0, 'changed': 0}
    try:
        db = get_supabase()          # the start-up or admin scope's trusted client
        rows = db.table(TABLE).select('id,user_id,name,ciphertext,nonce,key_id,status').execute().data or []
    except Exception as exc:  # noqa: BLE001
        logger.warning('vault check skipped: %s', type(exc).__name__)
        return {**counts, 'error': type(exc).__name__}
    for row in rows:
        try:
            # known to the log and response guards from the start, not only once a request loads it
            _remember(row['user_id'], decrypt(str(row['user_id']), row['name'], row), row['name'])
            status = 'ok'
        except VaultError:
            status = 'needs_reentry'
        counts[status] += 1
        if status != row.get('status'):
            counts['changed'] += 1
            try:
                db.table(TABLE).update({'status': status}, returning='minimal').eq('id', row['id']).execute()
            except Exception as exc:  # noqa: BLE001
                logger.warning('vault status not saved: %s', type(exc).__name__)
    forget()
    logger.info('vault check: %s values open, %s need re-entry, %s changed status',
                counts['ok'], counts['needs_reentry'], counts['changed'])
    return counts


ROTATION_PASSES = 5


def rotate(workspace_id: Optional[str] = None, passes: int = ROTATION_PASSES) -> dict:
    """Re-encrypt every value (of one workspace, or all) that is not under the active master key, with
    the active key, and refresh its lookup hash. Values no key opens are left as they are (needs
    re-entry). Trusted scope only (job or admin).

    No write is ever lost. Each re-encrypted value replaces the row only while the row still holds the
    ciphertext the rotation read (a compare-and-swap on the ciphertext), so a value another server
    wrote in between (one still running with the old active key, during a rolling deploy) is never
    overwritten with the older value: that row is read again in the next pass and rotated then.
    Passes repeat until a pass meets no such change (at most `passes`). A value written under an old
    key after the rotation finished still opens with that key, which stays in the ring until every
    server runs the new one; the next rotation (every start-up runs one) moves it."""
    from datetime import datetime, timezone
    from services.supabase_client import get_supabase
    key = active_key()
    db = get_supabase()              # the start-up or admin scope's trusted client

    def rows(older_only: bool) -> list[dict]:
        query = db.table(TABLE).select('id,user_id,name,ciphertext,nonce,key_id,lookup_hash,status')
        if workspace_id:
            query = query.eq('user_id', str(workspace_id))
        if older_only:
            query = query.neq('key_id', key.key_id)
        return query.execute().data or []

    counts = {'rotated': 0, 'already_current': 0, 'needs_reentry': 0, 'changed_meanwhile': 0, 'passes': 0}
    current_at_start = sum(1 for r in rows(False) if r['key_id'] == key.key_id)
    unopened: set = set()
    for number in range(1, max(1, passes) + 1):
        counts['passes'] = number
        raced = 0
        unopened = set()
        for row in rows(True):
            try:
                value = decrypt(str(row['user_id']), row['name'], row)
            except VaultError:
                unopened.add(row['id'])
                if row.get('status') != 'needs_reentry':
                    db.table(TABLE).update({'status': 'needs_reentry'}, returning='minimal').eq('id', row['id']) \
                        .eq('ciphertext', row['ciphertext']).execute()
                continue
            sealed = encrypt(str(row['user_id']), row['name'], value, key)
            change = {**sealed, 'status': 'ok', 'updated_at': datetime.now(timezone.utc).isoformat()}
            if row.get('lookup_hash'):
                change['lookup_hash'] = lookup_hashes(row['name'], value)[0]
            done = (db.table(TABLE).update(change).eq('id', row['id']).eq('key_id', row['key_id'])
                    .eq('ciphertext', row['ciphertext']).execute().data) or []
            if done:
                counts['rotated'] += 1
            else:                   # written meanwhile: the next pass reads the new value
                raced += 1
        counts['changed_meanwhile'] += raced
        if not raced:
            break
    counts['already_current'] = current_at_start
    counts['needs_reentry'] = len(unopened)
    forget()
    logger.info('vault rotation to key %s: %s re-encrypted, %s already current, %s need re-entry, '
                '%s written meanwhile and read again (%s passes)', key.key_id, counts['rotated'],
                counts['already_current'], counts['needs_reentry'], counts['changed_meanwhile'], counts['passes'])
    return counts


def status() -> dict:
    """For health checks: is a master key configured, which id is active (never a key)."""
    try:
        ring = key_ring()
        return {'configured': bool(ring), 'active_key_id': ring[0].key_id if ring else None,
                'key_ids': [k.key_id for k in ring], 'problem': ring_problem()}
    except VaultError as exc:
        return {'configured': False, 'error': str(exc), 'problem': ring_problem()}


# ------------------------------------------------------------------ the response guard

def scrub_bytes(body: bytes, workspace_id: Optional[str] = None) -> bytes:
    """Mask every key of this business, and every token of a known shape, with as many '*' as it has
    bytes (the length stays, so a response whose length was already announced stays valid)."""
    if not body:
        return body
    for rx in (_pattern_of(workspace_id) if workspace_id else None, _SHAPE_BYTES):
        if rx is not None:
            body = rx.sub(lambda m: b'*' * len(m.group(0)), body)
    return body


class SecretScrubber:
    """ASGI middleware (outermost): no response body carries a key of the business it belongs to. The
    routes never put one there; this is the last line if one slips into an error text. Whose answer it is, is
    known once the auth gate further in has put the principal in the scope; a public answer has none."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)

        async def guarded(message):
            if message.get('type') == 'http.response.body' and message.get('body'):
                who = (scope.get('state') or {}).get('principal')
                clean = scrub_bytes(message['body'], getattr(who, 'workspace_id', None))
                if clean != message['body']:
                    logger.error('a stored key was about to leave in a response body; it was masked')
                    message = {**message, 'body': clean}
            await send(message)
        return await self.app(scope, receive, guarded)
