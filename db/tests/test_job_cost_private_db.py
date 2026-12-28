"""What a person's background job cost is read by that person only, not by a colleague of the same business."""
from __future__ import annotations

import sys
import uuid
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
from services.usage import ledger  # noqa: E402

pytestmark = pytest.mark.isolation


def test_a_colleague_reads_nothing_of_a_job_and_the_members_own_figure_stays(app_stack):
    from services.supabase_client import ScopedClient
    s = app_stack
    owner, ws = s.owner_with_workspace('Job cost')
    member = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')", (ws, member.user_id))
        period = c.execute("select date_trunc('month', now() at time zone 'UTC')::date").fetchone()[0]
        tags = {}
        for person, cost in ((owner, '0.5'), (member, '0.03')):
            chat = s.call('POST', '/brain/v2/chats', person.token, workspace=ws).json()['conversation_id']
            request = uuid.uuid4()
            c.execute('insert into public.kalmex_chat_turns (id, user_id, conversation_id, author_id, message, status) '
                      "values (%s, %s, %s, %s, 'Compare prices', 'done')", (request, ws, chat, person.user_id))
            c.execute("insert into public.kalmex_requests (id, user_id, conversation_id, author_id, seq, message) "
                      "values (%s, %s, %s, %s, 1, 'Compare prices')", (request, ws, chat, person.user_id))
            job = c.execute('insert into public.kalmex_mind_jobs (user_id, conversation_id, author_id, request_id, title, goal, limit_usd) '
                            "values (%s, %s, %s, %s, 'Prices', 'Prices', 5) returning id", (ws, chat, person.user_id, request)).fetchone()[0]
            tags[f'mind:{job}'] = cost
        mine = list(tags)[1]
        # besides the two jobs: work of the business, the member's own request, and a kind of tag nobody knows
        for build, cost in (*tags.items(), ('', '0.002'), (f'person:{member.user_id}', '0.001'), ('other:thing', '7')):
            c.execute('insert into public.kalmex_usage_ledger (id, user_id, period, provider, feature, specialist, build, status, basis, '
                      "estimate_usd, cost_usd, settled_at) values (%s, %s, %s, 'openai', 'f', 's', %s, 'settled', 'measured', 1, %s, now())",
                      (uuid.uuid4(), ws, period, build, cost))
    client = ScopedClient(s.stack.url, s.stack.anon_key, member.token, ws)
    seen = client.table('kalmex_usage_ledger').select('build').eq('user_id', ws).execute().data
    assert sorted(r['build'] for r in seen) == sorted(['', mine, f'person:{member.user_id}'])
    assert ledger.readable_tags(client, ws, tags) == {mine}
    assert Decimal(str(ledger.cost_by_tag(client, ws, mine)['total_usd'])) == Decimal('0.03')
    assert Decimal(str(ledger.readable_summary(client, ws, str(period))['spent_usd'])) == Decimal('0.033')
