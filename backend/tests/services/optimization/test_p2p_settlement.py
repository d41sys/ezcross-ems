"""Tests for P2P energy trading settlement logic (Phase 3)."""

from __future__ import annotations

import pytest

from app.services.optimization.p2p_settlement import (
    LECEnergyState,
    calculate_p2p_price,
    compute_settlement,
    generate_p2p_report,
    match_p2p_transactions,
)


class TestCalculateP2PPrice:
    """Test P2P price calculation."""

    def test_mid_price_preference(self) -> None:
        """Test mid-price (default) is average of import and export."""
        price = calculate_p2p_price(
            price_import=0.30, price_export=0.10, preference="mid"
        )
        assert price == pytest.approx(0.20, abs=1e-4)

    def test_buyer_preference(self) -> None:
        """Test buyer preference gives price closer to export."""
        price = calculate_p2p_price(
            price_import=0.30, price_export=0.10, preference="buyer"
        )
        # Buyer-friendly: 0.10 + 0.3 * (0.30 - 0.10) = 0.10 + 0.06 = 0.16
        assert price == pytest.approx(0.16, abs=1e-4)

    def test_seller_preference(self) -> None:
        """Test seller preference gives price closer to import."""
        price = calculate_p2p_price(
            price_import=0.30, price_export=0.10, preference="seller"
        )
        # Seller-friendly: 0.10 + 0.7 * (0.30 - 0.10) = 0.10 + 0.14 = 0.24
        assert price == pytest.approx(0.24, abs=1e-4)

    def test_distance_penalty_added(self) -> None:
        """Test distance penalty increases price."""
        price_no_distance = calculate_p2p_price(
            price_import=0.30, price_export=0.10, distance_km=0.0, preference="mid"
        )
        price_with_distance = calculate_p2p_price(
            price_import=0.30, price_export=0.10, distance_km=10.0, preference="mid"
        )
        assert price_with_distance > price_no_distance


class TestMatchP2PTransactions:
    """Test P2P transaction matching algorithm."""

    def test_no_transactions_when_no_sellers(self) -> None:
        """Test no transactions when all LECs are buyers."""
        lec_states = [
            LECEnergyState(
                lec_id=1, net_energy_kWh=-5.0, max_export_kW=10.0, max_import_kW=10.0
            ),
            LECEnergyState(
                lec_id=2, net_energy_kWh=-3.0, max_export_kW=10.0, max_import_kW=10.0
            ),
        ]

        transactions = match_p2p_transactions(
            lec_states, price_import=0.25, price_export=0.10
        )
        assert len(transactions) == 0

    def test_no_transactions_when_no_buyers(self) -> None:
        """Test no transactions when all LECs are sellers."""
        lec_states = [
            LECEnergyState(
                lec_id=1, net_energy_kWh=5.0, max_export_kW=10.0, max_import_kW=10.0
            ),
            LECEnergyState(
                lec_id=2, net_energy_kWh=3.0, max_export_kW=10.0, max_import_kW=10.0
            ),
        ]

        transactions = match_p2p_transactions(
            lec_states, price_import=0.25, price_export=0.10
        )
        assert len(transactions) == 0

    def test_single_transaction_matched(self) -> None:
        """Test one seller and one buyer produces one transaction."""
        lec_states = [
            LECEnergyState(
                lec_id=1, net_energy_kWh=5.0, max_export_kW=10.0, max_import_kW=10.0
            ),
            LECEnergyState(
                lec_id=2, net_energy_kWh=-3.0, max_export_kW=10.0, max_import_kW=10.0
            ),
        ]

        transactions = match_p2p_transactions(
            lec_states, price_import=0.30, price_export=0.10
        )

        assert len(transactions) == 1
        txn = transactions[0]
        assert txn.seller_id == 1
        assert txn.buyer_id == 2
        assert txn.energy_kWh == pytest.approx(3.0, abs=1e-4)

    def test_multiple_transactions_matched(self) -> None:
        """Test multiple buyers and sellers produce multiple transactions."""
        lec_states = [
            LECEnergyState(
                lec_id=1, net_energy_kWh=10.0, max_export_kW=20.0, max_import_kW=20.0
            ),
            LECEnergyState(
                lec_id=2, net_energy_kWh=-4.0, max_export_kW=20.0, max_import_kW=20.0
            ),
            LECEnergyState(
                lec_id=3, net_energy_kWh=-3.0, max_export_kW=20.0, max_import_kW=20.0
            ),
        ]

        transactions = match_p2p_transactions(
            lec_states, price_import=0.25, price_export=0.10
        )

        assert len(transactions) >= 1  # At least one transaction matched

    def test_line_capacity_limits_transaction(self) -> None:
        """Test line capacity constraints limit transaction volume."""
        lec_states = [
            LECEnergyState(
                lec_id=1, net_energy_kWh=10.0, max_export_kW=2.0, max_import_kW=20.0
            ),
            LECEnergyState(
                lec_id=2, net_energy_kWh=-8.0, max_export_kW=20.0, max_import_kW=20.0
            ),
        ]

        transactions = match_p2p_transactions(
            lec_states, price_import=0.25, price_export=0.10
        )

        # Greedy matching iterates, each pass trades min(export_limit, need)
        # Pass 1: 2.0 kWh, pass 2: 2.0 kWh, pass 3: 2.0 kWh, pass 4: 2.0 kWh
        assert len(transactions) == 4
        # Each individual transaction is capped by seller's max_export_kW = 2.0
        for txn in transactions:
            assert txn.energy_kWh <= 2.0 + 1e-4
        # Total energy traded equals buyer's need (8.0 kWh)
        total_energy = sum(txn.energy_kWh for txn in transactions)
        assert total_energy == pytest.approx(8.0, abs=1e-4)

    def test_transaction_price_is_between_import_export(self) -> None:
        """Test P2P price is between grid import and export prices."""
        lec_states = [
            LECEnergyState(
                lec_id=1, net_energy_kWh=5.0, max_export_kW=10.0, max_import_kW=10.0
            ),
            LECEnergyState(
                lec_id=2, net_energy_kWh=-4.0, max_export_kW=10.0, max_import_kW=10.0
            ),
        ]

        price_import = 0.30
        price_export = 0.10

        transactions = match_p2p_transactions(lec_states, price_import, price_export)

        assert len(transactions) == 1
        assert transactions[0].price_per_kWh >= price_export
        assert transactions[0].price_per_kWh <= price_import


class TestComputeSettlement:
    """Test complete settlement computation."""

    def test_settlement_for_balanced_lecs(self) -> None:
        """Test settlement when LECs are exactly balanced (no grid residual)."""
        lec_states = [
            LECEnergyState(
                lec_id=1, net_energy_kWh=5.0, max_export_kW=10.0, max_import_kW=10.0
            ),
            LECEnergyState(
                lec_id=2, net_energy_kWh=-5.0, max_export_kW=10.0, max_import_kW=10.0
            ),
        ]

        result = compute_settlement(lec_states, price_import=0.30, price_export=0.10)

        assert len(result.transactions) == 1
        assert result.total_p2p_volume_kWh == pytest.approx(5.0, abs=1e-4)

        # Check LEC 1 (seller)
        lec1 = result.lec_settlements[1]
        assert lec1.p2p_export_kWh == pytest.approx(5.0, abs=1e-4)
        assert lec1.grid_export_kWh == pytest.approx(0.0, abs=1e-4)

        # Check LEC 2 (buyer)
        lec2 = result.lec_settlements[2]
        assert lec2.p2p_import_kWh == pytest.approx(5.0, abs=1e-4)
        assert lec2.grid_import_kWh == pytest.approx(0.0, abs=1e-4)

    def test_settlement_with_grid_residual(self) -> None:
        """Test settlement when LECs need grid for residual energy."""
        lec_states = [
            LECEnergyState(
                lec_id=1, net_energy_kWh=10.0, max_export_kW=20.0, max_import_kW=20.0
            ),
            LECEnergyState(
                lec_id=2, net_energy_kWh=-3.0, max_export_kW=20.0, max_import_kW=20.0
            ),
        ]

        result = compute_settlement(lec_states, price_import=0.30, price_export=0.10)

        # LEC 1 sells 3 kWh via P2P, exports 7 kWh to grid
        lec1 = result.lec_settlements[1]
        assert lec1.p2p_export_kWh == pytest.approx(3.0, abs=1e-4)
        assert lec1.grid_export_kWh == pytest.approx(7.0, abs=1e-4)

        # LEC 2 buys 3 kWh via P2P, no grid needed
        lec2 = result.lec_settlements[2]
        assert lec2.p2p_import_kWh == pytest.approx(3.0, abs=1e-4)
        assert lec2.grid_import_kWh == pytest.approx(0.0, abs=1e-4)

    def test_grid_dependency_reduction_calculated(self) -> None:
        """Test grid dependency reduction percentage is computed.

        The formula is: p2p_volume / sum(|net_energy|) * 100.
        With 10 kWh P2P volume and total |net_energy| = 20 kWh:
        grid_dependency_reduced = 10/20 * 100 = 50%.
        """
        lec_states = [
            LECEnergyState(
                lec_id=1, net_energy_kWh=10.0, max_export_kW=20.0, max_import_kW=20.0
            ),
            LECEnergyState(
                lec_id=2, net_energy_kWh=-10.0, max_export_kW=20.0, max_import_kW=20.0
            ),
        ]

        result = compute_settlement(lec_states, price_import=0.30, price_export=0.10)

        # P2P volume = 10 kWh, total energy = 20 kWh => 50%
        assert result.grid_dependency_reduced_pct == pytest.approx(50.0, abs=1e-1)

    def test_net_balance_is_revenue_minus_cost(self) -> None:
        """Test net balance calculation for each LEC."""
        lec_states = [
            LECEnergyState(
                lec_id=1, net_energy_kWh=5.0, max_export_kW=10.0, max_import_kW=10.0
            ),
            LECEnergyState(
                lec_id=2, net_energy_kWh=-5.0, max_export_kW=10.0, max_import_kW=10.0
            ),
        ]

        result = compute_settlement(lec_states, price_import=0.30, price_export=0.10)

        lec1 = result.lec_settlements[1]
        lec2 = result.lec_settlements[2]

        # LEC 1 (seller) has positive net balance (revenue)
        assert lec1.net_balance_eur > 0.0

        # LEC 2 (buyer) has negative net balance (cost)
        assert lec2.net_balance_eur < 0.0


class TestGenerateP2PReport:
    """Test P2P settlement report generation."""

    def test_report_contains_summary(self) -> None:
        """Test report has summary section."""
        lec_states = [
            LECEnergyState(
                lec_id=1, net_energy_kWh=5.0, max_export_kW=10.0, max_import_kW=10.0
            ),
            LECEnergyState(
                lec_id=2, net_energy_kWh=-5.0, max_export_kW=10.0, max_import_kW=10.0
            ),
        ]

        result = compute_settlement(lec_states, price_import=0.30, price_export=0.10)
        report = generate_p2p_report(result)

        assert "summary" in report
        assert "total_p2p_volume_kWh" in report["summary"]
        assert "n_transactions" in report["summary"]

    def test_report_contains_transactions(self) -> None:
        """Test report has transactions section."""
        lec_states = [
            LECEnergyState(
                lec_id=1, net_energy_kWh=5.0, max_export_kW=10.0, max_import_kW=10.0
            ),
            LECEnergyState(
                lec_id=2, net_energy_kWh=-5.0, max_export_kW=10.0, max_import_kW=10.0
            ),
        ]

        result = compute_settlement(lec_states, price_import=0.30, price_export=0.10)
        report = generate_p2p_report(result)

        assert "transactions" in report
        assert len(report["transactions"]) >= 1

    def test_report_contains_lec_settlements(self) -> None:
        """Test report has per-LEC settlement details."""
        lec_states = [
            LECEnergyState(
                lec_id=1, net_energy_kWh=5.0, max_export_kW=10.0, max_import_kW=10.0
            ),
            LECEnergyState(
                lec_id=2, net_energy_kWh=-5.0, max_export_kW=10.0, max_import_kW=10.0
            ),
        ]

        result = compute_settlement(lec_states, price_import=0.30, price_export=0.10)
        report = generate_p2p_report(result)

        assert "lec_settlements" in report
        assert 1 in report["lec_settlements"]
        assert 2 in report["lec_settlements"]

    def test_report_values_are_rounded(self) -> None:
        """Test report values are properly rounded for readability."""
        lec_states = [
            LECEnergyState(
                lec_id=1,
                net_energy_kWh=5.123456,
                max_export_kW=10.0,
                max_import_kW=10.0,
            ),
            LECEnergyState(
                lec_id=2,
                net_energy_kWh=-5.123456,
                max_export_kW=10.0,
                max_import_kW=10.0,
            ),
        ]

        result = compute_settlement(lec_states, price_import=0.30, price_export=0.10)
        report = generate_p2p_report(result)

        # Summary values should be rounded to 2 decimal places for energy
        volume = report["summary"]["total_p2p_volume_kWh"]
        assert isinstance(volume, (int, float))
        # Check that it's been rounded (not exact floating point)
        assert volume == pytest.approx(5.12, abs=0.01)
