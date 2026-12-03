# 0017. Select local dispatch implementations by objective

Keep the engine rule-based solver for greedy dispatch, the backend solver for tariff-cost optimization and rolling MPC, the engine MILP for export minimization, and engine QMIX for trained battery control. This narrows the duplicate-algorithm decision in [ADR 0011](0011-grow-the-platform-out-of-the-current-app.md). It does not reroute existing callers or change how stored experiments are interpreted.

## Evidence

The public reference office has one 18 kWh / 4 kW battery, initially at 9 kWh, with 10–90% charge bounds and 95% efficiency each way. Both inputs use the same 24 hourly demand, PV and buy/sell prices from the engine's battery test profile, with a 10 kW grid connection. The bill is recomputed from grid exchange at those prices, not copied from either solver's KPIs. It is withheld when a schedule fails the site's energy or power checks.

| Method | Implementation | Bill (€) | Final charge (kWh) | Solve (ms) |
|---|---|---:|---:|---:|
| Greedy | Backend | 24.49 | 1.8 | 0.06 |
| Greedy | Engine | 24.49 | 1.8 | 0.37 |
| Tariff cost (LP) | Backend MILP entry | 21.57 | 1.8 | 0.99 |
| Export minimization (MILP) | Engine | 27.56 | 9.0 | 6.98 |
| Rolling cost optimization (MPC) | Backend | 21.57 | 1.8 | 6.20 |
| MPC | Engine | — | — | — |
| Price heuristic labeled QMIX | Backend | Invalid schedule | 9.0 | 0.59 |
| Trained QMIX | Engine | 28.26 | 1.8 | 109.76 |

Timings are median wall time over three warm calls, excluding imports and input construction, on arm64 macOS with Python 3.13.12, SciPy 1.18.1 and PyTorch 2.15.0. QMIX includes training (8 episodes, seed 42) and evaluation on this site; it is not an out-of-sample performance estimate.

## Why keep these implementations?

- **Greedy:** Across all hours, the largest difference in grid power, battery power or stored energy was below 0.000001 in the respective unit. Prefer the engine: it reports unserved demand rather than labeling a grid-limited shortfall optimal. This single-day result is not proof of equivalence for all sites.
- **MILP:** The two entries do not optimize the same quantity or impose the same terminal constraint. The backend minimizes the tariff bill without having to recharge to the starting level. The engine minimizes grid export with an import tie-break and returns to 9 kWh. Neither bill establishes that one solver can replace the other.
- **MPC:** Only the backend returned a schedule. The engine entry raised `NotImplementedError`; a greedy fallback is not a second MPC result. Do not introduce a second implementation solely for this comparison.
- **QMIX:** The backend ran a price heuristic, not a trained policy. It requested 10 kW from a 4 kW battery and violated site balance by up to 8 kW despite returning `feasible`. Do not use its bill or interpret historical heuristic runs as trained QMIX. Engine metadata identified `qmix-torch`, and its schedule passed this site's power, balance and state-of-charge checks.

## Reproduce

From `backend/` with its dev and RL dependencies installed:

```bash
OMP_NUM_THREADS=1 uv run --no-sync python -m scripts.compare_dispatch_copies
```

The [comparison script](../../backend/scripts/compare_dispatch_copies.py) emits each complete schedule (hourly grid import, export, battery charge, discharge and end-of-hour state of charge), independent checks, and timings. It needs no database, credentials, or downloaded site data.
