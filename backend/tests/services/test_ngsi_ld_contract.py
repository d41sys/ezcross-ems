"""ETSI GS CIM 009 v1.8 NGSI-LD Context Broker contract tests (pure, mock transport)."""

from __future__ import annotations

import json
import socket
from types import SimpleNamespace
from typing import Any, cast

import httpx
import pytest

from app.core.config import settings
from app.models.user import User
from app.services.calculations.ngsi_ld import (
    DEFAULT_NGSI_LD_CONTEXT,
    export_environment_to_ngsi_ld,
    import_ngsi_ld_to_environment,
    validate_ngsi_ld_bundle,
)
from app.services.ioe.ngsi_ld_client import (
    NgsiLdClient,
    NgsiLdConfigError,
    NgsiLdError,
    fetch_temporal_timeseries,
    parse_temporal_observations,
    query_entities,
    upsert_entities,
    validate_broker_url,
)
from app.services.ngsi_ld_service import query_broker_temporal, validate_bundle


def _sample_environment() -> dict[str, Any]:
    return {
        "id": 42,
        "name": "TU/e Living Lab",
        "description": "Multi-energy district testbed",
        "environment_type": "LEC",
        "status": "PUBLISHED",
        "country": "NL",
        "latitude": 51.4486,
        "longitude": 5.4907,
        "grid_import_limit_kw": 250.0,
        "grid_export_limit_kw": 0.0,
        "buildings": [
            {
                "id": 101,
                "name": "Flux North",
                "building_type": "OFFICE",
                "floor_area_m2": 3200.0,
                "num_floors": 4,
                "latitude": 51.4488,
                "longitude": 5.4910,
                "is_energy_hub": True,
                "connected_to_network": True,
            }
        ],
        "assets": [
            {
                "id": 201,
                "name": "Rooftop PV Array",
                "asset_type": "SOLAR_PV",
                "capacity_kw": 120.0,
                "efficiency": 0.21,
                "building_id": 101,
            },
            {
                "id": 202,
                "name": "District BESS",
                "asset_type": "BATTERY",
                "capacity_kw": 80.0,
                "storage_kwh": 240.0,
                "efficiency": 0.92,
                "building_id": 101,
            },
        ],
    }


def test_fetch_temporal_normalized_contract_headers_and_sorting() -> None:
    """Verify exact ETSI CIM 009 GET path, query params, headers, and chronological sort."""
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["path"] = request.url.path
        captured["params"] = dict(request.url.params)
        captured["headers"] = dict(request.headers)
        return httpx.Response(
            200,
            headers={"content-type": "application/ld+json"},
            json={
                "@context": list(DEFAULT_NGSI_LD_CONTEXT),
                "id": "urn:ngsi-ld:Building:001",
                "type": "Building",
                "activePower": [
                    {
                        "type": "Property",
                        "value": 42.5,
                        "observedAt": "2026-04-01T02:00:00Z",
                    },
                    {
                        "type": "Property",
                        "value": 31.0,
                        "observedAt": "2026-04-01T00:00:00Z",
                    },
                    {
                        "type": "Property",
                        "value": 36.25,
                        "observedAt": "2026-04-01T01:00:00+00:00",
                    },
                ],
            },
        )

    transport = httpx.MockTransport(handler)
    series = fetch_temporal_timeseries(
        "https://broker.ioe.digires.eu/",
        entity_id="urn:ngsi-ld:Building:001",
        attribute="activePower",
        start_iso="2026-04-01T00:00:00Z",
        end_iso="2026-04-02T00:00:00Z",
        tenant="tue_lab",
        auth_token="secret-jwt-token",
        transport=transport,
    )

    assert captured["method"] == "GET"
    assert captured["path"] == "/ngsi-ld/v1/temporal/entities/urn:ngsi-ld:Building:001"
    assert captured["params"] == {
        "timerel": "between",
        "timeAt": "2026-04-01T00:00:00Z",
        "endTimeAt": "2026-04-02T00:00:00Z",
        "attrs": "activePower",
    }
    assert captured["headers"]["accept"] == "application/ld+json"
    assert captured["headers"]["ngsild-tenant"] == "tue_lab"
    assert captured["headers"]["authorization"] == "Bearer secret-jwt-token"

    assert series == [
        ("2026-04-01T00:00:00Z", 31.0),
        ("2026-04-01T01:00:00+00:00", 36.25),
        ("2026-04-01T02:00:00Z", 42.5),
    ]


def test_fetch_temporal_simplified_representation() -> None:
    """Support ETSI CIM 009 simplified temporal values [[value, observedAt], ...]."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "application/ld+json"},
            json={
                "id": "urn:ngsi-ld:PhotovoltaicDevice:pv-1",
                "type": "PhotovoltaicDevice",
                "powerGeneration": {
                    "type": "Property",
                    "values": [
                        [18.4, "2026-04-01T12:00:00Z"],
                        [5.2, "2026-04-01T09:00:00Z"],
                    ],
                },
            },
        )

    client = NgsiLdClient(
        "http://localhost:1026",
        tenant="campus",
        transport=httpx.MockTransport(handler),
    )
    series = client.fetch_temporal_timeseries(
        entity_id="urn:ngsi-ld:PhotovoltaicDevice:pv-1",
        attribute="powerGeneration",
        start_iso="2026-04-01T00:00:00Z",
        end_iso="2026-04-01T23:59:59Z",
    )
    assert series == [
        ("2026-04-01T09:00:00Z", 5.2),
        ("2026-04-01T12:00:00Z", 18.4),
    ]


def test_query_entities_contract() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["params"] = dict(request.url.params)
        captured["accept"] = request.headers.get("accept")
        return httpx.Response(
            200,
            headers={"content-type": "application/ld+json"},
            json=[
                {"id": "urn:ngsi-ld:Building:1", "type": "Building"},
                {"id": "urn:ngsi-ld:Building:2", "type": "Building"},
            ],
        )

    entities = query_entities(
        "https://orion-ld.example.org",
        entity_type="Building",
        q="floorArea>500",
        limit=50,
        transport=httpx.MockTransport(handler),
    )

    assert captured["path"] == "/ngsi-ld/v1/entities"
    assert captured["params"] == {
        "limit": "50",
        "type": "Building",
        "q": "floorArea>500",
    }
    assert captured["accept"] == "application/ld+json"
    assert len(entities) == 2
    assert entities[0]["id"] == "urn:ngsi-ld:Building:1"


def test_upsert_entities_batch_payload_and_statuses() -> None:
    """Verify POST /ngsi-ld/v1/entityOperations/upsert handles 201, 204, and 207."""
    recorded_bodies: list[Any] = []
    recorded_headers: list[dict[str, str]] = []
    statuses = iter(
        [
            httpx.Response(
                201,
                headers={"content-type": "application/json"},
                json=["urn:ngsi-ld:EnergyCommunity:42", "urn:ngsi-ld:Building:101"],
            ),
            httpx.Response(204),
            httpx.Response(
                207,
                headers={"content-type": "application/json"},
                json={
                    "success": ["urn:ngsi-ld:EnergyCommunity:42"],
                    "errors": [
                        {
                            "entityId": "urn:ngsi-ld:Building:101",
                            "error": {"title": "Invalid attribute"},
                        }
                    ],
                },
            ),
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/ngsi-ld/v1/entityOperations/upsert"
        recorded_headers.append(dict(request.headers))
        recorded_bodies.append(json.loads(request.content.decode("utf-8")))
        return next(statuses)

    bundle = export_environment_to_ngsi_ld(_sample_environment())
    payload_entities = [
        {**e, "@context": bundle["@context"]} for e in bundle["entities"][:2]
    ]
    transport = httpx.MockTransport(handler)

    res_201 = upsert_entities(
        "https://scorpio.example.org",
        payload_entities,
        tenant="digires",
        transport=transport,
    )
    assert res_201["status_code"] == 201
    assert res_201["upserted_count"] == 2
    assert res_201["errors"] == []
    assert recorded_headers[0]["content-type"] == "application/ld+json"
    assert recorded_headers[0]["ngsild-tenant"] == "digires"
    assert len(recorded_bodies[0]) == 2

    res_204 = upsert_entities(
        "https://scorpio.example.org", payload_entities, transport=transport
    )
    assert res_204["status_code"] == 204
    assert res_204["upserted_count"] == 2

    res_207 = upsert_entities(
        "https://scorpio.example.org", payload_entities, transport=transport
    )
    assert res_207["status_code"] == 207
    assert res_207["upserted_count"] == 1
    assert len(res_207["errors"]) == 1


def test_retries_transient_errors_and_never_retries_404() -> None:
    attempts = {"count": 0}

    def flaky_handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] == 1:
            return httpx.Response(503, text="Temporarily unavailable")
        if attempts["count"] == 2:
            return httpx.Response(429, text="Rate limited")
        return httpx.Response(
            200,
            json={
                "id": "urn:ngsi-ld:Building:001",
                "type": "Building",
                "activePower": [
                    {
                        "type": "Property",
                        "value": 10.0,
                        "observedAt": "2026-04-01T00:00:00Z",
                    }
                ],
            },
        )

    series = fetch_temporal_timeseries(
        "https://broker.example.org",
        entity_id="urn:ngsi-ld:Building:001",
        attribute="activePower",
        start_iso="2026-04-01T00:00:00Z",
        end_iso="2026-04-02T00:00:00Z",
        transport=httpx.MockTransport(flaky_handler),
    )
    assert attempts["count"] == 3
    assert series == [("2026-04-01T00:00:00Z", 10.0)]

    # 404 must fail immediately without retries
    not_found_attempts = {"count": 0}

    def not_found_handler(request: httpx.Request) -> httpx.Response:
        not_found_attempts["count"] += 1
        return httpx.Response(404, json={"title": "Resource Not Found"})

    with pytest.raises(NgsiLdError) as exc_info:
        fetch_temporal_timeseries(
            "https://broker.example.org",
            entity_id="urn:ngsi-ld:Building:missing",
            attribute="activePower",
            start_iso="2026-04-01T00:00:00Z",
            end_iso="2026-04-02T00:00:00Z",
            transport=httpx.MockTransport(not_found_handler),
        )
    assert exc_info.value.status_code == 404
    assert not_found_attempts["count"] == 1


def test_timeout_and_500_exhaust_retries() -> None:
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("Broker timed out")

    with pytest.raises(NgsiLdError, match="after 3 attempts"):
        fetch_temporal_timeseries(
            "https://broker.example.org",
            entity_id="urn:ngsi-ld:Building:001",
            attribute="activePower",
            start_iso="2026-04-01T00:00:00Z",
            end_iso="2026-04-02T00:00:00Z",
            transport=httpx.MockTransport(timeout_handler),
        )

    def server_error_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="Internal broker error")

    with pytest.raises(NgsiLdError) as exc_info:
        query_entities(
            "https://broker.example.org",
            transport=httpx.MockTransport(server_error_handler),
        )
    assert exc_info.value.status_code == 500


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "ftp://broker.example.org",
        "file:///etc/passwd",
        "https://user:pass@broker.example.org",
        "http://169.254.169.254/latest/meta-data",
        "http://metadata.google.internal",
        "http://0.0.0.0:1026",
        "https://broker.example.org?foo=bar",
        "https://broker.example.org\r\nX-Injected: true",
    ],
)
def test_validate_broker_url_rejects_unsafe_and_ssrf_targets(bad_url: str) -> None:
    with pytest.raises(NgsiLdConfigError):
        validate_broker_url(bad_url)


def test_rejects_path_traversal_and_malformed_temporal_values() -> None:
    with pytest.raises(NgsiLdConfigError):
        fetch_temporal_timeseries(
            "https://broker.example.org",
            entity_id="../admin",
            attribute="activePower",
            start_iso="2026-04-01T00:00:00Z",
            end_iso="2026-04-02T00:00:00Z",
        )

    with pytest.raises(NgsiLdError, match="non-finite"):
        parse_temporal_observations(
            {
                "activePower": [
                    {
                        "type": "Property",
                        "value": float("nan"),
                        "observedAt": "2026-04-01T00:00:00Z",
                    }
                ]
            },
            "activePower",
        )


def test_round_trip_export_validate_upsert_and_import() -> None:
    """Full ETSI round-trip: export -> validate -> mock broker upsert -> import."""
    original = _sample_environment()
    bundle = export_environment_to_ngsi_ld(original)
    assert validate_ngsi_ld_bundle(bundle) == {"valid": True, "errors": []}

    stored: list[dict[str, Any]] = []

    def broker_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith(
            "/entityOperations/upsert"
        ):
            items = json.loads(request.content.decode("utf-8"))
            stored.extend(items)
            return httpx.Response(
                201,
                headers={"content-type": "application/json"},
                json=[item["id"] for item in items],
            )
        return httpx.Response(404)

    entities_with_ctx = [
        {**e, "@context": bundle["@context"]} for e in bundle["entities"]
    ]
    upsert_res = upsert_entities(
        "https://broker.example.org",
        entities_with_ctx,
        transport=httpx.MockTransport(broker_handler),
    )
    assert upsert_res["upserted_count"] == 4
    assert len(stored) == 4

    rebuilt_bundle = {
        "@context": bundle["@context"],
        "entities": [
            {k: v for k, v in item.items() if k != "@context"} for item in stored
        ],
    }
    service_validation = validate_bundle(rebuilt_bundle)
    assert service_validation["valid"] is True
    assert service_validation["entity_count"] == 4
    assert service_validation["entity_types"] == {
        "Battery": 1,
        "Building": 1,
        "EnergyCommunity": 1,
        "PhotovoltaicDevice": 1,
    }

    restored = import_ngsi_ld_to_environment(rebuilt_bundle)
    assert restored["name"] == "TU/e Living Lab"
    assert restored["grid_export_limit_kw"] == 0.0
    assert len(restored["buildings"]) == 1
    assert len(restored["assets"]) == 2


@pytest.mark.parametrize(
    ("broker_url", "expected"),
    [
        (None, "Bearer server-token"),
        ("http://ORION.lab:80/broker/", "Bearer server-token"),
        ("http://orion.lab/other", None),
        ("http://orion.lab:1026/broker", None),
        ("https://broker.example.org", None),
    ],
)
async def test_only_the_configured_broker_receives_the_server_token(
    monkeypatch: pytest.MonkeyPatch, broker_url: str | None, expected: str | None
) -> None:
    monkeypatch.setattr(settings, "NGSI_LD_BROKER_URL", "http://orion.lab/broker")
    monkeypatch.setattr(settings, "NGSI_LD_AUTH_TOKEN", "server-token")
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"id": "urn:b:1", "type": "Building"})

    await query_broker_temporal(
        cast(User, SimpleNamespace(id=1)),
        broker_url=broker_url,
        entity_id="urn:b:1",
        attribute="activePower",
        start_date="2026-04-01T00:00:00Z",
        end_date="2026-04-02T00:00:00Z",
        transport=httpx.MockTransport(handler),
    )

    (request,) = sent
    assert request.headers.get("authorization") == expected


@pytest.mark.parametrize("configured", [True, False])
def test_only_the_configured_broker_may_be_on_a_private_network(
    monkeypatch: pytest.MonkeyPatch, configured: bool
) -> None:
    monkeypatch.setattr(
        settings, "NGSI_LD_BROKER_URL", "http://orion.lab:1026" if configured else None
    )
    monkeypatch.setattr(settings, "IOE_BASE_URL", None)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_a, **_k: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 0))
        ],
    )
    sent: list[httpx.Request] = []

    def handle(_self: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json=[])

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)

    if configured:
        assert query_entities("http://orion.lab:1026") == []
        assert len(sent) == 1
    else:
        with pytest.raises(NgsiLdConfigError, match="public"):
            query_entities("http://orion.lab:1026")
        assert sent == []


def test_a_broker_redirect_is_an_error_and_is_not_followed() -> None:
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(307, headers={"location": "https://other.example.org/"})

    with pytest.raises(NgsiLdError) as exc_info:
        upsert_entities(
            "https://broker.example.org",
            [{"id": "urn:b:1", "type": "Building"}],
            transport=httpx.MockTransport(handler),
        )

    assert exc_info.value.status_code == 307
    assert len(sent) == 1
