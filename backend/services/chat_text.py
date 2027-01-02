"""UTF-8 chat documents. Column handles resolve only against authorized reads."""
import csv
import hashlib
import io
import unicodedata
import re
from decimal import Decimal, ROUND_HALF_UP, localcontext

from services.agent.evidence.lexicon import currencies
from services.locale_defaults import CURRENCIES

CSV = 'text/csv'
PLAIN = 'text/plain'
TYPES = (CSV, PLAIN)
EXTENSIONS = frozenset(('txt md py js jsx ts tsx json csv html css scss yaml yml xml sh bat ps1 c cpp h hpp '
                        'java rs go rb php sql toml ini cfg conf log r swift kt dart').split())
MAX_CSV = 2 * 1024 * 1024
_COLUMN = re.compile(r'(sum|avg|min|max|count)\(\s*(c[0-9]+_\d+)\s*\)')


def inspect_text(name, data):
    mime = CSV if name.lower().endswith('.csv') else PLAIN
    if len(data) > MAX_CSV:
        raise ValueError('text_limit')
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise ValueError('text_invalid') from None
    if not text.strip() or re.search(r'[\x00-\x08\x0b\x0e-\x1f]', text):
        raise ValueError('text_invalid')
    if mime == CSV:
        parse(text)
    elif len(text) > 80000:
        raise ValueError('text_limit')
    return mime, [{'text': text, 'size': len(data)}]


def parse(text):
    # Count separators outside quotes in the header. Decimal commas in data cannot vote.
    try:
        header = next(io.StringIO(text, newline=None))
        delimiter = max(',;\t|', key=lambda d: len(next(csv.reader([header], delimiter=d))))
        reader = csv.reader(io.StringIO(text, newline=''), delimiter=delimiter, strict=True)
        names = next(reader)
        if not names or not all(n.strip() for n in names):
            raise ValueError('text_invalid')
        if len(names) > 100 or sum(map(len, names)) > 2000 or max(map(len, names)) > 200:
            raise ValueError('text_limit')
        rows = []
        cells = 0
        for row in reader:
            cells += len(row)
            if cells > 500000 or len(rows) >= 100000:
                raise ValueError('text_limit')
            rows.append(row)
    except (StopIteration, csv.Error):
        raise ValueError('text_invalid') from None
    if not rows:
        raise ValueError('text_invalid')
    return delimiter, names, rows


def columns(row) -> dict:
    """{handle: the column it stands for} of a table attached to a chat, for `aggregate`."""
    pid = str(row['id'])
    delimiter, names, rows = parse(row['pages'][0]['text'])
    prefix = int(hashlib.sha256(pid.encode()).hexdigest()[:16], 16)
    return {f'c{prefix}_{i + 1}': (pid, delimiter, names, rows, i) for i in range(len(names))}


_data = currencies()
_codes = set(_data['codes']) | set(CURRENCIES)
_units = {**_data['signs'], **{s: codes[0] for s, codes in _data['shared_signs'].items()},
          **{info['sign']: code for code, info in CURRENCIES.items()}, **{code: code for code in _codes}}
_unit = re.compile(r'(?<![A-Za-z])(' + '|'.join(map(re.escape, sorted(_units, key=len, reverse=True))) + r')(?![A-Za-z])')


def number(text, delimiter):
    raw = text.strip()
    if not raw or len(raw) > 40:
        return None
    # Require full groups of three and refuse malformed grouping instead of deleting punctuation.
    for point, group in ((',', '.'), ('.', ',')) if delimiter == ';' else (('.', ','), (',', '.')):
        sep = re.escape(group)
        if re.fullmatch(rf'[+-]?(?:\d+|\d{{1,3}}(?:{sep}\d{{3}})+|\d{{1,3}}(?:[ \u00a0]\d{{3}})+)(?:\{point}\d+)?', raw):
            return Decimal(''.join(raw.replace(group, '').replace(point, '.').split()))
    return None


def _header_unit(header):
    code = re.search(r'\(([A-Z]{3})\)\s*$', header)
    if code and code[1] in _codes:
        return code[1]
    sign = header.strip().split()[-1]
    if any(unicodedata.category(ch) == 'Sc' for ch in sign):
        return _units.get(sign)
    return None


def aggregate(expression, columns):
    match = _COLUMN.fullmatch(expression.strip())
    if not match:
        return None
    op, handle = match.groups()
    if handle not in columns:
        return {'error': 'unknown_column'}
    pid, delimiter, names, rows, index = columns[handle]
    units = set()
    values, skipped = [], {}
    for n, row in enumerate(rows, 2):
        if len(row) != len(names):
            reason = 'row_width'
        elif not (cell := row[index].strip()):
            reason = 'empty'
        elif op == 'count':
            values.append(1)
            continue
        else:
            token = None if len(cell) > 64 else _unit.search(cell)
            if token and (token.start() == 0 or token.end() == len(cell)):
                cell = cell[:token.start()] + cell[token.end():]
            value = number(cell, delimiter)
            if value is not None:
                if token:
                    units.add(_units[token.group()])
                values.append(value)
                continue
            reason = 'not_numeric'
        skipped.setdefault(reason, []).append(n)
    got = {'expression': expression, 'source_id': pid, 'column': names[index], 'rows_used': len(values),
           'rows_skipped': {reason: {'count': len(ns), 'rows': ns[:100]} for reason, ns in skipped.items()}}
    if op != 'count' and (not values or len(units) > 1):
        return dict(got, error='mixed_currency' if values else 'no_numbers')
    header = _header_unit(names[index])
    if header and units and header not in units:
        units.clear()
    elif header and 'not_numeric' not in skipped:
        units.add(header)
    with localcontext() as context:
        context.prec = 90
        result = {'sum': sum, 'count': len, 'min': min, 'max': max,
                  'avg': lambda xs: (sum(xs) / len(xs)).quantize(Decimal('0.000001'), rounding=ROUND_HALF_UP)}[op](values)
    return dict(got, result=format(result, 'f') if isinstance(result, Decimal) else str(result),
                currency=next(iter(units)) if units and op != 'count' else None)


_WORD = re.compile(r'\S+')


def cut(text, limit: int) -> str:
    """`text` in at most `limit` characters: cut between two words, and never beside a number, so a cut shows no part of an amount
    ("1 200 euros" stands whole or not at all)."""
    text = str(text or '')
    if len(text) <= limit:
        return text
    words = list(_WORD.finditer(text, 0, limit + 200))
    for before, after in reversed(list(zip(words, words[1:]))):
        if before.end() <= limit and not any(map(str.isdigit, before[0] + after[0])):
            return text[:before.end()]
    number = next((w for w in words if 0 < w.start() < limit < w.end() and any(map(str.isdigit, w[0]))), None)
    return text[:number.start()].rstrip() if number else text[:limit]
