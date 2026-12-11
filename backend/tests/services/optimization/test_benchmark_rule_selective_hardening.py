"""Hardening & security regression tests for Issue #235.

Covers:
1. benchmark_report.py: OWASP CWE-1236 CSV formula neutralization, non-finite
   chart/summary/JSON safety, matplotlib resource cleanup in finally, base_url
   scheme & control-char validation, and math.fsum accumulation.
2. selective_control.py: NaN-masks-price-spike regression, non-finite/bool/
   non-numeric validation, and mismatched pv_p50/pv_p90 length rejection.
3. rule_extractor.py: max_depth, n_samples, state_bounds, policy_fn return,
   unfitted guards, and malformed rule formatting validation.
"""

from __future__ import annotations

import builtins
import csv
import io
import json
import math
import urllib.parse
from typing import Any
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from app.services.optimization.benchmark_report import (
    BenchmarkResult,
    decode_shareable_link,
    generate_benchmark_report,
    generate_chart_png,
    generate_csv,
    generate_shareable_link,
)
from app.services.optimization.rule_extractor import RuleExtractor
from app.services.optimization.selective_control import recommend_algorithm

# ---------------------------------------------------------------------------
# 1. benchmark_report.py hardening
# ---------------------------------------------------------------------------


class TestBenchmarkReportCSVSanitization:
    """OWASP CWE-1236 CSV formula injection neutralization."""

    @pytest.mark.parametrize(
        "payload",
        [
            "=CMD|' /C calc'!A0",
            "+1+1",
            "-1+1",
            "@SUM(1+1)",
            "\t=1+1",
            "\r=1+1",
            '  =HYPERLINK("http://evil.example")',
            "\n+2+2",
            "\x00=1",
        ],
    )
    def test_formula_payloads_in_algorithm_and_status_are_neutralized(
        self, payload: str
    ) -> None:
        result = BenchmarkResult(
            algorithm=payload,
            status=payload,
            cost_eur=10.0,
            solve_time_s=0.5,
            violations=0,
        )
        csv_text = generate_csv([result])
        rows = list(csv.DictReader(io.StringIO(csv_text)))
        assert len(rows) == 1
        assert rows[0]["algorithm"] == f"'{payload}"
        assert rows[0]["status"] == f"'{payload}"

    def test_normal_names_and_negative_numeric_values_untouched(self) -> None:
        results = [
            BenchmarkResult(
                algorithm="milp",
                status="optimal",
                cost_eur=-5.25,
                solve_time_s=0.12,
                violations=0,
            ),
            BenchmarkResult(
                algorithm="rule_based",
                status="optimal",
                cost_eur=0.0,
                solve_time_s=0.01,
                violations=1,
            ),
            BenchmarkResult(
                algorithm="",
                status="",
                cost_eur=float("nan"),
                solve_time_s=float("inf"),
                violations=0,
            ),
        ]
        csv_text = generate_csv(results)
        rows = list(csv.DictReader(io.StringIO(csv_text)))
        assert rows[0]["algorithm"] == "milp"
        assert rows[0]["status"] == "optimal"
        assert rows[0]["cost_eur"] == "-5.25"
        assert rows[1]["algorithm"] == "rule_based"
        assert rows[2]["algorithm"] == ""
        assert rows[2]["cost_eur"] == ""
        assert rows[2]["solve_time_s"] == ""


class TestBenchmarkResultJsonSafety:
    """Strict RFC 8259 JSON serializability for BenchmarkResult.to_dict."""

    def test_non_finite_and_invalid_fields_sanitized(self) -> None:
        r = BenchmarkResult(
            algorithm="SAC",
            status="optimal",
            cost_eur=float("nan"),
            solve_time_s=float("inf"),
            violations=True,  # type: ignore[arg-type]
            grid_import_kwh=float("-inf"),
            grid_export_kwh="bad",  # type: ignore[arg-type]
            self_consumption_pct=False,  # type: ignore[arg-type]
            self_sufficiency_pct=55.5,
            peak_import_kw=None,
            rank=True,  # type: ignore[arg-type]
        )
        d = r.to_dict()
        assert d["cost_eur"] is None
        assert d["solve_time_s"] is None
        assert d["violations"] == 0
        assert d["grid_import_kwh"] is None
        assert d["grid_export_kwh"] is None
        assert d["self_consumption_pct"] is None
        assert d["self_sufficiency_pct"] == 55.5
        assert d["peak_import_kw"] is None
        assert d["rank"] is None

        serialized = json.dumps(d, allow_nan=False)
        assert isinstance(serialized, str)


class TestBenchmarkReportChartSafety:
    """Non-finite filtering and matplotlib resource cleanup in generate_chart_png."""

    def test_excludes_non_finite_costs_and_substitutes_non_finite_times(self) -> None:
        results = [
            BenchmarkResult(
                algorithm="NaNAlgo",
                status="optimal",
                cost_eur=float("nan"),
                solve_time_s=1.0,
                violations=0,
            ),
            BenchmarkResult(
                algorithm="InfAlgo",
                status="optimal",
                cost_eur=float("inf"),
                solve_time_s=1.0,
                violations=0,
            ),
            BenchmarkResult(
                algorithm="ValidAlgo",
                status="optimal",
                cost_eur=12.5,
                solve_time_s=float("nan"),
                violations=1,
            ),
        ]
        png = generate_chart_png(results)
        assert png is not None
        assert png[:4] == b"\x89PNG"

    def test_all_non_finite_costs_returns_none(self) -> None:
        results = [
            BenchmarkResult(
                algorithm="A",
                status="optimal",
                cost_eur=float("nan"),
                solve_time_s=0.1,
                violations=0,
            ),
            BenchmarkResult(
                algorithm="B",
                status="optimal",
                cost_eur=float("-inf"),
                solve_time_s=0.2,
                violations=0,
            ),
        ]
        assert generate_chart_png(results) is None

    def test_closes_matplotlib_figure_on_savefig_error(self) -> None:
        results = [
            BenchmarkResult(
                algorithm="MILP",
                status="optimal",
                cost_eur=10.0,
                solve_time_s=0.5,
                violations=0,
            )
        ]
        mock_fig = MagicMock()
        mock_axes = [MagicMock(), MagicMock(), MagicMock()]
        for ax in mock_axes:
            ax.bar.return_value = []
        mock_fig.savefig.side_effect = RuntimeError("disk full")

        with (
            patch("matplotlib.pyplot.subplots", return_value=(mock_fig, mock_axes)),
            patch("matplotlib.pyplot.tight_layout"),
            patch("matplotlib.pyplot.close") as mock_close,
            pytest.raises(RuntimeError, match="disk full"),
        ):
            generate_chart_png(results)

        mock_close.assert_called_once_with(mock_fig)

    def test_returns_none_when_matplotlib_unavailable(self) -> None:
        real_import = builtins.__import__

        def fake_import(name: str, *args: Any, **kwargs: Any) -> Any:
            if name == "matplotlib" or name.startswith("matplotlib."):
                raise ImportError("no matplotlib")
            return real_import(name, *args, **kwargs)

        results = [
            BenchmarkResult(
                algorithm="MILP",
                status="optimal",
                cost_eur=10.0,
                solve_time_s=0.5,
                violations=0,
            )
        ]
        with patch("builtins.__import__", side_effect=fake_import):
            assert generate_chart_png(results) is None


class TestBenchmarkReportURLAndSummarySafety:
    """URL scheme validation, shareable link JSON safety, and math.fsum summaries."""

    @pytest.mark.parametrize(
        "bad_url",
        [
            "javascript:alert(1)",
            "JAVASCRIPT:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "vbscript:msgbox(1)",
            "file:///etc/passwd",
            "ftp://example.com/compare",
            "//evil.com/compare",
            "experiments/compare",
            "https://",
            "http://",
            "",
            " /experiments/compare",
            "/experiments/compare ",
            "/experiments/compare\r\nSet-Cookie: a=b",
            "/experiments/compare\n",
            "/experiments/compare\x00",
            "/experiments/compare\t",
            None,
            123,
        ],
    )
    def test_rejects_unsafe_base_urls(self, bad_url: Any) -> None:
        sample = [
            BenchmarkResult(
                algorithm="MILP",
                status="optimal",
                cost_eur=10.0,
                solve_time_s=1.0,
                violations=0,
            )
        ]
        with pytest.raises(ValueError):
            generate_shareable_link(sample, base_url=bad_url)

        with pytest.raises(ValueError):
            generate_benchmark_report(
                [{"name": "MILP", "status": "optimal", "cost_eur": 10.0}],
                base_url=bad_url,
            )

    @pytest.mark.parametrize(
        "good_url",
        [
            "/",
            "/experiments/compare",
            "http://localhost:3000/experiments/compare",
            "https://ems.example.com/experiments/compare",
        ],
    )
    def test_accepts_safe_base_urls(self, good_url: str) -> None:
        sample = [
            BenchmarkResult(
                algorithm="MILP",
                status="optimal",
                cost_eur=10.0,
                solve_time_s=1.0,
                violations=0,
            )
        ]
        url = generate_shareable_link(sample, base_url=good_url)
        assert url.startswith(f"{good_url}?")
        decoded = decode_shareable_link(url)
        assert decoded is not None
        assert decoded["valid"] is True

    def test_shareable_link_omits_non_finite_metrics_and_decode_rejects_nan(
        self,
    ) -> None:
        results = [
            BenchmarkResult(
                algorithm="MILP",
                status="optimal",
                cost_eur=float("nan"),
                solve_time_s=float("inf"),
                violations=0,
            ),
            BenchmarkResult(
                algorithm="SAC",
                status="optimal",
                cost_eur=11.5,
                solve_time_s=0.25,
                violations=1,
            ),
        ]
        url = generate_shareable_link(results)
        decoded = decode_shareable_link(url)
        assert decoded is not None
        assert decoded["metrics"][0] == {"a": "MILP", "v": 0}
        assert decoded["metrics"][1] == {"a": "SAC", "c": 11.5, "t": 0.25, "v": 1}

        # Crafted URL containing NaN JSON token is rejected
        crafted_metrics = '[{"a":"MILP","c":NaN,"v":0}]'
        crafted_url = "/experiments/compare?" + urllib.parse.urlencode(
            {"algorithms": "MILP", "metrics": crafted_metrics}
        )
        assert decode_shareable_link(crafted_url) is None
        assert decode_shareable_link(123) is None  # type: ignore[arg-type]

    def test_report_summary_handles_nan_inf_zero_cost_and_overflow(self) -> None:
        data: list[dict[str, Any]] = [
            {
                "name": "ZeroCost",
                "status": "optimal",
                "cost_eur": 0.0,
                "solve_time_s": 0.5,
                "violations": 0,
            },
            {
                "name": "HigherCost",
                "status": "optimal",
                "cost_eur": 10.0,
                "solve_time_s": float("nan"),
                "violations": 2,
            },
            {
                "name": "NaNResult",
                "status": "optimal",
                "cost_eur": float("nan"),
                "solve_time_s": 1.0,
                "violations": 5,
            },
            {
                "name": "InfResult",
                "status": "optimal",
                "cost_eur": float("inf"),
                "solve_time_s": float("inf"),
                "violations": 3,
            },
        ]
        report = generate_benchmark_report(data)
        assert report.best_algorithm == "ZeroCost"
        assert report.summary["total_algorithms"] == 4
        assert report.summary["successful_algorithms"] == 2
        assert report.summary["failed_algorithms"] == 2
        assert report.summary["average_cost_eur"] == 5.0
        assert report.summary["average_runtime_s"] == 0.5
        assert report.summary["total_violations"] == 2
        json.dumps(report.to_dict(), allow_nan=False)

        # Overflow in fsum -> average_cost_eur becomes None, still strict JSON
        overflow_data = [
            {"name": "A", "status": "optimal", "cost_eur": 1e308, "solve_time_s": None},
            {"name": "B", "status": "optimal", "cost_eur": 1e308, "solve_time_s": None},
        ]
        overflow_report = generate_benchmark_report(overflow_data)
        assert overflow_report.summary["average_cost_eur"] is None
        assert overflow_report.summary["average_runtime_s"] is None
        json.dumps(overflow_report.to_dict(), allow_nan=False)

    def test_report_summary_fsum_cancellation_precision(self) -> None:
        data = [
            {"name": "A", "status": "optimal", "cost_eur": 1e16, "solve_time_s": 0.1},
            {"name": "B", "status": "optimal", "cost_eur": 3.0, "solve_time_s": 0.2},
            {"name": "C", "status": "optimal", "cost_eur": -1e16, "solve_time_s": 0.3},
        ]
        report = generate_benchmark_report(data)
        # Bare sum([1e16, 3.0, -1e16]) would lose 3.0 -> 0.0; math.fsum preserves 3.0 / 3 = 1.0
        assert report.summary["average_cost_eur"] == 1.0
        assert report.summary["average_runtime_s"] == 0.2


# ---------------------------------------------------------------------------
# 2. selective_control.py hardening
# ---------------------------------------------------------------------------


class TestSelectiveControlHardening:
    """Validation and NaN-masks-price-spike regression tests."""

    def test_nan_in_import_prices_cannot_mask_price_spike(self) -> None:
        # Regression: max([float("nan"), 0.50]) returned nan in Python, silently
        # missing the 0.50 price spike and returning "milp" instead of raising.
        with pytest.raises(ValueError, match="import_prices"):
            recommend_algorithm(
                pv_p50=[5.0, 5.0],
                pv_p90=[5.5, 5.5],
                import_prices=[float("nan"), 0.50],
            )

    @pytest.mark.parametrize(
        "bad_value",
        [float("nan"), float("inf"), float("-inf"), True, False, "0.2", None, 1 + 2j],
    )
    def test_rejects_invalid_entries_in_all_series(self, bad_value: Any) -> None:
        with pytest.raises(ValueError, match="pv_p50"):
            recommend_algorithm([bad_value], [1.0], [0.1])

        with pytest.raises(ValueError, match="pv_p90"):
            recommend_algorithm([1.0], [bad_value], [0.1])

        with pytest.raises(ValueError, match="import_prices"):
            recommend_algorithm([1.0], [1.1], [bad_value])

    @pytest.mark.parametrize("bad_container", [None, 42, "123", b"123", {"a": 1.0}])
    def test_rejects_non_sequence_containers(self, bad_container: Any) -> None:
        with pytest.raises(ValueError, match="sequence"):
            recommend_algorithm(bad_container, [1.0], [0.1])

    def test_rejects_mismatched_pv_lengths(self) -> None:
        with pytest.raises(ValueError, match="same length"):
            recommend_algorithm(
                pv_p50=[1.0, 2.0],
                pv_p90=[1.1],
                import_prices=[0.1, 0.1],
            )

        with pytest.raises(ValueError, match="same length"):
            recommend_algorithm(
                pv_p50=[],
                pv_p90=[1.0],
                import_prices=[],
            )

    def test_allows_negative_prices_tuples_and_numpy_scalars(self) -> None:
        res_neg = recommend_algorithm(
            pv_p50=(4.0, 4.0),
            pv_p90=(4.4, 4.4),
            import_prices=(-0.05, 0.10),
        )
        assert res_neg["algorithm"] == "milp"

        res_np = recommend_algorithm(
            pv_p50=[np.float64(4.0)],
            pv_p90=[np.float64(4.4)],
            import_prices=[np.float64(0.35)],
        )
        assert res_np["algorithm"] == "mpc"


# ---------------------------------------------------------------------------
# 3. rule_extractor.py hardening
# ---------------------------------------------------------------------------


class TestRuleExtractorHardening:
    """Validation and error-handling tests for RuleExtractor."""

    @pytest.mark.parametrize("bad_depth", [0, -1, -10, True, False, 2.5, "3", None])
    def test_rejects_invalid_max_depth(self, bad_depth: Any) -> None:
        with pytest.raises(ValueError, match="max_depth"):
            RuleExtractor(max_depth=bad_depth)

    @pytest.mark.parametrize("bad_samples", [0, -5, True, False, 10.5, "100", None])
    def test_rejects_invalid_n_samples(self, bad_samples: Any) -> None:
        extractor = RuleExtractor(max_depth=2)
        with pytest.raises(ValueError, match="n_samples"):
            extractor.fit_from_policy(lambda s: 0, n_samples=bad_samples)

    def test_rejects_non_callable_policy_and_invalid_policy_actions(self) -> None:
        extractor = RuleExtractor(max_depth=2)
        with pytest.raises(ValueError, match="callable"):
            extractor.fit_from_policy("not_callable", n_samples=10)  # type: ignore[arg-type]

        for bad_action in (True, False, 1.5, float("nan"), "charge", None):
            with pytest.raises(ValueError, match="integer action"):
                extractor.fit_from_policy(
                    lambda s, a=bad_action: a,  # type: ignore[misc]
                    n_samples=10,
                )

    def test_failed_fit_preserves_previously_fitted_tree(self) -> None:
        extractor = RuleExtractor(max_depth=2)
        fidelity = extractor.fit_from_policy(
            lambda s: int(np.int64(2 if s[0] > 0.5 else 0)),
            n_samples=300,
        )
        assert isinstance(fidelity, float)
        assert math.isfinite(fidelity)

        with pytest.raises(ValueError, match="integer action"):
            extractor.fit_from_policy(lambda s: True, n_samples=10)  # type: ignore[arg-type, return-value]

        # Previous tree remains intact
        assert extractor.fidelity_score == fidelity
        assert len(extractor.extract_rules()) >= 1

    @pytest.mark.parametrize(
        "bad_bounds",
        [
            {},
            [],
            "price",
            {"unknown_feature": (0.0, 1.0)},
            {123: (0.0, 1.0)},
            {"price": (0.0,)},
            {"price": (0.0, 1.0, 2.0)},
            {"price": "01"},
            {"price": 1.0},
            {"price": (1.0, 1.0)},
            {"price": (2.0, 1.0)},
            {"price": (float("nan"), 1.0)},
            {"price": (0.0, float("inf"))},
            {"price": (float("-inf"), 1.0)},
            {"price": (False, 1.0)},
            {"price": (0.0, True)},
            {"price": ("0", 1.0)},
            {"price": (-1e308, 1e308)},
        ],
    )
    def test_rejects_invalid_state_bounds(self, bad_bounds: Any) -> None:
        extractor = RuleExtractor(max_depth=2)
        with pytest.raises(ValueError):
            extractor.fit_from_policy(
                lambda s: 0,
                n_samples=100,
                state_bounds=bad_bounds,
            )

    def test_subset_state_bounds_maps_feature_names_correctly(self) -> None:
        bounds = {"soc": (0.0, 1.0), "demand": (0.0, 50.0)}
        extractor = RuleExtractor(max_depth=2)
        fidelity = extractor.fit_from_policy(
            lambda s: 2 if s[0] > 0.5 else 1,
            n_samples=500,
            state_bounds=bounds,
        )
        assert fidelity > 0.9
        importance = extractor.get_feature_importance()
        assert set(importance.keys()) == {"soc", "demand"}
        assert importance["soc"] > 0.8

        rules = extractor.extract_rules()
        for rule in rules:
            for cond in rule["conditions"]:
                assert cond["feature"] in {"soc", "demand"}

    def test_extract_rules_maps_classes_and_normalizes_confidence_when_class_zero_absent(
        self,
    ) -> None:
        extractor = RuleExtractor(max_depth=2)
        fidelity = extractor.fit_from_policy(
            lambda s: 2 if s[0] > 0.5 else 1,
            n_samples=500,
        )
        assert fidelity == pytest.approx(1.0)

        rules = extractor.extract_rules()
        assert len(rules) == 2

        by_operator: dict[str, dict[str, Any]] = {}
        for rule in rules:
            assert rule["action"] != "idle"
            assert rule["confidence"] == pytest.approx(1.0)
            assert len(rule["conditions"]) == 1
            cond = rule["conditions"][0]
            assert cond["feature"] == "price"
            assert cond["value"] == pytest.approx(0.5, abs=0.05)
            by_operator[cond["operator"]] = rule

        assert set(by_operator.keys()) == {"<=", ">"}
        assert by_operator["<="]["action"] == "charge"
        assert by_operator[">"]["action"] == "discharge"
        assert by_operator["<="]["confidence"] == pytest.approx(1.0)
        assert by_operator[">"]["confidence"] == pytest.approx(1.0)

    def test_unfitted_and_malformed_rules_guards(self) -> None:
        extractor = RuleExtractor(max_depth=2)
        with pytest.raises(ValueError, match="No tree fitted"):
            extractor.format_rules_as_text()

        unfitted_summary = extractor.summary()
        assert unfitted_summary["num_rules"] == 0
        assert unfitted_summary["feature_importance"] == {}
        assert unfitted_summary["action_distribution"] == {}

        # Malformed externally supplied rules
        for bad_rules in (
            "not-a-list",
            ["not-a-dict"],
            [{"conditions": [], "action": "idle"}],  # missing confidence/samples
            [{"conditions": "bad", "action": "idle", "confidence": 1.0, "samples": 1}],
            [
                {
                    "conditions": ["bad-cond"],
                    "action": "idle",
                    "confidence": 1.0,
                    "samples": 1,
                }
            ],
            [
                {
                    "conditions": [{"feature": "price"}],
                    "action": "idle",
                    "confidence": 1.0,
                    "samples": 1,
                }
            ],
            [
                {
                    "conditions": [
                        {"feature": "price", "operator": ">", "value": float("nan")}
                    ],
                    "action": "idle",
                    "confidence": 1.0,
                    "samples": 1,
                }
            ],
            [{"conditions": [], "action": 123, "confidence": 1.0, "samples": 1}],
            [
                {
                    "conditions": [],
                    "action": "idle",
                    "confidence": float("nan"),
                    "samples": 1,
                }
            ],
            [{"conditions": [], "action": "idle", "confidence": 1.0, "samples": -1}],
            [{"conditions": [], "action": "idle", "confidence": 1.0, "samples": True}],
        ):
            with pytest.raises(ValueError):
                extractor.format_rules_as_text(rules=bad_rules)  # type: ignore[arg-type]

        # Valid externally supplied rules format cleanly
        formatted = extractor.format_rules_as_text(
            rules=[
                {
                    "conditions": [{"feature": "price", "operator": ">", "value": 0.5}],
                    "action": "discharge",
                    "confidence": 0.9,
                    "samples": 100,
                },
                {
                    "conditions": [],
                    "action": "idle",
                    "confidence": 1.0,
                    "samples": 50,
                },
            ]
        )
        assert "IF price > 0.5 THEN discharge" in formatted
        assert "DEFAULT action = idle" in formatted

    def test_sklearn_import_error_raises_clear_message(self) -> None:
        real_import = builtins.__import__

        def fake_import(name: str, *args: Any, **kwargs: Any) -> Any:
            if name == "sklearn" or name.startswith("sklearn."):
                raise ImportError("no sklearn")
            return real_import(name, *args, **kwargs)

        extractor = RuleExtractor(max_depth=2)
        with (
            patch("builtins.__import__", side_effect=fake_import),
            pytest.raises(ImportError, match="scikit-learn is required"),
        ):
            extractor.fit_from_policy(lambda s: 0, n_samples=10)
