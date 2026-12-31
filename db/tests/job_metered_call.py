"""Test helper (tests only): one metered model call made inside a job of a business, then whatever the
test does to this process (it is killed between the reservation and the settlement).

    python -m db.tests.job_metered_call <workspace> <job id> <fake provider url> <sleep seconds>
"""
import asyncio
import sys


async def main(ws, job_id, fake, sleep):
    from services.usage.meter import install
    install()
    import httpx
    from services.background.context import job_run
    from services.supabase_client import bound_job
    from services.tenancy import workspace_context
    from services.usage.tags import usage_tag
    job = {'id': job_id, 'kind': 'test:metered', 'user_id': ws}
    with bound_job(ws, 'job:test'), workspace_context(ws), job_run(job, 'killed-worker'), \
            usage_tag(feature='test:metered', build=f'job:{job_id}'):
        async with httpx.AsyncClient(timeout=120) as c:
            await c.post(fake + '/v1/messages', json={'model': 'claude-haiku-5-5', 'max_tokens': 300,
                                                      'messages': [{'role': 'user', 'content': 'hello ' * 200}],
                                                      'kalmex_test': {'sleep': float(sleep)}})


if __name__ == '__main__':
    asyncio.run(main(*sys.argv[1:5]))
