"""tools/shipped_check.py: a path a published document names in backticks must be in the published files, and every
address of our own repository in them must be the public one."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools import shipped_check  # noqa: E402

DOC = """Read `backend/services/here.py`, the folder `backend/services/` and `backend/services/*.py`.
Gone: `backend/services/gone.py` and `backend/services/brain/gone.py`, `backend/old/`.
Not ours to check: `backend/custom_tools/.env`, `backend/services/<name>.py`, `services/gone.py`, `docker compose up`.

```
backend/services/in_a_block.py
```
"""


def test_a_named_path_that_is_not_published_is_reported(tmp_path, monkeypatch):
    (tmp_path / 'docs').mkdir()
    (tmp_path / 'docs/A.md').write_text(DOC, encoding='utf-8')
    monkeypatch.setattr(shipped_check, 'ROOT', tmp_path)
    got = shipped_check.missing({'docs/A.md', 'backend/services/here.py'})
    assert got == ['docs/A.md: names backend/old/', 'docs/A.md: names backend/services/brain/gone.py',
                   'docs/A.md: names backend/services/gone.py']


def test_an_address_of_another_repository_of_ours_is_reported(tmp_path, monkeypatch):
    # in two parts, so that this file itself names no other repository and nothing that looks like a mail address
    other, ssh = 'kalmex/' + 'kalmex-other', 'git' + '@github.com:'
    (tmp_path / 'A.md').write_text(f'Open an issue in {other}.\nOr at https://github.com/{other}/issues, or {ssh}{other}.git\n'
                                   'https://github.com/' + 'kalmex/' + 'tools\n', encoding='utf-8')
    (tmp_path / 'B.md').write_text(f'https://github.com/kalmex/kalmex/releases, kalmex/kalmex. {ssh}kalmex/kalmex.git\n'
                                   'The package @kalmex/kalmex-ui, the picture /kalmex-orb.png and packages/kalmex/kalmex-ui.\n',
                                   encoding='utf-8')
    monkeypatch.setattr(shipped_check, 'ROOT', tmp_path)
    got = shipped_check.other_addresses({'A.md', 'B.md'})
    assert [line.split(', the public')[0] for line in got] == [
        f'A.md:1: names the repository {other}', f'A.md:2: names the repository {other}',
        f'A.md:2: names the repository {other}', 'A.md:3: names the repository ' + 'kalmex/' + 'tools']


def test_the_published_source_points_only_to_the_public_repository():
    files = shipped_check.published()
    assert shipped_check.other_addresses(files) == []
    for path, address in (('README.md', '/releases'), ('CONTRIBUTING.md', '/issues'), ('SECURITY.md', '')):
        assert path in files and f'(https://github.com/{shipped_check.REPOSITORY}{address})' in \
            (shipped_check.ROOT / path).read_text(encoding='utf-8'), path
