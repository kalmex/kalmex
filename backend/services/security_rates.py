"""Independent edge limits and bounded business fallback for S87."""
import asyncio
from collections import OrderedDict
from ipaddress import ip_address, ip_network
from math import ceil

from services.geo import client_ip, proxy_trusted
import os
import threading
from time import monotonic

LIMITS = {'public': 60, 'account': 120, 'admin': 30, 'callback': 120, 'workspace': 600}
_lock = threading.Lock()
_counts = OrderedDict()
_edge_counts = OrderedDict()
_MAX_ADDRESSES = 10_000
_outages = {}


def route_limit(kind):
    return LIMITS[kind]  # Unknown classifications are an error, never unlimited.


def require_proxy_configuration():
    if os.getenv('RAILWAY_ENVIRONMENT_NAME') and not proxy_trusted():
        message = 'Railway requires KALMEX_TRUST_PROXY=1 after verifying the edge address header'
        import logging
        logging.getLogger(__name__).error('%s', message)
        raise RuntimeError(message)


def edge_identity(scope):
    return address_identity(client_ip(scope))


def address_identity(address):
    """The key of one network address: IPv4 as is, IPv6 by its /64."""
    try:
        ip = ip_address(address)
    except ValueError:
        return address or 'unknown'
    if ip.version == 4:
        return str(ip)
    if ip.ipv4_mapped is not None:
        return str(ip.ipv4_mapped)
    return str(ip_network((ip, 64), strict=False))


def _seconds_until_reset(now):
    return ceil((int(now // 60) + 1) * 60 - now)


class AddressRate:
    """Process-local policy for pre-auth routes, with separate instances per route."""

    def __init__(self, per_address=60, total=None, capacity=8192, clock=monotonic):
        self.per_address = per_address
        self.total = total
        self.capacity = capacity
        self.clock = clock
        self.lock = threading.Lock()
        self.addresses = OrderedDict()
        self.prefixes = {}
        self.window = None
        self.used = 0

    def retry_after(self, identity):
        """Consume one request, or return the remaining seconds in the window."""
        prefix = None
        if identity and ':' in identity:
            address = ip_network(identity, strict=False).network_address
            identity = str(ip_network((address, 64), strict=False))
            prefix = ip_network((address, 48), strict=False)
        with self.lock:
            now = self.clock()
            window = int(now // 60)
            if self.window != window:
                self.window, self.used = window, 0
                self.addresses.clear()
                self.prefixes.clear()
            used = self.addresses.get(identity, 0)
            prefix_used = self.prefixes.get(prefix, 0)
            if (used >= self.per_address or prefix_used >= 10 * self.per_address
                    or (self.total is not None and self.used >= self.total)):
                return _seconds_until_reset(now)
            if identity not in self.addresses and len(self.addresses) >= self.capacity:
                # a full table still serves a new visitor: the oldest key below its limit makes room; a limited
                # key is never dropped (dropping it would hand it a fresh count), so a table of limited keys only
                # waits for the window (the open item of security B round 4, for the token flood task)
                room = next((key for key, hits in self.addresses.items() if hits < self.per_address), None)
                if room is None:
                    return _seconds_until_reset(now)
                del self.addresses[room]
            self.addresses[identity] = used + 1
            if prefix is not None:
                self.prefixes[prefix] = prefix_used + 1
            self.used += 1
            return 0

    def take(self, identity):
        return self.retry_after(identity) == 0


# THE per-address count of sign-in tries: one
# home for password tries and one for status reads, each 60 a minute per address (IPv6 per /64, ten times that per
# /48) under a total of 6000 a minute, so a flood of reads never uses up a password try. The password route counts
# here itself, after its body says which of the two a request is; the auth gate's public bucket leaves the routes
# in COUNTED_BY_ROUTE alone, so no sign-in request is counted twice.
# The test site's access password (POST /gate/check) counts in the database instead (kalmex_gate_try): one count
# for every backend process, kept over a restart.
SIGN_IN = {'password': AddressRate(per_address=60, total=6000), 'status': AddressRate(per_address=60, total=6000)}
COUNTED_BY_ROUTE = frozenset({'POST /auth/password', 'POST /gate/check'})


def sign_in_wait(scope, kind: str) -> int:
    """Count one sign-in request of this address: 0 when it may go on, else the whole seconds until it may."""
    return SIGN_IN[kind].retry_after(edge_identity(scope or {}))


def local_hit(key, limit, now=None, *, counts=None):
    counts = _counts if counts is None else counts
    now = monotonic() if now is None else now
    window = int(now // 60)
    with _lock:
        if key not in counts and len(counts) >= _MAX_ADDRESSES:
            evict = next((candidate for candidate, (seen, hits) in counts.items()
                          if seen != window or hits < (route_limit(candidate[0]) if counts is _edge_counts else limit)), None)
            if evict is None:
                return True
            del counts[evict]
        last_window, previous = counts.get(key, (window, 0))
        count = previous + 1 if last_window == window else 1
        counts[key] = (window, count)
        counts.move_to_end(key)
        return count > limit


def business_fallback(who, limits, now=None):
    now = monotonic() if now is None else now
    key = who.workspace_id
    with _lock:
        if key not in _outages and len(_outages) >= 10000:
            return True
        since = _outages.setdefault(key, now)
    if now - since >= 30:
        return True
    business = local_hit(('business', key), min(limits['business'], 60), now)
    person = local_hit(('person', key, who.person_id), min(limits['person'], 30), now)
    return business or person


def recovered(workspace):
    with _lock:
        _outages.pop(workspace, None)


def edge_hit(kind, identity, access_token=None):
    if kind != 'account':
        return local_hit((kind, identity), route_limit(kind), counts=_edge_counts)
    from services.supabase_client import RequestAccess
    client=RequestAccess(access_token,None,'rate-limit').client()
    result=client.rpc('kalmex_security_account_hit',{}).execute().data
    if type(result) is not int or result < 1:
        raise RuntimeError('Invalid account counter result')
    return result > route_limit(kind)


async def edge_limited(kind, identity, access_token=None):
    route_limit(kind)
    try:
        return await asyncio.to_thread(edge_hit, kind, identity, access_token)
    except Exception:
        return True
