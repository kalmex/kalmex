"""The shared request and response shapes. Every provider adapter reads and returns exactly these.

A conversation is a list of Messages. Each Message holds Parts: Text, Image, ToolCall (from the model)
and ToolResult (from the application). An assistant Message returned by a provider also carries a
`native` copy of that provider's own content (thinking blocks, signatures, reasoning items); it is sent
back unchanged when the next request goes to the same provider and dropped for any other provider.

Prompt caching: mark the end of each stable part with Text(..., cache=True), or set Request.cache=True to
mark the end of the system instructions and let the provider cache the growing conversation as well.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field, replace
from typing import Any, Literal, Mapping, Sequence, Union

from services.ai.sealed import ModelText, ReleasedText, seal_tree

FINISH_REASONS = ('stop', 'length', 'tool_calls')
TOOL_CHOICES = ('auto', 'none', 'required')


@dataclass(frozen=True)
class Text:
    text: str | ModelText
    cache: bool = False  # True: everything up to and including this part is a stable, cacheable prefix
    context: bool = False  # Application context, distinct from the user message.


@dataclass(frozen=True)
class Image:
    data: str          # base64, no data: prefix
    media_type: str    # image/png, image/jpeg, image/webp or image/gif

    @classmethod
    def from_bytes(cls, raw: bytes, media_type: str) -> 'Image':
        return cls(base64.b64encode(raw).decode('ascii'), media_type)


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: Mapping[str, Any]      # sealed: every string leaf, to any depth, is ModelText (numbers stay numbers)

    def __post_init__(self):
        object.__setattr__(self, 'arguments', seal_tree(dict(self.arguments or {})))


@dataclass(frozen=True)
class ToolResult:
    call_id: str
    name: str          # the tool's name (Google needs it with the result)
    content: str
    is_error: bool = False


Part = Union[Text, Image, ToolCall, ToolResult]


@dataclass(frozen=True)
class Native:
    """A provider's own representation of one assistant turn, replayed verbatim to that provider."""
    provider: str
    model: str
    data: Any

    def __post_init__(self):
        object.__setattr__(self, 'data', seal_tree(self.data))


@dataclass(frozen=True)
class Message:
    role: Literal['user', 'assistant']
    parts: tuple
    native: Native | None = None

    def __post_init__(self):
        if self.role == 'assistant':
            parts = tuple(
                replace(part, text=ModelText(part.text))
                if isinstance(part, Text) and isinstance(part.text, str) and not isinstance(part.text, ReleasedText)
                else part for part in self.parts
            )
            object.__setattr__(self, 'parts', parts)

    @classmethod
    def user(cls, *parts: Part | str) -> 'Message':
        return cls('user', tuple(Text(p) if isinstance(p, str) else p for p in parts))

    @classmethod
    def assistant(cls, *parts: Part | str | ModelText) -> 'Message':
        return cls('assistant', tuple(Text(p) if isinstance(p, (str, ModelText)) else p for p in parts))

    @property
    def text(self) -> str | ModelText:
        pieces = [part.text for part in self.parts if isinstance(part, Text)]
        if any(isinstance(piece, ModelText) for piece in pieces):
            return ModelText.join(pieces)
        words = ''.join(pieces)
        return ReleasedText(words) if self.role == 'assistant' else words


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: Mapping[str, Any]    # JSON Schema of the arguments object
    strict: bool = False             # ask the provider to guarantee schema-valid arguments
    # stream the arguments as they are generated (Anthropic `eager_input_streaming`: no per-parameter buffering, so
    # the provider no longer validates them; the caller parses and validates). Sent only by the Anthropic adapter
    eager: bool = False


@dataclass(frozen=True)
class JsonOutput:
    schema: Mapping[str, Any]
    name: str = 'output'
    strict: bool = True


@dataclass(frozen=True)
class Request:
    model: str
    messages: Sequence[Message]
    system: str | Sequence[Text] = ''
    tools: Sequence[Tool] = ()
    tool_choice: str = 'auto'                 # auto, none, required, or a tool name
    json_output: JsonOutput | None = None
    max_output_tokens: int = 16000            # includes thinking on providers that count it as output
    effort: str | None = None                 # a level from the model's catalog entry, or None for its default
    cache: bool = False                       # cache the system instructions and the conversation so far
    cache_ttl: Literal['short', 'long'] = 'short'   # short: 5 min (Anthropic) / 30 min (OpenAI); long: 1 h / 12 h
    # the lifetime of the stable prefix alone (the tools and the system instructions); None: cache_ttl. 'long'
    # keeps the part that is the same for every turn warm for an hour while the growing conversation keeps the
    # short lifetime (the provider reads the longer lifetime first, as it requires)
    stable_cache_ttl: Literal['short', 'long'] | None = None
    user: str = ''                            # caller identity; only a one-way hash is sent
    provider: str = ''                        # optional; normally taken from the model catalog
    # seconds for one attempt, from request to last byte. None (the default): long enough for the whole
    # output limit at the model's slowest writing speed plus the thinking limit, never under 180 s
    # (catalog.attempt_seconds; session S10: Opus writes about 71 tokens a second, so 180 s cut long answers)
    timeout: float | None = None
    idle_timeout: float = 25.0                # seconds of silence tolerated while the answer is being written
    # silence tolerated before the answer starts and while the model thinks (session S10: bounded, so a model
    # that goes quiet is given up after this long instead of after the whole attempt; None: up to `timeout`)
    thinking_timeout: float | None = 120.0
    provider_options: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)  # {'anthropic': {...}} merged into that body
    # the thinking setting sent (Anthropic): None = the adapter's own default for the model (adaptive where the
    # catalog says so); a mapping = sent exactly as given ({'type': 'between_tools'}); the empty mapping = no thinking
    # field at all. The client refuses a type the model's catalog entry does not accept (catalog `thinking_types`)
    thinking: Mapping[str, Any] | None = None
    # the conversation role's wire: every content block is reported as it starts,
    # its tool input as it streams and its end, then the stop reason (StreamEvent block_start, tool_input, block_end,
    # stop); the provider's answer is never retried inside the client (each attempt is the caller's, with its own
    # call id); and a stop reason or tool input the caller judges itself (refusal, unparseable input) still ends in a
    # done event carrying the usage, so the call can be settled at its measured cost
    outcome_wire: bool = False


@dataclass(frozen=True)
class Usage:
    """Token numbers exactly as the provider reported them, in one vocabulary.

    input_tokens is the whole prompt, including tokens read from or written to the cache.
    output_tokens is the whole output, including reasoning. `raw` is the provider's own usage object.
    """
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cache_write_long_tokens: int = 0     # the part of cache_write_tokens written with the long lifetime
    reasoning_tokens: int = 0            # the part of output_tokens spent on reasoning, when reported
    raw: Mapping[str, Any] = field(default_factory=dict)

    @property
    def uncached_input_tokens(self) -> int:
        return self.input_tokens - self.cache_read_tokens - self.cache_write_tokens


@dataclass(frozen=True)
class Response:
    provider: str
    model: str                 # the model that was requested
    model_version: str         # the exact version the provider reports
    id: str
    text: str
    tool_calls: tuple
    json: Any
    finish_reason: str         # stop, length or tool_calls
    usage: Usage
    message: Message           # append to the conversation to continue it
    raw_finish_reason: str = ''
    request_id: str = ''
    attempts: int = 1
    cost_usd: float | None = None
    first_token_seconds: float | None = None
    total_seconds: float = 0.0
    provider_data: Any = None   # what the provider sent beside the answer that is not part of the conversation (Google: groundingMetadata)

    def __post_init__(self):
        # born sealed (design review 4): the model's text and every string leaf of its JSON output
        object.__setattr__(self, 'text', _sealed(self.text))
        object.__setattr__(self, 'json', seal_tree(self.json))


@dataclass(frozen=True)
class StreamEvent:
    # block_start, tool_input, block_end, stop and usage come only for a Request with outcome_wire (Anthropic); usage:
    # the provider's counts as they stand (its input, cached reads and writes from the message's start) and
    # `streamed_bytes`, the bytes of every piece the model has streamed so far (text, tool input and thinking), so a
    # call the caller cancels mid-stream is settled at no less than it was billed
    # search: the company's own search looked for these words, or read this page
    type: Literal['text', 'tool_call', 'done', 'block_start', 'tool_input', 'block_end', 'stop', 'usage', 'search']
    text: str = ''           # text: a text piece; search: the words or the address; tool_input: a piece of the tool input JSON; stop: the stop reason
    tool_call: ToolCall | None = None
    response: Response | None = None
    block: str = ''          # block_start: the tool name of a tool block, else the block type (text, thinking)
    usage: Mapping | None = None   # usage: the provider's raw usage counts
    kind: str = ''           # block_start: the block type (tool_use, text, thinking, redacted_thinking)

    def __post_init__(self):
        # a stop event carries the provider's stop code: plain when it is one of the codes (a closed value, checked
        # here at birth), sealed otherwise
        if self.type in SEALED_EVENTS and not (self.type == 'stop' and isinstance(self.text, str) and self.text in STOP_CODES):
            object.__setattr__(self, 'text', _sealed(self.text))


# the stream events whose text the model wrote (a text piece, a piece of tool input JSON, the stop reason it ended on)
SEALED_EVENTS = ('text', 'tool_input', 'stop')
# the providers' own stop codes (Anthropic's stop_reason values the outcome wire reads)
STOP_CODES = frozenset({'end_turn', 'max_tokens', 'stop_sequence', 'tool_use', 'pause_turn', 'refusal',
                        'model_context_window_exceeded'})


def _sealed(text):
    """Model text as it is born: sealed, unless it is already the release's output."""
    if isinstance(text, (ModelText, ReleasedText)) or text is None:
        return text
    return ModelText(text)
