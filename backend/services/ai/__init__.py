"""AI provider adapters: one interface for Anthropic, OpenAI and Google models.

    from services import ai
    request = ai.Request(model='claude-haiku-5-5', system='Be brief.', messages=[ai.Message.user('Hello')])
    answer = await ai.complete(request)                 # one finished Response
    async for event in ai.stream(request): ...          # text / tool_call events, then done

Shapes: services/ai/types.py. Errors: services/ai/errors.py (each failure has its own class; only
ServerError, ProviderTimeoutError and RateLimitError are retried). Model ids, limits and prices:
services/ai/models.json. Design notes and open points: docs/AI-PROVIDERS.md.
"""
from services.ai import errors
from services.ai.catalog import cost, launch_proposal, model_info
from services.ai.client import adapter_for, background_http, complete, prepare, stream, stream_events
from services.ai.errors import (AuthenticationError, BadRequestError, InputTooLongError, InvalidResponseError,
                                ModelNotFoundError, NetworkError, NotConfiguredError, PermissionDeniedError,
                                ProviderError, ProviderTimeoutError, QuotaExceededError, RateLimitError,
                                RefusalError, ServerError, StreamInterruptedError, UnsupportedFeatureError)
from services.ai.retry import NO_RETRIES, RetryPolicy
from services.ai.types import (Image, JsonOutput, Message, Native, Request, Response, StreamEvent, Text, Tool,
                               ToolCall, ToolResult, Usage)

__all__ = [
    'errors', 'cost', 'launch_proposal', 'model_info', 'adapter_for', 'background_http', 'complete', 'prepare', 'stream',
    'stream_events', 'AuthenticationError', 'BadRequestError', 'InputTooLongError', 'InvalidResponseError',
    'ModelNotFoundError', 'NetworkError', 'NotConfiguredError', 'PermissionDeniedError', 'ProviderError',
    'ProviderTimeoutError', 'QuotaExceededError', 'RateLimitError', 'RefusalError', 'ServerError',
    'StreamInterruptedError', 'UnsupportedFeatureError', 'NO_RETRIES', 'RetryPolicy', 'Image', 'JsonOutput',
    'Message', 'Native', 'Request', 'Response', 'StreamEvent', 'Text', 'Tool', 'ToolCall', 'ToolResult', 'Usage',
]
