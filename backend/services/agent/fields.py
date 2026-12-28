"""Verify fields of persisted work and documents against their sources."""
from __future__ import annotations

from services.agent import figures

LANG = 'en'


def field_scope(question, tz=None, now=None):
    from services.agent.evidence.ladder import Check, Scope
    return Scope(check=Check(), question=question, said=(question,), sources=(question,), tz=tz or 'UTC', now=now)


def sentence_cut(buffer: str, final: bool = False) -> int | None:
    """The role's sentence cutter (the one function the release binds and both run scripts import): where the first
    whole sentence of `buffer` ends, or None while it is still being written (services/agent/evidence/sentences.py: it
    waits for the first character of the next sentence, so a sentence is never cut early). It never cuts inside a
    figure reference: a cut that falls between '{{' and its '}}' (a line end, or the long run's cut
    at white space) moves to the first cut after the reference closes; while it is open, the unit waits."""
    from services.agent.evidence import sentences
    at = 0
    while True:
        cut = sentences.cut(buffer[at:], LANG, final=final)
        if cut is None:
            return None
        end = at + cut
        if not figures.open_reference(buffer, end):
            return end
        close = buffer.find('}}', end)
        if close < 0:
            return None                     # the reference is still being written (at the end: one unit)
        at = close + 2
        if buffer[at:at + 1] == '\n' and buffer[:at].strip():
            return at                       # a line end right after the reference closes the unit there


def checked_release(emit, scope, table: figures.Table | None = None, *, layout: bool = True, single: bool = False,
                    cite_prices: bool = True, gate=None, action_keys=None):
    """A release whose every unit is read once (truth/ladder.py `read_unit`) against `scope` and the turn's figure
    `table` before `emit` shows it, cut by the role's cutter: the role's answers and act words, and the run scripts'
    turns, go through this one binding. Each release has its own check budget."""
    from dataclasses import replace as _replace
    from services.agent.release import Release
    from services.agent.evidence import ladder
    r = Release(emit)
    r.action_keys = action_keys
    r.scope = scope = _replace(scope, check=(scope.check or ladder.Check(scope.request_id)).fresh(), table=table)
    r.check = scope.check
    calculated = {item.id for item in scope.reads if item.id.startswith('k_')}

    def read(unit, before, written):
        refs = [m for m in figures.REF.finditer(unit) if m[1] in calculated] if calculated else []
        if refs:
            from services import chat_text
            unit = chat_text.format_references(unit, refs)
        if gate is not None:
            # a figure the picture's two reads do not both give is never shown as read from it
            instead = gate.says(unit)
            if instead is not None:
                return ladder.Unit(instead)
        checked = ladder.read_unit(unit, scope, before, written)
        if checked.missing or figures.missing_words() in checked.text:
            return checked._replace(text='')
        if refs:
            ids = dict.fromkeys((*checked.read_ids, *(m[1] for m in refs)))
            checked = checked._replace(read_ids=tuple(ids))
        if cite_prices:
            from services.agent.evidence import origins
            return checked._replace(text=origins.cite_prices(unit, checked.text, table, scope.tz))
        return checked

    r.bind(read,
           cutter=(lambda buffer, final=False: None) if single else sentence_cut, layout=layout)
    return r
