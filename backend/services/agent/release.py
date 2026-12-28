"""One reply text, released unit by unit.

    release = Release(emit)                      # emit(text): the screen and the voice get the same words
    release.bind(read)                           # read(unit, before, written) -> truth/ladder.py Unit
    await release.piece(text)                    # the model's words as they come
    await release.pause()                        # a stretch of words is complete (a round, the opening line)
    await release.close()                        # the writing ended

The reply is an ordered list of units, cut by the truth check's own splitter (services/agent/evidence/sentences.py: it
knows abbreviations, times, decimals, initials, list items and quotes, so a unit is always a whole sentence). A unit
is released once, whole, and is final from then on: what is shown, what is spoken and what is saved are the same text
in the same order (`said`).

Each unit is read once (`read`, services/agent/evidence/ladder.py `read_unit`): its figures written by code, a figure
nothing gave replaced by visible words and named in `missing`, a private number shown by its last digits. No unit is held
for what it seems to say: what code has to add about the reply stands in Kalmex's own lines under it (`ladder.finish`,
`note`). A line that opens a list or a table's header waits for the first unit of what it opens. Every unit released is
kept in order (`units`): the answer's record of where each line came from is built from them
(services/agent/evidence/origins.py).

From the first missing figure on, the words go into `said` but not to the reader: the caller asks the model
once more, or calls `show` when the text stands as it is, so a person never sees words that a retry takes back.

The read runs in a worker thread, never on the event loop (another request is served while a long check runs), within
the release's own limit (truth/limits.py HARD_S); a unit whose read raised or did not finish in that time is counted as
not checked (`unchecked`). `note` adds Kalmex's own lines after the last unit.
"""
from __future__ import annotations

import asyncio

from services.ai.sealed import ModelText, ReleasedText, open_text


async def field(text: str | ModelText, scope, *, short: bool = True) -> Release:
    """One field a work wrote, read whole through `scope`: the scope and the
    figure table of the work's own answer, so a document, a draft or a task is judged by what the answer is judged by
    . No scope is an error, never a field that passes unchecked."""
    from services.agent.fields import checked_release
    if scope is None:
        raise TypeError('a field a work writes is released with the scope of the work')
    release = checked_release(None, scope, scope.table, layout=False, single=short)
    await release.piece(text)
    await release.close()
    return release


async def release_field(text: str | ModelText, *, question: str = '', short: bool = True,
                        complete: bool = True, scope=None, tz: str | None = None,
                        now=None, missing: list | None = None) -> ReleasedText | None:
    """Release a stored field against the same checks as the conversation Writer. `scope`: what the caller's model was
    given and read; None: words that come before any read (a title, a plan), held to the person's `question` alone.
    `complete`: the field goes to someone else or into a record, so it stands whole or not at all; else a missing
    figure shows as missing. `missing` receives the figures nothing gave, for the note to the model."""
    if scope is None:
        from services.agent.fields import field_scope
        # `tz`, `now`: the caller's business snapshot (S18 - BUSINESS-READ: the release reads no clock of its own)
        scope = field_scope(question, tz=tz, now=now)
    release = await field(text, scope, short=short)
    if missing is not None:
        missing.extend(release.missing)
    if complete:
        whole = release.whole_text()
        if whole and not release.scope.draft:
            # a value of a record or a plan: an address nobody gave is not written into it (a reply or a draft keeps its
            # words and names the address in a line of its own)
            from services.agent.evidence import ladder
            if await asyncio.to_thread(ladder.unchecked_addresses, whole, release.scope):
                return None
        return whole
    return release.accepted_text() if release.said else None


class Release:
    """Between the model's words and everyone who reads or hears them."""

    def __init__(self, emit=None):
        self.emit = emit
        self.action_keys = None
        self.said = ''              # every unit released so far, in order, exactly as shown
        self.own_at = None          # where Kalmex's own lines (note) start in `said`; before it, the model's words
        self.buffer = ''            # written, not yet a complete unit
        self.queue: list[str] = []  # complete units, in order, not yet read
        self.count = 0              # units released
        self.units: list[str] = []  # every unit released, in order, as shown (the origins record reads them)
        self.notes: list[dict] = []       # what was found in the units, for the answer's record ({kind, code})
        self.cited: list[int] = []        # which of `units` are the line of a record of an act (code's own words)
        self.missing: list[tuple] = []    # the figures nothing gave: (code, as the model wrote it) each
        self.general_names = []
        self.figure_ids = {}
        self.read_number = None
        self.general = False        # it states a figure that is not from the records
        self.unchecked: list[str] = []    # why a unit's read did not finish here (codes)
        self.dropped_leads = 0      # lines that opened a list whose every item was left out
        self.check = None           # the reply's truth/ladder.py Check (what could not be checked)
        self.scope = None           # what it was checked against
        self.beside = ''            # released words shown with this text (a form's labels): their addresses are named too
        self._unseen = ''           # released after a missing figure: the reader waits for `show`
        self._shown = False         # `show` was called: nothing waits any more
        self._read = None
        self._cutter = None
        self._order = None          # when a unit that opens a list is released
        self._pump: asyncio.Future | None = None
        self._closed = False

    def bind(self, read, *, lang: str = 'en', cutter=None, layout: bool = True) -> None:
        """`read(unit, before, written)`: the one reading of a unit (truth/ladder.py `read_unit` on the reply's scope).
        `cutter(buffer, final=False)`: the cut (default the truth splitter of `lang`; the conversation role hands its
        own, services.agent.fields.sentence_cut, the one both run scripts read)."""
        from services.agent.evidence import ladder, sentences
        self._read = read
        self._cutter = cutter or (lambda buffer, final=False: sentences.cut(buffer, lang, final=final))
        self._order = ladder.Order() if layout else None

    # ------------------------------------------------------------ what was written

    async def piece(self, text: str | ModelText) -> None:
        if not text:
            return
        self.buffer += open_text(text)
        self._cut()

    def _cut(self, final: bool = False) -> None:
        while True:
            cut = self._cutter(self.buffer, final=True) if final else self._cutter(self.buffer)
            if cut is None:
                break
            self.queue.append(self.buffer[:cut])
            self.buffer = self.buffer[cut:]
        if final and self.buffer.strip():
            text = self.buffer.rstrip()
            self.queue.append(text)
            self.buffer = self.buffer[len(text):]
        self._kick()

    async def pause(self) -> None:
        """A stretch of words is complete (a round's text, the opening line): its last unit does not wait for the
        next words to know it has ended."""
        self._cut(final=True)

    async def close(self) -> None:
        """The writing ended: the last unit is read and released."""
        await self.pause()
        self.buffer = ''
        await self.settle()
        for text in self._order.rest() if self._order is not None else ():
            await self._say(text)
        self._closed = True

    def whole_text(self) -> ReleasedText | None:
        """A stored field can use the released value only if every unit stood, with every figure, and was checked."""
        broken = (self.missing or self.unchecked or self.end_units()
                  or getattr(self.check, 'codes', None))
        return ReleasedText(self.said) if self._closed and not broken else None

    def accepted_text(self) -> ReleasedText:
        """The text actually released, including any code-written notices. It carries `own_from`, where Kalmex's own
        lines start (None: the model's words only), so the history can give the model its own words alone (S18 -
        FIX-ANSWER-RULE-CONFIRM)."""
        out = ReleasedText(self.said)
        out.own_from = self.own_at
        return out

    async def settle(self) -> None:
        """Wait until every complete unit is released. A failure while releasing is the turn's failure."""
        while self._pump is not None:
            pump = self._pump
            try:
                await pump
            finally:
                if self._pump is pump:
                    self._pump = None
            self._kick()

    def cancel(self) -> None:
        pump, self._pump = self._pump, None
        if pump is None:
            return
        if not pump.done():
            pump.cancel()
        elif not pump.cancelled():
            pump.exception()            # read, so a failed release never logs as a lost task

    def _kick(self) -> None:
        if self.queue and self._pump is None:
            self._pump = asyncio.ensure_future(self._run())

    async def _run(self) -> None:
        while self.queue:
            if self.action_keys is not None and '[[' in self.queue[0]:
                from services.brain.chat_actions import take
                self.queue[0] = take(self.queue[0], self.action_keys, self)
                if not self.queue[0].strip():
                    self.queue.pop(0)
                    continue
            unit = await self._judge(self.queue[0])
            raw = self.queue.pop(0)
            self.notes.extend(unit.notes)
            self.missing.extend(unit.missing)
            self.general |= unit.general
            if unit.text.strip():
                self.general_names.extend(unit.names)
                if unit.read_ids:
                    from services.agent.evidence.sentences import one_bullet
                    self.figure_ids[' '.join(one_bullet(unit.text).split())] = unit.read_ids
            if unit.missing and not unit.text.strip() and raw.strip():
                # left out whole for a figure no record holds (a table's row goes alone, the rows after it stand)
                if self._order is not None:
                    self._order.left_out(raw)
                continue
            for text in self._order.passed(unit.text) if self._order is not None else [unit.text]:
                await self._say(text)
            if unit.cited and self.units:
                self.cited.append(len(self.units) - 1)
        self._pump = None               # ended in order: the next unit starts a new run (a failure stays, for settle)

    async def _judge(self, unit: str):
        """The unit as read by `read`, in a worker thread within HARD_S. The read has its own boundary and budget
        (truth/ladder.py); this is the release's own: a unit whose read raised or overran goes on with its references
        written and its private numbers hidden (ladder.unread), never raw."""
        from services.agent.evidence import ladder, limits
        # context flows only through shown text: what was released and what waits to be shown with this unit
        seen = self.said + (self._order.pending() if self._order is not None else '')
        try:
            return await asyncio.wait_for(asyncio.to_thread(self._read, unit, self.said, seen), limits.HARD_S)
        except Exception as exc:  # noqa: BLE001 - asyncio.TimeoutError included: the reply goes on
            code = 'over_budget' if isinstance(exc, asyncio.TimeoutError) else 'check_failed'
            if code not in self.unchecked:
                self.unchecked.append(code)
            return ladder.unread(unit, self.scope)

    async def _say(self, text: str) -> None:
        text = text if self.said else text.lstrip()
        if not text:
            return
        self.count += 1
        self.units.append(text)
        await self._add(text)

    async def _add(self, text: str) -> None:
        self.said += text
        if self.missing and not self._shown:
            self._unseen += text
        elif self.emit is not None:
            await self.emit(ReleasedText(text))

    async def show(self) -> None:
        """The text stands as it is (the retry was used): the reader gets what came from the first missing figure on."""
        await self.settle()
        text, self._unseen, self._shown = self._unseen, '', True
        if text and self.emit is not None:
            await self.emit(ReleasedText(text))

    async def note(self, line: str) -> None:
        """One line of Kalmex's own after the last unit (a question to confirm a change, the line for an answer
        outside the person's rule, the line under a general figure). It is part of what is shown, spoken and saved;
        it is no sentence of the model's."""
        await self.settle()
        self.end_units()
        text = line.strip()
        if not text:
            return
        if self.own_at is None:
            self.own_at = len(self.said)
        await self._add(('\n\n' + text) if self.said else text)

    def lead(self, line: str) -> int:
        """One line of Kalmex's own BEFORE what the model's words left standing (the line that says what could not be
        verified when the sentences that held the answer's figures were left out). Only while nothing has reached the
        reader yet (all of `said` still waits for `show`): the line then reaches the reader first. Returns the line's
        length (its own span is [0, length]), 0 when words were already shown (the caller then adds the line after)."""
        line = line.strip()
        if not line or self._shown or len(self.said) != len(self._unseen):
            return 0
        head = line + '\n\n'
        self.said, self._unseen = head + self.said, head + self._unseen
        self.units.insert(0, line)
        if self.own_at is not None:
            self.own_at += len(head)
        return len(line)

    def model_words(self) -> str:
        """The released units that stand, in the model's own words: without the lines code wrote for the records it cited,
        and without what an answer rule cut."""
        return ''.join(u for i, u in enumerate(self.units) if i not in self.cited and u.strip() in self.said)

    def end_units(self) -> int:
        """After the last unit: a line that opened a list and still waits is dropped (nothing it opened was
        released). Returns how many such lines were dropped in the whole reply."""
        if self._order is not None:
            self.dropped_leads = self._order.end()
        return self.dropped_leads


__all__ = ['Release', 'release_field']


def _warm() -> None:
    """The reader's tables (the value grammar with every generated currency form, the money grammar, the zone tables)
    are built in a background thread when the release is first imported, so the first reply of a process does not
    build them inside its unit budget or before its done (FIGURES-F1: the money stage reads every unit)."""
    from services.agent.evidence import values
    values.warm()


_warm()
