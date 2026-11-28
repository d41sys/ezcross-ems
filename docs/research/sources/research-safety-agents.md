# Safety, Autonomy, and Operations for LLM Agents in Energy Management Systems (EMS)

## 1. Sources Table

| # | Title | Authors / Organization | Year | Venue | Code URL | What Was Opened |
|---|---|---|---|---|---|---|
| 1 | Regulation (EU) 2024/1689 (EU Artificial Intelligence Act) | European Parliament & Council of the European Union | 2024 | Official Journal of the European Union | N/A (Legal statute) | `artificialintelligenceact.eu`: Annex III(2), Recital 55, Article 14 (Human Oversight), Article 12 (Record-Keeping) |
| 2 | PowerMCP: Open-Source MCP Servers for Power System Software | Power-Agent Team / Harvard PAI (Q. Zhang, S. Black, P. Radatz, et al.) | 2025–2026 | Open-source toolkit / GitHub | https://github.com/Power-Agent/PowerMCP | GitHub repo `Power-Agent/PowerMCP`: `README.md`, `pandapower/panda_mcp.py` |
| 3 | PyPSA MCP: PyPSA Energy Modeling for LLMs | Open Energy Transition (C. Gaete et al.) | 2025–2026 | Open-source package / PyPI | https://github.com/open-energy-transition/pypsa-mcp | GitHub repo `open-energy-transition/pypsa-mcp`: `README.md`, `src/pypsamcp/tools/simulation.py` |
| 4 | EnergyPlus-MCP: A Model-Context-Protocol Server for AI-Driven Building Energy Modeling | H. Li, Y. Xu, T. Hong (Lawrence Berkeley National Laboratory) | 2025 | SoftwareX, Vol. 32, p. 102511 | https://github.com/LBNL-ETA/EnergyPlus-MCP | GitHub repo `LBNL-ETA/EnergyPlus-MCP`: `README.md`, `energyplus_mcp_server/energyplus_tools.py` |
| 5 | Context-Aware Model Predictive Control for Microgrid Energy Management via LLMs (InstructMPC) | R. Wu, J. Ai, T. S. Bartels, T. Li (CUHK Shenzhen & Wharton) | 2025–2026 | arXiv:2512.05876v4 [eess.SY] (Submitted to IEEE) | OpenCEM microgrid testbed integration | arXiv HTML `https://arxiv.org/html/2512.05876v4`: Sec. I, II, III, IV, V |
| 6 | Grid-Agent: An LLM-Powered Multi-Agent System for Power Grid Control | Y. Zhang, A. M. Saber, A. Youssef, D. Kundur (Univ. of Toronto & Concordia Univ.) | 2025 | arXiv:2508.05702v3 [cs.MA] | Closed-source research prototype | arXiv HTML `https://arxiv.org/html/2508.05702v3`: Sec. I, III, IV, V, VI |
| 7 | Hierarchical Reinforcement Learning with Runtime Safety Shielding for Power Grid Operation | G. Malik (Delhi Technological University) | 2026 | arXiv:2604.14032v1 [cs.AI] | Grid2Op-based experimental code | arXiv HTML `https://arxiv.org/html/2604.14032v1`: Sec. I, II, III, IV, V |
| 8 | Risks of Practicing Large Language Models in Smart Grid: Threat Modeling and Validation | J. Li, Y. Yang, J. Sun (IEEE, Univ. Illinois Springfield, Univ. Tennessee Knoxville) | 2024 | arXiv:2405.06237v1 [cs.CR] | https://github.com/jiangnan3/smartgrid-llm | arXiv HTML `https://arxiv.org/html/2405.06237v1`: Sec. I, III, IV, V; GitHub repo |

---

## 2. Per-Source Harness Design Facts

### Source 1: Regulation (EU) 2024/1689 (EU AI Act)
*Official Journal of the European Union, entered into force 2024; high-risk enforcement Dec 2027 / Aug 2028.*

- **Scope & Critical Infrastructure Classification**:
  - Annex III, Point 2 explicitly classifies as **High-Risk AI Systems**:
    > "Critical infrastructure: AI systems intended to be used as safety components in the management and operation of critical digital infrastructure, road traffic, or in the supply of water, gas, heating or electricity."
  - Recital 55 clarifies the rationale:
    > "...since their failure or malfunctioning may put at risk the life and health of persons at large scale and lead to appreciable disruptions in the ordinary conduct of social and economic activities. Safety components of critical infrastructure... are systems used to directly protect the physical integrity of critical infrastructure or the health and safety of persons and property but which are not necessary in order for the system to function."
- **Human Oversight & Autonomy Controls (Article 14)**:
  - High-risk AI systems must implement human-machine interface (HMI) tools ensuring effective oversight during operation (Art. 14(1)).
  - Systems must be engineered to prevent **automation bias** (Art. 14(4)(b)): natural persons overseeing the AI must "remain aware of the possible tendency of automatically relying or over-relying on the output produced by a high-risk AI system."
  - Human operators must have the authority and technical means to "disregard, override or reverse the output" (Art. 14(4)(d)).
  - Systems must incorporate an explicit emergency intervention mechanism (Art. 14(4)(e)):
    > "...to intervene in the operation of the high-risk AI system or interrupt the system through a ‘stop’ button or a similar procedure that allows the system to come to a halt in a safe state."
- **Traceability & Audit Logging (Article 12)**:
  - Art. 12(1) mandates automatic recording of events (logs) over the entire lifetime of the system.
  - Logging must record system state, reference datasets checked, input queries, and identification of human operators who verified results (Art. 12(2)–(3)) to enable post-market monitoring and anomaly detection.

---

### Source 2: PowerMCP
*Power-Agent Team / Harvard PAI, 2025–2026. GitHub: `Power-Agent/PowerMCP`.*

- **Tools Provided**:
  - Exposes standardized MCP servers wrapping power software: `pandapower`, `PyPSA`, `OpenDSS`, `PSS/E`, `PSLF`, `PowerFactory`, `PSCAD`, `LTSpice`, `GenX`, `HOPE`.
  - In `pandapower/panda_mcp.py`:
    - `audit_network()`: Deterministic topological/structural validation without running numerical power flow.
    - `load_network(file_path)`: Network loader protected by path containment (`checked_path`, `PathNotAllowed`).
    - `run_power_flow(algorithm='nr', ...)`: AC power flow calculation returning convergence flag and element results.
    - `validate_operating_point(voltage_min_pu, voltage_max_pu, line_loading_limit_percent, trafo_loading_limit_percent)`: Deterministic physical constraint checker.
    - `run_contingency_analysis(contingency_type='N-1', ...)`: N-1 / N-2 contingency solver testing line/transformer outages.
- **Physical Integration & Intermediate Representation**:
  - Uses **PowerIO IR Generation 2** (`"schema": "pio-ir"`, `"version": 2`) as the exchange format across all engines:
    > "Its parse tool returns serialized PowerIO IR generation 2... a typed module carrying the electrical value, its provenance and its diagnostics. Every other server here consumes that document... PowerMCP itself never re-parses, re-validates, or recomputes what PowerIO states; it routes a declared value to a consumer that accepts it..." (`PowerMCP/README.md`)
  - Supports atomic batch what-if edits via `edits` parameter before passing to a solver (`set_load_active_power`, `set_branch_in_service`, `set_generator_voltage_magnitude`).
- **Validation & Physics Checks**:
  - `validate_operating_point` does not alter state; it inspects the latest converged power flow (`res_bus`, `res_line`, `res_trafo`):
    - Returns verdict: `"ok"` (no element within 5% of limit), `"warning"` (within 5% of thermal/voltage limits, triggers `near_limit_codes`), or `"error"` (violations found).
- **Failure Modes & Sandboxing**:
  - Solvers reject multiconductor/unbalanced distribution networks unless explicit lowering (`to_balanced=True`) is performed.
  - Filesystem access is strictly sandboxed via `POWERIO_MCP_ALLOWED_ROOTS` to prevent directory traversal by LLM clients.

---

### Source 3: PyPSA MCP
*Open Energy Transition (C. Gaete et al.), 2025–2026. GitHub: `open-energy-transition/pypsa-mcp`.*

- **Tools Provided**:
  - Model management: `create_energy_model`, `list_models`, `delete_model`, `export_model_summary`.
  - Component addition: `add_bus`, `add_generator`, `add_load`, `add_line`, `add_storage`.
  - Time & simulation: `set_snapshots`, `run_powerflow`, `run_simulation`.
- **Harness Loop & Solver Execution**:
  - `run_simulation` (`src/pypsamcp/tools/simulation.py`) supports 8 execution modes: `pf`, `lpf`, `optimize`, `mga` (Modelling to Generate Alternatives), `security_constrained`, `rolling_horizon`, `transmission_expansion_iterative`, `optimize_and_pf`.
  - Solvers supported: `highs`, `glpk`, `gurobi`, `cbc`.
  - Solvers are isolated; standard output is captured via `stdout_to_stderr()` context manager to keep stdio MCP streams clean.
- **Infeasibility Handling & Diagnostics**:
  - Solvers return status and termination condition. The harness includes an explicit check:
    ```python
    def _is_infeasible(termination_condition: str) -> bool:
        return termination_condition in ("infeasible", "infeasible_or_unbounded")
    ```
  - When infeasible, `_build_infeasible_response()` clears results so the LLM does not hallucinate from stale data:
    > "Returns clean data instead of stale results from a prior solve... With HiGHS, use load-shedding generators (high marginal_cost VoLL dummy generators on each bus) to identify and quantify infeasible buses/hours." (`src/pypsamcp/tools/simulation.py:126-140`)
- **Extensibility**:
  - Allows injecting programmatic constraint code via `extra_functionality` parameter, compiled into PyPSA's optimization problem via `_build_extra_functionality(code_string)`.

---

### Source 4: EnergyPlus-MCP
*Lawrence Berkeley National Laboratory (H. Li, Y. Xu, T. Hong), SoftwareX Vol. 32, Dec 2025. GitHub: `LBNL-ETA/EnergyPlus-MCP`.*

- **Tools Provided**:
  - 35 tools grouped into 5 categories: Model Config & Loading (9), Model Inspection (9), Model Modification (8), Simulation & Results (4), Server Management (5).
  - Tools include `load_idf_model`, `validate_idf`, `inspect_schedules`, `inspect_people`, `modify_lights`, `change_infiltration_by_mult`, `run_energyplus_simulation`, `create_interactive_plot`, `discover_hvac_loops`.
- **Validation Before Simulation**:
  - `validate_idf` (`energyplus_tools.py:459-520`) performs deterministic domain checks before any compute-heavy simulation is executed:
    - Verifies mandatory EnergyPlus objects: `Building`, `Zone`, `SimulationControl`.
    - Detects orphan zones: checks for `Zone` objects with zero associated `BuildingSurface:Detailed` surfaces (`zones_without_surfaces`).
    - Verifies physical consistency: checks that every material referenced in `Construction` layers exists in the `Material` / `Material:NoMass` dictionary.
- **Simulation Feedback Loop & Error Handling**:
  - `run_simulation` (`energyplus_tools.py:2620-2750`) executes EnergyPlus as a subprocess.
  - If simulation fails, the harness automatically locates the output `.err` file (`{stem}.err`), reads the complete error stream, and returns it to the LLM in a structured JSON payload:
    ```python
    error_file = Path(output_directory) / f"{Path(resolved_idf_path).stem}.err"
    # returns {"success": False, "error": str(e), "error_details": error_details}
    ```
- **Security & Sandboxing**:
  - Transport supports stdio or streamable HTTP with mandatory 32+ character bearer tokens (`MCP_TOKENS`). Empty tokens trigger fail-closed startup (`config.py`).
  - Path resolution strictly verifies `.idf` and `.epw` extensions within allowed directories (`path_utils.py`).

---

### Source 5: InstructMPC (Context-Aware MPC for Microgrids via LLMs)
*R. Wu, J. Ai, T. S. Bartels, T. Li, arXiv:2512.05876v4, April 2026.*

- **Harness Architecture (LLM Decoupled from Physical Actuation)**:
  - The LLM **never** issues direct setpoints to inverters or switches.
  - Workflow: Natural-language operator context $c_{t:\mathcal{T}|t}$ (shift handover logs, maintenance schedules, compute cluster job queues) is parsed by the LLM into embedding logits $\mathcal{D}$.
  - A parameterized mapping $g_\theta(\cdot): \mathcal{D} \to \mathcal{W}$ maps logits to forecasted net disturbances $\hat{w}_{t:\mathcal{T}|t}$ bounded by physical limits ($|w| \le W$).
  - A deterministic Model Predictive Control (MPC) quadratic/economic program computes the optimal control sequence $u_{t:\mathcal{T}}^{\text{MPC}}$:
    $$\min_u \sum_{\tau=t}^\mathcal{T} (x_\tau^\top Q x_\tau + u_\tau^\top R u_\tau) + x_{\mathcal{T}+1}^\top P x_{\mathcal{T}+1} \quad \text{s.t.} \quad x_{\tau+1} = A x_\tau + B u_\tau + \hat{w}_{\tau|t}$$
  - Only the first control step $u_t$ is dispatched to the physical plant.
- **Closed-Loop Feedback & Regret Guarantee**:
  - After time step $t$, the true realized disturbance $w_t$ is observed from physical sensors.
  - The harness updates the mapping parameter $\theta$ online using task-aware delayed gradients:
    $$\theta_{t+1} = \Pi_\Theta \left(\theta_t - \eta_t \nabla_\theta L_{t-k+1}(\theta_{t-k+1})\right)$$
  - Proves a cumulative control regret bound of $O(\sqrt{T \log T})$ under linear dynamics.
- **Safety & Robustness Guarantees (Theorem IV.2)**:
  - If operator text is irrelevant, adversarial, or hallucinatory, the framework guarantees that predictions gracefully degrade and converge to an unbiased, safe baseline policy without destabilizing battery SoC or causing constraint violations.
- **Validation**:
  - Deployed and verified on **OpenCEM**, a physical campus microgrid testbed with PV, battery storage (BESS), and compute cluster workloads.

---

### Source 6: Grid-Agent (Multi-Agent System for Power Grid Control)
*Y. Zhang, A. M. Saber, A. Youssef, D. Kundur, arXiv:2508.05702v3, Sept 2025.*

- **Multi-Agent Decomposed Architecture**:
  - Replaces monolithic LLM control with 5 specialized cooperating agents:
    1. *Topology Agent*: Parses bus/line state, identifies voltage ($\mathcal{V}_{\text{volt}}$), thermal ($\mathcal{V}_{\text{therm}}$), and islanding ($\mathcal{V}_{\text{disc}}$) violations.
    2. *Planner Agent (LLM)*: Formulates a structured multi-step sequence using prioritized industry policies: (1) Reconfiguration $\to$ (2) Battery dispatch $\to$ (3) Load curtailment. Outputs strictly machine-parsable JSON tool calls.
    3. *Executor Agent*: Translates abstract actions into power flow API calls on an isolated sandbox network.
    4. *Validator Agent*: Re-runs AC power flow on the candidate state to verify whether target violations were cleared and whether secondary violations were triggered.
    5. *Summarizer Agent*: Generates human-readable audit explanations and saves execution traces into fine-tuning datasets.
- **Sandboxing & Automated Rollback Mechanism (Sec. IV-D)**:
  - *Proactive Execution Check*: Verifies syntax and forward power flow convergence before modifying sandbox state.
  - *Post-Hoc State Assessment*: Validates that no bus voltage drops below $V_{\min}$ (0.95 p.u.) or exceeds $V_{\max}$ (1.05 p.u.), and no line exceeds $I_{\max}$.
  - *Monotonic Progress Guarantee & Rollback*:
    > "An automated rollback mechanism is triggered if the Validator determines that a plan has failed to improve or has worsened the grid state. This mechanism reverts the sandboxed network to its state before the failed attempt, ensuring the system only progresses towards a verifiably better solution." (Sec. IV-D)
- **Context Handling for Large Electrical Networks**:
  - Implements **Adaptive Multi-Scale Network Representation** (Sec. IV-C): Small grids receive full JSON component serialization; large grids receive a *Semantic Graph Abstraction* focusing only on violated buses and electrically adjacent controllable assets.
- **Evaluations & Reported Failure Modes**:
  - Tested on IEEE 30-bus, CIGRE MV 14-bus, and IEEE 69-bus.
  - Large models (`gemini-2.5-flash`, `gpt-4.1-mini`, `gpt-4.1`) achieved 100% resolution.
  - Smaller models failed significantly (`gpt-4.1-nano` achieved only 44% success, `gemini-2.5-flash-lite` 63%) because they struggled with multi-step reasoning, exceeded token budgets, or systematically refused to utilize load curtailment tools.

---

### Source 7: Runtime Safety Shielding for Power Grid Operation
*G. Malik, arXiv:2604.14032v1, April 2026.*

- **Architectural Separation: Planning vs. Runtime Safety**:
  - The decision agent (RL or LLM) is treated as potentially unaligned, exploratory, or flawed. Safety is **never** delegated to reward penalties or prompt instructions.
  - Two-level architecture:
    1. *High-level Policy*: Proposes candidate action $\tilde{a}_t \in \mathcal{A}$.
    2. *Runtime Safety Shield*: Evaluates candidate action using a deterministic one-step forward AC simulation ($f(s_t, \tilde{a}_t)$) in Grid2Op.
- **Intervention (Veto) Logic**:
  - If predicted line loading exceeds thermal limit ($\max_{\ell} \hat{\rho}_\ell > 1.0$) or causes topological islanding, the shield **vetoes** the action:
    $$a_t = \begin{cases} \tilde{a}_t & \text{if } \tilde{a}_t \in \mathcal{A}_{\text{safe}}(s_t) \\ P(s_t, \tilde{a}_t) & \text{otherwise} \end{cases}$$
  - The projection operator $P(s_t, \tilde{a}_t) = \arg\min_{a \in \mathcal{A}_{\text{safe}}} \|a - \tilde{a}_t\|_0$ finds the minimal-deviation safe fallback action.
- **Zero-Shot Transfer Without Retraining**:
  - Because safety is enforced as a runtime architectural invariant rather than learned weights, policies trained on small networks (Case14) were deployed zero-shot onto the 118-bus ICAPS 2021 transmission grid, achieving an average episode length of 190.2/200 steps with peak line loading of 0.84 and only 0.1 vetoes per episode.
- **Failure Mode of Pure RL / Unshielded Control**:
  - Flat unshielded policies suffered catastrophic grid collapse within 50 steps under forced line outages (peak loading $\rho = 1.21$), whereas the shielded controller survived 200/200 steps ($\rho = 0.85$).

---

### Source 8: Risks of Practicing LLMs in Smart Grid
*J. Li, Y. Yang, J. Sun, arXiv:2405.06237v1, May 2024. Code: `github.com/jiangnan3/smartgrid-llm`.*

- **Threat Modeling for Critical Energy Infrastructure**:
  - Examines attack vectors against LLMs deployed in smart grids, categorized into two primary threat models:
    1. *Bad Data Injection (Prompt Injection via Operational Telemetry/Reports)*:
       - Outside attackers inject adversarial instructions through public reporting interfaces or unvalidated operational feeds (customer outage messages, social sensor streams, maintenance tickets).
       - In empirical testing on real renewable incident datasets with GPT-3.5 and GPT-4, malicious injection dropped incident classification accuracy from **93.8% down to 43.4%** (precision dropped to 45.4%, F1 dropped to 60.1%).
    2. *Domain Knowledge Extraction (Confidentiality Breach)*:
       - Internal or external adversaries query the LLM to extract sensitive grid topologies, asset ratings, or Advanced Metering Infrastructure (AMI) customer data contained in the system prompt or RAG vector base.
       - Direct queries were blocked, but jailbreaking/roleplay prompts caused both GPT-3.5 and GPT-4 to leak confidential utility data.
- **Implications for EMS Harness Design**:
  - Operational telemetry and user text **must never** be passed raw into LLM prompts without sanitization.
  - LLM outputs must never bypass independent validation layers: an attacker who injects a deceptive prompt into a maintenance ticket could otherwise trigger unauthorized breaker operations or load shedding.

---

## 3. Recurring Patterns vs. Differences from Coding-Agent Harnesses

### A. Recurring Patterns Across Energy / EMS Agent Harnesses
1. **Strict Decoupling of Semantic Reasoning from Physical Actuation**:
   In every viable harness (InstructMPC, Grid-Agent, Malik Safety Shield), the LLM **never directly controls inverters, breakers, or generators**. The LLM operates as an advisor, parameter proposer, or disturbance forecaster. Real-time setpoints are calculated or filtered by deterministic solvers (MPC, AC-OPF, forward power flow).
2. **Deterministic Multi-Stage Validation ("Defense-in-Depth")**:
   Validation occurs in three sequential gates:
   - *Gate 1 (Static/Syntax validation)*: Checks parameter bounds, component existence, and graph connectivity (`audit_network` in PowerMCP, `validate_idf` in EnergyPlus-MCP).
   - *Gate 2 (Forward Simulation in Sandbox)*: Executes AC power flow or thermal simulation on a cloned copy of the network (Grid-Agent Executor, Grid2Op forward step).
   - *Gate 3 (Operational Constraint Verification)*: Evaluates voltage ($0.95 \le V \le 1.05$ p.u.), line loading ($\le 100\%$), and battery SoC. If violated, an automated **rollback** or **shield veto** replaces the action with a safe fallback.
3. **Structured Infeasibility & Error Feedback**:
   Solvers frequently fail to converge or find feasible solutions. Robust harnesses (PyPSA-MCP, EnergyPlus-MCP) catch solver termination codes (`infeasible`, `diverged`) and simulation error logs (`.err` files), sanitize them, and provide actionable diagnosis (e.g. suggesting VoLL load-shedding slack generators) rather than leaving the agent with stale memory.
4. **Adaptive Context & Multi-Scale Graph Compression**:
   Energy networks have thousands of nodes and 8,760 annual snapshot hours. Harnesses compress state either by time aggregation (`set_snapshots`), by extracting localized semantic subgraphs centered on violated buses (Grid-Agent), or by compiling inputs into intermediate representations (`PowerIO IR Gen 2`).
5. **Traceability, Logging, and Auditability**:
   Mandated both by engineering needs and statutory requirements (EU AI Act Art. 12 & 14): every prompt, solver run, constraint check, and human operator override must be logged in immutable records.

### B. What is Explicitly Different from a Coding-Agent Harness (Pi, omp, Claude Code)

| Dimension | Coding Agent Harness (e.g., Pi, omp) | Energy / EMS Agent Harness (e.g., ezcross-ems) |
|---|---|---|
| **Actuation Target** | Virtual text/files (code, markdown, git trees). | Physical cyber-physical systems (batteries, grid interconnection, HVAC, inverters). |
| **Blast Radius of Bad Output** | Broken build, failing test, dirty git branch (cost: developer time, easily reverted via `git checkout`). | Equipment damage (transformer thermal overload, battery degradation), grid violation, blackout, regulatory fine, physical safety hazard. |
| **Validation Mechanism** | Linters, typecheckers, unit tests (`tsc`, `pytest`). | Physical laws (Kirchhoff's laws, AC power flow non-linear equations, thermodynamics, solver dual feasibility). |
| **Safety Interventions** | None or simple command allowlists (blocking `rm -rf`, prompt warnings). | **Hard runtime shields & control barrier functions**: deterministic vetoes that reject unsafe outputs regardless of agent confidence. |
| **Rollback Semantics** | Reverting a git commit or unlinking a file is discrete and deterministic. | Physical systems cannot be "rolled back" once energy is discharged or a breaker trips; rollback must occur in a **digital twin sandbox before physical dispatch**. |
| **Time Dynamics** | Asynchronous, turn-based; agent can think for 60 seconds while user waits. | Hard real-time constraints: rolling-horizon 15-minute dispatch, 5-minute primary frequency response, or 1-second emergency violation resolution. |
| **Regulatory Burden** | Minimal (standard copyright and software licenses). | **EU AI Act Annex III(2) High-Risk classification**: strict legal liability, mandatory human oversight (Art. 14 'stop' button), automated lifetime logging (Art. 12), and conformity assessments. |
| **Failure Modes** | Hallucinated imports, off-by-one errors, infinite loops. | Hallucinated capacity, solver infeasibility, voltage collapse, cascading line trips, prompt-injected fake outage reports. |

---

## 4. Gaps and Open Questions for ezcross-ems

1. **Autonomy Level Boundary for Celery Jobs**:
   - For ezcross-ems (FastAPI backend + Celery worker queues): Should Celery execute day-ahead dispatch automatically while requiring human confirmation for intra-day real-time battery overrides?
   - *Design need*: Implement autonomy levels: Level 1 (Read-only Advisor / Explain), Level 2 (Shadow Optimization / Digital Twin Only), Level 3 (Human-in-the-loop approval before dispatch API call), Level 4 (Autonomous dispatch with hard deterministic shield veto).
2. **Infeasibility Fallback Strategy in Celery Tasks**:
   - When an optimization job (e.g. PyPSA or HiGHS LP dispatch) returns `infeasible`, how should the Celery task fail?
   - *Design need*: Adopt PyPSA-MCP's pattern: inject high-cost dummy load-shedding slack variables (Value of Lost Load, VoLL) to guarantee mathematical feasibility, and return an explicit Slack Usage Alert to the agent and operator.
3. **EU AI Act Compliance Architecture**:
   - If ezcross-ems controls multi-energy sites connected to the public electricity grid, it may fall under Annex III point 2 as a safety/management component.
   - *Design need*: Build an immutable audit trail database (PostgreSQL/TimescaleDB) logging every LLM reasoning step, solver constraint report, and human operator intervention, accompanied by an instantaneous emergency halt ("safe hold" battery idle mode).
4. **Prompt Injection Guardrails on Site Telemetry & External Logs**:
   - Following Li et al. (2024), unstructured texts (maintenance notes, weather alerts, dynamic energy tariff RSS feeds) must be treated as untrusted inputs.
   - *Design need*: Text sanitization and isolation layers before prompts reach the LLM, ensuring numerical telemetry (power meters, state of charge) is injected through structured typed schemas (e.g. Pydantic models), never mixed into free-form system prompt injections.
5. **Tool Wrapper Standard for ezcross-ems**:
   - Should ezcross-ems expose its forecasting and dispatch modules as MCP tools using FastMCP?
   - *Finding*: Adopting the FastMCP pattern (seen in `pypsa-mcp` and `EnergyPlus-MCP`) with Pydantic validation allows ezcross-ems to serve as both an internal microservice and an MCP server for external LLM orchestrators.
