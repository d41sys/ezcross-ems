"""Unit and integration tests for OpenADR 3.0 DOE & High-X-of-Y CBL M&V engine."""

from __future__ import annotations

import ast
import math
from pathlib import Path
from typing import Any

import pytest

from app.services.calculations.openadr3_dr import (
    compute_high_x_of_y_cbl,
    enforce_dynamic_operating_envelope,
    evaluate_openadr3_dr_study,
    resolve_openadr3_events,
    settle_dr_event_mv,
)

MODULE_PATH = (
    Path(__file__).resolve().parents[3]
    / "app"
    / "services"
    / "calculations"
    / "openadr3_dr.py"
)


# ---------------------------------------------------------------------------
# AST stdlib purity test
# ---------------------------------------------------------------------------
def test_openadr3_dr_module_uses_allowed_stdlib_only() -> None:
    """Verify strict AGENTS.md purity: only allowed pure stdlib modules imported."""
    allowed_imports = {"__future__", "math", "collections.abc", "typing"}
    tree = ast.parse(MODULE_PATH.read_text(encoding="utf-8"))

    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "Relative imports are forbidden in pure module"
            assert node.module is not None
            imported.add(node.module)

    assert imported <= allowed_imports, (
        f"Disallowed imports: {imported - allowed_imports}"
    )
    assert "math" in imported


# ---------------------------------------------------------------------------
# 1. OpenADR 3.0 Event & Payload Resolver tests
# ---------------------------------------------------------------------------
class TestResolveOpenADR3Events:
    def test_priority_tiebreak_opt_out_and_all_signal_types(self) -> None:
        result = resolve_openadr3_events(
            {
                "horizon": 6,
                "dt_hours": 0.25,
                "envelope_conflict_mode": "conservative_min",
                "events": [
                    {
                        "event_id": "evt-b",
                        "program_id": "prog-dr",
                        "priority": 1,
                        "opt_state": "opt_in",
                        "intervals": [
                            {
                                "start_step": 1,
                                "end_step": 4,
                                "payloads": [
                                    {"type": "LOAD_DISPATCH", "values": [80.0]},
                                    {"type": "PRICE", "values": [-0.05, 0.10, 0.25]},
                                    {"type": "GHG", "values": [0.35]},
                                ],
                            }
                        ],
                    },
                    {
                        "event_id": "evt-a",
                        "program_id": "prog-dr",
                        "priority": 1,  # Same priority as evt-b -> deterministic tie-break: evt-a wins
                        "intervals": [
                            {
                                "start_step": 2,
                                "end_step": 4,
                                "payloads": [
                                    {"type": "LOAD_DISPATCH", "values": [60.0]},
                                ],
                            }
                        ],
                    },
                    {
                        "event_id": "evt-urgent",
                        "program_id": "prog-dso",
                        "priority": 0,  # Highest priority (0 < 1 < None)
                        "intervals": [
                            {
                                "start_step": 3,
                                "end_step": 5,
                                "payloads": [
                                    {"type": "LOAD_DISPATCH", "values": [40.0]},
                                ],
                            }
                        ],
                    },
                    {
                        "event_id": "evt-low",
                        "program_id": "prog-low",
                        "priority": None,  # Lowest priority
                        "intervals": [
                            {
                                "start_step": 0,
                                "end_step": 6,
                                "payloads": [
                                    {"type": "LOAD_DISPATCH", "values": [120.0]},
                                ],
                            }
                        ],
                    },
                    {
                        "event_id": "evt-opted-out",
                        "program_id": "prog-optout",
                        "priority": 0,
                        "opt_state": "opt_out",
                        "intervals": [
                            {
                                "start_step": 0,
                                "end_step": 6,
                                "payloads": [
                                    {"type": "LOAD_DISPATCH", "values": [0.0]},
                                    {"type": "IMPORT_CAPACITY_LIMIT", "values": [1.0]},
                                ],
                            }
                        ],
                    },
                    {
                        "event_id": "evt-empty",
                        "program_id": "prog-empty",
                        "intervals": [],
                    },
                ],
            }
        )

        assert result["load_dispatch_kw"] == [120.0, 80.0, 60.0, 40.0, 40.0, 120.0]
        assert result["winning_event_ids"]["LOAD_DISPATCH"] == [
            "evt-low",
            "evt-b",
            "evt-a",
            "evt-urgent",
            "evt-urgent",
            "evt-low",
        ]
        assert result["price_eur_per_kwh"] == [None, -0.05, 0.10, 0.25, None, None]
        assert result["ghg_kg_per_kwh"] == [None, 0.35, 0.35, 0.35, None, None]
        assert result["import_capacity_limit_kw"] == [None] * 6
        assert result["opted_out_event_ids"] == ["evt-opted-out"]
        assert result["opted_in_event_ids"] == [
            "evt-b",
            "evt-a",
            "evt-urgent",
            "evt-low",
            "evt-empty",
        ]
        assert result["active_event_ids"] == ["evt-b", "evt-a", "evt-urgent", "evt-low"]
        assert result["active_steps_by_signal"]["LOAD_DISPATCH"] == 6
        assert result["overlap_steps_by_signal"]["LOAD_DISPATCH"] == 4
        assert result["total_events"] == 6

    def test_envelope_conflict_modes_conservative_min_vs_priority(self) -> None:
        events: list[dict[str, Any]] = [
            {
                "event_id": "evt-agg-high-prio",
                "program_id": "prog-agg",
                "priority": 0,
                "intervals": [
                    {
                        "start_step": 0,
                        "end_step": 4,
                        "payloads": [
                            {"type": "IMPORT_CAPACITY_LIMIT", "values": [100.0]},
                            {"type": "EXPORT_CAPACITY_LIMIT", "values": [50.0]},
                        ],
                    }
                ],
            },
            {
                "event_id": "evt-dso-tighter",
                "program_id": "prog-dso",
                "priority": 5,
                "intervals": [
                    {
                        "start_step": 1,
                        "end_step": 3,
                        "payloads": [
                            {"type": "IMPORT_CAPACITY_LIMIT", "values": [60.0]},
                            {"type": "EXPORT_CAPACITY_LIMIT", "values": [0.0]},
                        ],
                    }
                ],
            },
            {
                "event_id": "evt-dso-tie",
                "program_id": "prog-dso-2",
                "priority": 2,
                "intervals": [
                    {
                        "start_step": 2,
                        "end_step": 3,
                        "payloads": [
                            # Equal value to evt-dso-tighter -> priority 2 beats 5
                            {"type": "IMPORT_CAPACITY_LIMIT", "values": [60.0]},
                        ],
                    }
                ],
            },
        ]

        conservative = resolve_openadr3_events(
            {
                "horizon": 4,
                "envelope_conflict_mode": "conservative_min",
                "events": events,
            }
        )
        assert conservative["import_capacity_limit_kw"] == [100.0, 60.0, 60.0, 100.0]
        assert conservative["export_capacity_limit_kw"] == [50.0, 0.0, 0.0, 50.0]
        assert conservative["winning_event_ids"]["IMPORT_CAPACITY_LIMIT"] == [
            "evt-agg-high-prio",
            "evt-dso-tighter",
            "evt-dso-tie",
            "evt-agg-high-prio",
        ]
        assert conservative["overlap_steps_by_signal"]["IMPORT_CAPACITY_LIMIT"] == 2

        by_priority = resolve_openadr3_events(
            {
                "horizon": 4,
                "envelope_conflict_mode": "priority",
                "events": events,
            }
        )
        assert by_priority["import_capacity_limit_kw"] == [100.0, 100.0, 100.0, 100.0]
        assert by_priority["export_capacity_limit_kw"] == [50.0, 50.0, 50.0, 50.0]
        assert (
            by_priority["winning_event_ids"]["IMPORT_CAPACITY_LIMIT"]
            == ["evt-agg-high-prio"] * 4
        )

    def test_empty_events_returns_all_none(self) -> None:
        result = resolve_openadr3_events({"horizon": 4, "events": []})
        assert result["import_capacity_limit_kw"] == [None] * 4
        assert result["export_capacity_limit_kw"] == [None] * 4
        assert result["active_event_ids"] == []
        assert result["total_events"] == 0

    @pytest.mark.parametrize(
        "bad_payload",
        [
            "not-a-mapping",
            {"events": []},  # missing horizon
            {"horizon": 0, "events": []},
            {"horizon": True, "events": []},
            {"horizon": 4, "dt_hours": 0.0, "events": []},
            {"horizon": 4, "dt_hours": float("nan"), "events": []},
            {"horizon": 4, "envelope_conflict_mode": "max", "events": []},
            {"horizon": 4},  # missing events
            {"horizon": 4, "events": "not-a-list"},
            {
                "horizon": 4,
                "events": [{"program_id": "p", "intervals": []}],
            },  # missing event_id
            {
                "horizon": 4,
                "events": [{"event_id": "   ", "program_id": "p", "intervals": []}],
            },  # blank event_id
            {
                "horizon": 4,
                "events": [
                    {"event_id": "e1", "program_id": "p", "intervals": []},
                    {"event_id": "e1", "program_id": "p", "intervals": []},
                ],
            },  # duplicate event_id
            {
                "horizon": 4,
                "events": [{"event_id": "e1", "intervals": []}],
            },  # missing program_id
            {
                "horizon": 4,
                "events": [
                    {
                        "event_id": "e1",
                        "program_id": "p",
                        "priority": -1,
                        "intervals": [],
                    }
                ],
            },
            {
                "horizon": 4,
                "events": [
                    {
                        "event_id": "e1",
                        "program_id": "p",
                        "priority": True,
                        "intervals": [],
                    }
                ],
            },
            {
                "horizon": 4,
                "events": [
                    {
                        "event_id": "e1",
                        "program_id": "p",
                        "opt_state": "maybe",
                        "intervals": [],
                    }
                ],
            },
            {
                "horizon": 4,
                "events": [{"event_id": "e1", "program_id": "p"}],  # missing intervals
            },
            {
                "horizon": 4,
                "events": [
                    {
                        "event_id": "e1",
                        "program_id": "p",
                        "intervals": [{"start_step": 0, "payloads": []}],
                    }
                ],
            },
            {
                "horizon": 4,
                "events": [
                    {
                        "event_id": "e1",
                        "program_id": "p",
                        "intervals": [{"start_step": 2, "end_step": 2, "payloads": []}],
                    }
                ],
            },
            {
                "horizon": 4,
                "events": [
                    {
                        "event_id": "e1",
                        "program_id": "p",
                        "intervals": [{"start_step": 0, "end_step": 5, "payloads": []}],
                    }
                ],
            },
            {
                "horizon": 4,
                "events": [
                    {
                        "event_id": "e1",
                        "program_id": "p",
                        "intervals": [{"start_step": 0, "end_step": 2}],
                    }
                ],
            },
            {
                "horizon": 4,
                "events": [
                    {
                        "event_id": "e1",
                        "program_id": "p",
                        "intervals": [
                            {
                                "start_step": 0,
                                "end_step": 2,
                                "payloads": [{"values": [10.0]}],
                            }
                        ],
                    }
                ],
            },
            {
                "horizon": 4,
                "events": [
                    {
                        "event_id": "e1",
                        "program_id": "p",
                        "intervals": [
                            {
                                "start_step": 0,
                                "end_step": 2,
                                "payloads": [
                                    {"type": "UNKNOWN_TYPE", "values": [10.0]}
                                ],
                            }
                        ],
                    }
                ],
            },
            {
                "horizon": 4,
                "events": [
                    {
                        "event_id": "e1",
                        "program_id": "p",
                        "intervals": [
                            {
                                "start_step": 0,
                                "end_step": 2,
                                "payloads": [{"type": "PRICE"}],
                            }
                        ],
                    }
                ],
            },
            {
                "horizon": 4,
                "events": [
                    {
                        "event_id": "e1",
                        "program_id": "p",
                        "intervals": [
                            {
                                "start_step": 0,
                                "end_step": 3,
                                "payloads": [
                                    {
                                        "type": "IMPORT_CAPACITY_LIMIT",
                                        "values": [10.0, 20.0],
                                    }
                                ],
                            }
                        ],
                    }
                ],
            },
            {
                "horizon": 4,
                "events": [
                    {
                        "event_id": "e1",
                        "program_id": "p",
                        "intervals": [
                            {
                                "start_step": 0,
                                "end_step": 2,
                                "payloads": [
                                    {"type": "IMPORT_CAPACITY_LIMIT", "values": [-5.0]}
                                ],
                            }
                        ],
                    }
                ],
            },
            {
                "horizon": 4,
                "events": [
                    {
                        "event_id": "e1",
                        "program_id": "p",
                        "intervals": [
                            {
                                "start_step": 0,
                                "end_step": 2,
                                "payloads": [
                                    {"type": "PRICE", "values": [float("inf")]}
                                ],
                            }
                        ],
                    }
                ],
            },
            {
                "horizon": 4,
                "events": [
                    {
                        "event_id": "e1",
                        "program_id": "p",
                        "intervals": [
                            {
                                "start_step": 0,
                                "end_step": 2,
                                "payloads": [{"type": "PRICE", "values": [0.1]}],
                            },
                            {
                                "start_step": 1,
                                "end_step": 3,
                                "payloads": [{"type": "PRICE", "values": [0.2]}],
                            },
                        ],
                    }
                ],
            },
        ],
    )
    def test_validation_errors(self, bad_payload: Any) -> None:
        with pytest.raises(ValueError):
            resolve_openadr3_events(bad_payload)


# ---------------------------------------------------------------------------
# 2. Dynamic Operating Envelope (DOE) Enforcement tests
# ---------------------------------------------------------------------------
class TestEnforceDynamicOperatingEnvelope:
    def test_import_export_and_zero_export_enforcement(self) -> None:
        result = enforce_dynamic_operating_envelope(
            {
                "site_net_import_kw": [120.0, 100.0, -30.0, -50.0, -15.0, 40.0],
                "import_capacity_limit_kw": [100.0, 100.0, None, 100.0, 100.0, None],
                "export_capacity_limit_kw": [40.0, 40.0, 30.0, 20.0, 0.0, None],
                "dt_hours": 0.25,
            }
        )

        # Step 0: import 120 > 100 -> clipped to 100, excess 20
        # Step 1: import 100 == 100 -> compliant
        # Step 2: export 30 == 30 -> compliant
        # Step 3: export 50 > 20 -> clipped to -20, excess 30
        # Step 4: zero-export limit 0.0, export 15 > 0 -> clipped to 0.0, excess 15
        # Step 5: unconstrained -> compliant
        assert result["compliant"] is False
        assert result["violation_intervals"] == [0, 3, 4]
        assert result["import_violation_intervals"] == [0]
        assert result["export_violation_intervals"] == [3, 4]
        assert result["violation_count"] == 3
        assert result["clipped_net_import_kw"] == [
            100.0,
            100.0,
            -30.0,
            -20.0,
            0.0,
            40.0,
        ]
        assert not math.copysign(1.0, result["clipped_net_import_kw"][4]) < 0
        assert result["peak_import_violation_kw"] == pytest.approx(20.0)
        assert result["peak_export_violation_kw"] == pytest.approx(30.0)
        assert result["import_curtailed_kwh"] == pytest.approx(20.0 * 0.25)
        assert result["export_curtailed_kwh"] == pytest.approx((30.0 + 15.0) * 0.25)
        assert result["total_curtailed_kwh"] == pytest.approx(65.0 * 0.25)
        assert result["reconciliation_ok"] is True
        assert result["reconciliation_error_kwh"] == pytest.approx(0.0, abs=1e-12)

    def test_compliant_profile_with_tolerance(self) -> None:
        result = enforce_dynamic_operating_envelope(
            {
                "site_net_import_kw": [50.05, -20.04, 10.0],
                "import_capacity_limit_kw": [50.0, 50.0, None],
                "export_capacity_limit_kw": [20.0, 20.0, 0.0],
                "tolerance_kw": 0.1,
            }
        )
        assert result["compliant"] is True
        assert result["violation_count"] == 0
        assert result["total_curtailed_kwh"] == 0.0
        assert result["reconciliation_ok"] is True

    def test_unconstrained_defaults(self) -> None:
        result = enforce_dynamic_operating_envelope(
            {"site_net_import_kw": [10.0, -10.0, 0.0]}
        )
        assert result["compliant"] is True
        assert result["clipped_net_import_kw"] == [10.0, -10.0, 0.0]
        assert result["reconciliation_ok"] is True

    def test_annual_8760_step_doe_reconciliation(self) -> None:
        horizon = 8760
        profile = [
            85.37 * math.sin(2.0 * math.pi * t / 24.0)
            + 12.13 * math.cos(2.0 * math.pi * t / 168.0)
            for t in range(horizon)
        ]
        import_limits: list[float | None] = [
            60.0 if (t % 24) in range(17, 21) else 80.0 for t in range(horizon)
        ]
        export_limits: list[float | None] = [
            0.0 if (t % 24) in range(11, 15) else 45.0 for t in range(horizon)
        ]

        result = enforce_dynamic_operating_envelope(
            {
                "site_net_import_kw": profile,
                "import_capacity_limit_kw": import_limits,
                "export_capacity_limit_kw": export_limits,
                "dt_hours": 1.0,
            }
        )

        assert result["horizon"] == 8760
        assert result["compliant"] is False
        assert result["violation_count"] > 0
        assert result["reconciliation_ok"] is True
        assert math.isclose(
            result["raw_import_kwh"] - result["clipped_import_kwh"],
            result["import_curtailed_kwh"],
            rel_tol=1e-9,
            abs_tol=1e-9,
        )
        assert math.isclose(
            result["raw_export_kwh"] - result["clipped_export_kwh"],
            result["export_curtailed_kwh"],
            rel_tol=1e-9,
            abs_tol=1e-9,
        )
        assert math.isclose(
            result["raw_net_import_kwh"] - result["clipped_net_import_kwh"],
            result["import_curtailed_kwh"] - result["export_curtailed_kwh"],
            rel_tol=1e-9,
            abs_tol=1e-9,
        )

    @pytest.mark.parametrize(
        "bad_payload",
        [
            {},
            {"site_net_import_kw": []},
            {"site_net_import_kw": [float("nan")]},
            {"site_net_import_kw": [True]},
            {
                "site_net_import_kw": [10.0, 20.0],
                "import_capacity_limit_kw": [10.0],
            },
            {
                "site_net_import_kw": [10.0],
                "import_capacity_limit_kw": [-1.0],
            },
            {
                "site_net_import_kw": [10.0],
                "export_capacity_limit_kw": [-0.5],
            },
            {
                "site_net_import_kw": [10.0],
                "tolerance_kw": -0.01,
            },
        ],
    )
    def test_validation_errors(self, bad_payload: Any) -> None:
        with pytest.raises(ValueError):
            enforce_dynamic_operating_envelope(bad_payload)


# ---------------------------------------------------------------------------
# 3. High-X-of-Y CBL & Same-Day Adjustment tests
# ---------------------------------------------------------------------------
def _make_day(
    day_id: str,
    morning_kw: float,
    event_kw: float,
    *,
    is_event_day: bool = False,
    is_excluded: bool = False,
) -> dict[str, Any]:
    # 8-step day: steps 0..1 baseline, 2..3 morning adj window, 4 buffer, 5..7 event
    return {
        "day_id": day_id,
        "load_kw": [
            50.0,
            50.0,
            morning_kw,
            morning_kw,
            morning_kw,
            event_kw,
            event_kw,
            event_kw,
        ],
        "is_event_day": is_event_day,
        "is_excluded": is_excluded,
    }


class TestComputeHighXOfYCBL:
    def test_high_4_of_5_excludes_event_days_and_selects_top_4(self) -> None:
        historical_days = [
            _make_day(
                "d0-old-high", 100.0, 999.0
            ),  # Too old (outside most recent 5 eligible)
            _make_day("d1", 100.0, 120.0),
            _make_day(
                "d2-event", 100.0, 500.0, is_event_day=True
            ),  # Excluded event day
            _make_day("d3", 100.0, 80.0),  # Lowest of the 5 -> dropped
            _make_day("d4", 100.0, 140.0),
            _make_day("d5-holiday", 100.0, 600.0, is_excluded=True),  # Excluded
            _make_day("d6", 100.0, 100.0),
            _make_day(
                "d7", 100.0, 140.0
            ),  # Tied with d4 -> d4 sorts before d7 by day_id
        ]

        result = compute_high_x_of_y_cbl(
            {
                "historical_days": historical_days,
                "event_start_step": 5,
                "event_end_step": 8,
                "x_days": 4,
                "y_days": 5,
                "dt_hours": 1.0,
            }
        )

        assert result["excluded_day_ids"] == ["d2-event", "d5-holiday"]
        assert result["candidate_day_ids"] == ["d1", "d3", "d4", "d6", "d7"]
        assert result["selected_day_ids"] == ["d4", "d7", "d1", "d6"]
        # Mean of [140, 140, 120, 100] = 125.0 kW during event steps 5..7
        assert result["unadjusted_cbl_kw"][5:8] == pytest.approx([125.0, 125.0, 125.0])
        assert result["adjusted_cbl_kw"] == result["unadjusted_cbl_kw"]
        assert result["adjustment_applied"] is False
        assert result["adjustment_factor"] == 1.0
        assert result["adjustment_capped"] is False
        assert result["reconciliation_ok"] is True

    def test_symmetric_same_day_adjustment_uncapped_and_clamped(self) -> None:
        days = [_make_day(f"d{i}", 100.0, 200.0) for i in range(1, 6)]

        # Uncapped +10%
        uncapped = compute_high_x_of_y_cbl(
            {
                "historical_days": days,
                "event_start_step": 5,
                "event_end_step": 8,
                "event_day_load_kw": [
                    50.0,
                    50.0,
                    110.0,
                    110.0,
                    100.0,
                    150.0,
                    150.0,
                    150.0,
                ],
                "adjustment_window_steps": [2, 3],
                "adjustment_cap_pct": 20.0,
                "symmetric_adjustment": True,
            }
        )
        assert uncapped["adjustment_applied"] is True
        assert uncapped["raw_adjustment_ratio"] == pytest.approx(1.10)
        assert uncapped["adjustment_factor"] == pytest.approx(1.10)
        assert uncapped["adjustment_capped"] is False
        assert uncapped["adjusted_cbl_kw"][5] == pytest.approx(220.0)

        # Upper clamp (+50% raw -> capped at +20% = 1.20)
        upper_clamped = compute_high_x_of_y_cbl(
            {
                "historical_days": days,
                "event_start_step": 5,
                "event_end_step": 8,
                "event_day_load_kw": [
                    50.0,
                    50.0,
                    150.0,
                    150.0,
                    100.0,
                    150.0,
                    150.0,
                    150.0,
                ],
                "adjustment_window_steps": [2, 3],
                "adjustment_cap_pct": 20.0,
                "symmetric_adjustment": True,
            }
        )
        assert upper_clamped["raw_adjustment_ratio"] == pytest.approx(1.50)
        assert upper_clamped["adjustment_factor"] == pytest.approx(1.20)
        assert upper_clamped["adjustment_capped"] is True
        assert upper_clamped["adjusted_cbl_kw"][5] == pytest.approx(240.0)

        # Lower clamp (-40% raw -> capped at -20% = 0.80)
        lower_clamped = compute_high_x_of_y_cbl(
            {
                "historical_days": days,
                "event_start_step": 5,
                "event_end_step": 8,
                "event_day_load_kw": [
                    50.0,
                    50.0,
                    60.0,
                    60.0,
                    100.0,
                    150.0,
                    150.0,
                    150.0,
                ],
                "adjustment_window_steps": [2, 3],
                "adjustment_cap_pct": 20.0,
                "symmetric_adjustment": True,
            }
        )
        assert lower_clamped["raw_adjustment_ratio"] == pytest.approx(0.60)
        assert lower_clamped["adjustment_factor"] == pytest.approx(0.80)
        assert lower_clamped["adjustment_capped"] is True
        assert lower_clamped["adjusted_cbl_kw"][5] == pytest.approx(160.0)

        # Asymmetric (upward-only): -10% raw -> clamped to 1.0
        asymmetric = compute_high_x_of_y_cbl(
            {
                "historical_days": days,
                "event_start_step": 5,
                "event_end_step": 8,
                "event_day_load_kw": [
                    50.0,
                    50.0,
                    90.0,
                    90.0,
                    100.0,
                    150.0,
                    150.0,
                    150.0,
                ],
                "adjustment_window_steps": [2, 3],
                "adjustment_cap_pct": 20.0,
                "symmetric_adjustment": False,
            }
        )
        assert asymmetric["raw_adjustment_ratio"] == pytest.approx(0.90)
        assert asymmetric["adjustment_factor"] == pytest.approx(1.0)
        assert asymmetric["adjustment_capped"] is True
        assert asymmetric["adjusted_cbl_kw"][5] == pytest.approx(200.0)

    def test_zero_cbl_adjustment_window_safe_fallback(self) -> None:
        days = [_make_day(f"d{i}", 0.0, 100.0) for i in range(1, 6)]
        result = compute_high_x_of_y_cbl(
            {
                "historical_days": days,
                "event_start_step": 5,
                "event_end_step": 8,
                "event_day_load_kw": [50.0, 50.0, 25.0, 25.0, 0.0, 80.0, 80.0, 80.0],
                "adjustment_window_steps": [2, 3],
            }
        )
        assert result["zero_cbl_window_fallback"] is True
        assert result["adjustment_factor"] == 1.0
        assert result["adjustment_capped"] is False
        assert result["adjusted_cbl_kw"] == result["unadjusted_cbl_kw"]
        assert result["reconciliation_ok"] is True

    def test_event_day_load_validated_even_without_adjustment_window(self) -> None:
        days = [_make_day(f"d{i}", 100.0, 200.0) for i in range(1, 6)]
        res = compute_high_x_of_y_cbl(
            {
                "historical_days": days,
                "event_start_step": 5,
                "event_end_step": 8,
                "event_day_load_kw": [50.0] * 8,
            }
        )
        assert res["adjustment_applied"] is False

    def test_insufficient_eligible_days_raises(self) -> None:
        days = [
            _make_day("d1", 100.0, 200.0),
            _make_day("d2", 100.0, 200.0, is_event_day=True),
            _make_day("d3", 100.0, 200.0),
            _make_day("d4", 100.0, 200.0),
            _make_day("d5", 100.0, 200.0),
        ]
        with pytest.raises(ValueError, match="insufficient eligible"):
            compute_high_x_of_y_cbl(
                {
                    "historical_days": days,
                    "event_start_step": 5,
                    "event_end_step": 8,
                    "x_days": 4,
                    "y_days": 5,
                }
            )

    @pytest.mark.parametrize(
        "bad_payload",
        [
            {},
            {"historical_days": []},
            {
                "historical_days": [_make_day("d1", 10.0, 20.0)],
                "event_start_step": 5,
                "event_end_step": 8,
                "x_days": 3,
                "y_days": 2,
            },
            {
                "historical_days": [
                    {"load_kw": [10.0, 20.0]},
                ],
                "event_start_step": 0,
                "event_end_step": 2,
                "x_days": 1,
                "y_days": 1,
            },
            {
                "historical_days": [
                    {"day_id": "d1", "load_kw": [10.0, 20.0]},
                    {"day_id": "d1", "load_kw": [10.0, 20.0]},
                ],
                "event_start_step": 0,
                "event_end_step": 2,
                "x_days": 1,
                "y_days": 2,
            },
            {
                "historical_days": [{"day_id": "d1"}],
                "event_start_step": 0,
                "event_end_step": 2,
                "x_days": 1,
                "y_days": 1,
            },
            {
                "historical_days": [
                    {"day_id": "d1", "load_kw": [10.0, -1.0]},
                ],
                "event_start_step": 0,
                "event_end_step": 2,
                "x_days": 1,
                "y_days": 1,
            },
            {
                "historical_days": [
                    {"day_id": "d1", "load_kw": [10.0, 20.0]},
                    {"day_id": "d2", "load_kw": [10.0, 20.0, 30.0]},
                ],
                "event_start_step": 0,
                "event_end_step": 2,
                "x_days": 1,
                "y_days": 2,
            },
            {
                "historical_days": [_make_day("d1", 10.0, 20.0)],
                "x_days": 1,
                "y_days": 1,
            },  # missing event steps
            {
                "historical_days": [_make_day("d1", 10.0, 20.0)],
                "event_start_step": 5,
                "event_end_step": 8,
                "x_days": 1,
                "y_days": 1,
                "adjustment_window_steps": [2, 3],  # missing event_day_load_kw
            },
            {
                "historical_days": [_make_day("d1", 10.0, 20.0)],
                "event_start_step": 5,
                "event_end_step": 8,
                "x_days": 1,
                "y_days": 1,
                "event_day_load_kw": [10.0] * 8,
                "adjustment_window_steps": [],  # empty
            },
            {
                "historical_days": [_make_day("d1", 10.0, 20.0)],
                "event_start_step": 5,
                "event_end_step": 8,
                "x_days": 1,
                "y_days": 1,
                "event_day_load_kw": [10.0] * 8,
                "adjustment_window_steps": [2, 2],  # duplicate
            },
            {
                "historical_days": [_make_day("d1", 10.0, 20.0)],
                "event_start_step": 5,
                "event_end_step": 8,
                "x_days": 1,
                "y_days": 1,
                "event_day_load_kw": [10.0] * 8,
                "adjustment_window_steps": [4, 5],  # overlaps event window
            },
            {
                "historical_days": [_make_day("d1", 10.0, 20.0)],
                "event_start_step": 5,
                "event_end_step": 8,
                "x_days": 1,
                "y_days": 1,
                "adjustment_cap_pct": 120.0,
            },
            {
                "historical_days": [_make_day("d1", 10.0, 20.0)],
                "event_start_step": 5,
                "event_end_step": 8,
                "x_days": 1,
                "y_days": 1,
                "symmetric_adjustment": "yes",
            },
        ],
    )
    def test_validation_errors(self, bad_payload: Any) -> None:
        with pytest.raises(ValueError):
            compute_high_x_of_y_cbl(bad_payload)


# ---------------------------------------------------------------------------
# 4. DR Event M&V Settlement tests
# ---------------------------------------------------------------------------
class TestSettleDREventMV:
    def test_full_delivery_pass_with_over_delivery(self) -> None:
        result = settle_dr_event_mv(
            {
                "cbl_kw": [200.0, 200.0, 200.0, 200.0],
                "metered_load_kw": [140.0, 140.0, 140.0, 140.0],
                "dt_hours": 0.25,
                "committed_reduction_kw": 50.0,
                "energy_payment_eur_per_kwh": 0.40,
                "capacity_payment_eur_per_kw": 2.00,
                "under_delivery_penalty_eur_per_kwh": 0.60,
            }
        )

        # 60 kW curtailment * 1.0 h = 60 kWh; committed = 50 kWh
        assert result["compliance_status"] == "PASS"
        assert result["verified_reduction_kwh"] == pytest.approx(60.0)
        assert result["average_reduction_kw"] == pytest.approx(60.0)
        assert result["delivered_capacity_kw"] == pytest.approx(50.0)
        assert result["performance_ratio"] == pytest.approx(1.2)
        assert result["shortfall_kwh"] == 0.0
        assert result["over_delivery_kwh"] == pytest.approx(10.0)
        assert result["energy_payout_eur"] == pytest.approx(24.0)
        assert result["capacity_payout_eur"] == pytest.approx(100.0)
        assert result["gross_payout_eur"] == pytest.approx(124.0)
        assert result["penalty_eur"] == 0.0
        assert result["net_payout_eur"] == pytest.approx(124.0)
        assert result["reconciliation_ok"] is True

    def test_partial_delivery_with_penalty(self) -> None:
        result = settle_dr_event_mv(
            {
                "cbl_kw": [200.0, 200.0, 200.0, 200.0],
                "metered_load_kw": [160.0, 160.0, 160.0, 160.0],
                "dt_hours": 0.5,  # 2h event
                "committed_reduction_kw": 50.0,  # 100 kWh committed
                "energy_payment_eur_per_kwh": 0.30,
                "capacity_payment_eur_per_kw": 1.00,
                "under_delivery_penalty_eur_per_kwh": 0.50,
                "min_performance_ratio": 0.75,
            }
        )

        # 40 kW * 2h = 80 kWh -> ratio = 0.80 (PARTIAL), shortfall = 20 kWh
        assert result["compliance_status"] == "PARTIAL"
        assert result["performance_ratio"] == pytest.approx(0.80)
        assert result["shortfall_kwh"] == pytest.approx(20.0)
        assert result["gross_payout_eur"] == pytest.approx(80.0 * 0.30 + 40.0 * 1.00)
        assert result["penalty_eur"] == pytest.approx(20.0 * 0.50)
        assert result["net_payout_eur"] == pytest.approx(
            result["gross_payout_eur"] - result["penalty_eur"]
        )
        assert result["reconciliation_ok"] is True

    def test_under_threshold_fail_and_load_increase_rebound_clamped(self) -> None:
        result = settle_dr_event_mv(
            {
                "cbl_kw": [100.0, 100.0, 100.0, 100.0],
                "metered_load_kw": [80.0, 125.0, 110.0, 90.0],
                "dt_hours": 0.25,
                "committed_reduction_kw": 40.0,
                "energy_payment_eur_per_kwh": 0.20,
                "under_delivery_penalty_eur_per_kwh": 0.50,
                "min_performance_ratio": 0.75,
            }
        )

        # raw_delta_kw = [20, -25, -10, 10]
        # curtailment_kw = [20, 0, 0, 10] -> verified = 7.5 kWh, avg = 7.5 kW
        # rebound_kw = [0, 25, 10, 0] -> rebound = 8.75 kWh
        assert result["raw_delta_kw"] == [20.0, -25.0, -10.0, 10.0]
        assert result["curtailment_kw"] == [20.0, 0.0, 0.0, 10.0]
        assert result["rebound_kw"] == [0.0, 25.0, 10.0, 0.0]
        assert result["verified_reduction_kwh"] == pytest.approx(7.5)
        assert result["rebound_kwh"] == pytest.approx(8.75)
        assert result["raw_delta_kwh"] == pytest.approx(-1.25)
        assert result["performance_ratio"] == pytest.approx(7.5 / 40.0)
        assert result["compliance_status"] == "FAIL"
        assert result["net_payout_eur"] == pytest.approx(
            result["gross_payout_eur"] - result["penalty_eur"]
        )
        assert result["net_payout_eur"] < 0.0
        assert result["reconciliation_ok"] is True

    @pytest.mark.parametrize(
        "bad_payload",
        [
            {},
            {"metered_load_kw": [10.0]},
            {"metered_load_kw": [10.0], "cbl_kw": [20.0]},
            {
                "metered_load_kw": [10.0],
                "cbl_kw": [20.0],
                "committed_reduction_kw": 5.0,
            },  # missing energy payment
            {
                "metered_load_kw": [10.0, 10.0],
                "cbl_kw": [20.0],
                "committed_reduction_kw": 5.0,
                "energy_payment_eur_per_kwh": 0.2,
            },
            {
                "metered_load_kw": [10.0],
                "cbl_kw": [20.0],
                "committed_reduction_kw": 0.0,
                "energy_payment_eur_per_kwh": 0.2,
            },
            {
                "metered_load_kw": [10.0],
                "cbl_kw": [20.0],
                "committed_reduction_kw": 5.0,
                "energy_payment_eur_per_kwh": -0.1,
            },
            {
                "metered_load_kw": [10.0],
                "cbl_kw": [20.0],
                "committed_reduction_kw": 5.0,
                "energy_payment_eur_per_kwh": 0.2,
                "min_performance_ratio": 1.2,
            },
        ],
    )
    def test_validation_errors(self, bad_payload: Any) -> None:
        with pytest.raises(ValueError):
            settle_dr_event_mv(bad_payload)


# ---------------------------------------------------------------------------
# 5. Unified 96-step OpenADR 3.0 DR Study Orchestrator tests
# ---------------------------------------------------------------------------
class TestEvaluateOpenADR3DRStudy:
    def _build_96_step_study_payload(self) -> dict[str, Any]:
        horizon = 96  # 24h @ 15-min MTU
        event_start = 68  # 17:00
        event_end = 76  # 19:00
        adj_steps = list(range(56, 64))  # 14:00-16:00 (1h buffer before 17:00)

        # 6 historical days (including 1 prior DR event day)
        def _day_profile(scale: float) -> list[float]:
            out: list[float] = []
            for t in range(horizon):
                hour = t * 0.25
                base = 120.0 + 40.0 * math.sin(
                    math.pi * max(0.0, min(24.0, hour)) / 24.0
                )
                if event_start <= t < event_end:
                    base += 60.0
                out.append(base * scale)
            return out

        historical_days = [
            {"day_id": "2026-07-01", "load_kw": _day_profile(0.95)},
            {"day_id": "2026-07-02", "load_kw": _day_profile(1.02)},
            {
                "day_id": "2026-07-03",
                "load_kw": _day_profile(0.60),
                "is_event_day": True,
            },
            {"day_id": "2026-07-04", "load_kw": _day_profile(1.05)},
            {"day_id": "2026-07-05", "load_kw": _day_profile(0.85)},  # Lowest of 5
            {"day_id": "2026-07-06", "load_kw": _day_profile(1.00)},
        ]

        # Event day load: 8% warmer morning (triggers +8% SDA), then curtailed by 55 kW during event
        base_event_day = _day_profile(1.08)
        metered_load_kw = [
            (base_event_day[t] - 55.0)
            if (event_start <= t < event_end)
            else base_event_day[t]
            for t in range(horizon)
        ]

        # Site net import includes midday PV surplus (export) and evening import peak
        site_net_import_kw: list[float] = []
        for t in range(horizon):
            pv_kw = (
                180.0 * max(0.0, math.sin(math.pi * (t - 24) / 48.0))
                if 24 <= t <= 72
                else 0.0
            )
            site_net_import_kw.append(metered_load_kw[t] - pv_kw)

        events = [
            {
                "event_id": "dso-zero-export",
                "program_id": "nl-befo-doe",
                "priority": 1,
                "intervals": [
                    {
                        "start_step": 44,
                        "end_step": 56,
                        "payloads": [
                            {"type": "EXPORT_CAPACITY_LIMIT", "values": [0.0]},
                        ],
                    }
                ],
            },
            {
                "event_id": "dso-evening-cap",
                "program_id": "nl-gopacs-doe",
                "priority": 0,
                "intervals": [
                    {
                        "start_step": event_start,
                        "end_step": event_end,
                        "payloads": [
                            {"type": "IMPORT_CAPACITY_LIMIT", "values": [160.0]},
                            {"type": "LOAD_DISPATCH", "values": [140.0]},
                            {"type": "PRICE", "values": [0.45]},
                        ],
                    }
                ],
            },
            {
                "event_id": "agg-opt-out",
                "program_id": "agg-flex",
                "priority": 0,
                "opt_state": "opt_out",
                "intervals": [
                    {
                        "start_step": event_start,
                        "end_step": event_end,
                        "payloads": [
                            {"type": "IMPORT_CAPACITY_LIMIT", "values": [50.0]},
                        ],
                    }
                ],
            },
        ]

        return {
            "horizon": horizon,
            "dt_hours": 0.25,
            "program_id": "nl-gopacs-dr",
            "event_id": "dso-evening-cap",
            "ven_id": "tue-lab-ven-01",
            "events": events,
            "site_net_import_kw": site_net_import_kw,
            "metered_load_kw": metered_load_kw,
            "historical_days": historical_days,
            "event_start_step": event_start,
            "event_end_step": event_end,
            "x_days": 4,
            "y_days": 5,
            "adjustment_window_steps": adj_steps,
            "adjustment_cap_pct": 20.0,
            "symmetric_adjustment": True,
            "committed_reduction_kw": 45.0,
            "energy_payment_eur_per_kwh": 0.35,
            "capacity_payment_eur_per_kw": 1.50,
            "under_delivery_penalty_eur_per_kwh": 0.50,
        }

    def test_full_96_step_unified_study_and_report(self) -> None:
        payload = self._build_96_step_study_payload()
        result = evaluate_openadr3_dr_study(payload)

        assert result["horizon"] == 96
        assert result["reconciliation_ok"] is True

        # Event resolution
        ev = result["event_resolution"]
        assert ev["opted_out_event_ids"] == ["agg-opt-out"]
        assert ev["export_capacity_limit_kw"][48] == 0.0
        assert ev["import_capacity_limit_kw"][70] == 160.0

        # DOE enforcement: midday PV export hits zero-export limit
        doe = result["doe_enforcement"]
        assert doe["compliant"] is False
        assert doe["export_violation_count"] > 0
        assert doe["reconciliation_ok"] is True

        # CBL: excludes 2026-07-03 (event day) and drops 2026-07-05 (lowest)
        cbl = result["cbl"]
        assert cbl["excluded_day_ids"] == ["2026-07-03"]
        assert set(cbl["selected_day_ids"]) == {
            "2026-07-01",
            "2026-07-02",
            "2026-07-04",
            "2026-07-06",
        }
        assert cbl["adjustment_applied"] is True
        assert 1.0 < cbl["adjustment_factor"] < 1.20
        assert cbl["reconciliation_ok"] is True

        # M&V settlement
        mv = result["mv_settlement"]
        assert mv["compliance_status"] == "PASS"
        assert mv["verified_reduction_kwh"] > 0.0
        assert mv["net_payout_eur"] > 0.0
        assert mv["reconciliation_ok"] is True

        # OpenADR 3.0 REPORT payload
        report = result["openadr3_report"]
        assert report["objectType"] == "REPORT"
        assert report["programID"] == "nl-gopacs-dr"
        assert report["eventID"] == "dso-evening-cap"
        assert report["clientName"] == "tue-lab-ven-01"
        assert len(report["resources"][0]["intervals"]) == 8
        assert report["summary"]["compliance_status"] == "PASS"
        assert report["summary"]["overall_reconciliation_ok"] is True

    def test_study_without_adjustment_window_and_unadjusted_cbl(self) -> None:
        payload = self._build_96_step_study_payload()
        del payload["adjustment_window_steps"]
        payload["use_adjusted_cbl"] = False
        payload["event_day_load_kw"] = payload["metered_load_kw"]

        result = evaluate_openadr3_dr_study(payload)
        assert result["cbl"]["adjustment_applied"] is False
        assert result["reconciliation_ok"] is True

    def test_study_validation_errors(self) -> None:
        base = self._build_96_step_study_payload()

        for missing_key in (
            "site_net_import_kw",
            "metered_load_kw",
            "events",
            "historical_days",
            "event_start_step",
            "committed_reduction_kw",
            "energy_payment_eur_per_kwh",
        ):
            bad = dict(base)
            del bad[missing_key]
            with pytest.raises(ValueError):
                evaluate_openadr3_dr_study(bad)

        bad_horizon = dict(base)
        bad_horizon["horizon"] = 48
        with pytest.raises(ValueError, match="horizon"):
            evaluate_openadr3_dr_study(bad_horizon)

        bad_hist = dict(base)
        bad_hist["historical_days"] = [
            {"day_id": f"d{i}", "load_kw": [100.0] * 80} for i in range(5)
        ]
        with pytest.raises(ValueError, match="event_day_load_kw length"):
            evaluate_openadr3_dr_study(bad_hist)

        bad_hist_no_adj = dict(bad_hist)
        del bad_hist_no_adj["adjustment_window_steps"]
        with pytest.raises(ValueError, match="steps_per_day"):
            evaluate_openadr3_dr_study(bad_hist_no_adj)
