"""The six plant checks of the old chat removal, each proven again on
the current chat and work path. Every test here was checked by planting the mistake once (see the LOST-GUARDS file)."""
from pathlib import Path
from types import SimpleNamespace

from services import conversation_errors
from services.brain import work_tools

SERVICES = Path(__file__).resolve().parents[1] / 'services'


def test_at_4_a_providers_refusal_reaches_the_person_in_kalmexs_words_not_the_programs_error():
    from services.ai.errors import ProviderError
    raw = 'anthropic.BadRequestError: Error code: 400 {"type": "invalid_request_error", "request_id": "req_1"}'

    class Quota(ProviderError):
        kind = 'quota_exceeded'
    shown = conversation_errors.failure_message(Quota(raw, provider='anthropic', provider_message=raw))
    assert shown.startswith('The AI provider has paused requests'), shown
    other = conversation_errors.failure_message(RuntimeError(raw))
    for message in (shown, other):
        assert 'BadRequestError' not in message and 'request_id' not in message and 'Error code' not in message


def test_br_p17_tools_run_on_the_one_language_the_business_reads_never_one_guessed_from_the_message():
    """The old turn passed language_of(message) to its tools. Core 0 has one source (the business's language); the
    text-sniffing helper has no caller on the chat or work path."""
    callers = [str(p.relative_to(SERVICES)) for p in SERVICES.rglob('*.py')
               if 'language_of(' in p.read_text(encoding='utf-8') and p.name != 'prompt.py']
    assert callers == [], callers
