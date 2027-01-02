"""Connections to addresses that a user typed (pure, no network)."""

from __future__ import annotations

import socket
from typing import Any

import httpx
import pytest

from app.core.outbound import (
    AsyncCheckedTransport,
    BlockedAddressError,
    CheckedTransport,
)


@pytest.fixture(autouse=True)
def clean_db() -> None:
    """No-op override: these tests do not touch the database."""


def _resolve_to(monkeypatch: pytest.MonkeyPatch, *addresses: str) -> None:
    def fake_getaddrinfo(host: str, *_args: Any, **_kwargs: Any) -> list[Any]:
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 0))
            for address in addresses
        ]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)


def _record_connections(
    monkeypatch: pytest.MonkeyPatch, *, unreachable: frozenset[str] = frozenset()
) -> list[httpx.Request]:
    sent: list[httpx.Request] = []

    def handle(_self: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        sent.append(request)
        if request.url.host in unreachable:
            raise httpx.ConnectError("unreachable", request=request)
        return httpx.Response(204)

    async def handle_async(
        _self: httpx.AsyncHTTPTransport, request: httpx.Request
    ) -> httpx.Response:
        sent.append(request)
        return httpx.Response(204)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle_async)
    return sent


def test_the_connection_goes_to_the_checked_address_under_the_original_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _resolve_to(monkeypatch, "93.184.215.14")
    sent = _record_connections(monkeypatch)

    with httpx.Client(transport=CheckedTransport()) as client:
        client.get("https://broker.example.org:8443/ngsi-ld?limit=1")

    (request,) = sent
    assert str(request.url) == "https://93.184.215.14:8443/ngsi-ld?limit=1"
    assert request.headers["host"] == "broker.example.org:8443"
    assert request.extensions["sni_hostname"] == "broker.example.org"


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "10.0.0.5", "172.18.0.4", "169.254.169.254", "100.64.0.1", "::1"],
)
def test_a_name_that_resolves_to_a_private_address_is_never_contacted(
    monkeypatch: pytest.MonkeyPatch, address: str
) -> None:
    _resolve_to(monkeypatch, address)
    sent = _record_connections(monkeypatch)

    with (
        httpx.Client(transport=CheckedTransport()) as client,
        pytest.raises(BlockedAddressError),
    ):
        client.get("https://broker.example.org/")

    assert sent == []


def test_only_the_public_addresses_of_a_name_are_used(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _resolve_to(monkeypatch, "10.0.0.5", "93.184.215.14", "93.184.215.15")
    sent = _record_connections(monkeypatch, unreachable=frozenset({"93.184.215.14"}))

    with httpx.Client(transport=CheckedTransport()) as client:
        response = client.post("https://broker.example.org/", content=b"x")

    assert response.status_code == 204
    assert [r.url.host for r in sent] == ["93.184.215.14", "93.184.215.15"]


@pytest.mark.parametrize(
    ("address", "allowed"),
    [("127.0.0.1", True), ("169.254.169.254", False), ("100.100.100.200", False)],
)
async def test_private_networks_can_be_allowed_but_metadata_services_cannot(
    monkeypatch: pytest.MonkeyPatch, address: str, allowed: bool
) -> None:
    _resolve_to(monkeypatch, address)
    sent = _record_connections(monkeypatch)
    transport = AsyncCheckedTransport(allow_private=True)

    async with httpx.AsyncClient(transport=transport) as client:
        if allowed:
            await client.get("http://hooks.example.org/")
        else:
            with pytest.raises(BlockedAddressError):
                await client.get("http://hooks.example.org/")

    assert [r.url.host for r in sent] == ([address] if allowed else [])
