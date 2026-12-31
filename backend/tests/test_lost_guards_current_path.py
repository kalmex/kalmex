"""Six guards, each proven on
the chat and work path of today. Every test here was checked by planting the mistake once."""
from pathlib import Path
from types import SimpleNamespace

from services.brain import work_tools

SERVICES = Path(__file__).resolve().parents[1] / 'services'


def test_br_p17_tools_run_on_the_one_language_the_business_reads_never_one_guessed_from_the_message():
    """The old turn passed language_of(message) to its tools. Core 0 has one source (the business's language); the
    text-sniffing helper has no caller on the chat or work path."""
    callers = [str(p.relative_to(SERVICES)) for p in SERVICES.rglob('*.py')
               if 'language_of(' in p.read_text(encoding='utf-8') and p.name != 'prompt.py']
    assert callers == [], callers
