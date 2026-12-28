"""Drain queued chat turns and reconcile receipts for work that previously started."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)
KIND = 'agent_task'
RUN_KIND = 'agent_run'
FOLLOW_UP_GRACE = timedelta(minutes=2)


async def run_job(job: dict) -> None:
    """Finish a previously queued chat job without running its request."""
    from services.background import worker as jobs

    logger.info('Queued chat turns are disabled. The request was not run.')
    await jobs.finish_job(job['id'], {'status': 'disabled', 'reason': 'chat_turns_disabled'})


async def follow_up(workspace_id: str) -> dict:
    """Receipts of background work still 'running' whose job ended (or vanished): say how it ended."""
    from services.supabase_client import get_supabase
    client = get_supabase()

    def sweep():
        rows = (client.table('kalmex_agent_receipts').select('id,conversation_id,outcome_key,job_id,summary,detail,'
                                                              'status,updated_at,kind')
                .eq('user_id', workspace_id).in_('status', ['running', 'paused']).eq('kind', 'background')
                .limit(200).execute().data or [])
        fixed = 0
        for r in rows:
            jid = r.get('job_id') or (r['outcome_key'].split(':', 1)[1] if r['outcome_key'].startswith('job:') else None)
            job = None
            if jid:
                got = client.table('kalmex_jobs').select('id,status,failure_reason,result,updated_at') \
                    .eq('user_id', workspace_id).eq('id', jid).limit(1).execute().data or []
                job = got[0] if got else None
            if job is not None and job['status'] in ('waiting', 'working', 'claimed', 'retrying', 'queued'):
                continue
            disabled = (job or {}).get('result') or {}
            if disabled.get('status') == 'disabled':
                entry = {'kind': 'background', 'status': 'failed', 'action': 'Background work', 'summary': r['summary'],
                         'detail': {**(r.get('detail') or {}), 'reason': 'Chat turns are disabled. The request was not run.'}}
            elif job is not None and job['status'] == 'completed':
                answer = (job.get('result') or {}).get('answer') or ''
                entry = {'kind': 'background', 'status': 'done', 'action': 'Background work', 'summary': r['summary'],
                         'detail': {**(r.get('detail') or {}), 'answer': answer}}
            else:
                reason = (job or {}).get('failure_reason') or ('it was cancelled' if (job or {}).get('status') ==
                                                               'cancelled' else 'the work stopped and could not finish')
                entry = {'kind': 'background', 'status': 'failed', 'action': 'Background work', 'summary': r['summary'],
                         'detail': {**(r.get('detail') or {}), 'reason': reason}}
            client.rpc('kalmex_agent_receipt_record', {
                'p_user': workspace_id, 'p_conversation': r['conversation_id'], 'p_turn': None, 'p_job': None,
                'p_approval': None, 'p_key': r['outcome_key'], 'p_entry': entry}).execute()
            fixed += 1
        return fixed
    return {'closed': await asyncio.to_thread(sweep)}


async def with_open_background(ids: list[str]) -> set:
    """The businesses that have background receipts still open (the follow-up runs only there)."""
    from services.supabase_client import get_supabase
    if not ids:
        return set()
    rows = await asyncio.to_thread(lambda: get_supabase().table('kalmex_agent_receipts').select('user_id')
                                   .in_('user_id', ids).in_('status', ['running', 'paused']).eq('kind', 'background')
                                   .limit(1000).execute().data or [])
    return {str(r['user_id']) for r in rows}
