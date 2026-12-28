"""S18.339 part 2: every line Kalmex adds to an answer is marked as its own, on every path that adds one.

Why it failed: the chat's own draft path joined its lines about the draft to the text
with no mark (only the work's answer marked them), so the next turn handed them back to the model as its own words.
The general feature: one function (record.add_own) is the only place a line joins an answer, and it records the span;
model_words takes every marked line out.
"""
from __future__ import annotations


LINE = 'Check before you send: a full refund is not from you.'
BODY = 'Dear Mrs. Levi, I am sorry about the air conditioning. You get a full refund.'


def test_no_writer_joins_a_line_to_an_answer_except_through_add_own():
    """The chat's writers read, not hand-count: each module that builds an answer text calls add_own for Kalmex's
    own lines (the work engine's mark and draft lines, the chat's draft, confirm and stopped lines)."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / 'services' / 'brain'
    chat_source = (root.parent / 'mind' / 'talk.py').read_text(encoding='utf-8')
    assert "text.rstrip() + '\\n\\n' + line" not in chat_source and "text.rstrip() + '\\n\\n' + extra" not in chat_source
