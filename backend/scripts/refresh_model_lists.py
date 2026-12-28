"""Read every provider's model list for every business now, by hand: the daily job, run once.

    python scripts/refresh_model_lists.py                      # every business that holds an AI key
    python scripts/refresh_model_lists.py --workspace <id>     # one business

The same work as the background job kind `ai_model_lists` (services/ai/model_lists.py): each business's own
keys from its vault, each provider's list API (free, never billed), the list stored per business and
provider, retired models marked, and every job type on a retired model moved to a working one with a
notice to the owner. Needs the server's environment (SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY,
KALMEX_VAULT_KEYS); runs in the reviewed job scope `job:ai_model_lists`. Prints what changed per business
and provider, never a key.

Session S11's job worker (services/background) is not in core-dev yet: once it is, the job kind runs daily
there and this command stays for running it by hand.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))


async def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--workspace', help='only this business (its workspace id)')
    a = ap.parse_args(argv)
    from services.ai import model_lists
    from services.supabase_client import service_scope
    if a.workspace:
        from services import connections
        from services.tenancy import workspace_context
        with service_scope(f'job:{model_lists.JOB_KIND}'), workspace_context(a.workspace):
            await connections.warm(a.workspace, keys=True)
            report = {a.workspace: await model_lists.refresh(a.workspace, notify=True)}
    else:
        report = await model_lists.daily()
    for ws, result in report.items():
        if not isinstance(result, dict) or 'providers' not in result:
            print(f'{ws}: {result}')
            continue
        for provider, r in result['providers'].items():
            if r.get('ok'):
                print(f'{ws} {provider}: {r["models"]} models; new {r["new"]}; retired {r["retired"]}; back {r["back"]}')
            else:
                print(f'{ws} {provider}: not read ({r.get("error")})')
        for move in result.get('moves') or []:
            print(f'{ws} moved {move["job_type"]}: {move["from"]} -> {move["to"]} ({"done" if move.get("moved") else "not moved"})')
    print(json.dumps({'businesses': len(report)}))
    return 0


if __name__ == '__main__':
    sys.exit(asyncio.run(main()))
