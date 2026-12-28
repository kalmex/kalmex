"""Model-written text stays opaque until an explicitly allowed consumer reads it."""
from __future__ import annotations

import json
from collections.abc import Iterable


class ReleasedText(str):
    """Text accepted by the release, or assembled by code from accepted text."""


class ModelText:
    __slots__ = ('__text',)

    def __init__(self, text: str | ModelText) -> None:
        if isinstance(text, ModelText):
            text = text.__text
        if not isinstance(text, str):
            raise TypeError('Model text must be constructed from text')
        object.__setattr__(self, '_ModelText__text', text)

    def __setattr__(self, name, value):
        raise AttributeError('Model text is immutable')

    def __delattr__(self, name):
        raise AttributeError('Model text is immutable')

    def __len__(self) -> int:
        return len(self.__text)

    def __repr__(self) -> str:
        return f'ModelText(length={len(self)})'

    def __str__(self) -> str:
        raise TypeError('Model text must pass through the release')

    def __format__(self, spec: str) -> str:
        raise TypeError('Model text must pass through the release')

    def __eq__(self, other):
        # two sealed texts may be compared (a streamed piece against the final text); a comparison with words reads
        # the model's text without the release, so it fails like any other reading
        if isinstance(other, ModelText):
            return self.__text == other.__text
        if isinstance(other, str):
            raise TypeError('Model text must pass through the release')
        return NotImplemented

    def __hash__(self) -> int:
        return hash((ModelText, self.__text))

    def __add__(self, other):
        if isinstance(other, ModelText):
            return ModelText(self.__text + other.__text)
        raise TypeError('Model text must pass through the release')

    def __radd__(self, other):
        raise TypeError('Model text must pass through the release')

    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self

    def strip(self) -> ModelText:
        return ModelText(self.__text.strip())

    @classmethod
    def join(cls, pieces: Iterable[ModelText | str]) -> ModelText:
        return cls(''.join(piece.__text if isinstance(piece, cls) else piece for piece in pieces))


def open_text(value: ModelText | str) -> str:
    """Read text at a declared use or pass through application text."""
    return value._ModelText__text if isinstance(value, ModelText) else value


def seal_tree(value):
    """Seal JSON string values while preserving the structure and numeric types. Text the release or a checker
    already accepted (ReleasedText) stays as it is."""
    if isinstance(value, str) and not isinstance(value, ReleasedText):
        return ModelText(value)
    if isinstance(value, dict):
        return {key: seal_tree(item) for key, item in value.items()}
    if isinstance(value, list):
        return [seal_tree(item) for item in value]
    if isinstance(value, tuple):
        return tuple(seal_tree(item) for item in value)
    return value


def open_tree(value):
    """Read a sealed JSON structure at a declared boundary."""
    if isinstance(value, ModelText):
        return open_text(value)
    if isinstance(value, dict):
        return {key: open_tree(item) for key, item in value.items()}
    if isinstance(value, list):
        return [open_tree(item) for item in value]
    if isinstance(value, tuple):
        return tuple(open_tree(item) for item in value)
    return value


def loads(value: ModelText | str, **options):
    """Read model JSON while keeping its strings sealed."""
    return seal_tree(json.loads(open_text(value), **options))


def word_count(value: ModelText | str) -> int:
    return len(open_text(value).split())


def open_for_test(value):
    """Compare a synthetic or diagnostic result to a fixture."""
    return open_tree(value)
