# 0017. Select local dispatch implementations by objective

**Status:** Accepted (updated after completing all four executable dispatch pairs for #39).

Keep:

- **Rule-based (greedy):** `packages/ezcross-engine/ezcross_engine/algorithms/rule_based.py` (`RuleBasedDispatch`)
- **MILP (split by objective):** `backend/app/services/optimization/algorithms/milp.py` (`solve_milp`) for tariff-cost LP optimization, and `packages/ezcross-engine/ezcross_engine/algorithms/milp.py` (`MILPDispatch`) for TROEF-style export minimization with terminal SoC and cycle-budget constraints
- **MPC (receding horizon):** `packages/ezcross-engine/ezcross_engine/algorithms/mpc.py` (`MPCDispatch`)
- **QMIX (multi-agent RL):** `packages/ezcross-engine/ezcross_engine/algorithms/qmix.py` (`QMIX`)

This closes the duplicate-algorithm comparison left open by [ADR 0011](0011-grow-the-platform-out-of-the-current-app.md). It does not delete legacy backend callers in this change; backend `solve_qmix` has been hardened so any remaining caller produces physically feasible schedules rather than violating power and balance constraints.

## Evidence

All four pairs (eight implementations) ran on the public 24-hour reference office (`backend/scripts/compare_dispatch_copies.py`): one 18 kWh / 4 kW battery starting at 9 kWh (50%), 10–90% SoC bounds (1.8–16.2 kWh), 95% charge and discharge efficiency, 10 kW grid limit, and identical hourly demand, PV, and import/export tariffs. Every bill and residual below is recomputed independently from the returned hourly schedule.

| Algorithm | Copy | Method | Bill (€) | Final SoC (kWh) | Max balance err (kW) | Max power excess (kW) | Max SoC err (kWh) | Solve (ms) | Pairwise max diff |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| Rule-Based | Backend | Greedy | 24.488295 | 1.80 | 0.00 | 0.00 | 6.84e-7 | 0.10 | 3.68e-7 |
| Rule-Based | Engine | Greedy (`none`) | 24.488295 | 1.80 | 0.00 | 0.00 | 0.00 | 0.40 | (same) |
| MILP | Backend | Tariff cost LP (`scipy-highs`) | 21.565768 | 1.80 | 0.00 | 0.00 | 6.84e-7 | 1.03 | 14.40 kWh |
| MILP | Engine | Export-min MILP (`scipy-milp`) | 27.556608 | 9.00 | 0.00 | 0.00 | 8.88e-16 | 5.15 | (same) |
| MPC | Backend | 24h / 4h dense LP | 21.565768 | 1.80 | 0.00 | 0.00 | 6.84e-7 | 5.04 | 1.77 kWh |
| MPC | Engine | 12h / 1h sparse LP/MILP (`scipy-highs`) | 21.565768 | 1.80 | 0.00 | 0.00 | 2.22e-16 | 17.05 | (same) |
| QMIX | Backend | Constrained price heuristic (`MVP_fallback_heuristic`) | 21.660505 | 1.80 | 0.00 | 0.00 | 0.00 | 0.05 | 14.40 kWh |
| QMIX | Engine | Trained PyTorch QMIX (`qmix-torch`) | 28.257600 | 1.80 | 0.00 | 0.00 | 2.22e-16 | 95.80 | (same) |

Timings are median wall time over three warm calls (excluding imports and input construction) on arm64 macOS with Python 3.13.12, SciPy 1.18.1, and PyTorch 2.15.0 (`OMP_NUM_THREADS=1`). Engine QMIX includes 8 episodes of seeded training (`seed=42`) plus greedy rollout on this site and is not an out-of-sample generalization score. All eight runs passed energy balance (`< 1e-6 kW`), power limits (`0.0 kW` excess), SoC bounds, SoC recurrence (`< 1e-6 kWh`), and non-simultaneity (`0.0 kW` overlap).

## Why keep these implementations?

- **Rule-Based → Keep engine (`RuleBasedDispatch`).** Both copies agree to `3.68e-7` across all 24 hours and all five schedule fields (identical €24.488295 bill). Prefer the engine: it detects unserved demand and returns `infeasible` when demand exceeds grid + battery capacity (whereas the backend returns `optimal` despite an uncovered shortfall), supports arbitrary cadences (`dt_hours`) and optional thermal controller chaining, and avoids the backend's 6-decimal rounding drift.
- **MILP → Keep both by objective.** The two entries solve different optimization problems. Backend `solve_milp` minimizes the tariff bill without a terminal SoC target (€21.57, ending at 1.8 kWh). Engine `MILPDispatch` minimizes grid export with an import tie-break, enforces a daily cycle budget, and returns to 9.0 kWh (€27.56). Neither can replace the other without changing existing product behavior.
- **MPC → Keep engine (`MPCDispatch`).** Both copies now run and achieve the same €21.565768 tariff bill on the reference site (the 1.77 kWh schedule difference is flat-price tie-breaking within uniform 6-hour tariff blocks). Prefer the engine: it provides configurable `prediction_horizon` and `control_step` (vs. hardcoded `24h / 4h` constants), sparse HiGHS formulations that scale to 8,760-hour and 15-minute MTU horizons, automatic MILP binary exclusivity under negative/zero prices or lossless storage, cadence awareness, machine-precision SoC recurrence (`2.22e-16 kWh`), and explicit `infeasible` reporting with unserved/curtailment series.
- **QMIX → Keep engine (`QMIX`).** Backend `solve_qmix` previously requested 10 kW from a 4 kW battery and missed site energy balance by 8 kW; it now enforces battery power limits, SoC bounds, grid limits, and exact Kirchhoff balance (€21.66, 0.0 kW residual). Even after that fix, it remains a single-agent median-price heuristic rather than a trained multi-agent RL policy. Keep engine `QMIX` (`qmix-torch`) for trained multi-agent control and treat the backend copy strictly as a physically safe legacy shim until callers migrate.

## Reproduce

From `backend/` with its dev and RL dependencies installed:

```bash
OMP_NUM_THREADS=1 python -m scripts.compare_dispatch_copies
```

Automated regression and stress-profile verification (reference site, tight grid cap, high PV surplus, negative prices, and peak shaving) lives in [test_compare_dispatch_copies.py](../../backend/tests/services/optimization/test_compare_dispatch_copies.py) and [test_mpc_dispatch.py](../../packages/ezcross-engine/tests/test_mpc_dispatch.py).
