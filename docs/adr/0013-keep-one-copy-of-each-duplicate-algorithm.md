# 0013. Keep One Copy of Each Duplicate Algorithm

**Status: Proposed, not agreed.** A recommendation for the owner. ADR 0011 point 4 left the choice open until the copies were compared on one site; this record turns that comparison into a proposal. Nothing is decided or changed.

## Context

MILP, MPC, QMIX and rule-based exist twice: copy A in `backend/app/services/optimization/algorithms/` and copy B in `packages/ezcross-engine/ezcross_engine/algorithms/`. Both were run on one 24-hour reference site (`docs/research/platform/algorithm-copies-comparison.md`, issue #236; numbers in `docs/research/platform/data/algorithm-copies/results.json`). The pairs are not copy-paste duplicates (line similarity 0.08 to 0.11), and only rule-based gives the same schedule in both. The engine package must stay in any case: it also holds `district_milp`, `day_ahead_aggregator`, `ai_dispatch`, the forecasting code and the `run_optimization` entry point, and the backend depends on it (`backend/pyproject.toml`, `backend/Dockerfile`).

## Recommendation

| Algorithm | Keep | Evidence | What has to happen first |
|---|---|---|---|
| rule_based | **B** (engine) | Same schedule as A (max difference 4.4e-7 kW, same cost 8.1292 EUR). B also reports unserved energy and chains the thermal controller, has 14 rule-based tests like A (plus 9 `run_optimization` tests), and is already the fallback of every engine algorithm. | Move the four callers of A (below) to the engine. |
| milp | **B** (engine), on one condition | Not the same algorithm. A minimises cost (7.3905 EUR on the site); B minimises export and ignores prices (9.5868 EUR; 8.0461 EUR with final SoC and cycle limit matched). B has sparse matrices, binary modes, final-SoC and cycle limits, and a TROEF reproduction test; A builds dense matrices. | The owner decides which objective the product wants. If it is cost, B needs a cost objective before A's callers move; that is new code. If it is TROEF export minimisation, the simulation path changes its numbers. Until then keep both and do not delete A. |
| mpc | **A** (backend) | B raises `NotImplementedError` and has no test; its docstring says it will be ported from A. A ran (6 windows, 7.3905 EUR) and has 13 tests. | Either port A's rolling loop into B (and drop B's stub), or leave A in place and remove `mpc` from the engine's algorithm map and catalogue. The product has a third MPC, the loop in `comparison_runner.py`; it should join whichever copy stays. |
| qmix | **B** (engine) | A is a median-price rule with a hard-coded 10 kW that ignores PV and load (energy-balance residual 5.10 kW on the site) and loads no weights; B is the QMIX implementation, used by the simulation runner and the catalogue, with 17 tests. B was **not run**: it trains a new policy inside every `solve()` and the repo has no weights. | A trained policy and a run of B on the same site are needed before QMIX is claimed to work. Remove A only after `algorithm_comparison_service` no longer lists it. |

## Cost of moving callers

Counts are call sites found by reading the code; no hours are estimated.

- **A to B for rule-based:** `simulation_runner.py` (registry), `algorithm_comparison_service.py`, `counterfactual_service.py`, `sac_dispatch.py`, `ppo_dispatch.py`, and tests (`test_rule_based.py`, `test_optimization.py`). Each builds `ProblemInputs`; B takes a `Scenario`, so every caller needs the same mapping the script uses, or a thin adapter. That adapter is a second interface to maintain.
- **MILP:** the same five files plus A's `mpc.py`, and the validation test `test_sac_validation.py`. Moving them changes results unless B gets a cost objective.
- **MPC (keep A):** the engine entry (`_ALGORITHM_CLASS_MAP` in `engine.py`, `registry.py`) and `experiment_runner.py`, where `mpc` currently ends as a recorded error.
- **QMIX (keep B):** delete A and its 13 tests; `algorithm_comparison_service.py` stops offering `qmix`.
- The result schema differs (`list[HourlyDispatch]` against an `xarray.Dataset` and a scalar dict), so every consumer of `solution.dispatch` and `solution.kpis` in the simulation path is touched when its source algorithm moves.

## Consequences if accepted

- One place for dispatch algorithms (the engine, which the IoE platform can already reuse per ADR 0006), except MPC until it is ported.
- Moving is only safe for rule-based and QMIX today. MILP needs an owner decision first, and MPC needs code written.
- Existing tests of the removed copy would be deleted or ported with their callers; none are run by this record.

## Limits

One site, one day, 24 steps. QMIX copy B and MPC copy B produced no schedule, so no numeric comparison exists for them. The report lists the full limits.
