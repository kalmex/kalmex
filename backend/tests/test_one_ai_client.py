"""Every request to an AI model goes through the one AI client: there its cost is reserved and measured, and the person's
choice of company and model is kept. This reads the server's code for a request or a company's library anywhere else."""
import ast
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
_COMPLETION_PATHS = ('/v1/messages', '/v1/responses', '/chat/completions', ':generatecontent', ':streamgeneratecontent')
_MODEL_CLIENTS = {'services/ai/client.py', 'services/ai/compat.py'}
_HTTP_METHODS = {'post', 'request', 'stream', 'build_request'}
_PROVIDER_SDKS = {'anthropic', 'openai', 'google.generativeai', 'google.genai'}


def provider_call_problems(file: str, tree: ast.AST) -> list[str]:
    if file in _MODEL_CLIENTS or not file.startswith(('services/', 'routers/')):
        return []
    problems = []
    nodes = list(ast.walk(tree))
    assigned = {node.targets[0].id: node.value for node in nodes if isinstance(node, ast.Assign)
                and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)}
    for node in nodes:
        if isinstance(node, ast.Import):
            modules = [name.name for name in node.names]
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ''
            modules = [module, *(f'{module}.{name.name}' for name in node.names)]
        else:
            continue
        if any(module == sdk or module.startswith(sdk + '.') for module in modules for sdk in _PROVIDER_SDKS):
            problems.append(f'{file}:{node.lineno} imports a model provider SDK outside the AI client')

    for node in nodes:
        if not isinstance(node, ast.Call):
            continue
        method = getattr(node.func, 'attr', getattr(node.func, 'id', ''))
        if method not in _HTTP_METHODS:
            continue
        index = 0 if method == 'post' else 1
        url = next((kw.value for kw in node.keywords if kw.arg == 'url'),
                   node.args[index] if len(node.args) > index else None)
        if isinstance(url, ast.Name):
            url = assigned.get(url.id)
        if url is not None and any(
            isinstance(part, ast.Constant) and isinstance(part.value, str)
            and any(endpoint in part.value.lower() for endpoint in _COMPLETION_PATHS)
            for part in ast.walk(url)
        ):
            problems.append(f'{file}:{node.lineno} requests a model endpoint outside the AI client')
    return problems


def test_no_other_code_asks_a_model():
    problems = []
    for directory in ('services', 'routers'):
        for path in sorted((BACKEND / directory).rglob('*.py')):
            source = path.read_text(encoding='utf-8-sig')
            problems += provider_call_problems(path.relative_to(BACKEND).as_posix(), ast.parse(source))
    assert problems == []


def test_a_request_or_a_library_outside_the_client_is_found():
    tree = ast.parse("async def bypass(client):\n    await client.post('/v1/messages', json={})\n")
    assert provider_call_problems('services/bypass.py', tree)
    assert provider_call_problems('routers/bypass.py', ast.parse('from openai import AsyncOpenAI'))
    assert provider_call_problems('services/ai/client.py', tree) == []
