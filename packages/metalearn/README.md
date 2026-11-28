# metalearn

Single home of the TU/e MetaLearn research code, consolidated on 2026-10-07 from `Korea:~/thbh-research/MetaLearn` (snapshot of 2026-09-29). Replaces the former `backend/MetaLearnCop` copy.

## Layout
- `metalearn/` — package
  - `metalearn.py`, `building.py`, `data.py`, … — CityLearn-derived `MetaLearnEnv`
  - `agent/da_agent.py` — single-level day-ahead agent (baseline / price-optimal bidding)
  - `agent/dayahead_agent_gurobi.py` — bilevel (MPEC/KKT) day-ahead aggregator; used by the backend `metalearn_aggregator_service`. Carried over from `MetaLearnCop`; absent from the server snapshot.
  - `agent/expert_agent.py`, `agent/myopic_agent.py`, `agent/bauagent.py` — real-time baselines
  - `agent/moe_ppo.py`, `workflow.py` — PPO / MoE-PPO training and evaluation (`rl` extra)
  - `agent/maddpg.py` — legacy; needs `citylearn`, not a declared dependency
  - `env/aggregator_env.py` — real-time aggregator Gymnasium env
- `scripts/` — `main.py` (train/evaluate DRL), `main_expert.py`, `main_myopic.py`, `runs/use_cases.json`
- `data/` — datasets resolved by `metalearn.data` relative to this directory. No dataset is shipped in this repo: copy `datasets/metalearn_data_15` and `misc` in locally to run MetaLearn.
  - `metalearn_data_15` was migrated to the 2026-09 format the current env requires: building CSVs gained a `minute` column (0/15/30/45, derived from the 4-rows-per-hour layout) and `pricing.csv` gained `intraday_pricing` (= `electricity_pricing`; the intraday market limit is 0 in all current workflows, so the value is unused). The bilevel aggregator gives the same objective as the old `MetaLearnCop` copy on this dataset (1 building, 48 steps: €4.935878, OPTIMAL).

## Use
```bash
cd backend && uv sync                      # installs metalearn (editable)
cd packages/metalearn/scripts && uv run --project ../../../backend python main.py --use-case 1 --operating-mode ImbalanceVolume
```
Requires a Gurobi licence (`GRB_LICENSE_FILE` or WLS variables; see `backend/app/core/config.py`).

## Rules
Research code owned by the MetaLearn authors. Behavioural changes go through them; formatting and lint are not enforced here.
