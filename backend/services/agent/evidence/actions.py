"""References exist only in the tool results of this reply. Never search user or model text for backing."""
import json
import re
import secrets

from services.agent.evidence import lexicon
from services.registry.action_doors import FACT_KINDS

TOKEN = re.compile(r'\[\[[ \t]*(r[0-9a-f]+\.\d+|o\d+):([a-z_]+)[ \t]*\]\]')
START = re.compile(r'\[\[\s*(?:r(?!ead:|epeat:)|o\d)', re.I)
LOOSE = re.compile(r'\[\[\s*(?:r(?!ead:|epeat:)|o\d)[^\]\n]*(?:\]\]?)?', re.I)


def leaves(result):
    for index, row in enumerate(result.get('rows') or [result.get('row')], 1):
        if isinstance(row, dict):
            for action in row.get('actions') or [row]:
                if isinstance(action, dict):
                    yield index, action


def state(row):
    if row.get('kind') == 'refused':
        return 'refused'
    if row.get('outcome') == 'sent' and row.get('kind') == 'send':
        return 'sent'
    return row.get('group')


def report(row, status):
    """Bind the status to *this* row. A valid tag beside unrelated prose proves nothing."""
    labels = lexicon.words('en')['action_status']
    title = ' '.join(str(row.get('title') or row.get('action') or '').split())
    # A title can itself be a command or a claim. Never interpret embedded markup.
    title = title.replace('[[', '').replace(']]', '').replace('{{', '').replace('}}', '')
    title = re.sub(r'[\u202a-\u202e\u2066-\u2069]', '', title).replace('"', "'")
    if row.get('kind') in FACT_KINDS:
        return title
    if not title:
        return labels[status]
    return labels['line'].format(status=labels[status], title=title.rstrip('.'))


def status_for(result, row):
    if result.get('item') == 'work.open_items':
        return 'not_confirmed' if row.get('kind') == 'not_confirmed' else 'waiting'
    return state(row)


def mark(result):
    prefix = secrets.token_hex(6)
    for index, (_, row) in enumerate(leaves(result), 1):
        status = status_for(result, row)
        if status in lexicon.words('en')['action_status'] and status != 'line':
            row['report'] = report(row, status)
            row['citation'] = f'[[r{prefix}.{index}:{status}]]'


def read(content, item='actions.done', lookup=1):
    try:
        result = json.loads(content)
    except (ValueError, TypeError):
        return ()
    if not isinstance(result, dict) or result.get('item') not in ('actions.done', 'work.open_items') or not result.get('recorded'):
        return ()
    if result['item'] != item:
        return ()
    found = []
    for index, row in leaves(result):
        match = TOKEN.fullmatch(str(row.get('citation', '')))
        if (match and match[1].startswith('r') and match[2] == status_for(result, row)
                and match[2] in lexicon.words('en')['action_status'] and match[2] != 'line'):
            found.append((match[1], match[2], row.get('kind'), report(row, match[2]), f'r{lookup}.{index}'))
    return tuple(found)


def own(outcome):
    kind, status = outcome.kind, outcome.status
    if status == 'waiting_approval':
        return 'waiting', kind, lexicon.words('en')['action_status']['waiting']
    if status != 'done':
        return None
    name = outcome.tool if kind == 'read' else kind
    line = lexicon.words('en')['action_outcome'].get(name)
    if line:
        return ('sent' if kind == 'send' else 'done'), kind, line
    return None


def resolve(sentence, scope):
    """The sentence with each tag it cites written as that record's own line, the records it cited, and the notes: a tag
    that names no record of this request is taken out (it is an internal mark, never words) and recorded. A tag may stand
    alone, in a list, a table, bold or after a time; words that already repeat the record's line keep them once."""
    if not START.search(sentence):
        return sentence, (), ()
    refs = {key: (status, kind, line, origin) for key, status, kind, line, origin in scope.action_rows}
    for n, outcome in enumerate(scope.outcomes, 1):
        label = own(outcome)
        if label:
            refs[f'o{n}'] = (*label, None)
    cited, notes = [], []

    def written(match):
        record = refs.get(match[1])
        if not record or record[0] != match[2]:
            notes.append({'kind': 'claim', 'code': 'unknown_record'})
            return ''
        cited.append(record)
        if record[2] in sentence:
            return ''
        ahead = TOKEN.sub('', sentence[:match.start()]).rstrip(' *_')
        if len(cited) > 1 and not re.search(r'[^\W_]', ahead):
            return '; ' + record[2]
        # after words of the model's own the record stands in brackets, never as if it were part of their sentence
        return f'({record[2]})' if re.search(r'[^\W\d_]', ahead) and ahead[-1] not in ':-|' else record[2]
    text = TOKEN.sub(written, sentence)
    if START.search(text):                      # a tag written wrong: nothing it could name
        notes.append({'kind': 'claim', 'code': 'unknown_record'})
        text = LOOSE.sub('', text)
    if text != sentence:
        text = re.sub(r'(?<=\S)[ \t]+(?=[.,;:!?]?(?:\n|$)|; )', '', text)
    if cited and re.search(r'\w["\')]*(?=\s*$)', text) and not text.lstrip().startswith('|'):
        text = re.sub(r'(?=\s*$)', '.', text, count=1)
    return text, tuple(cited), tuple(notes)
