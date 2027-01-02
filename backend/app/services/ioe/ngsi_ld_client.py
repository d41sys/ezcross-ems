"""ETSI GS CIM 009 v1.8 NGSI-LD Context Broker HTTP client.

Provides synchronous HTTP operations (via ``httpx``) against an ETSI NGSI-LD
v1.8 Context Broker such as FIWARE Orion-LD, Scorpio, or Stellio:

* Temporal entity telemetry retrieval:
  ``GET /ngsi-ld/v1/temporal/entities/{entity_id}``
* Entity discovery / query:
  ``GET /ngsi-ld/v1/entities``
* Batch entity upsert:
  ``POST /ngsi-ld/v1/entityOperations/upsert``

Security & reliability invariants:
* Strict broker URL validation (HTTP/HTTPS only, rejects control characters,
  embedded credentials, and cloud-metadata / link-local SSRF targets).
* The configured broker may be on a private network. Any other broker must
  resolve to a public address, and never receives the configured token.
* Redirects are not followed.
* Retries only transient transport failures, HTTP 429, and HTTP 5xx responses
  (bounded to ``_MAX_RETRIES`` attempts).
* Never invents synthetic observations; network, protocol, and payload errors
  raise ``NgsiLdError`` (or ``NgsiLdConfigError`` for configuration/input errors).
"""

from __future__ import annotations

import ipaddress
import math
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from app.core.config import settings
from app.core.outbound import BlockedAddressError, CheckedTransport

_MAX_RETRIES = 3
_LD_JSON_MEDIA_TYPE = "application/ld+json"
_JSON_MEDIA_TYPE = "application/json"

_BLOCKED_METADATA_HOSTS: frozenset[str] = frozenset(
    {
        "metadata.google.internal",
        "metadata.goog",
        "metadata",
        "instance-data",
    }
)


class NgsiLdError(RuntimeError):
    """Raised when an NGSI-LD Context Broker request or response fails."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class NgsiLdConfigError(NgsiLdError):
    """Raised when NGSI-LD broker configuration or request parameters are invalid."""


def _is_retryable_status(status_code: int) -> bool:
    return status_code == 429 or status_code >= 500


def _validate_header_token(name: str, value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise NgsiLdConfigError(f"Invalid {name}: expected string")
    stripped = value.strip()
    if not stripped:
        return None
    if any(ord(ch) < 32 or ch in "\r\n" for ch in stripped):
        raise NgsiLdConfigError(f"Invalid {name}: must not contain control characters")
    return stripped


def validate_broker_url(broker_url: str) -> str:
    """Validate and normalize an NGSI-LD Context Broker base URL.

    Allows ``http://`` and ``https://`` URLs while rejecting unsafe schemes,
    embedded credentials, control characters, unspecified addresses, and
    link-local / cloud metadata SSRF targets (``169.254.0.0/16``, ``fe80::/10``,
    ``metadata.google.internal``).

    Returns:
        Normalized base URL with trailing slash stripped.

    Raises:
        NgsiLdConfigError: If the URL is malformed or disallowed.
    """
    if not isinstance(broker_url, str) or not broker_url.strip():
        raise NgsiLdConfigError("NGSI-LD broker_url must be a non-empty HTTP(S) URL")

    stripped = broker_url.strip()
    if any(ch.isspace() or ord(ch) < 32 for ch in stripped):
        raise NgsiLdConfigError(
            "NGSI-LD broker_url must not contain whitespace or control characters"
        )
    if "${" in stripped or "}" in stripped:
        raise NgsiLdConfigError(
            "NGSI-LD broker_url must be a concrete URL, not an unresolved placeholder"
        )

    parsed = urlparse(stripped)
    if parsed.scheme not in {"http", "https"}:
        raise NgsiLdConfigError(
            f"Unsupported NGSI-LD broker_url scheme {parsed.scheme!r}; only http and https are allowed"
        )
    if parsed.username is not None or parsed.password is not None:
        raise NgsiLdConfigError(
            "NGSI-LD broker_url must not contain embedded credentials; use auth_token instead"
        )
    if parsed.query or parsed.fragment or parsed.params:
        raise NgsiLdConfigError(
            "NGSI-LD broker_url must be a base URL without query parameters or fragments"
        )

    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise NgsiLdConfigError("NGSI-LD broker_url must include a valid hostname")

    try:
        _ = parsed.port
        httpx.URL(stripped)
    except (ValueError, httpx.InvalidURL) as exc:
        raise NgsiLdConfigError(
            f"NGSI-LD broker_url has an invalid host or port: {stripped!r}"
        ) from exc

    if hostname in _BLOCKED_METADATA_HOSTS or hostname.endswith(".internal"):
        raise NgsiLdConfigError(
            f"NGSI-LD broker_url host {hostname!r} is blocked by SSRF policy"
        )

    try:
        ip_obj = ipaddress.ip_address(hostname)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        if ip_obj.is_link_local or ip_obj.is_unspecified or ip_obj.is_multicast:
            raise NgsiLdConfigError(
                f"NGSI-LD broker_url IP {hostname!r} is blocked by SSRF policy"
            )

    return stripped.rstrip("/")


def is_configured_broker(broker_url: str) -> bool:
    """Return whether ``broker_url`` is the broker the administrator configured."""
    configured = settings.NGSI_LD_BROKER_URL or settings.IOE_BASE_URL
    return configured is not None and (
        httpx.URL(validate_broker_url(broker_url)) == httpx.URL(configured.rstrip("/"))
    )


def broker_auth_token(broker_url: str) -> str | None:
    """Return the configured token for the configured broker, else ``None``."""
    return settings.NGSI_LD_AUTH_TOKEN if is_configured_broker(broker_url) else None


def _validate_entity_id(entity_id: str) -> str:
    if not isinstance(entity_id, str) or not entity_id.strip():
        raise NgsiLdConfigError("entity_id must be a non-empty string")
    cleaned = entity_id.strip()
    if any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise NgsiLdConfigError(
            "entity_id must not contain whitespace or control characters"
        )
    if (
        ".." in cleaned
        or "/" in cleaned
        or "\\" in cleaned
        or "?" in cleaned
        or "#" in cleaned
    ):
        raise NgsiLdConfigError(
            f"entity_id {cleaned!r} contains disallowed path or query characters"
        )
    return cleaned


def _validate_attribute(attribute: str) -> str:
    if not isinstance(attribute, str) or not attribute.strip():
        raise NgsiLdConfigError("attribute must be a non-empty string")
    cleaned = attribute.strip()
    if any(ch.isspace() or ord(ch) < 32 for ch in cleaned) or "," in cleaned:
        raise NgsiLdConfigError(
            f"attribute {cleaned!r} must be a single valid NGSI-LD attribute name"
        )
    return cleaned


def _parse_iso_timestamp(raw: Any, *, label: str) -> tuple[str, datetime]:
    if not isinstance(raw, str) or not raw.strip():
        raise NgsiLdError(
            f"Invalid {label}: expected non-empty ISO-8601 timestamp string"
        )
    text = raw.strip()
    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise NgsiLdError(f"Invalid {label} ISO-8601 timestamp: {raw!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    else:
        parsed = parsed.astimezone(UTC)
    return text, parsed


def _validate_time_window(start_iso: str, end_iso: str) -> tuple[str, str]:
    try:
        start_text, start_dt = _parse_iso_timestamp(start_iso, label="start_iso")
        end_text, end_dt = _parse_iso_timestamp(end_iso, label="end_iso")
    except NgsiLdError as exc:
        raise NgsiLdConfigError(str(exc)) from exc
    if start_dt >= end_dt:
        raise NgsiLdConfigError("start_iso must be strictly before end_iso")
    return start_text, end_text


def _coerce_finite_observation_value(raw: Any, *, attribute: str, index: int) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise NgsiLdError(
            f"NGSI-LD attribute {attribute!r} entry {index} has non-numeric value: {raw!r}"
        )
    val = float(raw)
    if not math.isfinite(val):
        raise NgsiLdError(
            f"NGSI-LD attribute {attribute!r} entry {index} has non-finite value: {raw!r}"
        )
    return val


def _build_headers(
    *,
    tenant: str | None = None,
    auth_token: str | None = None,
    content_type: str | None = None,
) -> dict[str, str]:
    headers: dict[str, str] = {"Accept": _LD_JSON_MEDIA_TYPE}
    if content_type is not None:
        headers["Content-Type"] = content_type
    clean_tenant = _validate_header_token("tenant", tenant)
    if clean_tenant is not None:
        headers["NGSILD-Tenant"] = clean_tenant
    clean_token = _validate_header_token("auth_token", auth_token)
    if clean_token is not None:
        headers["Authorization"] = f"Bearer {clean_token}"
    return headers


def _execute_request(
    method: str,
    base_url: str,
    path: str,
    *,
    headers: dict[str, str],
    params: dict[str, str | int] | None = None,
    json_body: Any = None,
    timeout: float | None = None,
    transport: httpx.BaseTransport | None = None,
) -> httpx.Response:
    """Execute an HTTP request against the NGSI-LD broker with bounded transient retries."""
    effective_timeout = (
        settings.NGSI_LD_TIMEOUT_SECONDS if timeout is None else float(timeout)
    )
    if not math.isfinite(effective_timeout) or effective_timeout <= 0.0:
        raise NgsiLdConfigError("timeout must be a positive finite number")

    last_error: Exception | None = None
    last_status: int | None = None

    if transport is None and not is_configured_broker(base_url):
        transport = CheckedTransport()

    with httpx.Client(
        timeout=effective_timeout, transport=transport, follow_redirects=False
    ) as client:
        for _attempt in range(_MAX_RETRIES):
            try:
                response = client.request(
                    method,
                    f"{base_url}{path}",
                    headers=headers,
                    params=params,
                    json=json_body,
                )
            except BlockedAddressError as exc:
                raise NgsiLdConfigError(f"NGSI-LD broker_url: {exc}") from exc
            except httpx.TransportError as exc:
                last_error = exc
                continue
            except httpx.HTTPError as exc:
                raise NgsiLdError(f"NGSI-LD broker request failed: {exc}") from exc

            if _is_retryable_status(response.status_code):
                last_status = response.status_code
                last_error = httpx.HTTPStatusError(
                    f"HTTP {response.status_code}",
                    request=response.request,
                    response=response,
                )
                continue

            if response.status_code >= 300:
                detail_snippet = response.text[:250].strip()
                raise NgsiLdError(
                    f"NGSI-LD broker returned HTTP {response.status_code}"
                    + (f": {detail_snippet}" if detail_snippet else ""),
                    status_code=response.status_code,
                )
            return response

    raise NgsiLdError(
        f"NGSI-LD broker request failed after {_MAX_RETRIES} attempts: {last_error}",
        status_code=last_status,
    ) from last_error


def parse_temporal_observations(
    payload: dict[str, Any],
    attribute: str,
) -> list[tuple[str, float]]:
    """Parse ETSI GS CIM 009 temporal entity payload into sorted ``(timestamp_iso, value)`` pairs.

    Supports:
    1. Normalized temporal Property instances:
       ``[{"type": "Property", "value": 12.5, "observedAt": "2026-04-01T00:00:00Z"}, ...]``
       (as well as a single Property dict).
    2. Simplified temporal representation (``options=temporalValues``):
       ``{"type": "Property", "values": [[12.5, "2026-04-01T00:00:00Z"], ...]}``.

    Returns:
        Chronologically sorted list of ``(timestamp_iso, float_value)`` pairs.
    """
    if not isinstance(payload, dict):
        raise NgsiLdError("NGSI-LD temporal response must be a JSON object")

    raw_attr = payload.get(attribute)
    if raw_attr is None:
        return []

    parsed_entries: list[tuple[datetime, str, float]] = []

    if isinstance(raw_attr, dict):
        attr_type = raw_attr.get("type")
        if attr_type is not None and attr_type != "Property":
            raise NgsiLdError(
                f"NGSI-LD attribute {attribute!r} must have type 'Property', got {attr_type!r}"
            )
        if "values" in raw_attr:
            raw_values = raw_attr["values"]
            if not isinstance(raw_values, list):
                raise NgsiLdError(
                    f"NGSI-LD simplified attribute {attribute!r} 'values' must be a list"
                )
            for idx, pair in enumerate(raw_values):
                if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                    raise NgsiLdError(
                        f"NGSI-LD simplified attribute {attribute!r} entry {idx} "
                        "must be a [value, timestamp] pair"
                    )
                val = _coerce_finite_observation_value(
                    pair[0], attribute=attribute, index=idx
                )
                ts_str, ts_dt = _parse_iso_timestamp(
                    pair[1], label=f"{attribute}.values[{idx}][1]"
                )
                parsed_entries.append((ts_dt, ts_str, val))
        else:
            instances: list[Any] = [raw_attr]
            for idx, inst in enumerate(instances):
                ts_raw = inst.get("observedAt") or inst.get("modifiedAt")
                ts_str, ts_dt = _parse_iso_timestamp(
                    ts_raw, label=f"{attribute}[{idx}].observedAt"
                )
                val = _coerce_finite_observation_value(
                    inst.get("value"), attribute=attribute, index=idx
                )
                parsed_entries.append((ts_dt, ts_str, val))
    elif isinstance(raw_attr, list):
        for idx, inst in enumerate(raw_attr):
            if not isinstance(inst, dict):
                raise NgsiLdError(
                    f"NGSI-LD temporal attribute {attribute!r} entry {idx} must be an object"
                )
            attr_type = inst.get("type")
            if attr_type is not None and attr_type != "Property":
                raise NgsiLdError(
                    f"NGSI-LD temporal attribute {attribute!r} entry {idx} "
                    f"must have type 'Property', got {attr_type!r}"
                )
            ts_raw = inst.get("observedAt") or inst.get("modifiedAt")
            ts_str, ts_dt = _parse_iso_timestamp(
                ts_raw, label=f"{attribute}[{idx}].observedAt"
            )
            val = _coerce_finite_observation_value(
                inst.get("value"), attribute=attribute, index=idx
            )
            parsed_entries.append((ts_dt, ts_str, val))
    else:
        raise NgsiLdError(
            f"NGSI-LD temporal attribute {attribute!r} must be a list or Property object"
        )

    parsed_entries.sort(key=lambda item: item[0])
    return [(ts_str, val) for _dt, ts_str, val in parsed_entries]


def fetch_temporal_timeseries(
    broker_url: str,
    *,
    entity_id: str,
    attribute: str,
    start_iso: str,
    end_iso: str,
    tenant: str | None = None,
    auth_token: str | None = None,
    timeout: float | None = None,
    transport: httpx.BaseTransport | None = None,
) -> list[tuple[str, float]]:
    """Fetch chronological temporal observations for one NGSI-LD entity attribute.

    Calls:
    ``GET {broker_url}/ngsi-ld/v1/temporal/entities/{entity_id}?timerel=between&timeAt={start}&endTimeAt={end}&attrs={attribute}``
    """
    base_url = validate_broker_url(broker_url)
    clean_entity_id = _validate_entity_id(entity_id)
    clean_attribute = _validate_attribute(attribute)
    start_text, end_text = _validate_time_window(start_iso, end_iso)

    encoded_entity_id = quote(clean_entity_id, safe=":")
    path = f"/ngsi-ld/v1/temporal/entities/{encoded_entity_id}"
    params: dict[str, str | int] = {
        "timerel": "between",
        "timeAt": start_text,
        "endTimeAt": end_text,
        "attrs": clean_attribute,
    }
    headers = _build_headers(tenant=tenant, auth_token=auth_token)

    response = _execute_request(
        "GET",
        base_url,
        path,
        headers=headers,
        params=params,
        timeout=timeout,
        transport=transport,
    )
    try:
        payload = response.json()
    except ValueError as exc:
        raise NgsiLdError(f"NGSI-LD broker returned invalid JSON: {exc}") from exc

    if not isinstance(payload, dict):
        raise NgsiLdError(
            "NGSI-LD temporal endpoint returned a non-object JSON payload"
        )

    return parse_temporal_observations(payload, clean_attribute)


def query_entities(
    broker_url: str,
    *,
    entity_type: str | None = None,
    q: str | None = None,
    tenant: str | None = None,
    auth_token: str | None = None,
    limit: int = 100,
    timeout: float | None = None,
    transport: httpx.BaseTransport | None = None,
) -> list[dict[str, Any]]:
    """Query NGSI-LD entities from ``GET {broker_url}/ngsi-ld/v1/entities``."""
    base_url = validate_broker_url(broker_url)
    if (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or not (1 <= limit <= 1000)
    ):
        raise NgsiLdConfigError("limit must be an integer between 1 and 1000")

    params: dict[str, str | int] = {"limit": limit}
    if entity_type is not None:
        clean_type = entity_type.strip()
        if clean_type:
            params["type"] = clean_type
    if q is not None:
        clean_q = q.strip()
        if clean_q:
            params["q"] = clean_q

    path = "/ngsi-ld/v1/entities"
    headers = _build_headers(tenant=tenant, auth_token=auth_token)
    response = _execute_request(
        "GET",
        base_url,
        path,
        headers=headers,
        params=params,
        timeout=timeout,
        transport=transport,
    )
    try:
        payload = response.json()
    except ValueError as exc:
        raise NgsiLdError(f"NGSI-LD broker returned invalid JSON: {exc}") from exc

    if not isinstance(payload, list) or not all(
        isinstance(item, dict) for item in payload
    ):
        raise NgsiLdError("NGSI-LD entities endpoint returned a non-list JSON payload")

    return payload


def upsert_entities(
    broker_url: str,
    entities: list[dict[str, Any]],
    *,
    tenant: str | None = None,
    auth_token: str | None = None,
    timeout: float | None = None,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Batch upsert NGSI-LD entities via ``POST {broker_url}/ngsi-ld/v1/entityOperations/upsert``."""
    base_url = validate_broker_url(broker_url)
    if (
        not isinstance(entities, list)
        or not entities
        or not all(isinstance(entity, dict) for entity in entities)
    ):
        raise NgsiLdConfigError(
            "entities must be a non-empty list of NGSI-LD entity dicts"
        )

    path = "/ngsi-ld/v1/entityOperations/upsert"
    headers = _build_headers(
        tenant=tenant,
        auth_token=auth_token,
        content_type=_LD_JSON_MEDIA_TYPE,
    )
    response = _execute_request(
        "POST",
        base_url,
        path,
        headers=headers,
        json_body=entities,
        timeout=timeout,
        transport=transport,
    )

    entity_ids = [str(entity.get("id", "")) for entity in entities if entity.get("id")]
    created_ids: list[str] = []
    errors: list[dict[str, Any]] = []

    if response.status_code == 204 or not response.content:
        upserted_count = len(entities)
    else:
        content_type = response.headers.get("content-type", "")
        if (
            _JSON_MEDIA_TYPE in content_type
            or _LD_JSON_MEDIA_TYPE in content_type
            or response.text.strip()
        ):
            try:
                body = response.json()
            except ValueError as exc:
                raise NgsiLdError(
                    f"NGSI-LD upsert response returned invalid JSON: {exc}",
                    status_code=response.status_code,
                ) from exc
            if isinstance(body, list):
                created_ids = [str(item) for item in body]
                upserted_count = len(created_ids) or len(entities)
            elif isinstance(body, dict):
                raw_success = body.get("success")
                raw_errors = body.get("errors")
                if isinstance(raw_success, list):
                    created_ids = [str(item) for item in raw_success]
                    upserted_count = len(created_ids)
                else:
                    upserted_count = len(entities)
                if isinstance(raw_errors, list):
                    errors = [
                        item if isinstance(item, dict) else {"detail": str(item)}
                        for item in raw_errors
                    ]
            else:
                upserted_count = len(entities)
        else:
            upserted_count = len(entities)

    return {
        "status_code": response.status_code,
        "upserted_count": upserted_count,
        "created_ids": created_ids,
        "entity_ids": entity_ids,
        "errors": errors,
    }


class NgsiLdClient:
    """Stateful wrapper around the ETSI GS CIM 009 NGSI-LD HTTP broker operations."""

    def __init__(
        self,
        broker_url: str,
        *,
        tenant: str | None = None,
        auth_token: str | None = None,
        timeout: float | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.broker_url = validate_broker_url(broker_url)
        self.tenant = _validate_header_token("tenant", tenant)
        self.auth_token = _validate_header_token("auth_token", auth_token)
        self.timeout = timeout
        self.transport = transport

    def fetch_temporal_timeseries(
        self,
        *,
        entity_id: str,
        attribute: str,
        start_iso: str,
        end_iso: str,
    ) -> list[tuple[str, float]]:
        return fetch_temporal_timeseries(
            self.broker_url,
            entity_id=entity_id,
            attribute=attribute,
            start_iso=start_iso,
            end_iso=end_iso,
            tenant=self.tenant,
            auth_token=self.auth_token,
            timeout=self.timeout,
            transport=self.transport,
        )

    def query_entities(
        self,
        *,
        entity_type: str | None = None,
        q: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        return query_entities(
            self.broker_url,
            entity_type=entity_type,
            q=q,
            tenant=self.tenant,
            auth_token=self.auth_token,
            limit=limit,
            timeout=self.timeout,
            transport=self.transport,
        )

    def upsert_entities(self, entities: list[dict[str, Any]]) -> dict[str, Any]:
        return upsert_entities(
            self.broker_url,
            entities,
            tenant=self.tenant,
            auth_token=self.auth_token,
            timeout=self.timeout,
            transport=self.transport,
        )
