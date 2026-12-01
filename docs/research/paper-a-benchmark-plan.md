# Paper A (deferred): multi-market DA → RT EMS benchmark

Status: parked 2026-10-07; Paper B (EMS agent harness) goes first and uses this benchmark's environments as its evaluation bed.
Target venue: NeurIPS Datasets & Benchmarks track (ICORE2026 A* conference; D&B is a separate track).

## Contribution
Open benchmark for multi-asset, multi-market energy management across a day-ahead commitment and real-time recourse, on DigiRES demo-site data. Gap vs existing benchmarks: CityLearn has no market products, Grid2Op is TSO topology control, ProOPF (ICML 2026) covers only OPF modelling.

## Scope source
- Authoritative: DigiRES per-site demo use cases (proposal WP5, lines 1491–1530; the lab's problem statement (not published)). The IoE reports KPI-vs-baseline on these.
- MetaLearn `scripts/runs/use_cases.json` is self-described as "Editable placeholders, not validated against the dataset" (the lab's problem statement (not published)). Map its operating modes onto the WP5 use cases; never use it as the scope.
- The 5 UI presets (`docs/superpowers/specs/2026-08-31-usecase-first-experiments-landing-design.md`) are a UI convenience, not benchmark scope.

## Oracle and references
- Ceiling J*: joint DA + RT perfect-foresight MILP, per use case. Needed so methods committing different DA schedules share one ceiling.
- MetaLearn Expert (`expert_agent.py:1,344`) optimises RT against a committed DA schedule: keep it as the "best RT recourse given DA" reference, not as J*.
- Baselines: BAU, rule-based, Myopic, PPO (MetaLearn); Innova-like (rule engine, DA + tariff response) and Centrica-like (BESS FCR-only) reconstructed from `docs/research/ems-landscape.md:38–39`. No partner operating logs are available.

## Reproducibility requirements
- Open-solver path (HiGHS or OR-Tools) for oracle and baselines; Gurobi optional. Expert and the bilevel DA aggregator currently need `gurobipy`.
- Fixed data splits, seeds, data hashes, pinned environment; statistical reporting (mean ± CI over seeds).
- Release only data the partners clear (open question 1 in the lab's problem statement (not published)).

## Metrics
% of J* captured, `ImbalanceVolume`, constraint violations, battery cycles/degradation, compute time vs number of assets.

## Open
1. Obtain WP5 use-case text and map each to assets × markets.
2. Data-release permission per site.
