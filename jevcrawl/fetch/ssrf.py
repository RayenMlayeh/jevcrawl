# SPDX-License-Identifier: MIT OR Apache-2.0
"""SSRF public-URL validation guard (zero external dependencies).

Adapted from WIMP v0.3.0-alpha.1 (https://github.com/DheelepN/wimp, MIT OR Apache-2.0).
"""

from __future__ import annotations

import ipaddress
import os
import socket
from urllib.parse import urlparse

BLOCKED_HOSTS: frozenset[str] = frozenset(
    {"localhost", "localhost.localdomain", "ip6-localhost"}
)
REDIRECT_STATUSES: frozenset[int] = frozenset({301, 302, 303, 307, 308})
ALLOW_PRIVATE_ENV = "JEVCRAWL_ALLOW_PRIVATE_URLS"


class BlockedURLError(ValueError):
    """Raised when a target URL or redirect hop violates public-URL policy."""


def _looks_obfuscated_ipv4(host: str) -> bool:
    parts = host.split(".")
    if all(p and (p.isdigit() or p.lower().startswith("0x")) for p in parts):
        if len(parts) != 4:
            return True
        if any(p.lower().startswith("0x") or (len(p) > 1 and p.startswith("0")) for p in parts):
            return True
    return False


def is_disallowed_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Strict public-IP allowlist (blocks non-public IPv4 and non-2000::/3 / special IPv6)."""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return is_disallowed_ip(ip.ipv4_mapped)
        raw_b = ip.packed
        s0 = int.from_bytes(raw_b[0:2], "big")
        s1 = int.from_bytes(raw_b[2:4], "big")
        s2 = int.from_bytes(raw_b[4:6], "big")
        not_global_unicast = (s0 & 0xE000) != 0x2000
        is_special_2001 = s0 == 0x2001 and (
            s1 == 0x0DB8
            or s1 == 0x0000
            or (s1 == 0x0002 and s2 == 0)
            or (s1 & 0xFFF0) == 0x0010
        )
        return (
            ip.is_loopback
            or ip.is_unspecified
            or ip.is_multicast
            or not_global_unicast
            or is_special_2001
            or s0 == 0x2002
        )
    a, b, c = ip.packed[0], ip.packed[1], ip.packed[2]
    return (
        a == 0
        or a == 10
        or (a == 100 and 64 <= b <= 127)
        or a == 127
        or (a == 169 and b == 254)
        or (a == 172 and 16 <= b <= 31)
        or (a == 192 and b == 0 and c in (0, 2))
        or (a == 192 and b == 168)
        or (a == 198 and b in (18, 19))
        or (a == 198 and b == 51 and c == 100)
        or (a == 203 and b == 0 and c == 113)
        or a >= 224
    )


def validate_public_url(url: str) -> None:
    """Validate http(s) scheme, syntax, DNS resolution, and strict public-IP allowlist."""
    if not url or any(ord(c) <= 0x20 or ord(c) == 0x7F or c == "\\" for c in url):
        raise BlockedURLError("disallowed whitespace, control character, or backslash")
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https"):
        raise BlockedURLError(f"only http/https allowed (got '{parsed.scheme or 'none'}')")
    if "@" in parsed.netloc:
        raise BlockedURLError("userinfo '@' is not allowed")
    host = parsed.hostname
    if not host:
        raise BlockedURLError("missing host")
    if os.environ.get(ALLOW_PRIVATE_ENV):
        return
    clean = host.lower().rstrip(".")
    if not clean or "%" in clean:
        raise BlockedURLError("malformed host or IPv6 zone identifier")
    if clean in BLOCKED_HOSTS or clean.endswith((".localhost", ".local", ".internal")):
        raise BlockedURLError("localhost/internal domain blocked")
    if _looks_obfuscated_ipv4(clean):
        raise BlockedURLError("obfuscated IPv4 notation blocked")
    try:
        ip_literal = ipaddress.ip_address(clean)
        addrs = [str(ip_literal)]
    except ValueError:
        try:
            infos = socket.getaddrinfo(clean, None)
        except OSError as exc:
            raise BlockedURLError(f"could not resolve host: {exc}") from exc
        addrs = [str(sa[0]) for _, _, _, _, sa in infos]
    if not addrs:
        raise BlockedURLError("host resolved to no addresses")
    for ip_str in addrs:
        if "%" in ip_str:
            raise BlockedURLError("scoped IP address blocked")
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError as exc:
            raise BlockedURLError("unparseable resolved IP") from exc
        if is_disallowed_ip(ip_obj):
            raise BlockedURLError(f"non-public IP blocked: {ip_obj}")
