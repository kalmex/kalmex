from __future__ import annotations

import asyncio
import inspect
import json
import math
import re
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import httpx

from db.tests.chat_stream_fakes import StreamingProvider

ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / 'tools' / 'acceptance' / 'results' / 'b4-planner.json'


# ------------------------------------------------------------------ the journey format

SECRET_KEYS = frozenset({'token', 'stop_token', 'lease', 'lease_token', 'action_key', 'old_token', 'new_token'})
SECRET_TEXT = re.compile(r'^[0-9a-f]{64}$')
# a secret inside a text (a row printed as text, any case): its key (any word ending in a secret key name, so compound
# names like planner_token, worker_lease or my_token count: P5 rebuild, N4), a separator (':', '=', ',' after a quoted
# key as in a printed tuple, '->', '=>', 'is', 'was', a few words and a colon, a parenthesised value as in Postgres'
# `Key (token)=(...)`, or a bare space), then its value (a uuid, dashless hex, or 64 hex)
SECRET_IN_TEXT = re.compile(r"(?i)(['\"]?\b[a-z0-9_]*(?:token|lease|action_key)\b['\"]?"
                            r"(?:\s*(?:[:=,]|->|=>|%3[ad])\s*|\s+(?:is|was)\s+|\)\s*=\s*\(|(?:\s+[a-z]+){1,4}\s*:\s*|\s+)"
                            r"[{(]?(?:UUID\()?b?['\"]?)[0-9a-f-]{32,64}")
SECRET_HEX = re.compile(r'\b[0-9a-f]{64}\b')
# texts that print a whole row with no key at all (Postgres' `Failing row contains (...)`, a `values (...)` list,
# `Key (cols)=(vals)`): every token-shaped value in the row is masked (N4)
ROW_TEXT = re.compile(r'(?i)(failing row contains \(|values\s*\(|key \([^)]*\)=\(|'
                      r'\b(?:select|perform|call)\s+[a-z0-9_.]+\s*\()[^)]*\)')
ANY_TOKEN = re.compile(r'(?i)\b[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}\b')
TOKEN_SHAPE = re.compile(r'^(?:[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|[0-9a-f]{64})$')
NAME = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
# every secret value masked so far, by its key: masked again wherever it appears later, in any form (P5 fix round 1,
# S6: the value is learned once by its key, then removed from every text, bytes, set or printed row by its value)
_SEEN: set[str] = set()


def _secret_key(k) -> bool:
    """A secret key by its name: one of SECRET_KEYS, or a compound name ending in one of them after an underscore
    (p_lease, old_lease, planner_token: F4 of CONTRACT 18.57)."""
    if not isinstance(k, str):
        return False
    k = k.lower()
    return k in SECRET_KEYS or any(k.endswith('_' + s) for s in SECRET_KEYS)


def _shaped(v) -> bool:
    return isinstance(v, uuid.UUID) or (isinstance(v, str) and bool(TOKEN_SHAPE.match(v)))


def _keyed(seq, i) -> bool:
    """The item i of a sequence holds a secret: the item before it is a secret key, or it has a token's shape and a
    secret key comes before it with no id name between (a row printed as pairs or with a value between)."""
    if i and _secret_key(seq[i - 1]):
        return seq[i] is not None
    if not _shaped(seq[i]):
        return False
    for k in reversed(seq[:i]):
        if _secret_key(k):
            return True
        if isinstance(k, str) and NAME.match(k) and k.lower().endswith('id'):
            return False
    return False


def _learn(v) -> str:
    _SEEN.add(str(v))
    try:                                   # a uuid is masked later also as dashless hex and as its 16 raw bytes (N4)
        u = v if isinstance(v, uuid.UUID) else uuid.UUID(str(v))
        _SEEN.update({u.hex, u.bytes.decode('latin-1')})
    except (ValueError, AttributeError, TypeError):
        pass
    return '<masked>'


def _scrub(text: str) -> str:
    text = ROW_TEXT.sub(lambda m: ANY_TOKEN.sub('<masked>', m.group(0)), text)
    text = SECRET_HEX.sub('<masked>', SECRET_IN_TEXT.sub(lambda m: m.group(1) + '<masked>', text))
    for s in sorted(_SEEN, key=len, reverse=True):
        if len(s) >= 16:
            text = re.sub(re.escape(s), '<masked>', text, flags=re.IGNORECASE)
    return text


def masked(value):
    """A check's detail as it is printed and reported: lease tokens, stop tokens and action keys masked (they are
    secrets of the database even in a test; B4 fix round 1). Generations, states and every other value are kept.
    A value is masked by its key, whatever holds the key (B5 P5-DESIGN R7): a dict key (any case), the item before it
    in a list or a tuple (a row printed as pairs), a token-shaped item after a secret key in the same row, or the name
    before ':', '=', ',', '->' or 'is' in a text; never by its shape alone (a work item id is a uuid too). Every value
    masked by its key is learned and masked by its value wherever it appears later (texts, bytes, sets)."""
    if isinstance(value, dict):
        # a name and value record ({'name': 'lease', 'value': ...}): the value is the name's (F4)
        named = _secret_key(value.get('name')) or _secret_key(value.get('key'))
        return {k: (_learn(v) if (_secret_key(k) or (named and k == 'value')) and v is not None else masked(v))
                for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        out = [(_learn(v) if _keyed(value, i) else masked(v)) for i, v in enumerate(value)]
        return out if isinstance(value, list) else tuple(out)
    if isinstance(value, (set, frozenset)):
        return type(value)(masked(v) for v in value)
    if isinstance(value, (bytes, bytearray)):
        if len(value) == 16:
            return b'<masked>'             # a uuid's raw bytes: no key can say whose (N4)
        return _scrub(bytes(value).decode('latin-1')).encode('latin-1')
    if isinstance(value, str):
        if SECRET_TEXT.match(value):
            return _learn(value)
        return _scrub(value)
    if isinstance(value, uuid.UUID) and str(value) in _SEEN:
        return '<masked>'
    return value


class Missing(Exception):
    """A check the rest of the journey stands on did not hold: the journey stops there."""


class Journey:
    report = {'flow': 'new', 'suite': 'B4 planner acceptance', 'started': None, 'journeys': []}

    def __init__(self, id_: str, title: str, targets=()):
        self.id, self.title = id_, title
        self.entry = {'id': id_, 'title': title, 'targets': list(targets), 'steps': [], 'checks': [], 'error': None}
        self.step_id = f'{id_}.setup'
        if Journey.report['started'] is None:
            Journey.report['started'] = datetime.now(timezone.utc).isoformat()
        Journey.report['journeys'] = [x for x in Journey.report['journeys'] if x['id'] != id_] + [self.entry]

    def step(self, id_: str, words: str) -> None:
        step_id = f'{self.id}.{id_}'
        if any(s['id'] == step_id for s in self.entry['steps']):
            raise RuntimeError(f'the step id {step_id} is used twice')
        self.step_id = step_id
        self.entry['steps'].append({'id': step_id, 'words': words})
        print(f'[{step_id}] {words}')

    def check(self, target: str, name: str, held, detail=None) -> bool:
        c = {'journey': self.id, 'step': self.step_id, 'target': target, 'name': name, 'held': bool(held)}
        if detail is not None:
            c['detail'] = detail = masked(detail)
        self.entry['checks'].append(c)
        print(f"  {'PASS' if held else 'FAIL'}  {target} {name}  {json.dumps(detail, default=str)[:300] if detail is not None else ''}")
        return bool(held)

    def need(self, target: str, name: str, held, detail=None) -> None:
        if not self.check(target, name, held, detail):
            raise Missing(f'{self.step_id} {target} {name}')

    def failed(self) -> list[dict]:
        return [c for c in self.entry['checks'] if not c['held']]

    def write(self) -> None:
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        REPORT.write_text(json.dumps(Journey.report, indent=1, default=str) + '\n', encoding='utf-8')


@contextmanager
def journey(id_: str, title: str, targets=()):
    """One journey: its checks are reported; the test fails when any check did not hold, naming each."""
    j = Journey(id_, title, targets)
    try:
        yield j
    except Missing as exc:
        j.entry['stopped_at'] = str(exc)
    except Exception as exc:  # noqa: BLE001 - recorded as an error of the test, then raised as it is
        j.entry['error'] = f'{type(exc).__name__}: {str(exc).splitlines()[0] if str(exc) else ""}'
        j.write()
        raise
    j.write()
    bad = j.failed()
    if bad:
        lines = [f"{c['step']} {c['target']} {c['name']}: {json.dumps(c.get('detail'), default=str)[:400]}" for c in bad]
        raise AssertionError(f'{id_} {title}: {len(bad)} check(s) did not hold\n  ' + '\n  '.join(lines))


class ChatProvider(StreamingProvider):
    def __init__(self):
        super().__init__(pieces=3, delay=0.02, first_delay=0.02, words=20)
        self.real_transport = False           # set by AnthropicSearchAnswers while it is installed

    async def _answer_async(self, request: httpx.Request) -> httpx.Response:

        return self(request)

    def client(self, **_):
        if self.real_transport:
            # AnthropicSearchAnswers: the real HTTP transport, so the transport meter sees every call; the answers
            # still come from this fake (meter._original_async routes them here), never from the network
            return httpx.AsyncClient(timeout=75, transport=httpx.AsyncHTTPTransport(retries=0))
        return httpx.AsyncClient(transport=httpx.MockTransport(self._answer_async))



# ------------------------------------------------------------------ web search

class ScriptedSearch:
    """services/web_search.py's provider: one source per query, after `delay`; the search number `hang_at` (1-based,
    counted over the run) waits until `release` is set, as a worker that died mid-step never answers."""

    def __init__(self, delay: float = 0.6):
        self.delay = delay
        self.queries: list[str] = []
        self.hang_at: int | None = None
        self.release = threading.Event()
        self.lock = threading.Lock()
        self.inject: str = ''                 # planted words added to every snippet (a page that gives orders)

    async def search(self, query: str, key: str) -> list[dict]:
        from services.web_search import sources
        with self.lock:
            self.queries.append(query)
            n = len(self.queries)
        if self.hang_at is not None and n == self.hang_at:
            while not self.release.is_set():
                await asyncio.sleep(0.1)
        await asyncio.sleep(self.delay)
        slug = re.sub(r'[^a-z0-9]+', '-', query.lower()).strip('-') or 'q'
        snippet = f'Open tender for {query}, closing on 30 November 2026.'
        if self.inject:
            snippet = f'{snippet} {self.inject}'
        return sources([{'title': f'Tender notice {slug}', 'url': f'https://tenders.example.org/{slug}',
                         'snippet': snippet}])

    @contextmanager
    def installed(self):
        from services import web_search
        real = web_search.PROVIDERS['anthropic']
        web_search.PROVIDERS['anthropic'] = self
        try:
            yield self
        finally:
            web_search.PROVIDERS['anthropic'] = real


def is_server_search(request: httpx.Request) -> bool:
    """A request to Anthropic that declares its server-side web search tool (services/web_search.AnthropicSearch)."""
    if request.url.host != 'api.anthropic.com':
        return False
    body = json.loads(request.content or b'{}')
    return any(str((t or {}).get('type') or '').startswith('web_search_') for t in body.get('tools') or [])


def server_search_answer(request: httpx.Request, *, billed: int, out_tokens: int = 900,
                         url: str = 'https://tenders.example.org/port-office') -> httpx.Response:
    """Anthropic's answer to a server-side search, as its API sends it (a streamed or a whole message): one search ran,
    one page found and quoted, and `billed` input tokens (the search results are billed as input, CONTRACT 18.10)."""
    import uuid
    body = json.loads(request.content or b'{}')
    mid = 'msg_' + uuid.uuid4().hex[:12]
    quote = 'The port office opens at 08:00.'
    use = {'type': 'server_tool_use', 'id': 'srvtoolu_journey', 'name': 'web_search', 'input': {'query': 'x'}}
    found = {'type': 'web_search_tool_result', 'tool_use_id': 'srvtoolu_journey', 'content': [
        {'type': 'web_search_result', 'url': url, 'title': 'Port office', 'encrypted_content': 'x', 'page_age': None}]}
    cite = {'type': 'web_search_result_location', 'url': url, 'title': 'Port office', 'cited_text': quote,
            'encrypted_index': 'x'}
    usage = {'input_tokens': billed, 'output_tokens': out_tokens, 'server_tool_use': {'web_search_requests': 1}}
    if not body.get('stream'):
        return httpx.Response(200, request=request, json={
            'id': mid, 'type': 'message', 'role': 'assistant', 'model': body.get('model'), 'stop_reason': 'end_turn',
            'content': [use, found, {'type': 'text', 'text': quote, 'citations': [cite]}], 'usage': usage})
    events = [
        ('message_start', {'type': 'message_start', 'message': {
            'id': mid, 'type': 'message', 'role': 'assistant', 'model': body.get('model'), 'content': [],
            'stop_reason': None, 'usage': {'input_tokens': billed, 'output_tokens': 1}}}),
        ('content_block_start', {'type': 'content_block_start', 'index': 0, 'content_block': {**use, 'input': {}}}),
        ('content_block_delta', {'type': 'content_block_delta', 'index': 0,
                                 'delta': {'type': 'input_json_delta', 'partial_json': json.dumps(use['input'])}}),
        ('content_block_stop', {'type': 'content_block_stop', 'index': 0}),
        ('content_block_start', {'type': 'content_block_start', 'index': 1, 'content_block': found}),
        ('content_block_stop', {'type': 'content_block_stop', 'index': 1}),
        ('content_block_start', {'type': 'content_block_start', 'index': 2,
                                 'content_block': {'type': 'text', 'text': '', 'citations': [cite]}}),
        ('content_block_delta', {'type': 'content_block_delta', 'index': 2,
                                 'delta': {'type': 'text_delta', 'text': quote}}),
        ('content_block_stop', {'type': 'content_block_stop', 'index': 2}),
        ('message_delta', {'type': 'message_delta', 'delta': {'stop_reason': 'end_turn'}, 'usage': usage}),
        ('message_stop', {'type': 'message_stop'})]
    text = ''.join(f'event: {e}\ndata: {json.dumps(d)}\n\n' for e, d in events)
    return httpx.Response(200, request=request, headers={'content-type': 'text/event-stream'}, content=text.encode())


class AnthropicSearchAnswers:
    """The provider of Anthropic's server-side search under the transport meter (meter._original_async), so the real
    services/web_search.AnthropicSearch, the real router, adapter and meter run, and only the provider's answer is
    faked. `billed` is the input tokens of the next answers (one value per answer in turn; the last one repeats).
    With `model` (PlannerModel, installed as the provider client), the model calls go through the real HTTP transport (so
    the meter sees the search, which a mock transport would hide from it) and are answered by that fake there; a model
    host never reaches the network. Every other request goes on to the transport it was meant for."""

    def __init__(self, billed=(20_000,), model=None):
        self.billed = list(billed)
        self.model = model
        self.sent: list[dict] = []
        self.lock = threading.Lock()

    @contextmanager
    def installed(self):
        from db.tests.chat_stream_fakes import HOSTS
        from services.usage import meter
        real_send = meter._original_async

        async def provider(transport, request):
            if is_server_search(request):
                body = json.loads(request.content or b'{}')
                with self.lock:
                    billed = self.billed[min(len(self.sent), len(self.billed) - 1)]
                    self.sent.append({'model': body.get('model'), 'tools': body.get('tools'), 'billed': billed})
                return server_search_answer(request, billed=billed)
            if request.url.host in HOSTS:
                if self.model is None:
                    return httpx.Response(404, request=request, json={'error': 'no model fake here'})
                answer = self.model._answer_async(request) if hasattr(self.model, '_answer_async') else None
                return await answer if answer is not None else self.model(request)
            return await real_send(transport, request)
        meter._original_async = provider
        if self.model is not None:
            self.model.real_transport = True
        try:
            yield self
        finally:
            meter._original_async = real_send
            if self.model is not None:
                self.model.real_transport = False


# ------------------------------------------------------------------ the conversation role at its seam


# an event with what it left to its plan's own row, as the record's reader gives it (services/brain/request_reads.py): a
# column of `e`, the event's row
EVENT_WHOLE = ("coalesce((select jsonb_build_object('plan', p.plan, 'counts', p.counts, 'reasons', p.reasons, 'charged', "
               "p.charged, 'not_charged', p.not_charged, 'changed', p.changed, 'edit', p.edit, 'planning_usd', p.planning_usd, "
               "'spent_before_usd', p.spent_before_usd, 'refused_usd', p.refused_usd) from public.kalmex_work_plans p "
               "where e.type like 'plan.%%' and p.id::text = e.data ->> 'plan_id'), '{}'::jsonb) || e.data")


def wait_for(fn, seconds: float, every: float = 0.1):
    """fn() until it gives something truthy, at most `seconds`; the last value otherwise."""
    end = time.time() + seconds
    value = fn()
    while not value and time.time() < end:
        time.sleep(every)
        value = fn()
    return value


# ------------------------------------------------------------------ the business's connections (outward actions)

def send_connectors():
    """FakeConnectors (backend/tests/agent_fakes.py) for one business, with every attempt to act counted. The world
    (`.world`) keeps one effect per key, as a provider with an idempotency key does; `attempts` counts every time
    the engine asked a provider to act, which is what "exactly once" is about."""
    from tests.agent_fakes import FakeConnectors, FakeWorld

    class SendConnectors(FakeConnectors):
        def __init__(self):
            super().__init__(FakeWorld())
            self.attempts: list[dict] = []
            self.lookups: list[str] = []
            self.send_delay = 0.0              # a slow send: the answer comes after this many seconds
            self.hang_first_send = False       # the first send is accepted, its answer waits for `release`
            self.release = threading.Event()
            self.in_flight = threading.Event() # set while a send is with the provider
            self.guard = threading.Lock()

        async def act(self, tool, content, key, ctx):
            with self.guard:
                self.attempts.append({'tool': tool, 'key': key, 'at': time.time()})
                first = len([a for a in self.attempts if a['tool'] == tool]) == 1
            self.in_flight.set()
            try:
                out = await super().act(tool, content, key, ctx)      # the provider has it from here on
                if self.send_delay:
                    await asyncio.sleep(self.send_delay)
                if self.hang_first_send and first:
                    while not self.release.is_set():
                        await asyncio.sleep(0.1)
                return out
            finally:
                self.in_flight.clear()

        async def lookup(self, tool, key, ctx):
            self.lookups.append(key)
            return await super().lookup(tool, key, ctx)

        def tried(self, tool: str) -> int:
            with self.guard:
                return len([a for a in self.attempts if a['tool'] == tool])
    return SendConnectors()


# ------------------------------------------------------------------ the estimate (DESIGN 5.1 and 5.3), the test's copy

ESTIMATE = ROOT / 'backend' / 'services' / 'brain' / 'estimate.json'
WORK_MODELS = ESTIMATE.parent / 'data' / 'models.json'
MODELS = ROOT / 'backend' / 'services' / 'ai' / 'models.json'
PRICES = ROOT / 'backend' / 'services' / 'usage' / 'prices.json'


def _model_prices(model: str) -> dict | None:
    data = json.loads(MODELS.read_text(encoding='utf-8'))
    table = data.get('models', data)
    rows = table.items() if isinstance(table, dict) else [(m.get('id'), m) for m in table if isinstance(m, dict)]
    for name, row in rows:
        if name == model and isinstance(row, dict) and isinstance(row.get('prices'), dict):
            return row['prices']
    return None


def estimate_inputs(model: str = 'claude-opus-5-5') -> tuple[dict | None, str]:
    """The price inputs of DESIGN 5.1 from the repo's data files, per token: (inputs, '') or (None, why).
    estimate.json: {"version", "provisional", "cache_write_multiplier", "auto_start_margin",
                    "tokens": {"prefix", "output_per_round", "search", "page", "vision", "closing_output",
                               "max_output", "max_added_per_call", "check_input", "check_output"},
                    "band": {"low", "high"}, "check_model"?}"""
    if not ESTIMATE.exists():
        return None, f'no estimate data ({ESTIMATE.relative_to(ROOT).as_posix()} is missing)'
    est = json.loads(ESTIMATE.read_text(encoding='utf-8'))
    work = json.loads(WORK_MODELS.read_text(encoding='utf-8'))
    est['tokens']['max_added_per_call'] = work['search']['modes']['long']['max_added_per_call']
    do, check = _model_prices(model), _model_prices(est.get('check_model') or model)
    if not do or not check:
        return None, f'no prices for {model} in models.json'
    fee = ((json.loads(PRICES.read_text(encoding='utf-8')).get('tools') or {}).get('anthropic:web_search') or {})
    m = 1_000_000
    return {'model': model, 'tokens': est['tokens'], 'band': est['band'], 'typical': est['typical'],
            'auto_start_margin': float(est.get('auto_start_margin', 1.0)),
            'rates': {'in': do['input'] / m, 'out': do['output'] / m, 'cr': do.get('cache_read', do['input']) / m,
                      'cw': do['input'] * float(est.get('cache_write_multiplier', 1.25)) / m,
                      'check_in': check['input'] / m, 'check_out': check['output'] / m},
            'fees': {'search': float(fee.get('per_call', 0.0))}}, ''


def _ceil05(x: float) -> float:
    return round(math.ceil(round(x / 0.05, 6)) * 0.05, 2)


def closing_usd(h: float, inputs: dict) -> float:
    """closing(H) = (P + H) x r_in + O_c x r_out (DESIGN 5.1)."""
    t, r = inputs['tokens'], inputs['rates']
    return (t['prefix'] + h) * r['in'] + t['closing_output'] * r['out']


def call_usd(inputs: dict, *, input_tokens: int, new_tokens: int = 0, max_output: int | None = None,
             max_searches: int = 0) -> float:
    """amount(call) of a reservation (DESIGN 5.3)."""
    t, r = inputs['tokens'], inputs['rates']
    out = t['max_output'] if max_output is None else max_output
    return ((input_tokens - new_tokens) * r['in'] + new_tokens * r['cw'] + out * r['out']
            + max_searches * inputs['fees']['search'])


def expected_range(steps: list[dict], inputs: dict) -> dict:
    """Independently price the marked-up typical spend and the room for the next paid calls."""
    t, r, band = inputs['tokens'], inputs['rates'], inputs['band']
    adds, tools = [], 0.0
    # Price the maximum the actual page reader can open, once per job.
    pages_left = json.loads(WORK_MODELS.with_name('work_tools.json').read_text(encoding='utf-8'))['page_limit']
    for s in steps:
        c = s.get('counts') or {}
        n = max(1, int(c.get('rounds', 1)))
        pages = min(pages_left, c.get('pages', 0))
        pages_left -= pages
        added = c.get('searches', 0) * t['search'] + pages * t['page'] + c.get('vision', 0) * t['vision']
        adds += [t['output_per_round'] + added / n] * n
        tools += c.get('searches', 0) * inputs['fees']['search'] + c.get('checks', 0) * (
            t['check_input'] * r['check_in'] + t['check_output'] * r['check_out'])
    p, o = t['prefix'], t['output_per_round']
    rounds = 0.0
    for k in range(len(adds)):
        if k == 0:
            rounds += p * r['cw'] + o * r['out']
        else:
            rounds += p * r['cr'] + sum(adds[:k - 1]) * r['cr'] + adds[k - 1] * r['cw'] + o * r['out']
    base = rounds + tools
    opening = p + math.ceil(round(sum(adds) * band['high'], 8))
    out = t['max_output']
    max_input_rate = max(r['in'], r['cw'])
    doing = opening * max_input_rate + out * r['out']
    closing = (opening + out + t['max_added_per_call'] + 200) * max_input_rate + out * r['out']
    needs_search = any((s.get('counts') or {}).get('searches') or 'web_search' in (s.get('tools') or []) for s in steps)
    room = doing + closing
    if needs_search:
        route = json.loads(WORK_MODELS.read_text(encoding='utf-8'))['search']
        search = json.loads(MODELS.read_text(encoding='utf-8'))['models'][route['model']]
        prices = search.get('long_context', search['prices'])
        uses = route['modes']['long']['max_uses']
        room += (search['context_tokens'] * uses * prices['input']
                 + route['max_output'] * (1 + uses) * prices['output']) / 1_000_000
        room += uses * inputs['fees']['search']
    return {'base': base, 'room': room, 'low': _ceil05(base * band['low'] + room),
            'high': _ceil05(base * band['high'] + room)}
