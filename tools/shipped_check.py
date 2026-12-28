"""The published source is complete: every script a package.json names, every relative link in the documents
and every path they name in backticks (one that starts with a top folder of the source) is in it. Every address
of our own repository in it is the public one.

    python tools/shipped_check.py

The published files are this checkout's files minus those .gitattributes marks export-ignore (what `git archive`
writes). In a folder without git, they are the files that are there.
"""
from __future__ import annotations

import fnmatch
import json
import os
import posixpath
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOT_SOURCE = {'.git', 'node_modules', '.venv', '__pycache__', 'dist'}
SCRIPT_FILE = re.compile(r'^[\w.*/-]+\.(?:mjs|cjs|js|jsx|py|sh)$')
LINK = re.compile(r'\]\(\s*<?([^)>\s]+)')
FENCE = re.compile(r'^(```|~~~).*?^\1', re.M | re.S)
NAMED = re.compile(r'`([^`\s<>]+/[^`\s<>]*)`')
REPOSITORY = 'kalmex/kalmex'
# our repository, as an address or by its short name; a package (@kalmex/...) is not one
OURS = re.compile(rb'(?:github\.com[/:]|(?<![@\w./-]))(kalmex/[\w.-]+)', re.I)


def git(*args: str, stdin: str | None = None) -> list[str]:
    r = subprocess.run(['git', '-C', str(ROOT), *args], input=None if stdin is None else stdin.encode('utf-8'),
                       capture_output=True, check=True)
    return [x for x in r.stdout.decode('utf-8').split('\0') if x]


def published() -> set[str]:
    if not (ROOT / '.git').exists():
        found = set()
        for folder, folders, files in os.walk(ROOT):
            folders[:] = [f for f in folders if f not in NOT_SOURCE]
            found.update((Path(folder) / f).relative_to(ROOT).as_posix() for f in files)
        return found
    files = [f for f in git('ls-files', '-co', '--exclude-standard', '-z') if (ROOT / f).is_file()]
    # an export-ignore mark on a folder leaves out everything in it, so every folder of a path is asked too
    prefixes = sorted({'/'.join(parts[:i]) for f in files for parts in [f.split('/')] for i in range(1, len(parts) + 1)})
    answers = git('check-attr', '-z', '--stdin', 'export-ignore', stdin=''.join(p + '\0' for p in prefixes))
    left_out = {path for path, _, value in zip(answers[::3], answers[1::3], answers[2::3]) if value == 'set'}
    return {f for f in files
            if not any('/'.join(f.split('/')[:i]) in left_out for i in range(1, f.count('/') + 2))}


def missing(files: set[str]) -> list[str]:
    folders = {posixpath.dirname(f) for f in files}
    folders |= {'/'.join(d.split('/')[:i]) for d in folders for i in range(1, d.count('/') + 1)}
    tops = {f.split('/')[0] for f in files if '/' in f}
    problems = []
    for path in sorted(files):
        base = posixpath.dirname(path)
        if posixpath.basename(path) == 'package.json':
            for name, command in json.loads((ROOT / path).read_text(encoding='utf-8')).get('scripts', {}).items():
                for word in command.split():
                    word = word.strip('"\'')
                    if not SCRIPT_FILE.match(word):
                        continue
                    target = posixpath.normpath(posixpath.join(base, word))
                    if not fnmatch.filter(files, target):
                        problems.append(f'{path}: script "{name}" needs {target}')
        elif path.endswith('.md'):
            text = FENCE.sub('', (ROOT / path).read_text(encoding='utf-8'))
            for link in LINK.findall(text):
                link = link.split('#')[0]
                if not link or re.match(r'^[a-z][a-z0-9+.-]*:', link, re.I):
                    continue
                target = posixpath.normpath(posixpath.join(base, link))
                if target not in files and target not in folders and target != '.':
                    problems.append(f'{path}: links to {target}')
            for named in sorted(set(NAMED.findall(text))):
                target = re.sub(r'(#|:\d).*', '', named).rstrip('/')
                # a .env file is the person's own: it is never published
                if named.split('/')[0] not in tops or '...' in named or target.endswith('.env'):
                    continue
                if target not in files and target not in folders and not fnmatch.filter(files, target):
                    problems.append(f'{path}: names {named}')
    return problems


def other_addresses(files: set[str]) -> list[str]:
    """Every place that names a repository of ours which is not the public one: a stranger would find nothing there."""
    problems = []
    for path in sorted(files):
        for number, line in enumerate((ROOT / path).read_bytes().split(b'\n'), 1):
            for match in OURS.finditer(line):
                name = match[1].decode('ascii', 'replace').rstrip('.').removesuffix('.git')
                a_repository = match[0].lower().startswith(b'github.com') or name.lower().startswith(REPOSITORY)
                if a_repository and name != REPOSITORY:
                    problems.append(f'{path}:{number}: names the repository {name}, the public one is {REPOSITORY}')
    return problems


def main() -> int:
    files = published()
    problems = missing(files) + other_addresses(files)
    for line in problems:
        print('  ' + line)
    print(f'published source: {len(files)} files, {len(problems)} problems (a missing script file, link target or named path, or a wrong address)')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
