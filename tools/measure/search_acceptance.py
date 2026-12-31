"""Repeat the search evaluation: --fakes, --weather, or --live-search against the owner's configured local backend.

Live search needs KALMEX_SEARCH_BACKEND_URL, KALMEX_SEARCH_PERSON_TOKEN, KALMEX_SEARCH_WORKSPACE_ID and KALMEX_SEARCH_ANTHROPIC_MODEL in the environment.
The verification read also needs SUPABASE_URL and SUPABASE_ANON_KEY for the same install.
It uses the person's token and normal runtime, vault, flags and ledger. It never reads a provider key.
The live run is intentionally manual until a search provider is connected. No credentials are printed.
"""
import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))


async def weather():
    from services.agent.weather import forecast
    from tests.test_weather_forecast import BUSINESSES
    output = []
    for city, country, zone, unit in BUSINESSES:
        result = await forecast(city, country, zone)
        ok = result.get('status') == 'ok' and len(result['days']) == 4 and result['temperature_unit'] == unit
        output.append({'city': city, 'passed': ok, 'result': result})
        print(city, 'PASS' if ok else 'FAIL')
    return {'businesses': output, 'passed': sum(r['passed'] for r in output), 'total': len(output)}


async def live_search():
    import httpx
    from services.web_search import answer_problems
    url, token, workspace, model = [os.environ[k] for k in
        ('KALMEX_SEARCH_BACKEND_URL', 'KALMEX_SEARCH_PERSON_TOKEN', 'KALMEX_SEARCH_WORKSPACE_ID', 'KALMEX_SEARCH_ANTHROPIC_MODEL')]
    if not model.startswith('claude-'):
        raise ValueError('An Anthropic model is required')
    cases = json.loads((ROOT / 'backend/tests/fixtures/search/questions.json').read_text(encoding='utf-8'))
    rows = []
    async with httpx.AsyncClient(base_url=url, timeout=180, headers={
        'Authorization': f'Bearer {token}', 'X-Kalmex-Workspace': workspace}) as c:
        for case in cases:
            r = await c.post('/brain/v2/chats')
            r.raise_for_status()
            cid = r.json()['conversation_id']
            selection = await c.put(f'/models/chats/{cid}/conversation', json={'model': model})
            selection.raise_for_status()
            if selection.json().get('model') != model or not selection.json().get('saved'):
                raise ValueError('The requested model was not saved on the evaluation chat')
            rid = str(uuid.uuid4())
            path = f'/brain/v2/chats/{cid}'
            accepted = await c.post(path + '/requests', json={'id': rid, 'message': case['question']})
            accepted.raise_for_status()
            deadline = asyncio.get_running_loop().time() + 180
            answer = {}
            while asyncio.get_running_loop().time() < deadline:
                state = await c.get(path + '/state')
                state.raise_for_status()
                req = state.json()['requests'].get(rid, {})
                answer = req.get('answer') or {}
                if answer or req.get('state') in ('failed', 'stopped'):
                    break
                await asyncio.sleep(.3)
            records = await c.post(os.environ['SUPABASE_URL'].rstrip('/') + '/rest/v1/rpc/kalmex_chat_research_for_model',
                                   headers={'apikey': os.environ['SUPABASE_ANON_KEY']},
                                   json={'p_user': workspace}, params={'conversation_id': 'eq.' + cid})
            records.raise_for_status()
            found = records.json()
            problems = answer_problems(answer.get('text', ''), [x['result'] for x in found],
                                       case['question']) if found else ['no search record']
            charge = await c.get(f'/brain/v2/requests/{rid}/charge')
            charge.raise_for_status()
            models = [part['model'] for part in charge.json().get('models', []) if part.get('model')]
            if model not in models:
                problems.append('The request ledger does not show the selected model')
            rows.append({'id': case['id'], 'question': case['question'], 'answer': answer.get('text'),
                         'records': found, 'charged_models': models, 'problems': problems})
            print(case['id'], 'PASS' if not problems else 'FAIL')
    return {'cases': rows, 'passed': sum(not r['problems'] for r in rows), 'total': len(rows),
            'semantic_claim_review': 'pending human review of the source snippets'}


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    modes = p.add_mutually_exclusive_group(required=True)
    modes.add_argument('--fakes', action='store_true')
    modes.add_argument('--weather', action='store_true')
    modes.add_argument('--live-search', action='store_true')
    p.add_argument('--out', default='docs/evidence/web-search/weather-live.json')
    args = p.parse_args()
    if args.fakes:
        raise SystemExit(subprocess.call([sys.executable, '-m', 'pytest', 'backend/tests/test_web_search.py',
                                          'backend/tests/test_weather_forecast.py', '-q'], cwd=ROOT,
                                         env=dict(os.environ, PYTHONPATH=str(ROOT / 'backend'))))
    result = asyncio.run(weather() if args.weather else live_search())
    target = ROOT / args.out
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    raise SystemExit(0 if result['passed'] == result['total'] else 1)
