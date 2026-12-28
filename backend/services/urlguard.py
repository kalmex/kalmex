"""Where a business's own model card may send requests (feature 2.6, S10b fix round 1: no SSRF).

A card's endpoint is checked when the card is added, before every call and before every test run:

- http or https only; no user name or password in the address; no query string or fragment; no part of the
  path that looks like a key or token (a key lives in the vault, named by the card's key_name);
- the host name is resolved and EVERY address it resolves to must be public: loopback, private, shared
  (100.64/10), link-local (the cloud metadata address 169.254.169.254 among them), multicast, reserved and
  unspecified (0.0.0.0, ::) addresses are refused, and so are IPv4 addresses inside IPv6 ones;
- a call connects to one of the addresses that was checked (never resolved again, so a name that changes its
  answer between the check and the call, DNS rebinding, cannot reach an inside address), with the host name
  kept for TLS and the Host header, and redirects are never followed.

A model on the business's own machine (template local_model) may use a loopback or private address only
when the deployment says it is a self-hosted Core 0: KALMEX_SELF_HOSTED_LOCAL_MODELS=1. Link-local,
metadata and unspecified addresses stay refused even then.
"""
from __future__ import annotations

import ipaddress
import os
import re
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

SELF_HOST_SETTING = 'KALMEX_SELF_HOSTED_LOCAL_MODELS'
DOCKER_HOST = 'host.docker.internal'     # Docker's name for the host computer (S118, self-hosted local models only)
METADATA_NAMES = frozenset({'metadata', 'metadata.google.internal', 'metadata.goog', 'instance-data',
                            'instance-data.ec2.internal'})
SHARED = ipaddress.ip_network('100.64.0.0/10')
KEYLIKE = re.compile(r'^(sk|pk|rk|gsk|xox[abpr]|ghp|gho|AKIA|AIza|hf|key|token|bearer)[-_]', re.I)
KEYLIKE_PARAMS = ('key', 'token', 'secret', 'password', 'auth', 'signature', 'sig', 'credential')


class UnsafeUrl(ValueError):
    """`code` says why (bad_scheme, credentials, query, key_in_url, no_host, unresolved, private, link_local,
    metadata, unspecified)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Target:
    url: str              # as stored
    scheme: str
    host: str             # the name, kept for TLS and the Host header
    port: int
    path: str
    address: str          # the checked address the call connects to

    def connect_url(self) -> str:
        literal = f'[{self.address}]' if ':' in self.address else self.address
        return f'{self.scheme}://{literal}:{self.port}{self.path}'


def self_hosted() -> bool:
    return os.getenv(SELF_HOST_SETTING, '').strip().lower() in ('1', 'true', 'yes')


KEY_WORDS = re.compile(r'key|token|secret|bearer|passw|auth|signature|credential|session', re.I)


def _looks_like_a_key(segment: str) -> bool:
    """A path part that carries a key: a known key prefix, a name=value or ;parameter, an escaped character, a
    word that names a key, or a run of letters and digits that mixes upper case, lower case and digits (a
    secret, not a model name like "llama-3-70b-instruct" or "Meta-Llama-3.1-70B")."""
    from urllib.parse import unquote
    raw = segment
    segment = unquote(segment)
    if KEYLIKE.match(segment) or '=' in segment or ';' in segment or '%' in raw or ' ' in segment:
        return True
    if KEY_WORDS.search(segment):
        return True
    for run in re.split(r'[-_.]', segment):
        if len(run) >= 8 and re.search(r'[a-z]', run) and re.search(r'[A-Z]', run) and re.search(r'\d', run):
            return True
        if len(run) >= 20 and re.search(r'\d', run) and re.search(r'[A-Za-z]', run):
            return True
    return False


NAT64 = ipaddress.ip_network('64:ff9b::/96')
NAT64_LOCAL = ipaddress.ip_network('64:ff9b:1::/48')     # the local-use NAT64 prefix (RFC 8215)
COMPAT = ipaddress.ip_network('::/96')


def embedded(ip) -> list:
    """The IPv4 addresses an IPv6 address carries: mapped, compatible, NAT64 (well-known and local-use), 6to4 and
    both Teredo ends. An address of these forms is judged by the IPv4 addresses it carries."""
    if not isinstance(ip, ipaddress.IPv6Address):
        return []
    out = []
    if ip.ipv4_mapped is not None:
        out.append(ip.ipv4_mapped)
    if ip.sixtofour is not None:
        out.append(ip.sixtofour)
    if ip.teredo is not None:
        out.extend(ip.teredo)
    if ip in NAT64 or ip in NAT64_LOCAL or (ip in COMPAT and int(ip) > 0xFFFF):
        out.append(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    return out


def check_address(address: str, *, allow_local: bool) -> None:
    ip = ipaddress.ip_address(address)
    for inner in embedded(ip):          # the IPv4 inside an IPv6 form is checked by the same rules
        check_address(str(inner), allow_local=allow_local)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_unspecified:
        raise UnsafeUrl('unspecified', 'the address 0.0.0.0 or :: is refused')
    if ip.is_link_local or str(ip) in ('169.254.169.254', '168.63.129.16') or str(ip) == 'fd00:ec2::254':
        raise UnsafeUrl('link_local', 'link-local and cloud metadata addresses are refused')
    if ip.is_loopback:
        # before the reserved check: Python counts ::1 as reserved (::/8), so a self-hosted model on the IPv6
        # loopback was refused; outside a self-hosted install it stays refused as private
        if not allow_local:
            raise UnsafeUrl('private', 'loopback and private addresses are refused (a model on your own machine '
                                       'needs a self-hosted Core 0)')
        return
    if ip.is_multicast or ip.is_reserved or getattr(ip, 'is_site_local', False):
        raise UnsafeUrl('private', 'multicast and reserved addresses are refused')
    if isinstance(ip, ipaddress.IPv6Address) and (ip.sixtofour is not None or ip.teredo is not None or ip in NAT64
                                                   or ip in NAT64_LOCAL):
        if not allow_local:
            raise UnsafeUrl('private', 'IPv6 transition addresses (6to4, Teredo, NAT64) are refused')
        return
    if ip.is_loopback or ip.is_private or ip in SHARED:
        if not allow_local:
            raise UnsafeUrl('private', 'loopback and private addresses are refused (a model on your own machine '
                                       'needs a self-hosted Core 0)')
        return
    if not ip.is_global:
        raise UnsafeUrl('private', 'the address is not a public one')


def parse(url: str, *, docker_host: bool = False):
    """docker_host: Docker's own name for the host computer (DOCKER_HOST) is let through to resolution: only for a
    model on the business's own machine on a self-hosted install (resolve); every address it resolves to is then
    checked like any other, and a local card accepts only loopback and private ones."""
    parts = urlsplit(url or '')
    if parts.scheme not in ('http', 'https'):
        raise UnsafeUrl('bad_scheme', 'the address must start with http:// or https://')
    if parts.username is not None or parts.password is not None or '@' in parts.netloc:
        raise UnsafeUrl('credentials', 'no user name or password in the address; keep the key in the vault')
    if parts.query or parts.fragment or '?' in url or '#' in url:
        low = (parts.query or '').lower()
        code = 'key_in_url' if any(p in low for p in KEYLIKE_PARAMS) else 'query'
        raise UnsafeUrl(code, 'no query string in the address; keep the key in the vault')
    if any(_looks_like_a_key(seg) for seg in parts.path.split('/') if seg):
        raise UnsafeUrl('key_in_url', 'a part of the address looks like a key; keep the key in the vault')
    host = (parts.hostname or '').rstrip('.').lower()
    if not host:
        raise UnsafeUrl('no_host', 'the address has no host')
    if host in METADATA_NAMES or (host.endswith('.internal') and not (docker_host and host == DOCKER_HOST)):
        raise UnsafeUrl('metadata', 'cloud metadata and internal names are refused')
    try:
        port = parts.port or (443 if parts.scheme == 'https' else 80)
    except ValueError:
        raise UnsafeUrl('no_host', 'the port is not a number') from None
    return parts, host, port


def is_local(address: str) -> bool:
    """Loopback, private or shared (100.64/10): an address on this computer or its own network. An IPv6 address that
    carries IPv4 addresses (6to4, Teredo, NAT64, mapped, compatible) is local only when every IPv4 address it
    carries is: Python counts 2002::/16 and 2001::/23 as private, which would let a public IPv4 through."""
    ip = ipaddress.ip_address(address.split('%')[0])
    inner = embedded(ip)
    if inner:
        return all(is_local(str(i)) for i in inner)
    return ip.is_loopback or ip.is_private or ip in SHARED


def resolve(url: str, *, local_card: bool = False, resolver=None) -> Target:
    """Check the address and pick the checked address a call connects to. Raises UnsafeUrl.

    A model on the business's own machine (local_card: the Models window's Local model block and the smart
    router's local cards, S118) is only for a self-hosted install, and every address its host resolves to must be
    loopback or private: a public address is refused (code public)."""
    if local_card and not self_hosted():
        raise UnsafeUrl('not_self_hosted', 'a model on your own machine works only on a self-hosted Kalmex '
                                           f'({SELF_HOST_SETTING}=1)')
    allow_local = local_card and self_hosted()
    parts, host, port = parse(url, docker_host=allow_local)
    try:
        literal = ipaddress.ip_address(host.strip('[]'))
        addresses = [str(literal)]
    except ValueError:
        try:
            infos = (resolver or socket.getaddrinfo)(host, port, type=socket.SOCK_STREAM)
        except (socket.gaierror, UnicodeError, OSError):
            raise UnsafeUrl('unresolved', 'the host name does not resolve') from None
        addresses = sorted({info[4][0].split('%')[0] for info in infos})
        if not addresses:
            raise UnsafeUrl('unresolved', 'the host name does not resolve')
    for address in addresses:                 # every answer must be safe, not just the first
        check_address(address, allow_local=allow_local)
        if local_card and not is_local(address):
            raise UnsafeUrl('public', 'a model on your own machine must be at an address on this computer or its own '
                                      'network; a public address is refused')
    path = parts.path.rstrip('/')
    return Target(url, parts.scheme, host, port, path, addresses[0])


def check(url: str, *, local_card: bool = False, resolver=None) -> str:
    """The address, normalised, when it is safe to store. Raises UnsafeUrl."""
    resolve(url, local_card=local_card, resolver=resolver)
    return url.rstrip('/')
