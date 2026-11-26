"""
The client address behind trusted reverse proxies.

REMOTE_ADDR is the connection's peer, which is the proxy's own address when the site runs behind Caddy or nginx. A
proxy listed in TRUSTED_PROXIES adds the address it saw to the right of X-Forwarded-For. Reading that header from
right to left, the first hop that is not itself a trusted proxy is the client. Proxy headers from any other peer are
ignored, so a client cannot choose the address that the sign-in, careers and kiosk limiters count it under. The
default trusts no proxy, and a wildcard is refused when the settings load.

    from hajiri.core.net import client_address, client_network
    ip = client_address(request)          # '203.0.113.7'
    net = client_network(ip)              # the bucket a limit applies to: the IPv4 address, or the IPv6 /64
"""
from __future__ import annotations

import ipaddress
from functools import lru_cache

from django.core.exceptions import ImproperlyConfigured

#: waitress options for every Hajiri server process (the web app and the gateway). waitress 3 strips every
#: proxy header (Forwarded, X-Forwarded-For, -Proto, -Host, -Port, -By) unless it trusts the peer itself, and it can
#: trust only one address. Hajiri decides instead: TRUSTED_PROXIES (web) and GATEWAY_TRUSTED_PROXIES (gateway) name the
#: proxies whose headers count, and the same headers from any other peer are ignored (client_address,
#: TrustedProxyMiddleware, Gateway.client_ip). Without this, both settings and X-Forwarded-Proto did nothing under
#: waitress: behind a proxy every client shared the proxy's address and an HTTPS-only install redirected forever.
WAITRESS_PROXY_OPTIONS = {'clear_untrusted_proxy_headers': False}
#: The same on the waitress command line.
WAITRESS_PROXY_ARGS = ('--no-clear-untrusted-proxy-headers',)

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
_WILDCARDS = {'*', 'all', 'any', 'true'}


def parse_trusted_proxies(value: str | None) -> tuple[str, ...]:
    """TRUSTED_PROXIES as normalised networks ('127.0.0.1/32', '172.30.57.10/32', 'fd00::/64'). A wildcard, a
    network covering every address or anything that is not an address raises ImproperlyConfigured: trusting every
    peer would let any client set the address the limiters see."""
    out: list[str] = []
    for raw in (value or '').split(','):
        item = raw.strip()
        if not item:
            continue
        if item.lower() in _WILDCARDS:
            raise ImproperlyConfigured(
                f'TRUSTED_PROXIES must list the reverse proxy addresses or networks, not {item!r}: trusting every '
                'peer lets any client choose the address that sign-in and careers limits count')
        try:
            net = ipaddress.ip_network(item, strict=False)
        except ValueError:
            raise ImproperlyConfigured(f'TRUSTED_PROXIES: {item!r} is not an IP address or network') from None
        if net.prefixlen == 0:
            raise ImproperlyConfigured(f'TRUSTED_PROXIES: {item!r} would trust every address')
        out.append(str(net))
    return tuple(out)


@lru_cache(maxsize=16)
def _networks(value: tuple[str, ...]) -> tuple:
    return tuple(ipaddress.ip_network(v, strict=False) for v in value)


def _trusted() -> tuple:
    from django.conf import settings
    return _networks(tuple(getattr(settings, 'TRUSTED_PROXIES', ()) or ()))


def parse_ip(text: str | None) -> IPAddress | None:
    """An address as proxies and servers write it: '203.0.113.7', '203.0.113.7:51234', '[2001:db8::1]:443',
    '::ffff:203.0.113.7' (returned as the IPv4 address). None for anything else."""
    s = (text or '').strip().strip('"')
    if s.startswith('['):
        s = s[1:s.index(']')] if ']' in s else s[1:]
    elif s.count(':') == 1:
        s = s.split(':', 1)[0]
    try:
        a = ipaddress.ip_address(s)
    except ValueError:
        return None
    if a.version == 6 and a.ipv4_mapped:
        return a.ipv4_mapped
    return a


def is_trusted_proxy(addr: str | IPAddress | None) -> bool:
    a = parse_ip(addr) if isinstance(addr, str) or addr is None else addr
    return a is not None and any(a in n for n in _trusted())


def client_address(request) -> str:
    """The client's address: REMOTE_ADDR, or, when that peer is a trusted proxy, the first hop of X-Forwarded-For
    (from the right) that is not a trusted proxy. 'unknown' when the server reports no peer."""
    remote = request.META.get('REMOTE_ADDR') or ''
    peer = parse_ip(remote)
    if peer is None:
        return remote[:64] or 'unknown'
    if not is_trusted_proxy(peer):
        return str(peer)
    addr = peer
    for hop in reversed(request.META.get('HTTP_X_FORWARDED_FOR', '').split(',')):
        a = parse_ip(hop)
        if a is None:
            break
        addr = a
        if not is_trusted_proxy(a):
            break
    return str(addr)


def client_network(ip: str | None) -> str:
    """The network a per-client limit applies to: the IPv4 address itself, or the /64 of an IPv6 address (the prefix
    one subscriber gets, so rotating through it does not escape the limit)."""
    a = parse_ip(ip)
    if a is None:
        return (ip or 'unknown')[:64]
    if a.version == 6:
        return str(ipaddress.ip_network(f'{a}/64', strict=False))
    return str(a)
