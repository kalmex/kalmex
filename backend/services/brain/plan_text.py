"""Protect text in historical plan events."""
from __future__ import annotations

from services.agent.release import ReleasedText, release_field
from services.ai.sealed import ModelText


def step_title(step):
    from services.agent.tools import spec
    from services.brain.words import words
    for name in step.get('tools') or ():
        tool = spec(name)
        if tool:
            return ReleasedText(tool.label)
    return ReleasedText(words('work.record.work_step'))

async def release_step(step: dict, question: str = '', release=release_field) -> dict:
    title = await release(step.get('title') or '', question=question)
    checked = dict(step, title=title or step_title(step))
    if isinstance(step.get('summary'), (str, ModelText)):
        checked['summary'] = await release(step['summary'], question=question) or ReleasedText('')
    return checked


async def _release_details(value, question, release):
    if isinstance(value, ReleasedText):
        return value          # accepted already (a need's quote the person wrote): a proven value passes as it is
    if isinstance(value, (str, ModelText)):
        return await release(value, question=question) or ReleasedText('')
    if isinstance(value, list):
        return [await _release_details(item, question, release) for item in value]
    if isinstance(value, dict):
        details = {}
        for key, item in value.items():
            released = await release(key, question=question)
            if released and released == key:
                details[released] = await _release_details(item, question, release)
        return details
    return value


async def release_plan(plan: dict, question: str, release=release_field) -> dict:
    from services.brain.words import words
    checked = dict(plan)
    for key, fallback in (('title', words('work.record.plan_title')), ('goal', '')):
        if key in checked:
            checked[key] = await release(checked[key], question=question) or ReleasedText(fallback)
    for key in ('steps', 'done', 'left'):
        if key in checked:
            checked[key] = [await release_step(step, question, release) for step in checked[key]]
    for key in ('needs', 'outputs', 'variants'):
        if key in checked:
            checked[key] = await _release_details(checked[key], question, release)
    return checked
