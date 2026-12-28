"""Figure ids in tests (S18 - FIGURE-IDS-KEYED, checks/registry-2-20-left/DESIGN-N1.md option A).

An id is keyed on its chat and its figure, so no literal can name one. A test names a figure the way the model does:
it reads the id from what it was given. A test that holds the table reads `table.ids(letter)` (writing order); a fake
model reads the request it was sent (order of first appearance). `refs` writes a test's ordinal placeholders
("{{c1}}", "{{c2-c1}}", "{{u1:$5}}") as those ids; a placeholder past the last id becomes a well-formed id no table
holds (an unknown reference).
"""
from __future__ import annotations

import re

from services.agent import figures

SCOPE = figures.chat_scope('test-chat')
ORDINAL = re.compile(r'(?<![A-Za-z0-9_])([a-z])([0-9]{1,2})(?![A-Za-z0-9_])')
INSIDE = re.compile(r'\{\{[^{}]*\}\}')


def table(scope: str = SCOPE) -> figures.Table:
    return figures.Table(scope)


def unknown(letter: str, n: int = 1) -> str:
    """A well-formed id that no table holds (its key is not HMAC output of any figure in a test)."""
    return f'{letter}_zzzz' + 'abcdefgh'[n % 8]


def ids_in(text: str) -> list[str]:
    """The ids of the references in `text` (a request as sent), in order of first appearance."""
    seen: list[str] = []
    for m in figures.REF.finditer(str(text)):
        for fid in figures.ID.findall(m.group(1)):
            if fid not in seen:
                seen.append(fid)
    return seen


def _order(source) -> list[str]:
    if isinstance(source, figures.Table):
        return source.ids()
    if isinstance(source, (list, tuple)):
        return list(source)
    return ids_in(str(source))


def nth(source, letter: str, n: int) -> str:
    """The n-th id (from 1) of `letter` in `source` (a table, a request text or a list of ids)."""
    got = [fid for fid in _order(source) if fid[:1] == letter]
    return got[n - 1] if 0 < n <= len(got) else unknown(letter, n)


def refs(text: str, source) -> str:
    """`text` with each ordinal id inside a reference written as the source's id (see the module)."""
    order = _order(source)

    def one(m):
        return ORDINAL.sub(lambda x: nth(order, x.group(1), int(x.group(2))), m.group(0))
    return INSIDE.sub(one, str(text))


def ordinals(text, source) -> str:
    """`text` with each id of the source written back as its ordinal ("c_k3f9q" as "c1"): how a test compares what
    code wrote with an expected text written in ordinals. An id the source does not hold stays as it is."""
    order = _order(source)
    names = {}
    for fid in order:
        names[fid] = f'{fid[0]}{sum(1 for x in order[:order.index(fid) + 1] if x[0] == fid[0])}'
    return figures.ID.sub(lambda m: names.get(m.group(0), m.group(0)), str(text))


def get(table: figures.Table, name: str):
    """The figure a test names by its ordinal ("c1": the first figure of letter c the table wrote)."""
    return table.get(nth(table, name[0], int(name[1:])))


def render(unit, table, *args, **kwargs):
    """figures.render of a unit as the model writes it: the test's ordinal placeholders as the table's ids."""
    return figures.render(refs(unit, table) if table is not None else unit, table, *args, **kwargs)


def codes(unit, table) -> list[str]:
    """Why the references of a unit could not be written (figures.Rendered.missing), as codes."""
    return [code for code, _ in render(unit, table).missing]


def reads_amount(unit: str) -> str:
    """What the one money reader reads in a text: 'digits', 'words' or '' (no amount)."""
    found = figures.amounts(figures.shown_text(unit)[0])[0]
    return '' if not found else 'words' if all(a.words for a in found) else 'digits'


def after_read(unit, table, *sources, question='', **scope):
    """One unit of an answer that read the business's records (truth/ladder.py `read_unit`): its references written,
    every figure nothing gave replaced by the visible words."""
    from services.agent.evidence import ladder
    return ladder.read_unit(refs(unit, table), ladder.Scope(question=question, sources=tuple(sources), tz='UTC',
                                                            currency='USD', business=True, table=table, **scope))
