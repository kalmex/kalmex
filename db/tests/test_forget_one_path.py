"""FORGET-F1-MERGE, one path: the forget's live functions stay in the database for one release
beside their expanded twins (expand, then contract), and no code calls them any more. The contract release drops
them; then this guard turns into "the old names exist nowhere".

  kalmex_fact_forget/2            replaced by kalmex_fact_forget_v2 (the Facts window)
  kalmex_chat_approval_propose/8  replaced by kalmex_chat_approval_propose_v2 (every proposal of an action)
  kalmex_fact_forget_card/4       replaced by kalmex_fact_forget_card/2 (the card names its facts; no p_facts, p_terms)
  fact_forget_core/5              called only by the old functions above
  kalmex_fact_read and kalmex_fact_read_v2 replaced by public.kalmex_fact_read_v3
  kalmex_fact_forget_v2           replaced by services/stated_facts/forget.forget_fact: begin, scan, finish (FORGET-F2). A
                                  forget that skips the scan hides fewer requests than it should, so no code forgets
                                  through the one-transaction twin; the contract step drops it

backend/services/service_key_allowlist.py keeps the old proposal's name until the drop: the frozen generated guard of
part 10 reads that list to stay server only.
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCOPES = ('backend/', 'frontend/src/', 'packages/', 'tools/', 'deploy/')
RETIRED = {
    'kalmex_fact_forget': re.compile(r'''['"]kalmex_fact_forget['"]'''),
    'kalmex_chat_approval_propose': re.compile(r'''['"/:]kalmex_chat_approval_propose['"]'''),
    'the four-argument card': re.compile(r'''['"]p_terms['"]'''),
    'fact_forget_core': re.compile(r'fact_forget_core'),
    'kalmex_fact_forget_v2': re.compile(r'''['"/:]kalmex_fact_forget_v2['"]|\bkalmex_fact_forget_v2\s*\('''),
    'kalmex_fact_read': re.compile(r'''['"/:]kalmex_fact_read['"]'''),
    'kalmex_fact_read_v2': re.compile(r'''['"/:]kalmex_fact_read_v2['"]|\bkalmex_fact_read_v2\s*\('''),
    'a plain select of the facts': re.compile(r'''\.(?:table|from_)\(\s*['"]kalmex_stated_facts['"]'''),
}
KEEPS_THE_NAME = {'backend/services/service_key_allowlist.py'}


def tracked():
    if (ROOT / '.git').exists():
        out = subprocess.run(['git', 'ls-files', *SCOPES], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        files = out.splitlines()
    else:
        # The mutation runner copies only source files and omits Git metadata.
        files = sorted(path.relative_to(ROOT).as_posix()
                       for scope in SCOPES for path in (ROOT / scope).rglob('*') if path.is_file())
    return [f for f in files if f.endswith(('.py', '.js', '.mjs', '.ts', '.tsx', '.jsx', '.json', '.sql'))
            and f not in KEEPS_THE_NAME and '/node_modules/' not in f]


def calls_of_retired(files):
    found = []
    for f in files:
        try:
            text = (ROOT / f).read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError):
            continue
        for what, rx in RETIRED.items():
            if rx.search(text):
                found.append(f'{f}: {what}')
    return found


def test_no_code_calls_a_retired_forget_function():
    files = tracked()
    assert any(f == 'backend/routers/facts.py' for f in files)
    assert calls_of_retired(files) == []


def test_the_guard_sees_a_planted_old_call(tmp_path, monkeypatch):
    planted = tmp_path / 'backend' / 'routers' / 'planted.py'
    planted.parent.mkdir(parents=True)
    planted.write_text("rpc('kalmex_fact_forget', {})\nrpc('kalmex_chat_approval_propose', {})\n"
                       "rpc('kalmex_fact_forget_v2', {})\nrpc('kalmex_fact_read', {})\nrpc('kalmex_fact_read_v2', {})\nclient.from_('kalmex_stated_facts')\n", encoding='utf-8')
    script = tmp_path / 'deploy' / 'planted.sql'
    script.parent.mkdir()
    script.write_text('select * from public.kalmex_fact_read_v2(null);\n', encoding='utf-8')
    monkeypatch.setattr(sys.modules[__name__], 'ROOT', tmp_path)
    assert calls_of_retired(['backend/routers/planted.py', 'deploy/planted.sql']) == [
        'backend/routers/planted.py: kalmex_fact_forget', 'backend/routers/planted.py: kalmex_chat_approval_propose',
        'backend/routers/planted.py: kalmex_fact_forget_v2', 'backend/routers/planted.py: kalmex_fact_read', 'backend/routers/planted.py: kalmex_fact_read_v2',
        'backend/routers/planted.py: a plain select of the facts', 'deploy/planted.sql: kalmex_fact_read_v2']
