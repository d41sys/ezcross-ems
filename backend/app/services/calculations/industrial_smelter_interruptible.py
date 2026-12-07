"""Industrial EAF and Aluminum Smelter Potline Thermal-Balance Interruptible Reserve Engine.

Pure stdlib-only calculation module (dict-in / dict-out, zero I/O or DB access)
modeling:

1. Primary aluminum Hall-Heroult smelter potline lumped electro-thermal ODE
   (Joule heating I^2 R_pot, Faraday electrochemical alumina reduction enthalpy,
   and sidewall/ledge UA(T_bath - T_amb) heat loss) with exact exponential
   integration, cryolite freeze-out floor / superheat ceiling limits, closed-form
   safe trip/shed duration, post-event thermal recovery, and ENTSO-E FCR/aFRR/mFRR
   symmetric and asymmetric modulation headroom.
2. Exact O(T log T) two-heap convex piecewise-linear Bellman DP (Slope Trick with
   periodic renormalization and exact gamma == 0 handling) co-optimizing potline
   power modulation, non-double-counted FCR + upward/downward mFRR reserve capacity,
   negative-price load absorption, and production opportunity cost against a
   backward-feasible constant-power baseline.
3. Exact discrete Electric Arc Furnace (EAF) batch heat-cycle and interruptible-load
   schedule optimizer (exact dynamic programming with parametric peak-cap sweep)
   honoring tonnage targets, tap-to-tap turnaround windows, transformer caps,
   discrete meltdown power modes, and interruptible-load curtailment events.
4. Combined industrial portfolio KPI aggregator with exact math.fsum economics
   reconciliation.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# Physical constants for Hall-Heroult primary aluminum electrolysis:
# 2 Al2O3 + 3 C -> 4 Al + 3 CO2 (z = 3 electrons per Al atom)
ALUMINUM_MOLAR_MASS_G_PER_MOL: float = 26.9815385
FARADAY_CONSTANT_C_PER_MOL: float = 96485.33212
ELECTRONS_PER_AL: float = 3.0
# Electrochemical mass rate per ampere-second: M_Al / (z * F) in kg / (A * s)
AL_FARADAY_KG_PER_A_S: float = (ALUMINUM_MOLAR_MASS_G_PER_MOL * 1e-3) / (
    ELECTRONS_PER_AL * FARADAY_CONSTANT_C_PER_MOL
)
# Metric tonnes of Al per (kA * h) per pot at 100% current efficiency
AL_FARADAY_T_PER_KA_H: float = AL_FARADAY_KG_PER_A_S * 3600.0
# Default thermoneutral alumina reduction enthalpy at ~960 C (~6.34 MWh / t Al)
DEFAULT_REACTION_ENTHALPY_MWH_PER_T_AL: float = 6.34

# Numerical tolerances
_FEAS_TOL: float = 1e-9
_WIDTH_TOL: float = 1e-13
_SLOPE_TOL: float = 1e-13
_RENORM_LOW: float = 1e-50
_RENORM_HIGH: float = 1e50
_MIN_LIVE_WIDTH: float = 1e-250
_MAX_LIVE_SLOPE: float = 1e250
_ZERO_GAMMA_EXP_THRESHOLD: float = 700.0


# ---------------------------------------------------------------------------
# Strict Validation Helpers (Zero Caller Mutation, Reject NaN/Inf/bool)
# ---------------------------------------------------------------------------


def _require_mapping(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping")
    return value


def _require_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number")
    fval = float(value)
    if not math.isfinite(fval):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if min_value is not None:
        if strict_min and not (fval > min_value):
            raise ValueError(f"{name} must be > {min_value}, got {fval}")
        if not strict_min and fval < min_value:
            raise ValueError(f"{name} must be >= {min_value}, got {fval}")
    if max_value is not None:
        if strict_max and not (fval < max_value):
            raise ValueError(f"{name} must be < {max_value}, got {fval}")
        if not strict_max and fval > max_value:
            raise ValueError(f"{name} must be <= {max_value}, got {fval}")
    return fval


def _require_int(
    value: Any,
    name: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    if min_value is not None and value < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {value}")
    if max_value is not None and value > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {value}")
    return value


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool")
    return value


def _require_float_sequence(
    value: Any,
    name: str,
    *,
    expected_len: int | None = None,
    min_len: int = 1,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> tuple[float, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence of finite numbers")
    length = len(value)
    if expected_len is not None and length != expected_len:
        raise ValueError(f"{name} must have length {expected_len}, got {length}")
    if length < min_len:
        raise ValueError(f"{name} must have at least {min_len} element(s)")
    out: list[float] = []
    for idx, item in enumerate(value):
        out.append(
            _require_finite_float(
                item,
                f"{name}[{idx}]",
                min_value=min_value,
                max_value=max_value,
                strict_min=strict_min,
                strict_max=strict_max,
            )
        )
    return tuple(out)


def _expand_scalar_or_series(
    value: Any,
    name: str,
    length: int,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> tuple[float, ...]:
    if isinstance(value, (str, bytes, bytearray)):
        raise ValueError(f"{name} must be a finite number or sequence")
    if isinstance(value, Sequence):
        return _require_float_sequence(
            value,
            name,
            expected_len=length,
            min_value=min_value,
            max_value=max_value,
            strict_min=strict_min,
            strict_max=strict_max,
        )
    scalar = _require_finite_float(
        value,
        name,
        min_value=min_value,
        max_value=max_value,
        strict_min=strict_min,
        strict_max=strict_max,
    )
    return (scalar,) * length


def _require_bool_sequence(
    value: Any,
    name: str,
    expected_len: int,
) -> tuple[bool, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence of booleans")
    if len(value) != expected_len:
        raise ValueError(f"{name} must have length {expected_len}, got {len(value)}")
    return tuple(_require_bool(item, f"{name}[{i}]") for i, item in enumerate(value))


# ---------------------------------------------------------------------------
# Subsystem 1: Aluminum Smelter Potline Electro-Thermal Physics
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _PotlineParams:
    n_pots: int
    pot_resistance_ohm: float
    back_emf_v: float
    rectifier_efficiency: float
    current_efficiency: float
    reaction_enthalpy_mwh_per_t_al: float
    thermal_capacitance_mwh_per_c: float
    heat_loss_ua_mw_per_c: float
    t_freeze_c: float
    t_max_c: float
    p_min_mw: float
    p_nom_mw: float
    p_max_mw: float
    ramp_rate_mw_per_min: float

    @property
    def reaction_voltage_eff_v(self) -> float:
        """Effective endothermic reaction voltage E_rxn_eff (V) such that
        Q_rxn (MW) = n_pots * E_rxn_eff * I_A * 1e-6.
        """
        # AL_FARADAY_KG_PER_A_S [kg/(A*s)] * 1e-3 [t/kg] * 3600 [s/h]
        #   * enthalpy [MWh/t] -> MWh / (A * h) = MW / A; * 1e6 -> V.
        return (
            self.current_efficiency
            * AL_FARADAY_KG_PER_A_S
            * 3.6
            * self.reaction_enthalpy_mwh_per_t_al
            * 1e6
        )

    def current_a_from_power_ac_mw(self, power_ac_mw: float) -> float:
        """Exact inversion of P_ac = n_pots * (E_emf * I + R * I^2) * 1e-6 / eta_rect."""
        if power_ac_mw <= 0.0:
            return 0.0
        p_dc_per_pot_w = (power_ac_mw * self.rectifier_efficiency * 1e6) / self.n_pots
        r = self.pot_resistance_ohm
        e = self.back_emf_v
        disc = e * e + 4.0 * r * p_dc_per_pot_w
        return (-e + math.sqrt(disc)) / (2.0 * r)

    def power_ac_mw_from_current_a(self, current_a: float) -> float:
        if current_a <= 0.0:
            return 0.0
        p_dc_mw = (
            self.n_pots
            * (
                self.back_emf_v * current_a
                + self.pot_resistance_ohm * current_a * current_a
            )
            * 1e-6
        )
        return p_dc_mw / self.rectifier_efficiency

    def cell_voltage_v(self, current_a: float) -> float:
        if current_a <= 0.0:
            return 0.0
        return self.back_emf_v + self.pot_resistance_ohm * current_a

    def joule_heat_mw(self, current_a: float) -> float:
        return self.n_pots * self.pot_resistance_ohm * current_a * current_a * 1e-6

    def aluminum_rate_t_per_h(self, current_a: float) -> float:
        current_ka = current_a * 1e-3
        return (
            self.n_pots * self.current_efficiency * AL_FARADAY_T_PER_KA_H * current_ka
        )

    def reaction_enthalpy_mw(self, current_a: float) -> float:
        return (
            self.aluminum_rate_t_per_h(current_a) * self.reaction_enthalpy_mwh_per_t_al
        )

    def net_thermal_input_mw_from_current_a(self, current_a: float) -> float:
        """Net electric heat entering bath: P_dc - Q_rxn = n_pots*(R*I^2 + (E_emf - E_rxn)*I)*1e-6."""
        if current_a <= 0.0:
            return 0.0
        a_coeff = self.n_pots * self.pot_resistance_ohm * 1e-6
        b_coeff = self.n_pots * (self.back_emf_v - self.reaction_voltage_eff_v) * 1e-6
        return (a_coeff * current_a + b_coeff) * current_a

    def net_thermal_input_mw_from_power_ac(self, power_ac_mw: float) -> float:
        return self.net_thermal_input_mw_from_current_a(
            self.current_a_from_power_ac_mw(power_ac_mw)
        )

    def linearized_thermal_model(
        self,
        *,
        gain_override: float | None = None,
        intercept_override: float | None = None,
    ) -> tuple[float, float, float]:
        """Return (beta_mw_th_per_mw_ac, q0_mw_th, nominal_current_ka) tangent at p_nom."""
        i_nom_a = self.current_a_from_power_ac_mw(self.p_nom_mw)
        if gain_override is not None:
            beta = gain_override
        else:
            denom = 2.0 * self.pot_resistance_ohm * i_nom_a + self.back_emf_v
            numer = denom - self.reaction_voltage_eff_v
            if denom <= 0.0 or numer <= 0.0:
                raise ValueError(
                    "Potline nominal operating point yields non-positive thermal gain dQ_net/dP_ac"
                )
            beta = self.rectifier_efficiency * (numer / denom)
        if intercept_override is not None:
            q0 = intercept_override
        else:
            q0 = (
                self.net_thermal_input_mw_from_current_a(i_nom_a) - beta * self.p_nom_mw
            )
        return beta, q0, i_nom_a * 1e-3


def _parse_potline_params(raw: Mapping[str, Any]) -> _PotlineParams:
    n_pots = _require_int(raw.get("n_pots", 200), "n_pots", min_value=1)
    pot_resistance_ohm = _require_finite_float(
        raw.get("pot_resistance_ohm", 7.5e-6),
        "pot_resistance_ohm",
        min_value=0.0,
        strict_min=True,
    )
    back_emf_v = _require_finite_float(
        raw.get("back_emf_v", 1.75), "back_emf_v", min_value=0.0
    )
    rectifier_efficiency = _require_finite_float(
        raw.get("rectifier_efficiency", 0.975),
        "rectifier_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    current_efficiency = _require_finite_float(
        raw.get("current_efficiency", 0.94),
        "current_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    reaction_enthalpy = _require_finite_float(
        raw.get(
            "reaction_enthalpy_mwh_per_t_al", DEFAULT_REACTION_ENTHALPY_MWH_PER_T_AL
        ),
        "reaction_enthalpy_mwh_per_t_al",
        min_value=0.0,
    )
    c_th = _require_finite_float(
        raw.get("thermal_capacitance_mwh_per_c", 14.0),
        "thermal_capacitance_mwh_per_c",
        min_value=0.0,
        strict_min=True,
    )
    ua = _require_finite_float(
        raw.get("heat_loss_ua_mw_per_c", 0.156),
        "heat_loss_ua_mw_per_c",
        min_value=0.0,
    )
    t_freeze = _require_finite_float(raw.get("t_freeze_c", 940.0), "t_freeze_c")
    t_max = _require_finite_float(raw.get("t_max_c", 980.0), "t_max_c")
    if t_freeze >= t_max:
        raise ValueError(f"t_freeze_c ({t_freeze}) must be < t_max_c ({t_max})")

    p_nom = _require_finite_float(
        raw.get("nominal_power_mw", 285.0),
        "nominal_power_mw",
        min_value=0.0,
        strict_min=True,
    )
    p_min = _require_finite_float(
        raw.get("min_power_mw", 0.75 * p_nom), "min_power_mw", min_value=0.0
    )
    p_max = _require_finite_float(
        raw.get("max_power_mw", 1.15 * p_nom), "max_power_mw", min_value=0.0
    )
    if p_min > p_nom or p_nom > p_max:
        raise ValueError(
            f"Require 0 <= min_power_mw ({p_min}) <= nominal_power_mw ({p_nom}) "
            f"<= max_power_mw ({p_max})"
        )
    ramp_rate = _require_finite_float(
        raw.get("ramp_rate_mw_per_min", 120.0),
        "ramp_rate_mw_per_min",
        min_value=0.0,
    )
    return _PotlineParams(
        n_pots=n_pots,
        pot_resistance_ohm=pot_resistance_ohm,
        back_emf_v=back_emf_v,
        rectifier_efficiency=rectifier_efficiency,
        current_efficiency=current_efficiency,
        reaction_enthalpy_mwh_per_t_al=reaction_enthalpy,
        thermal_capacitance_mwh_per_c=c_th,
        heat_loss_ua_mw_per_c=ua,
        t_freeze_c=t_freeze,
        t_max_c=t_max,
        p_min_mw=p_min,
        p_nom_mw=p_nom,
        p_max_mw=p_max,
        ramp_rate_mw_per_min=ramp_rate,
    )


def _thermal_step_coefficients(
    c_th_mwh_per_c: float,
    ua_mw_per_c: float,
    dt_hours: float,
) -> tuple[float, float, float]:
    """Exact exponential ODE step coefficients (gamma, phi, heat_coeff).

    For C_th * dT/dt = Q_net - UA * (T - T_amb) over constant step dt_hours:
      T_{t+1} = T_amb + gamma * (T_t - T_amb) + heat_coeff * Q_net
              = gamma * T_t + phi * T_amb + heat_coeff * Q_net
    Handles UA == 0 (adiabatic) and large UA*dt/C_th (exact gamma == 0) cleanly.
    """
    if ua_mw_per_c == 0.0:
        return 1.0, 0.0, dt_hours / c_th_mwh_per_c
    x = (ua_mw_per_c * dt_hours) / c_th_mwh_per_c
    if x >= _ZERO_GAMMA_EXP_THRESHOLD:
        return 0.0, 1.0, 1.0 / ua_mw_per_c
    phi = -math.expm1(-x)
    gamma = math.exp(-x)
    heat_coeff = phi / ua_mw_per_c
    return gamma, phi, heat_coeff


def _invert_net_heat_to_power_ac(
    params: _PotlineParams,
    q_target_mw: float,
) -> float | None:
    """Solve Q_net_elec(I) = q_target_mw on the increasing branch I >= I_vertex,
    returning corresponding AC power (MW), or None if q_target_mw < min Q_net_elec.
    """
    a_coeff = params.n_pots * params.pot_resistance_ohm * 1e-6
    b_coeff = params.n_pots * (params.back_emf_v - params.reaction_voltage_eff_v) * 1e-6
    disc = b_coeff * b_coeff + 4.0 * a_coeff * q_target_mw
    if disc < 0.0:
        return None
    i_root = (-b_coeff + math.sqrt(disc)) / (2.0 * a_coeff)
    if i_root <= 0.0:
        return 0.0
    return params.power_ac_mw_from_current_a(i_root)


def simulate_potline_thermal_balance(inputs: Mapping[str, Any]) -> dict[str, Any]:
    """Simulate Hall-Heroult aluminum smelter potline lumped thermal ODE.

    Parameters in ``inputs``:
        potline: optional nested mapping of potline parameters (or top-level keys).
        initial_bath_temp_c: initial cryolite bath temperature (C).
        power_ac_mw: sequence of AC potline power setpoints (MW) (mutually exclusive
            with ``line_current_ka``).
        line_current_ka: optional sequence of potline DC currents (kA).
        ambient_temp_c: scalar or sequence of ambient temperatures (C), default 25.0.
        dt_hours: scalar or sequence of step durations (h), default 1.0.
    """
    root = _require_mapping(inputs, "inputs")
    if "potline" in root:
        potline_raw = _require_mapping(root["potline"], "potline")
    else:
        potline_raw = {
            k: v
            for k, v in root.items()
            if k not in ("min_power_mw", "max_power_mw", "nominal_power_mw")
            or not isinstance(v, Sequence)
            or isinstance(v, (str, bytes, bytearray))
        }
    params = _parse_potline_params(potline_raw)

    has_power = "power_ac_mw" in root
    has_current = "line_current_ka" in root
    if has_power == has_current:
        raise ValueError("Specify exactly one of 'power_ac_mw' or 'line_current_ka'")

    if has_power:
        power_series = _require_float_sequence(
            root["power_ac_mw"], "power_ac_mw", min_value=0.0
        )
        n_steps = len(power_series)
        current_a_series = tuple(
            params.current_a_from_power_ac_mw(p) for p in power_series
        )
    else:
        current_ka_series = _require_float_sequence(
            root["line_current_ka"], "line_current_ka", min_value=0.0
        )
        n_steps = len(current_ka_series)
        current_a_series = tuple(ik * 1e3 for ik in current_ka_series)
        power_series = tuple(
            params.power_ac_mw_from_current_a(ia) for ia in current_a_series
        )

    t_init = _require_finite_float(
        root.get("initial_bath_temp_c", 960.0), "initial_bath_temp_c"
    )
    t_amb_series = _expand_scalar_or_series(
        root.get("ambient_temp_c", 25.0), "ambient_temp_c", n_steps
    )
    dt_series = _expand_scalar_or_series(
        root.get("dt_hours", 1.0),
        "dt_hours",
        n_steps,
        min_value=0.0,
        strict_min=True,
    )

    bath_temps: list[float] = [t_init]
    current_ka_out: list[float] = []
    cell_v_out: list[float] = []
    p_dc_out: list[float] = []
    q_joule_out: list[float] = []
    q_rxn_out: list[float] = []
    q_net_out: list[float] = []
    q_loss_out: list[float] = []
    al_rate_out: list[float] = []
    energy_terms: list[float] = []
    al_mass_terms: list[float] = []

    t_curr = t_init
    for idx in range(n_steps):
        ia = current_a_series[idx]
        p_ac = power_series[idx]
        dt = dt_series[idx]
        t_amb = t_amb_series[idx]

        p_dc = p_ac * params.rectifier_efficiency
        v_cell = params.cell_voltage_v(ia)
        q_joule = params.joule_heat_mw(ia)
        al_rate = params.aluminum_rate_t_per_h(ia)
        q_rxn = al_rate * params.reaction_enthalpy_mwh_per_t_al
        q_net = params.net_thermal_input_mw_from_current_a(ia)

        gamma, _, heat_coeff = _thermal_step_coefficients(
            params.thermal_capacitance_mwh_per_c,
            params.heat_loss_ua_mw_per_c,
            dt,
        )
        t_next = t_amb + gamma * (t_curr - t_amb) + heat_coeff * q_net
        # Exact step-average heat loss via energy conservation:
        # C_th * (T_next - T_curr) / dt = Q_net - Q_loss_avg
        q_loss_avg = (
            q_net - params.thermal_capacitance_mwh_per_c * (t_next - t_curr) / dt
        )

        bath_temps.append(t_next)
        current_ka_out.append(ia * 1e-3)
        cell_v_out.append(v_cell)
        p_dc_out.append(p_dc)
        q_joule_out.append(q_joule)
        q_rxn_out.append(q_rxn)
        q_net_out.append(q_net)
        q_loss_out.append(q_loss_avg)
        al_rate_out.append(al_rate)
        energy_terms.append(p_ac * dt)
        al_mass_terms.append(al_rate * dt)
        t_curr = t_next

    total_energy_mwh = math.fsum(energy_terms)
    total_al_tonnes = math.fsum(al_mass_terms)
    specific_energy = (
        total_energy_mwh / total_al_tonnes if total_al_tonnes > 0.0 else None
    )

    min_temp = min(bath_temps)
    max_temp = max(bath_temps)
    q_nom = params.net_thermal_input_mw_from_power_ac(params.p_nom_mw)
    if params.heat_loss_ua_mw_per_c > 0.0:
        eq_temp: float | None = t_amb_series[0] + q_nom / params.heat_loss_ua_mw_per_c
        tau_h: float | None = (
            params.thermal_capacitance_mwh_per_c / params.heat_loss_ua_mw_per_c
        )
    else:
        eq_temp = None
        tau_h = None

    return {
        "bath_temp_c": bath_temps,
        "line_current_ka": current_ka_out,
        "cell_voltage_v": cell_v_out,
        "power_ac_mw": list(power_series),
        "power_dc_mw": p_dc_out,
        "joule_heat_mw": q_joule_out,
        "reaction_enthalpy_mw": q_rxn_out,
        "net_thermal_input_mw": q_net_out,
        "heat_loss_mw": q_loss_out,
        "aluminum_production_t_per_h": al_rate_out,
        "total_energy_mwh": total_energy_mwh,
        "total_aluminum_tonnes": total_al_tonnes,
        "specific_energy_mwh_per_t_al": specific_energy,
        "min_bath_temp_c": min_temp,
        "max_bath_temp_c": max_temp,
        "freeze_out_safety_margin_c": min_temp - params.t_freeze_c,
        "superheat_safety_margin_c": params.t_max_c - max_temp,
        "freeze_out_violated": min_temp < params.t_freeze_c - _FEAS_TOL,
        "superheat_violated": max_temp > params.t_max_c + _FEAS_TOL,
        "equilibrium_temp_c": eq_temp,
        "thermal_time_constant_hours": tau_h,
    }


def _compute_single_reserve_product_headroom(
    params: _PotlineParams,
    *,
    operating_power_mw: float,
    bath_temp_c: float,
    ambient_temp_c: float,
    t_min_c: float,
    t_max_c: float,
    delivery_duration_hours: float,
    full_activation_time_seconds: float,
    min_bid_mw: float,
) -> dict[str, Any]:
    gamma, _, heat_coeff = _thermal_step_coefficients(
        params.thermal_capacitance_mwh_per_c,
        params.heat_loss_ua_mw_per_c,
        delivery_duration_hours,
    )
    free_response_temp = ambient_temp_c + gamma * (bath_temp_c - ambient_temp_c)
    q_min_req = (t_min_c - free_response_temp) / heat_coeff
    q_max_req = (t_max_c - free_response_temp) / heat_coeff

    q_op = params.net_thermal_input_mw_from_power_ac(operating_power_mw)
    q_at_pmin = params.net_thermal_input_mw_from_power_ac(params.p_min_mw)
    q_at_pmax = params.net_thermal_input_mw_from_power_ac(params.p_max_mw)

    # Check exact minimum of Q_net(I) over [I_min, I_op] for upward curtailment safety
    i_min = params.current_a_from_power_ac_mw(params.p_min_mw)
    i_op = params.current_a_from_power_ac_mw(operating_power_mw)
    a_coeff = params.n_pots * params.pot_resistance_ohm * 1e-6
    b_coeff = params.n_pots * (params.back_emf_v - params.reaction_voltage_eff_v) * 1e-6
    i_vertex = max(0.0, -b_coeff / (2.0 * a_coeff))
    q_lowest_on_interval = min(q_at_pmin, q_op)
    if i_min <= i_vertex <= i_op:
        q_lowest_on_interval = min(
            q_lowest_on_interval,
            params.net_thermal_input_mw_from_current_a(i_vertex),
        )

    if q_op < q_min_req - _FEAS_TOL:
        # Even at operating power, bath drops below t_min_c over delivery window
        p_safe_min = operating_power_mw
        upward_thermal = 0.0
    elif q_lowest_on_interval >= q_min_req:
        p_safe_min = params.p_min_mw
        upward_thermal = max(0.0, operating_power_mw - p_safe_min)
    else:
        p_root = _invert_net_heat_to_power_ac(params, q_min_req)
        if p_root is None:
            p_safe_min = params.p_min_mw
        else:
            p_safe_min = min(operating_power_mw, max(params.p_min_mw, p_root))
        upward_thermal = max(0.0, operating_power_mw - p_safe_min)

    if q_op > q_max_req + _FEAS_TOL:
        p_safe_max = operating_power_mw
        downward_thermal = 0.0
    elif q_at_pmax <= q_max_req:
        p_safe_max = params.p_max_mw
        downward_thermal = max(0.0, p_safe_max - operating_power_mw)
    else:
        p_root_hi = _invert_net_heat_to_power_ac(params, q_max_req)
        if p_root_hi is None:
            p_safe_max = operating_power_mw
        else:
            p_safe_max = max(operating_power_mw, min(params.p_max_mw, p_root_hi))
        downward_thermal = max(0.0, p_safe_max - operating_power_mw)

    ramp_cap_mw = params.ramp_rate_mw_per_min * (full_activation_time_seconds / 60.0)
    upward_mw = min(upward_thermal, ramp_cap_mw)
    downward_mw = min(downward_thermal, ramp_cap_mw)
    symmetric_mw = min(upward_mw, downward_mw)

    return {
        "delivery_duration_hours": delivery_duration_hours,
        "full_activation_time_seconds": full_activation_time_seconds,
        "thermal_safe_min_power_mw": p_safe_min,
        "thermal_safe_max_power_mw": p_safe_max,
        "ramp_limited_mw": ramp_cap_mw,
        "upward_mw": upward_mw,
        "downward_mw": downward_mw,
        "symmetric_mw": symmetric_mw,
        "eligible_upward": upward_mw >= min_bid_mw,
        "eligible_downward": downward_mw >= min_bid_mw,
        "eligible_symmetric": symmetric_mw >= min_bid_mw,
    }


def evaluate_potline_reserve_headroom_and_freezeout(
    inputs: Mapping[str, Any],
) -> dict[str, Any]:
    """Evaluate exact potline freeze-out duration, recovery, and ENTSO-E reserve headroom.

    Computes:
    - Closed-form maximum safe potline trip/shed duration before hitting t_freeze_c.
    - Closed-form post-event thermal recovery duration and AC electrical energy.
    - Exact ENTSO-E FCR, aFRR, and mFRR upward, downward, and symmetric MW headroom.
    """
    root = _require_mapping(inputs, "inputs")
    if "potline" in root:
        potline_raw = _require_mapping(root["potline"], "potline")
    else:
        potline_raw = {
            k: v
            for k, v in root.items()
            if k not in ("min_power_mw", "max_power_mw", "nominal_power_mw")
            or not isinstance(v, Sequence)
            or isinstance(v, (str, bytes, bytearray))
        }
    params = _parse_potline_params(potline_raw)

    bath_temp_c = _require_finite_float(root.get("bath_temp_c", 960.0), "bath_temp_c")
    ambient_temp_c = _require_finite_float(
        root.get("ambient_temp_c", 25.0), "ambient_temp_c"
    )
    operating_power_mw = _require_finite_float(
        root.get("operating_power_mw", params.p_nom_mw),
        "operating_power_mw",
        min_value=params.p_min_mw,
        max_value=params.p_max_mw,
    )
    t_min_c = _require_finite_float(
        root.get("t_min_c", params.t_freeze_c),
        "t_min_c",
        min_value=params.t_freeze_c,
        max_value=params.t_max_c,
    )
    t_max_c = _require_finite_float(
        root.get("t_max_c", params.t_max_c),
        "t_max_c",
        min_value=t_min_c,
        max_value=params.t_max_c,
    )
    shed_power_mw = _require_finite_float(
        root.get("shed_power_mw", 0.0), "shed_power_mw", min_value=0.0
    )
    post_event_temp_c = _require_finite_float(
        root.get("post_event_temp_c", max(params.t_freeze_c, bath_temp_c - 10.0)),
        "post_event_temp_c",
    )
    recovery_target_temp_c = _require_finite_float(
        root.get("recovery_target_temp_c", bath_temp_c), "recovery_target_temp_c"
    )
    recovery_power_mw = _require_finite_float(
        root.get("recovery_power_mw", params.p_max_mw),
        "recovery_power_mw",
        min_value=0.0,
    )
    min_bid_mw = _require_finite_float(
        root.get("min_bid_mw", 1.0), "min_bid_mw", min_value=0.0
    )

    # 1. Exact closed-form freeze-out duration under shed_power_mw
    q_shed = params.net_thermal_input_mw_from_power_ac(shed_power_mw)
    ua = params.heat_loss_ua_mw_per_c
    c_th = params.thermal_capacitance_mwh_per_c

    if bath_temp_c <= params.t_freeze_c:
        freeze_reachable = True
        max_safe_hours: float | None = 0.0
        eq_shed_temp: float | None = ambient_temp_c + q_shed / ua if ua > 0.0 else None
    elif ua == 0.0:
        eq_shed_temp = None
        if q_shed >= 0.0:
            freeze_reachable = False
            max_safe_hours = None
        else:
            freeze_reachable = True
            max_safe_hours = c_th * (params.t_freeze_c - bath_temp_c) / q_shed
    else:
        eq_shed_temp = ambient_temp_c + q_shed / ua
        if eq_shed_temp >= params.t_freeze_c:
            freeze_reachable = False
            max_safe_hours = None
        else:
            freeze_reachable = True
            ratio = (bath_temp_c - eq_shed_temp) / (params.t_freeze_c - eq_shed_temp)
            max_safe_hours = (c_th / ua) * math.log(ratio)

    # 2. Exact closed-form post-event thermal recovery
    q_rec = params.net_thermal_input_mw_from_power_ac(recovery_power_mw)
    if post_event_temp_c >= recovery_target_temp_c:
        rec_feasible = True
        rec_hours: float | None = 0.0
        rec_energy_mwh: float | None = 0.0
        inc_rec_energy_mwh: float | None = 0.0
        thermal_restored_mwh_th = 0.0
    elif ua == 0.0:
        if q_rec <= 0.0:
            rec_feasible = False
            rec_hours = None
            rec_energy_mwh = None
            inc_rec_energy_mwh = None
            thermal_restored_mwh_th = c_th * (
                recovery_target_temp_c - post_event_temp_c
            )
        else:
            rec_feasible = True
            rec_hours = c_th * (recovery_target_temp_c - post_event_temp_c) / q_rec
            rec_energy_mwh = recovery_power_mw * rec_hours
            inc_rec_energy_mwh = (recovery_power_mw - params.p_nom_mw) * rec_hours
            thermal_restored_mwh_th = c_th * (
                recovery_target_temp_c - post_event_temp_c
            )
    else:
        eq_rec_temp = ambient_temp_c + q_rec / ua
        thermal_restored_mwh_th = c_th * (recovery_target_temp_c - post_event_temp_c)
        if eq_rec_temp <= recovery_target_temp_c:
            rec_feasible = False
            rec_hours = None
            rec_energy_mwh = None
            inc_rec_energy_mwh = None
        else:
            rec_feasible = True
            ratio_rec = (eq_rec_temp - post_event_temp_c) / (
                eq_rec_temp - recovery_target_temp_c
            )
            rec_hours = (c_th / ua) * math.log(ratio_rec)
            rec_energy_mwh = recovery_power_mw * rec_hours
            inc_rec_energy_mwh = (recovery_power_mw - params.p_nom_mw) * rec_hours

    # 3. ENTSO-E FCR, aFRR, mFRR reserve products
    default_products: dict[str, tuple[float, float]] = {
        "fcr": (0.25, 30.0),  # 15-min LER delivery, 30s FAT
        "afrr": (0.25, 300.0),  # 15-min delivery, 5-min FAT
        "mfrr": (0.50, 750.0),  # 30-min delivery, 12.5-min FAT
    }
    products_in = root.get("reserve_products")
    products_spec: dict[str, tuple[float, float]] = {}
    if products_in is not None:
        prod_map = _require_mapping(products_in, "reserve_products")
        for prod_name, cfg_raw in prod_map.items():
            if not isinstance(prod_name, str) or not prod_name:
                raise ValueError("reserve_products keys must be non-empty strings")
            cfg = _require_mapping(cfg_raw, f"reserve_products[{prod_name!r}]")
            del_h = _require_finite_float(
                cfg["delivery_duration_hours"],
                f"reserve_products[{prod_name!r}].delivery_duration_hours",
                min_value=0.0,
                strict_min=True,
            )
            fat_s = _require_finite_float(
                cfg["full_activation_time_seconds"],
                f"reserve_products[{prod_name!r}].full_activation_time_seconds",
                min_value=0.0,
            )
            products_spec[prod_name] = (del_h, fat_s)
    else:
        products_spec = dict(default_products)

    reserve_headroom: dict[str, dict[str, Any]] = {}
    for prod_name, (del_h, fat_s) in products_spec.items():
        reserve_headroom[prod_name] = _compute_single_reserve_product_headroom(
            params,
            operating_power_mw=operating_power_mw,
            bath_temp_c=bath_temp_c,
            ambient_temp_c=ambient_temp_c,
            t_min_c=t_min_c,
            t_max_c=t_max_c,
            delivery_duration_hours=del_h,
            full_activation_time_seconds=fat_s,
            min_bid_mw=min_bid_mw,
        )

    return {
        "freeze_out": {
            "shed_power_mw": shed_power_mw,
            "equilibrium_shed_temp_c": eq_shed_temp,
            "freeze_out_reachable": freeze_reachable,
            "max_safe_trip_duration_hours": max_safe_hours,
            "max_safe_trip_duration_minutes": (
                max_safe_hours * 60.0 if max_safe_hours is not None else None
            ),
            "initial_freeze_margin_c": bath_temp_c - params.t_freeze_c,
        },
        "thermal_recovery": {
            "post_event_temp_c": post_event_temp_c,
            "recovery_target_temp_c": recovery_target_temp_c,
            "recovery_power_mw": recovery_power_mw,
            "recovery_feasible": rec_feasible,
            "recovery_duration_hours": rec_hours,
            "recovery_duration_minutes": (
                rec_hours * 60.0 if rec_hours is not None else None
            ),
            "recovery_energy_mwh": rec_energy_mwh,
            "incremental_recovery_energy_mwh": inc_rec_energy_mwh,
            "thermal_energy_restored_mwh_th": thermal_restored_mwh_th,
        },
        "reserve_headroom": reserve_headroom,
    }


# ---------------------------------------------------------------------------
# Subsystem 2A: Exact O(T log T) Two-Heap Slope Trick Virtual-Battery DP
# ---------------------------------------------------------------------------


def _solve_step_reserve_allocation(
    power_mw: float,
    p_min_mw: float,
    p_max_mw: float,
    lam_fcr: float,
    lam_up: float,
    lam_down: float,
    cap_fcr: float,
    cap_up: float,
    cap_down: float,
) -> tuple[float, float, float, float]:
    """Exact optimal (r_fcr, r_up, r_down, revenue_eur) at fixed operating power.

    Enforces non-double-counted headroom:
      r_fcr + r_up <= power_mw - p_min_mw
      r_fcr + r_down <= p_max_mw - power_mw
      0 <= r_fcr <= cap_fcr, 0 <= r_up <= cap_up, 0 <= r_down <= cap_down
    Here lam_* are already scaled by dt_hours (EUR / MW for the step).
    """
    u = max(0.0, power_mw - p_min_mw)
    w = max(0.0, p_max_mw - power_mw)
    f_max = min(u, w, cap_fcr)

    candidates = (
        0.0,
        f_max,
        min(f_max, max(0.0, u - cap_up)),
        min(f_max, max(0.0, w - cap_down)),
    )
    best_rev = -1.0
    best_alloc = (0.0, 0.0, 0.0, 0.0)
    for f_val in candidates:
        r_up = min(max(0.0, u - f_val), cap_up)
        r_down = min(max(0.0, w - f_val), cap_down)
        rev = math.fsum((lam_fcr * f_val, lam_up * r_up, lam_down * r_down))
        if rev > best_rev:
            best_rev = rev
            best_alloc = (f_val, r_up, r_down, rev)
    return best_alloc


def _build_step_pwl_segments(
    *,
    p_min: float,
    p_nom: float,
    p_max: float,
    dt_hours: float,
    price_eur_per_mwh: float,
    curt_cost_eur_per_mwh: float,
    boost_cost_eur_per_mwh: float,
    fcr_price_eur_per_mw_h: float,
    mfrr_up_price_eur_per_mw_h: float,
    mfrr_down_price_eur_per_mw_h: float,
    cap_fcr_mw: float,
    cap_up_mw: float,
    cap_down_mw: float,
) -> tuple[float, tuple[tuple[float, float], ...]]:
    """Build exact convex PWL representation of step cost c_t(P) on [p_min, p_max].

    Returns ``(cost_at_p_min, segments)`` where ``segments`` is a tuple of
    ``(slope_eur_per_mw, width_mw)`` in non-decreasing slope order summing to
    ``p_max - p_min``.

    Uses exact strong LP duality on the 3-variable non-double-counted reserve
    allocation LP: -R*(P) = max_{k in 8 dual vertices} (m_k * P + b_k).
    """
    lam_fcr = fcr_price_eur_per_mw_h * dt_hours
    lam_up = mfrr_up_price_eur_per_mw_h * dt_hours
    lam_down = mfrr_down_price_eur_per_mw_h * dt_hours

    _, _, _, rev_at_min = _solve_step_reserve_allocation(
        p_min,
        p_min,
        p_max,
        lam_fcr,
        lam_up,
        lam_down,
        cap_fcr_mw,
        cap_up_mw,
        cap_down_mw,
    )
    cost_at_min = math.fsum(
        (
            price_eur_per_mwh * dt_hours * p_min,
            curt_cost_eur_per_mwh * dt_hours * max(0.0, p_nom - p_min),
            boost_cost_eur_per_mwh * dt_hours * max(0.0, p_min - p_nom),
            -rev_at_min,
        )
    )
    if p_max - p_min <= _WIDTH_TOL:
        return cost_at_min, ()

    # Enumerate all extreme vertices (alpha, beta) >= 0 of the dual of the
    # 3-variable reserve allocation LP.
    dual_vertices: list[tuple[float, float]] = [
        (0.0, 0.0),
        (lam_up, 0.0),
        (0.0, lam_down),
        (lam_up, lam_down),
        (lam_fcr, 0.0),
        (0.0, lam_fcr),
    ]
    if lam_fcr >= lam_up:
        dual_vertices.append((lam_up, lam_fcr - lam_up))
    if lam_fcr >= lam_down:
        dual_vertices.append((lam_fcr - lam_down, lam_down))

    # Each dual vertex defines affine lower-bound line m * P + b for -R*(P).
    lines: list[tuple[float, float]] = []
    for alpha, beta in dual_vertices:
        slope = beta - alpha
        intercept = math.fsum(
            (
                alpha * p_min,
                -beta * p_max,
                -cap_fcr_mw * max(0.0, lam_fcr - alpha - beta),
                -cap_up_mw * max(0.0, lam_up - alpha),
                -cap_down_mw * max(0.0, lam_down - beta),
            )
        )
        lines.append((slope, intercept))

    # Deduplicate parallel lines keeping maximum intercept; sort by slope ascending.
    lines.sort(key=lambda item: (item[0], item[1]))
    dedup_lines: list[tuple[float, float]] = []
    for m_val, b_val in lines:
        if dedup_lines and abs(m_val - dedup_lines[-1][0]) <= _SLOPE_TOL:
            if b_val > dedup_lines[-1][1]:
                dedup_lines[-1] = (m_val, b_val)
        else:
            dedup_lines.append((m_val, b_val))

    # Upper envelope of sorted-slope lines: stack of (x_start, m, b)
    hull: list[tuple[float, float, float]] = []
    for m_val, b_val in dedup_lines:
        while hull:
            x_prev, m_prev, b_prev = hull[-1]
            x_inter = (b_prev - b_val) / (m_val - m_prev)
            if x_inter <= x_prev + _WIDTH_TOL:
                hull.pop()
            else:
                hull.append((x_inter, m_val, b_val))
                break
        else:
            hull.append((-math.inf, m_val, b_val))

    # Clip upper envelope to [p_min, p_max] and split at p_nom if interior.
    base_energy_slope = price_eur_per_mwh * dt_hours
    curt_slope = -curt_cost_eur_per_mwh * dt_hours
    boost_slope = boost_cost_eur_per_mwh * dt_hours

    raw_segments: list[tuple[float, float]] = []
    n_hull = len(hull)
    for idx in range(n_hull):
        x_lo = max(p_min, hull[idx][0])
        x_hi = min(p_max, hull[idx + 1][0] if idx + 1 < n_hull else math.inf)
        if x_hi - x_lo <= 1e-15:
            continue
        res_slope = hull[idx][1]
        if x_lo < p_nom < x_hi:
            w_left = p_nom - x_lo
            w_right = x_hi - p_nom
            if w_left > 1e-15:
                raw_segments.append(
                    (math.fsum((base_energy_slope, curt_slope, res_slope)), w_left)
                )
            if w_right > 1e-15:
                raw_segments.append(
                    (math.fsum((base_energy_slope, boost_slope, res_slope)), w_right)
                )
        elif x_hi <= p_nom:
            raw_segments.append(
                (math.fsum((base_energy_slope, curt_slope, res_slope)), x_hi - x_lo)
            )
        else:
            raw_segments.append(
                (math.fsum((base_energy_slope, boost_slope, res_slope)), x_hi - x_lo)
            )

    # Merge adjacent identical-slope segments and ensure exact total width = p_max - p_min
    merged: list[tuple[float, float]] = []
    for s_val, w_val in raw_segments:
        if merged and abs(s_val - merged[-1][0]) <= _SLOPE_TOL:
            merged[-1] = (merged[-1][0], merged[-1][1] + w_val)
        else:
            merged.append((s_val, w_val))

    total_w = math.fsum(w for _, w in merged)
    target_w = p_max - p_min
    if merged and abs(total_w - target_w) > 0.0:
        last_s, last_w = merged[-1]
        adjusted = max(0.0, last_w + (target_w - total_w))
        merged[-1] = (last_s, adjusted)

    return cost_at_min, tuple(merged)


@dataclass(slots=True)
class _SlopeSegment:
    seg_id: int
    step: int
    orig_slope_eur_per_mw: float
    raw_slope: float
    rem_raw_width: float
    rem_mw: float
    mw_per_raw: float
    used_mw: float
    active: bool


def _solve_potline_slope_trick_dp(
    *,
    t_init: float,
    gamma_series: tuple[float, ...],
    shifted_drift_series: tuple[float, ...],
    kappa_series: tuple[float, ...],
    p_min_series: tuple[float, ...],
    p_max_series: tuple[float, ...],
    t_min_series: tuple[float, ...],
    t_max_series: tuple[float, ...],
    step_pwl: list[tuple[float, tuple[tuple[float, float], ...]]],
) -> tuple[list[float], float, int, int]:
    """Exact O(T log T) two-heap Slope Trick DP with renormalization & gamma == 0.

    Returns ``(optimal_powers_mw, optimal_objective_eur, renorm_count, zero_gamma_steps)``.
    """
    n_steps = len(gamma_series)
    all_segments: list[_SlopeSegment] = []
    step_seg_ids: list[list[int]] = [[] for _ in range(n_steps)]

    # Min-heap: (raw_slope, seg_id); Max-heap: (-raw_slope, -seg_id).
    # Consistent strict total order (raw_slope, seg_id) preserves feasibility under ties.
    min_heap: list[tuple[float, int]] = []
    max_heap: list[tuple[float, int]] = []
    live_ids: list[int] = []

    # Shift state coordinate to dT = T - t_init so magnitudes stay O(10 C)
    # instead of O(1000 C), improving float64 precision by ~64x.
    dom_l = 0.0
    dom_r = 0.0
    val_l_terms: list[float] = []
    scale_w = 1.0
    scale_s = 1.0
    renorm_count = 0
    zero_gamma_steps = 0

    def _renormalize() -> None:
        nonlocal \
            scale_w, \
            scale_s, \
            renorm_count, \
            min_heap, \
            max_heap, \
            live_ids, \
            dom_l, \
            dom_r
        if scale_w == 1.0 and scale_s == 1.0:
            return
        new_live: list[int] = []
        new_min: list[tuple[float, int]] = []
        new_max: list[tuple[float, int]] = []
        live_widths: list[float] = []
        for sid in live_ids:
            seg = all_segments[sid]
            if not seg.active or seg.rem_raw_width <= 0.0 or seg.rem_mw <= 0.0:
                seg.active = False
                continue
            new_slope = seg.raw_slope * scale_s
            new_width = seg.rem_raw_width * scale_w
            retired = (
                new_width <= _MIN_LIVE_WIDTH
                or not math.isfinite(new_slope)
                or abs(new_slope) >= _MAX_LIVE_SLOPE
                or not math.isfinite(seg.rem_mw / new_width)
            )
            if retired:
                # Thermal influence on all future steps has vanished below float64
                # precision (or slope magnitude is extreme): resolve now using the
                # scale-invariant physical marginal cost.
                if seg.orig_slope_eur_per_mw < 0.0:
                    val_l_terms.append(seg.orig_slope_eur_per_mw * seg.rem_mw)
                    seg.used_mw += seg.rem_mw
                    dom_l += new_width
                seg.rem_mw = 0.0
                seg.rem_raw_width = 0.0
                seg.active = False
                continue
            seg.raw_slope = new_slope
            seg.rem_raw_width = new_width
            seg.mw_per_raw = seg.rem_mw / new_width
            new_live.append(sid)
            new_min.append((new_slope, sid))
            new_max.append((-new_slope, -sid))
            live_widths.append(new_width)
        heapq.heapify(new_min)
        heapq.heapify(new_max)
        live_ids = new_live
        min_heap = new_min
        max_heap = new_max
        scale_w = 1.0
        scale_s = 1.0
        dom_r = dom_l + math.fsum(live_widths)
        renorm_count += 1

    def _pop_left(need_actual_w: float) -> None:
        if need_actual_w <= 0.0:
            return
        need_raw = need_actual_w / scale_w
        while need_raw > 0.0 and min_heap:
            _, sid = min_heap[0]
            seg = all_segments[sid]
            if not seg.active or seg.rem_raw_width <= 0.0:
                heapq.heappop(min_heap)
                continue
            if seg.rem_raw_width <= need_raw:
                heapq.heappop(min_heap)
                take_raw = seg.rem_raw_width
                val_l_terms.append(seg.orig_slope_eur_per_mw * seg.rem_mw)
                seg.used_mw += seg.rem_mw
                seg.rem_mw = 0.0
                seg.rem_raw_width = 0.0
                seg.active = False
                need_raw -= take_raw
            else:
                take_mw = min(seg.rem_mw, need_raw * seg.mw_per_raw)
                val_l_terms.append(seg.orig_slope_eur_per_mw * take_mw)
                seg.used_mw += take_mw
                seg.rem_mw -= take_mw
                seg.rem_raw_width -= need_raw
                need_raw = 0.0

    def _pop_right(need_actual_w: float) -> None:
        if need_actual_w <= 0.0:
            return
        need_raw = need_actual_w / scale_w
        while need_raw > 0.0 and max_heap:
            _, neg_sid = max_heap[0]
            sid = -neg_sid
            seg = all_segments[sid]
            if not seg.active or seg.rem_raw_width <= 0.0:
                heapq.heappop(max_heap)
                continue
            if seg.rem_raw_width <= need_raw:
                heapq.heappop(max_heap)
                take_raw = seg.rem_raw_width
                seg.rem_mw = 0.0
                seg.rem_raw_width = 0.0
                seg.active = False
                need_raw -= take_raw
            else:
                take_mw = min(seg.rem_mw, need_raw * seg.mw_per_raw)
                seg.rem_mw -= take_mw
                seg.rem_raw_width -= need_raw
                need_raw = 0.0

    def _commit_negative_slopes_and_clear() -> float:
        """Resolve all surviving segments at the unconstrained minimizer of V."""
        nonlocal min_heap, max_heap, live_ids
        while min_heap:
            _, sid = heapq.heappop(min_heap)
            seg = all_segments[sid]
            if not seg.active or seg.rem_raw_width <= 0.0:
                continue
            if seg.orig_slope_eur_per_mw < 0.0:
                val_l_terms.append(seg.orig_slope_eur_per_mw * seg.rem_mw)
                seg.used_mw += seg.rem_mw
            seg.rem_mw = 0.0
            seg.rem_raw_width = 0.0
            seg.active = False
        min_heap = []
        max_heap = []
        live_ids = []
        return math.fsum(val_l_terms)

    for t in range(n_steps):
        gamma = gamma_series[t]
        drift = shifted_drift_series[t]
        kappa = kappa_series[t]
        p_min = p_min_series[t]
        p_max = p_max_series[t]
        t_min_next = t_min_series[t] - t_init
        t_max_next = t_max_series[t] - t_init
        cost_at_min, pwl_segs = step_pwl[t]

        if gamma == 0.0:
            zero_gamma_steps += 1
            _commit_negative_slopes_and_clear()
            dom_l = drift + kappa * p_min
            dom_r = drift + kappa * p_max
            scale_w = 1.0
            scale_s = 1.0
        else:
            # Renormalize prior segments before scaling if scale_w * gamma or
            # scale_s / gamma would drift outside safe float64 dynamic range.
            if (
                scale_w < _RENORM_LOW
                or scale_w > _RENORM_HIGH
                or scale_s < _RENORM_LOW
                or scale_s > _RENORM_HIGH
                or scale_w * gamma < _RENORM_LOW
                or scale_s / gamma > _RENORM_HIGH
            ):
                _renormalize()
            # Scale prior state domain ONLY before adding step t's control width,
            # so any post-scale _renormalize() preserves dom_r == dom_l + sum(prior widths).
            dom_l = gamma * dom_l + drift
            dom_r = gamma * dom_r + drift
            scale_w *= gamma
            scale_s /= gamma
            if (
                scale_w < _RENORM_LOW
                or scale_w > _RENORM_HIGH
                or scale_s < _RENORM_LOW
                or scale_s > _RENORM_HIGH
            ):
                _renormalize()
            dom_l += kappa * p_min
            dom_r += kappa * p_max

        val_l_terms.append(cost_at_min)

        # Infimal convolution: insert step t segments into both heaps
        for slope_eur_per_mw, width_mw in pwl_segs:
            if width_mw <= 0.0:
                continue
            actual_slope_t = slope_eur_per_mw / kappa
            actual_width_t = kappa * width_mw
            raw_slope = actual_slope_t / scale_s
            raw_width = actual_width_t / scale_w
            sid = len(all_segments)
            if (
                raw_width <= _MIN_LIVE_WIDTH
                or not math.isfinite(raw_slope)
                or abs(raw_slope) >= _MAX_LIVE_SLOPE
                or not math.isfinite(width_mw / raw_width)
            ):
                used_now = width_mw if slope_eur_per_mw < 0.0 else 0.0
                if slope_eur_per_mw < 0.0:
                    val_l_terms.append(slope_eur_per_mw * width_mw)
                    dom_l += actual_width_t
                else:
                    dom_r -= actual_width_t
                seg = _SlopeSegment(
                    seg_id=sid,
                    step=t,
                    orig_slope_eur_per_mw=slope_eur_per_mw,
                    raw_slope=0.0,
                    rem_raw_width=0.0,
                    rem_mw=0.0,
                    mw_per_raw=0.0,
                    used_mw=used_now,
                    active=False,
                )
                all_segments.append(seg)
                step_seg_ids[t].append(sid)
                continue
            seg = _SlopeSegment(
                seg_id=sid,
                step=t,
                orig_slope_eur_per_mw=slope_eur_per_mw,
                raw_slope=raw_slope,
                rem_raw_width=raw_width,
                rem_mw=width_mw,
                mw_per_raw=width_mw / raw_width,
                used_mw=0.0,
                active=True,
            )
            all_segments.append(seg)
            step_seg_ids[t].append(sid)
            live_ids.append(sid)
            heapq.heappush(min_heap, (raw_slope, sid))
            heapq.heappush(max_heap, (-raw_slope, -sid))

        # Check feasibility against [t_min_next, t_max_next]
        if t_min_next > dom_r + _FEAS_TOL or t_max_next < dom_l - _FEAS_TOL:
            raise ValueError(
                f"Infeasible potline thermal trajectory at step {t}: "
                f"reachable [{dom_l + t_init:.6f}, {dom_r + t_init:.6f}] C does not intersect "
                f"[{t_min_next + t_init:.6f}, {t_max_next + t_init:.6f}] C"
            )

        if dom_l < t_min_next:
            clamp_l = min(t_min_next, dom_r)
            _pop_left(clamp_l - dom_l)
            dom_l = t_min_next
            if dom_r < dom_l:
                dom_r = dom_l

        if dom_r > t_max_next:
            clamp_r = max(t_max_next, dom_l)
            _pop_right(dom_r - clamp_r)
            dom_r = t_max_next
            if dom_l > dom_r:
                dom_l = dom_r

    optimal_obj = _commit_negative_slopes_and_clear()

    optimal_powers: list[float] = []
    for t in range(n_steps):
        inc = math.fsum(all_segments[sid].used_mw for sid in step_seg_ids[t])
        p_opt = min(p_max_series[t], max(p_min_series[t], p_min_series[t] + inc))
        optimal_powers.append(p_opt)

    return optimal_powers, optimal_obj, renorm_count, zero_gamma_steps


def _compute_backward_thermal_envelope(
    *,
    t_init: float,
    gamma_series: tuple[float, ...],
    shifted_drift_series: tuple[float, ...],
    kappa_series: tuple[float, ...],
    p_min_series: tuple[float, ...],
    p_max_series: tuple[float, ...],
    t_min_series: tuple[float, ...],
    t_max_series: tuple[float, ...],
) -> tuple[list[float], list[float]]:
    """Compute exact shifted backward-feasible thermal envelope [B_min[t], B_max[t]]
    in coordinates ``dT = T - t_init`` for ``t = 0..T``.

    Uses a contractive forward reachable envelope first for exact feasibility
    checking without ``(1/gamma)^k`` rounding blowup, then intersects the backward
    pre-image with ``[F_min[t], F_max[t]]`` in step-``t+1`` temperature space
    before any division by ``gamma``.
    """
    n_steps = len(gamma_series)

    # 1. Contractive forward reachable envelope [f_min[t], f_max[t]] (in dT = T - t_init)
    f_min = [0.0] * (n_steps + 1)
    f_max = [0.0] * (n_steps + 1)
    for t in range(n_steps):
        gamma = gamma_series[t]
        sdrift = shifted_drift_series[t]
        kappa = kappa_series[t]
        p_min = p_min_series[t]
        p_max = p_max_series[t]
        box_lo = t_min_series[t] - t_init
        box_hi = t_max_series[t] - t_init

        if gamma == 0.0:
            raw_lo = sdrift + kappa * p_min
            raw_hi = sdrift + kappa * p_max
        else:
            raw_lo = gamma * f_min[t] + sdrift + kappa * p_min
            raw_hi = gamma * f_max[t] + sdrift + kappa * p_max

        if raw_lo > box_hi + _FEAS_TOL or raw_hi < box_lo - _FEAS_TOL:
            raise ValueError(
                f"Infeasible potline thermal trajectory at step {t}: "
                f"reachable [{raw_lo + t_init:.6f}, {raw_hi + t_init:.6f}] C "
                f"does not intersect [{t_min_series[t]:.6f}, {t_max_series[t]:.6f}] C"
            )
        lo = max(box_lo, raw_lo)
        hi = min(box_hi, raw_hi)
        if lo > hi:
            snap = min(box_hi, max(box_lo, 0.5 * (raw_lo + raw_hi)))
            lo = snap
            hi = snap
        f_min[t + 1] = lo
        f_max[t + 1] = hi

    # 2. Backward pre-image intersected with [f_min[t], f_max[t]]
    b_min = [0.0] * (n_steps + 1)
    b_max = [0.0] * (n_steps + 1)
    b_min[n_steps] = f_min[n_steps]
    b_max[n_steps] = f_max[n_steps]

    for t in range(n_steps - 1, -1, -1):
        gamma = gamma_series[t]
        sdrift = shifted_drift_series[t]
        kappa = kappa_series[t]
        p_min = p_min_series[t]
        p_max = p_max_series[t]
        lo_curr = f_min[t]
        hi_curr = f_max[t]
        next_lo = b_min[t + 1]
        next_hi = b_max[t + 1]

        if gamma == 0.0:
            b_min[t] = lo_curr
            b_max[t] = hi_curr
        else:
            # Step-space tolerance bounded so geometric sum over T -> inf stays << _FEAS_TOL.
            step_tol = min(1e-11, 1e-10 * max(0.0, 1.0 - gamma)) + 1e-14

            # Lower bound: need gamma * dT + sdrift + kappa * p_max >= next_lo
            max_at_lo = gamma * lo_curr + sdrift + kappa * p_max
            max_at_hi = gamma * hi_curr + sdrift + kappa * p_max
            if max_at_lo >= next_lo - step_tol:
                req_lo = lo_curr
            elif max_at_hi <= next_lo:
                req_lo = hi_curr
            else:
                req_lo = min(
                    hi_curr, max(lo_curr, (next_lo - sdrift - kappa * p_max) / gamma)
                )

            # Upper bound: need gamma * dT + sdrift + kappa * p_min <= next_hi
            min_at_hi = gamma * hi_curr + sdrift + kappa * p_min
            min_at_lo = gamma * lo_curr + sdrift + kappa * p_min
            if min_at_hi <= next_hi + step_tol:
                req_hi = hi_curr
            elif min_at_lo >= next_hi:
                req_hi = lo_curr
            else:
                req_hi = max(
                    lo_curr, min(hi_curr, (next_hi - sdrift - kappa * p_min) / gamma)
                )

            if req_lo > req_hi:
                mid = min(hi_curr, max(lo_curr, 0.5 * (req_lo + req_hi)))
                b_min[t] = mid
                b_max[t] = mid
            else:
                b_min[t] = req_lo
                b_max[t] = req_hi

    return b_min, b_max


def _simulate_constant_power_baseline(
    *,
    t_init: float,
    p_nom_series: tuple[float, ...],
    gamma_series: tuple[float, ...],
    shifted_drift_series: tuple[float, ...],
    kappa_series: tuple[float, ...],
    p_min_series: tuple[float, ...],
    p_max_series: tuple[float, ...],
    b_min_shifted: list[float],
    b_max_shifted: list[float],
) -> tuple[list[float], list[float]]:
    """Simulate constant-power nominal baseline clamped to shifted backward thermal envelope."""
    n_steps = len(gamma_series)
    powers: list[float] = []
    temps: list[float] = [t_init]
    dt_curr = 0.0

    for t in range(n_steps):
        gamma = gamma_series[t]
        sdrift = shifted_drift_series[t]
        kappa = kappa_series[t]
        p_feas_min = max(
            p_min_series[t], (b_min_shifted[t + 1] - gamma * dt_curr - sdrift) / kappa
        )
        p_feas_max = min(
            p_max_series[t], (b_max_shifted[t + 1] - gamma * dt_curr - sdrift) / kappa
        )
        if p_feas_min > p_feas_max:
            p_val = min(
                p_max_series[t], max(p_min_series[t], 0.5 * (p_feas_min + p_feas_max))
            )
        else:
            p_val = min(p_feas_max, max(p_feas_min, p_nom_series[t]))
        dt_next = gamma * dt_curr + sdrift + kappa * p_val
        powers.append(p_val)
        temps.append(t_init + dt_next)
        dt_curr = dt_next

    return powers, temps


def _evaluate_potline_trajectory_economics(
    *,
    powers_mw: Sequence[float],
    p_min_series: tuple[float, ...],
    p_nom_series: tuple[float, ...],
    p_max_series: tuple[float, ...],
    dt_series: tuple[float, ...],
    prices: tuple[float, ...],
    curt_costs: tuple[float, ...],
    boost_costs: tuple[float, ...],
    fcr_prices: tuple[float, ...],
    mfrr_up_prices: tuple[float, ...],
    mfrr_down_prices: tuple[float, ...],
    cap_fcr_series: tuple[float, ...],
    cap_up_series: tuple[float, ...],
    cap_down_series: tuple[float, ...],
    ci_series: tuple[float, ...],
    include_reserve_revenue: bool,
) -> dict[str, Any]:
    n_steps = len(powers_mw)
    elec_terms: list[float] = []
    mod_terms: list[float] = []
    fcr_rev_terms: list[float] = []
    up_rev_terms: list[float] = []
    down_rev_terms: list[float] = []
    emissions_terms: list[float] = []
    fcr_mw_out: list[float] = []
    up_mw_out: list[float] = []
    down_mw_out: list[float] = []
    curt_mw_out: list[float] = []
    boost_mw_out: list[float] = []

    for t in range(n_steps):
        p = powers_mw[t]
        dt = dt_series[t]
        p_nom = p_nom_series[t]
        curt = max(0.0, p_nom - p)
        boost = max(0.0, p - p_nom)
        elec_terms.append(prices[t] * dt * p)
        mod_terms.append(
            math.fsum((curt_costs[t] * dt * curt, boost_costs[t] * dt * boost))
        )
        emissions_terms.append(p * dt * ci_series[t] * 1e-3)
        curt_mw_out.append(curt)
        boost_mw_out.append(boost)

        if include_reserve_revenue:
            r_fcr, r_up, r_down, _ = _solve_step_reserve_allocation(
                p,
                p_min_series[t],
                p_max_series[t],
                fcr_prices[t] * dt,
                mfrr_up_prices[t] * dt,
                mfrr_down_prices[t] * dt,
                cap_fcr_series[t],
                cap_up_series[t],
                cap_down_series[t],
            )
            fcr_mw_out.append(r_fcr)
            up_mw_out.append(r_up)
            down_mw_out.append(r_down)
            fcr_rev_terms.append(fcr_prices[t] * dt * r_fcr)
            up_rev_terms.append(mfrr_up_prices[t] * dt * r_up)
            down_rev_terms.append(mfrr_down_prices[t] * dt * r_down)
        else:
            fcr_mw_out.append(0.0)
            up_mw_out.append(0.0)
            down_mw_out.append(0.0)

    elec_cost = math.fsum(elec_terms)
    mod_cost = math.fsum(mod_terms)
    fcr_rev = math.fsum(fcr_rev_terms)
    up_rev = math.fsum(up_rev_terms)
    down_rev = math.fsum(down_rev_terms)
    total_res_rev = math.fsum((fcr_rev, up_rev, down_rev))
    net_cost = math.fsum((elec_cost, mod_cost, -total_res_rev))
    emissions = math.fsum(emissions_terms)

    return {
        "electricity_cost_eur": elec_cost,
        "modulation_cost_eur": mod_cost,
        "fcr_capacity_revenue_eur": fcr_rev,
        "mfrr_up_capacity_revenue_eur": up_rev,
        "mfrr_down_capacity_revenue_eur": down_rev,
        "total_reserve_revenue_eur": total_res_rev,
        "net_cost_eur": net_cost,
        "emissions_tco2e": emissions,
        "fcr_mw": fcr_mw_out,
        "mfrr_up_mw": up_mw_out,
        "mfrr_down_mw": down_mw_out,
        "curtailment_mw": curt_mw_out,
        "boost_mw": boost_mw_out,
    }


def optimize_potline_virtual_battery_dispatch(
    inputs: Mapping[str, Any],
) -> dict[str, Any]:
    """Co-optimize aluminum potline virtual-battery power modulation and reserves.

    Solves the exact convex piecewise-linear multi-period dispatch problem in
    O(T log T) via a two-heap Slope Trick Bellman DP with periodic renormalization
    and exact gamma == 0 handling, and benchmarks against a backward-feasible
    constant-power smelter baseline.
    """
    root = _require_mapping(inputs, "inputs")
    if "potline" in root:
        potline_raw = _require_mapping(root["potline"], "potline")
    else:
        potline_raw = {
            k: v
            for k, v in root.items()
            if k not in ("min_power_mw", "max_power_mw", "nominal_power_mw")
            or not isinstance(v, Sequence)
            or isinstance(v, (str, bytes, bytearray))
        }
    params = _parse_potline_params(potline_raw)

    prices = _require_float_sequence(
        root["electricity_prices_eur_per_mwh"], "electricity_prices_eur_per_mwh"
    )
    n_steps = len(prices)

    dt_series = _expand_scalar_or_series(
        root.get("dt_hours", 1.0),
        "dt_hours",
        n_steps,
        min_value=0.0,
        strict_min=True,
    )
    t_amb_series = _expand_scalar_or_series(
        root.get("ambient_temp_c", 25.0), "ambient_temp_c", n_steps
    )
    t_init = _require_finite_float(
        root.get("initial_bath_temp_c", 960.0), "initial_bath_temp_c"
    )
    t_min_default = _require_finite_float(
        root.get("t_min_c", params.t_freeze_c),
        "t_min_c",
        min_value=params.t_freeze_c,
        max_value=params.t_max_c,
    )
    t_max_default = _require_finite_float(
        root.get("t_max_c", params.t_max_c),
        "t_max_c",
        min_value=t_min_default,
        max_value=params.t_max_c,
    )
    thermal_margin = _require_finite_float(
        root.get("thermal_reserve_margin_c", 0.0),
        "thermal_reserve_margin_c",
        min_value=0.0,
    )
    eff_t_min = t_min_default + thermal_margin
    eff_t_max = t_max_default - thermal_margin
    if eff_t_min > eff_t_max:
        raise ValueError(
            f"thermal_reserve_margin_c ({thermal_margin}) leaves empty temperature envelope "
            f"[{eff_t_min}, {eff_t_max}] C"
        )
    if t_init < eff_t_min - _FEAS_TOL or t_init > eff_t_max + _FEAS_TOL:
        raise ValueError(
            f"initial_bath_temp_c ({t_init}) must lie within [{eff_t_min}, {eff_t_max}] C"
        )

    t_term_min = _require_finite_float(
        root.get("terminal_bath_temp_min_c", eff_t_min),
        "terminal_bath_temp_min_c",
        min_value=eff_t_min,
        max_value=eff_t_max,
    )
    t_term_max = _require_finite_float(
        root.get("terminal_bath_temp_max_c", eff_t_max),
        "terminal_bath_temp_max_c",
        min_value=t_term_min,
        max_value=eff_t_max,
    )

    p_min_series = _expand_scalar_or_series(
        root.get("min_power_mw", params.p_min_mw),
        "min_power_mw",
        n_steps,
        min_value=0.0,
    )
    p_max_series = _expand_scalar_or_series(
        root.get("max_power_mw", params.p_max_mw),
        "max_power_mw",
        n_steps,
        min_value=0.0,
    )
    p_nom_series = _expand_scalar_or_series(
        root.get("nominal_power_mw", params.p_nom_mw),
        "nominal_power_mw",
        n_steps,
        min_value=0.0,
    )
    for t in range(n_steps):
        if p_min_series[t] > p_max_series[t]:
            raise ValueError(
                f"min_power_mw[{t}] ({p_min_series[t]}) > max_power_mw[{t}] ({p_max_series[t]})"
            )

    curt_costs = _expand_scalar_or_series(
        root.get("production_opportunity_cost_eur_per_mwh", 0.0),
        "production_opportunity_cost_eur_per_mwh",
        n_steps,
        min_value=0.0,
    )
    boost_costs = _expand_scalar_or_series(
        root.get("overcurrent_wear_cost_eur_per_mwh", 0.0),
        "overcurrent_wear_cost_eur_per_mwh",
        n_steps,
        min_value=0.0,
    )
    fcr_prices = _expand_scalar_or_series(
        root.get("fcr_capacity_price_eur_per_mw_h", 0.0),
        "fcr_capacity_price_eur_per_mw_h",
        n_steps,
        min_value=0.0,
    )
    mfrr_up_prices = _expand_scalar_or_series(
        root.get("mfrr_up_capacity_price_eur_per_mw_h", 0.0),
        "mfrr_up_capacity_price_eur_per_mw_h",
        n_steps,
        min_value=0.0,
    )
    mfrr_down_prices = _expand_scalar_or_series(
        root.get("mfrr_down_capacity_price_eur_per_mw_h", 0.0),
        "mfrr_down_capacity_price_eur_per_mw_h",
        n_steps,
        min_value=0.0,
    )

    default_fcr_cap = min(
        params.ramp_rate_mw_per_min * 0.5, 0.5 * (params.p_max_mw - params.p_min_mw)
    )
    default_mfrr_cap = params.p_max_mw - params.p_min_mw
    cap_fcr_series = _expand_scalar_or_series(
        root.get("fcr_max_mw", default_fcr_cap),
        "fcr_max_mw",
        n_steps,
        min_value=0.0,
    )
    cap_up_series = _expand_scalar_or_series(
        root.get("mfrr_up_max_mw", default_mfrr_cap),
        "mfrr_up_max_mw",
        n_steps,
        min_value=0.0,
    )
    cap_down_series = _expand_scalar_or_series(
        root.get("mfrr_down_max_mw", default_mfrr_cap),
        "mfrr_down_max_mw",
        n_steps,
        min_value=0.0,
    )
    ci_series = _expand_scalar_or_series(
        root.get("grid_carbon_intensity_kg_per_mwh", 250.0),
        "grid_carbon_intensity_kg_per_mwh",
        n_steps,
        min_value=0.0,
    )

    gain_override = (
        _require_finite_float(
            root["thermal_gain_mw_th_per_mw_ac"],
            "thermal_gain_mw_th_per_mw_ac",
            min_value=0.0,
            strict_min=True,
        )
        if "thermal_gain_mw_th_per_mw_ac" in root
        else None
    )
    intercept_override = (
        _require_finite_float(
            root["thermal_intercept_mw_th"], "thermal_intercept_mw_th"
        )
        if "thermal_intercept_mw_th" in root
        else None
    )
    beta, q0, i_nom_ka = params.linearized_thermal_model(
        gain_override=gain_override,
        intercept_override=intercept_override,
    )

    gamma_override = (
        _expand_scalar_or_series(
            root["thermal_retention_override"],
            "thermal_retention_override",
            n_steps,
            min_value=0.0,
            max_value=1.0,
        )
        if "thermal_retention_override" in root
        else None
    )

    gammas: list[float] = []
    shifted_drifts: list[float] = []
    kappas: list[float] = []
    t_mins: list[float] = []
    t_maxs: list[float] = []

    for t in range(n_steps):
        gamma, phi, heat_coeff = _thermal_step_coefficients(
            params.thermal_capacitance_mwh_per_c,
            params.heat_loss_ua_mw_per_c,
            dt_series[t],
        )
        if gamma_override is not None:
            gamma = gamma_override[t]
            phi = 1.0 - gamma
            if params.heat_loss_ua_mw_per_c > 0.0:
                heat_coeff = (
                    phi / params.heat_loss_ua_mw_per_c
                    if phi > 0.0
                    else dt_series[t] / params.thermal_capacitance_mwh_per_c
                )
            else:
                heat_coeff = dt_series[t] / params.thermal_capacitance_mwh_per_c

        gammas.append(gamma)
        shifted_drifts.append(
            math.fsum((phi * (t_amb_series[t] - t_init), heat_coeff * q0))
        )
        kappas.append(heat_coeff * beta)
        if t == n_steps - 1:
            t_mins.append(t_term_min)
            t_maxs.append(t_term_max)
        else:
            t_mins.append(eff_t_min)
            t_maxs.append(eff_t_max)

    gamma_t = tuple(gammas)
    shifted_drift_t = tuple(shifted_drifts)
    kappa_t = tuple(kappas)
    t_min_t = tuple(t_mins)
    t_max_t = tuple(t_maxs)

    step_pwl: list[tuple[float, tuple[tuple[float, float], ...]]] = [
        _build_step_pwl_segments(
            p_min=p_min_series[t],
            p_nom=p_nom_series[t],
            p_max=p_max_series[t],
            dt_hours=dt_series[t],
            price_eur_per_mwh=prices[t],
            curt_cost_eur_per_mwh=curt_costs[t],
            boost_cost_eur_per_mwh=boost_costs[t],
            fcr_price_eur_per_mw_h=fcr_prices[t],
            mfrr_up_price_eur_per_mw_h=mfrr_up_prices[t],
            mfrr_down_price_eur_per_mw_h=mfrr_down_prices[t],
            cap_fcr_mw=cap_fcr_series[t],
            cap_up_mw=cap_up_series[t],
            cap_down_mw=cap_down_series[t],
        )
        for t in range(n_steps)
    ]

    # Exact shifted backward feasibility envelope for baseline (also verifies feasibility)
    b_min_shifted, b_max_shifted = _compute_backward_thermal_envelope(
        t_init=t_init,
        gamma_series=gamma_t,
        shifted_drift_series=shifted_drift_t,
        kappa_series=kappa_t,
        p_min_series=p_min_series,
        p_max_series=p_max_series,
        t_min_series=t_min_t,
        t_max_series=t_max_t,
    )
    base_powers, base_temps = _simulate_constant_power_baseline(
        t_init=t_init,
        p_nom_series=p_nom_series,
        gamma_series=gamma_t,
        shifted_drift_series=shifted_drift_t,
        kappa_series=kappa_t,
        p_min_series=p_min_series,
        p_max_series=p_max_series,
        b_min_shifted=b_min_shifted,
        b_max_shifted=b_max_shifted,
    )

    opt_powers, solver_obj, renorm_count, zero_gamma_steps = (
        _solve_potline_slope_trick_dp(
            t_init=t_init,
            gamma_series=gamma_t,
            shifted_drift_series=shifted_drift_t,
            kappa_series=kappa_t,
            p_min_series=p_min_series,
            p_max_series=p_max_series,
            t_min_series=t_min_t,
            t_max_series=t_max_t,
            step_pwl=step_pwl,
        )
    )

    opt_temps: list[float] = [t_init]
    dt_curr = 0.0
    for t in range(n_steps):
        dt_next = gamma_t[t] * dt_curr + shifted_drift_t[t] + kappa_t[t] * opt_powers[t]
        opt_temps.append(t_init + dt_next)
        dt_curr = dt_next

    opt_econ = _evaluate_potline_trajectory_economics(
        powers_mw=opt_powers,
        p_min_series=p_min_series,
        p_nom_series=p_nom_series,
        p_max_series=p_max_series,
        dt_series=dt_series,
        prices=prices,
        curt_costs=curt_costs,
        boost_costs=boost_costs,
        fcr_prices=fcr_prices,
        mfrr_up_prices=mfrr_up_prices,
        mfrr_down_prices=mfrr_down_prices,
        cap_fcr_series=cap_fcr_series,
        cap_up_series=cap_up_series,
        cap_down_series=cap_down_series,
        ci_series=ci_series,
        include_reserve_revenue=True,
    )
    base_econ_no_res = _evaluate_potline_trajectory_economics(
        powers_mw=base_powers,
        p_min_series=p_min_series,
        p_nom_series=p_nom_series,
        p_max_series=p_max_series,
        dt_series=dt_series,
        prices=prices,
        curt_costs=curt_costs,
        boost_costs=boost_costs,
        fcr_prices=fcr_prices,
        mfrr_up_prices=mfrr_up_prices,
        mfrr_down_prices=mfrr_down_prices,
        cap_fcr_series=cap_fcr_series,
        cap_up_series=cap_up_series,
        cap_down_series=cap_down_series,
        ci_series=ci_series,
        include_reserve_revenue=False,
    )
    base_econ_same_obj = _evaluate_potline_trajectory_economics(
        powers_mw=base_powers,
        p_min_series=p_min_series,
        p_nom_series=p_nom_series,
        p_max_series=p_max_series,
        dt_series=dt_series,
        prices=prices,
        curt_costs=curt_costs,
        boost_costs=boost_costs,
        fcr_prices=fcr_prices,
        mfrr_up_prices=mfrr_up_prices,
        mfrr_down_prices=mfrr_down_prices,
        cap_fcr_series=cap_fcr_series,
        cap_up_series=cap_up_series,
        cap_down_series=cap_down_series,
        ci_series=ci_series,
        include_reserve_revenue=True,
    )

    neg_abs_mwh = math.fsum(
        max(0.0, opt_powers[t] - base_powers[t]) * dt_series[t]
        for t in range(n_steps)
        if prices[t] < 0.0
    )
    neg_abs_rev = math.fsum(
        -prices[t] * max(0.0, opt_powers[t] - base_powers[t]) * dt_series[t]
        for t in range(n_steps)
        if prices[t] < 0.0
    )

    opt_net = float(opt_econ["net_cost_eur"])
    base_net = float(base_econ_no_res["net_cost_eur"])
    base_same_obj = float(base_econ_same_obj["net_cost_eur"])
    parity_err = abs(solver_obj - opt_net)

    base_peak = max(base_powers)
    opt_peak = max(opt_powers)
    min_temp = min(opt_temps)
    max_temp = max(opt_temps)

    return {
        "schedule": {
            "power_ac_mw": opt_powers,
            "bath_temp_c": opt_temps,
            "fcr_mw": opt_econ["fcr_mw"],
            "mfrr_up_mw": opt_econ["mfrr_up_mw"],
            "mfrr_down_mw": opt_econ["mfrr_down_mw"],
            "curtailment_mw": opt_econ["curtailment_mw"],
            "boost_mw": opt_econ["boost_mw"],
            "baseline_power_ac_mw": base_powers,
            "baseline_bath_temp_c": base_temps,
        },
        "economics": {
            "optimized_net_cost_eur": opt_net,
            "solver_objective_eur": solver_obj,
            "dispatch_economics_parity_error_eur": parity_err,
            "optimized_electricity_cost_eur": float(opt_econ["electricity_cost_eur"]),
            "optimized_modulation_cost_eur": float(opt_econ["modulation_cost_eur"]),
            "fcr_capacity_revenue_eur": float(opt_econ["fcr_capacity_revenue_eur"]),
            "mfrr_up_capacity_revenue_eur": float(
                opt_econ["mfrr_up_capacity_revenue_eur"]
            ),
            "mfrr_down_capacity_revenue_eur": float(
                opt_econ["mfrr_down_capacity_revenue_eur"]
            ),
            "total_reserve_revenue_eur": float(opt_econ["total_reserve_revenue_eur"]),
            "baseline_net_cost_eur": base_net,
            "baseline_same_objective_cost_eur": base_same_obj,
            "baseline_electricity_cost_eur": float(
                base_econ_no_res["electricity_cost_eur"]
            ),
            "baseline_modulation_cost_eur": float(
                base_econ_no_res["modulation_cost_eur"]
            ),
            "electricity_cost_savings_eur": float(
                base_econ_no_res["electricity_cost_eur"]
            )
            - float(opt_econ["electricity_cost_eur"]),
            "net_cost_savings_eur": base_net - opt_net,
            "negative_price_absorption_mwh": neg_abs_mwh,
            "negative_price_absorption_revenue_eur": neg_abs_rev,
        },
        "kpis": {
            "baseline_peak_mw": base_peak,
            "optimized_peak_mw": opt_peak,
            "peak_reduction_mw": base_peak - opt_peak,
            "baseline_emissions_tco2e": float(base_econ_no_res["emissions_tco2e"]),
            "optimized_emissions_tco2e": float(opt_econ["emissions_tco2e"]),
            "avoided_co2_tco2e": float(base_econ_no_res["emissions_tco2e"])
            - float(opt_econ["emissions_tco2e"]),
            "min_bath_temp_c": min_temp,
            "max_bath_temp_c": max_temp,
            "freeze_out_safety_margin_c": min_temp - params.t_freeze_c,
            "superheat_safety_margin_c": params.t_max_c - max_temp,
            "terminal_bath_temp_c": opt_temps[-1],
            "renormalization_count": renorm_count,
            "zero_gamma_steps": zero_gamma_steps,
        },
        "linearized_model": {
            "thermal_gain_mw_th_per_mw_ac": beta,
            "thermal_intercept_mw_th": q0,
            "nominal_power_ac_mw": params.p_nom_mw,
            "nominal_current_ka": i_nom_ka,
        },
    }


# ---------------------------------------------------------------------------
# Subsystem 2B: Exact Discrete EAF Batch Heat-Cycle & Interruptible Optimizer
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _EafMode:
    mode_index: int
    name: str
    power_profile_mw: tuple[float, ...]
    overhead_eur: float

    @property
    def duration_steps(self) -> int:
        return len(self.power_profile_mw)


def _parse_eaf_modes(raw: Mapping[str, Any]) -> tuple[_EafMode, ...]:
    if "heat_modes" in raw:
        modes_raw = raw["heat_modes"]
        if isinstance(modes_raw, (str, bytes, bytearray)) or not isinstance(
            modes_raw, Sequence
        ):
            raise ValueError("heat_modes must be a non-empty sequence of mappings")
        if len(modes_raw) == 0:
            raise ValueError("heat_modes must contain at least one mode")
        modes: list[_EafMode] = []
        for idx, item in enumerate(modes_raw):
            m_map = _require_mapping(item, f"heat_modes[{idx}]")
            name_val = m_map.get("name", f"mode_{idx}")
            if not isinstance(name_val, str) or not name_val:
                raise ValueError(f"heat_modes[{idx}].name must be a non-empty string")
            profile = _require_float_sequence(
                m_map["power_profile_mw"],
                f"heat_modes[{idx}].power_profile_mw",
                min_value=0.0,
            )
            overhead = _require_finite_float(
                m_map.get("overhead_eur", 0.0),
                f"heat_modes[{idx}].overhead_eur",
                min_value=0.0,
            )
            modes.append(
                _EafMode(
                    mode_index=idx,
                    name=name_val,
                    power_profile_mw=profile,
                    overhead_eur=overhead,
                )
            )
        return tuple(modes)

    default_profile = raw.get("heat_power_profile_mw", (55.0, 95.0, 75.0, 15.0))
    profile = _require_float_sequence(
        default_profile, "heat_power_profile_mw", min_value=0.0
    )
    return (
        _EafMode(
            mode_index=0,
            name="nominal",
            power_profile_mw=profile,
            overhead_eur=0.0,
        ),
    )


def _eaf_slot_net_cost(
    *,
    power_mw: float,
    dt_hours: float,
    price_eur_per_mwh: float,
    is_event: bool,
    event_payment_eur_per_mwh: float,
    event_reference_power_mw: float,
    reserve_price_eur_per_mw_h: float,
    min_interruptible_power_mw: float,
    max_interruptible_mw: float,
    include_interruptible_revenue: bool,
) -> tuple[float, float, float]:
    """Return (net_slot_cost_eur, electricity_cost_eur, interruptible_revenue_eur)."""
    elec_cost = power_mw * dt_hours * price_eur_per_mwh
    if not include_interruptible_revenue:
        return elec_cost, elec_cost, 0.0
    if is_event:
        curt_mw = max(0.0, event_reference_power_mw - power_mw)
        rev = event_payment_eur_per_mwh * dt_hours * curt_mw
    else:
        curt_mw = min(
            max(0.0, power_mw - min_interruptible_power_mw), max_interruptible_mw
        )
        rev = reserve_price_eur_per_mw_h * dt_hours * curt_mw
    return elec_cost - rev, elec_cost, rev


def _solve_eaf_dp_for_cap(
    *,
    n_steps: int,
    target_heats: int,
    modes: tuple[_EafMode, ...],
    min_turnaround_steps: int,
    idle_power_mw: float,
    base_load_mw: tuple[float, ...],
    eff_cap_mw: tuple[float, ...],
    event_mask: tuple[bool, ...],
    event_cap_mw: tuple[float, ...],
    dt_series: tuple[float, ...],
    prices: tuple[float, ...],
    event_payments: tuple[float, ...],
    event_ref_mw: float,
    reserve_prices: tuple[float, ...],
    min_int_mw: float,
    max_int_mw: float,
    include_interruptible_revenue: bool,
    minimize_makespan: bool = False,
) -> tuple[float, list[tuple[int, int]]] | None:
    """Exact O(T * H * M) dynamic program for EAF batch scheduling under a fixed
    per-slot transformer peak cap ``eff_cap_mw``.

    Returns ``(dp_cost_eur, scheduled_heats)`` where each entry of
    ``scheduled_heats`` is ``(start_step, mode_index)``, or ``None`` if infeasible.
    """
    idle_ok = [
        (base_load_mw[t] + idle_power_mw <= eff_cap_mw[t] + _FEAS_TOL)
        and (not event_mask[t] or idle_power_mw <= event_cap_mw[t] + _FEAS_TOL)
        for t in range(n_steps)
    ]
    idle_slot_cost = [
        _eaf_slot_net_cost(
            power_mw=idle_power_mw,
            dt_hours=dt_series[t],
            price_eur_per_mwh=prices[t],
            is_event=event_mask[t],
            event_payment_eur_per_mwh=event_payments[t],
            event_reference_power_mw=event_ref_mw,
            reserve_price_eur_per_mw_h=reserve_prices[t],
            min_interruptible_power_mw=min_int_mw,
            max_interruptible_mw=max_int_mw,
            include_interruptible_revenue=include_interruptible_revenue,
        )[0]
        for t in range(n_steps)
    ]

    # Precompute idle turnaround prefix sums and feasibility
    idle_ok_prefix = [0] * (n_steps + 1)
    idle_cost_prefix = [0.0] * (n_steps + 1)
    for t in range(n_steps):
        idle_ok_prefix[t + 1] = idle_ok_prefix[t] + (1 if idle_ok[t] else 0)
        idle_cost_prefix[t + 1] = idle_cost_prefix[t] + idle_slot_cost[t]

    # Precompute heat cost & feasibility per (mode, start_step)
    n_modes = len(modes)
    heat_ok: list[list[bool]] = [[False] * n_steps for _ in range(n_modes)]
    heat_cost: list[list[float]] = [[math.inf] * n_steps for _ in range(n_modes)]
    for m_idx, mode in enumerate(modes):
        dur = mode.duration_steps
        prof = mode.power_profile_mw
        for start in range(n_steps - dur + 1):
            feasible = True
            slot_costs: list[float] = [mode.overhead_eur]
            for k in range(dur):
                t_slot = start + k
                p_mw = prof[k]
                if base_load_mw[t_slot] + p_mw > eff_cap_mw[t_slot] + _FEAS_TOL:
                    feasible = False
                    break
                if event_mask[t_slot] and p_mw > event_cap_mw[t_slot] + _FEAS_TOL:
                    feasible = False
                    break
                c_slot, _, _ = _eaf_slot_net_cost(
                    power_mw=p_mw,
                    dt_hours=dt_series[t_slot],
                    price_eur_per_mwh=prices[t_slot],
                    is_event=event_mask[t_slot],
                    event_payment_eur_per_mwh=event_payments[t_slot],
                    event_reference_power_mw=event_ref_mw,
                    reserve_price_eur_per_mw_h=reserve_prices[t_slot],
                    min_interruptible_power_mw=min_int_mw,
                    max_interruptible_mw=max_int_mw,
                    include_interruptible_revenue=include_interruptible_revenue,
                )
                slot_costs.append(c_slot)
            if feasible:
                heat_ok[m_idx][start] = True
                heat_cost[m_idx][start] = math.fsum(slot_costs)

    inf = math.inf
    dp: list[list[float]] = [[inf] * (target_heats + 1) for _ in range(n_steps + 1)]
    # Backpointer: (prev_t, prev_h, mode_index_or_-1)
    parent: list[list[tuple[int, int, int] | None]] = [
        [None] * (target_heats + 1) for _ in range(n_steps + 1)
    ]
    dp[0][0] = 0.0

    for t in range(n_steps):
        row_t = dp[t]
        for h in range(target_heats + 1):
            curr = row_t[h]
            if curr == inf:
                continue

            # Transition 1: stay idle for 1 slot
            if idle_ok[t]:
                step_val = (
                    (1.0 if h < target_heats else 0.0)
                    if minimize_makespan
                    else idle_slot_cost[t]
                )
                cand = curr + step_val
                if cand < dp[t + 1][h]:
                    dp[t + 1][h] = cand
                    parent[t + 1][h] = (t, h, -1)

            # Transition 2: start heat h+1 in mode m
            if h < target_heats:
                is_last = h + 1 == target_heats
                for m_idx, mode in enumerate(modes):
                    if not heat_ok[m_idx][t]:
                        continue
                    end_heat = t + mode.duration_steps
                    if is_last:
                        next_t = end_heat
                        turn_cost = 0.0
                    else:
                        next_t = end_heat + min_turnaround_steps
                        if next_t > n_steps:
                            continue
                        if (
                            idle_ok_prefix[next_t] - idle_ok_prefix[end_heat]
                            < min_turnaround_steps
                        ):
                            continue
                        turn_cost = (
                            idle_cost_prefix[next_t] - idle_cost_prefix[end_heat]
                        )

                    if minimize_makespan:
                        cand_h = curr + float(next_t - t)
                    else:
                        cand_h = curr + heat_cost[m_idx][t] + turn_cost
                    if cand_h < dp[next_t][h + 1]:
                        dp[next_t][h + 1] = cand_h
                        parent[next_t][h + 1] = (t, h, m_idx)

    if dp[n_steps][target_heats] == inf:
        return None

    # Reconstruct schedule
    heats: list[tuple[int, int]] = []
    cur_t = n_steps
    cur_h = target_heats
    while cur_t > 0 or cur_h > 0:
        bp = parent[cur_t][cur_h]
        if bp is None:
            raise RuntimeError("Internal EAF DP reconstruction error")
        prev_t, prev_h, m_idx = bp
        if m_idx >= 0:
            heats.append((prev_t, m_idx))
        cur_t, cur_h = prev_t, prev_h
    heats.reverse()
    return dp[n_steps][target_heats], heats


def _reconstruct_eaf_schedule_and_economics(
    *,
    n_steps: int,
    heats: Sequence[tuple[int, int]],
    modes: tuple[_EafMode, ...],
    min_turnaround_steps: int,
    idle_power_mw: float,
    base_load_mw: tuple[float, ...],
    event_mask: tuple[bool, ...],
    dt_series: tuple[float, ...],
    prices: tuple[float, ...],
    event_payments: tuple[float, ...],
    event_ref_mw: float,
    reserve_prices: tuple[float, ...],
    min_int_mw: float,
    max_int_mw: float,
    peak_demand_charge_eur_per_mw: float,
    ci_series: tuple[float, ...],
    include_interruptible_revenue: bool,
) -> dict[str, Any]:
    power_mw = [idle_power_mw] * n_steps
    states = ["idle"] * n_steps
    heat_records: list[dict[str, Any]] = []
    overhead_terms: list[float] = []

    for h_idx, (start, m_idx) in enumerate(heats):
        mode = modes[m_idx]
        dur = mode.duration_steps
        h_energy_terms: list[float] = []
        h_cost_terms: list[float] = [mode.overhead_eur]
        overhead_terms.append(mode.overhead_eur)
        for k in range(dur):
            slot = start + k
            p_val = mode.power_profile_mw[k]
            power_mw[slot] = p_val
            states[slot] = "heat"
            h_energy_terms.append(p_val * dt_series[slot])
            c_net, _, _ = _eaf_slot_net_cost(
                power_mw=p_val,
                dt_hours=dt_series[slot],
                price_eur_per_mwh=prices[slot],
                is_event=event_mask[slot],
                event_payment_eur_per_mwh=event_payments[slot],
                event_reference_power_mw=event_ref_mw,
                reserve_price_eur_per_mw_h=reserve_prices[slot],
                min_interruptible_power_mw=min_int_mw,
                max_interruptible_mw=max_int_mw,
                include_interruptible_revenue=include_interruptible_revenue,
            )
            h_cost_terms.append(c_net)

        if h_idx + 1 < len(heats):
            for k in range(min_turnaround_steps):
                t_turn = start + dur + k
                if t_turn < n_steps:
                    states[t_turn] = "turnaround"

        heat_records.append(
            {
                "heat_index": h_idx,
                "start_step": start,
                "end_step": start + dur,
                "mode_index": m_idx,
                "mode_name": mode.name,
                "energy_mwh": math.fsum(h_energy_terms),
                "net_heat_cost_eur": math.fsum(h_cost_terms),
            }
        )

    total_site_power = [base_load_mw[t] + power_mw[t] for t in range(n_steps)]
    elec_terms: list[float] = []
    rev_terms: list[float] = []
    emissions_terms: list[float] = []
    curt_mw_series: list[float] = []

    for t in range(n_steps):
        _, e_cost, rev = _eaf_slot_net_cost(
            power_mw=power_mw[t],
            dt_hours=dt_series[t],
            price_eur_per_mwh=prices[t],
            is_event=event_mask[t],
            event_payment_eur_per_mwh=event_payments[t],
            event_reference_power_mw=event_ref_mw,
            reserve_price_eur_per_mw_h=reserve_prices[t],
            min_interruptible_power_mw=min_int_mw,
            max_interruptible_mw=max_int_mw,
            include_interruptible_revenue=include_interruptible_revenue,
        )
        elec_terms.append(e_cost)
        rev_terms.append(rev)
        emissions_terms.append(power_mw[t] * dt_series[t] * ci_series[t] * 1e-3)
        if event_mask[t]:
            curt_mw_series.append(max(0.0, event_ref_mw - power_mw[t]))
        else:
            curt_mw_series.append(
                min(max(0.0, power_mw[t] - min_int_mw), max_int_mw)
                if include_interruptible_revenue
                else 0.0
            )

    elec_total = math.fsum(elec_terms)
    overhead_total = math.fsum(overhead_terms)
    rev_total = math.fsum(rev_terms)
    peak_mw = max(total_site_power)
    peak_charge = peak_demand_charge_eur_per_mw * peak_mw
    net_cost = math.fsum((elec_total, overhead_total, peak_charge, -rev_total))
    emissions_tco2e = math.fsum(emissions_terms)

    return {
        "power_mw": power_mw,
        "total_site_power_mw": total_site_power,
        "state": states,
        "heats": heat_records,
        "interruptible_curtailment_mw": curt_mw_series,
        "electricity_cost_eur": elec_total,
        "mode_overhead_eur": overhead_total,
        "peak_charge_eur": peak_charge,
        "interruptible_revenue_eur": rev_total,
        "net_cost_eur": net_cost,
        "peak_mw": peak_mw,
        "emissions_tco2e": emissions_tco2e,
    }


def optimize_eaf_batch_schedule(inputs: Mapping[str, Any]) -> dict[str, Any]:
    """Exact discrete DP optimizer for steel Electric Arc Furnace (EAF) batch heats.

    Honors production tonnage target (target_heats), tap-to-tap batch profiles and
    discrete meltdown/interruption modes, minimum turnaround windows, per-slot
    transformer peak caps, optional peak demand charges (via exact parametric
    peak-cap sweep), and mandatory interruptible-load curtailment events.
    """
    root = _require_mapping(inputs, "inputs")
    prices = _require_float_sequence(
        root["electricity_prices_eur_per_mwh"], "electricity_prices_eur_per_mwh"
    )
    n_steps = len(prices)
    modes = _parse_eaf_modes(root)

    dt_series = _expand_scalar_or_series(
        root.get("dt_hours", 0.25),
        "dt_hours",
        n_steps,
        min_value=0.0,
        strict_min=True,
    )
    tonnes_per_heat = _require_finite_float(
        root.get("tonnes_per_heat", 100.0),
        "tonnes_per_heat",
        min_value=0.0,
        strict_min=True,
    )
    if "target_heats" in root and "target_tonnes" in root:
        raise ValueError("Specify at most one of 'target_heats' or 'target_tonnes'")
    if "target_heats" in root:
        target_heats = _require_int(root["target_heats"], "target_heats", min_value=0)
    elif "target_tonnes" in root:
        target_tonnes = _require_finite_float(
            root["target_tonnes"], "target_tonnes", min_value=0.0
        )
        target_heats = (
            math.ceil(target_tonnes / tonnes_per_heat) if target_tonnes > 0.0 else 0
        )
    else:
        raise ValueError("Must specify either 'target_heats' or 'target_tonnes'")

    min_turnaround_steps = _require_int(
        root.get("min_turnaround_steps", 0), "min_turnaround_steps", min_value=0
    )
    idle_power_mw = _require_finite_float(
        root.get("idle_power_mw", 2.0), "idle_power_mw", min_value=0.0
    )
    base_load_mw = _expand_scalar_or_series(
        root.get("base_site_load_mw", 0.0),
        "base_site_load_mw",
        n_steps,
        min_value=0.0,
    )
    default_cap = max(
        max(base_load_mw) + max(max(m.power_profile_mw) for m in modes),
        max(base_load_mw) + idle_power_mw,
    )
    transformer_cap_mw = _expand_scalar_or_series(
        root.get("transformer_cap_mw", default_cap),
        "transformer_cap_mw",
        n_steps,
        min_value=0.0,
    )
    peak_demand_charge = _require_finite_float(
        root.get("peak_demand_charge_eur_per_mw", 0.0),
        "peak_demand_charge_eur_per_mw",
        min_value=0.0,
    )

    if "interruptible_event_mask" in root:
        event_mask = _require_bool_sequence(
            root["interruptible_event_mask"], "interruptible_event_mask", n_steps
        )
    else:
        event_mask = (False,) * n_steps

    event_cap_mw = _expand_scalar_or_series(
        root.get("event_power_cap_mw", idle_power_mw),
        "event_power_cap_mw",
        n_steps,
        min_value=0.0,
    )
    event_payments = _expand_scalar_or_series(
        root.get("event_payment_eur_per_mwh", 0.0),
        "event_payment_eur_per_mwh",
        n_steps,
        min_value=0.0,
    )
    default_ref_mw = max(modes[0].power_profile_mw)
    event_ref_mw = _require_finite_float(
        root.get("event_reference_power_mw", default_ref_mw),
        "event_reference_power_mw",
        min_value=0.0,
    )
    reserve_prices = _expand_scalar_or_series(
        root.get("interruptible_reserve_price_eur_per_mw_h", 0.0),
        "interruptible_reserve_price_eur_per_mw_h",
        n_steps,
        min_value=0.0,
    )
    min_int_mw = _require_finite_float(
        root.get("min_interruptible_power_mw", idle_power_mw),
        "min_interruptible_power_mw",
        min_value=0.0,
    )
    max_int_mw = _require_finite_float(
        root.get("max_interruptible_mw", max(max(m.power_profile_mw) for m in modes)),
        "max_interruptible_mw",
        min_value=0.0,
    )
    ci_series = _expand_scalar_or_series(
        root.get("grid_carbon_intensity_kg_per_mwh", 250.0),
        "grid_carbon_intensity_kg_per_mwh",
        n_steps,
        min_value=0.0,
    )

    # 1. Exact global optimization (parametric sweep over finite peak caps if peak charge > 0)
    unconstrained = _solve_eaf_dp_for_cap(
        n_steps=n_steps,
        target_heats=target_heats,
        modes=modes,
        min_turnaround_steps=min_turnaround_steps,
        idle_power_mw=idle_power_mw,
        base_load_mw=base_load_mw,
        eff_cap_mw=transformer_cap_mw,
        event_mask=event_mask,
        event_cap_mw=event_cap_mw,
        dt_series=dt_series,
        prices=prices,
        event_payments=event_payments,
        event_ref_mw=event_ref_mw,
        reserve_prices=reserve_prices,
        min_int_mw=min_int_mw,
        max_int_mw=max_int_mw,
        include_interruptible_revenue=True,
    )
    if unconstrained is None:
        raise ValueError(
            f"Infeasible EAF batch schedule: cannot fit {target_heats} heats "
            f"within {n_steps} steps under transformer/event caps"
        )

    best_heats = unconstrained[1]
    best_eval = _reconstruct_eaf_schedule_and_economics(
        n_steps=n_steps,
        heats=best_heats,
        modes=modes,
        min_turnaround_steps=min_turnaround_steps,
        idle_power_mw=idle_power_mw,
        base_load_mw=base_load_mw,
        event_mask=event_mask,
        dt_series=dt_series,
        prices=prices,
        event_payments=event_payments,
        event_ref_mw=event_ref_mw,
        reserve_prices=reserve_prices,
        min_int_mw=min_int_mw,
        max_int_mw=max_int_mw,
        peak_demand_charge_eur_per_mw=peak_demand_charge,
        ci_series=ci_series,
        include_interruptible_revenue=True,
    )
    best_solver_obj = unconstrained[0] + peak_demand_charge * float(
        best_eval["peak_mw"]
    )
    best_total_cost = float(best_eval["net_cost_eur"])

    if peak_demand_charge > 0.0:
        unconstrained_dp_lb = unconstrained[0]
        all_discrete_powers = {idle_power_mw}
        for mode in modes:
            for p_val in mode.power_profile_mw:
                all_discrete_powers.add(p_val)
        candidate_peaks = sorted(
            {
                base_load_mw[t] + p_val
                for t in range(n_steps)
                for p_val in all_discrete_powers
                if base_load_mw[t] + p_val <= transformer_cap_mw[t] + _FEAS_TOL
                and base_load_mw[t] + p_val < float(best_eval["peak_mw"]) - _FEAS_TOL
            }
        )
        for cand_peak in candidate_peaks:
            # Lower bound prune: DP cost cannot be lower than unconstrained DP cost
            if (
                unconstrained_dp_lb + peak_demand_charge * cand_peak
                >= best_total_cost - _FEAS_TOL
            ):
                continue
            capped = tuple(
                min(transformer_cap_mw[t], cand_peak) for t in range(n_steps)
            )
            res = _solve_eaf_dp_for_cap(
                n_steps=n_steps,
                target_heats=target_heats,
                modes=modes,
                min_turnaround_steps=min_turnaround_steps,
                idle_power_mw=idle_power_mw,
                base_load_mw=base_load_mw,
                eff_cap_mw=capped,
                event_mask=event_mask,
                event_cap_mw=event_cap_mw,
                dt_series=dt_series,
                prices=prices,
                event_payments=event_payments,
                event_ref_mw=event_ref_mw,
                reserve_prices=reserve_prices,
                min_int_mw=min_int_mw,
                max_int_mw=max_int_mw,
                include_interruptible_revenue=True,
            )
            if res is None:
                continue
            ev = _reconstruct_eaf_schedule_and_economics(
                n_steps=n_steps,
                heats=res[1],
                modes=modes,
                min_turnaround_steps=min_turnaround_steps,
                idle_power_mw=idle_power_mw,
                base_load_mw=base_load_mw,
                event_mask=event_mask,
                dt_series=dt_series,
                prices=prices,
                event_payments=event_payments,
                event_ref_mw=event_ref_mw,
                reserve_prices=reserve_prices,
                min_int_mw=min_int_mw,
                max_int_mw=max_int_mw,
                peak_demand_charge_eur_per_mw=peak_demand_charge,
                ci_series=ci_series,
                include_interruptible_revenue=True,
            )
            cand_total = float(ev["net_cost_eur"])
            if cand_total < best_total_cost - _FEAS_TOL:
                best_total_cost = cand_total
                best_heats = res[1]
                best_eval = ev
                best_solver_obj = res[0] + peak_demand_charge * float(ev["peak_mw"])

    # 2. Rigid-batch EAF baseline (earliest feasible nominal Mode-0 schedule,
    #    with exact minimum-makespan DP fallback so baseline is ALWAYS feasible
    #    in the optimizer's search space -> optimized_net_cost <= baseline_net_cost).
    nominal_only = (modes[0],)
    base_dp = _solve_eaf_dp_for_cap(
        n_steps=n_steps,
        target_heats=target_heats,
        modes=nominal_only,
        min_turnaround_steps=min_turnaround_steps,
        idle_power_mw=idle_power_mw,
        base_load_mw=base_load_mw,
        eff_cap_mw=transformer_cap_mw,
        event_mask=event_mask,
        event_cap_mw=event_cap_mw,
        dt_series=dt_series,
        prices=prices,
        event_payments=event_payments,
        event_ref_mw=event_ref_mw,
        reserve_prices=reserve_prices,
        min_int_mw=min_int_mw,
        max_int_mw=max_int_mw,
        include_interruptible_revenue=False,
        minimize_makespan=True,
    )
    if base_dp is None:
        base_dp = _solve_eaf_dp_for_cap(
            n_steps=n_steps,
            target_heats=target_heats,
            modes=modes,
            min_turnaround_steps=min_turnaround_steps,
            idle_power_mw=idle_power_mw,
            base_load_mw=base_load_mw,
            eff_cap_mw=transformer_cap_mw,
            event_mask=event_mask,
            event_cap_mw=event_cap_mw,
            dt_series=dt_series,
            prices=prices,
            event_payments=event_payments,
            event_ref_mw=event_ref_mw,
            reserve_prices=reserve_prices,
            min_int_mw=min_int_mw,
            max_int_mw=max_int_mw,
            include_interruptible_revenue=False,
            minimize_makespan=True,
        )
    if base_dp is None:
        raise RuntimeError("Internal EAF baseline feasibility error")

    base_heats = base_dp[1]
    base_eval_no_rev = _reconstruct_eaf_schedule_and_economics(
        n_steps=n_steps,
        heats=base_heats,
        modes=modes,
        min_turnaround_steps=min_turnaround_steps,
        idle_power_mw=idle_power_mw,
        base_load_mw=base_load_mw,
        event_mask=event_mask,
        dt_series=dt_series,
        prices=prices,
        event_payments=event_payments,
        event_ref_mw=event_ref_mw,
        reserve_prices=reserve_prices,
        min_int_mw=min_int_mw,
        max_int_mw=max_int_mw,
        peak_demand_charge_eur_per_mw=peak_demand_charge,
        ci_series=ci_series,
        include_interruptible_revenue=False,
    )
    base_eval_same_obj = _reconstruct_eaf_schedule_and_economics(
        n_steps=n_steps,
        heats=base_heats,
        modes=modes,
        min_turnaround_steps=min_turnaround_steps,
        idle_power_mw=idle_power_mw,
        base_load_mw=base_load_mw,
        event_mask=event_mask,
        dt_series=dt_series,
        prices=prices,
        event_payments=event_payments,
        event_ref_mw=event_ref_mw,
        reserve_prices=reserve_prices,
        min_int_mw=min_int_mw,
        max_int_mw=max_int_mw,
        peak_demand_charge_eur_per_mw=peak_demand_charge,
        ci_series=ci_series,
        include_interruptible_revenue=True,
    )

    opt_net = float(best_eval["net_cost_eur"])
    base_net = float(base_eval_no_rev["net_cost_eur"])
    base_same_obj = float(base_eval_same_obj["net_cost_eur"])
    parity_err = abs(best_solver_obj - opt_net)

    total_event_slots = 0
    compliant_event_slots = 0
    opt_powers_list: list[float] = best_eval["power_mw"]
    for t in range(n_steps):
        if event_mask[t]:
            total_event_slots += 1
            if opt_powers_list[t] <= event_cap_mw[t] + _FEAS_TOL:
                compliant_event_slots += 1

    return {
        "schedule": {
            "power_mw": opt_powers_list,
            "total_site_power_mw": best_eval["total_site_power_mw"],
            "state": best_eval["state"],
            "heats": best_eval["heats"],
            "interruptible_curtailment_mw": best_eval["interruptible_curtailment_mw"],
            "baseline_power_mw": base_eval_no_rev["power_mw"],
            "baseline_total_site_power_mw": base_eval_no_rev["total_site_power_mw"],
            "baseline_heats": base_eval_no_rev["heats"],
        },
        "economics": {
            "optimized_net_cost_eur": opt_net,
            "solver_objective_eur": best_solver_obj,
            "dispatch_economics_parity_error_eur": parity_err,
            "optimized_electricity_cost_eur": float(best_eval["electricity_cost_eur"]),
            "optimized_mode_overhead_eur": float(best_eval["mode_overhead_eur"]),
            "optimized_peak_charge_eur": float(best_eval["peak_charge_eur"]),
            "optimized_interruptible_revenue_eur": float(
                best_eval["interruptible_revenue_eur"]
            ),
            "baseline_net_cost_eur": base_net,
            "baseline_same_objective_cost_eur": base_same_obj,
            "baseline_electricity_cost_eur": float(
                base_eval_no_rev["electricity_cost_eur"]
            ),
            "baseline_mode_overhead_eur": float(base_eval_no_rev["mode_overhead_eur"]),
            "baseline_peak_charge_eur": float(base_eval_no_rev["peak_charge_eur"]),
            "baseline_interruptible_revenue_eur": float(
                base_eval_no_rev["interruptible_revenue_eur"]
            ),
            "electricity_cost_savings_eur": float(
                base_eval_no_rev["electricity_cost_eur"]
            )
            - float(best_eval["electricity_cost_eur"]),
            "net_cost_savings_eur": base_net - opt_net,
        },
        "kpis": {
            "target_heats": target_heats,
            "scheduled_heats": len(best_heats),
            "produced_tonnes": float(len(best_heats)) * tonnes_per_heat,
            "baseline_peak_mw": float(base_eval_no_rev["peak_mw"]),
            "optimized_peak_mw": float(best_eval["peak_mw"]),
            "peak_reduction_mw": float(base_eval_no_rev["peak_mw"])
            - float(best_eval["peak_mw"]),
            "baseline_emissions_tco2e": float(base_eval_no_rev["emissions_tco2e"]),
            "optimized_emissions_tco2e": float(best_eval["emissions_tco2e"]),
            "avoided_co2_tco2e": float(base_eval_no_rev["emissions_tco2e"])
            - float(best_eval["emissions_tco2e"]),
            "event_slots_compliant": compliant_event_slots,
            "total_event_slots": total_event_slots,
        },
    }


# ---------------------------------------------------------------------------
# Subsystem 3: Integrated Industrial Portfolio KPI Orchestrator
# ---------------------------------------------------------------------------


def evaluate_industrial_interruptible_portfolio(
    inputs: Mapping[str, Any],
) -> dict[str, Any]:
    """Run integrated smelter potline and/or EAF interruptible reserve evaluation.

    Accepts ``smelter`` (optional potline virtual-battery dispatch config),
    ``smelter_headroom`` (optional potline freeze-out & ENTSO-E reserve headroom
    config), and ``eaf`` (optional EAF discrete batch schedule config). At least
    one of ``smelter`` or ``eaf`` must be provided.
    """
    root = _require_mapping(inputs, "inputs")
    has_smelter = "smelter" in root and root["smelter"] is not None
    has_eaf = "eaf" in root and root["eaf"] is not None
    if not has_smelter and not has_eaf:
        raise ValueError("Provide at least one of 'smelter' or 'eaf' configurations")

    smelter_res: dict[str, Any] | None = None
    smelter_headroom_res: dict[str, Any] | None = None
    eaf_res: dict[str, Any] | None = None

    if has_smelter:
        smelter_cfg = _require_mapping(root["smelter"], "smelter")
        smelter_res = optimize_potline_virtual_battery_dispatch(smelter_cfg)
        if "smelter_headroom" in root and root["smelter_headroom"] is not None:
            headroom_cfg = _require_mapping(
                root["smelter_headroom"], "smelter_headroom"
            )
            smelter_headroom_res = evaluate_potline_reserve_headroom_and_freezeout(
                headroom_cfg
            )
        else:
            raw_pot = smelter_cfg.get("potline")
            if isinstance(raw_pot, Mapping):
                pot_for_headroom: Mapping[str, Any] = raw_pot
            else:
                pot_for_headroom = {
                    k: v
                    for k, v in smelter_cfg.items()
                    if k not in ("min_power_mw", "max_power_mw", "nominal_power_mw")
                    or not isinstance(v, Sequence)
                    or isinstance(v, (str, bytes, bytearray))
                }
            smelter_headroom_res = evaluate_potline_reserve_headroom_and_freezeout(
                {
                    "potline": pot_for_headroom,
                    "bath_temp_c": smelter_cfg.get("initial_bath_temp_c", 960.0),
                    "ambient_temp_c": (
                        smelter_cfg["ambient_temp_c"][0]
                        if isinstance(smelter_cfg.get("ambient_temp_c"), Sequence)
                        and not isinstance(
                            smelter_cfg.get("ambient_temp_c"), (str, bytes, bytearray)
                        )
                        else smelter_cfg.get("ambient_temp_c", 25.0)
                    ),
                }
            )

    if has_eaf:
        eaf_cfg = _require_mapping(root["eaf"], "eaf")
        eaf_res = optimize_eaf_batch_schedule(eaf_cfg)

    opt_net_parts: list[float] = []
    base_net_parts: list[float] = []
    elec_savings_parts: list[float] = []
    reserve_rev_parts: list[float] = []
    avoided_co2_parts: list[float] = []
    parity_errs: list[float] = []
    opt_site_series: list[list[float]] = []
    base_site_series: list[list[float]] = []

    if smelter_res is not None:
        s_econ = smelter_res["economics"]
        s_kpi = smelter_res["kpis"]
        opt_net_parts.append(float(s_econ["optimized_net_cost_eur"]))
        base_net_parts.append(float(s_econ["baseline_net_cost_eur"]))
        elec_savings_parts.append(float(s_econ["electricity_cost_savings_eur"]))
        reserve_rev_parts.append(float(s_econ["total_reserve_revenue_eur"]))
        avoided_co2_parts.append(float(s_kpi["avoided_co2_tco2e"]))
        parity_errs.append(float(s_econ["dispatch_economics_parity_error_eur"]))
        opt_site_series.append(smelter_res["schedule"]["power_ac_mw"])
        base_site_series.append(smelter_res["schedule"]["baseline_power_ac_mw"])

    if eaf_res is not None:
        e_econ = eaf_res["economics"]
        e_kpi = eaf_res["kpis"]
        opt_net_parts.append(float(e_econ["optimized_net_cost_eur"]))
        base_net_parts.append(float(e_econ["baseline_net_cost_eur"]))
        elec_savings_parts.append(float(e_econ["electricity_cost_savings_eur"]))
        reserve_rev_parts.append(float(e_econ["optimized_interruptible_revenue_eur"]))
        avoided_co2_parts.append(float(e_kpi["avoided_co2_tco2e"]))
        parity_errs.append(float(e_econ["dispatch_economics_parity_error_eur"]))
        opt_site_series.append(eaf_res["schedule"]["total_site_power_mw"])
        base_site_series.append(eaf_res["schedule"]["baseline_total_site_power_mw"])

    # Coincident peak if horizons have matching length; else sum of individual peaks
    lengths = {len(series) for series in opt_site_series}
    if len(lengths) == 1:
        horizon = next(iter(lengths))
        coincident_opt_peak = max(
            math.fsum(series[t] for series in opt_site_series) for t in range(horizon)
        )
        coincident_base_peak = max(
            math.fsum(series[t] for series in base_site_series) for t in range(horizon)
        )
        peak_reduction_mw = coincident_base_peak - coincident_opt_peak
    else:
        coincident_opt_peak = math.fsum(max(series) for series in opt_site_series)
        coincident_base_peak = math.fsum(max(series) for series in base_site_series)
        peak_reduction_mw = coincident_base_peak - coincident_opt_peak

    total_opt_net = math.fsum(opt_net_parts)
    total_base_net = math.fsum(base_net_parts)

    return {
        "smelter": smelter_res,
        "smelter_headroom": smelter_headroom_res,
        "eaf": eaf_res,
        "portfolio_kpis": {
            "optimized_net_cost_eur": total_opt_net,
            "baseline_net_cost_eur": total_base_net,
            "net_cost_savings_eur": total_base_net - total_opt_net,
            "electricity_cost_savings_eur": math.fsum(elec_savings_parts),
            "total_reserve_and_interruptible_revenue_eur": math.fsum(reserve_rev_parts),
            "baseline_peak_mw": coincident_base_peak,
            "optimized_peak_mw": coincident_opt_peak,
            "peak_reduction_mw": peak_reduction_mw,
            "avoided_co2_tco2e": math.fsum(avoided_co2_parts),
            "freeze_out_safety_margin_c": (
                float(smelter_res["kpis"]["freeze_out_safety_margin_c"])
                if smelter_res is not None
                else None
            ),
            "max_dispatch_economics_parity_error_eur": max(parity_errs),
        },
    }


__all__ = [
    "ALUMINUM_MOLAR_MASS_G_PER_MOL",
    "FARADAY_CONSTANT_C_PER_MOL",
    "ELECTRONS_PER_AL",
    "AL_FARADAY_KG_PER_A_S",
    "AL_FARADAY_T_PER_KA_H",
    "DEFAULT_REACTION_ENTHALPY_MWH_PER_T_AL",
    "simulate_potline_thermal_balance",
    "evaluate_potline_reserve_headroom_and_freezeout",
    "optimize_potline_virtual_battery_dispatch",
    "optimize_eaf_batch_schedule",
    "evaluate_industrial_interruptible_portfolio",
]
