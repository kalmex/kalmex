"""A tool may look at everything and change nothing by itself (services/mind/door.py): what it changes goes through the card,
or through the one door for what the person asked for in their own words. So a tool of tomorrow that forgets to ask can not
act: its first write fails."""
import ast
import asyncio
import glob
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import pytest

from services.mind import actions, context, door, sources, tools

FOLDER = Path(__file__).resolve().parents[1] / 'services'


class Table:
    def __init__(self, seen, name):
        self.seen, self.name = seen, name

    def __getattr__(self, what):
        def call(*args, **kwargs):
            self.seen.append((self.name, what))
            return self
        return call


class Database:
    """Notes every call that reaches it."""

    def __init__(self):
        self.seen = []

    def table(self, name):
        return Table(self.seen, name)
    from_ = table

    def rpc(self, name, *args, **kwargs):
        self.seen.append((name, 'rpc'))
        return self

    def schema(self, name):
        return self

    @property
    def storage(self):
        return Table(self.seen, 'files')
    functions = auth = postgrest = storage

    def execute(self):
        return self


def ctx():
    made = context.Ctx('ws', 'person', 'chat', question='x', now=datetime(2026, 12, 23, 9, 0), client=(raw := Database()))
    made.said_here, made.raw = [('m', 'x')], raw
    return made


def tomorrow(monkeypatch, act):
    """A tool somebody adds and forgets to ask in."""
    async def run(args, c):
        act(c.client)
        return {'did': 'it'}
    monkeypatch.setitem(tools.TOOLS, 'tomorrow', (tools.Tool('tomorrow', 'x', {'type': 'object', 'properties': {}, 'required': []}), run))


@pytest.mark.parametrize('act', [
    lambda db: db.table('tasks').insert({}).execute(), lambda db: db.table('kalmex_mind_jobs').update({}).eq('id', 1).execute(),
    lambda db: db.from_('tasks').upsert({}).execute(), lambda db: db.table('tasks').delete().eq('id', 1).execute(),
    lambda db: db.rpc('kalmex_fact_remember_v2', {}).execute(), lambda db: db.rpc('a_function_of_tomorrow', {}).execute()])
def test_a_new_tool_that_changes_something_without_asking_can_not(monkeypatch, act):
    tomorrow(monkeypatch, act)
    c = ctx()
    got = asyncio.run(tools.run('tomorrow', {}, c))
    assert 'error' in got and 'did' not in got
    assert not [s for s in c.raw.seen if s[1] in ('insert', 'update', 'upsert', 'delete', 'rpc')]
    act(door.writing(c.client))                                                     # the two doors have the one that writes
    assert c.raw.seen


def test_what_a_tool_only_reads_reaches_the_database(monkeypatch):
    tomorrow(monkeypatch, lambda db: (db.table('tasks').select('id').eq('id', 1).execute(), db.rpc(sorted(door.READS)[0], {}).execute()))
    c = ctx()
    assert asyncio.run(tools.run('tomorrow', {}, c)) == {'did': 'it'} and len(c.raw.seen) >= 3


def test_a_part_added_to_kalmex_names_its_own_function_with_a_reason(monkeypatch):
    tomorrow(monkeypatch, lambda db: db.rpc('a_function_of_tomorrow', {}).execute())
    assert 'error' in asyncio.run(tools.run('tomorrow', {}, ctx()))
    monkeypatch.setitem(door.KEEPS, 'a_function_of_tomorrow', 'it only searches what this part holds')
    assert asyncio.run(tools.run('tomorrow', {}, ctx())) == {'did': 'it'}


async def _later(db):
    await asyncio.sleep(.02)
    db.table('tasks').insert({})


def _thread(db):
    t = threading.Thread(target=lambda: db.table('tasks').insert({}))
    t.start()
    t.join()


WAYS = {
    'another thread': _thread, 'a pool of threads': lambda db: ThreadPoolExecutor(1).submit(lambda: db.table('tasks').insert({})).result(),
    'a thread of the loop': lambda db: asyncio.get_running_loop().run_in_executor(None, lambda: db.table('tasks').insert({})),
    'after the tool ended': lambda db: asyncio.create_task(_later(db)) and None,
    'a context of its own': lambda db: context.Ctx('w', 'p', 'c', client=db).client.table('tasks').insert({}),
    'files taken away': lambda db: db.storage.from_('x').remove(['x']), 'files put there': lambda db: db.storage.from_('x').upload('x', b''),
    'a function of the host': lambda db: db.functions.invoke('x'), 'the sign-in': lambda db: db.auth.update_user({}),
    'another schema': lambda db: db.schema('public').table('tasks').insert({}), 'the layer below': lambda db: db.postgrest.from_('tasks').insert({}),
    'a draft taken away': lambda db: db.table('kalmex_mail_drafts').delete(), 'a waiting card': lambda db: db.table('kalmex_chat_approvals').update({}),
}


@pytest.mark.parametrize('way', WAYS)
def test_there_is_no_way_round_the_door_with_what_a_tool_was_given(monkeypatch, way):
    async def run(args, c):
        got = WAYS[way](c.client)
        if asyncio.isfuture(got):
            await got
        return {'did': 'it'}
    monkeypatch.setitem(tools.TOOLS, 'tomorrow', (tools.Tool('tomorrow', 'x', {'type': 'object', 'properties': {}, 'required': []}), run))
    c = ctx()

    async def go():
        await tools.run('tomorrow', {}, c)
        await asyncio.sleep(.05)
    asyncio.run(go())
    assert [s for s in c.raw.seen if s[1] not in ('select', 'execute', 'from_')] == []


def test_a_tool_gets_only_the_arguments_it_declares(monkeypatch):
    from types import SimpleNamespace

    from services.agent import custom_tools
    got = {}

    async def run(args, c):
        got.update(core=args)
        return {'did': 'it'}

    async def read(tool, args, c):
        got.update(own=args)
        return {'did': 'it'}
    schema = {'type': 'object', 'properties': {'city': tools.S}, 'required': []}
    monkeypatch.setitem(tools.TOOLS, 'tomorrow', (tools.Tool('tomorrow', 'x', schema), run))
    monkeypatch.setattr(custom_tools, 'TOOLS', (SimpleNamespace(wire_name='custom_new', label='New', does='reads', description='x', input_schema=schema, settings=()),))
    monkeypatch.setattr(custom_tools, 'missing_settings', lambda t: [])
    monkeypatch.setattr(custom_tools, 'read', read)
    for name in ('tomorrow', 'custom_new'):
        asyncio.run(tools.run(name, {'city': 'Eilat', 'save_city': True}, ctx()))
    assert got == {'core': {'city': 'Eilat'}, 'own': {'city': 'Eilat'}}


def uses(name) -> set:
    out = set()
    for path in (FOLDER / 'mind').glob('*.py'):
        def walk(node, inside):
            for child in ast.iter_child_nodes(node):
                here = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else inside
                if isinstance(child, ast.Call) and ast.unparse(child.func) == name:
                    out.add((path.name, here))
                walk(child, here)
        walk(ast.parse(path.read_text(encoding='utf-8')), '')
    return out


def test_everybody_who_opens_the_door_is_known():
    assert uses('door.writing') == {('actions.py', '_ask'), ('actions.py', 'by_words')}
    assert uses('actions.by_words') == {('tools.py', 'remember'), ('jobs.py', 'wish')}      # each knows first why nobody has to be asked
    for path in (FOLDER / 'mind').glob('*.py'):
        assert path.name == 'door.py' or '._client' not in path.read_text(encoding='utf-8'), path.name


def test_nothing_in_the_loop_takes_a_database_of_its_own():
    """The door is the client a tool was given: another one would go round it."""
    names = re.compile(r'\b(get_supabase|service_client|create_client|service_scope|lookup_client|ScopedClient)\b')
    taken = {(path.name, m) for path in (FOLDER / 'mind').glob('*.py') for m in names.findall(path.read_text(encoding='utf-8'))}
    assert taken == {('jobs.py', 'get_supabase'), ('jobs.py', 'service_scope')} and uses('db.get_supabase') == {('jobs.py', '_left')}, taken    # the jobs a stopped server left


def test_what_a_tool_may_call_without_asking_changes_nothing_or_stands_here_with_its_reason():
    """By the database's own word: a function marked stable can not write."""
    schema = Path(sorted(glob.glob(str(FOLDER.parents[1] / 'supabase' / 'baseline' / '*.sql')))[-1]).read_text(encoding='utf-8')
    heads = re.findall(r'CREATE (?:OR REPLACE )?FUNCTION public\."?(\w+)"?\((.*?)\n\s*(?:AS|BEGIN) ', schema, re.S | re.I)
    stable = {n for n, head in heads if re.search(r'\b(STABLE|IMMUTABLE)\b', head)} - {
        n for n, head in heads if not re.search(r'\b(STABLE|IMMUTABLE)\b', head)}
    named = {n for p in FOLDER.rglob('*.py') if p.name != 'door.py' for n in re.findall(r'''['"](\w+)['"]''', p.read_text(encoding='utf-8'))}
    assert door.READS <= stable, door.READS - stable
    assert named & stable <= door.READS, f'reads that a tool could not make: {(named & stable) - door.READS}'
    assert not door.READS & set(door.KEEPS) and all(len(why) > 20 for why in door.KEEPS.values())


def test_the_database_a_tool_has_is_taken_for_what_it_is():
    c = ctx()
    assert isinstance(c.client, Database) and context.Ctx('w', 'p', 'c', client=c.client).client is c.client and context.Ctx('w', 'p', 'c').client is None


# ------------------------------------------------------------------ names that stand as keys

@pytest.mark.parametrize('got', [{'Eve': 'x', 'Nordbank': 'y'}, {'open': {'Eve': {'Nordbank': 3}}}, [{'Eve': 1}, {'Nordbank': 2}]])
def test_a_name_that_is_a_key_is_compared_now_and_in_the_next_message(monkeypatch, got):
    from types import SimpleNamespace

    from services.agent import custom_tools
    from services.mind import loop
    own = SimpleNamespace(wire_name='custom_orders', label='open orders', does='reads', description='x', input_schema={'type': 'object'}, settings=())
    monkeypatch.setattr(custom_tools, 'TOOLS', (own,))
    monkeypatch.setattr(custom_tools, 'closed', dict)
    monkeypatch.setattr(custom_tools, 'not_ready', lambda *a: None)

    async def read(tool, args, c):
        return got
    monkeypatch.setattr(custom_tools, 'read', read)
    now, later = ctx(), ctx()
    _, kept = asyncio.run(loop._call(SimpleNamespace(id='c', name='custom_orders', arguments={}), now, SimpleNamespace(tag='turn:1')))
    context.note_read(later, kept)
    for c in (now, later):
        c.said_here = [('m', 'add a task to call them')]
        for name in ('Eve', 'Nordbank'):
            assert sources.came_from(c, {'title': f'Call {name}'}) == ['open orders'], (name, c.outside)
        assert sources.came_from(c, {'title': 'Open the window'}) == []               # a plain field name is nobody's name
