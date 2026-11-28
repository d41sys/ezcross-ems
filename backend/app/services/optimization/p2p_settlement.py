"""P2P (Peer-to-Peer) energy trading settlement logic for district optimization.

Phase 3: Settlement calculations for P2P energy transactions between LECs:
- Match energy sellers with buyers within the district
- Calculate P2P transaction volumes and prices
- Respect network constraints (line capacities)
- Minimize grid dependency by maximizing local trading
- Fair price allocation based on market clearing

P2P Trading Rules:
1. P2P price is between import and export grid prices
2. Transactions must respect network topology (line limits)
3. Settlements are bilateral (direct LEC-to-LEC)
4. Residual energy goes to/from grid
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)


@dataclass
class LECEnergyState:
    """Energy state for a single LEC at one timestep."""

    lec_id: int
    net_energy_kWh: float  # Positive = surplus (seller), Negative = deficit (buyer)
    max_export_kW: float  # Line capacity constraint
    max_import_kW: float  # Line capacity constraint
    location: tuple[float, float] | None = (
        None  # (x, y) coordinates for distance-based pricing
    )


@dataclass
class P2PTransaction:
    """Bilateral P2P energy transaction between two LECs."""

    seller_id: int
    buyer_id: int
    energy_kWh: float
    price_per_kWh: float
    revenue_eur: float  # For seller
    cost_eur: float  # For buyer
    line_id: str | None = None  # Network line used for transaction


@dataclass
class SettlementResult:
    """Settlement results for all LECs at one timestep."""

    transactions: list[P2PTransaction]
    lec_settlements: dict[int, LECSettlement]
    total_p2p_volume_kWh: float
    total_p2p_revenue_eur: float
    grid_dependency_reduced_pct: float


@dataclass
class LECSettlement:
    """Settlement summary for one LEC."""

    lec_id: int
    p2p_export_kWh: float
    p2p_import_kWh: float
    p2p_revenue_eur: float
    p2p_cost_eur: float
    grid_export_kWh: float
    grid_import_kWh: float
    grid_revenue_eur: float
    grid_cost_eur: float
    net_balance_eur: float


def calculate_p2p_price(
    price_import: float,
    price_export: float,
    distance_km: float = 0.0,
    preference: str = "mid",
) -> float:
    """Calculate P2P transaction price between grid export and import prices.

    Args:
        price_import: Grid import price (€/kWh)
        price_export: Grid export price (€/kWh)
        distance_km: Distance between LECs (optional, for distance-based pricing)
        preference: Pricing preference - "buyer" (closer to export),
        "seller" (closer to import), "mid" (middle)

    Returns:
        P2P price in €/kWh
    """
    if preference == "buyer":
        # Buyer-friendly: closer to grid export price
        base_price = price_export + 0.3 * (price_import - price_export)
    elif preference == "seller":
        # Seller-friendly: closer to grid import price
        base_price = price_export + 0.7 * (price_import - price_export)
    else:
        # Fair middle price
        base_price = (price_import + price_export) / 2.0

    # Add distance penalty (optional)
    distance_penalty = distance_km * 0.001  # 0.1 cent per km

    return base_price + distance_penalty


def match_p2p_transactions(
    lec_states: list[LECEnergyState],
    price_import: float,
    price_export: float,
    max_iterations: int = 10,
) -> list[P2PTransaction]:
    """Match energy sellers with buyers using greedy algorithm.

    Algorithm:
    1. Sort sellers by surplus (descending)
    2. Sort buyers by deficit (descending)
    3. Match greedily until all energy traded or no more matches possible
    4. Respect line capacity constraints

    Args:
        lec_states: List of LEC energy states
        price_import: Current grid import price
        price_export: Current grid export price
        max_iterations: Maximum matching iterations

    Returns:
        List of P2P transactions
    """
    # Separate sellers (surplus) and buyers (deficit)
    sellers = [s for s in lec_states if s.net_energy_kWh > 0.001]
    buyers = [s for s in lec_states if s.net_energy_kWh < -0.001]

    if not sellers or not buyers:
        return []

    # Sort by magnitude (largest first for better matching)
    sellers.sort(key=lambda s: s.net_energy_kWh, reverse=True)
    buyers.sort(key=lambda s: abs(s.net_energy_kWh), reverse=True)

    transactions = []

    # Track remaining energy for each LEC
    seller_remaining = {s.lec_id: s.net_energy_kWh for s in sellers}
    buyer_remaining = {b.lec_id: abs(b.net_energy_kWh) for b in buyers}

    # Greedy matching
    for _ in range(max_iterations):
        matched = False

        for seller in sellers:
            if seller_remaining.get(seller.lec_id, 0) < 0.001:
                continue

            for buyer in buyers:
                if buyer_remaining.get(buyer.lec_id, 0) < 0.001:
                    continue

                # Calculate transaction volume
                # (limited by both parties and line capacity)
                seller_available = seller_remaining[seller.lec_id]
                buyer_needed = buyer_remaining[buyer.lec_id]

                # Respect line limits
                seller_available = min(seller_available, seller.max_export_kW)
                buyer_needed = min(buyer_needed, buyer.max_import_kW)

                energy_traded = min(seller_available, buyer_needed)

                if energy_traded < 0.001:
                    continue

                # Calculate P2P price
                distance = _calculate_distance(seller.location, buyer.location)
                p2p_price = calculate_p2p_price(price_import, price_export, distance)

                # Create transaction
                transaction = P2PTransaction(
                    seller_id=seller.lec_id,
                    buyer_id=buyer.lec_id,
                    energy_kWh=energy_traded,
                    price_per_kWh=p2p_price,
                    revenue_eur=energy_traded * p2p_price,
                    cost_eur=energy_traded * p2p_price,
                    line_id=f"line_{seller.lec_id}_{buyer.lec_id}",
                )

                transactions.append(transaction)

                # Update remaining energy
                seller_remaining[seller.lec_id] -= energy_traded
                buyer_remaining[buyer.lec_id] -= energy_traded

                matched = True

        if not matched:
            break

    return transactions


def compute_settlement(
    lec_states: list[LECEnergyState],
    price_import: float,
    price_export: float,
) -> SettlementResult:
    """Compute complete P2P settlement for all LECs.

    Args:
        lec_states: Energy states for all LECs
        price_import: Grid import price (€/kWh)
        price_export: Grid export price (€/kWh)

    Returns:
        Complete settlement with transactions and LEC-level summaries
    """
    # Match P2P transactions
    transactions = match_p2p_transactions(lec_states, price_import, price_export)

    # Initialize LEC settlements
    lec_settlements: dict[int, LECSettlement] = {}
    for state in lec_states:
        lec_settlements[state.lec_id] = LECSettlement(
            lec_id=state.lec_id,
            p2p_export_kWh=0.0,
            p2p_import_kWh=0.0,
            p2p_revenue_eur=0.0,
            p2p_cost_eur=0.0,
            grid_export_kWh=0.0,
            grid_import_kWh=0.0,
            grid_revenue_eur=0.0,
            grid_cost_eur=0.0,
            net_balance_eur=0.0,
        )

    # Accumulate P2P transactions
    for txn in transactions:
        # Seller
        lec_settlements[txn.seller_id].p2p_export_kWh += txn.energy_kWh
        lec_settlements[txn.seller_id].p2p_revenue_eur += txn.revenue_eur

        # Buyer
        lec_settlements[txn.buyer_id].p2p_import_kWh += txn.energy_kWh
        lec_settlements[txn.buyer_id].p2p_cost_eur += txn.cost_eur

    # Calculate residual grid transactions
    for state in lec_states:
        settlement = lec_settlements[state.lec_id]

        # Residual energy after P2P trading
        residual = state.net_energy_kWh
        residual -= settlement.p2p_export_kWh  # Subtract what was sold via P2P
        residual += settlement.p2p_import_kWh  # Add what was bought via P2P

        if residual > 0.001:
            # Still surplus -> export to grid
            settlement.grid_export_kWh = residual
            settlement.grid_revenue_eur = residual * price_export
        elif residual < -0.001:
            # Still deficit -> import from grid
            settlement.grid_import_kWh = abs(residual)
            settlement.grid_cost_eur = abs(residual) * price_import

        # Net balance (positive = revenue, negative = cost)
        settlement.net_balance_eur = (
            settlement.p2p_revenue_eur
            + settlement.grid_revenue_eur
            - settlement.p2p_cost_eur
            - settlement.grid_cost_eur
        )

    # Calculate summary metrics
    total_p2p_volume = sum(txn.energy_kWh for txn in transactions)
    total_p2p_revenue = sum(txn.revenue_eur for txn in transactions)

    # Grid dependency reduction
    total_energy = sum(abs(s.net_energy_kWh) for s in lec_states)
    grid_dependency_reduced = (
        (total_p2p_volume / total_energy * 100) if total_energy > 0 else 0.0
    )

    return SettlementResult(
        transactions=transactions,
        lec_settlements=lec_settlements,
        total_p2p_volume_kWh=total_p2p_volume,
        total_p2p_revenue_eur=total_p2p_revenue,
        grid_dependency_reduced_pct=grid_dependency_reduced,
    )


def _calculate_distance(
    loc1: tuple[float, float] | None, loc2: tuple[float, float] | None
) -> float:
    """Calculate Euclidean distance between two locations.

    Returns 0 if either location is None.
    """
    if loc1 is None or loc2 is None:
        return 0.0

    dx = loc1[0] - loc2[0]
    dy = loc1[1] - loc2[1]
    return float(np.sqrt(dx**2 + dy**2))


def generate_p2p_report(result: SettlementResult) -> dict[str, Any]:
    """Generate human-readable P2P settlement report.

    Args:
        result: Settlement result

    Returns:
        Dictionary with summary statistics and transaction details
    """
    n_transactions = len(result.transactions)
    n_lecs = len(result.lec_settlements)

    avg_p2p_price = 0.0
    if n_transactions > 0 and result.total_p2p_volume_kWh > 0:
        avg_p2p_price = result.total_p2p_revenue_eur / result.total_p2p_volume_kWh

    return {
        "summary": {
            "total_p2p_volume_kWh": round(result.total_p2p_volume_kWh, 2),
            "total_p2p_revenue_eur": round(result.total_p2p_revenue_eur, 2),
            "n_transactions": n_transactions,
            "n_lecs": n_lecs,
            "avg_p2p_price_eur_per_kWh": round(avg_p2p_price, 4),
            "grid_dependency_reduced_pct": round(result.grid_dependency_reduced_pct, 1),
        },
        "transactions": [
            {
                "seller_id": txn.seller_id,
                "buyer_id": txn.buyer_id,
                "energy_kWh": round(txn.energy_kWh, 2),
                "price_eur_per_kWh": round(txn.price_per_kWh, 4),
                "total_eur": round(txn.revenue_eur, 2),
            }
            for txn in result.transactions
        ],
        "lec_settlements": {
            lec_id: {
                "p2p_net_kWh": round(s.p2p_export_kWh - s.p2p_import_kWh, 2),
                "p2p_net_eur": round(s.p2p_revenue_eur - s.p2p_cost_eur, 2),
                "grid_net_kWh": round(s.grid_export_kWh - s.grid_import_kWh, 2),
                "grid_net_eur": round(s.grid_revenue_eur - s.grid_cost_eur, 2),
                "total_balance_eur": round(s.net_balance_eur, 2),
            }
            for lec_id, s in result.lec_settlements.items()
        },
    }
