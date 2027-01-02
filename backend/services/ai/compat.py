"""The connection to an OpenAI-compatible endpoint on the business's own machine (services/ai/local_models.py)."""
from __future__ import annotations

import weakref

import httpx

from services.provider_http import tls

DEFAULT_TIMEOUT = 120.0


_clients = weakref.WeakKeyDictionary()


def _client() -> httpx.AsyncClient:
    """One client per event loop for every compatible endpoint: no redirects, no proxy from the environment."""
    import asyncio
    loop = asyncio.get_running_loop()
    client = _clients.get(loop)
    if client is None or client.is_closed:
        client = _clients[loop] = httpx.AsyncClient(verify=tls(), follow_redirects=False, trust_env=False, timeout=DEFAULT_TIMEOUT)
    return client
