def test_a_draft_may_say_the_price_the_owner_set():
    from services.agent import owner_word
    said = owner_word._terms({'price': '$900', 'price_unit': 'per job', 'starting_price': 'yes', 'job_time': 3,
                              'job_unit': 'days', 'duration_minutes': 45})
    assert said == ['from $900 per job', 'usually 3 days a job']
    assert owner_word._terms({'price': '$250', 'price_unit': 'per session', 'duration_minutes': 45}) == [
        '$250 per session', '45 minutes a session']


def test_a_service_without_a_price_keeps_its_time_for_a_draft():
    from services.agent import owner_word
    from services.business_context import _sells
    one = _sells([{'name': 'Cake tasting', 'price_unit': 'per session', 'duration_minutes': 45}], 'ILS')[0]
    assert owner_word._terms(one) == ['45 minutes a session']




def test_the_persons_own_amount_over_a_plain_number_is_worked_out_and_stands():
    """"Split 250 EUR between 7": the reference {{u_a/7}} was refused as an unproven sum and its sentence left out."""
    from services.agent import figures
    from services.agent.evidence import ladder
    table = figures.Table('t')
    ref = figures.mark_money(table, 'u', 250, 'EUR', {'source': 'said'})
    said = f'Each friend pays about {{{{{ref.strip("{}").split(":")[0]}/7}}}}.'
    unit = ladder.read_unit(said, ladder.Scope(question='Split a 250 EUR dinner between 7 friends.', table=table))
    assert '35.71' in unit.text and not unit.missing and not unit.names
    assert not figures.one_amount('{{u_aaaaa+u_bbbbb}}') and not figures.one_amount('{{u_aaaaa*2+1}}')


def test_every_sentence_the_code_asks_for_by_name_exists():
    """A sentence was removed while four places still asked for it: the answer that needed it crashed."""
    import re
    from pathlib import Path
    from services.brain.words import words
    from services.mind import WORDS
    root = Path(__file__).resolve().parents[1]
    named = re.compile(r"\bwords\(\s*'([a-z_]+(?:\.[a-z_0-9]+)+)'")
    loop = root / 'services' / 'mind'               # the one loop has its own sentences beside it
    from services.mind.actions import MODE, _LABELS
    loop_keys = re.compile(r"\bwords\(\s*'([a-z_0-9.]+)'")
    texts = {f: f.read_text(encoding='utf-8') for folder in ('services', 'routers') for f in (root / folder).rglob('*.py')}
    # a file elsewhere that takes its sentences from the loop (the deck) is checked against the loop's
    of_loop = {f for f, text in texts.items() if f.is_relative_to(loop) or re.search(r'from services\.mind import [^\n]*\bwords\b', text)}
    own = {key for f in of_loop for key in loop_keys.findall(texts[f])}
    own.update(f'field.{key}' for key in _LABELS)
    for tool in (*MODE, 'remember', 'start_job'):
        own.update((f'act.{tool}', f'done.{tool}'))
    own.update(f'log.job.{state}' for state in ('done', 'failed', 'stopped'))
    own.update(f'log.{tool}' for tool in ('send_draft', 'save_draft', 'update_task', 'start_job'))
    own.update(f'task.entry.{went}' for went in ('moved', 'stayed', 'unknown'))
    own.add('done.save_customer.there')
    assert own and own <= set(WORDS), own - set(WORDS)
    asked = {m[1] for f, text in texts.items() if f not in of_loop for m in named.finditer(text)}
    missing = []
    for key in sorted(asked):
        try:
            words(key)
        except KeyError as exc:
            if str(exc).strip("'") == key:           # any other KeyError is a value the sentence takes
                missing.append(key)
    assert len(asked) + len(own) > 100 and missing == []
