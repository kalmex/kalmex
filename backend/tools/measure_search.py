"""From backend: python -m tools.measure_search OUTPUT.jsonl [--live].

Offline unless explicitly enabled. The orchestrator supplies the key via the
process environment. No application database, key vault or retry loop.
"""
import argparse
import asyncio
import json
import os
from pathlib import Path
from time import perf_counter

import httpx

from services import ai, web_search
from services.ai.selection import effort
from services.ai.sealed import open_text
from services.brain import estimate

QUESTIONS = (
    'What is the newest stable version of Python?',
    'When is the next Paris Air Show?',
    'Which days is the Louvre closed?',
    'What is the latest ECB deposit facility rate?',
    'What is the current US federal minimum wage?',
    'Find the latest UK national minimum wage for apprentices.',
    'How much does a seven day Swiss motorway vignette cost, if available?',
    'What is the current price of a single Paris metro ticket?',
    'What is the checked bag weight limit for British Airways economy?',
    'What is the current standard VAT rate in Ireland?',
    'When is the next leap year?',
    'Find the latest EU population estimate from Eurostat.',
    'What is the latest firmware for the Prusa MK4S?',
    'Find the official weight of the Canon EOS R8.',
    'What is the density of 6061 aluminium in kg per cubic metre?',
    'What is the current edition of ISO 9001?',
    'What time does the British Museum open on Sundays?',
    'What year did the James Webb Space Telescope launch?',
    'Which organisation publishes the Red List of Threatened Species?',
    'Find the latest version of the Blender long term support release.',
)


COMPARED_WITH = 'claude-haiku-4-5-20251001'      # the search model before the one in use (services/brain/data/models.json)


def fake(request):
    body = json.loads(request.content)
    assert body['tools'][0]['max_uses'] == 1
    return httpx.Response(200, json={
        'id': 'test', 'model': body['model'], 'stop_reason': 'end_turn',
        'content': [{'type': 'text', 'text': 'Fake answer from ' + body['model']}],
        'usage': {'input_tokens': 120, 'output_tokens': 30, 'server_tool_use': {'web_search_requests': 1}},
    })


async def run(output, live=False):
    route = estimate.search_route('quick')
    models = [route['model'], COMPARED_WITH]
    if len(set(models)) != 2 or any(estimate.search_fee(m) is None for m in models):
        raise ValueError('Two different priced search models are required')
    key = os.environ['ANTHROPIC_API_KEY'] if live else 'offline'
    tool = dict(web_search.ANTHROPIC_TOOL, max_uses=route['max_uses'])
    transport = None if live else httpx.MockTransport(fake)
    async with httpx.AsyncClient(transport=transport, trust_env=False) as client:
        with Path(output).open('x', encoding='utf-8') as stream:
            for index, question in enumerate(QUESTIONS):
                results = {}
                for model in (models[::-1] if index % 2 else models):
                    request = ai.Request(model=model, messages=[ai.Message.user(web_search.anthropic_prompt(question))],
                                         max_output_tokens=route['max_output'], effort=effort(model, 'search'),
                                         provider_options={'anthropic': {'tools': [tool]}})
                    start = perf_counter()
                    try:
                        answer = await ai.complete(request, http=client, retry=ai.NO_RETRIES, key=key)
                    except ai.ProviderError as error:
                        raise SystemExit(f'Question {index + 1}: {type(error).__name__}') from None
                    elapsed = perf_counter() - start
                    usage = answer.usage
                    count = (usage.raw.get('server_tool_use') or {}).get('web_search_requests')
                    cost = None if count is None or answer.cost_usd is None else round(
                        answer.cost_usd + count * estimate.search_fee(model), 8)
                    results[model] = dict(seconds=elapsed, usd=cost, searches=count,
                                          input_tokens=usage.input_tokens, output_tokens=usage.output_tokens,
                                          answer=open_text(answer.text), finish=answer.finish_reason)
                row = dict(fake=not live, question=question, results={m: results[m] for m in models})
                print(json.dumps(row, ensure_ascii=False), file=stream, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output')
    parser.add_argument('--live', action='store_true')
    args = parser.parse_args()
    asyncio.run(run(args.output, args.live))
