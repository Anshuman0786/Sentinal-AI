"""Outbound URL validation for user-configured webhooks (SSRF defence)."""

import ipaddress
import socket
from urllib.parse import urlsplit

from app.config import settings


class UnsafeUrlError(ValueError):
    pass


def _is_public(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    return addr.is_global and not addr.is_multicast


def resolve_public_url(url: str) -> tuple[str, str, int]:
    """Validate `url` and return (hostname, pinned_ip, port).

    Callers connect to the returned IP (not the hostname) so a second DNS lookup
    cannot redirect the request to an internal address after validation.
    """
    parts = urlsplit(url)
    allow_private = settings.webhook_allow_private_networks
    if parts.scheme not in ("https", "http") or (parts.scheme == "http" and not allow_private):
        raise UnsafeUrlError("Webhook URLs must use https")
    if not parts.hostname or parts.username or parts.password:
        raise UnsafeUrlError("Webhook URL must have a host and no embedded credentials")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(parts.hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeUrlError("Webhook host could not be resolved") from exc
    addresses = [info[4][0] for info in infos]
    if not addresses:
        raise UnsafeUrlError("Webhook host could not be resolved")
    if not allow_private and not all(_is_public(a) for a in addresses):
        raise UnsafeUrlError("Webhook host resolves to a private or reserved address")
    return parts.hostname, addresses[0], port
