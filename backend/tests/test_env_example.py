"""backend/.env.example names only settings that the program reads."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_every_setting_of_the_example_is_read_somewhere():
    names = re.findall(r'^([A-Z][A-Z0-9_]+)=', (ROOT / 'backend/.env.example').read_text(encoding='utf-8'), re.M)
    files = [p for p in (ROOT / 'backend').rglob('*') if p.suffix in ('.py', '.json') and 'tests' not in p.parts
             and '.venv' not in p.parts] + [ROOT / 'compose.yaml']
    source = '\n'.join(p.read_text(encoding='utf-8') for p in files)
    assert names and [n for n in names if not re.search(rf'\b{n}\b', source)] == []
