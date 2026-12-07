"""Cross-component conformance tests for site-model validation (Issue #15).

Loads every canonical JSON fixture from ``spec/site-validation-cases/`` and
verifies that ``app.services.calculations.site_validation.validate_site_model``
produces the exact expected issues, severities, target IDs, validity flag, and
deterministic ordering.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.services.calculations.site_validation import validate_site_model

FIXTURES_DIR = Path(__file__).resolve().parents[4] / "spec" / "site-validation-cases"


def _load_fixtures() -> list[dict[str, Any]]:
    fixture_paths = sorted(FIXTURES_DIR.glob("*.json"))
    fixtures: list[dict[str, Any]] = []
    for path in fixture_paths:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        fixtures.append(data)
    return fixtures


def assert_conformance(fixture: dict[str, Any], result: dict[str, Any]) -> None:
    """Assert exact conformance between validator output and a shared fixture."""
    expected_issues: list[dict[str, str]] = fixture["expected_issues"]
    actual_issues: list[dict[str, str]] = result["issues"]

    projected_actual = [
        {
            "code": issue["code"],
            "severity": issue["severity"],
            "target_id": issue["target_id"],
        }
        for issue in actual_issues
    ]

    assert projected_actual == expected_issues, (
        f"Fixture '{fixture['id']}' disagreed:\n"
        f"  expected: {expected_issues}\n"
        f"  actual:   {projected_actual}"
    )

    expected_valid = not any(issue["severity"] == "error" for issue in expected_issues)
    assert result["valid"] is expected_valid, (
        f"Fixture '{fixture['id']}' validity mismatch: "
        f"expected valid={expected_valid}, got valid={result['valid']}"
    )

    sort_keys = [
        (issue["code"], issue["target_id"], issue["severity"])
        for issue in actual_issues
    ]
    assert sort_keys == sorted(sort_keys), (
        f"Fixture '{fixture['id']}' issues are not deterministically sorted"
    )

    for issue in actual_issues:
        assert isinstance(issue.get("message"), str) and issue["message"].strip(), (
            f"Fixture '{fixture['id']}' issue {issue} is missing a non-empty message"
        )


FIXTURES = _load_fixtures()


def test_shared_fixture_corpus_is_populated() -> None:
    assert FIXTURES_DIR.is_dir(), f"Missing shared fixture directory: {FIXTURES_DIR}"
    assert len(FIXTURES) >= 12, (
        f"Expected at least 12 shared fixtures, found {len(FIXTURES)}"
    )


@pytest.mark.parametrize(
    "fixture",
    FIXTURES,
    ids=[fixture["id"] for fixture in FIXTURES],
)
def test_shared_site_validation_conformance(fixture: dict[str, Any]) -> None:
    result = validate_site_model(fixture["site"])
    assert_conformance(fixture, result)


class TestConformanceCheckFailsOnDisagreement:
    """Meta-tests proving the conformance check fails when a component disagrees."""

    def test_fails_when_expected_issue_is_missed(self) -> None:
        fixture = {
            "id": "synthetic-missing",
            "expected_issues": [
                {
                    "code": "SELF_LOOP_CONNECTION",
                    "severity": "error",
                    "target_id": "conn-1",
                }
            ],
        }
        disagreeing_result = {"valid": True, "issues": []}
        with pytest.raises(AssertionError, match="disagreed"):
            assert_conformance(fixture, disagreeing_result)

    def test_fails_when_unexpected_extra_issue_is_emitted(self) -> None:
        fixture = {"id": "synthetic-extra", "expected_issues": []}
        disagreeing_result = {
            "valid": False,
            "issues": [
                {
                    "code": "DANGLING_CONNECTION",
                    "severity": "error",
                    "target_id": "conn-x",
                    "message": "Unexpected error",
                }
            ],
        }
        with pytest.raises(AssertionError, match="disagreed"):
            assert_conformance(fixture, disagreeing_result)

    def test_fails_when_severity_disagrees(self) -> None:
        fixture = {
            "id": "synthetic-severity",
            "expected_issues": [
                {
                    "code": "CONFLICTING_ZERO_EXPORT_PV",
                    "severity": "warning",
                    "target_id": "pv-1",
                }
            ],
        }
        disagreeing_result = {
            "valid": False,
            "issues": [
                {
                    "code": "CONFLICTING_ZERO_EXPORT_PV",
                    "severity": "error",
                    "target_id": "pv-1",
                    "message": "Wrong severity",
                }
            ],
        }
        with pytest.raises(AssertionError, match="disagreed"):
            assert_conformance(fixture, disagreeing_result)

    def test_fails_when_valid_flag_disagrees(self) -> None:
        fixture = {
            "id": "synthetic-valid-flag",
            "expected_issues": [
                {
                    "code": "CONFLICTING_ZERO_EXPORT_PV",
                    "severity": "warning",
                    "target_id": "pv-1",
                }
            ],
        }
        disagreeing_result = {
            "valid": False,
            "issues": [
                {
                    "code": "CONFLICTING_ZERO_EXPORT_PV",
                    "severity": "warning",
                    "target_id": "pv-1",
                    "message": "Warning should not flip valid to False",
                }
            ],
        }
        with pytest.raises(AssertionError, match="validity mismatch"):
            assert_conformance(fixture, disagreeing_result)


class TestSiteValidationEdgeCases:
    def test_empty_site_is_valid(self) -> None:
        result = validate_site_model({})
        assert result == {"valid": True, "issues": []}

    def test_default_site_id_and_synthesized_connection_id(self) -> None:
        result = validate_site_model(
            {
                "assets": [
                    {"id": "load-1", "asset_type": "ELECTRICITY_DEMAND"},
                ],
                "connections": [
                    {
                        "source_id": "load-1",
                        "target_id": "load-1",
                        "carrier": "electricity",
                    }
                ],
            }
        )
        assert result["valid"] is False
        assert [(i["code"], i["target_id"]) for i in result["issues"]] == [
            ("MISSING_ELECTRIC_SUPPLY", "site"),
            ("SELF_LOOP_CONNECTION", "load-1->load-1:electricity"),
        ]

    def test_zero_export_pv_with_battery_or_curtailment_has_no_warning(self) -> None:
        with_battery = validate_site_model(
            {
                "id": "befo-with-bess",
                "grid_export_limit_kw": 0,
                "assets": [
                    {"id": "grid-1", "asset_type": "GRID"},
                    {
                        "id": "pv-1",
                        "asset_type": "SOLAR_PV",
                        "capacity_kw": 168,
                        "curtailment_allowed": False,
                    },
                    {
                        "id": "bess-1",
                        "asset_type": "BATTERY",
                        "capacity_kw": 50,
                        "storage_kwh": 100,
                    },
                ],
                "connections": [],
            }
        )
        assert with_battery == {"valid": True, "issues": []}

        with_curtailment = validate_site_model(
            {
                "id": "befo-curtailable",
                "grid_export_limit_kw": 0,
                "assets": [
                    {"id": "grid-1", "asset_type": "GRID"},
                    {
                        "id": "pv-1",
                        "asset_type": "SOLAR_PV",
                        "capacity_kw": 168,
                        "curtailment_allowed": True,
                    },
                ],
                "connections": [],
            }
        )
        assert with_curtailment == {"valid": True, "issues": []}

    def test_additional_parameter_bounds(self) -> None:
        result = validate_site_model(
            {
                "id": "edge-params",
                "assets": [
                    {
                        "id": "grid-bad",
                        "asset_type": "GRID",
                        "capacity_kw": -5,
                        "storage_kwh": 0,
                    },
                    {
                        "id": "hp-high-cop",
                        "asset_type": "HEAT_PUMP",
                        "capacity_kw": 50,
                        "cop": 9.5,
                    },
                    {
                        "id": "chp-bad-parts",
                        "asset_type": "CHP",
                        "capacity_kw": 100,
                        "efficiency": 0,
                        "electric_efficiency": -0.2,
                        "thermal_efficiency": 1.2,
                    },
                    {
                        "id": "bess-low-init",
                        "asset_type": "BATTERY",
                        "capacity_kw": 50,
                        "storage_kwh": 100,
                        "min_soc": 0.2,
                        "max_soc": 0.8,
                        "initial_soc": 0.1,
                    },
                    {
                        "id": "bus-invalid-carrier",
                        "asset_type": "BUS",
                        "carrier": "steam",
                    },
                    {"id": "pv-ok", "asset_type": "SOLAR_PV", "capacity_kw": 10},
                ],
                "connections": [
                    {
                        "id": "conn-bad-bus",
                        "source_id": "pv-ok",
                        "target_id": "bus-invalid-carrier",
                        "carrier": "electricity",
                    }
                ],
            }
        )
        assert result["valid"] is False
        assert [(i["code"], i["target_id"]) for i in result["issues"]] == [
            ("CARRIER_MISMATCH", "conn-bad-bus"),
            ("CONFLICTING_SOC_BOUNDS", "bess-low-init"),
            ("INVALID_CAPACITY", "grid-bad"),
            ("INVALID_EFFICIENCY", "chp-bad-parts"),
            ("INVALID_EFFICIENCY", "hp-high-cop"),
        ]

    def test_null_ids_and_carriers_coerce_to_empty_string_for_ts_parity(self) -> None:
        null_and_omitted = validate_site_model(
            {
                "id": None,
                "assets": [
                    {"id": None, "asset_type": None},
                    {"asset_type": "GRID"},
                ],
                "connections": [
                    {
                        "id": None,
                        "source_id": None,
                        "target_id": None,
                        "carrier": None,
                    },
                    {},
                ],
            }
        )
        assert null_and_omitted["valid"] is False
        assert [(i["code"], i["target_id"]) for i in null_and_omitted["issues"]] == [
            ("CARRIER_MISMATCH", "->:"),
            ("CARRIER_MISMATCH", "->:"),
            ("DUPLICATE_ASSET_ID", ""),
            ("DUPLICATE_CONNECTION", "->:"),
            ("INVALID_ASSET_TYPE", ""),
            ("SELF_LOOP_CONNECTION", "->:"),
            ("SELF_LOOP_CONNECTION", "->:"),
        ]
        for issue in null_and_omitted["issues"]:
            assert "None" not in issue["target_id"]
            assert "None" not in issue["message"]

        dangling_null = validate_site_model(
            {
                "id": "null-conn-site",
                "assets": [{"id": "grid-1", "asset_type": "GRID"}],
                "connections": [
                    {
                        "source_id": None,
                        "target_id": "grid-1",
                        "carrier": None,
                    }
                ],
            }
        )
        assert dangling_null["valid"] is False
        assert [(i["code"], i["target_id"]) for i in dangling_null["issues"]] == [
            ("CARRIER_MISMATCH", "->grid-1:"),
            ("DANGLING_CONNECTION", "->grid-1:"),
        ]
        for issue in dangling_null["issues"]:
            assert "None" not in issue["target_id"]
            assert "None" not in issue["message"]
