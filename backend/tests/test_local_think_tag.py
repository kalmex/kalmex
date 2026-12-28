"""A local model's thinking never stands in an answer, also when only its end is marked (owner's test, 27 Dec 2026)."""
import pytest

from services.ai.local_adapter import _Think


def whole(text, step):
    think, kept = _Think(), []
    for at in range(0, len(text), step):
        said = think.feed(text[at:at + step])
        if think.forgotten():
            kept.clear()
        kept.append(said)
    return ''.join(kept) + think.end()


@pytest.mark.parametrize('step', [1, 2, 3, 5, 99])
@pytest.mark.parametrize('text,said', [
    ("Settings closed. What's next?\n</think>\n\nWindow closed.", '\n\nWindow closed.'), ('a <think>b</think>c', 'a c'),
    ('one</think>two<think>three</think>four', 'twofour'), ('5 < 7 and <b>', '5 < 7 and <b>'), ('ends in </thi', 'ends in </thi'), ('', '')])
def test_only_the_answer_is_left(text, said, step):
    assert whole(text, step) == said
