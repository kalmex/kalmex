"""Exact sums for the agent (BRAIN-ABILITIES): totals, shares, percentages, dates and amounts of money.

    calculator.calculate('add_percent(1250 * 3, 18)', currency=code)  ->  {'result': '4425.00', 'exact': True, ...}

No eval and nothing that runs the model's text. The expression is read by Python's own parser into a syntax tree
(ast.parse reads, it never runs anything) and only an allow-list of node kinds is walked: numbers, dates written as
YYYY-MM-DD, + - * / and powers, brackets, the name `today` and the functions in FUNCTIONS. Any other node (a name, an
attribute, a subscript, a lambda, a comprehension, keywords) is refused before anything is worked out.

Numbers are decimals read from their own digits (0.1 + 0.2 is 0.3, never 0.30000000000000004). Sizes are bounded: the
expression's length, the number of its parts, a power's exponent and every value's number of digits, so no expression
can make the server work long or fill its memory.

`numbers_in` gives the numbers an expression uses. The calculator proves arithmetic, not operands.
"""
from __future__ import annotations

import ast
import calendar
import re
from datetime import date, timedelta
from decimal import (ROUND_HALF_UP, Decimal, DivisionByZero, Inexact, InvalidOperation, Overflow, localcontext)

MAX_CHARS = 400            # the expression
MAX_PARTS = 160            # nodes of its syntax tree
MAX_DIGITS = 30            # no value of 10**30 or more (or 10**-30 or less, other than zero)
MAX_LITERAL = 40           # characters of one written number
MAX_EXPONENT = 64          # a power's exponent: a whole number up to this size
PLACES = 10                # a result that does not end is given to this many decimal places
PRECISION = 60
MONEY_PLACES = 2
DAYS_LIMIT = 200 * 366     # dates stay within about two centuries of each other


class CalcError(ValueError):
    """The expression cannot be worked out (said to the model in plain words, so it can write it again)."""


_ISO = re.compile(r"(?<![\w'\".])(\d{4}-\d{2}-\d{2})(?![\w'\".])")
_SLASH_DATE = re.compile(r'\b\d{1,2}[./]\d{1,2}[./]\d{2,4}\b')
_PERCENT = re.compile(r'(?<![\w.])(\d+(?:\.\d+)?)\s*%')
_SIGNS = {'×': '*', '·': '*', '÷': '/', '−': '-', '^': '**'}
def _has_money_sign(expr: str) -> bool:
    """A currency sign or code from the defaults table (services/locale_defaults.py) in the expression."""
    from services.locale_defaults import money_tokens
    signs, _ = money_tokens()
    return any(s in expr for s in signs if not s.isalpha()) or bool(
        re.search(r'(?<![A-Za-z])(?:' + '|'.join(re.escape(s) for s in signs if s.isalpha()) + r')(?![A-Za-z])', expr))


def _prepare(text: str) -> str:
    expr = str(text or '').strip()
    if not expr:
        raise CalcError('the expression is empty')
    if len(expr) > MAX_CHARS:
        raise CalcError(f'the expression is longer than {MAX_CHARS} characters; work it out in smaller steps')
    for sign, op in _SIGNS.items():
        expr = expr.replace(sign, op)
    if _has_money_sign(expr):
        raise CalcError('write numbers only, without currency signs; give the currency in "currency"')
    if _SLASH_DATE.search(expr):
        raise CalcError('write dates as YYYY-MM-DD')
    expr = _ISO.sub(r"'\1'", expr)                    # a date written without quotes is a date, never 2026 - 11 - 11
    expr = _PERCENT.sub(r'(\1/100)', expr)            # 15% is 15/100
    if '%' in expr:
        raise CalcError('% is a percentage only after a number (15%); there is no remainder operator')
    return expr


def _parse(expr: str) -> ast.Expression:
    try:
        tree = ast.parse(expr, mode='eval')
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        raise CalcError('the expression cannot be read; use numbers, + - * / ( ) and the listed functions') from None
    if sum(1 for _ in ast.walk(tree)) > MAX_PARTS:
        raise CalcError('the expression has too many parts; work it out in smaller steps')
    if isinstance(tree.body, ast.Tuple):
        raise CalcError('write numbers without thousands separators (1250, not 1,250), one expression at a time')
    return tree


def _months(d: date, n: Decimal) -> date:
    n = _whole(n, 'the number of months')
    index = d.year * 12 + (d.month - 1) + n
    year, month = divmod(index, 12)
    if not 1 <= year <= 9999:
        raise CalcError('the date is out of range')
    return date(year, month + 1, min(d.day, calendar.monthrange(year, month + 1)[1]))


def _whole(n, what: str) -> int:
    if not isinstance(n, Decimal) or n != n.to_integral_value():
        raise CalcError(f'{what} must be a whole number')
    return int(n)


def _number(x, what: str = 'this') -> Decimal:
    if not isinstance(x, Decimal):
        raise CalcError(f'{what} needs a number, not a date or a day name')
    return x


def _date(x, what: str = 'this') -> date:
    if not isinstance(x, date):
        raise CalcError(f'{what} needs a date written as YYYY-MM-DD')
    return x


def _avg(*xs):
    if not xs:
        raise CalcError('avg needs at least one number')
    return sum((_number(x, 'avg') for x in xs), Decimal(0)) / len(xs)


def _round(x, places=Decimal(0)):
    places = _whole(places, 'the number of decimal places')
    if not 0 <= places <= PLACES:
        raise CalcError(f'round to 0 to {PLACES} decimal places')
    with localcontext():                # asked for: rounding here does not make the result "not exact"
        return _number(x, 'round').quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def _add_days(d, n):
    days = _whole(n, 'the number of days')
    if abs(days) > DAYS_LIMIT:
        raise CalcError('the number of days is too large')
    try:
        return _date(d, 'add_days') + timedelta(days=days)
    except OverflowError:
        raise CalcError('the date is out of range') from None


def _sqrt(x):
    x = _number(x, 'sqrt')
    if x < 0:
        raise CalcError('a negative number has no square root')
    return x.sqrt()


def _sides(name, *xs):
    return [_number(x, name) for x in xs]


def _of(name, fn):
    def run(*xs):
        return fn(*_sides(name, *xs))
    return run


# name: (smallest and largest number of arguments, the function). Percentages are written as numbers (18 for 18%).
FUNCTIONS = {
    'sum': ((1, 60), _of('sum', lambda *xs: sum(xs, Decimal(0)))),
    'min': ((1, 60), _of('min', lambda *xs: min(xs))),
    'max': ((1, 60), _of('max', lambda *xs: max(xs))),
    'avg': ((1, 60), _avg),
    'abs': ((1, 1), _of('abs', lambda x: abs(x))),
    'round': ((1, 2), _round),
    'sqrt': ((1, 1), _sqrt),
    'percent_of': ((2, 2), _of('percent_of', lambda rate, amount: amount * rate / 100)),
    'as_percent': ((2, 2), _of('as_percent', lambda part, whole: part / whole * 100)),
    'percent_change': ((2, 2), _of('percent_change', lambda old, new: (new - old) / old * 100)),
    'add_percent': ((2, 2), _of('add_percent', lambda amount, rate: amount * (100 + rate) / 100)),
    'less_percent': ((2, 2), _of('less_percent', lambda amount, rate: amount * (100 - rate) / 100)),
    'without_percent': ((2, 2), _of('without_percent', lambda amount, rate: amount * 100 / (100 + rate))),
    'days_between': ((2, 2), lambda a, b: Decimal((_date(b, 'days_between') - _date(a, 'days_between')).days)),
    'add_days': ((2, 2), _add_days),
    'add_months': ((2, 2), lambda d, n: _months(_date(d, 'add_months'), n)),
    'weekday': ((1, 1), lambda d: _date(d, 'weekday').strftime('%A')),
}


def split_shares(total: Decimal, parts: Decimal, places: int = MONEY_PLACES) -> list[Decimal]:
    """A total split into equal shares in the smallest unit of its currency: the shares add up to the total
    exactly, and the cents left over by the division go one each to the first shares, so no share differs from another
    by more than one cent and nothing is lost or made up."""
    n = _whole(parts, 'the number of shares')
    if not 1 <= n <= 1000:
        raise CalcError('split between 1 and 1000 shares')
    total = _number(total, 'split')
    if total < 0:
        raise CalcError('split needs a total that is not negative')
    unit = Decimal(1).scaleb(-places)
    cents = (total / unit).to_integral_value(rounding=ROUND_HALF_UP)
    if cents * unit != total:
        raise CalcError(f'split needs a total written to {places} decimal places at most')
    base, extra = divmod(int(cents), int(n))
    return [(Decimal(base + (1 if i < extra else 0)) * unit) for i in range(int(n))]


def split_note(total: Decimal, parts: Decimal, places: int = MONEY_PLACES) -> str:
    """How the last cent went: said in words with the result, empty when the split came out even."""
    shares = split_shares(total, parts, places)
    unit = Decimal(1).scaleb(-places)
    higher = [x for x in shares if x != shares[-1]]
    if not higher:
        return ''
    word = 'cent' if places == 2 else 'smallest unit'
    first = 'The first share is' if len(higher) == 1 else f'The first {len(higher)} shares are'
    rest = len(shares) - len(higher)
    return (f'{first} one {word} more ({format(higher[0], "f")}); the other {rest} '
            f'{"is" if rest == 1 else "are"} {format(shares[-1], "f")}; together they add up to '
            f'{format(sum(shares, Decimal(0)), "f")}')


def _split_share(total, parts, index):
    n = _whole(parts, 'the number of shares')
    i = _whole(index, 'the share number')
    if not 1 <= i <= n:
        raise CalcError('the share number is from 1 to the number of shares')
    return split_shares(_number(total, 'split_share'), parts)[int(i) - 1]


def _bounded(v):
    if isinstance(v, Decimal):
        if not v.is_finite():
            raise CalcError('the result is not a number')
        if v and not -MAX_DIGITS < v.adjusted() < MAX_DIGITS:
            raise CalcError('a value is too large or too small to work out exactly')
    return v


FUNCTIONS['split_share'] = ((3, 3), _split_share)


class _Walker:
    def __init__(self, src: str, today: date | None):
        self.src, self.today = src, today

    def run(self, node):
        return _bounded(self.visit(node))

    def visit(self, node):
        if isinstance(node, ast.Expression):
            return self.run(node.body)
        if isinstance(node, ast.Constant):
            return self.constant(node)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            v = _number(self.run(node.operand), 'a minus sign')
            return -v if isinstance(node.op, ast.USub) else v
        if isinstance(node, ast.BinOp):
            return self.binop(node)
        if isinstance(node, ast.Name):
            if node.id == 'today' and self.today is not None:
                return self.today
            raise CalcError(f'unknown name "{node.id}"; use numbers, dates and the listed functions')
        if isinstance(node, ast.Call):
            return self.call(node)
        raise CalcError('only numbers, dates, + - * / ** ( ) and the listed functions can be used')

    def constant(self, node):
        value = node.value
        if isinstance(value, bool) or value is None:
            raise CalcError('only numbers and dates can be used')
        if isinstance(value, str):
            try:
                return date.fromisoformat(value)
            except ValueError:
                raise CalcError(f'"{value[:20]}" is not a date written as YYYY-MM-DD') from None
        if isinstance(value, (int, float)):
            text = (ast.get_source_segment(self.src, node) or '').replace('_', '')
            if not text or len(text) > MAX_LITERAL:
                raise CalcError('a number is too long')
            try:
                return Decimal(text)               # from its own digits: exact
            except InvalidOperation:
                raise CalcError(f'"{text}" is not a number') from None
        raise CalcError('only numbers and dates can be used')

    def binop(self, node):
        a, b = self.run(node.left), self.run(node.right)
        op = node.op
        if isinstance(a, date) or isinstance(b, date):
            if isinstance(op, ast.Sub) and isinstance(a, date) and isinstance(b, date):
                return Decimal((a - b).days)
            if isinstance(op, ast.Add) and isinstance(a, date):
                return _add_days(a, b)
            if isinstance(op, ast.Add) and isinstance(b, date):
                return _add_days(b, a)
            if isinstance(op, ast.Sub) and isinstance(a, date):
                return _add_days(a, -_number(b, 'a date minus'))
            raise CalcError('a date can only be added to or taken from (a number of days or another date)')
        a, b = _number(a), _number(b)
        if isinstance(op, ast.Add):
            return a + b
        if isinstance(op, ast.Sub):
            return a - b
        if isinstance(op, ast.Mult):
            return a * b
        if isinstance(op, ast.Div):
            if b == 0:
                raise CalcError('division by zero')
            return a / b
        if isinstance(op, ast.Pow):
            e = _whole(b, 'a power')
            if abs(e) > MAX_EXPONENT:
                raise CalcError(f'a power is at most {MAX_EXPONENT}')
            if a == 0 and e < 0:
                raise CalcError('division by zero')
            if a and (a.adjusted() + 1) * abs(e) > MAX_DIGITS * 2:
                raise CalcError('a value is too large or too small to work out exactly')
            return a ** e
        raise CalcError('only + - * / and ** can be used (no remainder or whole division)')

    def call(self, node):
        if not isinstance(node.func, ast.Name) or node.func.id not in FUNCTIONS:
            name = node.func.id if isinstance(node.func, ast.Name) else 'that'
            raise CalcError(f'"{name}" is not a function here; use: {", ".join(FUNCTIONS)}')
        if node.keywords or any(isinstance(a, ast.Starred) for a in node.args):
            raise CalcError('give a function its values in order, without names')
        (low, high), fn = FUNCTIONS[node.func.id]
        if not low <= len(node.args) <= high:
            raise CalcError(f'{node.func.id} takes {low}' + (f' to {high}' if high != low else '') + ' values')
        args = [self.run(a) for a in node.args]
        try:
            return fn(*args)
        except (DivisionByZero, ZeroDivisionError):
            raise CalcError('division by zero') from None


def _text(v: Decimal) -> str:
    out = format(v, 'f')
    if '.' in out:
        out = out.rstrip('0').rstrip('.')
    return '0' if out in ('-0', '') else out


def _split_said(tree, expr: str) -> str:
    """The way the last cent went, for an expression that is one `split_share(total, parts, n)` of plain numbers."""
    body = tree.body if isinstance(tree, ast.Expression) else tree
    if not (isinstance(body, ast.Call) and isinstance(body.func, ast.Name) and body.func.id == 'split_share'
            and len(body.args) == 3 and all(isinstance(a, ast.Constant) for a in body.args)):
        return ''
    try:
        return split_note(Decimal(str(ast.get_source_segment(expr, body.args[0])).replace('_', '')),
                          Decimal(str(ast.get_source_segment(expr, body.args[1]))))
    except (CalcError, InvalidOperation):
        return ''


def calculate(expression: str, *, currency: str = '', places: int | None = None, today: date | None = None,
              preserve_amount: bool = False, columns=None) -> dict:
    """Work out one expression exactly. Raises CalcError with a plain reason."""
    if columns:
        from services import chat_text
        aggregate = chat_text.aggregate(expression, columns)
        if aggregate is not None:
            return aggregate
    expr = _prepare(expression)
    tree = _parse(expr)
    with localcontext() as ctx:
        ctx.clear_flags()                       # the copy carries the flags of earlier work on this thread
        ctx.prec = PRECISION
        ctx.Emax, ctx.Emin = 999, -999
        ctx.traps[DivisionByZero] = ctx.traps[InvalidOperation] = ctx.traps[Overflow] = True
        ctx.traps[Inexact] = False
        try:
            value = _Walker(expr, today).run(tree)
        except (DivisionByZero, ZeroDivisionError):
            raise CalcError('division by zero') from None
        except (InvalidOperation, Overflow, OverflowError, RecursionError, MemoryError):
            raise CalcError('the expression cannot be worked out exactly') from None
        inexact = bool(ctx.flags[Inexact])
    out = {'expression': str(expression).strip()}
    if isinstance(value, date):
        return {**out, 'result': value.isoformat(), 'weekday': value.strftime('%A'), 'kind': 'date', 'exact': True}
    if isinstance(value, str):
        return {**out, 'result': value, 'kind': 'day', 'exact': True}
    currency = str(currency or '').strip().upper()[:8]
    if places is None and currency and not preserve_amount:
        places = MONEY_PLACES
    if places is not None:
        places = max(0, min(PLACES, int(places)))
        shown = value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
        result = format(shown, 'f')
    elif currency and preserve_amount:
        shown, result = value, _text(value)
        if len(result.partition('.')[2]) <= MONEY_PLACES:
            result = format(value, f'.{MONEY_PLACES}f')
    else:
        shown = value.quantize(Decimal(1).scaleb(-PLACES), rounding=ROUND_HALF_UP) if (
            value.as_tuple().exponent < -PLACES) else value
        result = _text(shown)
    exact = not inexact and shown == value
    out.update({'result': result, 'kind': 'number', 'exact': exact})
    if currency:
        out['currency'] = currency
    said = _split_said(tree, expr)
    if said:
        out['note'] = said
    elif shown != value:
        out['note'] = f'rounded to {places if places is not None else PLACES} decimal places'
    elif not exact:
        out['note'] = 'rounded (the exact value does not end)'
    return out


def numbers_in(expression: str) -> list[Decimal]:
    """The numbers an expression is worked out from, as written (15% gives 15). Dates are not numbers here."""
    try:
        expr = _prepare(expression)
        tree = _parse(expr)
    except CalcError:
        return []
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            text = (ast.get_source_segment(expr, node) or '').replace('_', '')
            try:
                found.append(Decimal(text))
            except InvalidOperation:
                continue
    return found                        # a written percentage gives its own number and a 100 (FREE)


def _operands(expression: str) -> list[Decimal]:
    """The numbers an expression is worked out from (numbers_in), without the number of decimal places a `round`
    is asked for: a way of writing the result, not a figure it is worked out from."""
    try:
        expr = _prepare(expression)
        tree = _parse(expr)
    except CalcError:
        return []
    places = set()
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'round'
                and len(node.args) == 2 and isinstance(node.args[1], ast.Constant)):
            places.add(id(node.args[1]))
    found = []
    for node in ast.walk(tree):
        if id(node) in places:
            continue
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            text = (ast.get_source_segment(expr, node) or '').replace('_', '')
            try:
                found.append(Decimal(text))
            except InvalidOperation:
                continue
    return found


def _key(n) -> Decimal:
    return Decimal(str(round(n, 6))).normalize()


AMOUNT_KINDS = ('number', 'money', 'percent', 'quantity')     # identifiers, dates, times, years, ordinals are none


def person_amounts(person_words: str, lang: str = 'en', *, tz: str | None = None, now=None) -> list:
    """(kind, amount) of every amount the person gave in this request, read by the values reader (typed numbers,
    money, percents, quantities; spelled whole numbers from the language file); never an identifier, a date, a time,
    a year or an ordinal. `tz`, `now`: the caller's business snapshot (S18 - BUSINESS-READ: no clock of its own)."""
    from services.agent.evidence import values
    clock = {'tz': tz} if tz else {}
    out = [(v.kind, _key(v.amount)) for v in values.values_in(str(person_words or ''), lang, **clock, now=now)
           if v.kind in AMOUNT_KINDS and v.amount is not None]
    out += [('number', _key(n)) for n in values.spelled_amounts(str(person_words or ''), lang)]
    return out


def amounts_with_units(text: str, lang: str = 'en') -> list:
    """Amounts for stated facts only. An identifier's digits still require evidence."""
    from services.agent.evidence import values
    text = stated_text(str(text or ''), lang)
    out, spans = [], []
    for v in values.values_in(text, lang):
        if v.kind not in AMOUNT_KINDS or v.amount is None:
            continue
        spans.append((v.at, v.end))
        units = set()
        if v.kind == 'money':
            units.update(v.currencies or ((v.currency,) if v.currency else ()))
            # A currency word can also be a weight. Preserve both readings of that occurrence.
            token = re.sub(r'[\d\s.,]+', '', v.text).casefold()
            if unit := values._grammar(lang)['units'].get(token):
                units.add(unit)
        elif v.unit:
            units.add(v.unit)
        out.append((v.kind, _key(v.amount), frozenset(units)))
    for match in re.finditer(r'\d+', text):
        if not any(start <= match.start() < end for start, end in spans):
            out.append(('number', Decimal(match.group()), frozenset()))
    out += [('number', _key(n), frozenset()) for n in values.spelled_amounts(text, lang)]
    return out


def stated_text(text: str, lang: str = 'en') -> str:
    """Separate digits missed as part of a word. Preserve parsed scales, signs and currency codes."""
    from services.agent.evidence import values
    spans = [(v.at, v.end) for v in values.values_in(text, lang) if v.kind in AMOUNT_KINDS]
    def separate(match):
        if any(start <= match.start() < end for start, end in spans):
            return match.group()
        return ' ' + match.group() + ' '
    return re.sub(r'\d+(?:[.,]\d+)*', separate, text)


def same_amounts(written: str, said, lang: str = 'en') -> bool:
    """An unknown unit is no contradiction. A currency needs positive evidence."""
    texts = [said] if isinstance(said, str) else said or ()
    theirs = [a for words in texts for a in amounts_with_units(words, lang)]

    def compatible(kind, units, other, source):
        if kind == 'money':
            return bool(units & source)
        if kind == 'number' or other == 'number':
            return True
        return bool(units & source) or kind == other == 'percent'

    return all(any(n == num and compatible(k, units, kind, source) for kind, num, source in theirs)
               for k, n, units in amounts_with_units(written, lang))
