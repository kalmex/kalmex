"""Shared, fail-closed secret removal at the rendered-log boundary.

Never use this on application responses or subprocess protocols. Only logs.
"""
import json
import logging
import os
import re
import threading
from collections import OrderedDict
from urllib.parse import quote, quote_plus, unquote

MASK = '[REDACTED]'
_SECRET_NAME = re.compile(r'(token|secret|password|passwd|credential|authorization|cookie|(?:^|_)key(?:$|_)|api.?key|private.?key|service.?role|signing.?key)', re.I)
_FIELD = re.compile(
    r'''(?ix)((?<![\w.-])["']?[\w.-]*(?:token|secret|password|passwd|credential|authorization|cookie|key|signature)[\w.-]*["']?\s*[:=]\s*)'''
    r'''(?:\[REDACTED\]|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s&,;}\]\r\n]+)''')
_AUTH = re.compile(r'(?i)\b(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=%-]+')
_HEADER = re.compile(r'(?im)\b(?:authorization|proxy-authorization|cookie|set-cookie)\s*:\s*[^\r\n]+')
_URL = re.compile(r'\b(?:https?|wss?|postgres(?:ql)?|redis(?:s)?)://[^\s<>"\']+', re.I)
_KNOWN_SHAPE = re.compile(r'\b(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|AIza[A-Za-z0-9_-]{25,}|EAA[A-Za-z0-9]{30,}|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)\b')
# the answer a provider sends back after a sign-in (an authorization code and its state) and the PKCE
# values, wherever they appear as query parameters, even in a request line without a scheme
_OAUTH_QUERY = re.compile(r"(?i)([?&#](?:code|state|code_verifier|code_challenge)=)[^&\s\"'#]+")
# The providers' token shapes (feature 5.1; Google today): access tokens (ya29.), refresh tokens (1//0) and
# authorization codes (4/0). Every token of a known provider is masked by its shape, however old: the
# exact list of connection tokens is bounded (RECENT_TOKENS below). A provider added to
# backend/services/connectors adds its shapes here. The response guard (services/vault.py) masks the token
# shapes too, without the codes (single use, and bound to PKCE), and only where no base64 character comes
# before them, so a base64 body (an image, a sound) is never changed by a chance match.
TOKEN_SHAPES = (r'ya29\.[A-Za-z0-9_.-]{20,}', r'1//0[A-Za-z0-9_-]{20,}')
CODE_SHAPES = (r'4/0[A-Za-z0-9_-]{20,}',)
TOKEN_SHAPE = r'(?<![A-Za-z0-9+/=])(?:' + '|'.join(TOKEN_SHAPES) + ')'          # the response guard's
_GOOGLE_SHAPE = re.compile(r'(?<![A-Za-z0-9])(?:' + '|'.join(TOKEN_SHAPES + CODE_SHAPES) + ')')
_PEM = re.compile(r'-----BEGIN [^-]*PRIVATE KEY-----.*?(?:-----END [^-]*PRIVATE KEY-----|$)', re.S)
# A database error written out: its code and message say what failed. Its details and hint hold the row itself ("Failing row
# contains (...)", "Key (email)=(...)"), so they never reach a log; one that was cut short is taken out to its end.
_ROW = re.compile(r"""(?s),?\s*(['"])(?:details|hint)\1\s*:\s*(?:'(?:\\.|[^'\\])*(?:'|\Z)|"(?:\\.|[^"\\])*(?:"|\Z))""")
_env_snapshot = None
_values = None
# Keys the backend decrypted from its vault (feature 1.3, backend/services/vault.py): redacted like
# environment secrets, in every log line and error report of this process. They are few (a business's
# pasted keys) and kept for the life of the process.
_registered: set = set()
_version = 0
# Connection tokens: a new access token every hour per connection, so they are NOT kept for
# good (the list grew with every refresh and each new one rebuilt the pattern: about 3 s per log line at
# 20,000 tokens). Instead: the providers' token shapes (above) catch every token of a known provider, and the
# RECENT_TOKENS newest connection tokens are matched exactly as well (a provider without a known shape, or a
# spelling the shapes miss). The oldest one leaves the set when a new one comes.
RECENT_TOKENS = 256
_recent: 'OrderedDict[str, None]' = OrderedDict()
_recent_lock = threading.Lock()
_recent_pattern: dict = {'re': None, 'dirty': False}


SHORT = 8   # a stored key shorter than this is redacted where it stands as a whole word


def register_secret(value):
    """Redact this value (and its URL and JSON spellings) from every log line from now on, whatever
    its length: one shorter than SHORT characters only where it stands as a whole word."""
    global _version
    if isinstance(value, str) and value and value not in _registered:
        _registered.add(value)
        _version += 1


def register_recent(value):
    """A connection token: redacted exactly while it is one of the RECENT_TOKENS newest, and
    by its provider's token shape for good. Registering a token already in the set only marks it recent."""
    if not isinstance(value, str) or len(value) < SHORT:
        return
    with _recent_lock:
        if value in _recent:
            _recent.move_to_end(value)
            return
        _recent[value] = None
        while len(_recent) > RECENT_TOKENS:
            _recent.popitem(last=False)
        _recent_pattern['dirty'] = True


def recent_count() -> int:
    return len(_recent)


def _spellings(value: str) -> set:
    out = {value, quote(value, safe=''), quote_plus(value), json.dumps(value)[1:-1]}
    out.update(line for line in value.splitlines() if line)
    return {s for s in out if s}


def _recent_values():
    with _recent_lock:
        if _recent_pattern['dirty'] or (_recent and _recent_pattern['re'] is None):
            spellings = set()
            for value in _recent:
                spellings |= _spellings(value)
            parts = [re.escape(v) for v in sorted(spellings, key=len, reverse=True)]
            _recent_pattern.update(re=re.compile('|'.join(parts)) if parts else None, dirty=False)
        return _recent_pattern['re']


def _environment_values():
    global _env_snapshot, _values
    # Include provider URLs that contain userinfo or signed query parameters.
    snapshot = (tuple((k, v) for k, v in os.environ.items()
                      if v and (_SECRET_NAME.search(k) or ('://' in v and ('@' in v or '?' in v)))), _version)
    if snapshot != _env_snapshot:
        values, short = set(), set()
        for name, value in snapshot[0] + tuple(('vault', v) for v in sorted(_registered)):
            (short if name == 'vault' and len(value) < SHORT else values).update(_spellings(value))
        parts = [re.escape(v) for v in sorted(values, key=len, reverse=True)]
        if short:
            parts.append('(?<![A-Za-z0-9_-])(?:' + '|'.join(re.escape(v) for v in sorted(short, key=len, reverse=True))
                         + ')(?![A-Za-z0-9_-])')
        _values = re.compile('|'.join(parts)) if parts else None
        _env_snapshot = snapshot
    return _values


def _url(match):
    url = match.group()
    # Query and fragment contents have no place in diagnostic logs, even if a
    # new provider uses a secret parameter name we have never seen before.
    url = re.sub(r'([?#]).*', r'\1[REDACTED]', url)
    url = re.sub(r'(://)[^/]+@', r'\1[REDACTED]@', url)
    url = re.sub(r'(/bot)[^/]+', r'\1[REDACTED]', url)
    url = re.sub(r'(/commerce/(?:download|customer)/)[^/?#]+', r'\1[REDACTED]', url)
    return url


def redact(value):
    """Return safe text, or a fixed omission notice if sanitization fails."""
    try:
        text = _ROW.sub('', str(value))
        values = _environment_values()
        recent = _recent_values()
        for rx in (values, recent):
            if rx:
                text = rx.sub(MASK, text)
        # Decode nested URL escaping before checking names and token shapes.
        for _ in range(3):
            decoded = unquote(text)
            if decoded == text:
                break
            text = decoded
        for rx in (values, recent):
            if rx:
                text = rx.sub(MASK, text)
        text = _OAUTH_QUERY.sub(lambda m: m[1] + MASK, text)
        text = _GOOGLE_SHAPE.sub(MASK, text)
        text = _PEM.sub(MASK, text)
        text = _URL.sub(_url, text)
        text = _HEADER.sub(MASK, text)
        text = _AUTH.sub(MASK, text)
        text = _FIELD.sub(lambda m: m[1] + MASK, text)
        return _KNOWN_SHAPE.sub(MASK, text)
    except Exception:
        return '[log omitted: privacy check failed]'


def install():
    """Protect Python formatters, including file logs and exception text."""
    if getattr(logging.Formatter.format, '_kalmex_private', False):
        return
    original = logging.Formatter.format

    def safe_format(self, record):
        try:
            return redact(original(self, record))
        except Exception:
            return '[log omitted: formatting failed]'

    safe_format._kalmex_private = True
    logging.Formatter.format = safe_format
    logging.getLogger('httpx').setLevel(logging.WARNING)
    logging.getLogger('httpcore').setLevel(logging.WARNING)
