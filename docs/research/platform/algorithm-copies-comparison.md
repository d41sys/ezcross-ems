# The two copies of MILP, MPC, QMIX and rule-based, run on one site (#236)

> **Status: research result, not agreed.** It feeds ADR 0013 (`Proposed, not agreed`). Nothing here changes either copy.

ADR 0011 leaves open which copy of four algorithms stays. This report compares them on one 24-hour site. Every number below comes from `data/algorithm-copies/results.json`; the inputs are in `data/algorithm-copies/reference-site-inputs.json`.

- **Copy A**: `backend/app/services/optimization/algorithms/{milp,mpc,qmix,rule_based}.py`. Input `ProblemInputs`, output `Solution` with a `list[HourlyDispatch]`.
- **Copy B**: `packages/ezcross-engine/ezcross_engine/algorithms/{milp,mpc,qmix,rule_based}.py`. Input `Scenario` (or `District` + `ForecastBundle`), output `Solution` with an `xarray.Dataset`.

## 1. Reference site

One building, 24 hourly steps (time step 1 h, all power in kW, prices in EUR/kWh), `numpy.random.default_rng(236)`.

| Part | Value |
|---|---|
| PV | peak 7.55 kW, 51.44 kWh over the day |
| Load | peak 5.10 kW, 78.22 kWh over the day; morning and evening peak |
| Prices | import 0.127 to 0.303; export 0.047 to 0.223 (import = day-ahead price + 0.08, export = day-ahead price) |
| Battery | 10 kWh, 5 kW charge and discharge, SoC 10-90 %, start 50 %, efficiency 0.95 each way |
| Grid limit | 25 kW |

Mapping into each interface is explicit in the script (`to_copy_a_inputs`, `to_copy_b_scenario`). Copy A takes one power rating for the battery (`capacity_kw`), copy B takes charge and discharge separately; both are 5 kW. Copy A starts the battery at the midpoint of its SoC band (5 kWh), which equals copy B's `soc_initial` of 0.5.

## 2. Results

Run times are the median wall time of 5 calls of `solve` with inputs already built (Apple silicon laptop, one run of the script; times vary from run to run, costs do not). "Cost" is each copy's own reported `total_cost_eur` (import cost minus export revenue, EUR for the day). "Schedule agreement" is the largest absolute difference between copy A and copy B over the 24 hours in net battery power (discharge minus charge, kW); the SoC and grid differences are in `results.json`.

| Algorithm | Copy | Ran | Cost (EUR) | Run time | Schedule agreement (max abs diff, kW) | Notes |
|---|---|---|---|---|---|---|
| rule_based | A | yes | 8.1292 | 0.06 ms | 4.4e-7 | Same schedule as B. Ends at 1.0 kWh SoC (start 5.0). |
| rule_based | B | yes | 8.1292 | 0.56 ms | (same) | Status `feasible`, reports unserved energy 0 kWh. |
| milp | A | yes | 7.3905 | 1.4 ms | 5.0 | Minimises cost. Ends at 1.0 kWh SoC. |
| milp | B | yes | 9.5868 | 12.1 ms | (same) | Minimises grid export, not cost. Forces final SoC = 5.0 kWh, one cycle per day. |
| milp | B, final SoC and cycle limit matched | yes | 8.0461 | 6.7 ms | 5.0 (SoC 8.0 kWh) | Extra case, see below. |
| mpc | A | yes | 7.3905 | 5.1 ms | n/a | 6 windows of 24 h, 4 h applied each. Same cost and import/export kWh as milp A. |
| mpc | B | **no** | n/a | n/a | n/a | `NotImplementedError: MPCDispatch.solve() will be implemented during algorithm migration. Use RuleBasedDispatch for now.` |
| qmix | A | yes | 1.3550 | 0.5 ms | n/a | Not a trained QMIX: a price-median rule, see section 3. Imports 120 kWh and exports 120 kWh. |
| qmix | B | **not run** | n/a | n/a | n/a | Trains a new policy inside every `solve()`; no weights in the repo. Not run on purpose. |

**Matched case (extra, not one of the 8 runs).** Copy B reads two inputs through its own `Scenario.overrides` keys: `soc_last` (final SoC) and `bat_cycle` (cycles per day). Setting them to 0.1 (the SoC band minimum, where copy A ends) and 100 (no practical limit) gives cost 8.0461 against 7.3905 for copy A. The remaining gap comes from the objective: copy B's MILP has no price in its objective (`_build_objective`: export weight 1, import weight 1e-6), so it does not move energy to cheap hours.

Constraint check (computed by the script on the returned schedules, not reported by the copies): every run except QMIX A respects the SoC band, battery power limit and grid limit, has an energy-balance residual below 1e-6 kW and never charges and discharges in the same hour. QMIX A has an energy-balance residual of 5.10 kW, a SoC step residual of 13.99 kWh, a battery power 5.0 kW above the limit, and SoC 0.51 kWh below the minimum. Violations the copies report themselves: rule_based B reports `unserved_steps` (0 here); the others report only a status.

## 3. Findings per algorithm

Line similarity is the `difflib` ratio over lines (1.0 = identical); it is under 0.12 for all four, so none of the pairs is a copy-paste duplicate.

### rule_based

- **Same code?** No: 184 vs 266 lines, similarity 0.089. Same greedy rule; same output on the reference site (4.4e-7 kW).
- **Interface.** A: `solve_rule_based(inputs)`, hourly lists, battery from the first `BATTERY` asset, start SoC at band midpoint, `battery_soc` in kWh. B: `RuleBasedDispatch().solve(scenario)`, time step from `cadence_minutes`, SoC kWh, optional thermal controller chained in, reports unserved energy and curtailment, status `INFEASIBLE` when demand is left unserved.
- **Callers.** A: registry (`simulation_runner.py:375-377`, `algorithm_comparison_service.py:43,158`, `counterfactual_service.py:101-125`) and as fallback inside `sac_dispatch.py:534` and `ppo_dispatch.py:197`. B: `experiment_runner.py:1661` (`run_optimization`, default id `rule_based` at line 1119), `comparison_runner.py:279`, and as the fallback of every engine algorithm (`engine.py`, `run_optimization`).
- **Tests.** A: 14 (`test_rule_based.py`). B: 14 in `test_algorithms.py` (includes the abstract base class) and 9 in `test_engine.py` (all `run_optimization`, not rule-based only).

### milp

- **Same code?** No: 305 vs 658 lines, similarity 0.110. **Not the same algorithm.** A is an LP (`scipy.optimize.linprog`, dense matrices) that minimises cost. B is a MILP (`scipy.optimize.milp`, sparse matrices, binary charge/discharge and import/export modes) in the TROEF style: minimises export, final SoC equal to a target, cycle budget, optional ramp limit.
- **Interface.** A: `solve_milp(inputs, initial_soc=None)`; falls back to rule-based with status `fallback`, `infeasible` or `error` instead of raising. B: `MILPDispatch().solve(scenario)`; raises `RuntimeError` when no solution exists; reads `soc_last`, `bat_cycle`, `power_use_factor` from `Scenario.overrides`. Both use kW, 1 h step in this run (B supports other cadences).
- **Callers.** A: registry, `simulation_runner.py:375-377` (also `AlgorithmType.AUTO` resolves to `milp`, line 754), `algorithm_comparison_service.py`, `counterfactual_service.py:111`, and `solve_milp` inside copy A's `mpc.py`. B: `comparison_runner.py:187,284` (including its own rolling loop `_run_rolling_milp`) and `experiment_runner.py:1661`. `comparison_runner.py` builds a `ForecastBundle` without prices.
- **Tests.** A: 13 (`test_milp.py`), plus `test_optimization.py` and `validation/test_sac_validation.py`. B: 2 (`test_milp.py`, a TROEF CSV comparison).

### mpc

- **Same code?** No: 203 vs 101 lines, similarity 0.112. Copy B is a stub: `__init__` checks scipy, `solve()` raises `NotImplementedError`; its docstring says the body "will be ported from" copy A.
- **Interface.** A: `solve_mpc(inputs)`, fixed 24 h window and 4 h control step (module constants), calls `solve_milp` with the end SoC of each accepted slice. B: `MPCDispatch(prediction_window, control_step, solver)`, `metadata()` only.
- **Callers.** A: registry (`simulation_runner.py`, `AlgorithmType.MPC` at line 747), `algorithm_comparison_service.py`, `counterfactual_service.py:112`. B: nothing in the product reaches a working MPC; `experiment_runner.py:1661` with id `mpc` loads the stub, `run_optimization` re-raises `NotImplementedError` (no fallback for that error), and the experiment records an error for that algorithm. `comparison_runner.py` implements its own MPC loop around B's MILP instead.
- **Tests.** A: 13 (`test_mpc.py`). B: none (no test in `packages/ezcross-engine/tests` mentions MPC).

### qmix

- **Same code?** No: 414 vs 593 lines, similarity 0.081. **Different things.** B is a QMIX implementation: per-agent Q-network, monotonic mixing network, replay buffer, target networks, its own multi-agent environment (`ezcross_engine.env`); it trains a new policy on every `solve()` (default 40 episodes, seed 42) and falls back to `district_milp`, then rule-based. A's docstring says it uses pretrained Q-networks; the code does not: it has no weight loading (the only matches for `load_state_dict` are in B), defines `QNetwork` and `QMixingNetwork` but never instantiates them, and `solve_qmix` takes a median-price rule (charge at or below the median import price, discharge above) with a hard-coded 10 kW, `grid_import_kw` equal to the charge power and `grid_export_kw` equal to the discharge power, ignoring PV and load. Its own metadata says `MVP_fallback_heuristic`.
- **Weights.** No `.pt`, `.pth`, `.ckpt` or `.safetensors` file exists in the repo (`code_facts.weight_files_in_repo` is empty). B therefore has no inference-only path: not run, to avoid training a model to fill the gap.
- **Callers.** A: registered as `qmix` and reachable through `algorithm_comparison_service.py` by name; `simulation_runner.py` sends `qmix` to the engine instead (line 61, `_MULTI_BUILDING_ALGORITHMS`). B: `simulation_runner.py` through `district_bridge.py:149`, `experiment_runner.py:1661`, the algorithm catalogue (`ezcross_engine/registry.py`, shown by `engine_registry.py`).
- **Tests.** A: 13 (`test_qmix.py`), all on the heuristic. B: 5 (`test_qmix.py`) and 12 (`test_qmix_env.py`); some `test_qmix.py` cases skip when torch is missing or the run falls back.

## 4. How to re-run

From the repo root, with the backend environment (it holds scipy 1.18.1, torch 2.15.0, gymnasium 1.4.0 and the editable `ezcross-engine`):

```bash
cd backend && uv sync --extra dev && cd ..
uv run --project backend python scripts/compare_algorithm_copies.py
uv run --project backend ruff check scripts/compare_algorithm_copies.py
```

The script rewrites `data/algorithm-copies/reference-site-inputs.json` and `results.json`. Costs, schedules and agreement values reproduce exactly; run times change from run to run. No database or container is needed.

## 5. Limits of the comparison

- One site, one day, 24 steps, one seed. It says nothing about yearly horizons, multiple buildings, thermal assets, EV chargers or other tariffs.
- Run times are wall times of a single script run on one laptop, including copy B's `xarray` build; they are not a benchmark.
- QMIX copy B was not run, so QMIX is compared by code, interface, tests and callers only. QMIX copy A's numbers describe its heuristic, not a trained policy.
- Copy B MPC could not be run (stub). The product also has a third MPC, the rolling loop in `comparison_runner.py`, which this script does not run.
- The matched MILP case changes two of copy B's inputs through its documented override keys; it is a diagnostic, not a like-for-like benchmark of two implementations of one objective.
- Existing test suites were counted, not run. Caller lists come from reading the code (`grep` and file reads), not from runtime traces or production logs.
- Dense matrix size in copy A at 8,760 steps (`np.zeros((2H, 5H))`) is arithmetic from the code (about 6 GB of float64), not measured.
