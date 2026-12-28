"""backend/.env.example names only settings that the program reads."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_every_setting_of_the_example_is_read_somewhere():
    names = re.findall(r'^([A-Z][A-Z0-9_]+)=', (ROOT / 'backend/.env.example').read_text(encoding='utf-8'), re.M)
    files = [p for p in (ROOT / 'backend').rglob('*') if p.suffix in ('.py', '.json') and 'tests' not in p.parts
             and '.venv' not in p.parts] + [ROOT / 'compose.yaml']
    source = '\n'.join(p.read_text(encoding='utf-8') for p in files)
    # settings read by a prefix and a platform: KALMEX_MIN_APP_VERSION_IOS is read as KALMEX_MIN_APP_VERSION
    read = lambda n: re.search(rf'\b{re.sub("_(IOS|ANDROID|WEB)$", "", n)}(_(IOS|ANDROID|WEB))?\b', source)
    assert names and [n for n in names if not read(n)] == []
