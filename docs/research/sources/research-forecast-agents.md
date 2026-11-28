# Research Report: Agentic Time-Series Forecasting & EMS Harness Design

## 1. Sources Table

| # | Title | Authors / Org | Year | Venue | Code URL | What Was Opened |
|---|---|---|---|---|---|---|
| 1 | **TimeCopilot: The GenAI Forecasting Agent** | Azul Garza, Renée Rosillo | 2025 | NeurIPS 2025 Workshop (BERT2S) / arXiv:2509.00616v3 | [GitHub: TimeCopilot/timecopilot](https://github.com/TimeCopilot/timecopilot) | arXiv HTML (`2509.00616`), repo files: `timecopilot/__init__.py`, `timecopilot/agent.py`, `timecopilot/forecaster.py`, `pyproject.toml`, `README.md` |
| 2 | **OpenSTEF: Open Short-Term Energy Forecasting (v4.0)** | Contributors to OpenSTEF / LF Energy (Alliander N.V.) | 2025–2026 | Linux Foundation Energy / Open Source Framework | [GitHub: OpenSTEF/openstef](https://github.com/OpenSTEF/openstef), [openstef-reference](https://github.com/OpenSTEF/openstef-reference) | Repo files: `packages/openstef-beam/src/openstef_beam/__init__.py`, `packages/openstef-beam/pyproject.toml`, PR #710 diff (`RestrictedHorizonVersionedTimeSeries`, `BacktestPipeline`), PR #771 diff (`openstef-meta`, `liander_2024_ensemble.py`), `README.md` |
| 3 | **FLAIRR-TS: Forecasting LLM-Agents with Iterative Refinement and Retrieval for Time Series** | Gunjan Jalori, Preetika Verma, Sercan Ö. Arık (Google, CMU) | 2025 | Findings of EMNLP 2025 / arXiv:2508.19279v1 | [ACL Anthology: 2025.findings-emnlp.834](https://aclanthology.org/2025.findings-emnlp.834) | arXiv HTML (`2508.19279v1`), Algorithm 1, Sections 1–5, Tables 1–2 |
| 4 | **Bridging the Last Mile of Time Series Forecasting with LLM Agents** | Yuhua Liao, Zetian Wang, Qiangqiang Nie, Zhenhua Zhang (Trip.com Group) | 2026 | arXiv:2606.02497v1 (target ICML) | Research prototype (smolagents-based) | arXiv HTML (`2606.02497v1`), Sections 1–5, Tables 1–4, Figures 1–4 |
| 5 | **LLMs for Agentic Home Energy Management** | Sokipriala Jonah (Coventry University) | 2026 | arXiv:2607.04569v1 | [GitHub: sokistar24/ecohome-energy-agent](https://github.com/sokistar24/ecohome-energy-agent) | arXiv HTML (`2607.04569v1`), Sections I–VI, Tables I–III, Equations (1)–(5) |
| 6 | **LLM-Agent-Based Renewable Energy Forecasting Using Edge and IoT Data: A Review of Solar, Wind, Weather, and Grid-Aware Decision Support** | Pavan Manjunath, Thomas Pruefer | 2026 | arXiv:2605.25141v1 | Literature Review & Taxonomy | arXiv HTML (`2605.25141v1`), Sections I–XI, Table I, Taxonomy Section VI |
| 7 | **TimeART: Towards Agentic Time Series Reasoning via Tool-Augmentation** | Xingjian Wu, Junkai Lu, Zhengyu Li, Xiangfei Qiu, Jilin Hu, Chenjuan Guo, Christian S. Jensen, Bin Yang (East China Normal Univ, Aalborg Univ) | 2026 | arXiv:2601.13653v1 (target ICML) | [alphaXiv: 2601.13653](https://www.alphaxiv.org/abs/2601.13653) | arXiv HTML (`2601.13653v1`), Sections 1–3, Figures 1–4, Equations (1)–(7) |
| 8 | **Empowering Time Series Forecasting with LLM-Agents (DCATS)** | Chin-Chia Michael Yeh, Vivian Lai, Uday Singh Saini, Xiran Fan, Yujie Fan, Junpeng Wang, Xin Dai, Yan Zheng (Visa Research) | 2025 | IEEE BigData 2025 / arXiv:2508.04231v2 | [Sites: ts-agent](https://sites.google.com/view/ts-agent) | arXiv HTML (`2508.04231v2`), Sections 1–3, Figures 1–10 |

---

## 2. Per-Source Harness Design Facts

### Source 1: TimeCopilot (Garza & Rosillo, 2025)
*Opened: arXiv:2509.00616v3 and GitHub repo `TimeCopilot/timecopilot` (`agent.py`, `forecaster.py`, `pyproject.toml`)*

- **Tools available to agent**:
  Four core forecasting tools plus plotting:
  1. `tsfeatures_tool`: Computes statistical properties (`acf_features`, `unitroot_kpss`, `entropy`, `trend`, `seasonality`, `hurst`, `stability`) using Nixtla's `tsfeatures`.
  2. `cross_validation_tool`: Runs rolling/expanding window cross-validation across candidate models (e.g., AutoARIMA, SeasonalNaive, Chronos, TimesFM, AutoLGBM) and returns comparative MASE.
  3. `forecast_tool`: Runs production forecast generation for a selected model over horizon `h`.
  4. `detect_anomalies_tool`: Flags anomalies using the selected model's prediction intervals at a specified confidence level (e.g. 95% or 99%).
  5. `plot_tool`: Generates terminal or GUI plots (`series`, `forecast`, `anomalies`, `both`).
  *(Reference: `timecopilot/agent.py:488-538, 854-1065`)*
- **Loop structure**:
  Built on PydanticAI. The system prompt enforces a strict 4-step sequence:
  `Step 1: Time Series Feature Analysis (tsfeatures_tool)` $\rightarrow$ `Step 2: Model Selection and Evaluation (cross_validation_tool)` $\rightarrow$ `Step 3: Final Model Selection and Forecasting (forecast_tool)` $\rightarrow$ `Step 4: Anomaly Detection (detect_anomalies_tool)`.
  *(Reference: `timecopilot/agent.py:495-538`)*
- **Validation & solver feasibility**:
  Output validation hook `@self.forecasting_agent.output_validator` implements hard guardrails:
  ```python
  @self.forecasting_agent.output_validator
  async def validate_best_model(ctx: RunContext[ExperimentDataset], output: ForecastAgentOutput):
      if not output.is_better_than_seasonal_naive:
          raise ModelRetry("The selected model is not better than the seasonal naive model. Please try again with a different model...")
  ```
  *(Reference: `timecopilot/agent.py:1068-1077`)*
- **Data handling & leakage prevention**:
  - `MultiModelForecasterMixin.cross_validation` enforces strict rolling/expanding window splits (`n_windows`, `step_size`, `h`) with temporal alignment (`ds` column).
  - Raw series are converted to JSON summaries or feature vectors; numerical operations stay inside compiled C/Python backends (StatsForecast, NeuralForecast, PyTorch).
- **Uncertainty & calibration**:
  Outputs quantiles (`quantiles=[0.1, 0.5, 0.9]`) and prediction intervals (`level=[80, 95]`). Implements `MedianEnsemble` with isotonic regression (`Barlow & Brunk, 1972`) to enforce monotonic quantiles across heterogeneous foundation models. Evaluated via CRPS (Continuous Ranked Probability Score) on GIFT-Eval.
  *(Reference: Section 3.1 & `timecopilot/forecaster.py:126-170`)*
- **Reported failure modes**:
  - LLMs hallucinating numerical values if asked to generate forecasts directly in text (prevented by delegating numerical output generation strictly to `TimeCopilotForecaster`).
  - Model selection traps: Complex foundation models failing to outperform simple seasonal baselines on regular series.

---

### Source 2: OpenSTEF (LF Energy / Alliander N.V., 2025–2026)
*Opened: GitHub repo `OpenSTEF/openstef` (`packages/openstef-beam`, `packages/openstef-meta`, PR #710, PR #771)*

- **Pipeline structure driven by agents**:
  Monorepo decoupled into:
  - `openstef-core`: Data types (`LeadTime`, `Quantile / Q`), base configs, dataset abstractions.
  - `openstef-models`: Feature engineering, XGBoost, LightGBM, GBLinear, Chronos-2, MLflow tracking.
  - `openstef-beam`: Backtesting, Evaluation, Analysis, and Metrics.
  - `openstef-meta`: Ensembling (`learned_weights`, `stacking`, `rules`), combiners, and operational presets.
  *(Reference: `packages/openstef-beam/pyproject.toml`, `packages/openstef-meta/pyproject.toml`)*
- **Data leakage prevention (Versioned Time Series)**:
  OpenSTEF implements dual-timestamp handling via `RestrictedHorizonVersionedTimeSeries` and `VersionedTimeSeriesDataset`:
  ```python
  # PR #710: packages/openstef-beam/src/openstef_beam/backtesting/restricted_horizon_timeseries.py
  def get_window(self, start: datetime, end: datetime, available_before: datetime):
      return self.dataset.filter_by_range(start=start, end=end).select_version(available_before=available_before)
  ```
  In operational energy systems, Numerical Weather Predictions (NWP) arrive in periodic runs (e.g. 00:00, 06:00, 12:00 UTC) and smart meters have ingestion latencies. Filtering by `available_before <= simulation_timestamp` strictly prevents lookahead leakage during backtesting.
- **Validation & operational safeguards**:
  - `StrictExecutionCallback`: Halts execution if constraints are broken.
  - `FlatlinerDetectedError`: Detects frozen/stuck SCADA telemetry before fitting or inference.
  - Coverage gates: `predict_context_min_coverage=0.5`, `training_context_min_coverage=0.5` reject data windows with excessive missing values.
  *(Reference: `openstef_beam/benchmarking/callbacks/strict_execution_callback.py`, `examples/benchmarks/liander_2024_ensemble.py:104-112`)*
- **Lead time and uncertainty handling**:
  - Lead-time specific evaluation: evaluates degradation across lead times from `PT1H` to `PT36H` or `PT48H`.
  - Probabilistic quantiles: `PREDICTION_QUANTILES = [Q(0.05), Q(0.1), Q(0.3), Q(0.5), Q(0.7), Q(0.9), Q(0.95)]`.
  - Calibration: `isotonic_calibration_example.py` applies windowed isotonic quantile calibration to ensure quantile monotonicity and empirical coverage.

---

### Source 3: FLAIRR-TS (Jalori, Verma, Arık / Google Cloud, EMNLP 2025)
*Opened: arXiv:2508.19279v1 / Findings of EMNLP 2025*

- **Harness architecture**:
  Three collaborating agents in a test-time optimization loop:
  1. *Retrieval Agent ($R$)*: Queries historical database $X_{\text{HistDB}} = X_{1:t-L-1}$ using sliding windows. Identifies top-$M$ analogous historical segments via Pearson correlation against current context $X_{\text{Ctx}} = X_{t-L:t}$.
  2. *Forecaster Agent ($F$)*: Generates forecast candidate $\hat{X}_{\text{cand}}$ conditioned on prompt $P_{\text{curr}}$ and augmented context $C_{\text{aug}} = \textsc{AugmentContext}(X_{\text{Ctx}}, S_{\text{retr}})$.
  3. *Refiner Agent ($R_{\text{ref}}$)*: Meta-optimizer tracking the full session trajectory $\{(P^{(i)}, \text{mae}^{(i)})\}_{i=0}^{k-1}$. Emits prompt modification $P_{\text{next}}$ or a `done_signal`.
  *(Reference: Section 2.1–2.2, Algorithm 1)*
- **Validation & feedback loop**:
  - Evaluates forecast candidate $\hat{X}_{\text{cand}}$ against recent ground truth: $\text{mae}_{\text{curr}} = \textsc{CalculateMAE}(\hat{X}_{\text{cand}}, X_{t:t+H})$.
  - Stop condition: Terminate early if error reduction falls below $\tau_{\text{stop}}$ (e.g. 5% reduction); otherwise fallback to $P_{\text{best}}$ after $N_{\text{iter}}$.
- **Leakage prevention**:
  Historical retrieval strictly bounded: $X_{\text{HistDB}} \leftarrow X_{1:t-L-1}$ to prevent overlap with the prediction context window. Evaluation conducted on 2025 data post-dating LLM knowledge cut-off.
  *(Reference: Algorithm 1 line 4, Section 3)*
- **Reported failure modes**:
  - *Analogue-retrieval collapse*: When no semantically similar historical patterns exist (regime shifts, extreme weather, novel grid topologies), retrieval introduces noise and the refinement loop compounds errors.
  - *Numerical fidelity limits*: "LLMs exhibit limited precision on long or out-of-range sequences, and might hallucinate trends under noise or scale shifts."
  - *Inference cost*: Iterative multi-turn prompting per forecast timestep causes high latency and token cost, making pure LLM generation prohibitive for real-time control.
  *(Reference: Section 5 Limitations)*

---

### Source 4: Bridging the Last Mile of Time Series Forecasting (Liao et al., 2026)
*Opened: arXiv:2606.02497v1*

- **The Last-Mile Formulation**:
  Defines the separation between numerical forecasting models and agent reasoning:
  - Numerical backbone (TimesFM, Prophet, LightGBM) produces statistically plausible baseline: $F_{\text{base}} = \mathcal{F}(X_{1:T})$.
  - Agent does *not* generate numbers from scratch. It contextually edits $F_{\text{base}}$ to account for exogenous business/operational context (events, outages, tariffs, calendar shifts).
  *(Reference: Section 1 & Section 3, Equations 1–4)*
- **Unified Forecast Workspace ($W_t$)**:
  A tabular state preserving structural invariants:
  $$W_t = (X_{1:T}, F_{\text{base}}, F_t, E_t, A_t)$$
  Columns: `ds` (timestamp), `y` (historical actuals, immutable), `y_baseline` (immutable baseline), `y_final` (editable forecast).
  *(Reference: Section 4.2, Table 1)*
- **Constrained revision actions ($\mathcal{A}_{\text{valid}}$)**:
  Agent can only edit $y_{\text{final}}$ via checked atomic operations:
  1. `Initialize`: copy `y_baseline` to `y_final`.
  2. `Range transform`: multiply, add, or clip over $[t_{\text{start}}, t_{\text{end}}]$.
  3. `Point override`: replace `y_final` on explicit target timestamps.
  4. `Revisions merge`: apply list of decomposed revisions.
  Invariants enforced: Historical observations and baseline cannot be overwritten; revisions outside the forecast horizon or conflicting edits are rejected.
  *(Reference: Section 4.3, Table 2)*
- **Long-horizon handling (Map-Reduce)**:
  Main agent identifies event windows across the horizon and dispatches local read-only reasoners per event window. Local reasoners propose structured revisions, which are aggregated and validated before touching the workspace.
  *(Reference: Section 4.5, Figure 2)*
- **Memory & post-hoc reflection**:
  When actuals $y$ materialize, a reflection loop compares outcomes against $y_{\text{baseline}}$ and $y_{\text{final}}$, recording calibration lessons in a persistent memory bank queried in future runs.
  *(Reference: Section 4.6)*

---

### Source 5: LLMs for Agentic Home Energy Management (Jonah, 2026)
*Opened: arXiv:2607.04569v1 and GitHub repo `sokistar24/ecohome-energy-agent`*

- **Tools available to agent**:
  1. `Electricity price retrieval`: Fetches 48 half-hourly import/export slots from Octopus Agile API.
  2. `Weather forecast retrieval`: Fetches temperature, cloud cover, global horizontal irradiance from Open-Meteo.
  3. `PV generation prediction`: Converts forecast irradiance and temperature into 48 half-hourly kW generation estimates.
  4. `Cheapest-window computation`: Python utility computing lowest-cost slots for required duration (offloading slot arithmetic from the LLM).
  5. `Appliance scheduling`: Commits device start slot after boundary validation.
  6. `Infeasibility reporting`: Formally records that constraints cannot be satisfied.
  *(Reference: Section III-B)*
- **Validation & MILP oracle**:
  Evaluates agent against exact Mixed-Integer Linear Program (PuLP / CBC solver) optimizing net cost under PV self-consumption and battery/power constraints:
  $$J = \sum_{t=0}^{T-1} \left[ C_t (L_t + B_t - \hat{G}_t)^+ - F (\hat{G}_t - L_t - B_t)^+ \right]$$
  Subject to: completion within horizon, calendar deadlines, and household power cap $\sum_a P_a u_{a,t} \le P^{\text{cap}}$.
  *(Reference: Section IV-B–IV-C, Equations 1–5)*
- **Action interface findings**:
  Native function calling achieved **100%** scheduling success and near-MILP optimality (96.7–98.0% of oracle savings). Text-parsed action interfaces (parsing raw ReAct strings) sharply degraded execution reliability.
  *(Reference: Abstract & Section I-A)*
- **Reported failure modes**:
  - *Conversational short-circuiting*: Agent outputs polite natural-language confirmation ("I have scheduled your EV for tomorrow at 02:00") without making any tool calls. The scheduler never commits.
  - *Silent constraint relaxation*: Under tight deadlines or household power caps, agents greedily pick the cheapest price slot and ignore the power cap unless given explicit conflict-resolution rules.
  - *Infeasibility denial*: Failing to invoke the infeasibility tool and instead fabricating an illegal schedule when constraints cannot be satisfied.
  *(Reference: Section V-C, VI-A)*

---

### Source 6: Renewable Energy Forecasting Review & Taxonomy (Manjunath & Pruefer, 2026)
*Opened: arXiv:2605.25141v1*

- **6-Layer Energy Forecasting Taxonomy**:
  - *Layer 1 (Data Acquisition)*: Real-time IoT/SCADA sensor telemetry, weather APIs, grid status.
  - *Layer 2 (Preprocessing)*: Quality control, outlier filtering, sensor imputation, timezone alignment.
  - *Layer 3 (Feature Engineering)*: Clear-sky index, wind speed components, solar angles, temporal encodings.
  - *Layer 4 (Model Inference)*: Statistical baselines, ML (XGBoost/LightGBM), physics-hybrids, foundation models.
  - *Layer 5 (Uncertainty Estimation)*: Conformal prediction, quantile regression, pinball loss/CRPS.
  - *Layer 6 (LLM Agent Reasoning)*: Operator briefings, grid constraint checks, asymmetric cost-aware dispatch advice.
  *(Reference: Section VI)*
- **Key energy-specific constraints & failures**:
  - *Asymmetric loss functions*: Traditional models minimize symmetric errors (RMSE/MAE). Real power grid balancing has severe asymmetric penalties (under-generation risks blackouts and incurs expensive spinning reserve costs, whereas over-generation incurs curtailment).
  - *Physics bounding*: Solar output is strictly bounded above by the theoretical clear-sky irradiance and inverter capacity; wind power is bounded by the Betz limit and turbine cut-in/cut-out speeds. Pure LLM forecasters hallucinate values outside physical bounds without physical clipping.
  *(Reference: Section VIII, Section IX)*

---

### Source 7: TimeART (Wu et al., 2026)
*Opened: arXiv:2601.13653v1*

- **Tools & Action Space**:
  Integrates 21 atomic analytical tools:
  - Statistical analysis: mean, variance, autocorrelation, trend tests.
  - Signal processing: STL decomposition, wavelet transforms, stationarity checks (ADF, KPSS).
  - Analytical ML tools: lightweight foundation forecaster (LightGTS), foundation anomaly detector (DADA).
  *(Reference: Section 2.1)*
- **Harness rationale**:
  Direct LLM time-series reasoning suffers from two fatal flaws:
  1. *Numerical hallucination*: Inability of tokenized autoregressive models to accurately perform calculations over floating-point sequences.
  2. *Cognitive defect*: Performance collapses as sequence length increases beyond short horizons.
  TimeART solves this by providing atomic computation tools so the LLM acts purely as the reasoning and planning controller, never performing numerical calculations itself.
  *(Reference: Section 1, Figure 1)*
- **Trajectory validation & training**:
  Collected 100k expert ReAct trajectories (TimeToolBench). Trajectories were filtered through multi-LLM consensus verification of intermediate logical chains $(\text{Observation}_{k-1} \rightarrow \text{Thought}_k \rightarrow \text{Action}_k)$.
  *(Reference: Section 2.2, Equations 2–3)*

---

### Source 8: DCATS (Yeh et al., Visa Research, IEEE BigData 2025)
*Opened: arXiv:2508.04231v2*

- **Data-Centric Harness Design**:
  Shifts agent optimization from model architecture tuning to data selection and data cleaning:
  - Agent reasons over domain metadata (geodetic distance, grid/road network topology, historical volume, correlation).
  - Selects optimal sub-datasets and auxiliary sensor streams to enrich training data for downstream models (Linear, MLP, SparseTSF, UltraSTF).
  - Cleaning tool: matrix-profile discord detection automatically purges the top 10% most anomalous historical points prior to fine-tuning.
  *(Reference: Section 1, Section 3.1–3.2)*
- **Loop & Validation**:
  Iterative proposal $\rightarrow$ forecasting module execution $\rightarrow$ validation error feedback (MAE). Refiner agent receives sorted history of past proposals and validation scores, iterating until no proposal beats the best-so-far baseline.
  *(Reference: Section 3.3, Figures 8–10)*

---

## 3. Recurring Patterns & Contrast with Coding-Agent Harnesses

### A. Recurring Patterns Across Forecasting/EMS Agent Harnesses
1. **Delegation of Numerical Computation to Atomic Tools**:
   In every successful system (TimeCopilot, TimeART, EcoHome, Last-Mile), the LLM never generates raw numerical predictions directly into text tokens. Instead, specialized statistical libraries (StatsForecast), ML models (LightGBM), foundation models (TimesFM, Chronos), or solvers (PuLP/CBC) perform the calculations. The agent orchestrates, selects, and parametrizes.
2. **Strict Temporal Boundary & Versioned Data Structures**:
   Preventing lookahead leakage requires dual timestamps (target time vs. publication/availability time, as seen in OpenSTEF's `RestrictedHorizonVersionedTimeSeries` and FLAIRR-TS's bounded historical database).
3. **Hard Guardrails and Mathematical Baselines**:
   Validation is not arbitrary prose:
   - TimeCopilot enforces that any selected model must strictly beat a `SeasonalNaive` baseline via PydanticAI `ModelRetry`.
   - EcoHome validates schedules against mathematical solvers (MILP) and household physical power caps.
   - Last-Mile Agent restricts edits to validated action spaces (`Range transform`, `Point override`) with immutable history.
4. **Analytical Helper Tools to Protect Context**:
   Long time series are never dumped in full into the LLM context. Systems either extract compressed statistical features (`tsfeatures`), compute candidate windows in Python (`cheapest-window computation`), or decompose long horizons into event windows using Map-Reduce.
5. **Calibrated Probabilistic Uncertainty**:
   Operational forecasting requires prediction intervals or quantiles ($Q_{0.05} \dots Q_{0.95}$) rather than point estimates alone. Isotonic regression is used across foundation model ensembles to ensure quantile monotonicity.

### B. Explicit Differences: Forecasting/EMS Harness vs. Coding-Agent Harness

| Architectural Dimension | Coding-Agent Harness (e.g. Pi, omp, SWE-bench) | Energy / Forecasting Agent Harness (ezcross-ems) |
|---|---|---|
| **Primary Artifact** | Code files, diffs, git patches, shell stdout | Tabular time series, forecast arrays, dispatch schedules, JSON control setpoints |
| **Execution Environment** | Sandboxed bash shell, compiler, test runner | Time-series pipelines, numerical optimizers (MILP/LP), power flow / site simulators |
| **Validation Gate** | Unit tests passing, linter clean, exit code 0 | Numerical backtest (MASE/CRPS), baseline hurdle (beats SeasonalNaive), physical constraints (power cap, clear-sky bounds), solver feasibility |
| **Leakage Concept** | Git clean, prompt leakage, train/test contamination | **Lookahead bias / temporal leakage**: Weather forecast run publication times, smart meter latency, immutable historical actuals |
| **Context Handling** | ASTs, file trees, grep hits, code symbols | Statistical feature vectors (`tsfeatures`), rolling window aggregates, seasonal periodicity, Map-Reduce event windows |
| **Failure Modes** | Syntax errors, broken imports, test regressions, infinite loops | **Conversational short-circuiting** (claiming to schedule without tool call), **numerical hallucination**, **silent constraint violation**, **quantile crossing**, **flatlining telemetry** |
| **Autonomy & Safety** | Sandboxed edits, human review on PR | High-stakes physical safety: Infeasibility reporting tool required; hard power caps; asymmetric grid-balancing costs |

---

## 4. Gaps and Open Questions for ezcross-ems

1. **Handling Real-Time Telemetry Lag & Weather Publication Latency**:
   OpenSTEF solves this via `available_before` filters. ezcross-ems must implement versioned time series datasets in its FastAPI/Celery pipeline so that day-ahead PV and load forecasts only consume weather runs actually available at the dispatch cutoff.
2. **Physics-Informed Grounding**:
   Pure foundation models (Chronos-2, TimesFM) do not know inverter clipping thresholds, PV panel tilt geometry, or battery C-rates. Harness tools must clamp predictions using physical domain models (e.g. pvlib clear-sky limits) before passing them to the flexibility optimizer.
3. **Conversational Short-Circuiting Safeguards**:
   As documented in Jonah (2026), agents frequently emit reassuring prose ("I have optimized your battery dispatch") while forgetting to call the scheduling/dispatch tool. ezcross-ems needs deterministic state verification: dispatch plans are only marked valid if emitted by a structured tool call and validated by the backend solver.
4. **Explicit Infeasibility Signalling**:
   When flexibility constraints cannot be satisfied (e.g. EV battery target cannot be reached before departure under the site grid connection limit), the agent must have a dedicated `infeasibility_reporting` action rather than hallucinating an infeasible schedule or silently relaxing constraints.
5. **Asymmetric Grid Penalty Alignment**:
   In energy management, under-forecasting load during peak tariff periods or over-forecasting solar during export curtailment carries asymmetric financial and operational penalties. Harness evaluation must support asymmetric loss metrics (pinball loss, custom financial loss functions) rather than symmetric MAE/RMSE.
