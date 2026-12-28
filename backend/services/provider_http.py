"""Reuse connections, with separate capacity for conversation and background work.

No credentials or request data are configured on a client. Paid POST requests
are never automatically retried. Clients cannot be shared across event loops.
"""
import asyncio
from functools import lru_cache
from weakref import WeakKeyDictionary
import httpx

_loops=WeakKeyDictionary()


@lru_cache(maxsize=1)
def tls():
    """The trusted certificates, read once for the whole server. Reading them takes up to half a second and holds every
    other answer up meanwhile, and a client without `verify=tls()` reads them again. Nothing of a person is in it."""
    return httpx.create_ssl_context()


# Calls at once. One that finds no free connection waits up to a minute and then fails, and an answer of the chat may hold
# its connection for minutes, so the chat has room for many people. Background work has its own and never takes theirs.
AT_ONCE={False:64,True:24}


def get(*,background=False):
    loop=asyncio.get_running_loop()
    clients=_loops.setdefault(loop,{})
    key=bool(background)
    client=clients.get(key)
    if client is None or client.is_closed:
        limits=httpx.Limits(max_connections=AT_ONCE[key],max_keepalive_connections=8,keepalive_expiry=30)
        client=httpx.AsyncClient(timeout=75,verify=tls(),limits=limits,
            transport=httpx.AsyncHTTPTransport(retries=0,verify=tls(),limits=limits))
        clients[key]=client
    return client


async def close():
    clients=_loops.pop(asyncio.get_running_loop(),{})
    await asyncio.gather(*(client.aclose() for client in clients.values()),return_exceptions=True)
