"""Named errors for every way a model call can fail.

Each error says which provider and model failed, the HTTP status when there was one, the provider's own
error code (a short fixed word such as rate_limit_error), whether the adapter retried it and how many
attempts were made. Provider error text is kept only as a short, redacted `provider_message` attribute:
it is never part of str(error) and never logged, because it can echo request content.

Only three kinds are retried by the adapter: ServerError, ProviderTimeoutError and RateLimitError.
"""
from __future__ import annotations

from services.ai.sealed import ModelText


class ProviderError(RuntimeError):
    """Base class. RuntimeError keeps older `except RuntimeError` handlers working."""

    kind = 'provider_error'
    retryable = False

    def __init__(self, message: str = '', *, provider: str = '', model: str = '', status: int | None = None,
                 code: str = '', request_id: str = '', retry_after: float | None = None,
                 provider_message: str = '', partial_text: str | ModelText = '', attempts: int = 1):
        self.message = message or self.kind.replace('_', ' ')
        self.provider = provider
        self.model = model
        self.status = status
        self.code = code
        self.request_id = request_id
        self.retry_after = retry_after
        self.provider_message = provider_message
        self.partial_text = partial_text
        self.attempts = attempts
        super().__init__(self.message)

    @property
    def partial_text(self) -> ModelText:
        return self._partial_text

    @partial_text.setter
    def partial_text(self, text: str | ModelText) -> None:
        self._partial_text = ModelText(text)

    def __str__(self) -> str:
        where = ' '.join(p for p in (self.provider, self.model) if p)
        detail = ', '.join(p for p in (f'HTTP {self.status}' if self.status else '', self.code) if p)
        tries = f'; {self.attempts} attempts' if self.attempts > 1 else ''
        return f'{where + ": " if where else ""}{self.kind}{" (" + detail + ")" if detail else ""}: {self.message}{tries}'

    def __repr__(self) -> str:
        return f'{type(self).__name__}({str(self)!r})'

    def safe_dict(self) -> dict:
        """Fields that are safe to store in history or logs (no provider text, no prompt, no key)."""
        return {'kind': self.kind, 'provider': self.provider, 'model': self.model, 'status': self.status,
                'code': self.code, 'request_id': self.request_id, 'retryable': self.retryable,
                'attempts': self.attempts, 'retry_after': self.retry_after}


class NotConfiguredError(ProviderError):
    """No key for this provider, or the model is unknown to the catalog and no provider was named."""
    kind = 'not_configured'


class AuthenticationError(ProviderError):
    """The key was rejected (wrong, revoked or malformed). Never retried."""
    kind = 'authentication'


class PermissionDeniedError(ProviderError):
    """The key is valid but not allowed to do this (region, organisation or model access)."""
    kind = 'permission_denied'


class ModelNotFoundError(ProviderError):
    kind = 'model_not_found'


class BadRequestError(ProviderError):
    """The provider rejected the request as invalid. Fix the request; retrying cannot help."""
    kind = 'bad_request'


class UnsupportedFeatureError(BadRequestError):
    """Rejected locally before any network call: this model does not offer the requested feature."""
    kind = 'unsupported'


class InputTooLongError(BadRequestError):
    """The prompt does not fit the model's context window (or the request body is too large)."""
    kind = 'input_too_long'


class QuotaExceededError(ProviderError):
    """Out of credits or over a hard spending quota. Not a short rate limit: retrying cannot help."""
    kind = 'quota_exceeded'


class RateLimitError(ProviderError):
    kind = 'rate_limit'
    retryable = True


class ServerError(ProviderError):
    """The provider failed or is overloaded (HTTP 5xx, 529, or an overload event inside a stream)."""
    kind = 'server_error'
    retryable = True


class ProviderTimeoutError(ProviderError, TimeoutError):
    """No complete answer in time. Also a TimeoutError, so existing timeout handling applies."""
    kind = 'timeout'
    retryable = True


class NetworkError(ProviderError):
    """The connection failed (DNS, refused, reset) before an answer started."""
    kind = 'network'


class RefusalError(ProviderError):
    """The model or the provider's safety system declined. `category` names the reason when given."""
    kind = 'refusal'

    def __init__(self, message: str = '', *, category: str = '', usage=None, **kw):
        self.category = category
        self.usage = usage
        super().__init__(message, **kw)

    def safe_dict(self) -> dict:
        return {**super().safe_dict(), 'category': self.category}


class StreamInterruptedError(ProviderError):
    """A streamed answer stopped before the provider finished it.

    `partial_text` holds the text received so far and `partial_tool_calls` the tool calls that were
    complete. `cause` is the kind of failure that stopped it (network, timeout, server_error, ...).
    """
    kind = 'stream_interrupted'

    def __init__(self, message: str = '', *, cause: str = '', partial_tool_calls=(), **kw):
        self.cause = cause
        self.partial_tool_calls = tuple(partial_tool_calls)
        super().__init__(message, **kw)

    def safe_dict(self) -> dict:
        return {**super().safe_dict(), 'cause': self.cause, 'partial_chars': len(self.partial_text)}


class InvalidResponseError(ProviderError):
    """The provider answered, but not in a usable form (bad JSON, unparseable tool arguments, ...)."""
    kind = 'invalid_response'


ALL = (NotConfiguredError, AuthenticationError, PermissionDeniedError, ModelNotFoundError, BadRequestError,
       UnsupportedFeatureError, InputTooLongError, QuotaExceededError, RateLimitError, ServerError,
       ProviderTimeoutError, NetworkError, RefusalError, StreamInterruptedError, InvalidResponseError)
