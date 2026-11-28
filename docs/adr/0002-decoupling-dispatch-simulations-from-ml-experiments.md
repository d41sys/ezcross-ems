# 0002. Decoupling Dispatch Simulations from ML Experiments

DigiRES maintains two distinct aggregate roots for computational workloads: `Simulation` / `EnvironmentRun` for physics-based deterministic dispatch optimization, and `Experiment` for statistical machine learning forecasting, XAI explainability, and model benchmarking.

## Context

DigiRES serves two primary technical workflows:
1. **Energy dispatch planning and sizing**: Sizing PV/BESS, running 8,760h district dispatch with linear/mixed-integer programming (MILP, MPC, greedy heuristics), and computing energy/economic KPIs.
2. **Forecasting and explainable AI**: Training time-series forecasting models (Darts, PyTorch), extracting SHAP feature attributions, and evaluating counterfactual scenarios under EU AI Act compliance.

Early prototypes considered merging these workflows into a single generic "Execution" or "Run" model.

## Decision

We decouple deterministic dispatch simulations from machine learning experiments into separate domain entities, API endpoints, and service pipelines:
- `Simulation` (and `EnvironmentRun`): Lightweight, pure-numerical or Pyomo/HiGHS dispatch solvers with no machine learning runtime dependencies.
- `Experiment`: ML model training/inference, artifact persistence, SHAP explanations, and dataset lineage.

## Consequences

- Keeps the core simulation backend fast and deployable without mandatory GPU/PyTorch runtimes.
- Enables independent evolution of EU AI Act compliance features (AIDecision, ShapExplanation, Counterfactual) without burdening district energy planning queries.
