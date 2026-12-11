"""EN 50163 electrified rail/metro regenerative braking wayside ESS & substation peak-shaving engine.

Pure calculation module (stdlib-only, zero DB/IO access, deterministic dict in / dict out).
Models DC/AC electrified rail traction substations (EN 50163: 750 V / 1.5 kV / 3 kV DC,
15 kV / 25 kV AC), natural train-to-train braking receptivity, unidirectional diode-rectifier
vs reversible inverter substations, station/depot AC PV, and DC-catenary wayside ESS
(BESS/SC-ESS) dispatch for braking capture, peak demand-charge shaving, feeder import-limit
protection, and EPEX price arbitrage.

Exact per-step conservation laws enforced at every timestep:
- 4-way braking partition:
    regen_train_to_train_kw + regen_to_ess_kw + regen_to_grid_kw + regen_rheostatic_waste_kw
    == regen_braking_kw
- DC catenary bus balance:
    rectifier_dc_out_kw + ess_discharge_kw == net_dc_load_kw + ess_charge_from_grid_kw
- AC substation bus balance:
    grid_import_kw - grid_export_kw + pv_kw + regen_to_grid_kw * eta_inverter
    == rectifier_ac_in_kw + pv_curtailed_kw
- Wayside ESS SoC conservation:
    E_final - E_init == fsum((eta_charge * p_charge - p_discharge / eta_discharge - standby_loss) * dt)
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Module-level default constants (EN 50163 & EU/NL grid defaults)
# ---------------------------------------------------------------------------
_DEFAULT_STEP_HOURS: float = 1.0
_DEFAULT_NOMINAL_VOLTAGE_V: float = 1500.0  # EN 50163 1.5 kV DC metro/commuter rail
_DEFAULT_RECEPTIVITY_FRACTION: float = 0.5
_DEFAULT_ETA_RECTIFIER: float = 0.96
_DEFAULT_ETA_INVERTER: float = 0.95
_DEFAULT_ETA_CHARGE: float = 0.95
_DEFAULT_ETA_DISCHARGE: float = 0.95
_DEFAULT_SOC_MIN: float = 0.1
_DEFAULT_SOC_MAX: float = 0.9
_DEFAULT_SOC_INIT: float = 0.5
_DEFAULT_EMISSION_FACTOR_KG_PER_KWH: float = 0.389  # kgCO2/kWh NL grid default

_EPS: float = 1e-12
_LOT_KIND_REGEN: int = 0
_LOT_KIND_GRID: int = 1
_LOT_KIND_DISCHARGE: int = 2
_LOT_KIND_CANCEL_DIS: int = 3
_LOT_KIND_TRIM_DIS: int = 4


def _tol(scale: float) -> float:
    """Magnitude-scaled floating-point tolerance."""
    return max(1e-12, 1e-9 * abs(scale))


# ---------------------------------------------------------------------------
# Strict input validation helpers
# ---------------------------------------------------------------------------


def _require_bool(params: Mapping[str, Any], key: str, default: bool) -> bool:
    if key not in params or params[key] is None:
        return default
    val = params[key]
    if not isinstance(val, bool):
        raise ValueError(f"'{key}' must be a bool, got {type(val).__name__}")
    return val


def _require_finite_float(
    val: Any,
    name: str,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
    strictly_positive: bool = False,
) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"'{name}' must be a finite number, got {type(val).__name__}")
    fval = float(val)
    if not math.isfinite(fval):
        raise ValueError(f"'{name}' must be finite, got {val!r}")
    if strictly_positive and fval <= 0.0:
        raise ValueError(f"'{name}' must be > 0, got {fval}")
    if min_val is not None and fval < min_val:
        raise ValueError(f"'{name}' must be >= {min_val}, got {fval}")
    if max_val is not None and fval > max_val:
        raise ValueError(f"'{name}' must be <= {max_val}, got {fval}")
    return fval


def _optional_finite_float(
    params: Mapping[str, Any],
    key: str,
    default: float,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
    strictly_positive: bool = False,
) -> float:
    if key not in params or params[key] is None:
        return default
    return _require_finite_float(
        params[key],
        key,
        min_val=min_val,
        max_val=max_val,
        strictly_positive=strictly_positive,
    )


def _optional_limit_float(params: Mapping[str, Any], key: str) -> float | None:
    if key not in params or params[key] is None:
        return None
    return _require_finite_float(params[key], key, min_val=0.0)


def _optional_positive_int(params: Mapping[str, Any], key: str) -> int | None:
    if key not in params or params[key] is None:
        return None
    val = params[key]
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"'{key}' must be a positive int, got {type(val).__name__}")
    if val <= 0:
        raise ValueError(f"'{key}' must be > 0, got {val}")
    return val


def _require_sequence_float(
    val: Any,
    name: str,
    *,
    expected_len: int | None = None,
    min_val: float | None = None,
    max_val: float | None = None,
) -> list[float]:
    if isinstance(val, (str, bytes, bytearray)) or not isinstance(val, Sequence):
        raise ValueError(f"'{name}' must be a sequence of finite numbers")
    n = len(val)
    if n == 0:
        raise ValueError(f"'{name}' must be non-empty")
    if expected_len is not None and n != expected_len:
        raise ValueError(
            f"'{name}' length ({n}) does not match expected horizon length ({expected_len})"
        )
    out: list[float] = []
    for idx, item in enumerate(val):
        out.append(
            _require_finite_float(
                item,
                f"{name}[{idx}]",
                min_val=min_val,
                max_val=max_val,
            )
        )
    return out


def _require_scalar_or_series(
    params: Mapping[str, Any],
    key: str,
    n: int,
    *,
    default: float | None = None,
    min_val: float | None = None,
    max_val: float | None = None,
) -> list[float]:
    if key not in params or params[key] is None:
        if default is None:
            raise ValueError(f"Missing required parameter '{key}'")
        return [default] * n
    val = params[key]
    if isinstance(val, bool):
        raise ValueError(f"'{key}' must be a number or sequence, got bool")
    if isinstance(val, (int, float)):
        fval = _require_finite_float(val, key, min_val=min_val, max_val=max_val)
        return [fval] * n
    return _require_sequence_float(
        val,
        key,
        expected_len=n,
        min_val=min_val,
        max_val=max_val,
    )


# ---------------------------------------------------------------------------
# Internal data structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _RailContext:
    n: int
    dt: float
    nominal_voltage_v: float
    traction_demand_kw: list[float]
    regen_braking_kw: list[float]
    receptivity_fraction: list[float]
    regen_t2t_kw: list[float]
    net_dc_load_kw: list[float]
    surplus_regen_kw: list[float]
    import_price: list[float]
    export_price: list[float]
    pv_kw: list[float]
    emission_factor: list[float]
    eta_rectifier: float
    reversible_substation: bool
    eta_inverter: float
    substation_import_limit_kw: float | None
    grid_export_limit_kw: float | None
    capacity_kwh: float
    p_charge_max_kw: float
    p_discharge_max_kw: float
    eta_charge: float
    eta_discharge: float
    soc_min: float
    soc_max: float
    soc_init: float
    e_min_kwh: float
    e_max_kwh: float
    e_init_kwh: float
    standby_loss_kw: float
    enforce_terminal_soc: bool
    demand_charge_eur_per_kw: float
    billing_periods: list[tuple[int, int]]
    # Precomputed baseline AC settlement per step (for fast marginal segments)
    base_rect_ac: list[float]
    base_imp: list[float]
    base_exp: list[float]
    base_pv_curt: list[float]
    base_regen_grid: list[float]
    base_regen_waste: list[float]
    base_inv_to_load: list[float]
    base_inv_to_exp: list[float]


@dataclass
class _SimResult:
    regen_to_ess_kw: list[float]
    regen_to_grid_kw: list[float]
    regen_rheostatic_waste_kw: list[float]
    ess_charge_from_grid_kw: list[float]
    ess_charge_total_kw: list[float]
    ess_discharge_kw: list[float]
    ess_standby_loss_kw: list[float]
    ess_soc: list[float]
    ess_soc_trajectory: list[float]
    ess_energy_kwh: list[float]
    rectifier_dc_out_kw: list[float]
    rectifier_ac_in_kw: list[float]
    pv_curtailed_kw: list[float]
    grid_import_kw: list[float]
    grid_export_kw: list[float]
    energy_cost_eur: float
    demand_charge_cost_eur: float
    total_cost_eur: float
    peak_grid_import_kw: float
    grid_import_kwh: float
    grid_export_kwh: float
    pv_curtailed_kwh: float
    regen_to_ess_kwh: float
    regen_to_grid_kwh: float
    regen_rheostatic_waste_kwh: float
    ess_charge_from_grid_kwh: float
    ess_charge_total_kwh: float
    ess_discharge_total_kwh: float
    ess_standby_loss_kwh: float
    co2_emissions_kg: float
    import_limit_exceedance_kwh: float
    max_import_limit_exceedance_kw: float
    terminal_soc_deficit_kwh: float
    e_final_kwh: float
    max_braking_balance_error_kw: float
    max_dc_bus_balance_error_kw: float
    max_ac_bus_balance_error_kw: float
    ess_soc_balance_error_kwh: float
    max_charge_discharge_overlap_kw: float
    max_grid_import_export_overlap_kw: float
    max_soc_bound_violation: float


@dataclass
class _Lot:
    lot_id: int
    price: float
    qty: float
    step: int
    kind: int


class _DualHeap:
    """Lazy-deletion dual-ended priority queue supporting O(log N) min/max access."""

    def __init__(self) -> None:
        self._lots: list[_Lot] = []
        self._min_heap: list[tuple[float, int]] = []
        self._max_heap: list[tuple[float, int]] = []
        self.total_qty: float = 0.0

    def push(self, price: float, qty: float, step: int, kind: int) -> None:
        if qty <= _EPS:
            return
        lot_id = len(self._lots)
        self._lots.append(
            _Lot(lot_id=lot_id, price=price, qty=qty, step=step, kind=kind)
        )
        heapq.heappush(self._min_heap, (price, lot_id))
        heapq.heappush(self._max_heap, (-price, lot_id))
        self.total_qty += qty

    def _clean_min(self) -> None:
        while self._min_heap and self._lots[self._min_heap[0][1]].qty <= _EPS:
            heapq.heappop(self._min_heap)

    def _clean_max(self) -> None:
        while self._max_heap and self._lots[self._max_heap[0][1]].qty <= _EPS:
            heapq.heappop(self._max_heap)

    def peek_min_lot(self) -> _Lot | None:
        self._clean_min()
        if not self._min_heap:
            return None
        return self._lots[self._min_heap[0][1]]

    def peek_max_lot(self) -> _Lot | None:
        self._clean_max()
        if not self._max_heap:
            return None
        return self._lots[self._max_heap[0][1]]

    def consume_min(self, amount: float) -> list[tuple[int, int, float]]:
        """Consume up to `amount` from the lowest-price lots."""
        taken: list[tuple[int, int, float]] = []
        rem = amount
        while rem > _EPS:
            lot = self.peek_min_lot()
            if lot is None:
                break
            take = rem if rem <= lot.qty else lot.qty
            lot.qty -= take
            self.total_qty = max(0.0, self.total_qty - take)
            rem -= take
            taken.append((lot.step, lot.kind, take))
            if lot.qty <= _EPS:
                lot.qty = 0.0
                heapq.heappop(self._min_heap)
        return taken

    def consume_max(self, amount: float) -> list[tuple[int, int, float]]:
        """Consume up to `amount` from the highest-price lots."""
        taken: list[tuple[int, int, float]] = []
        rem = amount
        while rem > _EPS:
            lot = self.peek_max_lot()
            if lot is None:
                break
            take = rem if rem <= lot.qty else lot.qty
            lot.qty -= take
            self.total_qty = max(0.0, self.total_qty - take)
            rem -= take
            taken.append((lot.step, lot.kind, take))
            if lot.qty <= _EPS:
                lot.qty = 0.0
                heapq.heappop(self._max_heap)
        return taken

    def evict_max_down_to(self, target_total: float) -> None:
        """Evict highest-price lots until total_qty <= target_total."""
        if self.total_qty <= target_total + _EPS:
            return
        self.consume_max(self.total_qty - target_total)

    def evict_min_down_to(self, target_total: float) -> None:
        """Evict lowest-price lots until total_qty <= target_total."""
        if self.total_qty <= target_total + _EPS:
            return
        self.consume_min(self.total_qty - target_total)


# ---------------------------------------------------------------------------
# Exact 1-step AC substation settlement & full-horizon simulator
# ---------------------------------------------------------------------------


def _settle_ac_bus(
    *,
    rect_ac_in: float,
    pv: float,
    surplus_rem: float,
    c_imp: float,
    c_exp: float,
    reversible: bool,
    eta_inv: float,
    import_limit: float | None,
    export_limit: float | None,
) -> tuple[float, float, float, float, float, float, float]:
    """Settle the AC substation bus exactly for one timestep.

    Returns:
        (regen_to_grid, regen_waste, pv_curtailed, grid_import, grid_export,
         inv_ac_to_load, inv_ac_to_exp)
    """
    ac_deficit = rect_ac_in - pv if rect_ac_in > pv else 0.0
    pv_excess = pv - rect_ac_in if pv > rect_ac_in else 0.0

    inv_ac_to_load = 0.0
    inv_ac_to_exp = 0.0

    if reversible and surplus_rem > 0.0:
        inv_ac_avail = surplus_rem * eta_inv
        if ac_deficit > 0.0:
            if c_imp >= 0.0:
                inv_ac_to_load = (
                    inv_ac_avail if inv_ac_avail <= ac_deficit else ac_deficit
                )
            elif import_limit is not None and ac_deficit > import_limit:
                need = ac_deficit - import_limit
                inv_ac_to_load = inv_ac_avail if inv_ac_avail <= need else need

        inv_ac_rem = max(0.0, inv_ac_avail - inv_ac_to_load)
        remaining_deficit = max(0.0, ac_deficit - inv_ac_to_load)

        if c_exp >= 0.0:
            if export_limit is None:
                pv_exported = pv_excess
                pv_curtailed = 0.0
                inv_ac_to_exp = inv_ac_rem if remaining_deficit <= _EPS else 0.0
            else:
                pv_exported = pv_excess if pv_excess <= export_limit else export_limit
                pv_curtailed = max(0.0, pv_excess - pv_exported)
                exp_headroom = max(0.0, export_limit - pv_exported)
                if remaining_deficit <= _EPS:
                    inv_ac_to_exp = (
                        inv_ac_rem if inv_ac_rem <= exp_headroom else exp_headroom
                    )
        else:
            pv_curtailed = pv_excess
            inv_ac_to_exp = 0.0

        inv_ac_used = inv_ac_to_load + inv_ac_to_exp
        regen_to_grid = min(surplus_rem, inv_ac_used / eta_inv)
        regen_waste = max(0.0, surplus_rem - regen_to_grid)
    else:
        regen_to_grid = 0.0
        regen_waste = surplus_rem
        if c_exp >= 0.0:
            if export_limit is None:
                pv_curtailed = 0.0
            else:
                pv_exported = pv_excess if pv_excess <= export_limit else export_limit
                pv_curtailed = max(0.0, pv_excess - pv_exported)
        else:
            pv_curtailed = pv_excess

    net_ac = rect_ac_in + pv_curtailed - pv - regen_to_grid * eta_inv
    if net_ac >= 0.0:
        grid_import = net_ac
        grid_export = 0.0
    else:
        grid_import = 0.0
        grid_export = -net_ac
        if export_limit is not None and grid_export > export_limit:
            # Clamp microscopic floating-point overshoot against export_limit
            overshoot = grid_export - export_limit
            if overshoot <= _tol(export_limit):
                grid_export = export_limit

    return (
        regen_to_grid,
        regen_waste,
        pv_curtailed,
        grid_import,
        grid_export,
        inv_ac_to_load,
        inv_ac_to_exp,
    )


def _simulate_schedule(
    ctx: _RailContext,
    r_ess_req: Sequence[float],
    g_ess_req: Sequence[float],
    d_ess_req: Sequence[float],
) -> _SimResult:
    """Simulate a wayside ESS schedule with exact conservation and zero drift."""
    n = ctx.n
    dt = ctx.dt
    eta_c = ctx.eta_charge
    eta_d = ctx.eta_discharge
    eta_rect = ctx.eta_rectifier
    eta_inv = ctx.eta_inverter
    reversible = ctx.reversible_substation
    imp_lim = ctx.substation_import_limit_kw
    exp_lim = ctx.grid_export_limit_kw
    cap_kwh = ctx.capacity_kwh
    e_min = ctx.e_min_kwh
    e_max = ctx.e_max_kwh
    e_init = ctx.e_init_kwh
    p_chg_max = ctx.p_charge_max_kw
    p_dis_max = ctx.p_discharge_max_kw
    standby_kw = ctx.standby_loss_kw

    regen_to_ess_kw: list[float] = [0.0] * n
    regen_to_grid_kw: list[float] = [0.0] * n
    regen_waste_kw: list[float] = [0.0] * n
    ess_chg_grid_kw: list[float] = [0.0] * n
    ess_chg_tot_kw: list[float] = [0.0] * n
    ess_dis_kw: list[float] = [0.0] * n
    ess_standby_kw: list[float] = [0.0] * n
    ess_soc: list[float] = [ctx.soc_init] * n
    ess_soc_traj: list[float] = [ctx.soc_init] * (n + 1)
    ess_energy_kwh: list[float] = [e_init] * n
    rect_dc_out_kw: list[float] = [0.0] * n
    rect_ac_in_kw: list[float] = [0.0] * n
    pv_curt_kw: list[float] = [0.0] * n
    grid_imp_kw: list[float] = [0.0] * n
    grid_exp_kw: list[float] = [0.0] * n

    energy_cost_terms: list[float] = [0.0] * n
    co2_terms: list[float] = [0.0] * n
    delta_e_terms: list[float] = [0.0] * n
    exceed_kwh_terms: list[float] = [0.0] * n

    # Neumaier compensated running energy state to prevent drift over 35,040 steps
    e_sum = e_init
    e_comp = 0.0

    max_braking_err = 0.0
    max_dc_err = 0.0
    max_ac_err = 0.0
    max_cd_overlap = 0.0
    max_ie_overlap = 0.0
    max_soc_viol = 0.0
    max_exceed_kw = 0.0
    peak_import_kw = 0.0

    for t in range(n):
        e_cur = e_sum + e_comp
        net_load = ctx.net_dc_load_kw[t]
        surplus = ctx.surplus_regen_kw[t]
        pv = ctx.pv_kw[t]
        c_imp = ctx.import_price[t]
        c_exp = ctx.export_price[t]

        r_want = max(0.0, r_ess_req[t])
        g_want = max(0.0, g_ess_req[t])
        d_want = max(0.0, d_ess_req[t])

        # Enforce strict mutual charge/discharge exclusivity
        if d_want > _EPS and (r_want + g_want) > _EPS:
            if d_want >= r_want + g_want:
                r_want = 0.0
                g_want = 0.0
            else:
                d_want = 0.0

        r_act = 0.0
        g_act = 0.0
        d_act = 0.0

        if cap_kwh > 0.0 and e_max > e_min:
            if d_want > _EPS:
                d_cap = min(p_dis_max, net_load)
                max_dis_from_e = max(0.0, (e_cur - e_min) * eta_d / dt)
                d_act = min(d_want, d_cap, max_dis_from_e)
                if d_act <= _EPS:
                    d_act = 0.0
            elif (r_want + g_want) > _EPS:
                max_chg_from_e = max(
                    0.0, (e_max - e_cur + standby_kw * dt) / (eta_c * dt)
                )
                chg_cap = min(p_chg_max, max_chg_from_e)
                r_act = min(r_want, surplus, chg_cap)
                g_act = min(g_want, max(0.0, chg_cap - r_act))
                if r_act <= _EPS:
                    r_act = 0.0
                if g_act <= _EPS:
                    g_act = 0.0

        p_chg = r_act + g_act
        # Standby self-discharge clamped to stored energy above e_min
        pre_standby_e = e_cur + (eta_c * p_chg - d_act / eta_d) * dt
        if standby_kw > 0.0 and cap_kwh > 0.0:
            avail_above_min = max(0.0, pre_standby_e - e_min)
            standby_e = min(standby_kw * dt, avail_above_min)
            p_standby = standby_e / dt
        else:
            p_standby = 0.0

        delta_e = (eta_c * p_chg - d_act / eta_d - p_standby) * dt
        # Clamp microscopic rounding outside [e_min, e_max] by adjusting nothing if within 1e-13
        tent_e = e_cur + delta_e
        if cap_kwh > 0.0:
            if tent_e > e_max:
                # Trim charge power slightly so E_next <= e_max exactly
                excess_e = tent_e - e_max
                if p_chg > 0.0:
                    trim_p = min(p_chg, excess_e / (eta_c * dt))
                    trim_g = min(g_act, trim_p)
                    g_act -= trim_g
                    r_act = max(0.0, r_act - (trim_p - trim_g))
                    p_chg = r_act + g_act
                    delta_e = (eta_c * p_chg - d_act / eta_d - p_standby) * dt
            elif tent_e < e_min:
                deficit_e = e_min - tent_e
                if p_standby > 0.0:
                    trim_sb = min(p_standby, deficit_e / dt)
                    p_standby -= trim_sb
                    deficit_e -= trim_sb * dt
                if deficit_e > 0.0 and d_act > 0.0:
                    trim_d = min(d_act, deficit_e * eta_d / dt)
                    d_act -= trim_d
                delta_e = (eta_c * p_chg - d_act / eta_d - p_standby) * dt

        # Neumaier summation update
        t_sum = e_sum + delta_e
        if abs(e_sum) >= abs(delta_e):
            e_comp += (e_sum - t_sum) + delta_e
        else:
            e_comp += (delta_e - t_sum) + e_sum
        e_sum = t_sum
        e_next = e_sum + e_comp

        delta_e_terms[t] = delta_e
        soc_next = (e_next / cap_kwh) if cap_kwh > 0.0 else ctx.soc_init
        ess_energy_kwh[t] = e_next
        ess_soc[t] = soc_next
        ess_soc_traj[t + 1] = soc_next

        if cap_kwh > 0.0:
            if soc_next < ctx.soc_min:
                max_soc_viol = max(max_soc_viol, ctx.soc_min - soc_next)
            elif soc_next > ctx.soc_max:
                max_soc_viol = max(max_soc_viol, soc_next - ctx.soc_max)

        # DC catenary balance
        rect_dc = net_load + g_act - d_act
        if rect_dc < 0.0 and abs(rect_dc) <= _tol(net_load):
            rect_dc = 0.0
        rect_ac = rect_dc / eta_rect

        # Exact AC bus settlement
        surplus_rem = max(0.0, surplus - r_act)
        (
            r_grid,
            r_waste,
            pv_c,
            g_imp,
            g_exp,
            _inv_load,
            _inv_exp,
        ) = _settle_ac_bus(
            rect_ac_in=rect_ac,
            pv=pv,
            surplus_rem=surplus_rem,
            c_imp=c_imp,
            c_exp=c_exp,
            reversible=reversible,
            eta_inv=eta_inv,
            import_limit=imp_lim,
            export_limit=exp_lim,
        )

        regen_to_ess_kw[t] = r_act
        regen_to_grid_kw[t] = r_grid
        regen_waste_kw[t] = r_waste
        ess_chg_grid_kw[t] = g_act
        ess_chg_tot_kw[t] = p_chg
        ess_dis_kw[t] = d_act
        ess_standby_kw[t] = p_standby
        rect_dc_out_kw[t] = rect_dc
        rect_ac_in_kw[t] = rect_ac
        pv_curt_kw[t] = pv_c
        grid_imp_kw[t] = g_imp
        grid_exp_kw[t] = g_exp

        if g_imp > peak_import_kw:
            peak_import_kw = g_imp

        if imp_lim is not None and g_imp > imp_lim:
            exc = g_imp - imp_lim
            if exc > max_exceed_kw:
                max_exceed_kw = exc
            exceed_kwh_terms[t] = exc * dt

        energy_cost_terms[t] = (g_imp * c_imp - g_exp * c_exp) * dt
        co2_terms[t] = g_imp * ctx.emission_factor[t] * dt

        # Conservation checks
        braking_err = abs(
            (ctx.regen_t2t_kw[t] + r_act + r_grid + r_waste) - ctx.regen_braking_kw[t]
        )
        if braking_err > max_braking_err:
            max_braking_err = braking_err

        dc_err = abs((rect_dc + d_act) - (net_load + g_act))
        if dc_err > max_dc_err:
            max_dc_err = dc_err

        ac_err = abs((g_imp - g_exp + pv + r_grid * eta_inv) - (rect_ac + pv_c))
        if ac_err > max_ac_err:
            max_ac_err = ac_err

        cd_ov = min(p_chg, d_act)
        if cd_ov > max_cd_overlap:
            max_cd_overlap = cd_ov

        ie_ov = min(g_imp, g_exp)
        if ie_ov > max_ie_overlap:
            max_ie_overlap = ie_ov

    # Aggregate costs & energies using math.fsum exclusively
    energy_cost_eur = math.fsum(energy_cost_terms)
    if ctx.demand_charge_eur_per_kw > 0.0:
        period_charges: list[float] = []
        for p_start, p_end in ctx.billing_periods:
            p_peak = 0.0
            for t in range(p_start, p_end):
                if grid_imp_kw[t] > p_peak:
                    p_peak = grid_imp_kw[t]
            period_charges.append(p_peak * ctx.demand_charge_eur_per_kw)
        demand_charge_cost_eur = math.fsum(period_charges)
    else:
        demand_charge_cost_eur = 0.0

    total_cost_eur = energy_cost_eur + demand_charge_cost_eur

    e_final = e_sum + e_comp
    soc_bal_err = abs((e_final - e_init) - math.fsum(delta_e_terms))
    term_deficit = (
        max(0.0, e_init - e_final)
        if (ctx.enforce_terminal_soc and cap_kwh > 0.0)
        else 0.0
    )

    return _SimResult(
        regen_to_ess_kw=regen_to_ess_kw,
        regen_to_grid_kw=regen_to_grid_kw,
        regen_rheostatic_waste_kw=regen_waste_kw,
        ess_charge_from_grid_kw=ess_chg_grid_kw,
        ess_charge_total_kw=ess_chg_tot_kw,
        ess_discharge_kw=ess_dis_kw,
        ess_standby_loss_kw=ess_standby_kw,
        ess_soc=ess_soc,
        ess_soc_trajectory=ess_soc_traj,
        ess_energy_kwh=ess_energy_kwh,
        rectifier_dc_out_kw=rect_dc_out_kw,
        rectifier_ac_in_kw=rect_ac_in_kw,
        pv_curtailed_kw=pv_curt_kw,
        grid_import_kw=grid_imp_kw,
        grid_export_kw=grid_exp_kw,
        energy_cost_eur=energy_cost_eur,
        demand_charge_cost_eur=demand_charge_cost_eur,
        total_cost_eur=total_cost_eur,
        peak_grid_import_kw=peak_import_kw,
        grid_import_kwh=math.fsum(grid_imp_kw) * dt,
        grid_export_kwh=math.fsum(grid_exp_kw) * dt,
        pv_curtailed_kwh=math.fsum(pv_curt_kw) * dt,
        regen_to_ess_kwh=math.fsum(regen_to_ess_kw) * dt,
        regen_to_grid_kwh=math.fsum(regen_to_grid_kw) * dt,
        regen_rheostatic_waste_kwh=math.fsum(regen_waste_kw) * dt,
        ess_charge_from_grid_kwh=math.fsum(ess_chg_grid_kw) * dt,
        ess_charge_total_kwh=math.fsum(ess_chg_tot_kw) * dt,
        ess_discharge_total_kwh=math.fsum(ess_dis_kw) * dt,
        ess_standby_loss_kwh=math.fsum(ess_standby_kw) * dt,
        co2_emissions_kg=math.fsum(co2_terms),
        import_limit_exceedance_kwh=math.fsum(exceed_kwh_terms),
        max_import_limit_exceedance_kw=max_exceed_kw,
        terminal_soc_deficit_kwh=term_deficit,
        e_final_kwh=e_final,
        max_braking_balance_error_kw=max_braking_err,
        max_dc_bus_balance_error_kw=max_dc_err,
        max_ac_bus_balance_error_kw=max_ac_err,
        ess_soc_balance_error_kwh=soc_bal_err,
        max_charge_discharge_overlap_kw=max_cd_overlap,
        max_grid_import_export_overlap_kw=max_ie_overlap,
        max_soc_bound_violation=max_soc_viol,
    )


# ---------------------------------------------------------------------------
# Per-step marginal charge/discharge segment builder
# ---------------------------------------------------------------------------


def _consume_raw_prefix(
    raw_list: list[tuple[float, float, float]],
    dc_used: float,
) -> list[tuple[float, float, float]]:
    """Consume `dc_used` DC kW from the front of a carrier's raw segment list."""
    rem = dc_used
    idx = 0
    while idx < len(raw_list) and rem > _EPS:
        c_i, w_i, f_i = raw_list[idx]
        if w_i <= rem + _EPS:
            rem = max(0.0, rem - w_i)
            idx += 1
        else:
            return [(c_i, w_i - rem, f_i), *raw_list[idx + 1 :]]
    return raw_list[idx:]


def _convexify_carrier_segments(
    raw_seq: list[tuple[float, float, float]],
    p_cap: float,
    imp_headroom: float,
) -> list[tuple[float, float, float]]:
    """Cap a carrier's physical segment sequence to reachable budget and apply PAVA.

    Each input tuple is `(cost_per_stored_kwh, max_dc_kw, imp_factor_ac_per_dc)`
    in strict physical dispatch order. Returns monotonically non-decreasing
    `(cost_per_stored_kwh, dc_kw, imp_factor_ac_per_dc)` segments representing
    the lower convex envelope over `[0, p_cap]` and AC import headroom `imp_headroom`.
    """
    rem_p = p_cap
    rem_imp = imp_headroom
    merged: list[tuple[float, float, float]] = []

    for cost, max_dc, imp_factor in raw_seq:
        if rem_p <= _EPS:
            break
        dc_avail = rem_p if max_dc >= rem_p else max_dc
        if imp_factor > 0.0 and math.isfinite(rem_imp):
            imp_dc = rem_imp / imp_factor
            if imp_dc < dc_avail:
                dc_avail = imp_dc
        if dc_avail <= _EPS:
            continue
        rem_p -= dc_avail
        if imp_factor > 0.0 and math.isfinite(rem_imp):
            rem_imp = max(0.0, rem_imp - dc_avail * imp_factor)

        merged.append((cost, dc_avail, imp_factor))
        while len(merged) >= 2 and merged[-1][0] < merged[-2][0]:
            c2, w2, f2 = merged.pop()
            c1, w1, f1 = merged.pop()
            w_tot = w1 + w2
            merged.append(
                (
                    (c1 * w1 + c2 * w2) / w_tot,
                    w_tot,
                    (f1 * w1 + f2 * w2) / w_tot,
                )
            )

    return merged


def _step_charge_segments(
    ctx: _RailContext,
    t: int,
    cap_ac: float,
    used_r_dc: float = 0.0,
    used_g_dc: float = 0.0,
    max_stored_kwh: float | None = None,
) -> list[tuple[float, float, int]]:
    """Return sorted feasible charge segments `(cost_per_stored_kwh, stored_kwh, kind)`.

    Builds the two physical carrier sequences in strict AC/DC settlement order
    (`_LOT_KIND_REGEN`: `[regen_waste, regen_exp, regen_load]`;
    `_LOT_KIND_GRID`: `[pv_curt, pv_exp, grid_imp]`), applies lower-convex-envelope
    PAVA merging capped to the reachable power/energy budget within each carrier,
    and then merge-sorts the convexified carrier lists together.
    """
    if ctx.capacity_kwh <= 0.0 or ctx.e_max_kwh <= ctx.e_min_kwh + _EPS:
        return []
    p_budget = max(0.0, ctx.p_charge_max_kw - used_r_dc - used_g_dc)
    if p_budget <= _EPS:
        return []

    dt = ctx.dt
    eta_c = ctx.eta_charge
    eta_rect = ctx.eta_rectifier
    eta_inv = ctx.eta_inverter

    e_span_kwh = max(0.0, ctx.e_max_kwh - ctx.e_min_kwh + ctx.standby_loss_kw * dt)
    e_limit_kwh = (
        min(e_span_kwh, max(0.0, max_stored_kwh))
        if max_stored_kwh is not None
        else e_span_kwh
    )
    p_cap = min(p_budget, e_limit_kwh / (eta_c * dt))
    if p_cap <= _EPS:
        return []

    c_imp = ctx.import_price[t]
    c_exp = ctx.export_price[t]

    if used_r_dc <= _EPS and used_g_dc <= _EPS:
        cur_imp = ctx.base_imp[t]
        cur_exp = ctx.base_exp[t]
        cur_pv_curt = ctx.base_pv_curt[t]
        cur_regen_waste = ctx.base_regen_waste[t]
        cur_inv_to_load = ctx.base_inv_to_load[t]
        cur_inv_to_exp = ctx.base_inv_to_exp[t]
    else:
        (
            _cur_r_grid,
            cur_regen_waste,
            cur_pv_curt,
            cur_imp,
            cur_exp,
            cur_inv_to_load,
            cur_inv_to_exp,
        ) = _settle_ac_bus(
            rect_ac_in=(ctx.net_dc_load_kw[t] + used_g_dc) / eta_rect,
            pv=ctx.pv_kw[t],
            surplus_rem=max(0.0, ctx.surplus_regen_kw[t] - used_r_dc),
            c_imp=c_imp,
            c_exp=c_exp,
            reversible=ctx.reversible_substation,
            eta_inv=eta_inv,
            import_limit=ctx.substation_import_limit_kw,
            export_limit=ctx.grid_export_limit_kw,
        )

    imp_headroom = max(0.0, cap_ac - cur_imp) if math.isfinite(cap_ac) else math.inf

    regen_waste_dc = cur_regen_waste
    regen_exp_dc = (cur_inv_to_exp / eta_inv) if ctx.reversible_substation else 0.0
    regen_load_dc = (cur_inv_to_load / eta_inv) if ctx.reversible_substation else 0.0

    pv_curt_dc = cur_pv_curt * eta_rect
    pv_exp_dc = max(0.0, cur_exp - cur_inv_to_exp) * eta_rect

    c_exp_pos = max(0.0, c_exp)
    c_regen_exp = eta_inv * c_exp_pos / eta_c
    c_regen_load = eta_inv * c_imp / eta_c
    c_pv_exp = c_exp_pos / (eta_rect * eta_c)
    c_grid_imp = c_imp / (eta_rect * eta_c)

    # Shared reversible export barrier when grid import is cheaper than inverted braking export:
    # increasing rectifier AC load also diverts cur_inv_to_exp before grid_import can rise.
    if (
        ctx.reversible_substation
        and c_imp >= 0.0
        and cur_inv_to_exp > _EPS
        and c_grid_imp < c_regen_exp
    ):
        segments: list[tuple[float, float, int]] = []
        rem_p = p_cap
        rem_imp = imp_headroom

        # Zero-cost segments always precede positive-cost segments when c_imp >= 0
        if regen_waste_dc > _EPS and rem_p > _EPS:
            w_rw = min(rem_p, regen_waste_dc)
            rem_p -= w_rw
            segments.append((0.0, w_rw * eta_c * dt, _LOT_KIND_REGEN))
        if pv_curt_dc > _EPS and rem_p > _EPS:
            w_pc = min(rem_p, pv_curt_dc)
            rem_p -= w_pc
            segments.append((0.0, w_pc * eta_c * dt, _LOT_KIND_GRID))

        if rem_p <= _EPS:
            return segments

        regen_pos_raw: list[tuple[float, float, float]] = [
            (c_regen_exp, regen_exp_dc, 0.0)
        ]
        if regen_load_dc > _EPS and rem_imp > _EPS:
            regen_pos_raw.append((c_regen_load, regen_load_dc, eta_inv))
        regen_pos = _convexify_carrier_segments(regen_pos_raw, rem_p, rem_imp)

        grid_pos_raw: list[tuple[float, float, float]] = [
            (c_pv_exp, pv_exp_dc + cur_inv_to_exp * eta_rect, 0.0)
        ]
        if rem_imp > _EPS:
            grid_pos_raw.append((c_grid_imp, rem_p, 1.0 / eta_rect))
        grid_pos = _convexify_carrier_segments(grid_pos_raw, rem_p, rem_imp)

        if not grid_pos or (regen_pos and regen_pos[0][0] <= grid_pos[0][0]):
            last_r_cost = 0.0
            for cost, dc_kw, imp_f in regen_pos:
                rem_p -= dc_kw
                if imp_f > 0.0 and math.isfinite(rem_imp):
                    rem_imp = max(0.0, rem_imp - dc_kw * imp_f)
                segments.append((cost, dc_kw * eta_c * dt, _LOT_KIND_REGEN))
                last_r_cost = cost
            if rem_p > _EPS:
                # cur_inv_to_exp is now exhausted by REGEN; residual GRID sees only PV export -> grid import
                grid_tail_raw: list[tuple[float, float, float]] = []
                if pv_exp_dc > _EPS:
                    grid_tail_raw.append((c_pv_exp, pv_exp_dc, 0.0))
                if rem_imp > _EPS:
                    grid_tail_raw.append((c_grid_imp, rem_p, 1.0 / eta_rect))
                grid_tail = _convexify_carrier_segments(grid_tail_raw, rem_p, rem_imp)
                floor_cost = last_r_cost + 1e-11
                for cost, dc_kw, _imp_f in grid_tail:
                    segments.append(
                        (
                            cost if cost >= floor_cost else floor_cost,
                            dc_kw * eta_c * dt,
                            _LOT_KIND_GRID,
                        )
                    )
        else:
            for cost, dc_kw, _imp_f in grid_pos:
                segments.append((cost, dc_kw * eta_c * dt, _LOT_KIND_GRID))
        return segments

    # Fast path: when c_imp >= max(0, c_exp), both physical carrier sequences
    # [regen_waste, regen_exp, regen_load] and [pv_curt, pv_exp, grid_imp] are
    # already monotonically non-decreasing (PAVA is an exact no-op).
    if c_imp >= c_exp_pos:
        raw_mono: list[tuple[float, float, int, float]] = []
        if regen_waste_dc > _EPS:
            raw_mono.append((0.0, regen_waste_dc, _LOT_KIND_REGEN, 0.0))
        if regen_exp_dc > _EPS:
            raw_mono.append((c_regen_exp, regen_exp_dc, _LOT_KIND_REGEN, 0.0))
        if regen_load_dc > _EPS and imp_headroom > _EPS:
            raw_mono.append((c_regen_load, regen_load_dc, _LOT_KIND_REGEN, eta_inv))
        if pv_curt_dc > _EPS:
            raw_mono.append((0.0, pv_curt_dc, _LOT_KIND_GRID, 0.0))
        if pv_exp_dc > _EPS:
            raw_mono.append((c_pv_exp, pv_exp_dc, _LOT_KIND_GRID, 0.0))
        if imp_headroom > _EPS:
            raw_mono.append((c_grid_imp, p_cap, _LOT_KIND_GRID, 1.0 / eta_rect))
        raw_mono.sort(key=lambda item: (item[0], item[2]))
        mono_out: list[tuple[float, float, int]] = []
        rem_p = p_cap
        rem_imp = imp_headroom
        for cost, max_dc, kind, imp_factor in raw_mono:
            if rem_p <= _EPS:
                break
            dc_avail = rem_p if max_dc >= rem_p else max_dc
            if imp_factor > 0.0 and math.isfinite(rem_imp):
                imp_dc = rem_imp / imp_factor
                if imp_dc < dc_avail:
                    dc_avail = imp_dc
            if dc_avail <= _EPS:
                continue
            rem_p -= dc_avail
            if imp_factor > 0.0 and math.isfinite(rem_imp):
                rem_imp = max(0.0, rem_imp - dc_avail * imp_factor)
            mono_out.append((cost, dc_avail * eta_c * dt, kind))
        return mono_out

    # Carrier 1 (_LOT_KIND_REGEN): strict physical order [regen_waste, regen_exp, regen_load]
    regen_raw: list[tuple[float, float, float]] = []
    if regen_waste_dc > _EPS:
        regen_raw.append((0.0, regen_waste_dc, 0.0))
    if regen_exp_dc > _EPS:
        regen_raw.append((c_regen_exp, regen_exp_dc, 0.0))
    if regen_load_dc > _EPS and imp_headroom > _EPS:
        regen_raw.append((c_regen_load, regen_load_dc, eta_inv))

    # Carrier 2 (_LOT_KIND_GRID): strict physical order [pv_curt, pv_exp, grid_imp]
    grid_raw: list[tuple[float, float, float]] = []
    if pv_curt_dc > _EPS:
        grid_raw.append((0.0, pv_curt_dc, 0.0))
    if pv_exp_dc > _EPS:
        grid_raw.append((c_pv_exp, pv_exp_dc, 0.0))
    if imp_headroom > _EPS:
        grid_raw.append((c_grid_imp, p_cap, 1.0 / eta_rect))

    # Exact 2-way merge of the two convexified carrier sequences: re-convexifying
    # against remaining (rem_p, rem_imp) after each pop guarantees no pooled PAVA
    # block is ever clipped to an unreachable downstream segment.
    segments_out: list[tuple[float, float, int]] = []
    rem_p = p_cap
    rem_imp = imp_headroom
    inv_exp_rem = cur_inv_to_exp
    r_consumed_dc = 0.0

    while rem_p > _EPS:
        regen_conv = _convexify_carrier_segments(regen_raw, rem_p, rem_imp)
        if not grid_raw:
            grid_conv: list[tuple[float, float, float]] = []
        elif c_imp < 0.0 and inv_exp_rem > _EPS and c_exp > 0.0:
            # Crossing into AC deficit under negative import price forfeits inv_exp_rem revenue
            pv_rem_dc = sum(w for _c, w, f in grid_raw if f == 0.0)
            rem_after_pv = max(0.0, rem_p - pv_rem_dc)
            max_g = (
                min(rem_after_pv, rem_imp * eta_rect)
                if math.isfinite(rem_imp)
                else rem_after_pv
            )
            if max_g > _EPS:
                adj_c = c_grid_imp + (inv_exp_rem * c_exp) / (max_g * eta_c)
                adj_raw = [
                    (adj_c, max_g, f) if f > 0.0 else (c, w, f) for c, w, f in grid_raw
                ]
                grid_conv = _convexify_carrier_segments(adj_raw, rem_p, rem_imp)
            else:
                grid_conv = _convexify_carrier_segments(grid_raw, rem_p, rem_imp)
        else:
            grid_conv = _convexify_carrier_segments(grid_raw, rem_p, rem_imp)

        if not regen_conv and not grid_conv:
            break

        take_regen = bool(regen_conv) and (
            not grid_conv or regen_conv[0][0] <= grid_conv[0][0]
        )
        if take_regen:
            cost, dc_avail, imp_factor = regen_conv[0]
            regen_raw = _consume_raw_prefix(regen_raw, dc_avail)
            r_consumed_dc += dc_avail
            if inv_exp_rem > _EPS and r_consumed_dc > regen_waste_dc + _EPS:
                inv_exp_used_dc = max(0.0, r_consumed_dc - regen_waste_dc)
                inv_exp_rem = max(0.0, cur_inv_to_exp - inv_exp_used_dc * eta_inv)
            kind = _LOT_KIND_REGEN
        else:
            cost, dc_avail, imp_factor = grid_conv[0]
            grid_raw = _consume_raw_prefix(grid_raw, dc_avail)
            kind = _LOT_KIND_GRID

        rem_p = max(0.0, rem_p - dc_avail)
        if imp_factor > 0.0 and math.isfinite(rem_imp):
            rem_imp = max(0.0, rem_imp - dc_avail * imp_factor)
        if segments_out and cost < segments_out[-1][0]:
            # Downstream segment unlocked only after a prerequisite segment was consumed
            cost = segments_out[-1][0] + 1e-11
        segments_out.append((cost, dc_avail * eta_c * dt, kind))

    return segments_out


def _step_discharge_segments(
    ctx: _RailContext,
    t: int,
    d_already_dc: float = 0.0,
) -> list[tuple[float, float]]:
    """Return descending-value discretionary discharge segments `(val_per_stored_kwh, stored_kwh)`."""
    d_budget = max(
        0.0, min(ctx.p_discharge_max_kw, ctx.net_dc_load_kw[t]) - d_already_dc
    )
    if d_budget <= _EPS:
        return []

    dt = ctx.dt
    eta_d = ctx.eta_discharge
    eta_rect = ctx.eta_rectifier
    c_imp = ctx.import_price[t]
    c_exp = ctx.export_price[t]
    exp_lim = ctx.grid_export_limit_kw

    imp_rem = max(0.0, ctx.base_imp[t] - d_already_dc / eta_rect)
    segments: list[tuple[float, float]] = []

    if imp_rem > _EPS:
        if c_imp <= 0.0:
            # Never discharge discretionarily when import price is <= 0
            return []
        d_imp = min(d_budget, imp_rem * eta_rect)
        if d_imp > _EPS:
            segments.append((eta_d * c_imp / eta_rect, (d_imp / eta_d) * dt))
            d_budget -= d_imp
            imp_rem = max(0.0, imp_rem - d_imp / eta_rect)

    # If grid import is now 0, discharging further can free local PV / inverted braking for export
    if d_budget > _EPS and imp_rem <= _EPS and c_exp > 0.0:
        ac_local_served = max(
            0.0,
            ctx.base_rect_ac[t]
            - ctx.base_imp[t]
            - max(0.0, d_already_dc / eta_rect - ctx.base_imp[t]),
        )
        exp_headroom = (
            max(0.0, exp_lim - ctx.base_exp[t]) if exp_lim is not None else math.inf
        )
        d_exp = min(d_budget, ac_local_served * eta_rect, exp_headroom * eta_rect)
        if d_exp > _EPS:
            segments.append((eta_d * c_exp / eta_rect, (d_exp / eta_d) * dt))

    return segments


# ---------------------------------------------------------------------------
# Fast feasibility check & greedy peak-shaving fallback for a billing period
# ---------------------------------------------------------------------------


def _greedy_cap_schedule_slice(
    ctx: _RailContext,
    start: int,
    end: int,
    cap_ac: float,
    e_start: float,
    require_terminal: bool,
) -> tuple[bool, list[float], list[float], list[float], float]:
    """Check if peak cap `cap_ac` is physically feasible on [start, end).

    Returns (feasible, r_ess_slice, g_ess_slice, d_ess_slice, e_end).
    """
    m = end - start
    r_slice = [0.0] * m
    g_slice = [0.0] * m
    d_slice = [0.0] * m

    dt = ctx.dt
    eta_c = ctx.eta_charge
    eta_d = ctx.eta_discharge
    eta_rect = ctx.eta_rectifier
    e_min = ctx.e_min_kwh
    e_max = ctx.e_max_kwh
    standby_kw = ctx.standby_loss_kw

    e_cur = e_start
    feasible = True

    for idx in range(m):
        t = start + idx
        base_imp = ctx.base_imp[t]
        if base_imp > cap_ac + _tol(cap_ac):
            need_dc = (base_imp - cap_ac) * eta_rect
            max_dc = min(ctx.p_discharge_max_kw, ctx.net_dc_load_kw[t])
            if need_dc > max_dc + _tol(max_dc):
                feasible = False
                d_act = max_dc
            else:
                d_act = min(need_dc, max_dc)
            need_e = (d_act / eta_d) * dt
            if e_cur - need_e < e_min - _tol(e_max):
                feasible = False
                d_act = max(0.0, (e_cur - e_min) * eta_d / dt)
                need_e = (d_act / eta_d) * dt
            d_slice[idx] = d_act
            e_cur = max(e_min, e_cur - need_e)
        else:
            # Greedily charge as much as allowed below cap_ac to maximize feasibility
            room_e = max(0.0, e_max - e_cur)
            if room_e > _EPS and ctx.p_charge_max_kw > 0.0:
                segs = _step_charge_segments(ctx, t, cap_ac, max_stored_kwh=room_e)
                for _cost, seg_e, kind in segs:
                    if room_e <= _EPS:
                        break
                    take_e = seg_e if seg_e <= room_e else room_e
                    dc_kw = take_e / (eta_c * dt)
                    if kind == _LOT_KIND_REGEN:
                        r_slice[idx] += dc_kw
                    else:
                        g_slice[idx] += dc_kw
                    e_cur += take_e
                    room_e -= take_e

        if standby_kw > 0.0:
            e_cur = max(e_min, e_cur - standby_kw * dt)

    if require_terminal and e_cur < e_start - _tol(e_max):
        feasible = False

    return feasible, r_slice, g_slice, d_slice, e_cur


# ---------------------------------------------------------------------------
# Core O(T log T) Exact Dual-Heap Dispatch Passes
# ---------------------------------------------------------------------------


def _run_forward_pass(
    ctx: _RailContext,
    caps: list[float],
    d_req: list[float],
    r_ess: list[float],
    g_ess: list[float],
    d_ess: list[float],
    e_base: list[float],
    *,
    prefer_free_regen: bool = False,
) -> float:
    """Pass A: Forward charge->discharge matching & mandatory peak-shaving fulfillment.

    Modifies `r_ess`, `g_ess`, `d_ess` in-place.
    Returns any mandatory peak-shaving energy deficit borrowed from initial SoC (kWh).
    """
    n = ctx.n
    dt = ctx.dt
    eta_c = ctx.eta_charge
    eta_d = ctx.eta_discharge
    e_min = ctx.e_min_kwh
    e_max = ctx.e_max_kwh

    heap = _DualHeap()
    # Cumulative mandatory borrowing from e_base (when early peaks occur before charging)
    borrowed_req = 0.0

    for t in range(n):
        # Current committed energy level entering step t (including earlier mandatory borrows)
        e_here = e_base[t] - borrowed_req
        max_tent = max(0.0, e_max - e_here)
        if heap.total_qty > max_tent + _EPS:
            heap.evict_max_down_to(max_tent)

        # Check existing mode of step t (mutual exclusivity)
        existing_chg = r_ess[t] + g_ess[t]
        existing_dis = d_ess[t]

        # 1. Mandatory peak-shaving discharge (highest priority)
        if d_req[t] > _EPS:
            q_req = (d_req[t] / eta_d) * dt
            # Pop cheapest lots regardless of cost to supply mandatory peak shaving
            taken = heap.consume_min(q_req)
            supplied = 0.0
            for src_step, src_kind, qty in taken:
                if src_kind == _LOT_KIND_REGEN:
                    r_ess[src_step] += qty / (eta_c * dt)
                elif src_kind == _LOT_KIND_GRID:
                    g_ess[src_step] += qty / (eta_c * dt)
                else:
                    d_ess[src_step] = max(0.0, d_ess[src_step] - (qty * eta_d) / dt)
                    if d_ess[src_step] <= _EPS:
                        d_ess[src_step] = 0.0
                supplied += qty

            shortfall = max(0.0, q_req - supplied)
            if shortfall > _EPS:
                # Borrow from available initial SoC above e_min
                avail_down = max(0.0, (e_base[t] - borrowed_req) - e_min)
                borrow = min(shortfall, avail_down)
                borrowed_req += borrow
                supplied += borrow

            d_commit_dc = (supplied * eta_d) / dt
            d_ess[t] += d_commit_dc
            existing_dis = d_ess[t]

            # Any remaining discretionary discharge capacity at this peak step
            dis_segs = _step_discharge_segments(ctx, t, d_already_dc=existing_dis)
            pending_cancel_lots: list[tuple[float, float]] = []
            for v_dis, seg_q in dis_segs:
                rem_q = seg_q
                seg_committed_q = 0.0
                while rem_q > _EPS:
                    cheapest = heap.peek_min_lot()
                    if cheapest is None or cheapest.price >= v_dis - _EPS:
                        break
                    take = rem_q if rem_q <= cheapest.qty else cheapest.qty
                    taken_d = heap.consume_min(take)
                    for src_step, src_kind, qty in taken_d:
                        if src_kind == _LOT_KIND_REGEN:
                            r_ess[src_step] += qty / (eta_c * dt)
                        elif src_kind == _LOT_KIND_GRID:
                            g_ess[src_step] += qty / (eta_c * dt)
                        else:
                            d_ess[src_step] = max(
                                0.0, d_ess[src_step] - (qty * eta_d) / dt
                            )
                            if d_ess[src_step] <= _EPS:
                                d_ess[src_step] = 0.0
                        d_ess[t] += (qty * eta_d) / dt
                        seg_committed_q += qty
                    rem_q -= take
                if seg_committed_q > _EPS:
                    pending_cancel_lots.append((v_dis, seg_committed_q))
            for v_dis, committed_q in pending_cancel_lots:
                heap.push(v_dis, committed_q, t, _LOT_KIND_CANCEL_DIS)
            # Step committed to discharge; cannot charge
            continue

        # 2. Non-peak step: decide whether to discharge against earlier cheap lots
        skip_dis = False
        if existing_chg > _EPS:
            skip_dis = True
        elif prefer_free_regen and ctx.base_regen_waste[t] > _EPS:
            skip_dis = True

        discharged_here = False
        if not skip_dis:
            dis_segs = _step_discharge_segments(ctx, t, d_already_dc=existing_dis)
            pending_cancel_lots_np: list[tuple[float, float]] = []
            for v_dis, seg_q in dis_segs:
                rem_q = seg_q
                seg_committed_q = 0.0
                while rem_q > _EPS:
                    cheapest = heap.peek_min_lot()
                    if cheapest is None or cheapest.price >= v_dis - _EPS:
                        break
                    take = rem_q if rem_q <= cheapest.qty else cheapest.qty
                    taken_d = heap.consume_min(take)
                    for src_step, src_kind, qty in taken_d:
                        if src_kind == _LOT_KIND_REGEN:
                            r_ess[src_step] += qty / (eta_c * dt)
                        elif src_kind == _LOT_KIND_GRID:
                            g_ess[src_step] += qty / (eta_c * dt)
                        else:
                            d_ess[src_step] = max(
                                0.0, d_ess[src_step] - (qty * eta_d) / dt
                            )
                            if d_ess[src_step] <= _EPS:
                                d_ess[src_step] = 0.0
                        d_ess[t] += (qty * eta_d) / dt
                        seg_committed_q += qty
                    rem_q -= take
                    discharged_here = True
                if seg_committed_q > _EPS:
                    pending_cancel_lots_np.append((v_dis, seg_committed_q))
            for v_dis, committed_q in pending_cancel_lots_np:
                heap.push(v_dis, committed_q, t, _LOT_KIND_CANCEL_DIS)

        if discharged_here or existing_dis > _EPS:
            continue

        # 3. Push feasible charge segments into tentative inventory heap
        # Ensure we do not exceed e_max at t+1 (accounting for e_base[t+1])
        next_room = max(0.0, e_max - (e_base[t + 1] - borrowed_req))
        if next_room <= _EPS:
            continue

        chg_segs = _step_charge_segments(
            ctx,
            t,
            caps[t],
            used_r_dc=r_ess[t],
            used_g_dc=g_ess[t],
            max_stored_kwh=next_room,
        )
        for c_chg, seg_q, kind in chg_segs:
            if heap.total_qty + seg_q <= next_room + _EPS:
                heap.push(c_chg, seg_q, t, kind)
            else:
                # Fill remaining room first
                free_room = max(0.0, next_room - heap.total_qty)
                if free_room > _EPS:
                    heap.push(c_chg, free_room, t, kind)
                    seg_q -= free_room
                # Evict more expensive tentative lots and replace with cheaper c_chg
                while seg_q > _EPS:
                    priciest = heap.peek_max_lot()
                    if priciest is None or priciest.price <= c_chg + _EPS:
                        break
                    swap = seg_q if seg_q <= priciest.qty else priciest.qty
                    heap.consume_max(swap)
                    heap.push(c_chg, swap, t, kind)
                    seg_q -= swap

        # If we have an open mandatory borrow and reached e_max, lock in cheapest repayment now
        if borrowed_req > _EPS and heap.total_qty >= next_room - _EPS:
            repay_now = min(borrowed_req, heap.total_qty)
            if repay_now > _EPS:
                for src_step, src_kind, qty in heap.consume_min(repay_now):
                    if src_kind == _LOT_KIND_REGEN:
                        r_ess[src_step] += qty / (eta_c * dt)
                    elif src_kind == _LOT_KIND_GRID:
                        g_ess[src_step] += qty / (eta_c * dt)
                    else:
                        d_ess[src_step] = max(0.0, d_ess[src_step] - (qty * eta_d) / dt)
                        if d_ess[src_step] <= _EPS:
                            d_ess[src_step] = 0.0
                    borrowed_req = max(0.0, borrowed_req - qty)

    # Repay any remaining mandatory borrow from cheapest surviving feasible lots
    if borrowed_req > _EPS and ctx.enforce_terminal_soc and heap.total_qty > _EPS:
        repay_end = min(borrowed_req, heap.total_qty)
        for src_step, src_kind, qty in heap.consume_min(repay_end):
            if src_kind == _LOT_KIND_REGEN:
                r_ess[src_step] += qty / (eta_c * dt)
            elif src_kind == _LOT_KIND_GRID:
                g_ess[src_step] += qty / (eta_c * dt)
            else:
                d_ess[src_step] = max(0.0, d_ess[src_step] - (qty * eta_d) / dt)
                if d_ess[src_step] <= _EPS:
                    d_ess[src_step] = 0.0
            borrowed_req = max(0.0, borrowed_req - qty)

    return borrowed_req


def _run_reverse_pass(
    ctx: _RailContext,
    caps: list[float],
    d_req: list[float],
    r_ess: list[float],
    g_ess: list[float],
    d_ess: list[float],
    e_base: list[float],
) -> None:
    """Pass B: Reverse discharge->recharge matching using available SoC above e_min.

    Modifies `r_ess`, `g_ess`, `d_ess` in-place while preserving exact terminal SoC.
    """
    n = ctx.n
    dt = ctx.dt
    eta_c = ctx.eta_charge
    eta_d = ctx.eta_discharge
    e_min = ctx.e_min_kwh

    heap = _DualHeap()

    for t in range(n):
        # Clamp tentative downward shift so e_base[t] - tent_down >= e_min
        avail_down = max(0.0, e_base[t] - e_min)
        if heap.total_qty > avail_down + _EPS:
            heap.evict_min_down_to(avail_down)

        existing_chg = r_ess[t] + g_ess[t]
        existing_dis = d_ess[t]

        # 1. Charge at step t to repay higher-value earlier tentative discharges
        charged_here = False
        if d_req[t] <= _EPS and existing_dis <= _EPS and heap.total_qty > _EPS:
            chg_segs = _step_charge_segments(
                ctx,
                t,
                caps[t],
                used_r_dc=r_ess[t],
                used_g_dc=g_ess[t],
                max_stored_kwh=heap.total_qty,
            )
            for c_chg, seg_q, kind in chg_segs:
                rem_q = seg_q
                while rem_q > _EPS:
                    best_dis = heap.peek_max_lot()
                    if best_dis is None or best_dis.price <= c_chg + _EPS:
                        break
                    take = rem_q if rem_q <= best_dis.qty else best_dis.qty
                    taken_r = heap.consume_max(take)
                    for dis_step, _kind, qty in taken_r:
                        d_ess[dis_step] += (qty * eta_d) / dt
                        dc_chg = qty / (eta_c * dt)
                        if kind == _LOT_KIND_REGEN:
                            r_ess[t] += dc_chg
                        else:
                            g_ess[t] += dc_chg
                    rem_q -= take
                    charged_here = True

        if charged_here or existing_chg > _EPS:
            continue

        # 2. Push discretionary discharge segments into tentative discharge heap
        next_down = max(0.0, e_base[t + 1] - e_min)
        if next_down <= _EPS:
            continue

        dis_segs = _step_discharge_segments(ctx, t, d_already_dc=existing_dis)
        for v_dis, seg_q in dis_segs:
            if heap.total_qty + seg_q <= next_down + _EPS:
                heap.push(v_dis, seg_q, t, _LOT_KIND_DISCHARGE)
            else:
                free_down = max(0.0, next_down - heap.total_qty)
                if free_down > _EPS:
                    heap.push(v_dis, free_down, t, _LOT_KIND_DISCHARGE)
                    seg_q -= free_down
                # Replace lower-value tentative discharges with higher v_dis
                while seg_q > _EPS:
                    lowest = heap.peek_min_lot()
                    if lowest is None or lowest.price >= v_dis - _EPS:
                        break
                    swap = seg_q if seg_q <= lowest.qty else lowest.qty
                    heap.consume_min(swap)
                    heap.push(v_dis, swap, t, _LOT_KIND_DISCHARGE)
                    seg_q -= swap


def _compute_energy_trajectory(
    ctx: _RailContext,
    r_ess: list[float],
    g_ess: list[float],
    d_ess: list[float],
    *,
    clamp_in_place: bool = False,
) -> list[float]:
    """Compute exact stored-energy trajectory E[0..N] for a candidate schedule.

    When `clamp_in_place=True`, enforces the exact same [e_min, e_max], power, and
    mutual-exclusivity clamping as `_simulate_schedule` directly on `r_ess`, `g_ess`,
    and `d_ess` so downstream terminal-SoC repair matches simulation bit-for-bit.
    """
    n = ctx.n
    dt = ctx.dt
    eta_c = ctx.eta_charge
    eta_d = ctx.eta_discharge
    e_min = ctx.e_min_kwh
    e_max = ctx.e_max_kwh
    p_chg_max = ctx.p_charge_max_kw
    p_dis_max = ctx.p_discharge_max_kw
    standby_kw = ctx.standby_loss_kw

    e_traj = [ctx.e_init_kwh] * (n + 1)
    e_sum = ctx.e_init_kwh
    e_comp = 0.0
    for t in range(n):
        e_cur = e_sum + e_comp
        r_act = max(0.0, r_ess[t])
        g_act = max(0.0, g_ess[t])
        d_act = max(0.0, d_ess[t])

        if clamp_in_place:
            if d_act > _EPS and (r_act + g_act) > _EPS:
                if d_act >= r_act + g_act:
                    r_act = 0.0
                    g_act = 0.0
                else:
                    d_act = 0.0
            if d_act > _EPS:
                d_cap = min(p_dis_max, ctx.net_dc_load_kw[t])
                max_dis_from_e = max(0.0, (e_cur - e_min) * eta_d / dt)
                d_act = min(d_act, d_cap, max_dis_from_e)
                if d_act <= _EPS:
                    d_act = 0.0
            elif (r_act + g_act) > _EPS:
                max_chg_from_e = max(
                    0.0, (e_max - e_cur + standby_kw * dt) / (eta_c * dt)
                )
                chg_cap = min(p_chg_max, max_chg_from_e)
                r_act = min(r_act, ctx.surplus_regen_kw[t], chg_cap)
                g_act = min(g_act, max(0.0, chg_cap - r_act))
                if r_act <= _EPS:
                    r_act = 0.0
                if g_act <= _EPS:
                    g_act = 0.0

        p_chg = r_act + g_act
        pre_e = e_cur + (eta_c * p_chg - d_act / eta_d) * dt
        sb = min(standby_kw * dt, max(0.0, pre_e - e_min)) if standby_kw > 0.0 else 0.0
        delta_e = (eta_c * p_chg - d_act / eta_d) * dt - sb

        if clamp_in_place:
            tent_e = e_cur + delta_e
            if tent_e > e_max and p_chg > 0.0:
                trim_p = min(p_chg, (tent_e - e_max) / (eta_c * dt))
                trim_g = min(g_act, trim_p)
                g_act -= trim_g
                r_act = max(0.0, r_act - (trim_p - trim_g))
                p_chg = r_act + g_act
                delta_e = (eta_c * p_chg - d_act / eta_d) * dt - sb
            elif tent_e < e_min:
                def_e = e_min - tent_e
                if sb > 0.0:
                    trim_sb = min(sb, def_e)
                    sb -= trim_sb
                    def_e -= trim_sb
                if def_e > 0.0 and d_act > 0.0:
                    d_act = max(0.0, d_act - min(d_act, def_e * eta_d / dt))
                delta_e = (eta_c * p_chg - d_act / eta_d) * dt - sb
            r_ess[t] = r_act
            g_ess[t] = g_act
            d_ess[t] = d_act

        t_sum = e_sum + delta_e
        if abs(e_sum) >= abs(delta_e):
            e_comp += (e_sum - t_sum) + delta_e
        else:
            e_comp += (delta_e - t_sum) + e_sum
        e_sum = t_sum
        e_traj[t + 1] = e_sum + e_comp
    return e_traj


def _discretionary_trim_segments(
    ctx: _RailContext,
    t: int,
    d_cur_dc: float,
    d_req_dc: float,
) -> list[tuple[float, float]]:
    """Return ascending-cost trimmable discretionary discharge segments `(avoided_val_per_stored_kwh, stored_kwh)`."""
    trimmable_dc = max(0.0, d_cur_dc - d_req_dc)
    if trimmable_dc <= _EPS:
        return []

    dt = ctx.dt
    eta_d = ctx.eta_discharge
    eta_rect = ctx.eta_rectifier
    base_imp_dc = ctx.base_imp[t] * eta_rect

    # Portion above base_imp_dc was only freeing PV/inverted braking for export
    d_exp_part = min(trimmable_dc, max(0.0, d_cur_dc - base_imp_dc))
    d_imp_part = max(0.0, trimmable_dc - d_exp_part)

    segs: list[tuple[float, float]] = []
    if d_exp_part > _EPS:
        v_exp = eta_d * max(0.0, ctx.export_price[t]) / eta_rect
        segs.append((v_exp, (d_exp_part / eta_d) * dt))
    if d_imp_part > _EPS:
        v_imp = eta_d * ctx.import_price[t] / eta_rect
        segs.append((v_imp, (d_imp_part / eta_d) * dt))
    segs.sort(key=lambda x: x[0])
    return segs


def _repair_terminal_soc_deficit(
    ctx: _RailContext,
    caps: list[float],
    d_req: list[float],
    r_ess: list[float],
    g_ess: list[float],
    d_ess: list[float],
) -> None:
    """Restore E_final >= E_init via cheapest feasible charging and/or discretionary discharge trimming."""
    n = ctx.n
    dt = ctx.dt
    eta_c = ctx.eta_charge
    eta_d = ctx.eta_discharge
    e_max = ctx.e_max_kwh
    tol_e = _tol(e_max)

    use_clamp = ctx.standby_loss_kw > 0.0
    e_traj = _compute_energy_trajectory(
        ctx, r_ess, g_ess, d_ess, clamp_in_place=use_clamp
    )
    deficit = ctx.e_init_kwh - e_traj[n]
    if deficit <= tol_e:
        return

    suffix_room = [0.0] * n

    # Up to 8 merit-order rounds: combines Phase A (cheapest feasible charge on non-discharging
    # steps) and Phase B (lowest avoided-value discretionary discharge trim) respecting suffix_room.
    # Steps whose discretionary discharge trims to 0 become eligible for charging on the next round,
    # and each round refreshes exact e_traj and suffix_room until deficit <= tol_e or no progress.
    for _round in range(8):
        run_min = e_max - e_traj[n]
        for t in range(n - 1, -1, -1):
            val = e_max - e_traj[t + 1]
            if val < run_min:
                run_min = val
            suffix_room[t] = max(0.0, run_min)

        candidates: list[tuple[float, int, float, int]] = []
        for t in range(n):
            if suffix_room[t] <= _EPS:
                continue
            if d_req[t] <= _EPS and d_ess[t] <= _EPS:
                for c_chg, seg_q, kind in _step_charge_segments(
                    ctx,
                    t,
                    caps[t],
                    used_r_dc=r_ess[t],
                    used_g_dc=g_ess[t],
                    max_stored_kwh=min(deficit, suffix_room[t]),
                ):
                    candidates.append((c_chg, t, seg_q, kind))
            elif d_ess[t] - d_req[t] > _EPS:
                for v_trim, seg_q in _discretionary_trim_segments(
                    ctx, t, d_ess[t], d_req[t]
                ):
                    candidates.append((v_trim, t, seg_q, _LOT_KIND_TRIM_DIS))

        # Cheapest marginal cost first; tie-break latest step first (largest headroom, least standby)
        candidates.sort(key=lambda x: (x[0], -x[1]))

        added_so_far = 0.0
        rem_deficit = deficit
        for _cost, t, seg_q, kind in candidates:
            if rem_deficit <= _EPS:
                break
            room = max(0.0, suffix_room[t] - added_so_far)
            take = min(rem_deficit, seg_q, room)
            if take <= _EPS:
                continue
            if kind == _LOT_KIND_TRIM_DIS:
                d_ess[t] = max(d_req[t], d_ess[t] - (take * eta_d) / dt)
                if d_ess[t] <= _EPS:
                    d_ess[t] = 0.0
            elif kind == _LOT_KIND_REGEN:
                r_ess[t] += take / (eta_c * dt)
            else:
                g_ess[t] += take / (eta_c * dt)
            rem_deficit -= take
            added_so_far += take

        e_traj = _compute_energy_trajectory(
            ctx, r_ess, g_ess, d_ess, clamp_in_place=use_clamp
        )
        new_deficit = ctx.e_init_kwh - e_traj[n]
        if (
            new_deficit <= tol_e
            or added_so_far <= _EPS
            or new_deficit >= deficit - _EPS
        ):
            return
        deficit = new_deficit


def _run_surplus_capture_pass(
    ctx: _RailContext,
    caps: list[float],
    d_req: list[float],
    r_ess: list[float],
    g_ess: list[float],
    d_ess: list[float],
) -> None:
    """Pass C: Capture strictly negative-cost grid charging & free wasted regen into remaining headroom."""
    e_traj = _compute_energy_trajectory(ctx, r_ess, g_ess, d_ess)
    n = ctx.n
    dt = ctx.dt
    eta_c = ctx.eta_charge
    e_max = ctx.e_max_kwh

    suffix_room = [0.0] * n
    run_min = e_max - e_traj[n]
    for t in range(n - 1, -1, -1):
        val = e_max - e_traj[t + 1]
        if val < run_min:
            run_min = val
        suffix_room[t] = max(0.0, run_min)

    added_so_far = 0.0
    # First prioritize strictly negative-cost charging (e.g. negative EPEX prices)
    neg_steps: list[tuple[float, int, float, int]] = []
    for t in range(n):
        if d_req[t] > _EPS or d_ess[t] > _EPS or suffix_room[t] <= _EPS:
            continue
        segs = _step_charge_segments(
            ctx,
            t,
            caps[t],
            used_r_dc=r_ess[t],
            used_g_dc=g_ess[t],
            max_stored_kwh=suffix_room[t],
        )
        for c_chg, seg_q, kind in segs:
            if c_chg < -_EPS:
                neg_steps.append((c_chg, t, seg_q, kind))
    neg_steps.sort(key=lambda x: (x[0], x[1]))

    if neg_steps:
        for _c_chg, t, seg_q, kind in neg_steps:
            room = max(0.0, suffix_room[t] - added_so_far)
            if room <= _EPS:
                continue
            take = min(seg_q, room)
            dc_kw = take / (eta_c * dt)
            if kind == _LOT_KIND_REGEN:
                r_ess[t] += dc_kw
            else:
                g_ess[t] += dc_kw
            added_so_far += take
        # Refresh suffix_room after negative-cost additions
        e_traj = _compute_energy_trajectory(ctx, r_ess, g_ess, d_ess)
        run_min = e_max - e_traj[n]
        for t in range(n - 1, -1, -1):
            val = e_max - e_traj[t + 1]
            if val < run_min:
                run_min = val
            suffix_room[t] = max(0.0, run_min)
        added_so_far = 0.0

    # Next capture zero-cost surplus braking (avoids rheostatic waste at zero cost)
    for t in range(n):
        if d_req[t] > _EPS or d_ess[t] > _EPS:
            continue
        room = max(0.0, suffix_room[t] - added_so_far)
        if room <= _EPS:
            continue
        segs = _step_charge_segments(
            ctx,
            t,
            caps[t],
            used_r_dc=r_ess[t],
            used_g_dc=g_ess[t],
            max_stored_kwh=room,
        )
        for c_chg, seg_q, kind in segs:
            if c_chg <= _EPS and kind == _LOT_KIND_REGEN:
                take = min(seg_q, room)
                if take > _EPS:
                    r_ess[t] += take / (eta_c * dt)
                    added_so_far += take
                    room -= take


def _run_initial_soc_discharge_pass(
    ctx: _RailContext,
    r_ess: list[float],
    g_ess: list[float],
    d_ess: list[float],
) -> None:
    """Pass D: When enforce_terminal_soc=False, profitably discharge initial SoC."""
    if ctx.enforce_terminal_soc:
        return
    e_traj = _compute_energy_trajectory(ctx, r_ess, g_ess, d_ess)
    n = ctx.n
    dt = ctx.dt
    eta_d = ctx.eta_discharge
    e_min = ctx.e_min_kwh

    suffix_avail = [0.0] * n
    run_min = e_traj[n] - e_min
    for t in range(n - 1, -1, -1):
        val = e_traj[t + 1] - e_min
        if val < run_min:
            run_min = val
        suffix_avail[t] = max(0.0, run_min)

    if suffix_avail[0] <= _EPS and max(suffix_avail, default=0.0) <= _EPS:
        return

    candidates: list[tuple[float, int, float]] = []
    for t in range(n):
        if (r_ess[t] + g_ess[t]) > _EPS or suffix_avail[t] <= _EPS:
            continue
        for v_dis, seg_q in _step_discharge_segments(ctx, t, d_already_dc=d_ess[t]):
            if v_dis > _EPS:
                candidates.append((v_dis, t, seg_q))
    candidates.sort(key=lambda x: (-x[0], x[1]))

    sub_so_far = 0.0
    for _v_dis, t, seg_q in candidates:
        avail = max(0.0, suffix_avail[t] - sub_so_far)
        if avail <= _EPS:
            continue
        take = min(seg_q, avail)
        d_ess[t] += (take * eta_d) / dt
        sub_so_far += take


def _solve_inner(
    ctx: _RailContext,
    caps: list[float],
    *,
    order: str = "AB",
) -> _SimResult:
    """Run one complete inner economic dispatch pass for per-step import caps."""
    n = ctx.n
    eta_rect = ctx.eta_rectifier
    d_req = [0.0] * n
    has_req = False
    for t in range(n):
        if ctx.base_imp[t] > caps[t] + _tol(caps[t]):
            need = min(
                ctx.p_discharge_max_kw,
                ctx.net_dc_load_kw[t],
                (ctx.base_imp[t] - caps[t]) * eta_rect,
            )
            if need > _EPS:
                d_req[t] = need
                has_req = True

    r_ess = [0.0] * n
    g_ess = [0.0] * n
    d_ess = [0.0] * n
    e_init_arr = [ctx.e_init_kwh] * (n + 1)

    if order == "BA" and not has_req:
        _run_reverse_pass(ctx, caps, d_req, r_ess, g_ess, d_ess, e_init_arr)
        e_after_b = _compute_energy_trajectory(ctx, r_ess, g_ess, d_ess)
        _run_forward_pass(ctx, caps, d_req, r_ess, g_ess, d_ess, e_after_b)
    else:
        prefer_regen = order == "ARegenB"
        borrowed_req = _run_forward_pass(
            ctx,
            caps,
            d_req,
            r_ess,
            g_ess,
            d_ess,
            e_init_arr,
            prefer_free_regen=prefer_regen,
        )
        if borrowed_req > _EPS and ctx.enforce_terminal_soc:
            _repair_terminal_soc_deficit(ctx, caps, d_req, r_ess, g_ess, d_ess)
        e_after_a = _compute_energy_trajectory(ctx, r_ess, g_ess, d_ess)
        _run_reverse_pass(ctx, caps, d_req, r_ess, g_ess, d_ess, e_after_a)

    if ctx.standby_loss_kw > 0.0:
        _compute_energy_trajectory(ctx, r_ess, g_ess, d_ess, clamp_in_place=True)

    _run_surplus_capture_pass(ctx, caps, d_req, r_ess, g_ess, d_ess)

    if ctx.standby_loss_kw > 0.0 and ctx.enforce_terminal_soc:
        _repair_terminal_soc_deficit(ctx, caps, d_req, r_ess, g_ess, d_ess)

    _run_initial_soc_discharge_pass(ctx, r_ess, g_ess, d_ess)

    return _simulate_schedule(ctx, r_ess, g_ess, d_ess)


# ---------------------------------------------------------------------------
# Candidate comparator & billing-period peak-cap optimizer
# ---------------------------------------------------------------------------


def _has_import_limit_regression(
    ctx: _RailContext,
    cand: _SimResult,
    baseline: _SimResult,
) -> bool:
    """Check whether `cand` introduces ANY per-step import-limit regression vs baseline."""
    lim = ctx.substation_import_limit_kw
    if lim is None:
        return False
    tol = _tol(max(lim, baseline.peak_grid_import_kw))
    if (
        cand.import_limit_exceedance_kwh
        > baseline.import_limit_exceedance_kwh + tol * ctx.dt
    ):
        return True
    if (
        cand.max_import_limit_exceedance_kw
        > baseline.max_import_limit_exceedance_kw + tol
    ):
        return True
    for t in range(ctx.n):
        c_exc = max(0.0, cand.grid_import_kw[t] - lim)
        b_exc = max(0.0, baseline.grid_import_kw[t] - lim)
        if c_exc > b_exc + tol:
            return True
    return False


def _is_better_candidate(
    ctx: _RailContext,
    cand: _SimResult,
    best: _SimResult,
    baseline: _SimResult,
) -> bool:
    """Strict lexicographic dominance: feasibility -> import-limit exceedance -> total cost -> braking recovery."""
    e_tol = _tol(max(1.0, ctx.capacity_kwh))
    if ctx.enforce_terminal_soc and cand.terminal_soc_deficit_kwh > e_tol:
        return False
    if _has_import_limit_regression(ctx, cand, baseline):
        return False

    lim_tol = _tol(max(1.0, baseline.peak_grid_import_kw) * ctx.dt)
    if cand.import_limit_exceedance_kwh + lim_tol < best.import_limit_exceedance_kwh:
        return True
    if cand.import_limit_exceedance_kwh > best.import_limit_exceedance_kwh + lim_tol:
        return False

    cost_tol = _tol(max(1.0, abs(baseline.total_cost_eur), abs(best.total_cost_eur)))
    if cand.total_cost_eur + cost_tol < best.total_cost_eur:
        return True
    if cand.total_cost_eur > best.total_cost_eur + cost_tol:
        return False

    # Tie-break: higher braking energy captured in ESS (less rheostatic waste)
    return cand.regen_to_ess_kwh > best.regen_to_ess_kwh + _tol(1.0)


def _find_min_feasible_cap_for_period(
    ctx: _RailContext,
    start: int,
    end: int,
    p_base_peak: float,
    floor_cap: float,
) -> float:
    """Binary search the minimum physically achievable AC import cap on [start, end)."""
    if p_base_peak <= floor_cap + _tol(p_base_peak):
        return p_base_peak

    # Lower bound: cannot shave more than min(p_dis_max, net_dc_load) / eta_rect
    lo = floor_cap
    for t in range(start, end):
        max_shave_ac = (
            min(ctx.p_discharge_max_kw, ctx.net_dc_load_kw[t]) / ctx.eta_rectifier
        )
        step_floor = max(0.0, ctx.base_imp[t] - max_shave_ac)
        if step_floor > lo:
            lo = step_floor
    hi = p_base_peak
    if lo >= hi - _tol(hi):
        return hi

    ok_lo, *_ = _greedy_cap_schedule_slice(
        ctx, start, end, lo, ctx.e_init_kwh, ctx.enforce_terminal_soc
    )
    if ok_lo:
        return lo

    for _ in range(18):
        mid = 0.5 * (lo + hi)
        ok, *_ = _greedy_cap_schedule_slice(
            ctx, start, end, mid, ctx.e_init_kwh, ctx.enforce_terminal_soc
        )
        if ok:
            hi = mid
        else:
            lo = mid
    return hi


def _build_period_context(ctx: _RailContext, start: int, end: int) -> _RailContext:
    """Build a lightweight slice context for independent billing-period cap search."""
    return _RailContext(
        n=end - start,
        dt=ctx.dt,
        nominal_voltage_v=ctx.nominal_voltage_v,
        traction_demand_kw=ctx.traction_demand_kw[start:end],
        regen_braking_kw=ctx.regen_braking_kw[start:end],
        receptivity_fraction=ctx.receptivity_fraction[start:end],
        regen_t2t_kw=ctx.regen_t2t_kw[start:end],
        net_dc_load_kw=ctx.net_dc_load_kw[start:end],
        surplus_regen_kw=ctx.surplus_regen_kw[start:end],
        import_price=ctx.import_price[start:end],
        export_price=ctx.export_price[start:end],
        pv_kw=ctx.pv_kw[start:end],
        emission_factor=ctx.emission_factor[start:end],
        eta_rectifier=ctx.eta_rectifier,
        reversible_substation=ctx.reversible_substation,
        eta_inverter=ctx.eta_inverter,
        substation_import_limit_kw=ctx.substation_import_limit_kw,
        grid_export_limit_kw=ctx.grid_export_limit_kw,
        capacity_kwh=ctx.capacity_kwh,
        p_charge_max_kw=ctx.p_charge_max_kw,
        p_discharge_max_kw=ctx.p_discharge_max_kw,
        eta_charge=ctx.eta_charge,
        eta_discharge=ctx.eta_discharge,
        soc_min=ctx.soc_min,
        soc_max=ctx.soc_max,
        soc_init=ctx.soc_init,
        e_min_kwh=ctx.e_min_kwh,
        e_max_kwh=ctx.e_max_kwh,
        e_init_kwh=ctx.e_init_kwh,
        standby_loss_kw=ctx.standby_loss_kw,
        enforce_terminal_soc=ctx.enforce_terminal_soc,
        demand_charge_eur_per_kw=ctx.demand_charge_eur_per_kw,
        billing_periods=[(0, end - start)],
        base_rect_ac=ctx.base_rect_ac[start:end],
        base_imp=ctx.base_imp[start:end],
        base_exp=ctx.base_exp[start:end],
        base_pv_curt=ctx.base_pv_curt[start:end],
        base_regen_grid=ctx.base_regen_grid[start:end],
        base_regen_waste=ctx.base_regen_waste[start:end],
        base_inv_to_load=ctx.base_inv_to_load[start:end],
        base_inv_to_exp=ctx.base_inv_to_exp[start:end],
    )


def _optimize_dispatch(ctx: _RailContext, baseline: _SimResult) -> _SimResult:
    """Optimize wayside ESS dispatch with guaranteed baseline dominance."""
    # Short-circuit if ESS cannot move energy
    ess_inactive = (
        ctx.capacity_kwh <= 0.0
        or ctx.e_max_kwh <= ctx.e_min_kwh + _EPS
        or (
            ctx.p_charge_max_kw <= 0.0
            and (
                ctx.p_discharge_max_kw <= 0.0
                or ctx.enforce_terminal_soc
                or ctx.e_init_kwh <= ctx.e_min_kwh + _EPS
            )
        )
    )
    if ess_inactive:
        return baseline

    imp_lim = ctx.substation_import_limit_kw
    best = baseline

    # Determine per-step caps for baseline-peak (no demand-charge shaving) and optimal peak shaving
    need_peak_search = ctx.demand_charge_eur_per_kw > 0.0 or (
        imp_lim is not None and baseline.max_import_limit_exceedance_kw > _tol(imp_lim)
    )

    if not need_peak_search:
        cap_val = imp_lim if imp_lim is not None else math.inf
        caps = [cap_val] * ctx.n
        for order in ("AB", "BA", "ARegenB"):
            cand = _solve_inner(ctx, caps, order=order)
            if _is_better_candidate(ctx, cand, best, baseline):
                best = cand
        return best

    # Optimize target cap per billing period
    chosen_caps = [math.inf] * ctx.n
    greedy_r = [0.0] * ctx.n
    greedy_g = [0.0] * ctx.n
    greedy_d = [0.0] * ctx.n
    stitched_r = [0.0] * ctx.n
    stitched_g = [0.0] * ctx.n
    stitched_d = [0.0] * ctx.n

    for p_start, p_end in ctx.billing_periods:
        p_base_peak = 0.0
        for t in range(p_start, p_end):
            if ctx.base_imp[t] > p_base_peak:
                p_base_peak = ctx.base_imp[t]

        if p_base_peak <= _EPS:
            p_cap = imp_lim if imp_lim is not None else math.inf
            for t in range(p_start, p_end):
                chosen_caps[t] = p_cap
            continue

        # Target cap upper bound (must not exceed import_limit if baseline was feasible)
        if imp_lim is not None and p_base_peak <= imp_lim + _tol(imp_lim):
            upper_cap = imp_lim if ctx.demand_charge_eur_per_kw == 0.0 else p_base_peak
        else:
            upper_cap = p_base_peak

        min_cap = _find_min_feasible_cap_for_period(
            ctx, p_start, p_end, p_base_peak, 0.0
        )

        # Build candidate cap grid for this billing period
        cap_candidates: list[float] = [min_cap, p_base_peak]
        if imp_lim is not None and min_cap < imp_lim < p_base_peak:
            cap_candidates.append(imp_lim)
        if upper_cap > min_cap + _tol(upper_cap):
            # Sample 7 intermediate caps between min_cap and upper_cap
            for k in range(1, 8):
                frac = k / 8.0
                cap_candidates.append(min_cap + frac * (upper_cap - min_cap))

        # Deduplicate and sort ascending
        cap_candidates.sort()
        unique_caps: list[float] = []
        for c in cap_candidates:
            if not unique_caps or c - unique_caps[-1] > _tol(max(1.0, p_base_peak)):
                unique_caps.append(c)

        # Evaluate caps on this billing period
        p_ctx = (
            ctx
            if (p_start == 0 and p_end == ctx.n)
            else _build_period_context(ctx, p_start, p_end)
        )
        p_base = (
            baseline
            if (p_start == 0 and p_end == ctx.n)
            else _simulate_schedule(
                p_ctx,
                [0.0] * p_ctx.n,
                [0.0] * p_ctx.n,
                [0.0] * p_ctx.n,
            )
        )
        p_best = p_base
        p_best_cap = upper_cap
        has_free_regen = any(w > _EPS for w in p_ctx.base_regen_waste)
        search_order = "ARegenB" if has_free_regen else "AB"

        for c in unique_caps:
            c_arr = [c] * p_ctx.n
            cand = _solve_inner(p_ctx, c_arr, order=search_order)
            if _is_better_candidate(p_ctx, cand, p_best, p_base):
                p_best = cand
                p_best_cap = c

        # Also check greedy-feasibility schedule at min_cap (for tight feeder overloads)
        if imp_lim is not None and p_base_peak > imp_lim + _tol(imp_lim):
            target_c = max(min_cap, imp_lim)
            _ok, gr, gg, gd, _e_end = _greedy_cap_schedule_slice(
                ctx, p_start, p_end, target_c, ctx.e_init_kwh, ctx.enforce_terminal_soc
            )
            g_cand = _simulate_schedule(p_ctx, gr, gg, gd)
            if _is_better_candidate(p_ctx, g_cand, p_best, p_base):
                p_best = g_cand
                p_best_cap = target_c
            greedy_r[p_start:p_end] = gr
            greedy_g[p_start:p_end] = gg
            greedy_d[p_start:p_end] = gd

        # Refine around p_best_cap with 3-point local zoom
        if len(unique_caps) >= 3 and ctx.demand_charge_eur_per_kw > 0.0:
            idx = min(
                range(len(unique_caps)), key=lambda i: abs(unique_caps[i] - p_best_cap)
            )
            lo_z = unique_caps[max(0, idx - 1)]
            hi_z = unique_caps[min(len(unique_caps) - 1, idx + 1)]
            if hi_z - lo_z > _tol(max(1.0, p_base_peak)):
                for frac in (0.25, 0.5, 0.75):
                    zc = lo_z + frac * (hi_z - lo_z)
                    cand = _solve_inner(p_ctx, [zc] * p_ctx.n, order=search_order)
                    if _is_better_candidate(p_ctx, cand, p_best, p_base):
                        p_best = cand
                        p_best_cap = zc

        # Also try complementary orders at p_best_cap
        for order in ("AB", "BA", "ARegenB"):
            if order == search_order:
                continue
            cand = _solve_inner(p_ctx, [p_best_cap] * p_ctx.n, order=order)
            if _is_better_candidate(p_ctx, cand, p_best, p_base):
                p_best = cand

        for t in range(p_start, p_end):
            chosen_caps[t] = p_best_cap
        stitched_r[p_start:p_end] = p_best.regen_to_ess_kw
        stitched_g[p_start:p_end] = p_best.ess_charge_from_grid_kw
        stitched_d[p_start:p_end] = p_best.ess_discharge_kw

    # Evaluate stitched per-period solution and full-horizon cross-period solutions
    stitched_res = _simulate_schedule(ctx, stitched_r, stitched_g, stitched_d)
    if _is_better_candidate(ctx, stitched_res, best, baseline):
        best = stitched_res

    for order in ("AB", "BA", "ARegenB"):
        cand = _solve_inner(ctx, chosen_caps, order=order)
        if _is_better_candidate(ctx, cand, best, baseline):
            best = cand

    # Also test no-peak-shaving arbitrage capped at baseline billing-period peaks
    base_caps = [math.inf] * ctx.n
    for p_start, p_end in ctx.billing_periods:
        p_pk = max(ctx.base_imp[p_start:p_end], default=0.0)
        cap_here = (
            p_pk
            if ctx.demand_charge_eur_per_kw > 0.0
            else (imp_lim if imp_lim is not None else math.inf)
        )
        if imp_lim is not None:
            cap_here = min(cap_here, imp_lim) if p_pk <= imp_lim else p_pk
        for t in range(p_start, p_end):
            base_caps[t] = cap_here
    for order in ("AB", "BA", "ARegenB"):
        cand = _solve_inner(ctx, base_caps, order=order)
        if _is_better_candidate(ctx, cand, best, baseline):
            best = cand

    if imp_lim is not None and baseline.max_import_limit_exceedance_kw > _tol(imp_lim):
        g_res = _simulate_schedule(ctx, greedy_r, greedy_g, greedy_d)
        if _is_better_candidate(ctx, g_res, best, baseline):
            best = g_res

    return best


# ---------------------------------------------------------------------------
# Context builder & validation
# ---------------------------------------------------------------------------


def _validate_and_build_context(params: Mapping[str, Any]) -> _RailContext:
    if not isinstance(params, Mapping):
        raise ValueError(f"'params' must be a mapping, got {type(params).__name__}")

    if "traction_demand_kw" not in params:
        raise ValueError("Missing required parameter 'traction_demand_kw'")
    if "regen_braking_kw" not in params:
        raise ValueError("Missing required parameter 'regen_braking_kw'")

    traction_demand_kw = _require_sequence_float(
        params["traction_demand_kw"], "traction_demand_kw", min_val=0.0
    )
    n = len(traction_demand_kw)
    regen_braking_kw = _require_sequence_float(
        params["regen_braking_kw"], "regen_braking_kw", expected_len=n, min_val=0.0
    )

    import_price = _require_scalar_or_series(params, "import_price_eur_per_kwh", n)
    export_price = _require_scalar_or_series(
        params, "export_price_eur_per_kwh", n, default=0.0
    )
    pv_kw = _require_scalar_or_series(params, "pv_kw", n, default=0.0, min_val=0.0)
    receptivity_fraction = _require_scalar_or_series(
        params,
        "receptivity_fraction",
        n,
        default=_DEFAULT_RECEPTIVITY_FRACTION,
        min_val=0.0,
        max_val=1.0,
    )
    emission_factor = _require_scalar_or_series(
        params,
        "emission_factor_kg_per_kwh",
        n,
        default=_DEFAULT_EMISSION_FACTOR_KG_PER_KWH,
        min_val=0.0,
    )

    dt = _optional_finite_float(
        params, "step_hours", _DEFAULT_STEP_HOURS, strictly_positive=True
    )
    nominal_voltage_v = _optional_finite_float(
        params, "nominal_voltage_v", _DEFAULT_NOMINAL_VOLTAGE_V, strictly_positive=True
    )
    eta_rectifier = _optional_finite_float(
        params,
        "eta_rectifier",
        _DEFAULT_ETA_RECTIFIER,
        strictly_positive=True,
        max_val=1.0,
    )
    reversible_substation = _require_bool(params, "reversible_substation", False)
    eta_inverter = _optional_finite_float(
        params,
        "eta_inverter",
        _DEFAULT_ETA_INVERTER,
        strictly_positive=True,
        max_val=1.0,
    )
    substation_import_limit_kw = _optional_limit_float(
        params, "substation_import_limit_kw"
    )
    grid_export_limit_kw = _optional_limit_float(params, "grid_export_limit_kw")

    capacity_kwh = _optional_finite_float(params, "capacity_kwh", 0.0, min_val=0.0)
    p_charge_max_kw = _optional_finite_float(
        params, "p_charge_max_kw", 0.0, min_val=0.0
    )
    p_discharge_max_kw = _optional_finite_float(
        params, "p_discharge_max_kw", 0.0, min_val=0.0
    )
    eta_charge = _optional_finite_float(
        params, "eta_charge", _DEFAULT_ETA_CHARGE, strictly_positive=True, max_val=1.0
    )
    eta_discharge = _optional_finite_float(
        params,
        "eta_discharge",
        _DEFAULT_ETA_DISCHARGE,
        strictly_positive=True,
        max_val=1.0,
    )
    soc_min = _optional_finite_float(
        params, "soc_min", _DEFAULT_SOC_MIN, min_val=0.0, max_val=1.0
    )
    soc_max = _optional_finite_float(
        params, "soc_max", _DEFAULT_SOC_MAX, min_val=0.0, max_val=1.0
    )
    if soc_min > soc_max:
        raise ValueError(f"'soc_min' ({soc_min}) must be <= 'soc_max' ({soc_max})")
    soc_init = _optional_finite_float(
        params, "soc_init", _DEFAULT_SOC_INIT, min_val=0.0, max_val=1.0
    )
    if soc_init < soc_min or soc_init > soc_max:
        raise ValueError(
            f"'soc_init' ({soc_init}) must lie within ['soc_min', 'soc_max'] = [{soc_min}, {soc_max}]"
        )
    standby_loss_kw = _optional_finite_float(
        params, "standby_loss_kw", 0.0, min_val=0.0
    )
    enforce_terminal_soc = _require_bool(params, "enforce_terminal_soc", True)

    demand_charge_eur_per_kw = _optional_finite_float(
        params, "demand_charge_eur_per_kw", 0.0, min_val=0.0
    )
    billing_period_steps = _optional_positive_int(params, "billing_period_steps")
    if billing_period_steps is None or billing_period_steps >= n:
        billing_periods = [(0, n)]
    else:
        billing_periods = [
            (start, min(start + billing_period_steps, n))
            for start in range(0, n, billing_period_steps)
        ]

    # EN 50163 train-to-train natural receptivity & baseline AC settlement
    regen_t2t_kw = [0.0] * n
    net_dc_load_kw = [0.0] * n
    surplus_regen_kw = [0.0] * n
    base_rect_ac = [0.0] * n
    base_imp = [0.0] * n
    base_exp = [0.0] * n
    base_pv_curt = [0.0] * n
    base_regen_grid = [0.0] * n
    base_regen_waste = [0.0] * n
    base_inv_to_load = [0.0] * n
    base_inv_to_exp = [0.0] * n

    for t in range(n):
        d = traction_demand_kw[t]
        r = regen_braking_kw[t]
        t2t = receptivity_fraction[t] * (d if d <= r else r)
        net_load = d - t2t
        surplus = r - t2t
        rect_ac = net_load / eta_rectifier

        (
            r_grid,
            r_waste,
            pv_c,
            g_imp,
            g_exp,
            inv_load,
            inv_exp,
        ) = _settle_ac_bus(
            rect_ac_in=rect_ac,
            pv=pv_kw[t],
            surplus_rem=surplus,
            c_imp=import_price[t],
            c_exp=export_price[t],
            reversible=reversible_substation,
            eta_inv=eta_inverter,
            import_limit=substation_import_limit_kw,
            export_limit=grid_export_limit_kw,
        )

        regen_t2t_kw[t] = t2t
        net_dc_load_kw[t] = net_load
        surplus_regen_kw[t] = surplus
        base_rect_ac[t] = rect_ac
        base_imp[t] = g_imp
        base_exp[t] = g_exp
        base_pv_curt[t] = pv_c
        base_regen_grid[t] = r_grid
        base_regen_waste[t] = r_waste
        base_inv_to_load[t] = inv_load
        base_inv_to_exp[t] = inv_exp

    return _RailContext(
        n=n,
        dt=dt,
        nominal_voltage_v=nominal_voltage_v,
        traction_demand_kw=traction_demand_kw,
        regen_braking_kw=regen_braking_kw,
        receptivity_fraction=receptivity_fraction,
        regen_t2t_kw=regen_t2t_kw,
        net_dc_load_kw=net_dc_load_kw,
        surplus_regen_kw=surplus_regen_kw,
        import_price=import_price,
        export_price=export_price,
        pv_kw=pv_kw,
        emission_factor=emission_factor,
        eta_rectifier=eta_rectifier,
        reversible_substation=reversible_substation,
        eta_inverter=eta_inverter,
        substation_import_limit_kw=substation_import_limit_kw,
        grid_export_limit_kw=grid_export_limit_kw,
        capacity_kwh=capacity_kwh,
        p_charge_max_kw=p_charge_max_kw,
        p_discharge_max_kw=p_discharge_max_kw,
        eta_charge=eta_charge,
        eta_discharge=eta_discharge,
        soc_min=soc_min,
        soc_max=soc_max,
        soc_init=soc_init,
        e_min_kwh=capacity_kwh * soc_min,
        e_max_kwh=capacity_kwh * soc_max,
        e_init_kwh=capacity_kwh * soc_init,
        standby_loss_kw=standby_loss_kw,
        enforce_terminal_soc=enforce_terminal_soc,
        demand_charge_eur_per_kw=demand_charge_eur_per_kw,
        billing_periods=billing_periods,
        base_rect_ac=base_rect_ac,
        base_imp=base_imp,
        base_exp=base_exp,
        base_pv_curt=base_pv_curt,
        base_regen_grid=base_regen_grid,
        base_regen_waste=base_regen_waste,
        base_inv_to_load=base_inv_to_load,
        base_inv_to_exp=base_inv_to_exp,
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def calculate_rail_regenerative_ess(params: Mapping[str, Any]) -> dict[str, Any]:
    """Simulate EN 50163 rail/metro regenerative braking, wayside ESS, and substation peak shaving.

    Args:
        params: Input configuration mapping with keys:
            - traction_demand_kw (Sequence[float]): DC catenary traction load per step (kW, >= 0).
            - regen_braking_kw (Sequence[float]): Train regenerative braking power per step (kW, >= 0).
            - import_price_eur_per_kwh (float | Sequence[float]): Grid import price (EUR/kWh, may be < 0).
            - export_price_eur_per_kwh (float | Sequence[float], optional): Grid export price (EUR/kWh).
            - pv_kw (float | Sequence[float], optional): Station/depot AC PV generation (kW, >= 0).
            - receptivity_fraction (float | Sequence[float], optional): Train-to-train natural
              receptivity fraction in [0, 1] (default 0.5).
            - step_hours (float, optional): Timestep duration in hours (default 1.0, > 0).
            - nominal_voltage_v (float, optional): EN 50163 nominal voltage in V (default 1500.0).
            - eta_rectifier (float, optional): Rectifier efficiency in (0, 1] (default 0.96).
            - reversible_substation (bool, optional): Enable reversible AC inverter (default False).
            - eta_inverter (float, optional): Reversible inverter efficiency in (0, 1] (default 0.95).
            - substation_import_limit_kw (float | None, optional): AC grid import limit (kW, >= 0).
            - grid_export_limit_kw (float | None, optional): AC grid export limit (kW, >= 0).
            - capacity_kwh (float, optional): Wayside ESS energy capacity (kWh, >= 0).
            - p_charge_max_kw (float, optional): Wayside ESS max DC charge power (kW, >= 0).
            - p_discharge_max_kw (float, optional): Wayside ESS max DC discharge power (kW, >= 0).
            - eta_charge (float, optional): ESS charging efficiency in (0, 1] (default 0.95).
            - eta_discharge (float, optional): ESS discharging efficiency in (0, 1] (default 0.95).
            - soc_min (float, optional): Minimum SoC fraction in [0, 1] (default 0.1).
            - soc_max (float, optional): Maximum SoC fraction in [0, 1] (default 0.9).
            - soc_init (float, optional): Initial SoC fraction in [soc_min, soc_max] (default 0.5).
            - standby_loss_kw (float, optional): Continuous ESS standby loss (kW, >= 0).
            - enforce_terminal_soc (bool, optional): Enforce final SoC >= initial SoC (default True).
            - demand_charge_eur_per_kw (float, optional): Peak demand charge (EUR/kW, >= 0).
            - billing_period_steps (int | None, optional): Steps per demand-charge billing period.
            - emission_factor_kg_per_kwh (float | Sequence[float], optional): Grid CO2 factor (kgCO2/kWh).

    Returns:
        Dictionary containing `timeseries`, `baseline_no_ess`, `kpis`, and `conservation`.
    """
    ctx = _validate_and_build_context(params)
    zeros = [0.0] * ctx.n

    baseline = _simulate_schedule(ctx, zeros, zeros, zeros)
    result = _optimize_dispatch(ctx, baseline)

    dt = ctx.dt
    total_traction_kwh = math.fsum(ctx.traction_demand_kw) * dt
    total_regen_kwh = math.fsum(ctx.regen_braking_kw) * dt
    regen_t2t_kwh = math.fsum(ctx.regen_t2t_kw) * dt
    pv_gen_kwh = math.fsum(ctx.pv_kw) * dt

    if total_regen_kwh > 0.0:
        base_recovery_pct = (
            (regen_t2t_kwh + baseline.regen_to_grid_kwh) / total_regen_kwh * 100.0
        )
        ess_recovery_pct = (
            (regen_t2t_kwh + result.regen_to_ess_kwh + result.regen_to_grid_kwh)
            / total_regen_kwh
            * 100.0
        )
    else:
        base_recovery_pct = 0.0
        ess_recovery_pct = 0.0

    waste_avoided_kwh = (
        baseline.regen_rheostatic_waste_kwh - result.regen_rheostatic_waste_kwh
    )
    peak_shaved_kw = baseline.peak_grid_import_kw - result.peak_grid_import_kw
    energy_savings_eur = baseline.energy_cost_eur - result.energy_cost_eur
    demand_savings_eur = baseline.demand_charge_cost_eur - result.demand_charge_cost_eur
    total_savings_eur = baseline.total_cost_eur - result.total_cost_eur
    co2_avoided_kg = baseline.co2_emissions_kg - result.co2_emissions_kg

    usable_cap_kwh = ctx.e_max_kwh - ctx.e_min_kwh
    efc = (
        0.5
        * (result.ess_charge_total_kwh + result.ess_discharge_total_kwh)
        / usable_cap_kwh
        if usable_cap_kwh > 0.0
        else 0.0
    )

    soc_min_obs = min(result.ess_soc_trajectory)
    soc_max_obs = max(result.ess_soc_trajectory)

    return {
        "horizon_steps": ctx.n,
        "step_hours": ctx.dt,
        "nominal_voltage_v": ctx.nominal_voltage_v,
        "reversible_substation": ctx.reversible_substation,
        "enforce_terminal_soc": ctx.enforce_terminal_soc,
        "timeseries": {
            "traction_demand_kw": list(ctx.traction_demand_kw),
            "regen_braking_kw": list(ctx.regen_braking_kw),
            "regen_train_to_train_kw": list(ctx.regen_t2t_kw),
            "net_dc_load_kw": list(ctx.net_dc_load_kw),
            "surplus_regen_kw": list(ctx.surplus_regen_kw),
            "regen_to_ess_kw": result.regen_to_ess_kw,
            "regen_to_grid_kw": result.regen_to_grid_kw,
            "regen_rheostatic_waste_kw": result.regen_rheostatic_waste_kw,
            "ess_charge_from_grid_kw": result.ess_charge_from_grid_kw,
            "ess_charge_total_kw": result.ess_charge_total_kw,
            "ess_discharge_kw": result.ess_discharge_kw,
            "ess_standby_loss_kw": result.ess_standby_loss_kw,
            "ess_soc": result.ess_soc,
            "ess_soc_trajectory": result.ess_soc_trajectory,
            "ess_energy_kwh": result.ess_energy_kwh,
            "rectifier_dc_out_kw": result.rectifier_dc_out_kw,
            "rectifier_ac_in_kw": result.rectifier_ac_in_kw,
            "pv_kw": list(ctx.pv_kw),
            "pv_curtailed_kw": result.pv_curtailed_kw,
            "grid_import_kw": result.grid_import_kw,
            "grid_export_kw": result.grid_export_kw,
        },
        "baseline_no_ess": {
            "energy_cost_eur": baseline.energy_cost_eur,
            "demand_charge_cost_eur": baseline.demand_charge_cost_eur,
            "total_cost_eur": baseline.total_cost_eur,
            "peak_grid_import_kw": baseline.peak_grid_import_kw,
            "grid_import_kwh": baseline.grid_import_kwh,
            "grid_export_kwh": baseline.grid_export_kwh,
            "regen_train_to_train_kwh": regen_t2t_kwh,
            "regen_to_grid_kwh": baseline.regen_to_grid_kwh,
            "regen_rheostatic_waste_kwh": baseline.regen_rheostatic_waste_kwh,
            "braking_recovery_ratio_pct": base_recovery_pct,
            "pv_curtailed_kwh": baseline.pv_curtailed_kwh,
            "co2_emissions_kg": baseline.co2_emissions_kg,
            "import_limit_exceedance_kwh": baseline.import_limit_exceedance_kwh,
            "max_import_limit_exceedance_kw": baseline.max_import_limit_exceedance_kw,
        },
        "kpis": {
            "total_traction_demand_kwh": total_traction_kwh,
            "total_regen_braking_kwh": total_regen_kwh,
            "regen_train_to_train_kwh": regen_t2t_kwh,
            "regen_to_ess_kwh": result.regen_to_ess_kwh,
            "regen_to_grid_kwh": result.regen_to_grid_kwh,
            "regen_rheostatic_waste_kwh": result.regen_rheostatic_waste_kwh,
            "braking_recovery_ratio_pct": ess_recovery_pct,
            "baseline_braking_recovery_ratio_pct": base_recovery_pct,
            "rheostatic_waste_avoided_kwh": waste_avoided_kwh,
            "rheostatic_waste_avoided_mwh": waste_avoided_kwh / 1000.0,
            "grid_import_kwh": result.grid_import_kwh,
            "grid_export_kwh": result.grid_export_kwh,
            "pv_generation_kwh": pv_gen_kwh,
            "pv_curtailed_kwh": result.pv_curtailed_kwh,
            "peak_grid_import_kw": result.peak_grid_import_kw,
            "baseline_peak_grid_import_kw": baseline.peak_grid_import_kw,
            "substation_peak_shaved_kw": peak_shaved_kw,
            "import_limit_exceedance_kwh": result.import_limit_exceedance_kwh,
            "baseline_import_limit_exceedance_kwh": baseline.import_limit_exceedance_kwh,
            "max_import_limit_exceedance_kw": result.max_import_limit_exceedance_kw,
            "baseline_max_import_limit_exceedance_kw": baseline.max_import_limit_exceedance_kw,
            "ess_charge_total_kwh": result.ess_charge_total_kwh,
            "ess_charge_from_regen_kwh": result.regen_to_ess_kwh,
            "ess_charge_from_grid_kwh": result.ess_charge_from_grid_kwh,
            "ess_discharge_total_kwh": result.ess_discharge_total_kwh,
            "ess_standby_loss_kwh": result.ess_standby_loss_kwh,
            "ess_soc_init": ctx.soc_init,
            "ess_soc_final": result.ess_soc_trajectory[-1],
            "ess_soc_min_observed": soc_min_obs,
            "ess_soc_max_observed": soc_max_obs,
            "ess_equivalent_full_cycles": efc,
            "energy_cost_eur": result.energy_cost_eur,
            "demand_charge_cost_eur": result.demand_charge_cost_eur,
            "total_cost_eur": result.total_cost_eur,
            "baseline_energy_cost_eur": baseline.energy_cost_eur,
            "baseline_demand_charge_cost_eur": baseline.demand_charge_cost_eur,
            "baseline_total_cost_eur": baseline.total_cost_eur,
            "energy_cost_savings_eur": energy_savings_eur,
            "demand_charge_savings_eur": demand_savings_eur,
            "total_cost_savings_eur": total_savings_eur,
            "co2_emissions_kg": result.co2_emissions_kg,
            "baseline_co2_emissions_kg": baseline.co2_emissions_kg,
            "co2_avoided_kg": co2_avoided_kg,
        },
        "conservation": {
            "max_braking_balance_error_kw": result.max_braking_balance_error_kw,
            "max_dc_bus_balance_error_kw": result.max_dc_bus_balance_error_kw,
            "max_ac_bus_balance_error_kw": result.max_ac_bus_balance_error_kw,
            "ess_soc_balance_error_kwh": result.ess_soc_balance_error_kwh,
            "max_charge_discharge_overlap_kw": result.max_charge_discharge_overlap_kw,
            "max_grid_import_export_overlap_kw": result.max_grid_import_export_overlap_kw,
            "max_soc_bound_violation": result.max_soc_bound_violation,
        },
    }
