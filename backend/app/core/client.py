"""Client address behind the reverse proxy.

Caddy is the only client of the published path and appends the address it saw to
X-Forwarded-For. The header counts only when the direct peer is on a private network (the
compose bridges), and only its last entry, which a remote client cannot choose.
"""

from __future__ import annotations

import ipaddress
from typing import Final

from starlette.requests import Request

UNKNOWN: Final = "unknown"


def _address(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def client_ip(request: Request) -> str:
    """Canonical text of the client address ("unknown" when there is none)."""
    peer = _address(request.client.host) if request.client is not None else None
    if peer is None:
        return UNKNOWN
    if peer.is_private:
        forwarded = ",".join(request.headers.getlist("x-forwarded-for"))
        seen = _address(forwarded.rsplit(",", 1)[-1])
        if seen is not None:
            return str(seen)
    return str(peer)
