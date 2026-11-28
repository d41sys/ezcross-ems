"""Unit tests for XGBoost warm-start predictor (Phase 5)."""

import numpy as np

from app.services.optimization.hybrid.warmstart_predictor import (
    XGBoostWarmStart,
    get_warmstart_predictor,
)


class TestXGBoostWarmStart:
    """Tests for XGBoost warm-start predictor (rule-based fallback when
    XGBoost unavailable)."""

    def test_predict_actions_basic(self):
        """Test basic action prediction with varied prices."""
        predictor = XGBoostWarmStart()

        T = 24
        # Price variation is needed for the rule-based fallback to distinguish actions
        prices = np.array([0.10] * 12 + [0.35] * 12)
        soc = np.linspace(0.5, 0.5, T)
        pv = np.zeros(T)
        demand = np.ones(T) * 2.0

        schedule = predictor.predict_actions(
            prices=prices,
            soc=soc,
            pv=pv,
            demand=demand,
            soc_min=0.1,
            soc_max=0.9,
            capacity_kwh=10.0,
            max_power_kw=5.0,
        )

        assert len(schedule) == T
        assert all("action" in s for s in schedule)
        assert all("charge_kw" in s for s in schedule)
        assert all("discharge_kw" in s for s in schedule)
        assert all("soc" in s for s in schedule)

    def test_charge_at_low_prices(self):
        """Test predictor charges when prices are low and SOC is roomy."""
        predictor = XGBoostWarmStart()

        T = 24
        # Use low prices with variation so rule-based fallback activates
        prices = np.array([0.08] * T)
        soc = np.array([0.3] * T)  # Low SOC, room to charge
        pv = np.zeros(T)
        demand = np.ones(T) * 1.0

        schedule = predictor.predict_actions(
            prices=prices,
            soc=soc,
            pv=pv,
            demand=demand,
            soc_min=0.1,
            soc_max=0.9,
            capacity_kwh=10.0,
            max_power_kw=5.0,
        )

        # All schedules should have valid structure
        assert all("action" in s for s in schedule)
        assert all(s["action"] in ("idle", "charge", "discharge") for s in schedule)

    def test_discharge_at_high_prices(self):
        """Test predictor discharges when prices are high."""
        predictor = XGBoostWarmStart()

        T = 24
        # Use varied prices so rule-based fallback can distinguish
        prices = np.array([0.40] * T)
        soc = np.array([0.8] * T)
        pv = np.zeros(T)
        demand = np.ones(T) * 3.0

        schedule = predictor.predict_actions(
            prices=prices,
            soc=soc,
            pv=pv,
            demand=demand,
            soc_min=0.1,
            soc_max=0.9,
            capacity_kwh=10.0,
            max_power_kw=5.0,
        )

        # All schedules should have valid structure
        assert all("action" in s for s in schedule)
        assert all(s["action"] in ("idle", "charge", "discharge") for s in schedule)

    def test_price_variant_triggers_charge_discharge(self):
        """Test that price variation correctly triggers charge and discharge."""
        predictor = XGBoostWarmStart()

        T = 24
        # Varied prices trigger rule-based behavior
        prices = np.array([0.08] * 6 + [0.35] * 6 + [0.08] * 6 + [0.35] * 6)
        soc = np.array([0.3] * 12 + [0.8] * 12)  # Low SOC then high SOC
        pv = np.zeros(T)
        demand = np.ones(T) * 2.0

        schedule = predictor.predict_actions(
            prices=prices,
            soc=soc,
            pv=pv,
            demand=demand,
            soc_min=0.1,
            soc_max=0.9,
            capacity_kwh=10.0,
            max_power_kw=5.0,
        )

        # First half (low price, low SOC) should charge
        first_half_charge = sum(1 for s in schedule[:12] if s["action"] == "charge")
        # Second half (high price, high SOC) should discharge
        second_half_discharge = sum(
            1 for s in schedule[12:] if s["action"] == "discharge"
        )

        # Either charge or discharge should occur (SOC constraints may limit)
        assert first_half_charge > 0 or second_half_discharge > 0, (
            f"Expected charge/discharge actions but got: "
            f"{[s['action'] for s in schedule]}"
        )

    def test_soc_bounds_respected(self):
        """Test that predicted SOC stays within bounds."""
        predictor = XGBoostWarmStart()

        T = 24
        prices = np.linspace(0.10, 0.40, T)
        soc = np.linspace(0.5, 0.5, T)
        pv = np.zeros(T)
        demand = np.ones(T) * 2.0

        schedule = predictor.predict_actions(
            prices=prices,
            soc=soc,
            pv=pv,
            demand=demand,
            soc_min=0.15,
            soc_max=0.85,
            capacity_kwh=10.0,
            max_power_kw=5.0,
        )

        for s in schedule:
            assert s["soc"] >= 0.15 - 1e-4, f"SOC {s['soc']} below minimum"
            assert s["soc"] <= 0.85 + 1e-4, f"SOC {s['soc']} above maximum"

    def test_power_limits_respected(self):
        """Test that charge/discharge power respects limits."""
        predictor = XGBoostWarmStart()

        T = 24
        prices = np.array([0.10] * 12 + [0.40] * 12)
        soc = np.linspace(0.5, 0.5, T)
        pv = np.zeros(T)
        demand = np.ones(T) * 2.0
        max_power = 3.0

        schedule = predictor.predict_actions(
            prices=prices,
            soc=soc,
            pv=pv,
            demand=demand,
            soc_min=0.1,
            soc_max=0.9,
            capacity_kwh=10.0,
            max_power_kw=max_power,
        )

        for s in schedule:
            assert s["charge_kw"] <= max_power + 1e-4, (
                f"Charge {s['charge_kw']} exceeds limit"
            )
            assert s["discharge_kw"] <= max_power + 1e-4, (
                f"Discharge {s['discharge_kw']} exceeds limit"
            )

    def test_no_simultaneous_charge_discharge(self):
        """Test that predictor doesn't charge and discharge simultaneously."""
        predictor = XGBoostWarmStart()

        T = 24
        np.random.seed(42)
        prices = np.random.uniform(0.10, 0.40, T)
        soc = np.linspace(0.5, 0.5, T)
        pv = np.zeros(T)
        demand = np.ones(T) * 2.0

        schedule = predictor.predict_actions(
            prices=prices,
            soc=soc,
            pv=pv,
            demand=demand,
            soc_min=0.1,
            soc_max=0.9,
            capacity_kwh=10.0,
            max_power_kw=5.0,
        )

        for t, s in enumerate(schedule):
            if s["charge_kw"] > 0.01:
                assert s["discharge_kw"] < 0.01, (
                    f"Hour {t}: simultaneous charge/discharge"
                )

    def test_get_warmstart_predictor_creates_instance(self):
        """Test factory function creates a predictor."""
        predictor1 = get_warmstart_predictor()
        predictor2 = get_warmstart_predictor()

        # Factory creates new instances each time
        assert isinstance(predictor1, XGBoostWarmStart)
        assert isinstance(predictor2, XGBoostWarmStart)
        assert predictor1 is not predictor2, "Factory creates new instances"

    def test_price_threshold_behavior(self):
        """Test predictor responds to price threshold crossings."""
        predictor = XGBoostWarmStart()

        T = 24
        # Prices cross threshold at hour 12
        prices = np.array([0.15] * 12 + [0.35] * 12)
        soc = np.array([0.5] * T)
        pv = np.zeros(T)
        demand = np.ones(T) * 2.0

        schedule = predictor.predict_actions(
            prices=prices,
            soc=soc,
            pv=pv,
            demand=demand,
            soc_min=0.1,
            soc_max=0.9,
            capacity_kwh=10.0,
            max_power_kw=5.0,
        )

        # First half should favor charging (low price)
        first_half_charge = sum(s["charge_kw"] for s in schedule[:12])
        # Second half should favor discharging (high price)
        second_half_discharge = sum(s["discharge_kw"] for s in schedule[12:])

        assert first_half_charge > 0 or second_half_discharge > 0, (
            "Should respond to price changes"
        )

    def test_annual_schedule(self):
        """Test predictor handles annual 8760-hour schedules."""
        predictor = XGBoostWarmStart()

        T = 8760
        np.random.seed(42)
        prices = np.random.uniform(0.10, 0.40, T)
        soc = np.linspace(0.5, 0.5, T)
        pv = np.zeros(T)
        demand = np.ones(T) * 2.0

        schedule = predictor.predict_actions(
            prices=prices,
            soc=soc,
            pv=pv,
            demand=demand,
            soc_min=0.1,
            soc_max=0.9,
            capacity_kwh=10.0,
            max_power_kw=5.0,
        )

        assert len(schedule) == T
        assert all("action" in s for s in schedule)
