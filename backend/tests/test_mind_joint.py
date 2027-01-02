"""Where a cut answer goes on: nothing stands twice, and the screen shows what is stored (services/mind/joint.py)."""
import random

import pytest

from services.mind.joint import LONG, Joint, follows

ONE_LINE = 'Here it is:\n\n```json\n{"name": "Dana", "pho'
ROW = '| Name | Amount |\n|---|---|\n| Dana | 45 |\n| Noa Le'
CASES = [
    # (what stands, the next piece, what follows)
    ('the only line of a block again, the block opened again', ONE_LINE, '```json\n{"name": "Dana", "phone": 1}\n```', 'ne": 1}\n```'),
    ('the only line of a block goes on, the block opened again', ONE_LINE, '```json\nne": 1}\n```', 'ne": 1}\n```'),
    ('a clean joint in the only line of a block', ONE_LINE, 'ne": 1}\n```\nDone.', 'ne": 1}\n```\nDone.'),
    ('a block without a name opened again', '```\n{"name": "Da', '```\n{"name": "Dana"}\n', 'na"}\n'),
    ('the block opened again after a whole line, the indentation stays', '```py\nif a:\n', '```py\n    b()\n```', '    b()\n```'),
    ('the indentation stays without that too', '```py\nif a:\n', '    b()\n```', '    b()\n```'),
    ('an empty line before the block that is opened again', '```py\nif a:\n', '\n```py\n    b()\n', '    b()\n'),
    ('nothing but the block opened again', '```py\nif a:\n', '```py', ''),
    ('the end of the block is no beginning', '```js\nlet a = 1\n', '```\n\nThat is all of it.', '```\n\nThat is all of it.'),
    ('the end of the block right after its only line', '```js\nlet a = 1', '\n```\n\nThat is all.', '\n```\n\nThat is all.'),
    ('a block that stands in a longer one', '````\n# Use\n', '```sh\nrun\n```\n````', '```sh\nrun\n```\n````'),
    ('a block of another name that stands in one', '```markdown\n# Use\n', '```sh\nrun\n', '```sh\nrun\n'),
    ('a line of code that begins like a block', '```js\nlet a = [\n', '`${b}`,\n', '`${b}`,\n'),
    ('a new block where none is open', '```js\nlet a = 1\n```\nAnd now:\n', '```js\nlet b = 2\n```', '```js\nlet b = 2\n```'),
    ('cut in the name of a block', 'So:\n```py', '```python\na = 1\n', 'thon\na = 1\n'),
    ('cut before the name of a block', 'So:\n```', '```python\na = 1\n', 'python\na = 1\n'),
    ('a row of a table again', ROW, '| Noa Levi | 80 |\n', 'vi | 80 |\n'),
    ('the next row', '| Name |\n|---|\n| Dana |', '\n| Dan |\n', '\n| Dan |\n'),
    ('a point of a list again', '- Order the tiles\n- Call the pl', '- Call the plumber\n- Pay', 'umber\n- Pay'),
    ('a space at the end, the line again', 'First.\nThe shop opens ', 'The shop opens at eight.', 'at eight.'),
    ('in the middle of a Hebrew word', '\u05e9\u05dc\u05d5\u05dd \u05dc\u05db\u05d5', '\u05dc\u05dd, \u05de\u05d4 \u05e0\u05e9\u05de\u05e2?', '\u05dc\u05dd, \u05de\u05d4 \u05e0\u05e9\u05de\u05e2?'),
    ('too short to be told from an accident', 'So\nha', 'ha, that is funny', 'ha, that is funny'),
    ('a space the words need', 'The shop opens', ' at eight.', ' at eight.'),
    ('code in a line, no block', '```js\nlet a = ', '`x` + 1', '`x` + 1'),
    ('nothing but the line again', 'First.\nThe shop opens', 'The shop opens', ''),
    ('no answer before it', '', '```js\nlet a = 1', '```js\nlet a = 1'),
]
CUT = [
    # (what stands, a piece that its length limit cut, what of it stays)
    ('a line of code is given up', '', 'So:\n```py\nif a:\n    print("1. Add', 'So:\n```py\nif a:\n'),
    ('also when it looks whole', '', '```py\nif a:\n    print("1")', '```py\nif a:\n'),
    ('its indentation alone', '', '```py\nif a:\n            ', '```py\nif a:\n'),
    ('the end of the block comes again', '', '```py\na()\n```', '```py\na()\n'),
    ('behind what stood before', '```py\nif a:\n', '    b()\n    c(', '    b()\n'),
    ('the first line of a block too', '', 'So:\n```json\n{"name": "Da', 'So:\n```json\n'),
    ('the only line of a call stays, or it would begin for ever', '```py\nif a:\n', '    print("1. Add', '    print("1. Add'),
    ('nothing but an empty line before it', '```py\nif a:\n', '\n    print("1', '\n'),
    ('a line of code without an end stays', '', '```js\nlet a\n' + 'x' * (LONG + 1), '```js\nlet a\n' + 'x' * (LONG + 1)),
    ('no line outside a block', '', '```py\na()\n```\nThat is al', '```py\na()\n```\nThat is al'),
    ('no row of a table', '', ROW, ROW),
]


def in_pieces(before, piece, cut, sizes):
    """What the screen has of a piece that comes in parts of these sizes; nothing of it is taken back."""
    joint, shown, at = Joint(before), '', 0
    for size in sizes:
        shown, at = shown + joint(piece[at:at + size]), at + size
        assert follows(before, piece, cut).startswith(shown), 'nothing is shown and taken back'
    return shown + joint.end(cut)


@pytest.mark.parametrize('cut, what, before, piece, stays', [(False, *c) for c in CASES] + [(True, *c) for c in CUT], ids=lambda x: x if isinstance(x, str) and len(x) > 24 and '\n' not in x else '')
def test_nothing_stands_twice_and_the_screen_shows_what_is_stored_however_the_words_come(cut, what, before, piece, stays):
    assert follows(before, piece, cut) == stays
    some = random.Random(what)
    for sizes in ([1] * len(piece), [2] * len(piece), [len(piece)], [some.randint(1, 9) for _ in piece]):
        assert in_pieces(before, piece, cut, sizes) == stays


def test_the_screen_and_the_store_never_differ():
    some = random.Random(7)
    bits = ['```', '```py', '`', '~~~', '\n', ' ', '    ', 'a', 'abcd', 'abcde', '| ', '- ', 'x = 1', '\u05e9\u05dc\u05d5\u05dd', '|---|', '\n\n', '```\n', '```py\nif a:\n', 'x' * (LONG - 2)]
    for _ in range(6000):
        before = ''.join(some.choice(bits) for _ in range(some.randint(0, 6)))
        line = before.rpartition('\n')[2]
        piece = ''.join(some.choice([*bits, line, '```py\n' + line]) for _ in range(some.randint(1, 7)))
        cut = some.random() < 0.5
        assert in_pieces(before, piece, cut, [some.randint(1, 40) for _ in piece]) == follows(before, piece, cut), (before, piece, cut)


@pytest.mark.parametrize('before, piece', [
    ('Buy:\n- Milk', '\n- Milk chocolate\n- Bread'), ('First:\nStep 1', '\nStep 10 comes last'), ('| Item | Price |\n|---|---|\n| Milk | 2 |', '\n| Milk | 2 | fresh |'),
    ('We open at nine.', '\n\nWe open at nine. On Fridays at ten.'), ('| Milk | 2 |', ' \n| Milk | 2 |\n| Bread | 3 |'), ('1. Milk', '\r\n1. Milk again')])
def test_a_piece_that_begins_on_a_new_line_takes_nothing_of_the_line_before(before, piece):
    """The line break says that the line was whole: what comes is the next one, however alike the two are."""
    assert follows(before, piece) == piece
    for size in (1, 3, 7):
        joint = Joint(before)
        shown = ''.join(joint(piece[n:n + size]) for n in range(0, len(piece), size))
        assert shown + joint.end() == piece, size
