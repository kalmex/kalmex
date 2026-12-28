"""Fields of a task that a part added to Kalmex brings along, as a reminder. Without one a task is Core's own.

`add(name, field)` once at start: the AI may then give the field to save_task, it stands on the task's card, it is written
after the yes and get_tasks shows it."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class Field:
    schema: dict                                # what the AI may give, as a JSON schema with its description
    # (ctx, value, task) -> the value as the card keeps it, None for nothing. Raises connectors.ToolFailed with the reason.
    # Asked before the card and with that kept value again after the yes; `task`: title, due and note as they will stand
    check: Callable[..., Awaitable]
    shown: Callable[[object], str]              # the kept value in words, for the card
    write: Callable[..., Awaitable]             # (ctx, task_id, value, new); written again after a server stop
    read: Callable[..., Awaitable]              # (ctx, what get_tasks gives) -> the same with this field


FIELDS: dict[str, Field] = {}


def add(name: str, field: Field) -> None:
    from services.mind import tools
    known = tools.TOOLS['save_task'][0].parameters['properties']
    if name in known:
        raise ValueError(f'a task has a {name} already')
    known[name], FIELDS[name] = field.schema, field


def of(content: dict) -> dict:
    return {name: content[name] for name in FIELDS if content.get(name) is not None}


async def checked(ctx, content: dict, task: dict) -> dict:
    kept = {name: await FIELDS[name].check(ctx, value, task) for name, value in of(content).items()}
    return {name: value for name, value in kept.items() if value is not None}


def lines(kept: dict) -> dict:
    return {name: FIELDS[name].shown(value) for name, value in kept.items()}


async def write(ctx, task_id: str, content: dict, new: bool) -> None:
    for name, value in of(content).items():
        await FIELDS[name].write(ctx, task_id, value, new)


async def read(ctx, got: dict) -> dict:
    for field in FIELDS.values():
        got = await field.read(ctx, got)
    return got
