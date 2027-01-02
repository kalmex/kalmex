"""How Kalmex thinks: one loop for everything a person types.

    talk.py     one message: begin, the loop, the one answer, its cost
    loop.py     think and act: the AI, its tools, up to 12 rounds; streams what the AI wrote as it wrote it
    context.py  what the AI reads: the instruction, the business, the saved facts, the chat with its tool results
    tools.py    the tools; actions.py: everything that changes, sends or deletes, each on its own card, once
    joint.py    where an answer goes on that its length limit cut: what stands there already is not written twice
    facts.py    saved facts; money.py: each paid call held and settled; jobs.py: the loop in the background
    refused.py, task_fields.py    where a part added to Kalmex says why it refused a call, and hangs a field on a task
"""
import json
from pathlib import Path

WORDS = json.loads(Path(__file__).with_name('words.json').read_text(encoding='utf-8'))


def words(key: str, **values) -> str:
    """A sentence Kalmex itself says (never the AI's), by its key in words.json."""
    return WORDS[key].format(**values) if values else WORDS[key]
