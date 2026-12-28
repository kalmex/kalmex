"""No product code calls the first-generation chat snapshot and begin functions. The second generation left with the old chat
(contract step 20261210100000_old_chat_functions_drop.sql), and its projection tests with it."""
import re
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
EXPAND = '20261128130000_chat_snapshot_projection.sql'
OLD_CALL = re.compile(r"\b(kalmex_chat_snapshot|kalmex_chat_begin|kalmex_chat_begin_with_recall)(?=\s*\(|['\x22])")


SQL_DECLARATION = re.compile(r"(\b(?:create\s+(?:or\s+replace\s+)?|drop\s+)function\s+(?:if\s+exists\s+)?(?:\w+\.)?)"
                             r"(kalmex_chat_(?:snapshot|begin_with_recall|begin))(?=\s*\()", re.I)


def caller_lines(source, suffix):
    if suffix == '.sql':
        source = SQL_DECLARATION.sub(r'\1', source)
    return [number for number, line in enumerate(source.splitlines(), 1)
            if not line.lstrip().startswith(('#', '//', '--')) and OLD_CALL.search(line)]


def test_sql_declarations_are_distinct_from_calls_on_the_same_or_next_line():
    source = ('create or replace function\n kalmex_private.kalmex_chat_snapshot(p uuid) returns jsonb as $$\n'
              'select kalmex_private.kalmex_chat_snapshot(p);\n'
              'create function kalmex_chat_begin() returns void as $$ select kalmex_chat_begin();')
    assert caller_lines(source, '.sql') == [3, 4]
    assert caller_lines("client.rpc('kalmex_chat_snapshot', params)", '.py') == [1]


def test_current_callers_use_v2():
    product_paths = ('backend/services', 'backend/routers', 'frontend/src', 'tools', 'deploy')
    tracked = subprocess.check_output(
        ['git', 'ls-files', '-co', '--exclude-standard', '-z', '--', *product_paths], cwd=ROOT,
    ).decode().split('\0')
    sources = [ROOT / name for name in tracked if (ROOT / name).is_file()
               and Path(name).suffix in {'.py', '.js', '.jsx', '.ts', '.tsx', '.mjs', '.sql'}]
    sources.extend(path for path in (ROOT / 'supabase/migrations').glob('*.sql') if path.name >= EXPAND)
    calls = []
    for path in sources:
        for line in caller_lines(path.read_text(encoding='utf-8'), path.suffix):
            calls.append(f'{path.relative_to(ROOT)}:{line}')
    assert not calls, calls
