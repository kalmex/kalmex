"""A reference requests a control. Only the current ability record can supply one."""
import re

REF = re.compile(r'\[\[action:([a-z0-9_]+)\]\]')
KEEP = re.compile(r'\[\[keep:(yes|rule|no)\]\]\s*')
REPEAT = re.compile(r'\[\[((?:repeat|which|main):[^\]\n]*)\]\]\s*')
REPEAT_KEYS = {'repeat:same', 'which:ask'}
MORE = re.compile(r'\[\[more:([^\]\n]*)\]\]\s*')
WAIT = re.compile(r'\[\[wait:([^\]\n]*)\]\]\s*')
READ = re.compile(r'\[\[read:([^\]\n]*)\]\]')
CONFIRM = re.compile(r'\[\[(confirm:[^\]\n]*)\]\]\s*')
FORM = re.compile(r'\[\[(form:[^\]\n]*)\]\]\s*')
FORM_TAGS = {'form:side', 'form:proceed', 'form:done', 'form:dismiss', 'form:new', 'form:waiting'}
ACTIONS = {'not_connected': 'connect', 'mode_off': 'agent', 'paused': 'agent',
           'month_budget': 'usage', 'no_key': 'models', 'no_permission': 'agent'}


def take(text, keys, release=None):
    if '[[wait:' in text:
        # Only the opening decision counts. A quotation later in the answer grants nothing.
        keep = KEEP.match(text.lstrip())
        wait = WAIT.match(text.lstrip(), keep.end()) if keep else None
        if wait and wait[1] == 'no' and not getattr(release, 'said', ''):
            keys.add('wait:no')
        text = WAIT.sub('', text)
    if '[[read:' in text:
        match = READ.search(text)
        if match and release is not None and release.read_number is None:
            number = match[1]
            release.read_number = int(number) if re.fullmatch(r'[1-9][0-9]{0,5}', number) else 0
        text = READ.sub('', text).rstrip(' ')
    keys.update(REF.findall(text))
    if '[[confirm:' in text:
        for match in CONFIRM.finditer(text):
            tag = match[1]
            if (tag not in ('confirm:yes', 'confirm:no') or tag in keys
                    or KEEP.sub('', text[:match.start()]).strip() or getattr(release, 'said', '')):
                keys.add('confirm:invalid')
            keys.add(tag)
        text = CONFIRM.sub('', text)
    if '[[form:' in text:
        for tag in FORM.findall(text):
            # A set alone would collapse two identical decisions, even across streamed units.
            if tag not in FORM_TAGS:
                tag = 'form:waiting'
            if tag in keys:
                keys.add('form:duplicate')
            keys.add(tag)
        text = FORM.sub('', text)
    if '[[keep:' in text:
        # the model's own word for whether the message asks to keep something, in any language; never shown
        for match in KEEP.finditer(text):
            if any(k.startswith('keep:') for k in keys) or text[:match.start()].strip() or getattr(release, 'said', ''):
                keys.add('keep:invalid')
            keys.add(f'keep:{match[1]}')
        text = KEEP.sub('', text)
    if '[[' in text:
        keys.update(tag for tag in REPEAT.findall(text)
                    if tag in REPEAT_KEYS or re.fullmatch(r'main:[1-9][0-9]{0,4}', tag))
        text = REPEAT.sub('', text)
    if '[[more:' in text:
        if 'yes' in MORE.findall(text):
            keys.add('more:yes')
        text = MORE.sub('', text)
    if '[[action:' not in text:
        return text
    # the button stands under the reply: a line that led to it ("Connect it here: ...") ends there
    text = re.sub(r'\s*:\s*(?:' + REF.pattern + r'\s*)+[.!]?(?=\s|$)', '.', text)
    return re.sub(r' +(?=[.,!?]|$)', '', REF.sub('', text))


def repeat_note(rows, person, keys):
    """Only references to visible conversation replies. The screen reads the words from those rows."""
    decision = REPEAT_KEYS.intersection(keys)
    if len(decision) != 1:
        return None
    replies = [r for r in reversed(rows) if r.get('author_id') == person
               and (r.get('answer') or {}).get('text') and r['answer'].get('written_by') != 'work']
    if not replies:
        return None
    if 'repeat:same' in decision:
        return {'repeat': 'same'}
    main = [int(k[5:]) for k in keys if k.startswith('main:')]
    index = main[0] if main else 2
    if len(main) <= 1 and 2 <= index <= len(replies):
        return {'which': [str(replies[0]['id']), str(replies[index - 1]['id'])]}
    return None


def action(row):
    if row.get('status') == 'yes':
        return None
    return ACTIONS.get(row.get('reason_code')) or ('connect' if row.get('status') == 'needs_connection' else None)


ANSWER_WORDS = 8          # a confirmation that deletes is at most this many words (the old plain-yes cap was 6)


def short_answer(message: str) -> bool:
    """A short answer of the person's own: few words, one line, no quote mark or code fence. Shape only, no word list."""
    text = str(message or '').strip()
    return (bool(text) and len(re.findall(r'\w+', text, re.UNICODE)) <= ANSWER_WORDS and '\n' not in text
            and not any(mark in text for mark in ('"', '\u201c', '\u201d', '\u05f4', '```', '>')))
