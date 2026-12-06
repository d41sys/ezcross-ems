"""Comprehensive tests for agrivoltaics_co_optimization calculation module."""

from __future__ import annotations

import copy
import math
import random
from typing import Any

import pytest

from app.services.calculations.agrivoltaics_co_optimization import (
    CROP_PRESETS,
    DIN_SPEC_91434_MIN_YIELD_RATIO,
    calculate_agrivoltaics_co_optimization,
    compute_bifacial_agrivoltaic_irradiance,
    evaluate_crop_microclimate,
)


def _synthetic_day_profile(
    *,
    latitude_deg: float = 52.1,
    start_day_of_year: int = 172,
    num_days: int = 1,
    dt_hours: float = 1.0,
    peak_ghi_w_m2: float = 820.0,
    base_price_eur_mwh: float = 75.0,
    negative_midday_price: float | None = None,
    cloud_factor_by_day: list[float] | None = None,
) -> tuple[list[float], list[float]]:
    """Build deterministic realistic GHI and EPEX price series."""
    steps_per_day = round(24.0 / dt_hours)
    ghi: list[float] = []
    prices: list[float] = []
    lat_rad = math.radians(latitude_deg)

    for day in range(num_days):
        doy = ((start_day_of_year - 1 + day) % 365) + 1
        decl_rad = math.radians(
            23.45 * math.sin(math.radians((360.0 / 365.0) * (284.0 + doy)))
        )
        cloud = cloud_factor_by_day[day] if cloud_factor_by_day is not None else 1.0
        for s in range(steps_per_day):
            hour = s * dt_hours
            ha_rad = math.radians(15.0 * (hour - 12.0))
            sin_alpha = math.sin(lat_rad) * math.sin(decl_rad) + math.cos(
                lat_rad
            ) * math.cos(decl_rad) * math.cos(ha_rad)
            if sin_alpha > 0.0:
                ghi_val = peak_ghi_w_m2 * cloud * (sin_alpha**1.15)
            else:
                ghi_val = 0.0
            ghi.append(ghi_val)

            if negative_midday_price is not None and 10.5 <= hour <= 14.5:
                prices.append(negative_midday_price)
            elif 7.0 <= hour <= 9.5 or 17.5 <= hour <= 20.5:
                prices.append(base_price_eur_mwh * 1.4)
            else:
                prices.append(base_price_eur_mwh)
    return ghi, prices


# ---------------------------------------------------------------------------
# 1. Solar Geometry Symmetries & Irradiance Decomposition
# ---------------------------------------------------------------------------
class TestSolarGeometryAndSymmetry:
    def test_morning_afternoon_mirror_symmetry_nh(self) -> None:
        for dt in (1.0, 2.5, 4.0, 5.5):
            am = compute_bifacial_agrivoltaic_irradiance(
                {
                    "latitude_deg": 52.1,
                    "day_of_year": 172,
                    "solar_hour": 12.0 - dt,
                    "dni_w_m2": 680.0,
                    "dhi_w_m2": 120.0,
                    "collector_width_m": 2.0,
                    "row_pitch_m": 5.0,
                    "hub_height_m": 2.8,
                }
            )
            pm = compute_bifacial_agrivoltaic_irradiance(
                {
                    "latitude_deg": 52.1,
                    "day_of_year": 172,
                    "solar_hour": 12.0 + dt,
                    "dni_w_m2": 680.0,
                    "dhi_w_m2": 120.0,
                    "collector_width_m": 2.0,
                    "row_pitch_m": 5.0,
                    "hub_height_m": 2.8,
                }
            )
            assert am["solar_elevation_deg"] == pytest.approx(
                pm["solar_elevation_deg"], abs=1e-11
            )
            assert (
                am["solar_azimuth_deg"] + pm["solar_azimuth_deg"]
            ) % 360.0 == pytest.approx(0.0, abs=1e-10)
            assert am["transverse_profile_angle_deg"] == pytest.approx(
                -pm["transverse_profile_angle_deg"], abs=1e-11
            )
            assert am["tracker_angle_deg"] == pytest.approx(
                -pm["tracker_angle_deg"], abs=1e-11
            )
            assert am["front_poa_w_m2"] == pytest.approx(
                pm["front_poa_w_m2"], abs=1e-10
            )
            assert am["rear_poa_w_m2"] == pytest.approx(pm["rear_poa_w_m2"], abs=1e-10)
            assert am["ground_irradiance_avg_w_m2"] == pytest.approx(
                pm["ground_irradiance_avg_w_m2"], abs=1e-10
            )
            assert am["p_ac_kw"] == pytest.approx(pm["p_ac_kw"], abs=1e-10)

    def test_equinox_noon_cardinal_angles_nh_and_sh(self) -> None:
        # Day 81 is March equinox (Cooper declination ~= 0)
        nh = compute_bifacial_agrivoltaic_irradiance(
            {
                "latitude_deg": 50.0,
                "day_of_year": 81,
                "solar_hour": 12.0,
                "dni_w_m2": 700.0,
                "dhi_w_m2": 100.0,
            }
        )
        sh = compute_bifacial_agrivoltaic_irradiance(
            {
                "latitude_deg": -35.0,
                "day_of_year": 81,
                "solar_hour": 12.0,
                "dni_w_m2": 700.0,
                "dhi_w_m2": 100.0,
            }
        )
        assert nh["solar_azimuth_deg"] == pytest.approx(180.0, abs=1e-6)
        assert nh["solar_elevation_deg"] == pytest.approx(40.0, abs=0.5)
        assert nh["tracker_angle_deg"] == pytest.approx(0.0, abs=1e-9)
        assert sh["solar_azimuth_deg"] == pytest.approx(0.0, abs=1e-6)
        assert sh["solar_elevation_deg"] == pytest.approx(55.0, abs=0.5)

    def test_direct_angles_match_astronomical_mode(self) -> None:
        astro = compute_bifacial_agrivoltaic_irradiance(
            {
                "latitude_deg": 51.4,
                "day_of_year": 140,
                "solar_hour": 9.25,
                "dni_w_m2": 620.0,
                "dhi_w_m2": 140.0,
            }
        )
        direct = compute_bifacial_agrivoltaic_irradiance(
            {
                "solar_elevation_deg": astro["solar_elevation_deg"],
                "solar_azimuth_deg": astro["solar_azimuth_deg"],
                "dni_w_m2": 620.0,
                "dhi_w_m2": 140.0,
            }
        )
        for key in (
            "transverse_profile_angle_deg",
            "tracker_angle_deg",
            "front_poa_w_m2",
            "rear_poa_w_m2",
            "ground_irradiance_avg_w_m2",
            "p_ac_kw",
        ):
            assert direct[key] == pytest.approx(astro[key], abs=1e-11)

    def test_nighttime_zeros_irradiance_and_power(self) -> None:
        night = compute_bifacial_agrivoltaic_irradiance(
            {
                "solar_elevation_deg": -10.0,
                "solar_azimuth_deg": 10.0,
                "dni_w_m2": 500.0,
                "dhi_w_m2": 100.0,
                "ambient_temp_c": 12.0,
            }
        )
        assert night["is_daytime"] is False
        assert night["ghi_w_m2"] == 0.0
        assert night["front_poa_w_m2"] == 0.0
        assert night["rear_poa_w_m2"] == 0.0
        assert night["ground_irradiance_avg_w_m2"] == 0.0
        assert night["p_ac_kw"] == 0.0
        assert night["cell_temp_c"] == 12.0

    def test_ghi_erbs_decomposition_reconstructs_ghi(self) -> None:
        for ghi_val in (0.0, 50.0, 250.0, 600.0, 950.0):
            for elev in (0.5, 10.0, 35.0, 65.0):
                res = compute_bifacial_agrivoltaic_irradiance(
                    {
                        "solar_elevation_deg": elev,
                        "solar_azimuth_deg": 150.0,
                        "ghi_w_m2": ghi_val,
                    }
                )
                reconstructed = (
                    res["dni_w_m2"] * math.sin(math.radians(elev)) + res["dhi_w_m2"]
                )
                assert reconstructed == pytest.approx(ghi_val, abs=1e-9)
                assert res["ghi_w_m2"] == pytest.approx(ghi_val, abs=1e-9)


# ---------------------------------------------------------------------------
# 2. Exact Backtracking Zero-Self-Shading Identity
# ---------------------------------------------------------------------------
class TestBacktrackingIdentity:
    def test_exact_zero_self_shading_and_shadow_edge_clearance(self) -> None:
        for gcr in (0.20, 0.35, 0.50, 0.65):
            width = 2.0
            pitch = width / gcr
            for az in (90.0, 110.0, 250.0, 270.0):
                for elev in (2.0, 5.0, 10.0, 15.0, 25.0, 40.0, 60.0, 80.0):
                    bt = compute_bifacial_agrivoltaic_irradiance(
                        {
                            "solar_elevation_deg": elev,
                            "solar_azimuth_deg": az,
                            "dni_w_m2": 750.0,
                            "dhi_w_m2": 100.0,
                            "collector_width_m": width,
                            "row_pitch_m": pitch,
                            "hub_height_m": 3.0,
                            "max_tilt_deg": 60.0,
                            "tracking_mode": "backtracking",
                        }
                    )
                    assert bt["row_self_shading_fraction"] == pytest.approx(
                        0.0, abs=1e-12
                    )

                    theta_t = math.radians(bt["transverse_profile_angle_deg"])
                    theta_bt = math.radians(bt["backtracking_angle_deg"])
                    # Geometric shade-free clearance identity:
                    # cos(theta_T - theta_bt) <= cos(theta_T) / GCR
                    assert math.cos(theta_t - theta_bt) <= (
                        math.cos(theta_t) / gcr + 1e-11
                    )

                    if (
                        bt["backtracking_active"]
                        and abs(bt["backtracking_angle_deg"]) < 59.999
                    ):
                        # Exact shadow-edge clearance equality!
                        assert math.cos(theta_t - theta_bt) == pytest.approx(
                            math.cos(theta_t) / gcr, rel=1e-10
                        )
                        assert bt["ground_beam_shadow_fraction"] == pytest.approx(
                            1.0, abs=1e-10
                        )

    def test_true_tracking_self_shades_when_cos_theta_below_gcr(self) -> None:
        # Sun at East (az=90), elevation=15 deg -> theta_T = -75 deg, cos(75)=0.2588 < GCR=0.5
        true_res = compute_bifacial_agrivoltaic_irradiance(
            {
                "solar_elevation_deg": 15.0,
                "solar_azimuth_deg": 90.0,
                "dni_w_m2": 700.0,
                "dhi_w_m2": 80.0,
                "gcr": 0.50,
                "hub_height_m": 3.0,
                "max_tilt_deg": 80.0,
                "tracking_mode": "true_tracking",
            }
        )
        bt_res = compute_bifacial_agrivoltaic_irradiance(
            {
                "solar_elevation_deg": 15.0,
                "solar_azimuth_deg": 90.0,
                "dni_w_m2": 700.0,
                "dhi_w_m2": 80.0,
                "gcr": 0.50,
                "hub_height_m": 3.0,
                "max_tilt_deg": 80.0,
                "tracking_mode": "backtracking",
            }
        )
        expected_shade = 1.0 - math.cos(math.radians(75.0)) / 0.50
        assert true_res["row_self_shading_fraction"] == pytest.approx(
            expected_shade, rel=1e-10
        )
        assert true_res["row_self_shading_fraction"] > 0.45
        assert bt_res["backtracking_active"] is True
        assert bt_res["row_self_shading_fraction"] == pytest.approx(0.0, abs=1e-12)
        assert abs(bt_res["tracker_angle_deg"]) < abs(true_res["tracker_angle_deg"])


# ---------------------------------------------------------------------------
# 3. Bifacial View-Factor Physics, Monotonicity & Ground PAR Conservation
# ---------------------------------------------------------------------------
class TestBifacialViewFactorsAndConservation:
    def test_hottel_view_factor_conservation_and_limits(self) -> None:
        for gcr in (0.15, 0.35, 0.50, 0.75):
            for angle in (0.0, 15.0, 30.0, 45.0, 60.0, 90.0):
                res = compute_bifacial_agrivoltaic_irradiance(
                    {
                        "solar_elevation_deg": 50.0,
                        "solar_azimuth_deg": 160.0,
                        "dni_w_m2": 650.0,
                        "dhi_w_m2": 150.0,
                        "gcr": gcr,
                        "collector_width_m": 2.0,
                        "hub_height_m": 3.0,
                        "max_tilt_deg": 90.0,
                        "tracking_mode": "explicit_angle",
                        "tracker_angle_deg": angle,
                    }
                )
                vf_sum = (
                    gcr * (res["vf_front_to_sky"] + res["vf_rear_to_sky"])
                    + res["vf_ground_to_sky"]
                )
                assert vf_sum == pytest.approx(1.0, abs=1e-12)

                # Exact ground radiative conservation: ground_avg + array_intercepted == GHI
                assert (
                    res["ground_irradiance_avg_w_m2"] + res["array_intercepted_w_m2"]
                ) == pytest.approx(res["ghi_w_m2"], abs=1e-10)

                if angle == 0.0:
                    assert res["vf_front_to_sky"] == pytest.approx(1.0, abs=1e-12)
                    assert res["vf_rear_to_sky"] == pytest.approx(0.0, abs=1e-12)
                    assert res["vf_ground_to_sky"] == pytest.approx(
                        1.0 - gcr, abs=1e-12
                    )
                if angle == 90.0:
                    assert res["vf_front_to_sky"] == pytest.approx(
                        res["vf_rear_to_sky"], abs=1e-12
                    )
                    assert res["vf_front_to_ground"] == pytest.approx(
                        res["vf_rear_to_ground"], abs=1e-12
                    )

    def test_bifacial_gain_monotonicity_albedo_bifaciality_hub_height(self) -> None:
        base: dict[str, Any] = {
            "solar_elevation_deg": 55.0,
            "solar_azimuth_deg": 170.0,
            "dni_w_m2": 720.0,
            "dhi_w_m2": 140.0,
            "collector_width_m": 2.0,
            "row_pitch_m": 5.0,
            "hub_height_m": 2.5,
            "albedo": 0.25,
            "bifaciality": 0.75,
        }

        # Monotonic in albedo
        albedo_gains = [
            compute_bifacial_agrivoltaic_irradiance({**base, "albedo": alb})[
                "bifacial_gain_ratio"
            ]
            for alb in (0.0, 0.15, 0.30, 0.50, 0.70)
        ]
        for a, b in zip(albedo_gains[:-1], albedo_gains[1:], strict=True):
            assert b > a

        # Monotonic in bifaciality
        bif_gains = [
            compute_bifacial_agrivoltaic_irradiance({**base, "bifaciality": bif})[
                "bifacial_gain_ratio"
            ]
            for bif in (0.0, 0.30, 0.60, 0.80, 0.95)
        ]
        assert bif_gains[0] == 0.0
        for a, b in zip(bif_gains[:-1], bif_gains[1:], strict=True):
            assert b > a

        # Monotonic in hub_height_m (elevated agrivoltaics increases rear view of unshaded ground)
        height_gains = [
            compute_bifacial_agrivoltaic_irradiance({**base, "hub_height_m": h})[
                "bifacial_gain_ratio"
            ]
            for h in (1.0, 1.8, 2.8, 4.0, 6.0)
        ]
        for a, b in zip(height_gains[:-1], height_gains[1:], strict=True):
            assert b > a

    def test_fixed_south_facing_and_rear_beam_conservation(self) -> None:
        # South-facing fixed tilt + feathered rear-illuminated angle both conserve GHI
        south = compute_bifacial_agrivoltaic_irradiance(
            {
                "solar_elevation_deg": 45.0,
                "solar_azimuth_deg": 180.0,
                "dni_w_m2": 800.0,
                "dhi_w_m2": 100.0,
                "tracking_mode": "fixed_tilt",
                "fixed_tilt_deg": 45.0,
                "fixed_azimuth_deg": 180.0,
                "gcr": 0.40,
            }
        )
        assert south["aoi_front_deg"] == pytest.approx(0.0, abs=1e-9)
        assert (
            south["ground_irradiance_avg_w_m2"] + south["array_intercepted_w_m2"]
        ) == pytest.approx(south["ghi_w_m2"], abs=1e-10)

        # Sun in West (az=270, el=30 -> theta_T=+60), panel tilted East (-60) -> rear illuminated!
        rear_lit = compute_bifacial_agrivoltaic_irradiance(
            {
                "solar_elevation_deg": 30.0,
                "solar_azimuth_deg": 270.0,
                "dni_w_m2": 700.0,
                "dhi_w_m2": 100.0,
                "tracking_mode": "explicit_angle",
                "tracker_angle_deg": -60.0,
                "gcr": 0.35,
            }
        )
        assert rear_lit["front_beam_w_m2"] == pytest.approx(0.0, abs=1e-12)
        assert rear_lit["rear_beam_w_m2"] > 0.0
        assert (
            rear_lit["ground_irradiance_avg_w_m2"] + rear_lit["array_intercepted_w_m2"]
        ) == pytest.approx(rear_lit["ghi_w_m2"], abs=1e-10)

    def test_faiman_cooling_and_inverter_clipping(self) -> None:
        calm = compute_bifacial_agrivoltaic_irradiance(
            {
                "solar_elevation_deg": 65.0,
                "solar_azimuth_deg": 180.0,
                "dni_w_m2": 950.0,
                "dhi_w_m2": 180.0,
                "wind_speed_m_s": 0.5,
                "dc_capacity_kw": 150.0,
                "inverter_ac_kw": 100.0,
            }
        )
        windy = compute_bifacial_agrivoltaic_irradiance(
            {
                "solar_elevation_deg": 65.0,
                "solar_azimuth_deg": 180.0,
                "dni_w_m2": 950.0,
                "dhi_w_m2": 180.0,
                "wind_speed_m_s": 6.0,
                "dc_capacity_kw": 150.0,
                "inverter_ac_kw": 100.0,
            }
        )
        assert windy["cell_temp_c"] < calm["cell_temp_c"]
        assert windy["p_dc_kw"] > calm["p_dc_kw"]
        assert calm["p_ac_kw"] == pytest.approx(100.0, abs=1e-9)
        assert calm["clipped_ac_kw"] > 0.0


# ---------------------------------------------------------------------------
# 4. Crop PAR / DLI Microclimate, Water Savings & DIN SPEC 91434
# ---------------------------------------------------------------------------
class TestCropMicroclimate:
    def test_zero_shade_identity_and_exact_dli_units(self) -> None:
        # 10 hours at 500 W/m^2 -> PPFD = 1020 umol/(m^2*s), DLI = 1020*10*0.0036 = 36.72
        ghi = [0.0] * 7 + [500.0] * 10 + [0.0] * 7
        res = evaluate_crop_microclimate(
            {
                "ground_irradiance_w_m2": ghi,
                "reference_ghi_w_m2": ghi,
                "dt_hours": 1.0,
                "crop_type": "potato",
                "pv_energy_kwh": 0.0,
                "pv_reference_energy_kwh": 1000.0,
            }
        )
        assert res["mean_dli_agri_mol_m2_day"] == pytest.approx(36.72, rel=1e-12)
        assert res["peak_ground_ppfd_umol_m2_s"] == pytest.approx(1020.0, rel=1e-12)
        assert res["crop_yield_ratio"] == pytest.approx(1.0, abs=1e-12)
        assert res["water_saved_m3"] == pytest.approx(0.0, abs=1e-12)
        assert res["din_spec_91434_compliant"] is True
        assert res["land_equivalent_ratio"] == pytest.approx(1.0, abs=1e-12)
        assert res["ler_compliant"] is True

    def test_shade_tolerant_vs_sun_loving_and_din_91434_gate(self) -> None:
        # Moderate spring day (~20.6 mol/m^2/day) with 58% shading -> ground DLI ~8.6
        ref_ghi = [0.0] * 7 + [280.0] * 10 + [0.0] * 7
        ground = [0.42 * g for g in ref_ghi]

        lettuce = evaluate_crop_microclimate(
            {
                "ground_irradiance_w_m2": ground,
                "reference_ghi_w_m2": ref_ghi,
                "crop_type": "lettuce",
                "pv_energy_kwh": 750.0,
                "pv_reference_energy_kwh": 1000.0,
            }
        )
        maize = evaluate_crop_microclimate(
            {
                "ground_irradiance_w_m2": ground,
                "reference_ghi_w_m2": ref_ghi,
                "crop_type": "maize",
                "pv_energy_kwh": 750.0,
                "pv_reference_energy_kwh": 1000.0,
            }
        )
        assert lettuce["crop_yield_ratio"] > maize["crop_yield_ratio"]
        assert lettuce["din_spec_91434_compliant"] is True
        assert maize["crop_yield_ratio"] < DIN_SPEC_91434_MIN_YIELD_RATIO
        assert maize["din_spec_91434_compliant"] is False
        assert maize["crop_yield_deficit_ratio"] > 0.0
        assert lettuce["land_equivalent_ratio"] > 1.4
        assert lettuce["water_saved_m3"] > 0.0
        assert lettuce["water_savings_eur"] > 0.0

    def test_photoinhibition_relief_for_shade_tolerant_lettuce(self) -> None:
        # Very bright summer day: DLI_ref ~= 48 mol/(m^2*day) (> 26 photoinhibition threshold)
        ref_ghi = [0.0] * 6 + [545.0] * 12 + [0.0] * 6
        ground = [0.65 * g for g in ref_ghi]
        res = evaluate_crop_microclimate(
            {
                "ground_irradiance_w_m2": ground,
                "reference_ghi_w_m2": ref_ghi,
                "crop_type": "lettuce",
            }
        )
        assert res["crop_yield_ratio"] > 1.0
        assert res["din_spec_91434_compliant"] is True

    def test_all_presets_and_custom_crop(self) -> None:
        ref_ghi = [0.0] * 6 + [400.0] * 12 + [0.0] * 6
        ground = [0.75 * g for g in ref_ghi]
        for crop_name in CROP_PRESETS:
            out = evaluate_crop_microclimate(
                {
                    "ground_irradiance_w_m2": ground,
                    "reference_ghi_w_m2": ref_ghi,
                    "crop_type": crop_name,
                }
            )
            assert out["crop_type"] == crop_name
            assert out["crop_yield_ratio"] > 0.7

        custom = evaluate_crop_microclimate(
            {
                "ground_irradiance_w_m2": ground,
                "reference_ghi_w_m2": ref_ghi,
                "crop_type": "custom",
                "dli_half_sat_mol_m2_day": 8.0,
                "dli_optimal_mol_m2_day": 20.0,
                "dli_photoinhibition_mol_m2_day": 40.0,
                "photoinhibition_penalty_per_mol": 0.005,
                "reference_yield_t_ha": 25.0,
                "crop_price_eur_per_t": 1200.0,
                "baseline_irrigation_m3_ha_yr": 2000.0,
                "water_saving_sensitivity": 0.30,
                "horizon_fraction": 1.0,
            }
        )
        assert custom["crop_type"] == "custom"
        assert custom["crop_revenue_eur"] > 20_000.0

    def test_zero_irradiance_handles_cleanly(self) -> None:
        zeros = [0.0] * 24
        out = evaluate_crop_microclimate(
            {
                "ground_irradiance_w_m2": zeros,
                "reference_ghi_w_m2": zeros,
                "crop_type": "wheat",
            }
        )
        assert out["crop_yield_ratio"] == 0.0
        assert out["par_transmission_ratio"] == 1.0
        assert out["water_saved_m3"] == 0.0


# ---------------------------------------------------------------------------
# 5. Crop-Aware Dynamic Tracker Tilt Co-Optimization
# ---------------------------------------------------------------------------
class TestAgrivoltaicsCoOptimization:
    def test_negative_epex_feathering_boosts_both_pv_revenue_and_crop_dli(self) -> None:
        # 5-day spring/summer Dutch Agri-PV scenario with midday negative EPEX (-90 EUR/MWh)
        ghi, prices = _synthetic_day_profile(
            latitude_deg=52.1,
            start_day_of_year=135,
            num_days=5,
            dt_hours=1.0,
            peak_ghi_w_m2=760.0,
            base_price_eur_mwh=65.0,
            negative_midday_price=-90.0,
        )
        res = calculate_agrivoltaics_co_optimization(
            {
                "latitude_deg": 52.1,
                "start_day_of_year": 135,
                "ghi_w_m2": ghi,
                "epex_price_eur_per_mwh": prices,
                "dt_hours": 1.0,
                "crop_type": "potato",
                "dc_capacity_kw": 600.0,
                "collector_width_m": 2.0,
                "row_pitch_m": 5.5,
                "hub_height_m": 2.8,
                "land_area_ha": 1.0,
                "allow_negative_price_curtailment": False,
            }
        )
        pv_only = res["strategies"]["pv_only_tracking"]
        fixed = res["strategies"]["fixed_tilt_baseline"]
        opt = res["strategies"]["crop_aware_co_optimized"]
        comp = res["comparison"]

        assert comp["strict_dominance_over_baselines"] is True
        assert opt["total_value_eur"] > pv_only["total_value_eur"]
        assert opt["total_value_eur"] > fixed["total_value_eur"]

        # Negative-EPEX feathering boosts BOTH electricity revenue AND crop DLI simultaneously!
        assert opt["feathered_negative_price_steps"] > 0
        assert opt["pv_revenue_eur"] > pv_only["pv_revenue_eur"]
        assert comp["negative_price_pv_revenue_saved_eur"] > 0.0
        assert comp["negative_price_extra_ground_par_kwh_m2"] > 0.0
        assert opt["mean_dli_mol_m2_day"] > pv_only["mean_dli_mol_m2_day"]
        assert opt["crop_yield_ratio"] > pv_only["crop_yield_ratio"]
        assert opt["din_spec_91434_compliant"] is True
        assert opt["land_equivalent_ratio"] > 1.0
        assert pv_only["mean_row_self_shading_fraction"] == pytest.approx(
            0.0, abs=1e-12
        )

    def test_negative_epex_with_inverter_curtailment_still_feathers_for_free_par(
        self,
    ) -> None:
        ghi, prices = _synthetic_day_profile(
            latitude_deg=52.1,
            start_day_of_year=135,
            num_days=3,
            dt_hours=1.0,
            peak_ghi_w_m2=650.0,
            base_price_eur_mwh=70.0,
            negative_midday_price=-50.0,
        )
        res = calculate_agrivoltaics_co_optimization(
            {
                "latitude_deg": 52.1,
                "start_day_of_year": 135,
                "ghi_w_m2": ghi,
                "epex_price_eur_per_mwh": prices,
                "crop_type": "berries",
                "dc_capacity_kw": 500.0,
                "allow_negative_price_curtailment": True,
            }
        )
        opt = res["strategies"]["crop_aware_co_optimized"]
        pv_only = res["strategies"]["pv_only_tracking"]
        assert opt["pv_negative_price_revenue_eur"] == pytest.approx(0.0, abs=1e-12)
        assert opt["feathered_negative_price_steps"] > 0
        assert opt["mean_dli_mol_m2_day"] > pv_only["mean_dli_mol_m2_day"]
        assert res["comparison"]["strict_dominance_over_baselines"] is True

    def test_low_dli_high_value_crop_shifts_tilt_even_under_positive_prices(
        self,
    ) -> None:
        # High-value berries on cloudy/low-price spring days: crop marginal DLI beats PV revenue
        ghi, prices = _synthetic_day_profile(
            latitude_deg=52.1,
            start_day_of_year=110,
            num_days=5,
            dt_hours=1.0,
            peak_ghi_w_m2=420.0,
            base_price_eur_mwh=15.0,
            negative_midday_price=None,
        )
        res = calculate_agrivoltaics_co_optimization(
            {
                "latitude_deg": 52.1,
                "start_day_of_year": 110,
                "ghi_w_m2": ghi,
                "epex_price_eur_per_mwh": prices,
                "crop_type": "berries",
                "gcr": 0.55,
                "collector_width_m": 2.0,
                "hub_height_m": 2.5,
                "dc_capacity_kw": 400.0,
                "land_area_ha": 1.0,
                "horizon_fraction": 0.25,
            }
        )
        opt = res["strategies"]["crop_aware_co_optimized"]
        pv_only = res["strategies"]["pv_only_tracking"]
        assert opt["mean_dli_mol_m2_day"] > pv_only["mean_dli_mol_m2_day"]
        assert opt["crop_yield_ratio"] > pv_only["crop_yield_ratio"]
        assert opt["total_value_eur"] > pv_only["total_value_eur"]
        assert res["comparison"]["strict_dominance_over_baselines"] is True

    def test_south_facing_fixed_tilt_comparison_and_explicit_sun_series(self) -> None:
        ghi, prices = _synthetic_day_profile(
            latitude_deg=52.1,
            start_day_of_year=160,
            num_days=3,
            dt_hours=1.0,
            peak_ghi_w_m2=780.0,
            base_price_eur_mwh=60.0,
            negative_midday_price=-40.0,
        )
        # Compute explicit solar angles & dni/dhi for testing alternate input path
        elevs: list[float] = []
        azs: list[float] = []
        dnis: list[float] = []
        dhis: list[float] = []
        for idx, g_val in enumerate(ghi):
            doy = 160 + idx // 24
            hour = float(idx % 24)
            step = compute_bifacial_agrivoltaic_irradiance(
                {
                    "latitude_deg": 52.1,
                    "day_of_year": doy,
                    "solar_hour": hour,
                    "ghi_w_m2": g_val,
                }
            )
            elevs.append(step["solar_elevation_deg"])
            azs.append(step["solar_azimuth_deg"])
            dnis.append(step["dni_w_m2"])
            dhis.append(step["dhi_w_m2"])

        res = calculate_agrivoltaics_co_optimization(
            {
                "solar_elevation_deg": elevs,
                "solar_azimuth_deg": azs,
                "dni_w_m2": dnis,
                "dhi_w_m2": dhis,
                "epex_price_eur_per_mwh": prices,
                "ambient_temp_c": [
                    18.0 + 4.0 * math.sin(i / 4.0) for i in range(len(ghi))
                ],
                "wind_speed_m_s": [2.5] * len(ghi),
                "fixed_tilt_deg": 30.0,
                "fixed_tilt_azimuth_deg": 180.0,
                "crop_type": "lettuce",
                "dc_capacity_kw": 500.0,
            }
        )
        assert res["comparison"]["strict_dominance_over_baselines"] is True
        assert (
            res["strategies"]["crop_aware_co_optimized"]["land_equivalent_ratio"] > 1.2
        )

    def test_din_spec_91434_compliance_rescue_under_dense_gcr(self) -> None:
        # Dense GCR=0.68 with sun-loving maize on moderate-light days:
        # PV-only tracking over-shades below DIN 91434 (0.66), while crop-aware
        # co-optimization feathers during low-price hours to rescue DIN compliance!
        ghi, prices = _synthetic_day_profile(
            latitude_deg=52.1,
            start_day_of_year=130,
            num_days=4,
            dt_hours=1.0,
            peak_ghi_w_m2=520.0,
            base_price_eur_mwh=25.0,
            negative_midday_price=None,
        )
        res = calculate_agrivoltaics_co_optimization(
            {
                "latitude_deg": 52.1,
                "start_day_of_year": 130,
                "ghi_w_m2": ghi,
                "epex_price_eur_per_mwh": prices,
                "crop_type": "maize",
                "gcr": 0.68,
                "collector_width_m": 2.0,
                "hub_height_m": 2.5,
                "dc_capacity_kw": 350.0,
                "land_area_ha": 1.0,
                "horizon_fraction": 0.25,
                "din_noncompliance_penalty_eur": 4000.0,
            }
        )
        pv_only = res["strategies"]["pv_only_tracking"]
        opt = res["strategies"]["crop_aware_co_optimized"]
        assert pv_only["din_spec_91434_compliant"] is False
        assert pv_only["din_noncompliance_penalty_eur"] > 0.0
        assert opt["din_spec_91434_compliant"] is True
        assert opt["crop_yield_ratio"] >= DIN_SPEC_91434_MIN_YIELD_RATIO
        assert opt["total_value_eur"] > pv_only["total_value_eur"]
        assert res["comparison"]["strict_dominance_over_baselines"] is True


# ---------------------------------------------------------------------------
# 6. Full-Year 8,760h & 35,040-Step 15-Min MTU Zero-Drift Verification
# ---------------------------------------------------------------------------
class TestFullYearAndHighResolution:
    def test_full_year_8760h_zero_drift_and_dominance(self) -> None:
        rng = random.Random(2810)
        clouds = [0.45 + 0.55 * rng.random() for _ in range(365)]
        ghi, prices = _synthetic_day_profile(
            latitude_deg=52.1,
            start_day_of_year=1,
            num_days=365,
            dt_hours=1.0,
            peak_ghi_w_m2=880.0,
            base_price_eur_mwh=70.0,
            negative_midday_price=None,
            cloud_factor_by_day=clouds,
        )
        # Inject realistic NL summer weekend midday negative EPEX hours (~200 hours/yr)
        for day in range(110, 260, 3):
            for h in (11, 12, 13, 14):
                prices[day * 24 + h] = -45.0

        res = calculate_agrivoltaics_co_optimization(
            {
                "latitude_deg": 52.1,
                "start_day_of_year": 1,
                "ghi_w_m2": ghi,
                "epex_price_eur_per_mwh": prices,
                "dt_hours": 1.0,
                "crop_type": "potato",
                "dc_capacity_kw": 550.0,
                "collector_width_m": 2.0,
                "row_pitch_m": 5.5,
                "hub_height_m": 2.8,
                "land_area_ha": 1.0,
                "include_timeseries": True,
            }
        )
        assert res["horizon"]["num_steps"] == 8760
        assert res["horizon"]["num_days"] == 365
        assert res["horizon"]["horizon_fraction"] == pytest.approx(1.0, abs=1e-12)
        assert res["comparison"]["strict_dominance_over_baselines"] is True

        opt = res["strategies"]["crop_aware_co_optimized"]
        pv_only = res["strategies"]["pv_only_tracking"]
        assert opt["din_spec_91434_compliant"] is True
        assert opt["land_equivalent_ratio"] > 1.35
        assert opt["feathered_negative_price_steps"] > 100
        assert opt["total_value_eur"] > pv_only["total_value_eur"]

        # Exact math.fsum zero-drift accounting check
        re_energy = math.fsum(opt["p_ac_kw"])
        re_rev = math.fsum(
            opt["p_ac_kw"][i] * (prices[i] / 1000.0) for i in range(8760)
        )
        assert opt["pv_energy_kwh"] == pytest.approx(re_energy, rel=1e-13)
        assert opt["pv_revenue_eur"] == pytest.approx(re_rev, rel=1e-13)
        expected_total = math.fsum(
            (
                opt["pv_revenue_eur"],
                opt["crop_revenue_eur"],
                opt["water_savings_eur"],
                -opt["din_noncompliance_penalty_eur"],
            )
        )
        assert opt["total_value_eur"] == pytest.approx(expected_total, rel=1e-13)

        # include_timeseries=False yields identical summary metrics
        res_compact = calculate_agrivoltaics_co_optimization(
            {
                "latitude_deg": 52.1,
                "start_day_of_year": 1,
                "ghi_w_m2": ghi,
                "epex_price_eur_per_mwh": prices,
                "dt_hours": 1.0,
                "crop_type": "potato",
                "dc_capacity_kw": 550.0,
                "collector_width_m": 2.0,
                "row_pitch_m": 5.5,
                "hub_height_m": 2.8,
                "land_area_ha": 1.0,
                "include_timeseries": False,
            }
        )
        assert "p_ac_kw" not in res_compact["strategies"]["crop_aware_co_optimized"]
        assert res_compact["strategies"]["crop_aware_co_optimized"][
            "total_value_eur"
        ] == pytest.approx(opt["total_value_eur"], abs=1e-12)

    def test_full_year_35040_step_15min_mtu_zero_drift(self) -> None:
        ghi, prices = _synthetic_day_profile(
            latitude_deg=51.4,
            start_day_of_year=1,
            num_days=365,
            dt_hours=0.25,
            peak_ghi_w_m2=840.0,
            base_price_eur_mwh=68.0,
            negative_midday_price=None,
        )
        for day in range(120, 240, 4):
            for q in range(44, 60):  # 11:00..14:45
                prices[day * 96 + q] = -55.0

        res = calculate_agrivoltaics_co_optimization(
            {
                "latitude_deg": 51.4,
                "start_day_of_year": 1,
                "ghi_w_m2": ghi,
                "epex_price_eur_per_mwh": prices,
                "dt_hours": 0.25,
                "crop_type": "lettuce",
                "dc_capacity_kw": 500.0,
                "include_timeseries": False,
            }
        )
        assert res["horizon"]["num_steps"] == 35040
        assert res["horizon"]["num_days"] == 365
        assert res["horizon"]["horizon_hours"] == pytest.approx(8760.0, abs=1e-12)
        assert res["comparison"]["strict_dominance_over_baselines"] is True
        opt = res["strategies"]["crop_aware_co_optimized"]
        assert opt["din_spec_91434_compliant"] is True
        assert opt["land_equivalent_ratio"] > 1.3
        assert opt["feathered_negative_price_steps"] > 200
        assert math.isfinite(opt["total_value_eur"])


# ---------------------------------------------------------------------------
# 7. 240 Randomized Fuzz Trials & Caller Immutability
# ---------------------------------------------------------------------------
class TestFuzzAndImmutability:
    def test_240_randomized_fuzz_trials_invariants(self) -> None:
        rng = random.Random(281)
        crop_names = tuple(CROP_PRESETS.keys())

        for trial in range(240):
            lat = rng.uniform(-55.0, 62.0)
            start_doy = rng.randint(1, 365)
            dt_hours = rng.choice((0.25, 0.5, 1.0))
            num_days = rng.choice((1, 2, 3))
            steps = round((24.0 / dt_hours) * num_days)
            gcr = rng.uniform(0.18, 0.72)
            width = rng.uniform(1.2, 3.0)
            max_tilt = rng.uniform(35.0, 75.0)
            min_h = 0.5 * width * math.sin(math.radians(max_tilt))
            hub_h = min_h + rng.uniform(0.3, 3.5)
            fixed_tilt = rng.uniform(-max_tilt, max_tilt)
            albedo = rng.uniform(0.05, 0.65)
            bifaciality = rng.uniform(0.0, 0.95)
            crop_name = crop_names[trial % len(crop_names)]
            allow_curtail = bool(trial % 2 == 0)

            ghi = [rng.uniform(0.0, 950.0) for _ in range(steps)]
            prices = [rng.uniform(-120.0, 220.0) for _ in range(steps)]

            res = calculate_agrivoltaics_co_optimization(
                {
                    "latitude_deg": lat,
                    "start_day_of_year": start_doy,
                    "ghi_w_m2": ghi,
                    "epex_price_eur_per_mwh": prices,
                    "dt_hours": dt_hours,
                    "crop_type": crop_name,
                    "collector_width_m": width,
                    "gcr": gcr,
                    "hub_height_m": hub_h,
                    "max_tilt_deg": max_tilt,
                    "fixed_tilt_deg": fixed_tilt,
                    "albedo": albedo,
                    "bifaciality": bifaciality,
                    "dc_capacity_kw": rng.uniform(50.0, 1200.0),
                    "land_area_ha": rng.uniform(0.5, 5.0),
                    "allow_negative_price_curtailment": allow_curtail,
                    "include_timeseries": True,
                }
            )
            fixed = res["strategies"]["fixed_tilt_baseline"]
            pv_only = res["strategies"]["pv_only_tracking"]
            opt = res["strategies"]["crop_aware_co_optimized"]
            comp = res["comparison"]

            assert comp["strict_dominance_over_baselines"] is True
            assert opt["total_value_eur"] >= fixed["total_value_eur"] - 1e-8
            assert opt["total_value_eur"] >= pv_only["total_value_eur"] - 1e-8
            assert pv_only["mean_row_self_shading_fraction"] == pytest.approx(
                0.0, abs=1e-11
            )

            for strat in (fixed, pv_only, opt):
                assert math.isfinite(strat["total_value_eur"])
                assert strat["pv_energy_kwh"] >= 0.0
                assert 0.0 <= strat["crop_yield_ratio"] <= 1.15 + 1e-12
                assert strat["water_saved_m3"] >= 0.0
                assert strat["land_equivalent_ratio"] == pytest.approx(
                    strat["crop_yield_ratio"] + strat["pv_yield_ratio"], abs=1e-11
                )
                assert all(g >= 0.0 for g in strat["ground_irradiance_w_m2"])

    def test_caller_inputs_are_never_mutated(self) -> None:
        irr_params: dict[str, Any] = {
            "latitude_deg": 52.1,
            "day_of_year": 172,
            "solar_hour": 10.5,
            "dni_w_m2": 700.0,
            "dhi_w_m2": 120.0,
        }
        irr_snap = copy.deepcopy(irr_params)
        compute_bifacial_agrivoltaic_irradiance(irr_params)
        assert irr_params == irr_snap

        ghi, prices = _synthetic_day_profile(num_days=1, negative_midday_price=-40.0)
        crop_params: dict[str, Any] = {
            "ground_irradiance_w_m2": [0.7 * g for g in ghi],
            "reference_ghi_w_m2": list(ghi),
            "crop_type": "lettuce",
        }
        crop_snap = copy.deepcopy(crop_params)
        evaluate_crop_microclimate(crop_params)
        assert crop_params == crop_snap

        opt_params: dict[str, Any] = {
            "latitude_deg": 52.1,
            "start_day_of_year": 172,
            "ghi_w_m2": list(ghi),
            "epex_price_eur_per_mwh": list(prices),
            "crop_type": "potato",
        }
        opt_snap = copy.deepcopy(opt_params)
        calculate_agrivoltaics_co_optimization(opt_params)
        assert opt_params == opt_snap


# ---------------------------------------------------------------------------
# 8. Exhaustive Validation (NaN, +/-Inf, bool, ranges, schema errors)
# ---------------------------------------------------------------------------
class TestValidationErrors:
    @pytest.mark.parametrize(
        "bad_val", [math.nan, math.inf, -math.inf, True, False, "10"]
    )
    def test_rejects_non_finite_and_bool_scalars(self, bad_val: Any) -> None:
        with pytest.raises(ValueError):
            compute_bifacial_agrivoltaic_irradiance(
                {
                    "solar_elevation_deg": bad_val,
                    "solar_azimuth_deg": 180.0,
                    "dni_w_m2": 500.0,
                    "dhi_w_m2": 100.0,
                }
            )
        with pytest.raises(ValueError):
            evaluate_crop_microclimate(
                {
                    "ground_irradiance_w_m2": [bad_val],
                    "reference_ghi_w_m2": [500.0],
                }
            )
        with pytest.raises(ValueError):
            calculate_agrivoltaics_co_optimization(
                {
                    "latitude_deg": 52.0,
                    "ghi_w_m2": [500.0],
                    "epex_price_eur_per_mwh": [bad_val],
                }
            )

    def test_irradiance_input_and_geometry_validation(self) -> None:
        with pytest.raises(ValueError, match="mapping"):
            compute_bifacial_agrivoltaic_irradiance("not-a-dict")  # type: ignore[arg-type]

        # Missing solar position
        with pytest.raises(ValueError, match="solar_elevation_deg"):
            compute_bifacial_agrivoltaic_irradiance(
                {"dni_w_m2": 500.0, "dhi_w_m2": 100.0}
            )

        # Missing irradiance
        with pytest.raises(ValueError, match="dni_w_m2"):
            compute_bifacial_agrivoltaic_irradiance(
                {"solar_elevation_deg": 45.0, "solar_azimuth_deg": 180.0}
            )

        # Conflicting gcr and row_pitch_m
        with pytest.raises(ValueError, match="conflicts"):
            compute_bifacial_agrivoltaic_irradiance(
                {
                    "solar_elevation_deg": 45.0,
                    "solar_azimuth_deg": 180.0,
                    "ghi_w_m2": 600.0,
                    "collector_width_m": 2.0,
                    "row_pitch_m": 5.0,
                    "gcr": 0.60,
                }
            )

        # Ground clearance violation (hub height too low for collector width & max tilt)
        with pytest.raises(ValueError, match="hub_height_m"):
            compute_bifacial_agrivoltaic_irradiance(
                {
                    "solar_elevation_deg": 45.0,
                    "solar_azimuth_deg": 180.0,
                    "ghi_w_m2": 600.0,
                    "collector_width_m": 2.0,
                    "max_tilt_deg": 60.0,
                    "hub_height_m": 0.80,
                }
            )

        # Invalid tracking mode / missing explicit angle / negative fixed tilt with azimuth
        with pytest.raises(ValueError, match="tracking_mode"):
            compute_bifacial_agrivoltaic_irradiance(
                {
                    "solar_elevation_deg": 45.0,
                    "solar_azimuth_deg": 180.0,
                    "ghi_w_m2": 600.0,
                    "tracking_mode": "invalid",
                }
            )
        with pytest.raises(ValueError, match="tracker_angle_deg"):
            compute_bifacial_agrivoltaic_irradiance(
                {
                    "solar_elevation_deg": 45.0,
                    "solar_azimuth_deg": 180.0,
                    "ghi_w_m2": 600.0,
                    "tracking_mode": "explicit_angle",
                }
            )
        with pytest.raises(ValueError, match="fixed_tilt_deg"):
            compute_bifacial_agrivoltaic_irradiance(
                {
                    "solar_elevation_deg": 45.0,
                    "solar_azimuth_deg": 180.0,
                    "ghi_w_m2": 600.0,
                    "tracking_mode": "fixed_tilt",
                    "fixed_tilt_deg": -15.0,
                    "fixed_azimuth_deg": 180.0,
                }
            )

    def test_crop_microclimate_validation(self) -> None:
        with pytest.raises(ValueError, match="empty"):
            evaluate_crop_microclimate(
                {"ground_irradiance_w_m2": [], "reference_ghi_w_m2": []}
            )
        with pytest.raises(ValueError, match="sequence"):
            evaluate_crop_microclimate(
                {"ground_irradiance_w_m2": "123", "reference_ghi_w_m2": [100.0]}
            )
        with pytest.raises(ValueError, match="length"):
            evaluate_crop_microclimate(
                {
                    "ground_irradiance_w_m2": [100.0, 200.0],
                    "reference_ghi_w_m2": [300.0],
                }
            )
        with pytest.raises(ValueError, match="cannot exceed"):
            evaluate_crop_microclimate(
                {"ground_irradiance_w_m2": [500.0], "reference_ghi_w_m2": [400.0]}
            )
        with pytest.raises(ValueError, match="Unknown crop_type"):
            evaluate_crop_microclimate(
                {
                    "ground_irradiance_w_m2": [200.0],
                    "reference_ghi_w_m2": [300.0],
                    "crop_type": "bananas",
                }
            )
        with pytest.raises(ValueError, match="crop_type must be a string"):
            evaluate_crop_microclimate(
                {
                    "ground_irradiance_w_m2": [200.0],
                    "reference_ghi_w_m2": [300.0],
                    "crop_type": 123,
                }
            )
        with pytest.raises(ValueError, match="custom crop_type requires"):
            evaluate_crop_microclimate(
                {
                    "ground_irradiance_w_m2": [200.0],
                    "reference_ghi_w_m2": [300.0],
                    "crop_type": "custom",
                }
            )
        with pytest.raises(ValueError, match="both pv_energy_kwh"):
            evaluate_crop_microclimate(
                {
                    "ground_irradiance_w_m2": [200.0],
                    "reference_ghi_w_m2": [300.0],
                    "pv_energy_kwh": 500.0,
                }
            )

    def test_co_optimization_validation(self) -> None:
        with pytest.raises(ValueError, match="latitude_deg"):
            calculate_agrivoltaics_co_optimization(
                {"ghi_w_m2": [500.0], "epex_price_eur_per_mwh": [50.0]}
            )
        with pytest.raises(ValueError, match="dni_w_m2"):
            calculate_agrivoltaics_co_optimization(
                {"latitude_deg": 52.0, "epex_price_eur_per_mwh": [50.0]}
            )
        with pytest.raises(ValueError, match="length"):
            calculate_agrivoltaics_co_optimization(
                {
                    "latitude_deg": 52.0,
                    "ghi_w_m2": [500.0, 600.0],
                    "epex_price_eur_per_mwh": [50.0],
                }
            )
        with pytest.raises(ValueError, match="length"):
            calculate_agrivoltaics_co_optimization(
                {
                    "solar_elevation_deg": [40.0, 50.0],
                    "solar_azimuth_deg": [180.0],
                    "ghi_w_m2": [500.0],
                    "epex_price_eur_per_mwh": [50.0],
                }
            )
        with pytest.raises(ValueError, match="length"):
            calculate_agrivoltaics_co_optimization(
                {
                    "latitude_deg": 52.0,
                    "dni_w_m2": [400.0, 500.0],
                    "dhi_w_m2": [100.0],
                    "epex_price_eur_per_mwh": [50.0],
                }
            )
        with pytest.raises(ValueError, match="length"):
            calculate_agrivoltaics_co_optimization(
                {
                    "latitude_deg": 52.0,
                    "ghi_w_m2": [500.0],
                    "epex_price_eur_per_mwh": [50.0],
                    "ambient_temp_c": [20.0, 21.0],
                }
            )
        with pytest.raises(ValueError, match="fixed_tilt_deg"):
            calculate_agrivoltaics_co_optimization(
                {
                    "latitude_deg": 52.0,
                    "ghi_w_m2": [500.0],
                    "epex_price_eur_per_mwh": [50.0],
                    "max_tilt_deg": 45.0,
                    "fixed_tilt_deg": 60.0,
                }
            )
        with pytest.raises(ValueError, match="fixed_tilt_deg"):
            calculate_agrivoltaics_co_optimization(
                {
                    "latitude_deg": 52.0,
                    "ghi_w_m2": [500.0],
                    "epex_price_eur_per_mwh": [50.0],
                    "fixed_tilt_deg": -10.0,
                    "fixed_tilt_azimuth_deg": 180.0,
                }
            )
        with pytest.raises(ValueError, match="bool"):
            calculate_agrivoltaics_co_optimization(
                {
                    "latitude_deg": 52.0,
                    "ghi_w_m2": [500.0],
                    "epex_price_eur_per_mwh": [50.0],
                    "allow_negative_price_curtailment": 1,
                }
            )
        with pytest.raises(ValueError, match="integer"):
            calculate_agrivoltaics_co_optimization(
                {
                    "latitude_deg": 52.0,
                    "ghi_w_m2": [500.0],
                    "epex_price_eur_per_mwh": [50.0],
                    "max_coord_sweeps": True,
                }
            )
        with pytest.raises(ValueError, match=">= 1"):
            calculate_agrivoltaics_co_optimization(
                {
                    "latitude_deg": 52.0,
                    "ghi_w_m2": [500.0],
                    "epex_price_eur_per_mwh": [50.0],
                    "max_coord_sweeps": 0,
                }
            )
        with pytest.raises(ValueError, match="<= 1.0"):
            compute_bifacial_agrivoltaic_irradiance(
                {
                    "solar_elevation_deg": 45.0,
                    "solar_azimuth_deg": 180.0,
                    "ghi_w_m2": 600.0,
                    "albedo": 1.2,
                }
            )
        with pytest.raises(ValueError, match="< 1.0"):
            compute_bifacial_agrivoltaic_irradiance(
                {
                    "solar_elevation_deg": 45.0,
                    "solar_azimuth_deg": 180.0,
                    "ghi_w_m2": 600.0,
                    "gcr": 1.0,
                }
            )
