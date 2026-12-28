"""Safe, inspectable failures without logging owner text or provider secrets."""
import re
from datetime import datetime, timezone


class InvalidConversationDecision(ValueError):
    def __init__(self, metrics):
        super().__init__('The AI reply did not contain a valid conversation decision')
        self.metrics = metrics


class SpokenReplyMismatch(ValueError):
    pass


class ProviderReplyFailure(RuntimeError):
    """Only application-owned codes and numeric usage, never provider text."""
    def __init__(self, code, *, output_tokens=None, retry_after=None, provider='', resume_at=None):
        self.code = code
        self.output_tokens = output_tokens if type(output_tokens) is int else None
        # provider_paused (owner feedback item 48): seconds until the provider takes requests again, if it said
        self.retry_after = float(retry_after) if isinstance(retry_after, (int, float)) and retry_after >= 0 else None
        # ... or the moment it said it takes them again ("regain access on 2026-11-01 at 00:00 UTC"), ISO in UTC
        self.resume_at = resume_at.astimezone(timezone.utc).isoformat() if isinstance(resume_at, datetime) else None
        self.provider = provider if provider in ('anthropic', 'openai', 'google') else ''
        super().__init__(code)


class ModelNotAllowed(RuntimeError):
    code = 'model_not_allowed'

    def __init__(self):
        super().__init__(self.code)


class BrainUnavailable(RuntimeError):
    """Historical failure code for a conversation whose model could not be chosen."""
    code = 'brain_unavailable'

    def __init__(self):
        super().__init__(self.code)


class TurnBudgetReached(RuntimeError):
    """One turn reached its spending or call limit: nothing more was sent to a provider."""
    code = 'turn_budget_reached'

    def __init__(self):
        super().__init__(self.code)


# The chat offers no thinking-level control today (the HUD's modes menu and AI models show levels, never set them
# per message): "Try a lower thinking level" is said only when one exists.
THINKING_CONTROL = False


# A refusal for now, by the provider's own error type or words (never logged): a rate limit, no credits, or a
# spending limit, such as Anthropic's 400 "You have reached your specified API usage limits. You will regain
# access on 2026-11-01 at 00:00 UTC."
PAUSE_WORDS = ('insufficient_quota', 'quota', 'billing', 'credit balance', 'credit_balance', 'spend', 'limit_reached',
               'usage limit', 'usage_limit', 'regain access', 'resource_exhausted', 'rate_limit')


def is_paused(status: int, kind: str = '', text: str = '') -> bool:
    """The provider refuses to take requests for now: a rate or spending limit (429, 402, or its own type or
    words for one on another 4xx), not a broken request."""
    low = f'{kind} {text}'.lower()
    return status in (402, 429) or (400 <= (status or 0) < 500 and status not in (401, 404, 413)
                                    and any(w in low for w in PAUSE_WORDS))


_REGAIN = re.compile(r'regain access (?:on|at|after) (\d{4}-\d{2}-\d{2})(?:(?:\s+at\s+|T)(\d{1,2}:\d{2}))?', re.I)


def resume_at_of(text: str) -> datetime | None:
    """The moment a provider's own words say it takes requests again, in UTC, else None."""
    m = _REGAIN.search(text or '')
    if not m:
        return None
    try:
        return datetime.fromisoformat(f'{m.group(1)}T{(m.group(2) or "00:00").zfill(5)}:00+00:00')
    except ValueError:
        return None


def pause_of(status: int, kind: str = '', text: str = '', headers=None, provider: str = ''):
    """The ProviderReplyFailure('provider_paused') a provider's error answer stands for, else None. The
    provider adapters classify their refusals with this: the status, the provider's error type and its words."""
    if not is_paused(status, kind, text):
        return None
    return ProviderReplyFailure('provider_paused', retry_after=retry_after_of(headers or {}), provider=provider,
                                resume_at=resume_at_of(text))


def retry_after_of(headers) -> float | None:
    """Seconds until the provider takes requests again, from its own headers (Retry-After, Anthropic's reset
    times), else None."""
    try:
        raw = headers.get('retry-after')
        if raw is not None:
            return max(0.0, float(raw))
    except (TypeError, ValueError):
        pass
    from datetime import datetime, timezone
    for name in ('anthropic-ratelimit-requests-reset', 'anthropic-ratelimit-tokens-reset',
                 'anthropic-ratelimit-input-tokens-reset', 'anthropic-ratelimit-output-tokens-reset'):
        raw = headers.get(name)
        if raw:
            try:
                at = datetime.fromisoformat(str(raw).replace('Z', '+00:00'))
                return max(0.0, (at - datetime.now(timezone.utc)).total_seconds())
            except ValueError:
                continue
    return None


def failure_details(exc):
    from services.security_errors import UsageUnavailable
    from services.usage.ledger import BusinessCapReached, SpendingCapReached
    if isinstance(exc, (SpendingCapReached, BusinessCapReached)):
        return {'failure_code': 'spending_cap'}
    try:
        from services.ai.router import RouterError
    except Exception:  # noqa: BLE001
        RouterError = ()  # noqa: N806
    if RouterError and isinstance(exc, RouterError):
        # feature 4.1: the model router refused before anything was sent (no key, a retired model ...)
        return {'failure_code': 'model_unavailable', 'router_code': exc.code, 'router_message': exc.message[:300]}
    if isinstance(exc, ProviderReplyFailure):
        out = {'failure_code': exc.code, 'output_tokens': exc.output_tokens}
        if exc.code == 'provider_paused':
            out.update(retry_after=exc.retry_after, provider=exc.provider, resume_at=exc.resume_at)
        return out
    paused = typed_pause(exc)
    if paused is not None:
        return failure_details(paused)
    if isinstance(exc, ModelNotAllowed):
        return {'failure_code': exc.code}
    if isinstance(exc, (BrainUnavailable, UsageUnavailable)):
        return {'failure_code': BrainUnavailable.code}
    if isinstance(exc, TurnBudgetReached):
        return {'failure_code': TurnBudgetReached.code}
    if isinstance(exc, TimeoutError):
        return {'failure_code': 'reply_timeout'}
    if getattr(exc, 'message', None) == 'The previous reply is still working':
        return {'failure_code': 'reply_in_progress'}
    return {'failure_code': 'reply_failed', 'error_type': type(exc).__name__}


def typed_pause(exc):
    """A named adapter error (services/ai/errors.py) for a rate or spending limit, as a provider pause."""
    from services.ai.errors import ProviderError
    if not isinstance(exc, ProviderError) or exc.kind not in ('quota_exceeded', 'rate_limit'):
        return None
    return ProviderReplyFailure('provider_paused', retry_after=exc.retry_after, provider=exc.provider,
                                resume_at=resume_at_of(exc.provider_message or ''))


MONTHS = ('January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October',
          'November', 'December')


def paused_message(retry_after: float | None, resume_at: str | None = None) -> str:
    """One plain sentence: the AI provider paused requests, and when it comes back. The screens say the same
    in the person's language and zone from failure_code, resume_at and retry_after."""
    if resume_at:
        at = datetime.fromisoformat(resume_at).astimezone(timezone.utc)
        return (f'The AI provider has paused requests because its spending limit was reached; Kalmex can answer '
                f'again on {at.day} {MONTHS[at.month - 1]} at {at:%H:%M} UTC.')
    if retry_after is None:
        return ('The AI provider has paused requests for this business, for example because its spending limit was '
                'reached; Kalmex can answer again once the limit resets or another provider\'s key is added in Settings.')
    minutes = max(1, round(retry_after / 60))
    when = 'in about a minute' if minutes == 1 else (f'in about {minutes} minutes' if minutes < 90
                                                     else f'in about {round(minutes / 60)} hours')
    return f'The AI provider has paused requests for a while; Kalmex can answer again {when}.'


def failure_message(exc):
    details = failure_details(exc)
    code = details['failure_code']
    if code == 'model_unavailable':
        return details.get('router_message') or f'{exc.message} Kalmex did not answer with another model instead.'
    if code == ModelNotAllowed.code:
        return code
    if code == 'spending_cap':
        from services.security_errors import SPENDING_CAP_MESSAGE
        return SPENDING_CAP_MESSAGE
    if code == 'provider_paused':
        return paused_message(details.get('retry_after'), details.get('resume_at'))
    lower = ' Try a lower thinking level' if THINKING_CONTROL else ''
    return {
        'reply_in_progress': 'Kalmex is still answering your previous message. Wait for it to finish before sending another.',
        'reply_timeout': 'This reply took too long and was stopped. Your saved work is kept.'
                         + (f'{lower} or a narrower question.' if lower else ' Try a narrower question.'),
        'output_limit': 'The model used its reply allowance before finishing. No unfinished answer was accepted.'
                        + (f'{lower}.' if lower else ''),
        'provider_refusal': 'The model declined this request. Try rephrasing it.',
        'provider_interrupted': 'The model connection stopped before the reply finished. Check the conversation before retrying.',
        'brain_unavailable': 'Kalmex could not finish this reply. Try again in a moment.',
        'turn_budget_reached': 'This request reached the spending limit of one reply and was stopped. Try a narrower question.',
        'reply_check_failed': 'This reply did not pass the checks, so it is not shown and nothing waits for approval. '
                              'Try again, or ask in other words.',
    }.get(code, 'This reply did not finish. Earlier work is saved. Check the conversation before retrying.')
