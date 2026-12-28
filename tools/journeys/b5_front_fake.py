"""Offline chat provider for browser journeys and the restored-installation check.

Recognise the loop by its offered tools. Other calls go to the existing streaming fake.
Revision 1: it answers 400 where the provider does (disabled
thinking or a forced tool choice on claude-sonnet-5-5, between_tools on any other model or with another field).
"""
from __future__ import annotations

import asyncio
import json
import uuid

import httpx

LOOP_TOOLS = {'ask_choices', 'get_tasks', 'save_task'}
SLOW_WORDS = 'Tell me something that takes a while'      # the journey's first message: its answer comes late
SLOW_SECONDS = 3.0


def _newest_words(body: dict) -> str:
    last = (body.get('messages') or [{}])[-1].get('content')
    if isinstance(last, str):
        return last
    return next((p.get('text', '') for p in reversed(last or []) if isinstance(p, dict) and p.get('type') == 'text'
                 and not str(p.get('text', '')).lstrip().startswith(('<context>', '<memory>'))), '')


class _Paced(httpx.AsyncByteStream):
    def __init__(self, frames):
        self.frames = frames

    async def __aiter__(self):
        for delay, f in self.frames:
            if delay:
                await asyncio.sleep(delay)
            yield f

    async def aclose(self):
        pass


def _refusal(body: dict) -> str | None:
    model, th = body.get('model'), body.get('thinking') or {}
    effort = (body.get('output_config') or {}).get('effort') or 'high'
    if th.get('type') == 'disabled' and model == 'claude-sonnet-5-5':
        return 'thinking.disabled is not supported'
    if th.get('type') == 'between_tools' and (model != 'claude-sonnet-5-5' or set(th) != {'type'}
                                              or effort not in ('low', 'medium', 'high')):
        return 'thinking.between_tools is not supported here'
    if (body.get('tool_choice') or {}).get('type') in ('any', 'tool') and model == 'claude-sonnet-5-5':
        return 'tool_choice any/tool is not supported'
    return None


def _answer(body: dict, words: str | None = None) -> httpx.Response:
    refusal = _refusal(body)
    if refusal:
        return httpx.Response(400, json={'type': 'error', 'error': {'type': 'invalid_request_error',
                                                                    'message': refusal}})
    slow = _newest_words(body).startswith(SLOW_WORDS)
    words = words or ('Here is the slow answer. It took a while.' if slow else 'Here is the quick answer.')
    f = lambda k, d: f'event: {k}\ndata: {json.dumps(d)}\n\n'.encode()
    frames = [(0, f('message_start', {'type': 'message_start', 'message': {
        'id': 'msg_b5j_' + uuid.uuid4().hex[:8], 'type': 'message', 'role': 'assistant', 'model': body.get('model'),
        'content': [], 'stop_reason': None, 'usage': {'input_tokens': 40, 'output_tokens': 1}}})),
        (SLOW_SECONDS if slow else 0.3, f('content_block_start', {'type': 'content_block_start', 'index': 0,
                                          'content_block': {'type': 'text', 'text': ''}}))]
    frames += [(0.01, f('content_block_delta', {'type': 'content_block_delta', 'index': 0, 'delta': {
        'type': 'text_delta', 'text': words[i:i + 10]}})) for i in range(0, len(words), 10)]
    frames += [(0, f('content_block_stop', {'type': 'content_block_stop', 'index': 0})),
               (0, f('message_delta', {'type': 'message_delta', 'delta': {'stop_reason': 'end_turn'},
                                       'usage': {'output_tokens': 40}})),
               (0, f('message_stop', {'type': 'message_stop'}))]
    return httpx.Response(200, headers={'content-type': 'text/event-stream'}, stream=_Paced(frames))


FRONT_CALLS: list[str] = []          # the person's words of every front call answered here (the journeys count them)


def is_front(body: dict) -> bool:
    return LOOP_TOOLS <= {t.get('name') for t in body.get('tools') or []}


def install(streaming_fake, words_for=None) -> None:
    """The streaming fake answers every provider call of the backend already; its class gains the front calls.
    words_for(body) may choose the words of a front call's plain reply (None: the quick or the slow answer)."""
    base = type(streaming_fake)

    class WithFront(base):
        def __call__(self, request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content or b'{}') if request.method == 'POST' else {}
            if is_front(body):
                FRONT_CALLS.append(_newest_words(body))
                return _answer(body, words_for(body) if words_for else None)
            return base.__call__(self, request)

    streaming_fake.__class__ = WithFront
