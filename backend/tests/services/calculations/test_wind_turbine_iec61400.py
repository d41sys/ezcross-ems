"""Comprehensive unit, physical-invariant, annual-horizon, and AST purity tests
for ``app.services.calculations.wind_turbine_iec61400``.
"""

from __future__ import annotations

import ast
import inspect
import math
from pathlib import Path
from typing import Any

import pytest

from app.services.calculations import wind_turbine_iec61400 as wt

# Realistic 2 MW, D=90 m onshore turbine power curve (all points <= Betz limit)
REALISTIC_2MW_CURVE: list[tuple[float, float]] = [
    (0.0, 0.0),
    (3.0, 0.0),
    (4.0, 65.0),
    (5.0, 170.0),
    (6.0, 320.0),
    (7.0, 520.0),
    (8.0, 780.0),
    (9.0, 1100.0),
    (10.0, 1450.0),
    (11.0, 1780.0),
    (12.0, 2000.0),
    (25.0, 2000.0),
]


# ---------------------------------------------------------------------------
# 1. Vertical Wind Shear Extrapolation
# ---------------------------------------------------------------------------


class TestExtrapolateHubWindSpeed:
    def test_log_law_exact_scalar(self) -> None:
        res = wt.extrapolate_hub_wind_speed(
            {
                "method": "log_law",
                "wind_speed_m_s": 6.5,
                "reference_height_m": 10.0,
                "hub_height_m": 100.0,
                "roughness_length_m": 0.03,
            }
        )
        expected_factor = math.log(100.0 / 0.03) / math.log(10.0 / 0.03)
        assert res["method"] == "log_law"
        assert math.isclose(res["scale_factor"], expected_factor, rel_tol=1e-12)
        assert math.isclose(
            res["hub_wind_speed_m_s"], 6.5 * expected_factor, rel_tol=1e-12
        )
        assert res["roughness_length_m"] == 0.03

    def test_power_law_exact_scalar_and_series(self) -> None:
        res_scalar = wt.extrapolate_hub_wind_speed(
            {
                "method": "power_law",
                "wind_speed_m_s": 7.0,
                "reference_height_m": 10.0,
                "hub_height_m": 80.0,
                "shear_exponent": 0.2,
            }
        )
        expected_factor = (80.0 / 10.0) ** 0.2
        assert math.isclose(res_scalar["scale_factor"], expected_factor, rel_tol=1e-12)
        assert math.isclose(
            res_scalar["hub_wind_speed_m_s"], 7.0 * expected_factor, rel_tol=1e-12
        )

        res_series = wt.extrapolate_hub_wind_speed(
            {
                "method": "power_law",
                "wind_speeds_m_s": [0.0, 5.0, 10.0],
                "reference_height_m": 10.0,
                "hub_height_m": 80.0,
                "shear_exponent": 0.2,
            }
        )
        assert res_series["step_count"] == 3
        for raw, hub in zip([0.0, 5.0, 10.0], res_series["hub_wind_speeds_m_s"]):
            assert math.isclose(hub, raw * expected_factor, rel_tol=1e-12)

    def test_method_inference_when_omitted(self) -> None:
        inferred_log = wt.extrapolate_hub_wind_speed(
            {
                "wind_speed_m_s": 5.0,
                "reference_height_m": 10.0,
                "hub_height_m": 80.0,
                "roughness_length_m": 0.05,
            }
        )
        assert inferred_log["method"] == "log_law"

        inferred_pow = wt.extrapolate_hub_wind_speed(
            {
                "wind_speed_m_s": 5.0,
                "reference_height_m": 10.0,
                "hub_height_m": 80.0,
            }
        )
        assert inferred_pow["method"] == "power_law"
        assert math.isclose(
            inferred_pow["shear_exponent"], wt.DEFAULT_SHEAR_EXPONENT, rel_tol=1e-12
        )

    @pytest.mark.parametrize("method", ["log_law", "power_law"])
    def test_same_height_is_exact_identity(self, method: str) -> None:
        res = wt.extrapolate_hub_wind_speed(
            {
                "method": method,
                "wind_speed_m_s": 8.25,
                "reference_height_m": 90.0,
                "hub_height_m": 90.0,
            }
        )
        assert res["scale_factor"] == 1.0
        assert res["hub_wind_speed_m_s"] == 8.25

    def test_zero_shear_exponent_is_identity(self) -> None:
        res = wt.extrapolate_hub_wind_speed(
            {
                "method": "power_law",
                "wind_speed_m_s": 9.0,
                "reference_height_m": 10.0,
                "hub_height_m": 120.0,
                "shear_exponent": 0.0,
            }
        )
        assert res["scale_factor"] == 1.0
        assert res["hub_wind_speed_m_s"] == 9.0

    @pytest.mark.parametrize(
        "bad_payload",
        [
            {
                "method": "log_law",
                "wind_speed_m_s": 5.0,
                "reference_height_m": 0.03,
                "hub_height_m": 80.0,
                "roughness_length_m": 0.03,
            },
            {
                "method": "log_law",
                "wind_speed_m_s": 5.0,
                "reference_height_m": 10.0,
                "hub_height_m": 0.01,
                "roughness_length_m": 0.03,
            },
            {
                "method": "log_law",
                "wind_speed_m_s": 5.0,
                "reference_height_m": 10.0,
                "hub_height_m": 80.0,
                "roughness_length_m": 0.0,
            },
            {
                "method": "power_law",
                "wind_speed_m_s": 5.0,
                "reference_height_m": 10.0,
                "hub_height_m": 80.0,
                "shear_exponent": -0.1,
            },
            {
                "method": "power_law",
                "wind_speed_m_s": -1.0,
                "reference_height_m": 10.0,
                "hub_height_m": 80.0,
            },
            {
                "method": "cubic",
                "wind_speed_m_s": 5.0,
                "reference_height_m": 10.0,
                "hub_height_m": 80.0,
            },
            {"method": "power_law", "reference_height_m": 10.0, "hub_height_m": 80.0},
            {
                "method": "power_law",
                "wind_speed_m_s": 5.0,
                "wind_speeds_m_s": [5.0],
                "reference_height_m": 10.0,
                "hub_height_m": 80.0,
            },
            {"method": "power_law", "wind_speed_m_s": 5.0, "reference_height_m": 10.0},
            {
                "method": "power_law",
                "wind_speed_m_s": float("nan"),
                "reference_height_m": 10.0,
                "hub_height_m": 80.0,
            },
            {
                "method": "power_law",
                "wind_speed_m_s": True,
                "reference_height_m": 10.0,
                "hub_height_m": 80.0,
            },
            {
                "method": "power_law",
                "wind_speeds_m_s": [],
                "reference_height_m": 10.0,
                "hub_height_m": 80.0,
            },
        ],
    )
    def test_invalid_inputs_rejected(self, bad_payload: dict[str, Any]) -> None:
        with pytest.raises(ValueError):
            wt.extrapolate_hub_wind_speed(bad_payload)


# ---------------------------------------------------------------------------
# 2. IEC 61400-12-1 Air-Density Normalization
# ---------------------------------------------------------------------------


class TestNormalizeWindAirDensity:
    def test_isa_sea_level_matches_standard_density(self) -> None:
        res = wt.normalize_wind_air_density(
            {
                "temperature_c": 15.0,
                "pressure_pa": 101_325.0,
                "wind_speed_m_s": 10.0,
                "regulation_type": "pitch_regulated",
            }
        )
        expected_rho = 101_325.0 / (287.058 * 288.15)
        assert math.isclose(res["air_density_kg_m3"], expected_rho, rel_tol=1e-12)
        assert math.isclose(res["air_density_kg_m3"], 1.225, abs_tol=1e-4)
        assert math.isclose(res["normalized_wind_speed_m_s"], 10.0, abs_tol=1e-4)
        assert res["power_factor"] == 1.0

    def test_exact_reference_density_identity(self) -> None:
        res = wt.normalize_wind_air_density(
            {
                "air_density_kg_m3": 1.225,
                "wind_speed_m_s": 9.5,
                "power_kw": 1000.0,
                "regulation_type": "pitch_regulated",
            }
        )
        assert res["density_ratio"] == 1.0
        assert res["wind_speed_factor"] == 1.0
        assert res["normalized_wind_speed_m_s"] == 9.5
        assert res["normalized_power_kw"] == 1000.0
        assert res["pressure_pa"] is None
        assert res["temperature_k"] is None

    def test_cold_air_denser_than_hot_air(self) -> None:
        cold = wt.normalize_wind_air_density(
            {"temperature_c": -10.0, "pressure_pa": 101_325.0, "wind_speed_m_s": 8.0}
        )
        hot = wt.normalize_wind_air_density(
            {"temperature_c": 35.0, "pressure_pa": 101_325.0, "wind_speed_m_s": 8.0}
        )
        assert (
            cold["air_density_kg_m3"]
            > wt.STANDARD_AIR_DENSITY_KG_M3
            > hot["air_density_kg_m3"]
        )
        assert (
            cold["normalized_wind_speed_m_s"] > 8.0 > hot["normalized_wind_speed_m_s"]
        )

    def test_altitude_barometric_pressure_drop(self) -> None:
        sea = wt.normalize_wind_air_density(
            {"temperature_c": 15.0, "altitude_m": 0.0, "wind_speed_m_s": 10.0}
        )
        hill = wt.normalize_wind_air_density(
            {"temperature_c": 15.0, "altitude_m": 1000.0, "wind_speed_m_s": 10.0}
        )
        mountain = wt.normalize_wind_air_density(
            {"temperature_c": 15.0, "altitude_m": 2500.0, "wind_speed_m_s": 10.0}
        )
        assert math.isclose(sea["pressure_pa"], 101_325.0, rel_tol=1e-12)
        assert sea["pressure_pa"] > hill["pressure_pa"] > mountain["pressure_pa"]
        assert (
            sea["air_density_kg_m3"]
            > hill["air_density_kg_m3"]
            > mountain["air_density_kg_m3"]
        )
        assert 89_500.0 < hill["pressure_pa"] < 90_200.0

    def test_stall_regulated_power_scaling_and_series(self) -> None:
        res = wt.normalize_wind_air_density(
            {
                "temperature_k": 273.15,
                "regulation_type": "stall_regulated",
                "wind_speeds_m_s": [6.0, 10.0],
                "powers_kw": [400.0, 1500.0],
            }
        )
        expected_rho = 101_325.0 / (287.058 * 273.15)
        expected_ratio = expected_rho / 1.225
        assert res["wind_speed_factor"] == 1.0
        assert res["normalized_wind_speeds_m_s"] == [6.0, 10.0]
        assert math.isclose(res["power_factor"], expected_ratio, rel_tol=1e-12)
        assert math.isclose(
            res["normalized_powers_kw"][0], 400.0 * expected_ratio, rel_tol=1e-12
        )
        assert math.isclose(
            res["normalized_powers_kw"][1], 1500.0 * expected_ratio, rel_tol=1e-12
        )

    @pytest.mark.parametrize(
        "bad_payload",
        [
            {"regulation_type": "invalid"},
            {"air_density_kg_m3": 1.2, "temperature_c": 15.0},
            {"temperature_c": 15.0, "temperature_k": 288.15},
            {"temperature_c": -273.15},
            {"temperature_k": 0.0},
            {"pressure_pa": 101_325.0, "altitude_m": 100.0},
            {"pressure_pa": -50.0},
            {"altitude_m": 15_000.0},
            {"altitude_m": -600.0},
            {"reference_density_kg_m3": 0.0},
            {"wind_speed_m_s": 5.0, "wind_speeds_m_s": [5.0]},
            {"power_kw": 100.0, "powers_kw": [100.0]},
            {"wind_speed_m_s": float("inf")},
            {"temperature_c": False},
        ],
    )
    def test_invalid_inputs_rejected(self, bad_payload: dict[str, Any]) -> None:
        with pytest.raises(ValueError):
            wt.normalize_wind_air_density(bad_payload)


# ---------------------------------------------------------------------------
# 3. Jensen / Katic-Park Wake Velocity Model
# ---------------------------------------------------------------------------


class TestComputeJensenWakeVelocity:
    def test_single_turbine_exact_analytical(self) -> None:
        d = 100.0
        x = 500.0
        ct = 0.8
        k = 0.075
        v0 = 10.0

        res = wt.compute_jensen_wake_velocity(
            {
                "freestream_speed_m_s": v0,
                "rotor_diameter_m": d,
                "thrust_coefficient_ct": ct,
                "wake_decay_k": k,
                "downwind_distances_m": [x],
            }
        )
        expected_deficit = (1.0 - math.sqrt(1.0 - ct)) * ((d / (d + 2.0 * k * x)) ** 2)
        assert math.isclose(res["combined_deficit"], expected_deficit, rel_tol=1e-12)
        assert math.isclose(
            res["effective_speed_m_s"], v0 * (1.0 - expected_deficit), rel_tol=1e-12
        )
        assert res["wake_contributions"][0]["overlap_fraction"] == 1.0

    def test_offshore_vs_onshore_defaults(self) -> None:
        onshore = wt.compute_jensen_wake_velocity(
            {
                "freestream_speed_m_s": 10.0,
                "rotor_diameter_m": 120.0,
                "thrust_coefficient_ct": 0.75,
                "terrain": "onshore",
                "downwind_distances_m": [600.0],
            }
        )
        offshore = wt.compute_jensen_wake_velocity(
            {
                "freestream_speed_m_s": 10.0,
                "rotor_diameter_m": 120.0,
                "thrust_coefficient_ct": 0.75,
                "terrain": "offshore",
                "downwind_distances_m": [600.0],
            }
        )
        assert onshore["wake_decay_k"] == 0.075
        assert offshore["wake_decay_k"] == 0.04
        # Lower offshore wake decay means wake persists further downwind
        assert offshore["combined_deficit"] > onshore["combined_deficit"]
        assert offshore["effective_speed_m_s"] < onshore["effective_speed_m_s"]

    def test_quadratic_rss_superposition(self) -> None:
        d = 90.0
        ct = 0.8
        k = 0.075
        spacings = [450.0, 900.0, 1350.0]

        res = wt.compute_jensen_wake_velocity(
            {
                "freestream_speed_m_s": 12.0,
                "rotor_diameter_m": d,
                "thrust_coefficient_ct": ct,
                "wake_decay_k": k,
                "downwind_distances_m": spacings,
            }
        )
        individual = [
            (1.0 - math.sqrt(1.0 - ct)) * ((d / (d + 2.0 * k * x)) ** 2)
            for x in spacings
        ]
        expected_rss = math.sqrt(math.fsum(delta * delta for delta in individual))
        assert math.isclose(res["combined_deficit"], expected_rss, rel_tol=1e-12)
        assert math.isclose(
            res["effective_speed_m_s"], 12.0 * (1.0 - expected_rss), rel_tol=1e-12
        )

    def test_strictly_decreasing_deficit_with_spacing(self) -> None:
        spacings = [200.0, 400.0, 700.0, 1200.0, 3000.0, 20_000.0]
        deficits = [
            wt.compute_jensen_wake_velocity(
                {
                    "freestream_speed_m_s": 10.0,
                    "rotor_diameter_m": 100.0,
                    "thrust_coefficient_ct": 0.8,
                    "downwind_distances_m": [x],
                }
            )["combined_deficit"]
            for x in spacings
        ]
        for closer, farther in zip(deficits, deficits[1:]):
            assert closer > farther > 0.0
        assert deficits[-1] < 1e-3

    def test_lateral_offset_partial_and_non_overlap(self) -> None:
        # D=100 -> r_r=50; k=0.075, x=400 -> r_w = 50 + 30 = 80;
        # Non-overlap begins at |y| >= r_w + r_r = 130 m.
        aligned = wt.compute_jensen_wake_velocity(
            {
                "freestream_speed_m_s": 10.0,
                "rotor_diameter_m": 100.0,
                "thrust_coefficient_ct": 0.8,
                "wake_decay_k": 0.075,
                "downwind_distances_m": [
                    {"distance_m": 400.0, "lateral_offset_m": 0.0}
                ],
            }
        )
        partial_pos = wt.compute_jensen_wake_velocity(
            {
                "freestream_speed_m_s": 10.0,
                "rotor_diameter_m": 100.0,
                "thrust_coefficient_ct": 0.8,
                "wake_decay_k": 0.075,
                "downwind_distances_m": [
                    {"distance_m": 400.0, "lateral_offset_m": 80.0}
                ],
            }
        )
        partial_neg = wt.compute_jensen_wake_velocity(
            {
                "freestream_speed_m_s": 10.0,
                "rotor_diameter_m": 100.0,
                "thrust_coefficient_ct": 0.8,
                "wake_decay_k": 0.075,
                "downwind_distances_m": [
                    {"distance_m": 400.0, "lateral_offset_m": -80.0}
                ],
            }
        )
        no_overlap = wt.compute_jensen_wake_velocity(
            {
                "freestream_speed_m_s": 10.0,
                "rotor_diameter_m": 100.0,
                "thrust_coefficient_ct": 0.8,
                "wake_decay_k": 0.075,
                "downwind_distances_m": [
                    {"distance_m": 400.0, "lateral_offset_m": 130.0}
                ],
            }
        )
        assert 0.0 < partial_pos["combined_deficit"] < aligned["combined_deficit"]
        assert math.isclose(
            partial_pos["combined_deficit"],
            partial_neg["combined_deficit"],
            rel_tol=1e-12,
        )
        assert no_overlap["combined_deficit"] == 0.0
        assert no_overlap["effective_speed_m_s"] == 10.0
        assert no_overlap["wake_contributions"][0]["overlap_fraction"] == 0.0

    def test_grazing_circle_overlap_area_eliminates_cancellation(self) -> None:
        r1 = 100.0
        r2 = 50.0
        # Exact 100-digit analytical intersection areas for the IEEE-754 float64
        # distances d = 150.0 - 1e-12 and d = 150.0 - 1e-6:
        cases = [
            (150.0 - 1e-12, 1.0801161662866342e-17, 1e-10),
            (150.0 - 1e-6, 1.0886621021477305e-08, 1e-7),
        ]
        asymp_coeff = (4.0 / 3.0) * math.sqrt((2.0 * r1 * r2) / (r1 + r2))
        for d, exact_area, asymp_rel_tol in cases:
            area = wt._circle_overlap_area(r1, r2, d)
            assert area > 0.0
            assert math.isclose(area, exact_area, rel_tol=1e-12)
            delta = (r1 + r2) - d
            asymp_area = asymp_coeff * (delta**1.5)
            assert math.isclose(area, asymp_area, rel_tol=asymp_rel_tol)

        # Grazing wake via public Jensen entry point:
        # D=100 -> r_r=50; k=0.075, x=400 -> r_w=80; contact at y=130.
        grazing = wt.compute_jensen_wake_velocity(
            {
                "freestream_speed_m_s": 10.0,
                "rotor_diameter_m": 100.0,
                "thrust_coefficient_ct": 0.8,
                "wake_decay_k": 0.075,
                "downwind_distances_m": [
                    {"distance_m": 400.0, "lateral_offset_m": 130.0 - 1e-12}
                ],
            }
        )
        assert grazing["wake_contributions"][0]["overlap_fraction"] > 0.0
        assert grazing["combined_deficit"] > 0.0

    def test_empty_upstreams_and_ct_boundaries(self) -> None:
        empty = wt.compute_jensen_wake_velocity(
            {
                "freestream_speed_m_s": 9.0,
                "rotor_diameter_m": 80.0,
                "thrust_coefficient_ct": 0.8,
                "downwind_distances_m": [],
            }
        )
        assert empty["combined_deficit"] == 0.0
        assert empty["effective_speed_m_s"] == 9.0

        zero_ct = wt.compute_jensen_wake_velocity(
            {
                "freestream_speed_m_s": 9.0,
                "rotor_diameter_m": 80.0,
                "thrust_coefficient_ct": 0.0,
                "downwind_distances_m": [400.0],
            }
        )
        assert zero_ct["combined_deficit"] == 0.0

        unit_ct = wt.compute_jensen_wake_velocity(
            {
                "freestream_speed_m_s": 9.0,
                "rotor_diameter_m": 80.0,
                "thrust_coefficient_ct": 1.0,
                "downwind_distances_m": [400.0],
            }
        )
        assert 0.0 < unit_ct["combined_deficit"] < 1.0

    @pytest.mark.parametrize(
        "bad_payload",
        [
            {
                "freestream_speed_m_s": 10.0,
                "rotor_diameter_m": 100.0,
                "thrust_coefficient_ct": 0.8,
            },
            {
                "freestream_speed_m_s": -1.0,
                "rotor_diameter_m": 100.0,
                "thrust_coefficient_ct": 0.8,
                "downwind_distances_m": [500.0],
            },
            {
                "freestream_speed_m_s": 10.0,
                "rotor_diameter_m": 0.0,
                "thrust_coefficient_ct": 0.8,
                "downwind_distances_m": [500.0],
            },
            {
                "freestream_speed_m_s": 10.0,
                "rotor_diameter_m": 100.0,
                "thrust_coefficient_ct": 1.05,
                "downwind_distances_m": [500.0],
            },
            {
                "freestream_speed_m_s": 10.0,
                "rotor_diameter_m": 100.0,
                "thrust_coefficient_ct": -0.1,
                "downwind_distances_m": [500.0],
            },
            {
                "freestream_speed_m_s": 10.0,
                "rotor_diameter_m": 100.0,
                "thrust_coefficient_ct": 0.8,
                "wake_decay_k": 0.0,
                "downwind_distances_m": [500.0],
            },
            {
                "freestream_speed_m_s": 10.0,
                "rotor_diameter_m": 100.0,
                "thrust_coefficient_ct": 0.8,
                "terrain": "desert",
                "downwind_distances_m": [500.0],
            },
            {
                "freestream_speed_m_s": 10.0,
                "rotor_diameter_m": 100.0,
                "thrust_coefficient_ct": 0.8,
                "downwind_distances_m": [0.0],
            },
            {
                "freestream_speed_m_s": 10.0,
                "rotor_diameter_m": 100.0,
                "thrust_coefficient_ct": 0.8,
                "downwind_distances_m": [{}],
            },
            {
                "freestream_speed_m_s": 10.0,
                "rotor_diameter_m": 100.0,
                "thrust_coefficient_ct": 0.8,
                "downwind_distances_m": "500",
            },
            {
                "freestream_speed_m_s": 10.0,
                "rotor_diameter_m": 100.0,
                "thrust_coefficient_ct": True,
                "downwind_distances_m": [500.0],
            },
        ],
    )
    def test_invalid_inputs_rejected(self, bad_payload: dict[str, Any]) -> None:
        with pytest.raises(ValueError):
            wt.compute_jensen_wake_velocity(bad_payload)


# ---------------------------------------------------------------------------
# 4. Wind Farm Yield Simulation, Betz Ceiling & Annual Horizons
# ---------------------------------------------------------------------------


class TestSimulateWindFarmYield:
    def test_betz_compliant_realistic_turbine_curve(self) -> None:
        res = wt.simulate_wind_farm_yield(
            {
                "wind_speeds_m_s": [2.0, 3.0, 8.0, 12.0, 25.0, 26.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "rotor_diameter_m": 90.0,
                "cut_in_speed_m_s": 3.0,
                "cut_out_speed_m_s": 25.0,
                "include_timeseries": True,
            }
        )
        assert res["betz_compliant"] is True
        assert res["max_cp_observed"] is not None
        assert 0.35 < res["max_cp_observed"] <= wt.BETZ_LIMIT
        assert res["betz_violations"] == []
        # Cut-in (<3) and cut-out (>25) produce exactly 0.0 kW
        assert res["net_power_kw_series"] == [0.0, 0.0, 780.0, 2000.0, 2000.0, 0.0]
        assert res["all_reconciled"] is True

    def test_super_betz_curve_flagged(self) -> None:
        super_betz_curve = [
            (0.0, 0.0),
            (3.0, 0.0),
            (
                8.0,
                3500.0,
            ),  # Physically impossible for D=80 m at 8 m/s (available ~1577 kW)
            (12.0, 3500.0),
            (25.0, 3500.0),
        ]
        res = wt.simulate_wind_farm_yield(
            {
                "wind_speeds_m_s": [8.0, 12.0],
                "power_curve": super_betz_curve,
                "rotor_diameter_m": 80.0,
            }
        )
        assert res["betz_compliant"] is False
        assert res["max_cp_observed"] is not None
        assert res["max_cp_observed"] > wt.BETZ_LIMIT
        assert len(res["betz_violations"]) >= 1
        assert res["betz_violations"][0]["wind_speed_m_s"] == 8.0

    def test_cut_in_cut_out_interpolation_and_dict_curve(self) -> None:
        dict_curve = [
            {"wind_speed_m_s": 3.0, "power_kw": 0.0},
            {"wind_speed_m_s": 11.0, "power_kw": 1600.0},
        ]
        res = wt.simulate_wind_farm_yield(
            {
                "wind_speeds_m_s": [2.5, 3.0, 7.0, 11.0, 18.0, 25.0, 25.1],
                "power_curve": dict_curve,
                "cut_in_speed_m_s": 3.0,
                "cut_out_speed_m_s": 25.0,
                "include_timeseries": True,
            }
        )
        assert res["betz_compliant"] is None
        assert res["max_cp_observed"] is None
        # At 7.0 (midpoint 3..11) -> 800 kW; 18.0 & 25.0 hold rated 1600 kW; 25.1 -> 0 kW
        assert res["net_power_kw_series"] == [
            0.0,
            0.0,
            800.0,
            1600.0,
            1600.0,
            1600.0,
            0.0,
        ]

    def test_implicit_cut_out_above_max_curve_speed(self) -> None:
        res = wt.simulate_wind_farm_yield(
            {
                "wind_speeds_m_s": [2.0, 8.0, 25.0, 25.5],
                "power_curve": REALISTIC_2MW_CURVE,
                "include_timeseries": True,
            }
        )
        assert res["net_power_kw_series"] == [0.0, 780.0, 2000.0, 0.0]

    def test_jensen_wake_disabled_above_cut_out_no_phantom_generation(self) -> None:
        # Explicit cut_out_speed_m_s=25.0 with storm speeds [26.0, 26.0]:
        # Upstream turbines are feathered (Ct ~= 0), so wake must not pull
        # wind back below cut-out and create phantom generation / negative loss.
        explicit_storm = wt.simulate_wind_farm_yield(
            {
                "wind_speeds_m_s": [26.0, 26.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "rotor_diameter_m": 90.0,
                "turbine_count": 3,
                "cut_in_speed_m_s": 3.0,
                "cut_out_speed_m_s": 25.0,
                "jensen_wake": {
                    "thrust_coefficient_ct": 0.8,
                    "downwind_distances_m": [450.0],
                },
                "include_timeseries": True,
            }
        )
        assert explicit_storm["gross_energy_kwh"] == 0.0
        assert explicit_storm["wake_loss_kwh"] == 0.0
        assert explicit_storm["net_energy_kwh"] == 0.0
        assert explicit_storm["net_power_kw_series"] == [0.0, 0.0]
        assert explicit_storm["effective_wind_speeds_m_s"] == [26.0, 26.0]
        assert explicit_storm["all_reconciled"] is True

        # Implicit cut-out (cut_out_speed_m_s omitted -> curve[-1][0] == 25.0)
        implicit_storm = wt.simulate_wind_farm_yield(
            {
                "wind_speeds_m_s": [26.0, 26.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "rotor_diameter_m": 90.0,
                "jensen_wake": {
                    "thrust_coefficient_ct": 0.8,
                    "downwind_distances_m": [450.0],
                },
                "include_timeseries": True,
            }
        )
        assert implicit_storm["gross_energy_kwh"] == 0.0
        assert implicit_storm["wake_loss_kwh"] == 0.0
        assert implicit_storm["net_energy_kwh"] == 0.0
        assert implicit_storm["effective_wind_speeds_m_s"] == [26.0, 26.0]
        assert implicit_storm["all_reconciled"] is True

        # Mixed operating + storm horizon preserves positive wake loss and reconciliation
        mixed = wt.simulate_wind_farm_yield(
            {
                "wind_speeds_m_s": [10.0, 26.0, 27.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "rotor_diameter_m": 90.0,
                "cut_in_speed_m_s": 3.0,
                "cut_out_speed_m_s": 25.0,
                "jensen_wake": {
                    "thrust_coefficient_ct": 0.8,
                    "downwind_distances_m": [450.0],
                },
                "include_timeseries": True,
            }
        )
        assert mixed["wake_loss_kwh"] > 0.0
        assert 0.0 < mixed["net_energy_kwh"] < mixed["gross_energy_kwh"]
        assert mixed["net_power_kw_series"][1:] == [0.0, 0.0]
        assert mixed["effective_wind_speeds_m_s"][1:] == [26.0, 27.0]
        assert mixed["all_reconciled"] is True

    def test_full_pipeline_shear_density_wake_curtailment(self) -> None:
        base_speeds = [5.0, 7.5, 9.5, 11.0]
        no_wake = wt.simulate_wind_farm_yield(
            {
                "wind_speeds_m_s": base_speeds,
                "power_curve": REALISTIC_2MW_CURVE,
                "rotor_diameter_m": 90.0,
                "turbine_count": 3,
                "shear": {
                    "method": "log_law",
                    "reference_height_m": 10.0,
                    "hub_height_m": 90.0,
                    "roughness_length_m": 0.03,
                },
                "air_density": {
                    "temperatures_c": [2.0, 8.0, 15.0, 22.0],
                    "pressures_pa": [101_000.0, 101_325.0, 100_800.0, 101_500.0],
                    "regulation_type": "pitch_regulated",
                },
            }
        )
        with_jensen = wt.simulate_wind_farm_yield(
            {
                "wind_speeds_m_s": base_speeds,
                "power_curve": REALISTIC_2MW_CURVE,
                "rotor_diameter_m": 90.0,
                "turbine_count": 3,
                "shear": {
                    "method": "log_law",
                    "reference_height_m": 10.0,
                    "hub_height_m": 90.0,
                    "roughness_length_m": 0.03,
                },
                "air_density": {
                    "temperatures_c": [2.0, 8.0, 15.0, 22.0],
                    "pressures_pa": [101_000.0, 101_325.0, 100_800.0, 101_500.0],
                    "regulation_type": "pitch_regulated",
                },
                "jensen_wake": {
                    "thrust_coefficient_ct": 0.8,
                    "downwind_distances_m": [450.0, 900.0],
                },
                "curtailment_limits_kw": [4000.0, 4000.0, 3000.0, 3000.0],
            }
        )
        assert with_jensen["gross_energy_kwh"] == pytest.approx(
            no_wake["gross_energy_kwh"], rel=1e-12
        )
        assert with_jensen["wake_loss_kwh"] > 0.0
        assert with_jensen["curtailed_energy_kwh"] > 0.0
        assert with_jensen["net_energy_kwh"] < no_wake["net_energy_kwh"]
        assert with_jensen["all_reconciled"] is True

    def test_stall_regulated_time_series_and_wake_loss_factor(self) -> None:
        res = wt.simulate_wind_farm_yield(
            {
                "wind_speeds_m_s": [8.0, 10.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "air_density": {
                    "temperatures_c": [0.0, 20.0],
                    "altitude_m": 500.0,
                    "regulation_type": "stall_regulated",
                },
                "wake_loss_factor": 0.1,
                "curtailment_limit_kw": 1000.0,
            }
        )
        assert res["regulation_type"] == "stall_regulated"
        assert res["wake_loss_kwh"] > 0.0
        assert res["curtailed_energy_kwh"] > 0.0
        assert res["all_reconciled"] is True

    def test_annual_8760_hourly_horizon_reconciliation(self) -> None:
        # Deterministic seasonal + diurnal synthetic wind series over 8,760 hours
        speeds_8760 = [
            max(
                0.0,
                7.8
                + 2.8 * math.sin(2.0 * math.pi * h / 8760.0)
                + 1.7 * math.cos(2.0 * math.pi * h / 24.0)
                + 1.2 * math.sin(2.0 * math.pi * h / 168.0),
            )
            for h in range(8760)
        ]
        res = wt.simulate_wind_farm_yield(
            {
                "wind_speeds_m_s": speeds_8760,
                "timestep_hours": 1.0,
                "turbine_count": 5,
                "power_curve": REALISTIC_2MW_CURVE,
                "rotor_diameter_m": 90.0,
                "cut_in_speed_m_s": 3.0,
                "cut_out_speed_m_s": 25.0,
                "air_density": {"temperature_c": 10.0, "altitude_m": 150.0},
                "jensen_wake": {
                    "thrust_coefficient_ct": 0.78,
                    "downwind_distances_m": [540.0],
                },
                "curtailment_limit_kw": 7500.0,
            }
        )
        assert res["step_count"] == 8760
        assert res["total_hours"] == 8760.0
        assert res["betz_compliant"] is True
        assert res["all_reconciled"] is True
        assert res["gross_energy_kwh"] > res["net_energy_kwh"] > 0.0
        assert res["wake_loss_kwh"] > 0.0
        assert res["curtailed_energy_kwh"] > 0.0
        assert 0.0 < res["capacity_factor_pct"] < 100.0
        assert math.isclose(
            res["full_load_hours"],
            res["net_energy_kwh"] / res["farm_rated_power_kw"],
            rel_tol=1e-12,
        )
        lhs = math.fsum(
            [
                res["gross_energy_kwh"],
                -res["wake_loss_kwh"],
                -res["curtailed_energy_kwh"],
            ]
        )
        assert math.isclose(lhs, res["net_energy_kwh"], rel_tol=1e-12)

    def test_annual_35040_15min_horizon_and_full_curtailment(self) -> None:
        speeds_35040 = [
            max(
                0.0,
                8.2
                + 3.0 * math.cos(2.0 * math.pi * q / 35_040.0)
                + 1.9 * math.sin(2.0 * math.pi * q / 96.0),
            )
            for q in range(35_040)
        ]
        res = wt.simulate_wind_farm_yield(
            {
                "wind_speeds_m_s": speeds_35040,
                "timestep_hours": 0.25,
                "turbine_count": 4,
                "power_curve": REALISTIC_2MW_CURVE,
                "rotor_diameter_m": 90.0,
                "wake_loss_factor": 0.08,
                "curtailment_limit_kw": 6000.0,
            }
        )
        assert res["step_count"] == 35_040
        assert res["total_hours"] == 8760.0
        assert res["all_reconciled"] is True
        assert res["betz_compliant"] is True
        assert res["gross_energy_kwh"] > res["net_energy_kwh"] > 0.0

        # 100% curtailment edge case: net == 0, reconciliation still exact via scaled tolerance
        curt_all = wt.simulate_wind_farm_yield(
            {
                "wind_speeds_m_s": speeds_35040[:200],
                "timestep_hours": 0.25,
                "turbine_count": 4,
                "power_curve": REALISTIC_2MW_CURVE,
                "wake_loss_factor": 0.05,
                "curtailment_limit_kw": 0.0,
            }
        )
        assert curt_all["net_energy_kwh"] == 0.0
        assert curt_all["capacity_factor_pct"] == 0.0
        assert curt_all["all_reconciled"] is True

    def test_pressures_series_with_scalar_temperature_k_exact_density(self) -> None:
        res_k = wt.simulate_wind_farm_yield(
            {
                "wind_speeds_m_s": [8.0, 10.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "air_density": {
                    "pressures_pa": [101_325.0, 101_325.0],
                    "temperature_k": 253.15,
                    "regulation_type": "pitch_regulated",
                },
                "include_timeseries": True,
            }
        )
        res_c = wt.simulate_wind_farm_yield(
            {
                "wind_speeds_m_s": [8.0, 10.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "air_density": {
                    "pressures_pa": [101_325.0, 101_325.0],
                    "temperature_c": -20.0,
                    "regulation_type": "pitch_regulated",
                },
                "include_timeseries": True,
            }
        )
        expected_rho = 101_325.0 / (287.058 * 253.15)
        expected_ws_factor = (expected_rho / 1.225) ** (1.0 / 3.0)
        assert math.isclose(res_k["air_density_kg_m3"], expected_rho, rel_tol=1e-12)
        assert math.isclose(
            res_k["effective_wind_speeds_m_s"][0],
            8.0 * expected_ws_factor,
            rel_tol=1e-12,
        )
        assert math.isclose(
            res_k["net_energy_kwh"], res_c["net_energy_kwh"], rel_tol=1e-12
        )
        assert res_k["all_reconciled"] is True

    @pytest.mark.parametrize(
        "bad_payload",
        [
            {"power_curve": REALISTIC_2MW_CURVE},
            {"wind_speeds_m_s": [8.0]},
            {"wind_speeds_m_s": [], "power_curve": REALISTIC_2MW_CURVE},
            {"wind_speeds_m_s": [8.0], "power_curve": [(3.0, 0.0)]},
            {"wind_speeds_m_s": [8.0], "power_curve": [(0.0, 10.0), (10.0, 1000.0)]},
            {"wind_speeds_m_s": [8.0], "power_curve": [(5.0, 100.0), (5.0, 200.0)]},
            {"wind_speeds_m_s": [8.0], "power_curve": [(0.0, 0.0), (10.0, 0.0)]},
            {
                "wind_speeds_m_s": [8.0],
                "power_curve": [{"wind_speed_m_s": 5.0}, {"wind_speed_m_s": 10.0}],
            },
            {"wind_speeds_m_s": [8.0], "power_curve": [123, 456]},
            {"wind_speeds_m_s": [8.0], "power_curve": "bad"},
            {
                "wind_speeds_m_s": [8.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "cut_in_speed_m_s": 12.0,
                "cut_out_speed_m_s": 10.0,
            },
            {
                "wind_speeds_m_s": [8.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "wake_loss_factor": 0.1,
                "jensen_wake": {
                    "rotor_diameter_m": 90.0,
                    "thrust_coefficient_ct": 0.8,
                    "downwind_distances_m": [450.0],
                },
            },
            {
                "wind_speeds_m_s": [8.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "rotor_diameter_m": 90.0,
                "jensen_wake": {
                    "rotor_diameter_m": 100.0,
                    "thrust_coefficient_ct": 0.8,
                    "downwind_distances_m": [450.0],
                },
            },
            {
                "wind_speeds_m_s": [8.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "curtailment_limit_kw": 500.0,
                "curtailment_limits_kw": [500.0],
            },
            {
                "wind_speeds_m_s": [8.0, 9.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "curtailment_limits_kw": [500.0],
            },
            {
                "wind_speeds_m_s": [8.0, 9.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "air_density": {"temperatures_c": [15.0]},
            },
            {
                "wind_speeds_m_s": [8.0, 9.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "air_density": {"pressures_pa": [101_325.0]},
            },
            {
                "wind_speeds_m_s": [8.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "air_density": {"temperatures_c": [-280.0]},
            },
            {
                "wind_speeds_m_s": [8.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "air_density": {"temperatures_c": [15.0], "temperature_c": 15.0},
            },
            {
                "wind_speeds_m_s": [8.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "air_density": {"temperatures_c": [15.0], "temperature_k": 288.15},
            },
            {
                "wind_speeds_m_s": [8.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "air_density": {"temperatures_c": [15.0], "pressure_pa": -100.0},
            },
            {
                "wind_speeds_m_s": [8.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "air_density": {"temperatures_c": [15.0], "altitude_m": 20_000.0},
            },
            {
                "wind_speeds_m_s": [8.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "air_density": {"pressures_pa": [101_325.0], "pressure_pa": 101_325.0},
            },
            {
                "wind_speeds_m_s": [8.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "air_density": {"pressures_pa": [101_325.0], "temperature_k": -100.0},
            },
            {
                "wind_speeds_m_s": [8.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "air_density": {
                    "pressures_pa": [101_325.0],
                    "temperature_k": float("nan"),
                },
            },
            {
                "wind_speeds_m_s": [8.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "air_density": {"pressures_pa": [101_325.0], "temperature_k": 0.0},
            },
            {
                "wind_speeds_m_s": [8.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "air_density": {"pressures_pa": [101_325.0], "temperature_c": -273.15},
            },
            {
                "wind_speeds_m_s": [8.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "air_density": {
                    "pressures_pa": [101_325.0],
                    "temperature_c": 15.0,
                    "temperature_k": 288.15,
                },
            },
            {
                "wind_speeds_m_s": [8.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "air_density": {
                    "temperatures_c": [15.0],
                    "pressure_pa": 101_325.0,
                    "altitude_m": 0.0,
                },
            },
            {
                "wind_speeds_m_s": [8.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "air_density": {"temperatures_c": [15.0], "air_density_kg_m3": 1.225},
            },
            {
                "wind_speeds_m_s": [8.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "air_density": {"temperatures_c": [15.0], "regulation_type": "unknown"},
            },
            {
                "wind_speeds_m_s": [8.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "turbine_count": 0,
            },
            {
                "wind_speeds_m_s": [8.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "turbine_count": True,
            },
            {
                "wind_speeds_m_s": [8.0],
                "power_curve": REALISTIC_2MW_CURVE,
                "include_timeseries": 1,
            },
            {"wind_speeds_m_s": [float("nan")], "power_curve": REALISTIC_2MW_CURVE},
        ],
    )
    def test_invalid_inputs_rejected(self, bad_payload: dict[str, Any]) -> None:
        with pytest.raises(ValueError):
            wt.simulate_wind_farm_yield(bad_payload)

    def test_non_dict_payload_rejected_for_all_public_functions(self) -> None:
        for fn in (
            wt.extrapolate_hub_wind_speed,
            wt.normalize_wind_air_density,
            wt.compute_jensen_wake_velocity,
            wt.simulate_wind_farm_yield,
        ):
            with pytest.raises(ValueError):
                fn("not_a_dict")  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 5. AST Stdlib Purity & Zero Bare sum() Verification
# ---------------------------------------------------------------------------


class TestModulePurityAndHygiene:
    def test_ast_stdlib_imports_only_and_zero_bare_sum(self) -> None:
        source_path = Path(inspect.getfile(wt))
        tree = ast.parse(source_path.read_text(encoding="utf-8"))

        allowed_imports = {"__future__", "math", "collections.abc", "typing"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name in allowed_imports, (
                        f"Disallowed import: {alias.name}"
                    )
            elif isinstance(node, ast.ImportFrom):
                assert node.level == 0, "Relative imports are disallowed"
                assert node.module in allowed_imports, (
                    f"Disallowed from-import: {node.module}"
                )
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name) and node.func.id == "sum":
                    pytest.fail("Bare sum() call found; use math.fsum() instead")
