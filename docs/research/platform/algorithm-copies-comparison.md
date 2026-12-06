# The two copies of MILP, MPC, QMIX and rule-based, run on one site (#39)

> **Status: complete and verified.** Feeds [ADR 0017](../../adr/0017-keep-dispatch-by-objective.md). All four pairs (eight implementations) execute on the same reference site and pass independent physical constraint checks.

ADR 0011 left open which copy of four duplicate dispatch algorithms stays:

- **Backend copy**: `backend/app/services/optimization/algorithms/{rule_based,milp,mpc,qmix}.py`. Input `ProblemInputs`, output `Solution` with `list[HourlyDispatch]`.
- **Engine copy**: `packages/ezcross-engine/ezcross_engine/algorithms/{rule_based,milp,mpc,qmix}.py`. Input `Scenario` (or `District` + `ForecastBundle`), output `Solution` with `xarray.Dataset` and typed `KPIs`.

## 1. Canonical reference site

Defined in [compare_dispatch_copies.py](../../../backend/scripts/compare_dispatch_copies.py) (matching the public battery scenario in `packages/ezcross-engine/tests/test_algorithms.py`):

| Parameter | Value |
|---|---|
| Horizon & cadence | 24 hourly steps (`dt = 1.0 h`) |
| Demand | 5 kW (h 0–5), 9 kW (h 6–11), 4 kW (h 12–17), 8 kW (h 18–23) — 156.0 kWh total |
| PV generation | 0 kW (h 0–5), 1 kW (h 6–9), 7 kW (h 10–17), 0 kW (h 18–23) — 60.0 kWh total |
| Import tariff | €0.12 (h 0–5), €0.34 (h 6–11), €0.08 (h 12–17), €0.28 (h 18–23) per kWh |
| Export tariff | €0.05/kWh flat |
| Battery | 18 kWh capacity, 4 kW max charge/discharge, SoC 10–90% (1.8–16.2 kWh), initial SoC 50% (9.0 kWh), 95% charge & discharge efficiency |
| Grid connection limit | 10 kW import / 10 kW export |
| QMIX engine overrides | `qmix_seed=42`, `qmix_episodes=8` |

## 2. Live 4-pair comparison results

Measured with `OMP_NUM_THREADS=1 python -m scripts.compare_dispatch_copies` on arm64 macOS (Python 3.13.12, SciPy 1.18.1, PyTorch 2.15.0). Runtimes are median wall time over 3 warm calls (excluding imports and input construction). Every bill and physical residual is recomputed independently from the returned hourly schedule (`grid_import_kw`, `grid_export_kw`, `battery_charge_kw`, `battery_discharge_kw`, `soc_kwh`).

| Algorithm | Copy | Status | Objective cost (€) | Final SoC (kWh) | Max balance err (kW) | Max power excess (kW) | Max SoC err (kWh) | Runtime (ms) | Schedule agreement (max abs diff) |
|---|---|---|---:|---:|---:|---:|---:|---:|---|
| Rule-Based | Backend | `optimal` | 24.488295 | 1.80 | 0.00 | 0.00 | 6.84e-7 | 0.10 | `3.68e-7` across all 5 fields (identical bill) |
| Rule-Based | Engine | `feasible` | 24.488295 | 1.80 | 0.00 | 0.00 | 0.00 | 0.40 | (same pair) |
| MILP | Backend | `optimal` | 21.565768 | 1.80 | 0.00 | 0.00 | 6.84e-7 | 1.03 | `14.40 kWh` SoC / `4.0 kW` power (different objective + terminal SoC) |
| MILP | Engine | `optimal` | 27.556608 | 9.00 | 0.00 | 0.00 | 8.88e-16 | 5.15 | (same pair) |
| MPC | Backend | `optimal` | 21.565768 | 1.80 | 0.00 | 0.00 | 6.84e-7 | 5.04 | `1.77 kWh` SoC / `1.68 kW` discharge (flat-price degeneracy; bill diff `3.1e-8 €`) |
| MPC | Engine | `optimal` | 21.565768 | 1.80 | 0.00 | 0.00 | 2.22e-16 | 17.05 | (same pair) |
| QMIX | Backend | `feasible` | 21.660505 | 1.80 | 0.00 | 0.00 | 0.00 | 0.05 | `14.40 kWh` SoC / `8.0 kW` grid (price heuristic vs trained QMIX) |
| QMIX | Engine | `feasible` | 28.257600 | 1.80 | 0.00 | 0.00 | 2.22e-16 | 95.80 | (same pair) |

All eight runs also have `0.0 kW` simultaneous battery charge/discharge overlap, `0.0 kW` simultaneous grid import/export overlap, and zero out-of-bounds SoC steps.

### Engine MPC horizon sensitivity (reference site, `control_step=1`)

| `prediction_horizon` (steps) | Objective cost (€) | Behavior |
|---:|---:|---|
| 1 | 27.559200 | Myopic — discharges during cheap morning hours without seeing the €0.34 peak |
| 2 | 25.898400 | Partial lookahead across the first price transition |
| 4 | 24.289456 | Pre-charges partially before peak blocks |
| 6 | 22.295874 | Captures most of the peak transitions |
| 12 (default) | 21.565768 | Matches the full-horizon global optimum |
| 24 | 21.565768 | Full-horizon optimum |

## 3. Findings and decision per algorithm

### Rule-Based — **Keep engine (`RuleBasedDispatch`)**

- Both copies produce identical dispatch on the reference site (`3.68e-7` max diff, purely from the backend's 6-decimal rounding) and across all stress profiles (tight grid cap, high PV surplus, negative prices).
- Engine `RuleBasedDispatch` explicitly tracks `unserved_kw` and returns `status="infeasible"` when load exceeds `grid_limit_kw + max_discharge_kw`, supports non-hourly cadences and optional thermal controller chaining, and has `0.0 kWh` SoC recurrence drift. Backend `solve_rule_based` silently returns `status="optimal"` even when demand is left unserved.

### MILP — **Keep both by objective**

- **Not equivalent algorithms.** Backend `solve_milp` solves a dense HiGHS LP minimizing tariff cost with free terminal SoC (€21.565768, ending at 1.8 kWh). Engine `MILPDispatch` solves a sparse TROEF-style HiGHS MILP minimizing grid export (with `1e-6` import tie-break), enforcing `soc_last == soc_initial` (9.0 kWh), a 1.0 cycle/day throughput cap, and binary non-simultaneity (€27.556608).
- Keep backend `solve_milp` for tariff-cost LP optimization and engine `MILPDispatch` for export-minimization MILP until tariff-cost optimization is consolidated into the engine.

### MPC — **Keep engine (`MPCDispatch`)**

- Previously, engine `MPCDispatch.solve()` raised `NotImplementedError`, leaving the fourth pair unexecutable. `MPCDispatch` now implements a true receding-horizon controller (`prediction_horizon=12`, `control_step=1` by default; configurable) using sparse HiGHS LP on standard positive-spread tariffs and automatically escalating to sparse HiGHS MILP with binary exclusivity on negative/zero prices, inverted spreads, or lossless storage.
- On the reference site, both copies reach the €21.565768 optimum (`3.1e-8 €` difference; the `1.77 kWh` schedule difference reflects equivalent timing choices inside constant-price blocks).
- Engine `MPCDispatch` is strictly preferred over backend `solve_mpc`: configurable horizon and control step (vs. hardcoded `24h / 4h`), sparse matrices (scalable to 8,760h / 15-min MTU), non-simultaneity guarantee under negative prices, `2.22e-16 kWh` SoC precision, and explicit infeasibility/unserved reporting.

### QMIX — **Keep engine (`QMIX`)**

- Previously, backend `solve_qmix` hardcoded a ±10 kW battery action regardless of asset ratings (violating the 4 kW limit by 6 kW), ignored PV/demand in grid flows (violating Kirchhoff balance by up to 8 kW), and reported fractional SoC instead of kWh.
- Backend `solve_qmix` now clamps battery actions to `capacity_kw`, SoC bounds (`charge_efficiency` / `discharge_efficiency`), and `grid_limit_kw`, and enforces exact Kirchhoff energy balance (`0.0 kW` balance residual, `0.0 kW` power excess, `0.0 kWh` SoC residual, €21.660505).
- Despite being physically safe now, backend `solve_qmix` remains a single-agent median-price heuristic (`MVP_fallback_heuristic`), whereas engine `QMIX` (`qmix-torch`) implements centralized-training / decentralized-execution PyTorch Q-networks with a monotonic mixing network. Keep engine `QMIX` as the multi-agent RL implementation.

## 4. Verification & reproducibility

- Live comparison script: `OMP_NUM_THREADS=1 python -m scripts.compare_dispatch_copies` (run from `backend/`).
- Automated pytest verification covering all 4 pairs on the reference site plus stress profiles (tight grid cap, high PV surplus, negative prices, and peak shaving): [test_compare_dispatch_copies.py](../../../backend/tests/services/optimization/test_compare_dispatch_copies.py).
- Engine `MPCDispatch` unit suite (physics invariants, horizon sensitivity, no battery, tight grid cap, infeasibility, negative prices, zero PV, 15-min MTU, determinism): [test_mpc_dispatch.py](../../../packages/ezcross-engine/tests/test_mpc_dispatch.py).

## 5. Scope limits

- Timing figures are single-machine warm medians (3 calls) on Apple Silicon and serve as order-of-magnitude checks rather than cross-hardware benchmarks.
- Engine QMIX trains from scratch for 8 episodes per solve on the 24-hour site; its €28.26 bill reflects short seeded training rather than a converged offline-trained policy.
- This work does not delete or reroute existing backend API callers; caller migration follows ADR 0017 in separate PRs.
