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
import math
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

_ENERGY_TOL_KWH = 0.001
_VALID_PREFERENCES = frozenset({"buyer", "seller", "mid"})


def _validate_finite_float(
    value: Any,
    name: str,
    *,
    allow_negative: bool = True,
) -> float:
    """Validate that a numeric input is a finite, non-boolean float."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be a finite number")
    if not allow_negative and result < 0.0:
        raise ValueError(f"{name} must be non-negative")
    return result


def _validate_prices(price_import: Any, price_export: Any) -> tuple[float, float]:
    """Validate grid import/export prices and non-arbitrage ordering."""
    imp = _validate_finite_float(price_import, "price_import")
    exp = _validate_finite_float(price_export, "price_export")
    if imp < exp:
        raise ValueError(
            f"price_import ({imp}) must be greater than or equal to price_export ({exp})"
        )
    return imp, exp


def _validate_location(
    location: Any,
    lec_id: int,
) -> tuple[float, float] | None:
    """Validate optional 2D coordinates for an LEC."""
    if location is None:
        return None
    if not isinstance(location, (tuple, list)) or len(location) != 2:
        raise ValueError(
            f"location for LEC {lec_id} must be None or a 2-element (x, y) sequence"
        )
    x = _validate_finite_float(location[0], f"location[0] for LEC {lec_id}")
    y = _validate_finite_float(location[1], f"location[1] for LEC {lec_id}")
    return (x, y)


def _validate_lec_states(lec_states: list[LECEnergyState]) -> None:
    """Validate all LEC energy states before matching or settlement."""
    if not isinstance(lec_states, list):
        raise ValueError("lec_states must be a list of LECEnergyState instances")
    seen_ids: set[int] = set()
    for idx, state in enumerate(lec_states):
        if not isinstance(state, LECEnergyState):
            raise ValueError(f"lec_states[{idx}] must be an LECEnergyState instance")
        if isinstance(state.lec_id, bool) or not isinstance(state.lec_id, int):
            raise ValueError(f"lec_states[{idx}].lec_id must be an integer")
        if state.lec_id in seen_ids:
            raise ValueError(f"Duplicate lec_id: {state.lec_id}")
        seen_ids.add(state.lec_id)
        _validate_finite_float(
            state.net_energy_kWh, f"net_energy_kWh for LEC {state.lec_id}"
        )
        _validate_finite_float(
            state.max_export_kW,
            f"max_export_kW for LEC {state.lec_id}",
            allow_negative=False,
        )
        _validate_finite_float(
            state.max_import_kW,
            f"max_import_kW for LEC {state.lec_id}",
            allow_negative=False,
        )
        _validate_location(state.location, state.lec_id)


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
        P2P price in €/kWh, strictly clamped to [price_export, price_import]
    """
    imp, exp = _validate_prices(price_import, price_export)
    dist = _validate_finite_float(distance_km, "distance_km", allow_negative=False)
    if not isinstance(preference, str) or preference not in _VALID_PREFERENCES:
        raise ValueError(
            f"Invalid preference {preference!r}; must be one of 'buyer', 'mid', 'seller'"
        )

    spread = imp - exp
    if preference == "buyer":
        # Buyer-friendly: closer to grid export price
        base_price = exp + 0.3 * spread
    elif preference == "seller":
        # Seller-friendly: closer to grid import price
        base_price = exp + 0.7 * spread
    else:
        # Fair middle price
        base_price = exp + 0.5 * spread

    # Add distance penalty and clamp strictly to [price_export, price_import]
    # so Rule #1 / Individual Rationality always holds.
    distance_penalty = dist * 0.001  # 0.1 cent per km
    raw_price = base_price + distance_penalty

    return min(max(raw_price, exp), imp)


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
    4. Respect cumulative per-LEC line capacity constraints across all trades

    Args:
        lec_states: List of LEC energy states
        price_import: Current grid import price
        price_export: Current grid export price
        max_iterations: Maximum matching iterations

    Returns:
        List of P2P transactions
    """
    imp, exp = _validate_prices(price_import, price_export)
    if (
        isinstance(max_iterations, bool)
        or not isinstance(max_iterations, int)
        or max_iterations < 1
    ):
        raise ValueError("max_iterations must be a positive integer")
    _validate_lec_states(lec_states)

    # Separate sellers (surplus) and buyers (deficit)
    sellers = [s for s in lec_states if float(s.net_energy_kWh) > _ENERGY_TOL_KWH]
    buyers = [s for s in lec_states if float(s.net_energy_kWh) < -_ENERGY_TOL_KWH]

    if not sellers or not buyers:
        return []

    # Sort by magnitude descending with deterministic lec_id tie-breaking
    sellers.sort(key=lambda s: (-float(s.net_energy_kWh), s.lec_id))
    buyers.sort(key=lambda s: (-abs(float(s.net_energy_kWh)), s.lec_id))

    transactions: list[P2PTransaction] = []

    # Track remaining energy AND remaining line capacity for each LEC
    seller_remaining = {s.lec_id: float(s.net_energy_kWh) for s in sellers}
    buyer_remaining = {b.lec_id: abs(float(b.net_energy_kWh)) for b in buyers}
    seller_export_cap_remaining = {s.lec_id: float(s.max_export_kW) for s in sellers}
    buyer_import_cap_remaining = {b.lec_id: float(b.max_import_kW) for b in buyers}

    # Greedy matching
    for _ in range(max_iterations):
        matched = False

        for seller in sellers:
            seller_available = min(
                seller_remaining[seller.lec_id],
                seller_export_cap_remaining[seller.lec_id],
            )
            if seller_available < _ENERGY_TOL_KWH:
                continue

            for buyer in buyers:
                seller_available = min(
                    seller_remaining[seller.lec_id],
                    seller_export_cap_remaining[seller.lec_id],
                )
                if seller_available < _ENERGY_TOL_KWH:
                    break

                buyer_needed = min(
                    buyer_remaining[buyer.lec_id],
                    buyer_import_cap_remaining[buyer.lec_id],
                )
                if buyer_needed < _ENERGY_TOL_KWH:
                    continue

                energy_traded = min(seller_available, buyer_needed)

                if energy_traded < _ENERGY_TOL_KWH:
                    continue

                # Calculate P2P price
                distance = _calculate_distance(seller.location, buyer.location)
                p2p_price = calculate_p2p_price(imp, exp, distance)
                trade_value = energy_traded * p2p_price

                # Create transaction
                transaction = P2PTransaction(
                    seller_id=seller.lec_id,
                    buyer_id=buyer.lec_id,
                    energy_kWh=energy_traded,
                    price_per_kWh=p2p_price,
                    revenue_eur=trade_value,
                    cost_eur=trade_value,
                    line_id=f"line_{seller.lec_id}_{buyer.lec_id}",
                )

                transactions.append(transaction)

                # Update remaining energy AND cumulative line capacity
                seller_remaining[seller.lec_id] -= energy_traded
                buyer_remaining[buyer.lec_id] -= energy_traded
                seller_export_cap_remaining[seller.lec_id] -= energy_traded
                buyer_import_cap_remaining[buyer.lec_id] -= energy_traded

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
    imp, exp = _validate_prices(price_import, price_export)

    # Match P2P transactions (also validates lec_states)
    transactions = match_p2p_transactions(lec_states, imp, exp)

    # Initialize LEC settlements and exact summation buckets
    lec_settlements: dict[int, LECSettlement] = {}
    p2p_exports: dict[int, list[float]] = {}
    p2p_imports: dict[int, list[float]] = {}
    p2p_revenues: dict[int, list[float]] = {}
    p2p_costs: dict[int, list[float]] = {}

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
        p2p_exports[state.lec_id] = []
        p2p_imports[state.lec_id] = []
        p2p_revenues[state.lec_id] = []
        p2p_costs[state.lec_id] = []

    # Accumulate P2P transactions
    for txn in transactions:
        p2p_exports[txn.seller_id].append(txn.energy_kWh)
        p2p_revenues[txn.seller_id].append(txn.revenue_eur)
        p2p_imports[txn.buyer_id].append(txn.energy_kWh)
        p2p_costs[txn.buyer_id].append(txn.cost_eur)

    # Calculate residual grid transactions
    for state in lec_states:
        settlement = lec_settlements[state.lec_id]
        settlement.p2p_export_kWh = math.fsum(p2p_exports[state.lec_id])
        settlement.p2p_revenue_eur = math.fsum(p2p_revenues[state.lec_id])
        settlement.p2p_import_kWh = math.fsum(p2p_imports[state.lec_id])
        settlement.p2p_cost_eur = math.fsum(p2p_costs[state.lec_id])

        # Residual energy after P2P trading
        residual = math.fsum(
            [
                float(state.net_energy_kWh),
                -settlement.p2p_export_kWh,
                settlement.p2p_import_kWh,
            ]
        )

        if residual > _ENERGY_TOL_KWH:
            # Still surplus -> export to grid
            settlement.grid_export_kWh = residual
            settlement.grid_revenue_eur = residual * exp
        elif residual < -_ENERGY_TOL_KWH:
            # Still deficit -> import from grid
            settlement.grid_import_kWh = abs(residual)
            settlement.grid_cost_eur = abs(residual) * imp

        # Net balance (positive = revenue, negative = cost)
        settlement.net_balance_eur = math.fsum(
            [
                settlement.p2p_revenue_eur,
                settlement.grid_revenue_eur,
                -settlement.p2p_cost_eur,
                -settlement.grid_cost_eur,
            ]
        )

    # Calculate summary metrics using math.fsum for numerical accuracy
    total_p2p_volume = math.fsum(txn.energy_kWh for txn in transactions)
    total_p2p_revenue = math.fsum(txn.revenue_eur for txn in transactions)

    # Grid dependency reduction (guarded against zero total energy)
    total_energy = math.fsum(abs(float(s.net_energy_kWh)) for s in lec_states)
    grid_dependency_reduced = (
        (total_p2p_volume / total_energy * 100.0) if total_energy > 0.0 else 0.0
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

    dx = float(loc1[0]) - float(loc2[0])
    dy = float(loc1[1]) - float(loc2[1])
    return math.hypot(dx, dy)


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
