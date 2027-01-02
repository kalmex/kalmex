"""Choose a runner and reject silently uncollected Python test definitions."""
import ast
from collections import defaultdict
from pathlib import Path
import subprocess


FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def definitions(tree):
    return [node for node in ast.walk(tree)
            if isinstance(node, FUNCTIONS) and node.name.startswith('test_')]


def command(path, executable):
    tree = ast.parse(Path(path).read_text(encoding='utf-8-sig'))
    # Pytest collects both functions and unittest methods, including mixed files.
    # A script runner or an import of pytest is not evidence that it runs every test.
    if definitions(tree) or any(isinstance(node, (ast.Import, ast.ImportFrom)) and
                               'pytest' in ast.unparse(node) for node in tree.body):
        return [executable, '-m', 'pytest', '-q', str(path)]
    return [executable, str(path)]


def unreachable(folders, selected, root=Path(__file__).resolve().parents[2]):
    """What is wrong with the test files of these folders: not selected by (folder, pattern) of a runner, or tests in it that no runner sees."""
    files = subprocess.check_output(['git', 'ls-files', '*.py'], cwd=root, text=True).splitlines()
    chosen = {p.resolve() for folder, pattern in selected for p in (root / folder).glob(pattern)}
    problems = []
    for name in files:
        path = root / name
        if not name.startswith(folders) or not (path.name.startswith('test_') or path.name.endswith('_test.py')):
            continue
        if path.resolve() not in chosen:
            problems.append(f'{name}: not selected by any check suite')
        problems.extend(f'{name}: {problem}' for problem in inventory_problems(path))
        if name.startswith('backend/tests/') and definitions(ast.parse(path.read_text(encoding='utf-8-sig'))):
            if command(path, 'python')[1:3] != ['-m', 'pytest']:
                problems.append(f'{name}: test definitions bypass discovery')
    return problems


def inventory_problems(path):
    tree = ast.parse(Path(path).read_text(encoding='utf-8-sig'))
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    problems = []
    seen = set()
    mains = [node.lineno for node in ast.walk(tree) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Attribute) and ast.unparse(node.func) == 'unittest.main']
    for node in definitions(tree):
        parent = parents[node]
        owner = parent.name if isinstance(parent, ast.ClassDef) else ''
        key = (owner, node.name)
        if key in seen:
            problems.append(f'{node.name}: shadowed test definition')
        seen.add(key)
        if mains and node.lineno > min(mains):
            problems.append(f'{node.name}: defined after unittest.main()')
        if isinstance(parent, ast.Module):
            continue
        if isinstance(parent, ast.ClassDef) and isinstance(parents[parent], ast.Module):
            if parent.name.startswith('Test') or any('TestCase' in ast.unparse(b) for b in parent.bases):
                continue
        problems.append(f'{node.name}: unreachable by test discovery')
    return problems


def pytest_collection_finish(session):
    """Compare actual collection with source definitions, once per parameterized definition.

    Code locations distinguish duplicate names. A skipped test is still collected;
    parameter sets may add executions but cannot hide a missing definition.
    """
    import inspect
    import pytest
    config, items = session.config, session.items
    collected_by_path = defaultdict(set)
    paths = {path: path.resolve() for path in {item.path for item in items}}
    for item in items:
        collected = collected_by_path[paths[item.path]]
        obj = getattr(item, 'obj', None)
        code = getattr(inspect.unwrap(obj), '__code__', None)
        if code is not None:
            collected.add(code.co_firstlineno)
    # Every requested file counts, including files with no items during a whole-directory run.
    for arg in config.args:
        path = Path(str(arg).split('::')[0])
        files = path.rglob('test_*.py') if path.is_dir() else [path]
        for file in files:
            if file.is_file():
                collected_by_path.setdefault(file.resolve(), set())
    problems = []
    for path, collected in sorted(collected_by_path.items()):
        if path.suffix != '.py':
            continue
        tree = ast.parse(path.read_text(encoding='utf-8-sig'))
        expected = {min([node.lineno, *[d.lineno for d in node.decorator_list]])
                    for node in definitions(tree)}
        missing = expected - collected
        if missing:
            names = [node.name for node in definitions(tree)
                     if min([node.lineno, *[d.lineno for d in node.decorator_list]]) in missing]
            problems.append(f'{path.name}: {len(expected)} defined, {len(expected & collected)} collected; missing {names}')
    if problems:
        raise pytest.UsageError('Test collection coverage failed: ' + '; '.join(problems))
