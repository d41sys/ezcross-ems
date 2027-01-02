"""HTTP transports for addresses that a user typed.

The name is resolved first, the answer is checked, and the connection goes to
exactly the address that was checked. ``Host`` and the TLS server name keep the
name from the URL, so virtual hosts and certificates work as usual.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket

import httpx

_NOT_PUBLIC = "The address must be a public internet address"

# Cloud metadata services outside the link-local range.
_METADATA_ADDRESSES = frozenset(
    {ipaddress.ip_address("100.100.100.200"), ipaddress.ip_address("fd00:ec2::254")}
)


class BlockedAddressError(ValueError):
    """Raised when a user-typed address does not lead to an allowed network."""


def _is_allowed(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address, *, allow_private: bool
) -> bool:
    if ip.is_multicast or ip.is_unspecified or ip.is_link_local:
        return False
    if allow_private:
        return ip not in _METADATA_ADDRESSES
    return ip.is_global and not ip.is_reserved


def resolve_allowed_addresses(
    request: httpx.Request, *, allow_private: bool = False
) -> list[str]:
    """Resolve the host of ``request`` and return the addresses it may connect to."""
    host = request.url.raw_host.decode("ascii")
    try:
        answers = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as exc:
        raise httpx.ConnectError(
            "The host name could not be resolved", request=request
        ) from exc
    addresses = dict.fromkeys(str(answer[4][0]) for answer in answers)
    allowed = [
        address
        for address in addresses
        if _is_allowed(ipaddress.ip_address(address), allow_private=allow_private)
    ]
    if not allowed:
        raise BlockedAddressError(_NOT_PUBLIC)
    return allowed


def _request_to(request: httpx.Request, address: str) -> httpx.Request:
    return httpx.Request(
        request.method,
        request.url.copy_with(host=address),
        headers=request.headers,
        stream=request.stream,
        extensions={
            **request.extensions,
            "sni_hostname": request.url.raw_host.decode("ascii"),
        },
    )


class CheckedTransport(httpx.HTTPTransport):
    """Sync transport that connects only to addresses it has checked."""

    def __init__(self, *, allow_private: bool = False) -> None:
        super().__init__()
        self._allow_private = allow_private

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        *others, last = resolve_allowed_addresses(
            request, allow_private=self._allow_private
        )
        for address in others:
            try:
                return super().handle_request(_request_to(request, address))
            except (httpx.ConnectError, httpx.ConnectTimeout):
                continue
        return super().handle_request(_request_to(request, last))


class AsyncCheckedTransport(httpx.AsyncHTTPTransport):
    """Async transport that connects only to addresses it has checked."""

    def __init__(self, *, allow_private: bool = False) -> None:
        super().__init__()
        self._allow_private = allow_private

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        *others, last = await asyncio.to_thread(
            resolve_allowed_addresses, request, allow_private=self._allow_private
        )
        for address in others:
            try:
                return await super().handle_async_request(_request_to(request, address))
            except (httpx.ConnectError, httpx.ConnectTimeout):
                continue
        return await super().handle_async_request(_request_to(request, last))
