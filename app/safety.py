"""Checks that keep the server from being used to reach private networks."""

import ipaddress
import os
import socket
from urllib.parse import urlparse


class BlockedURL(ValueError):
    pass


def check_public_url(url: str) -> str:
    """Return the URL if it is http(s) and points at a public address."""
    url = url.strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise BlockedURL("Only http and https links are supported.")
    host = parsed.hostname.lower()
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise BlockedURL("That link points to a private network address.")
    try:
        infos = socket.getaddrinfo(host, parsed.port or 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        # Behind an outbound proxy, names are resolved by the proxy, not here.
        if os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy"):
            _check_literal_ip(host)
            return url
        raise BlockedURL(f"Could not find the site '{host}'.") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            raise BlockedURL("That link points to a private network address.")
    return url


def _check_literal_ip(host: str):
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return
    if not ip.is_global:
        raise BlockedURL("That link points to a private network address.")
