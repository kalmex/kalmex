"""What the guide says of each window and ability (brain/data/local_guide.json), and what the short test of a person's own model
showed that it can do."""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / 'brain' / 'data' / 'local_guide.json'


@lru_cache(maxsize=1)
def guide() -> dict:
    return json.loads(DATA.read_text(encoding='utf-8'))


def connectable() -> list[str]:
    """The services a person can connect in Core 0, read from the code that defines them (the connectors registry: the
    provider services that give Kalmex at least one live tool), named by the guide's own data file. A service with no name
    there raises: a test holds the two together."""
    from services.connectors import registry
    names = guide()['service_names']
    return [names[key] for provider in registry.ADAPTERS for key in registry.live_services(provider)]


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

    def window(self):
        return {'explain': self.explain, 'write': self.write, 'tools': self.tools,
                'seconds': self.seconds, 'kind': self.kind}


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


def window(setup, workspace_id='', person=None):
    from services.ai import local_models
    if not setup or not setup.allowed or not setup.model or not (setup.passed or {}).get('talk'):
        return None
    if not local_models.self_hosted() or local_models.is_cloud(setup.model):
        return None
    seen = local_models.facts_of(setup, workspace_id, person)
    record = capabilities(local_models.Ready(setup, seen)) if seen.reachable else None
    return record.window() if record else None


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
