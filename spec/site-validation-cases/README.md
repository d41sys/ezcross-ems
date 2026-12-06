# Shared Site-Model Validation Specification & Conformance Fixtures

This directory is the canonical source of truth for DigiRES / ezcross-ems site-model validation rules and cross-component conformance fixtures (Issue #15).

Every component that validates site models MUST run all `*.json` fixtures in this directory in its automated test suite and produce identical results:

- **Backend (API & Algorithm Providers):** `backend/app/services/calculations/site_validation.py` (`validate_site_model`)
- **Frontend (Workbench UI):** `frontend/lib/site-validation.ts` (`validateSiteModel`)
- **Agent Harness:** `harness/packages/ezc-harness/src/ems/site-validation.ts` (`validateSiteModel`)

---

## Site Model Input Schema

```json
{
  "id": "optional-site-id",
  "grid_export_limit_kw": 100,
  "assets": [
    {
      "id": "pv-1",
      "asset_type": "SOLAR_PV",
      "name": "Rooftop PV",
      "capacity_kw": 61.0,
      "storage_kwh": null,
      "efficiency": 0.95,
      "cop": null,
      "electric_efficiency": null,
      "thermal_efficiency": null,
      "min_soc": null,
      "max_soc": null,
      "initial_soc": null,
      "curtailment_allowed": true,
      "carrier": null
    }
  ],
  "connections": [
    {
      "id": "conn-1",
      "source_id": "pv-1",
      "target_id": "bus-el",
      "carrier": "electricity"
    }
  ]
}
```

- `site.id` is optional and defaults to `"site"` when reporting site-level issues.
- `connection.id` is optional and defaults to `"{source_id}->{target_id}:{carrier}"`.

## Canonical Asset Types & Supported Carriers

| Asset Type | Supported Carriers | Requires `capacity_kw > 0` | Requires `storage_kwh > 0` | Role |
|---|---|---|---|---|
| `SOLAR_PV` | `electricity` | Yes | No | Electric supply |
| `SOLAR_THERMAL` | `heat` | Yes | No | Heat supply |
| `BATTERY` | `electricity` | Yes | Yes | Electric supply & storage |
| `EV_CHARGER` | `electricity` | Yes | No | Electric load |
| `HEAT_PUMP` | `electricity`, `heat` | Yes | No | Electric load & heat supply |
| `THERMAL_STORAGE` | `heat` | Yes | Yes | Heat supply & storage |
| `BOILER` | `heat` | Yes | No | Heat supply |
| `CHP` | `electricity`, `heat` | Yes | No | Electric & heat supply |
| `P2X` | `electricity`, `heat` | Yes | No | Sector coupling |
| `GRID` | `electricity` | Optional (`> 0` if set) | No | Electric supply |
| `ELECTRICITY_DEMAND` | `electricity` | Optional (`> 0` if set) | No | Electric load |
| `HEAT_DEMAND` | `heat` | Optional (`> 0` if set) | No | Heat load |
| `BUS` | `asset.carrier` if set, else `electricity`, `heat` | Optional (`> 0` if set) | No | Distribution bus |

Valid connection carriers: `"electricity"`, `"heat"`.

---

## Validation Rule Catalog

| Code | Severity | Target ID | Trigger Condition |
|---|---|---|---|
| `DUPLICATE_ASSET_ID` | `error` | `<asset.id>` | Two or more assets share the same `id` (emitted once per duplicate ID). |
| `INVALID_ASSET_TYPE` | `error` | `<asset.id>` | `asset_type` is missing or not in the canonical 13 asset types above. |
| `INVALID_CAPACITY` | `error` | `<asset.id>` | Required `capacity_kw` is missing or `<= 0` (or optional `capacity_kw` is `<= 0`), OR required `storage_kwh` for `BATTERY`/`THERMAL_STORAGE` is missing or `<= 0` (or optional `storage_kwh` is `<= 0`). |
| `INVALID_EFFICIENCY` | `error` | `<asset.id>` | For non-`HEAT_PUMP` assets: `efficiency <= 0` or `efficiency > 1`. For `HEAT_PUMP`: `cop <= 1` or `cop > 8`. For `CHP`: `electric_efficiency` or `thermal_efficiency` outside `(0, 1]`, or `electric_efficiency + thermal_efficiency > 1`. |
| `CONFLICTING_SOC_BOUNDS` | `error` | `<asset.id>` | Any of `min_soc`, `max_soc`, `initial_soc` is outside `[0, 1]`, OR `min_soc > max_soc`, OR `initial_soc` is outside `[effective_min, effective_max]` (where missing bounds default to `0.0` / `1.0`). |
| `DANGLING_CONNECTION` | `error` | `<conn.id>` | Connection `source_id` or `target_id` does not reference an asset ID in `site.assets`. |
| `SELF_LOOP_CONNECTION` | `error` | `<conn.id>` | Connection `source_id == target_id`. |
| `DUPLICATE_CONNECTION` | `error` | `<conn.id>` | Subsequent connection sharing the same undirected endpoint pair and carrier `(min(source_id, target_id), max(source_id, target_id), carrier)`. |
| `CARRIER_MISMATCH` | `error` | `<conn.id>` | Connection `carrier` is not a valid carrier (`electricity` or `heat`) OR is not supported by both `source_id` and `target_id` asset types (checked when both endpoints exist and have valid asset types). |
| `MISSING_ELECTRIC_SUPPLY` | `error` | `<site.id>` | Site has at least one electric load (`ELECTRICITY_DEMAND`, `EV_CHARGER`, `HEAT_PUMP`) and zero electric supply (`GRID`, `SOLAR_PV`, `CHP`, `BATTERY`). |
| `MISSING_HEAT_SUPPLY` | `error` | `<site.id>` | Site has at least one `HEAT_DEMAND` and zero heat supply (`HEAT_PUMP`, `BOILER`, `CHP`, `SOLAR_THERMAL`, `THERMAL_STORAGE`). |
| `CONFLICTING_ZERO_EXPORT_PV` | `warning` | `<pv_asset.id>` | Site has `grid_export_limit_kw == 0`, no `BATTERY` asset is present, and a `SOLAR_PV` asset explicitly sets `curtailment_allowed: false`. |

---

## Output Contract & Deterministic Ordering

Every implementation returns:

```json
{
  "valid": true,
  "issues": [
    {
      "code": "CONFLICTING_ZERO_EXPORT_PV",
      "severity": "warning",
      "target_id": "pv-befo",
      "message": "Human-readable diagnostic message"
    }
  ]
}
```

- `valid` is `true` if and only if zero issues have `severity == "error"` (warnings alone keep `valid: true`).
- `issues` MUST be sorted deterministically in ascending lexicographical (Unicode code point / ASCII) order by `(code, target_id, severity)`.

## Conformance Fixture Format

Each `*.json` file in this directory has:

```json
{
  "id": "01-valid-office-microgrid",
  "description": "What this scenario tests",
  "site": { ... },
  "expected_issues": [
    {
      "code": "ISSUE_CODE",
      "severity": "error",
      "target_id": "entity-id"
    }
  ]
}
```
