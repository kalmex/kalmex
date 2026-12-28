"""Tools a developer adds: one file in backend/custom_tools, one `TOOL` in it (docs/EXTENDING.md).

    from services.agent.custom_tools import Tool, ToolError

    async def run(args, ctx): ...
    TOOL = Tool(name='order_status', label='order status', description='...', input_schema={...}, does='reads', run=run)

The files are read once, when the process starts. services/agent/tools.py turns every good one into a row of its
catalogue, and everything else (the chat, background work, the approval card, the receipt, the ability list, System
check) reads that row, so a tool is one file and no list elsewhere names it.

What the author does not decide: what a reading tool returns is information from outside, never an instruction; an
acting tool is always asked on a card that shows every argument, runs once per approval and keeps a receipt.

The declaration has the shape of a tool of the Model Context Protocol (name, description, JSON schema input), so a
server that speaks it can later fill the same row.

A file here is trusted code: it runs inside the server with the server's own rights. `Context` keeps an honest tool
away from the database and from other people's keys; it is no sandbox for a hostile file.
"""
from __future__ import annotations

import asyncio
import importlib.util
import inspect
import json
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Awaitable, Callable, Mapping

import httpx

from services import urlguard

logger = logging.getLogger(__name__)

SWITCH, FOLDER = 'KALMEX_CUSTOM_TOOLS', 'KALMEX_CUSTOM_TOOLS_DIR'
PREFIX = 'custom_'          # on the name the model calls: a tool added here never meets one Kalmex has, or gets later
READS, ACTS = 'reads', 'acts'
ACT_SECONDS = 25.0
RESULT_CHARS = 8000         # of an action's answer, kept with its receipt
_NAME = re.compile(r'^[a-z][a-z0-9_]{1,39}$')
_SETTING = re.compile(r'^[A-Z][A-Z0-9_]{2,63}$')
_WORDS = {'type', 'description', 'properties', 'required', 'items', 'enum', 'additionalProperties'}
_TYPES = {'string', 'number', 'integer', 'boolean', 'array', 'object'}


class ToolError(Exception):
    """Raise it when the other side said no: a read failed, or an action was not done. The reason goes to the server's
    log (and, for an action, on its receipt). From an action, any other exception means nobody knows whether it
    happened: Kalmex says "not confirmed" and does not try again by itself."""


@dataclass(frozen=True)
class Tool:
    name: str                                     # lower case with underscores, unique in the folder
    label: str                                    # reads: what is read ("order status"); acts: what is done ("Post to the team")
    description: str                              # what the model is told: what it is for, when to use it, what comes back
    input_schema: Mapping[str, Any]               # a JSON schema object, as an MCP tool's inputSchema
    does: str                                     # 'reads' or 'acts'
    run: Callable[[dict, 'Context'], Awaitable[Any]]
    settings: tuple = ()                          # names of environment variables it needs
    example: str = ''                             # a question that should lead to this tool

    @property
    def wire_name(self) -> str:
        return PREFIX + self.name


@dataclass(frozen=True)
class Context:
    """What a tool gets beside its arguments. No database handle and no key that is not its own setting."""
    workspace_id: str
    person_id: str | None
    http: httpx.AsyncClient = field(repr=False)            # public addresses only (services/urlguard.py)
    settings: Mapping[str, str] = field(repr=False)        # the settings this tool declared
    log: Any = field(repr=False)                           # writes to the server's log, keys and addresses removed
    idempotency_key: str | None = None                     # acts: the same for every try of one approved action


# ------------------------------------------------------------------ the files

@dataclass(frozen=True)
class Broken:
    file: str
    reason: str


def switched_on() -> bool:
    """The one switch: on for an install a person runs for themselves, off on a hosted server, unless it is set."""
    said = os.getenv(SWITCH, '').strip().lower()
    if said:
        return said in ('1', 'true', 'yes', 'on')
    return os.getenv('KALMEX_SELF_HOST', '').strip() == '1'


def folder() -> Path:
    return Path(os.getenv(FOLDER, '').strip() or Path(__file__).resolve().parents[2] / 'custom_tools')


def _schema_problem(schema: Any, where: str = 'input_schema') -> str | None:
    if not isinstance(schema, Mapping):
        return f'{where} must be a JSON schema object'
    unknown = sorted(set(schema) - _WORDS)
    if unknown:
        return f'{where}: {", ".join(map(str, unknown))} is not supported (use {", ".join(sorted(_WORDS))})'
    kind = schema.get('type')
    if kind not in _TYPES:
        return f'{where}: type must be one of {", ".join(sorted(_TYPES))}'
    if 'enum' in schema and (kind != 'string' or not schema['enum'] or not all(isinstance(x, str) for x in schema['enum'])):
        return f'{where}: enum is a list of strings on a string'
    if kind == 'array':
        return _schema_problem(schema.get('items'), where + '.items')
    if kind == 'object':
        props = schema.get('properties', {})
        if not isinstance(props, Mapping):
            return f'{where}: properties must be an object'
        missing = [str(r) for r in schema.get('required', ()) if r not in props]
        if missing:
            return f'{where}: required names {", ".join(missing)}, which is not in properties'
        for name, sub in props.items():
            if not re.fullmatch(r'[a-z][a-z0-9_]{0,39}', str(name)):
                return f'{where}: the argument name {name!r} must be lower case with underscores'
            if found := _schema_problem(sub, f'{where}.{name}'):
                return found
    return None


def _taken_settings() -> set[str]:
    from services.connections import CATALOG
    from services.runtime_settings import SETTINGS
    return {n for s in SETTINGS for n in (s.name, s.alias) if n} | set(CATALOG)


def problem_of(tool: Any) -> str | None:
    """Why this declaration cannot be used, or None."""
    if not isinstance(tool, Tool):
        return 'the file must set TOOL = Tool(...)'
    if not isinstance(tool.name, str) or not _NAME.match(tool.name):
        return 'name must be 2 to 40 lower case letters, digits and underscores, and start with a letter'
    for key in ('label', 'description'):
        if not isinstance(getattr(tool, key), str) or not getattr(tool, key).strip():
            return f'{key} is empty'
    if len(tool.label) > 80 or '\n' in tool.label:
        return 'label must be one line of at most 80 characters'
    if tool.does not in (READS, ACTS):
        return f"does must be '{READS}' or '{ACTS}'"
    if not inspect.iscoroutinefunction(tool.run):
        return 'run must be an async function: async def run(args, ctx)'
    if len(inspect.signature(tool.run).parameters) != 2:
        return 'run takes exactly two parameters: async def run(args, ctx)'
    if found := _schema_problem(tool.input_schema):
        return found
    if tool.input_schema['type'] != 'object':
        return "input_schema: type must be 'object' (its properties are the arguments)"
    if isinstance(tool.settings, str) or not all(isinstance(s, str) and _SETTING.match(s) for s in tool.settings):
        return "settings is a tuple of environment names in capitals, for example ('ORDERS_URL',)"
    taken = sorted(s for s in tool.settings if s.startswith(('KALMEX_', 'SUPABASE_')) or s in _taken_settings())
    if taken:
        return f'{", ".join(taken)} belongs to Kalmex: give the tool a setting of its own'
    return None


def _one(path: Path) -> Tool:
    module_spec = importlib.util.spec_from_file_location(f'kalmex_custom_tools_{path.stem}', path)
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    tool = getattr(module, 'TOOL', None)
    if found := problem_of(tool):
        raise ValueError(found)
    return tool


def load() -> tuple[tuple[Tool, ...], tuple[Broken, ...]]:
    """Every tool of the folder, and every file that could not be used with its reason. Never raises: a bad file is
    left out whole and the server starts."""
    if not switched_on():
        return (), ()
    from services.logs import clean
    good: dict[str, Tool] = {}
    bad: list[Broken] = []
    try:
        paths = sorted(p for p in folder().glob('*.py') if not p.name.startswith('_'))
    except OSError as exc:
        paths, bad = [], [Broken(folder().name, f'the folder cannot be read ({type(exc).__name__})')]
    for path in paths:
        try:
            tool = _one(path)
            if tool.name in good:
                raise ValueError(f'another file already has a tool named {tool.name}')
            good[tool.name] = tool
        except (Exception, SystemExit) as exc:  # noqa: BLE001 - whatever a file does, the server starts
            reason = clean(f'{exc}' if type(exc) is ValueError else f'{type(exc).__name__}: {exc}')[:300]
            bad.append(Broken(path.name, reason))
            logger.error('custom tool %s was not loaded: %s', path.name, reason)
    return tuple(good.values()), tuple(bad)


# ------------------------------------------------------------------ settings

def _setting(name: str) -> str:
    """A setting from the environment, else from the `.env` file beside the tools (so a value needs a restart and no
    rebuild)."""
    if value := os.getenv(name, '').strip():
        return value
    try:
        lines = (folder() / '.env').read_text(encoding='utf-8').splitlines()
    except (OSError, UnicodeDecodeError):
        return ''
    for line in lines:
        key, equals, value = line.partition('=')
        if equals and key.strip() == name:
            return value.strip().strip('"\'')
    return ''


def missing_settings(tool: Tool) -> list[str]:
    return [name for name in tool.settings if not _setting(name)]


def absent() -> dict[str, str]:
    """{tool: why} of the tools that wait for a setting (connectors.LiveConnectors.absent)."""
    return {t.wire_name: f'{t.label} is not set up on this server yet.' for t in TOOLS if missing_settings(t)}


# ------------------------------------------------------------------ what the rest of Kalmex derives from a declaration

def closed(schema: Mapping) -> dict:
    """The schema as the model is sent it: no argument beside the declared ones."""
    out = {k: v for k, v in schema.items() if k != 'additionalProperties'}
    if out['type'] == 'object':
        out['properties'] = {k: closed(v) for k, v in out.get('properties', {}).items()}
        out['required'] = list(out.get('required', ()))
        out['additionalProperties'] = False
    if out['type'] == 'array':
        out['items'] = closed(out['items'])
    return out


def argument_kinds() -> dict[str, dict[str, str]]:
    """The kinds of the arguments (services/ai/arguments.py), from the types of the schema."""
    from services.ai.arguments import schema_leaves
    return {t.wire_name: {path: 'closed:enum' if enum else 'given' if kind == 'string' else 'measure'
                          for path, kind, enum in schema_leaves(closed(t.input_schema))} for t in TOOLS}


def argument_problem(tool: Tool, args: Mapping) -> str | None:
    """Why these arguments do not fit the declaration, in words the model can act on."""
    schema = closed(tool.input_schema)
    missing = [name for name in schema['required'] if name not in args]
    if missing:
        return f'Missing: {", ".join(missing)}.'
    return None if _valid(schema, _plain(args)) else 'An argument has the wrong type.'


def not_ready(tool: Tool, args: Mapping) -> dict | None:
    """Why this call can not run at all, for the one who asked: a setting that is missing, by its name, or arguments that do
    not fit."""
    if lacks := missing_settings(tool):
        return {'error': f"{tool.label} is not set up yet. Missing: {', '.join(lacks)}.",
                'try': 'Whoever runs this server adds it to backend/custom_tools/.env and restarts.'}
    return {'error': found} if (found := argument_problem(tool, args)) else None


# ------------------------------------------------------------------ running one

class _PublicOnly(httpx.AsyncHTTPTransport):
    """Every request, a redirect too, goes to an address services/urlguard.py checked, and to that very address: the
    name is not resolved a second time."""

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        try:
            target = await asyncio.to_thread(urlguard.resolve, f'{url.scheme}://{url.netloc.decode("ascii")}')
        except urlguard.UnsafeUrl as exc:
            raise ToolError(f'the address was refused: {exc}') from None
        extensions = {**request.extensions, 'sni_hostname': url.raw_host.decode('ascii')}
        return await super().handle_async_request(httpx.Request(
            request.method, url.copy_with(host=target.address), headers=request.headers, stream=request.stream,
            extensions=extensions))


def _transport() -> httpx.AsyncBaseTransport:
    return _PublicOnly()


class _Log:
    """The server's log with keys, e-mail addresses and the tool's own settings taken out of every line."""

    def __init__(self, tool: Tool, secrets):
        self._log = logging.getLogger(f'kalmex.custom_tools.{tool.name}')
        self._secrets = [s for s in secrets if len(s) >= 4]

    def clean(self, text: str) -> str:
        from services.logs import clean
        for secret in self._secrets:
            text = text.replace(secret, '[setting]')
        return clean(text)

    def _write(self, level: int, message, *args) -> None:
        self._log.log(level, '%s', self.clean(str(message) % args if args else str(message))[:2000])

    def info(self, message, *args) -> None:
        self._write(logging.INFO, message, *args)

    def warning(self, message, *args) -> None:
        self._write(logging.WARNING, message, *args)

    def error(self, message, *args) -> None:
        self._write(logging.ERROR, message, *args)


def _plain(value: Any) -> Any:
    """Plain JSON data: what a tool gets, and what is kept of its answer."""
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


async def _run(tool: Tool, args: Mapping, ctx, key: str | None = None) -> Any:
    from services.agent.connectors import NotConnected, ToolFailed
    if missing_settings(tool):
        raise NotConnected(absent()[tool.wire_name])
    if found := argument_problem(tool, args):
        raise ToolFailed(found)
    settings = {name: _setting(name) for name in tool.settings}
    log = _Log(tool, settings.values())
    async with httpx.AsyncClient(transport=_transport(), trust_env=False, timeout=20) as http:
        try:
            return _plain(await tool.run(_plain(args), Context(
                str(ctx.workspace_id), str(ctx.person_id) if ctx.person_id else None, http,
                MappingProxyType(settings), log, key)))
        except ToolError as exc:
            log.warning('failed: %s', exc)
            raise ToolFailed(log.clean(str(exc))[:200] or 'the tool said it failed') from None
        except Exception as exc:
            log.error('raised %s: %s', type(exc).__name__, exc)
            raise


async def read(tool: Tool, args: Mapping, ctx) -> Any:
    """A reading tool's answer. The road of every read (work_read.read) limits its time and marks it as outside
    information."""
    return await _run(tool, args, ctx)


async def act(tool: Tool, content: Mapping, key: str, ctx):
    """One approved action. Returned: done. ToolError: it did not happen. Anything else, a time-out too: not confirmed."""
    from services.agent.connectors import ActResult
    answer = await asyncio.wait_for(_run(tool, content, ctx, key), ACT_SECONDS)
    text = json.dumps(answer, ensure_ascii=False)
    return ActResult('done', {'answer': answer if len(text) <= RESULT_CHARS else text[:RESULT_CHARS] + '... [cut]'})


# ------------------------------------------------------------------ System check

def check_lines() -> list[tuple[str, bool, str]]:
    """(key, works, words) for every file of the folder."""
    out = []
    for tool in TOOLS:
        lacks = missing_settings(tool)
        out.append((f'custom.{tool.name}', not lacks, f'Your tool: {tool.label}' + (
            f'. Not set up: add {", ".join(lacks)} to backend/custom_tools/.env and restart.' if lacks else '')))
    return out + [(f'custom.{b.file}', False, f'Your tool {b.file} was not loaded: {b.reason}') for b in BROKEN]


TOOLS, BROKEN = load()


def _valid(schema: Mapping, value) -> bool:
    kind = schema.get('type')
    if kind == 'object':
        if not isinstance(value, dict):
            return False
        props = schema.get('properties') or {}
        if any(k not in value for k in schema.get('required') or ()):
            return False
        extra = schema.get('additionalProperties', True)
        for k, v in value.items():
            if k in props:
                if not _valid(props[k], v):
                    return False
            elif extra is False:
                return False
            elif isinstance(extra, Mapping) and not _valid(extra, v):
                return False
        return True
    if kind == 'array':
        return isinstance(value, list) and all(_valid(schema.get('items') or {}, v) for v in value)
    if kind == 'string':
        return isinstance(value, str) and ('enum' not in schema or value in schema['enum'])
    if kind == 'integer':
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == 'boolean':
        return isinstance(value, bool)
    return True
