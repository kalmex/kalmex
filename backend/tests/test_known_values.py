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
