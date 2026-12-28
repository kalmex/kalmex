"""The local model in talk-only mode. Only the server chooses which guide pages, buttons
and measured capabilities to show. No text from these requests can run a tool."""
from __future__ import annotations

import asyncio
import json
import re
import time
from contextlib import aclosing
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / 'brain' / 'data' / 'local_guide.json'
STATES = ('not_answering', 'talk_only', 'full')
MAX_INSTRUCTION_TOKENS = 2500
TALK_ONLY_LINE = 'Local model, talk only'
MAX_TURNS = 6
TURN_TOKENS = 250            # one earlier turn is cut to this many tokens (about 4 characters each)
TURNS_TOKENS = 1200         # all earlier turns together: fits the window of a small model beside the 1,000 token guide


@lru_cache(maxsize=1)
def guide() -> dict:
    return json.loads(DATA.read_text(encoding='utf-8'))


def state(setup, answered_test: bool, pass_state: str) -> str:
    """The one decision. `setup` None or a server that did not answer is not_answering; pass_state 'ok' (the stored pass of
    this exact model, services/ai/local_models.pass_state) is full; a model that answered the short test is talk_only."""
    if setup is None or not getattr(setup, 'model', ''):
        return 'not_answering'
    if pass_state == 'ok' and getattr(setup, 'chat_on', True):
        return 'full'
    return 'talk_only' if answered_test else 'not_answering'


def entries() -> dict[str, dict]:
    g = guide()
    out = {f'screen:{k}': {**v, 'screen': k} for k, v in g['screens'].items()}
    out.update({f'ability:{k}': {**v, 'name': k.replace('_', ' ')} for k, v in g['abilities'].items()})
    return out


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2}


def pick(question: str, n: int = 3) -> list[tuple[str, dict]]:
    """The entries that fit the question by plain word search: a topic phrase found in the question scores its length, a
    shared word scores one. Nothing scoring: no button."""
    q = ' ' + ' '.join(re.findall(r"[a-z0-9]+", question.lower())) + ' '
    qw = _words(question)
    scored = []
    for key, e in entries().items():
        score = sum(3 * len(t.split()) for t in e.get('topics', []) if ' ' + t + ' ' in q)
        score += len(qw & _words(e.get('what', '') + ' ' + e.get('name', ''))) if score else 0
        if score:
            scored.append((score, key, e))
    scored.sort(key=lambda s: (-s[0], s[1]))
    return [(k, e) for _, k, e in scored[:n]]


def connectable() -> list[str]:
    """The services a person can connect in Core 0, read from the code that defines them (the connectors registry: the
    provider services that give Kalmex at least one live tool), named by the guide's own data file. A service with no name
    there raises: a test holds the two together."""
    from services.connectors import registry
    names = guide()['service_names']
    return [names[key] for provider in registry.ADAPTERS for key in registry.live_services(provider)]


def _list(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ', '.join(items[:-1]) + ' and ' + items[-1]


def live_facts(keys: set[str], role: str) -> str:
    """The live state as one sentence: the role and the names of the providers with a working key (never a value, a
    customer or a member). Nothing else about the business is said: the model is told it cannot see it."""
    article = {'owner': 'an owner', 'admin': 'an admin'}.get(role or 'member', 'a member')
    return guide()['instruction']['live'].format(role=article, keys=', '.join(sorted(keys)) or 'none')


def instruction(live: str) -> str:
    """The whole guide, one fixed text: the role and what the model cannot do, every screen, every ability, the approvals
    and what this local model is. About 1,000 tokens."""
    g, i = guide(), guide()['instruction']
    screens = '\n'.join(
        f"- {v['name']}: {v['what'].format(services=_list(connectable()))} Open: {v['where']}."
        + (f" Needs {v['needs']}." if v['needs'] else '') for v in g['screens'].values())
    abilities = ' '.join(v['what'] for v in g['abilities'].values())
    text = '\n\n'.join([i['head'], i['screens_title'] + '\n' + screens, i['abilities'].format(abilities=abilities),
                         i['approvals'], i['local'], live])
    assert len(text) / 4 <= MAX_INSTRUCTION_TOKENS
    return text


class Route(Enum):
    PLAIN = '1'
    GUIDE = '2'
    EXTERNAL = '3'
    MIXED = '4'


@dataclass(frozen=True)
class Capabilities:
    explain: bool
    write: bool
    tools: bool
    seconds: float

    @property
    def kind(self):
        if self.explain:
            return 'both' if self.write else 'guide'
        return 'write' if self.write else 'none'

    def refusal(self, route):
        if route is None:
            return guide()['talk']['unclear']
        if route is Route.EXTERNAL:
            return guide()['talk']['access']
        if route in (Route.GUIDE, Route.MIXED) and not self.explain:
            return self.limit()
        if route in (Route.PLAIN, Route.MIXED) and not self.write:
            return self.limit()
        return ''

    def window(self):
        return {'explain': self.explain, 'write': self.write, 'tools': self.tools,
                'seconds': self.seconds, 'kind': self.kind}

    def limit(self):
        return guide()['talk']['limits'][self.kind]


def capabilities(ready):
    """Only use measurements from this person's opened, workspace-bound setup.
    The short text probe cannot certify tools. Only the existing tool check can."""
    result = (ready.setup.passed or {}).get('talk') or {}
    if (not ready.setup.allowed or not ready.seen.reachable or not ready.seen.lists(ready.model)
            or result.get('model') != ready.model or result.get('address') != ready.setup.address
            or result.get('digest') != ready.seen.digest(ready.model)):
        return None
    return _record(ready.setup, ready.seen, result)


def _record(setup, seen, result):
    from services.ai import local_models
    return Capabilities(result['explain'], result['write'], local_models.pass_valid(setup, seen), result['seconds'])


def window(setup):
    from services.ai import local_models
    if not setup or not setup.allowed or not setup.model or not (setup.passed or {}).get('talk'):
        return None
    if not local_models.self_hosted() or local_models.is_cloud(setup.model):
        return None
    seen = local_models.facts(setup.address)
    record = capabilities(local_models.Ready(setup, seen)) if seen.reachable else None
    return record.window() if record else None


def frame(picked, record):
    out = {'line': TALK_ONLY_LINE, 'limit': record.limit(), 'add_key_button': True}
    if picked:
        screen = picked[0][1]['screen']
        out['button'] = {'screen': screen, 'label': guide()['screens'][screen]['name']}
    return out


URL = re.compile(r"(?i)\b(?:https?://|www\.)\S+|\b[\w.+-]+@[\w-]+\.[\w.-]+")


def only_words(text) -> str:
    """A talk-only answer is its words. `text` is what the stream gave (sealed model text or plain). Tool calls in the output
    never get here (the request had no tool, and a stream's tool_call event is not read), so nothing the model writes runs.
    Links and e-mail addresses the model wrote are taken out (the address guard of a reply): the guide gives screens, not
    web addresses. Declared model-text use: the words go to the person only after this."""
    from services.ai.sealed import open_text
    return URL.sub('[link removed]', open_text(text) if text is not None else '').strip()


def talk_request(question: str, system: str, model: str, earlier=()):
    from services.ai.types import Message, Request, Text
    turns = [Message(role, (Text(text),)) for role, text in earlier]
    return Request(model=model, system=system, messages=[*turns, Message.user(question)], tools=(),
                   timeout=float('inf'))


async def ask(ready, request, http, *, feature=None):
    """Keep the transport's silence detection. Thinking is not a text event and may
    continue well past the first-word wait. Never publish a partial response."""
    from services.ai import local_models
    started = time.monotonic()
    async with local_models.ledger_row(ready.model, workspace_id=ready.workspace_id, feature=feature) as row:
        async with aclosing(local_models.stream(request, ready=ready, http=http)) as stream:
            async for event in stream:
                if event.type == 'done':
                    response = event.response
                    row.measured(response.usage, started)
                    if response.tool_calls or response.finish_reason != 'stop':
                        return ''
                    return only_words(response.text)
    return ''


def measured(ready, reply, seconds):
    probe = guide()['talk']['probe']
    number, _, invitation = reply.partition('\n')
    return {'address': ready.setup.address, 'model': ready.model, 'digest': ready.seen.digest(ready.model),
            'explain': number.strip() == probe['answer'],
            'write': probe['time'] in invitation and len(invitation.split()) >= probe['minimum'],
            'seconds': round(seconds, 2)}


def save_measurement(ready, result):
    from services.ai import local_models
    current = local_models.setup_of(ready.workspace_id, ready.person)
    if not current or not current.allowed or (current.address, current.model) != (ready.setup.address, ready.model):
        raise local_models.Refused('not_set_up', 'The selected model changed.')
    local_models.save_pass(ready.workspace_id, {**(current.passed or {}), 'talk': result}, ready.person)
    return _record(current, ready.seen, result)


def probe_text():
    probe = guide()['talk']['probe']
    return probe['prompt'].format(**probe)


async def measure(ready, http=None):
    from services.ai import local_models
    request = talk_request(probe_text(), '', ready.model)
    started = time.monotonic()
    reply = await ask(ready, request, http, feature=local_models.TEST_FEATURE)
    if not reply:
        raise ValueError('Empty local test')
    result = measured(ready, reply, time.monotonic() - started)
    return await asyncio.to_thread(save_measurement, ready, result)
