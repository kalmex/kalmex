"""A report from the public web that costs more than it was thought to: what is finished and paid is given, and the person reads what it cost.
On the real database and the real routes; the company is a script that bills as Claude does."""
from __future__ import annotations

import asyncio
import time

import pytest

from db.tests.test_mind_db import a_new_minute as a_new_minute  # noqa: PLC0414 - every test starts a new minute
from db.tests.test_mind_db import chat, say, sql, state
from db.tests.test_mind_db import world as world  # noqa: PLC0414 - module-scoped fixture

REPORT = '# Float glass in York\n\nTwo shops cut 4 mm glass: [Ouse Glass](https://ouse.example/) for 18 GBP and [Foss Glazing](https://foss.example/) for 21 GBP.'
CLOSE = 'Ouse Glass is the cheaper one. Delivery stays open.'
ASKED = 'write a report about float glass in York'


def answer(text, *, looks=0, usd=0.01, raw='end_turn', pages=(), calls=()):
    """One answer of Claude: its searches with what they found, its words, and what it takes for them."""
    from services import ai
    blocks = []
    for n in range(looks):
        blocks += [{'type': 'server_tool_use', 'id': f's{n}', 'name': 'web_search', 'input': {'query': f'glass {n}'}},
                   {'type': 'web_search_tool_result', 'tool_use_id': f's{n}', 'content': [
                       {'type': 'web_search_result', 'url': u, 'title': t, 'encrypted_content': 'x'} for u, t in pages[n:n + 1]]}]
    blocks += [{'type': 'text', 'text': text}] if text else []
    return ai.Response(provider='anthropic', model='claude-sonnet-5-5', model_version='x', id='r', text=text, tool_calls=calls, json=None,
                       finish_reason='tool_calls' if calls else 'stop', raw_finish_reason=raw, cost_usd=usd,
                       usage=ai.Usage(input_tokens=1000, output_tokens=100, raw={'input_tokens': 1000, 'output_tokens': 100,
                                                                                 'server_tool_use': {'web_search_requests': looks}}),
                       message=ai.Message('assistant', ((ai.Text(text),) if text else ()) + calls, native=None if calls else ai.types.Native('anthropic', 'claude-sonnet-5-5', blocks)))


@pytest.fixture
def report(world, monkeypatch):
    """report(*answers) -> (how the job ended, its message in the chat, the titles of its documents, what the company was asked)"""
    from services import ai
    from services.ai import client
    from services.mind import jobs
    w, asked = world, []

    def run(*answers, limit=1, **start):
        answers = list(answers)

        async def company(request, *, progress=None, **_):
            asked.append(request)
            if progress is not None:
                progress.sent = True
            await asyncio.sleep(0)
            given = answers.pop(0) if answers else answer('asked once too often')
            if isinstance(given, Exception):
                raise given
            if given.text:
                yield ai.StreamEvent('text', text=given.text)
            yield ai.StreamEvent('done', response=given)
        monkeypatch.setattr(client, 'stream_events', lambda request, **kw: (w['ai'] if any(t.name == 'job' for t in request.tools) else company)(request, **kw))
        cid = chat(w)
        rid = say(w, cid, ASKED, [('job', {'action': 'start', 'title': 'Float glass', 'goal': 'x', 'limit_usd': limit, **(start or {'research': True})})], 'Working.')
        for _ in range(150):
            rows = sql(w, 'select id, revision, state, result, cost_usd::float from kalmex_mind_jobs where request_id = %s', rid)
            if rows and rows[0][2] not in ('running', 'waiting'):
                break
            time.sleep(0.1)
        (jid, revision, ended, result, cost), = rows
        end = jobs._end_id(str(jid), revision)
        said = state(w, cid)['requests'][end]['answer']['text']
        made = [t for t, in sql(w, 'select r.title from kalmex_request_outputs o join kalmex_chat_results r on r.id = o.result_id where o.request_id = %s', end)]
        return {'state': ended, 'result': result, 'said': said, 'documents': made, 'cost': cost, 'asked': list(asked), 'job': str(jid)}
    return run


def test_a_finished_report_is_given_also_when_it_cost_more_than_it_was_allowed(report):
    """One call took 583,010 tokens and 1.44 USD of the 1.00 it was allowed. The report was there, and the job said that it had stopped at its limit."""
    got = report(answer(REPORT, looks=21, usd=1.23))
    assert (got['state'], got['documents'], len(got['asked'])) == ('done', ['Float glass in York'], 1)
    assert got['cost'] == pytest.approx(1.44)
    assert got['said'] == 'The report is ready: Float glass in York.\n\nIt cost $1.44, more than the $1.00 it was allowed.'


def test_a_report_inside_its_limit_ends_with_the_words_of_the_ai_and_says_nothing_of_its_price(report):
    got = report(answer(REPORT, looks=8, usd=0.3), answer(CLOSE))
    assert (got['state'], got['said'], got['documents'], len(got['asked'])) == ('done', CLOSE, ['Float glass in York'], 2)


@pytest.mark.parametrize('refusal', ['quota', 'silent'])
def test_a_finished_report_does_not_wait_for_its_last_words(report, refusal, monkeypatch):
    from services.ai import errors
    from services.mind import jobs
    monkeypatch.setattr(jobs, 'PAUSE', 0.1, raising=False)
    broken = errors.QuotaExceededError('no credits left', provider='anthropic', status=400) if refusal == 'quota' else errors.ServerError('busy', provider='anthropic', status=529)
    got = report(answer(REPORT, looks=8, usd=0.3), broken, broken, broken)
    assert (got['state'], got['said'], got['documents']) == ('done', 'The report is ready: Float glass in York.', ['Float glass in York'])


def test_a_limit_that_is_too_low_for_a_report_is_said_before_anything_starts(world):
    import json

    from services import ai
    cid = chat(world)
    say(world, cid, ASKED, [('job', {'action': 'start', 'research': True, 'title': 'Float glass', 'goal': 'x', 'limit_usd': 0.05})], 'It needs more.')
    got = json.loads(next(p.content for m in reversed(world['ai'].asked[-1].messages) for p in m.parts if isinstance(p, ai.ToolResult)))
    assert got['error'].startswith('A report with this model needs a limit of at least $') and not state(world, cid)['actions']
    assert not sql(world, "select 1 from kalmex_mind_jobs where conversation_id = %s", cid)


def test_a_research_handed_back_in_parts_goes_on_inside_the_limit(report):
    """Anthropic hands a long search back after ten rounds. Its next part is held with what the first one left."""
    got = report(answer('', looks=10, usd=0.45, raw='pause_turn'), answer(REPORT, looks=2, usd=0.12), answer(CLOSE))
    assert (got['state'], got['said'], got['documents']) == ('done', CLOSE, ['Float glass in York'])
    first, second, _ = got['asked']
    assert second.messages[:-1] == first.messages and second.messages[-1].native and second.provider_options == first.provider_options


def test_a_research_whose_money_ran_out_before_it_was_written_keeps_the_pages_it_found(report):
    pages = (('https://ouse.example/', 'Ouse Glass, York'), ('https://foss.example/', 'Foss Glazing, York'))
    got = report(answer('', looks=10, usd=0.89, raw='pause_turn', pages=pages))
    assert (got['state'], len(got['asked']), got['documents']) == ('stopped', 1, [])
    assert got['said'].startswith('It reached the most it may cost, $1.00.') and 'Ouse Glass, York' in got['said'] and 'Foss Glazing, York' in got['said']


def test_a_document_that_is_made_is_given_by_a_job_that_stops_at_its_limit(report):
    from services import ai
    made = ai.ToolCall('c1', 'create_document', {'title': 'Prices of float glass', 'text': REPORT})
    got = report(answer('', usd=1.2, calls=(made,)), steps=['Collect the prices', 'Write them down'])
    assert (got['state'], got['documents']) == ('stopped', ['Prices of float glass'])
    assert got['said'].startswith('It reached the most it may cost, $1.00.') and got['said'].endswith('- Prices of float glass')


@pytest.fixture
def no_document(monkeypatch):
    """no_document(times): the database does not save a document so often. -> how often it was asked"""
    from services.mind import jobs, tools
    monkeypatch.setattr(jobs, 'PAUSES', (0, 0.1, 0.1), raising=False)
    (spec, real), asked = tools.TOOLS['create_document'], []

    def fails(times):
        async def create(args, ctx):
            asked.append(args)
            if len(asked) <= times:
                raise RuntimeError('the database did not answer')
            return await real(args, ctx)
        monkeypatch.setitem(tools.TOOLS, 'create_document', (spec, create))
        return asked
    return fails


def test_a_paid_report_whose_document_is_not_saved_at_once_is_not_researched_again(report, no_document):
    """A document that is not saved the first time is saved again; the research behind it is paid once."""
    tried = no_document(2)
    got = report(answer(REPORT, looks=8, usd=0.3), answer(CLOSE))
    assert (got['state'], got['said'], got['documents'], len(got['asked']), len(tried)) == ('done', CLOSE, ['Float glass in York'], 2, 3)
    assert got['cost'] == pytest.approx(0.39)


def test_a_paid_report_that_can_not_be_saved_is_given_in_the_chat(report, no_document):
    no_document(99)
    got = report(answer(REPORT, looks=8, usd=0.3))
    assert (got['state'], got['documents'], len(got['asked'])) == ('done', [], 1)
    assert got['said'] == 'The report could not be saved as a document, so here it is in full.\n\n' + REPORT


def test_what_a_job_found_and_paid_outlives_a_moment_in_which_the_database_did_not_keep_it(report, monkeypatch):
    from services.mind import jobs
    monkeypatch.setattr(jobs, '_keepable', keeps_all := jobs._keepable)
    lost = []

    def keepable(value):
        if isinstance(value, dict) and 'Two shops cut' in str(value.get('found')) and not lost:
            lost.append(1)
            raise RuntimeError('the database did not answer')
        return keeps_all(value)
    monkeypatch.setattr(jobs, '_keepable', keepable)
    got = report(answer(REPORT, looks=8, usd=0.3), answer(CLOSE))
    assert lost and (got['state'], got['said'], got['documents'], len(got['asked'])) == ('done', CLOSE, ['Float glass in York'], 2)


def test_what_an_ordinary_job_looked_up_and_paid_is_not_looked_up_again_when_keeping_it_failed(report, monkeypatch):
    from services import ai
    from services.mind import jobs, tools
    spec, looked, lost = tools.TOOLS['web_search'][0], [], []

    async def search(args, ctx):
        looked.append(args['query'])
        return {'results': [{'title': 'Ouse Glass', 'url': 'https://ouse.example/', 'text': 'Two shops cut 4 mm glass'}]}
    monkeypatch.setitem(tools.TOOLS, 'web_search', (spec, search))
    keeps_all = jobs._keepable

    def keepable(value):
        if isinstance(value, dict) and 'Two shops cut' in str(value.get('found')) and not lost:
            lost.append(1)
            raise RuntimeError('the database did not answer')
        return keeps_all(value)
    monkeypatch.setattr(jobs, '_keepable', keepable)
    got = report(answer('', calls=(ai.ToolCall('c1', 'web_search', {'query': 'float glass York'}),)), answer('Ouse Glass has it.'), steps=['Look it up', 'Say it'])
    assert lost and (got['state'], got['said'], looked, len(got['asked'])) == ('done', 'Ouse Glass has it.', ['float glass York'], 2)
