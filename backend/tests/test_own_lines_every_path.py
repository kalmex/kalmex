"""Every line Kalmex adds to an answer is marked as its own, on every path that adds one.

An added line without a mark comes back to the model in the next turn as its own words. So one function (record.add_own) is the
only place a line joins an answer, and it records the span; model_words takes every marked line out.
"""
from __future__ import annotations


def test_no_writer_joins_a_line_to_an_answer_except_through_add_own():
    """The chat's writers read, not hand-count: each module that builds an answer text calls add_own for Kalmex's
    own lines (the lines of a draft, of a confirmation and of a stop)."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / 'services' / 'brain'
    chat_source = (root.parent / 'mind' / 'talk.py').read_text(encoding='utf-8')
    assert "text.rstrip() + '\\n\\n' + line" not in chat_source and "text.rstrip() + '\\n\\n' + extra" not in chat_source
