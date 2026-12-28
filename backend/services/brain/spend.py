"""Token and cache estimates for metered requests."""
from __future__ import annotations

import base64
import binascii
import logging
import re


logger = logging.getLogger(__name__)


SEARCH_TOOLS = ('web_search', 'google_search')
CUSTOM_TOOL_TYPES = ('function', 'custom')
# Google's server tools are named by their key, not a type
GOOGLE_SEARCH_KEYS = ('google_search', 'google_search_retrieval', 'googleSearch', 'googleSearchRetrieval')
GOOGLE_OTHER_KEYS = ('url_context', 'urlContext', 'code_execution', 'codeExecution')
# content parts whose billed tokens are not their bytes in the body: pictures (billed from their
# pixels), documents (billed per page), files by reference and uploads (billed from what the provider holds)
PICTURE_TYPES = ('image', 'image_url', 'input_image')
DOCUMENT_TYPES = ('document', 'input_file', 'file')
REFERENCE_TYPES = ('container_upload',)
INLINE_KEYS = ('inline_data', 'inlineData')
REFERENCE_KEYS = ('file_data', 'fileData')
# a tool call's arguments are text the model wrote, billed as their bytes (B5 P5-DESIGN R6): never read as a part
ARGUMENT_TYPES = ('tool_use', 'server_tool_use')       # Anthropic: their `input`
ARGUMENT_SUFFIX = '_tool_use'                           # and every other tool-use block (`mcp_tool_use`; fix round 1 S8)
ARGUMENT_HOLDERS = ('functionCall', 'function_call')    # Google: the call (its `args`)
_PDF_PAGE = re.compile(rb'/Type\s*/Page(?![A-Za-z])')


def server_tools(body: dict) -> tuple[int, bool]:
    """(the searches the call's server-side search tools may run, whether it declares another server tool)."""
    from services.usage import prices
    searches, other = 0, False
    unnamed = int(prices.defaults()['searches_per_tool'])     # a search tool that names no limit (the meter's own allowance)
    for tool in body.get('tools') or []:
        if not isinstance(tool, dict):
            continue
        kind = str(tool.get('type') or '')
        if kind and kind not in CUSTOM_TOOL_TYPES:
            if any(s in kind for s in SEARCH_TOOLS):
                searches += int(tool.get('max_uses') or body.get('max_tool_calls') or unnamed)
            else:
                other = True
        searches += unnamed * sum(1 for k in tool if k in GOOGLE_SEARCH_KEYS)
        other = other or any(k in tool for k in GOOGLE_OTHER_KEYS)
    return searches, other


CACHE_MARKS = ('cache_control', 'prompt_cache_options', 'prompt_cache_breakpoint')   # Anthropic's, OpenAI's two


def cache_lifetime(body: dict) -> str:
    """The most expensive cache mark anywhere on the outgoing wire request (Anthropic's cache_control, OpenAI's
    prompt_cache_options and prompt_cache_breakpoint): 'long' when a mark names a lifetime that is no provider's short
    one in the catalogue (a one-hour, a twelve-hour or a lifetime the catalogue does not know), 'short' for any other
    mark, '' without one."""
    from services.ai import catalog
    marks = []

    def walk(value):
        if isinstance(value, dict):
            marks.extend(value[key] for key in CACHE_MARKS if isinstance(value.get(key), dict))
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
    walk(body)
    shorts = {(p.get('cache_ttl') or {}).get('short') for p in catalog.data()['providers'].values()}
    if any(mark.get('ttl') and mark['ttl'] not in shorts for mark in marks):
        return 'long'
    return 'short' if marks else ''


def unseen_input(value) -> bool:
    """Whether a request body holds input the provider bills by something other than its bytes here."""
    _body, parts = unseen_parts(value)
    return bool(parts['pictures'] or parts['pages'] or parts['whole'])


def _pdf_pages(data) -> int:
    """The pages of a PDF sent inline (base64, with or without a data: prefix) counted from its page objects; 0 when
    they cannot be counted (not a PDF, compressed page objects): such a document keeps the whole window."""
    text = str(data or '')
    text = text.split(',', 1)[1] if text.startswith('data:') and ',' in text else text
    try:
        raw = base64.b64decode(text, validate=False)
    except (binascii.Error, ValueError):
        return 0
    return len(_PDF_PAGE.findall(raw)) if raw.startswith(b'%PDF') else 0


def _document_pages(part: dict) -> int:
    """The countable pages of one inline document part (Anthropic source, OpenAI file_data)."""
    source = part.get('source') if isinstance(part.get('source'), dict) else {}
    nested = part.get('file') if isinstance(part.get('file'), dict) else {}
    for data in (source.get('data') if source.get('type') == 'base64' else None, part.get('file_data'),
                 nested.get('file_data')):
        if data:
            return _pdf_pages(data)
    return 0


def unseen_parts(value):
    """(the body with the data of every picture and document taken out, {'pictures', 'pages', 'whole'}): the parts the
    provider bills by something other than their bytes here. whole: a part whose size cannot be read from the body (a
    file by reference, an upload, a document whose pages cannot be counted), which keeps the whole window."""
    parts = {'pictures': 0, 'pages': 0, 'whole': False}

    def walk(v):
        if isinstance(v, list):
            return [walk(x) for x in v]
        if not isinstance(v, dict):
            return v
        kind = str(v.get('type') or '')
        if kind in ARGUMENT_TYPES or kind.endswith(ARGUMENT_SUFFIX):
            return {k: (x if k == 'input' else walk(x)) for k, x in v.items()}
        inline = next((v[k] for k in INLINE_KEYS if isinstance(v.get(k), dict)), None)
        if inline is not None:
            mime = str(inline.get('mime_type') or inline.get('mimeType') or '')
            if mime.startswith('image/'):
                parts['pictures'] += 1
            else:
                pages = _pdf_pages(inline.get('data'))
                parts['pages'] += pages
                parts['whole'] = parts['whole'] or not pages
            return {k: x for k, x in v.items() if k not in INLINE_KEYS}
        if kind in PICTURE_TYPES:
            parts['pictures'] += 1
            return {'type': kind}
        if kind in DOCUMENT_TYPES:
            pages = _document_pages(v)
            parts['pages'] += pages
            parts['whole'] = parts['whole'] or not pages
            return {'type': kind}
        if kind in REFERENCE_TYPES or any(k in v for k in REFERENCE_KEYS):
            parts['whole'] = True
            return {'type': kind}
        return {k: (x if k == 'tools' or k in ARGUMENT_HOLDERS else walk(x)) for k, x in v.items()}
    return walk(value), parts


def context_window(model: str) -> int | None:
    """The model's whole input window from the price data (services/ai/models.json context_tokens), or None."""
    try:
        from services.ai import catalog
        got = ((catalog.data().get('models') or {}).get(model) or {}).get('context_tokens')
        return int(got) if got else None
    except Exception:  # noqa: BLE001 - a model the data cannot place has no recorded window
        return None
