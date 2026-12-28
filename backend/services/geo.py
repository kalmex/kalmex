"""The country of an IP address, and nothing finer (feature 1.11: sign-in sessions and alerts show only a
coarse place).

    from services.geo import country_of, client_ip
    country_of('203.0.113.7')          # 'DE', or None when unknown

Where the answer comes from, first match wins:
  1. an address of this machine or a private network: None (shown as "this network")
  2. a country table on disk, KALMEX_GEOIP_CSV: rows of first address, last address, two-letter country
     (the free "IP to Country Lite" CSV of db-ip.com has exactly this shape; licence CC BY 4.0, so the
     screens that show a country credit it). Loaded once, looked up by binary search, in memory only.
  3. None.
No address ever leaves the server for a lookup, and the address itself is not kept by Kalmex: Supabase
Auth keeps it with the session (auth.sessions.ip); Kalmex keeps only the country.

client_ip: the socket peer, or the single valid address supplied by a verified proxy.
"""
from __future__ import annotations

import bisect
import csv
import ipaddress
import logging
import os
import threading

from services.locale_defaults import location_country

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_tables: dict = {}      # path -> {4: (starts, ends, countries), 6: (...)}


def _load(path: str) -> dict:
    with _lock:
        if path in _tables:
            return _tables[path]
        rows = {4: [], 6: []}
        try:
            with open(path, newline='', encoding='utf-8') as f:
                for line in csv.reader(f):
                    if len(line) < 3:
                        continue
                    try:
                        a, b = ipaddress.ip_address(line[0].strip()), ipaddress.ip_address(line[1].strip())
                    except ValueError:
                        continue
                    country = location_country(line[2])
                    if a.version != b.version:
                        continue
                    rows[a.version].append((int(a), int(b), country))
        except OSError as exc:
            logger.warning('geo: the country table %s cannot be read (%s)', path, type(exc).__name__)
        out = {}
        for v, items in rows.items():
            items.sort()
            out[v] = ([x[0] for x in items], [x[1] for x in items], [x[2] for x in items])
        _tables[path] = out
        return out


def country_of(ip: str | None) -> str | None:
    if not ip:
        return None
    try:
        addr = ipaddress.ip_address(str(ip).split('%')[0].strip())
    except ValueError:
        return None
    if addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_unspecified or addr.is_reserved:
        # TEST-NET ranges are "private" to ipaddress too; a test table may still name them
        if not _documentation(addr):
            return None
    path = os.getenv('KALMEX_GEOIP_CSV', '').strip()
    if not path:
        return None
    starts, ends, countries = _load(path).get(addr.version, ([], [], []))
    i = bisect.bisect_right(starts, int(addr)) - 1
    if i >= 0 and int(addr) <= ends[i]:
        return countries[i]
    return None


def _documentation(addr) -> bool:
    nets = ('192.0.2.0/24', '198.51.100.0/24', '203.0.113.0/24', '2001:db8::/32', '3fff::/20')
    return any(addr in ipaddress.ip_network(n) for n in nets)


_PRIVATE_INGRESS = tuple(map(ipaddress.ip_network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', 'fc00::/7')))
_TRANSLATED_V6 = tuple(map(ipaddress.IPv6Network, (
    '::/96', '::ffff:0:0:0/96', '64:ff9b::/96', '64:ff9b:1::/48', '2001::/32', '2002::/16',
)))


def _address(value):
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return None
    if ip.version == 6 and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _public_forwarded(ip):
    if ip is None or not ip.is_global or ip.is_multicast or ip.is_reserved or _documentation(ip):
        return False
    return ip.version == 4 or (not ip.is_site_local and ip.scope_id is None and not any(ip in net for net in _TRANSLATED_V6))


def proxy_trusted() -> bool:
    """The one reader of KALMEX_TRUST_PROXY: the address reader below, the start check and the health answer."""
    return os.getenv('KALMEX_TRUST_PROXY') == '1'


def client_ip(scope_or_request) -> str | None:
    """The caller's address from an ASGI scope or a Starlette request."""
    scope = getattr(scope_or_request, 'scope', scope_or_request) or {}
    client = scope.get('client')
    peer = client[0] if client else None
    ingress = _address(peer)
    if proxy_trusted() and ingress is not None and any(ingress in net for net in _PRIVATE_INGRESS):
        values = [value for name, value in scope.get('headers', ()) if name.lower() == b'x-real-ip']
        if len(values) == 1:
            ip = _address(values[0].decode('ascii', errors='replace').strip())
            # A self-hosted installation's own web server writes this header and lets no visitor's copy through, so there
            # an address of the local network is a real visitor too.
            if _public_forwarded(ip) or (ip is not None and os.getenv('KALMEX_SELF_HOST') == '1'):
                return str(ip)
    return peer


def reset():
    with _lock:
        _tables.clear()
