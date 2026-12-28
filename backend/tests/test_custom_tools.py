"""A tool a developer adds as one file: what the file may say, what the server makes of it, what it may reach.

The folder is read when the process starts, so the tests that need an added tool run in a process of their own (the
first test starts it, the last one shows the same folder with the switch off). The roads of a request, with the card and
the receipt, are in db/tests/test_custom_tools_db.py.
"""
from __future__ import annotations

import asyncio
import dataclasses
import logging
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from services.agent import custom_tools as ct

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / 'backend' / 'custom_tools' / 'examples'
MARK = 'KALMEX_CUSTOM_TOOLS_TEST'
inside = pytest.mark.skipif(not os.getenv(MARK), reason='runs in the process the first test starts')


def in_a_server(folder: Path, args: list[str], **env):
    names = {k: v for k, v in os.environ.items() if not k.startswith(('KALMEX_CUSTOM_TOOLS', 'KALMEX_SELF_HOST'))}
    return subprocess.run([sys.executable, *args], cwd=ROOT / 'backend', capture_output=True, text=True, timeout=300,
                          encoding='utf-8', errors='replace', env={**names, 'KALMEX_CUSTOM_TOOLS_DIR': str(folder), **env})


@pytest.fixture
def folder(tmp_path):
    for name in ('order_status.py', 'team_note.py'):
        shutil.copy(EXAMPLES / name, tmp_path / name)
    (tmp_path / '.env').write_text('ORDERS_URL=https://shop.example.com\n', encoding='utf-8')
    return tmp_path


@pytest.mark.skipif(bool(os.getenv(MARK)), reason='already in its own process')
def test_one_file_is_the_whole_tool(folder):
    got = in_a_server(folder, ['-m', 'pytest', 'tests/test_custom_tools.py', '-q', '-p', 'no:cacheprovider'],
                      KALMEX_SELF_HOST='1', **{MARK: '1'})
    assert got.returncode == 0, got.stdout[-6000:] + got.stderr[-2000:]


SAY = """
from services.agent import custom_tools, kinds, tools
print([t.name for t in tools.CATALOG if t.custom], 'post' in kinds.KINDS, custom_tools.check_lines(),
      [s.name for s in tools.CATALOG if s.custom and s.kind == 'read'], custom_tools.BROKEN)
"""


@pytest.mark.parametrize('env, on', [({}, False), ({'KALMEX_SELF_HOST': '1'}, True), ({'KALMEX_CUSTOM_TOOLS': '1'}, True),
                                     ({'KALMEX_SELF_HOST': '1', 'KALMEX_CUSTOM_TOOLS': '0'}, False)])
def test_the_switch_hides_all_of_it(folder, env, on):
    got = in_a_server(folder, ['-c', SAY], **env)
    assert got.returncode == 0, got.stderr[-2000:]
    if on:
        assert "['custom_order_status', 'custom_team_note'] True" in got.stdout, got.stdout
    else:
        assert got.stdout.strip() == '[] False [] [] ()'


async def _run(args, ctx):
    return {}


GOOD = ct.Tool(name='stock', label='stock', description='What is in stock.', does='reads', run=_run,
               input_schema={'type': 'object', 'properties': {'item': {'type': 'string'}}})


@pytest.mark.parametrize('change, said', [
    ({'name': 'Stock Level'}, 'name must be'), ({'label': ''}, 'label is empty'), ({'does': 'both'}, 'does must be'),
    ({'run': lambda args, ctx: None}, 'async function'), ({'settings': ('SUPABASE_SERVICE_ROLE_KEY',)}, 'belongs to Kalmex'),
    ({'settings': 'STOCK_URL'}, 'tuple'), ({'input_schema': {'type': 'string'}}, "must be 'object'"),
    ({'input_schema': {'type': 'object', 'properties': {'x': {'anyOf': []}}}}, 'anyOf is not supported'),
    ({'input_schema': {'type': 'object', 'required': ['y']}}, 'required names y')])
def test_a_declaration_that_cannot_work_says_why(change, said):
    assert ct.problem_of(GOOD) is None
    assert said in ct.problem_of(dataclasses.replace(GOOD, **change))


def test_a_bad_file_is_left_out_whole_and_the_rest_loads(folder, monkeypatch, caplog):
    for name, text in (('a_syntax.py', 'def broken(:\n'), ('b_exit.py', 'raise SystemExit(3)\n'), ('c_empty.py', 'x = 1\n'),
                       ('d_same.py', (folder / 'team_note.py').read_text(encoding='utf-8')), ('_helper.py', 'nonsense(\n')):
        (folder / name).write_text(text, encoding='utf-8')
    monkeypatch.setenv('KALMEX_CUSTOM_TOOLS', '1')
    monkeypatch.setenv('KALMEX_CUSTOM_TOOLS_DIR', str(folder))
    with caplog.at_level(logging.ERROR):
        tools, broken = ct.load()
    assert sorted(t.name for t in tools) == ['order_status', 'team_note']
    assert [b.file for b in broken] == ['a_syntax.py', 'b_exit.py', 'c_empty.py', 'team_note.py']
    assert all(b.file in caplog.text for b in broken)


def test_a_tool_reaches_public_addresses_only_and_logs_no_setting(monkeypatch, caplog):
    async def run(args, ctx):
        ctx.log.info('asked with %s for dana@example.com', ctx.settings['STOCK_TOKEN'])
        await ctx.http.get(args['item'])
    monkeypatch.setenv('STOCK_TOKEN', 'stock-value-1234')
    tool = dataclasses.replace(GOOD, run=run, settings=('STOCK_TOKEN',))
    from services.agent.connectors import ToolFailed
    for address in ('http://127.0.0.1:8000/', 'http://169.254.169.254/latest', 'http://10.0.0.5/', 'file:///etc/passwd'):
        with caplog.at_level(logging.INFO), pytest.raises((ToolFailed, httpx.UnsupportedProtocol)):
            asyncio.run(ct.read(tool, {'item': address}, SimpleNamespace(workspace_id='w', person_id='p')))
    assert 'asked with [setting] for [email]' in caplog.text and 'stock-value-1234' not in caplog.text


def test_the_guide_shows_the_very_files_the_tests_run():
    guide = (ROOT / 'docs' / 'EXTENDING.md').read_text(encoding='utf-8')
    shown = re.findall(r'```python\n(.*?)```', guide, re.S)
    for name in ('order_status.py', 'team_note.py'):
        assert (EXAMPLES / name).read_text(encoding='utf-8') in shown, name


@inside
def test_a_tool_without_its_setting_is_said_as_that_and_not_offered():
    from services.agent import connectors, tool_context
    from services.brain import abilities
    ctx = tool_context.build('w', 'p', 'c', client=object())
    missing = ct.absent()
    assert list(missing) == ['custom_team_note'], 'the shop has its address, the channel has none'
    with pytest.raises(connectors.NotConnected):
        asyncio.run(ct.act(next(t for t in ct.TOOLS if t.does == 'acts'), {}, 'k', ctx))
    rows = {r['key']: r for r in abilities.derive({
        'owner': True, 'modes': {}, 'paused': False, 'absent': sorted(missing), 'flags': {}, 'connections': []})}
    assert rows['custom_order_status']['status'] == 'yes' and rows['custom_order_status']['label'] == 'order status'
    assert rows['custom_team_note']['reason_code'] == 'not_set_up'
    assert 'not set up' in abilities.WORDS[rows['custom_team_note']['way_forward_key']]


@inside
def test_the_loop_offers_both_and_says_before_any_card_what_is_missing(monkeypatch):
    from services.mind import actions, tools
    schemas = {t.name: t.parameters for t in tools.offered()}
    assert schemas['custom_team_note']['properties']['channel']['enum'] == ['general', 'workshop', 'office']
    assert schemas['custom_order_status']['additionalProperties'] is False
    asked = []

    async def ask(ctx, tool, content, **more):
        asked.append((tool, content))
        return {'action_id': 'a', 'state': 'waiting'}
    monkeypatch.setattr(actions, 'ask', ask)
    ctx = SimpleNamespace(button=lambda target: None, outside=[], from_outside=lambda who, text: None)
    note = {'channel': 'workshop', 'text': 'At 9.'}
    got = asyncio.run(tools.run('custom_team_note', note, ctx))
    assert asked == [] and 'TEAM_WEBHOOK_URL' in got['error'] + got['try'], 'the folder has no address for the channel'
    monkeypatch.setenv('TEAM_WEBHOOK_URL', 'https://hooks.example.com/x')
    assert asyncio.run(tools.run('custom_team_note', {'channel': 'cellar', 'text': 'At 9.'}, ctx))['error'] and asked == []
    assert asyncio.run(tools.run('custom_team_note', note, ctx))['state'] == 'waiting' and asked == [('custom_team_note', note)]


@inside
def test_no_rule_makes_a_custom_post_automatic():
    from services.agent import kinds
    assert kinds.effective_modes({'post': 'auto'})['post'] == 'ask' and not kinds.KINDS['post'].standing


@inside
def test_what_a_tool_returns_is_outside_information():
    from services.agent import outside
    assert outside.is_outside('custom_order_status')
