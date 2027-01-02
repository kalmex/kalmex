"""Where an answer that its length limit cut goes on: nothing stands twice, and the screen shows what is stored.

In prose, a table and a list the next words go on in the middle of a line, and a model may write that line again from its start: the repeat goes, by the
words alone. Words that begin on a new line say that the one before was whole, and nothing of them is a repeat. In a block of code the words can not tell whether they are the rest of a line or the next one, and there it decides whether the
code runs. So a line of code that was cut is given up whole, the model goes on behind the last whole one, and a line of code comes to the
screen when it is whole: nothing is taken back there."""
from __future__ import annotations

import re

LEAST = 4                   # letters of an unfinished line that, when they come again, are that line and no accident
LONG = 1000                 # letters of a line of code that stays although it was cut: given up, code without line breaks would begin again each time
_FENCE = re.compile(r'[ \t]*(`{3,}|~{3,})[ \t]*([^`\n]*)')


def _after(block: tuple | None, line: str) -> tuple | None:
    """The block of code that is open after this line, as (its mark, its name)."""
    if not (fence := _FENCE.fullmatch(line)):
        return block
    mark, name = fence[1], fence[2].strip().lower()
    if block is None:
        return mark, name
    return None if mark.startswith(block[0]) and not name else block


def _open(lines: str) -> tuple | None:
    block = None
    for line in lines.split('\n'):
        block = _after(block, line)
    return block


def _begins(before: str, piece: str, whole: bool = True) -> str | None:
    """What of `piece` follows `before`. `whole`: it is all there; else None as long as its first letters leave it open."""
    rest = piece.lstrip()
    if not before or not rest:
        return piece if whole or not before else None
    lines, _, line = before.rpartition('\n')
    block, unfinished = _open(lines), line.strip()
    if block and rest[0] in '`~':
        first, ended, after = rest.partition('\n')
        again = _after(None, first)
        if not ended and not whole and (again or len(first) < 3):
            return None
        if again and again[0] == block[0] and (again[1] == block[1] or not again[1] or not block[1]):
            follows = _begins(before, after, whole)
            # a block that is named is opened once more; one without a name is closed here, unless the unfinished line comes again in it
            return follows if again[1] or follows is None or follows != after else piece
    if '\n' in piece[:len(piece) - len(rest)] or len(unfinished) < LEAST and (block or not _FENCE.fullmatch(unfinished)):
        return piece
    if not whole and unfinished.startswith(rest.rstrip()):
        return None
    if not rest.startswith(unfinished):
        return piece
    rest = rest[len(unfinished):]
    return rest.lstrip(' ') if before[-1].isspace() else rest


class Joint:
    """The words of one call on their way to the screen, behind what stands there."""

    def __init__(self, before: str):
        self.before, self.held = before, ''         # until it is known how they begin
        lines, _, self.line = before.rpartition('\n')
        self.block = _open(lines)
        self.wait, self.own = '', False             # what waits of the last line; whether this call began that line

    def __call__(self, piece: str) -> str:
        """What may be shown of them now."""
        if self.before:
            self.held += piece
            if (piece := _begins(self.before, self.held, whole=False)) is None:
                return ''
            self.before = ''
        return self._show(piece)

    def end(self, cut: bool = False) -> str:
        """What still waited, once nothing more comes. `cut`: the answer goes on with another call."""
        out = self._show(_begins(self.before, self.held)) if self.before else ''
        self.before = ''
        if not cut:
            out, self.wait = out + self.wait, ''
        return out

    def _show(self, text: str) -> str:
        text = self.wait + text
        at = text.rfind('\n') + 1
        if at:
            for line in (self.line + text[:at - 1]).split('\n'):
                self.block = _after(self.block, line)
            self.line, self.own = '', True
        # it waits when it can be given up: begun in this call, or it would begin for ever
        if self.own and self.block and len(self.line) + len(text) - at <= LONG:
            self.wait = text[at:]
            return text[:at]
        self.wait, self.line = '', self.line + text[at:]
        return text


CIRCLE, PART = 3000, 200    # letters that stand there already, part by part, and are no accident any more


def circles(before: str, piece: str) -> bool | None:
    """Whether an answer that goes on only says again what stands there: the model goes round in a circle. None: too short to tell."""
    words = ' '.join(piece.split())
    if len(words) < CIRCLE:
        return None
    before = ' '.join(before.split())
    return all(words[n:n + PART] in before for n in range(PART, len(words) - PART + 1, PART))     # its first words can end the line that was cut


def follows(before: str, piece: str, cut: bool = False) -> str:
    """What of a whole call's words is stored behind `before`. `cut`: its length limit ended it, and another call goes on."""
    joint = Joint(before)
    return joint(piece) + joint.end(cut)
