# Research Report: LLM Agent Harnesses for Power Systems and Grid Operations

This report synthesizes empirical findings on large language model (LLM) agent harnesses applied to electric power systems and grid operations (power flow, optimal power flow, contingency analysis, unit commitment, distribution system simulation, and violation resolution). All claims and architectural details derive strictly from primary papers and artifacts opened and verified during this investigation.

---

## 1. Sources Table

| # | Title | Authors / Organization | Year | Venue | Code / Artifact URL | What Was Opened |
|---|---|---|---|---|---|---|
| 1 | **GridMind: LLMs-Powered Agents for Power System Analysis and Operations** | Hongwei Jin, Kibaek Kim, Jonghwan Kwon (Argonne National Laboratory) | 2025 | Proc. SC '25 Workshops / arXiv preprint | [PydanticAI prototype](https://arxiv.org/abs/2509.02494) | arXiv HTML: `https://arxiv.org/html/2509.02494v1` |
| 2 | **From Natural Language to Solver-Ready Power System Optimization: An LLM-Assisted, Validation-in-the-Loop Framework** | Yunkai Hu (USC), Tianqiao Zhao (UT Arlington), Meng Yue (Brookhaven National Lab) | 2025 | arXiv preprint (under review) | [arXiv:2508.08147](https://arxiv.org/abs/2508.08147) | arXiv HTML: `https://arxiv.org/html/2508.08147v1` |
| 3 | **Grid-Orch: An LLM-Powered Orchestrator for Distribution Grid Simulation and Analytics** | Boming Liu, Jin Dong, Jianming Lian (Oak Ridge National Laboratory) | 2026 | arXiv preprint (under review) | [ORNL Grid-Orch MCP](https://arxiv.org/abs/2605.12728) | arXiv HTML: `https://arxiv.org/html/2605.12728v2` |
| 4 | **Grid-Agent: An LLM-Powered Multi-Agent System for Power Grid Control** | Yan Zhang, Ahmad Mohammad Saber, Amr Youssef, Deepa Kundur (Univ. of Toronto, Concordia Univ.) | 2025 | arXiv preprint (under review) | [arXiv:2508.05702](https://arxiv.org/abs/2508.05702) | arXiv HTML: `https://arxiv.org/html/2508.05702v3` |
| 5 | **Enhancing LLMs for Power System Simulations: A Feedback-driven Multi-agent Framework** | Mengshuo Jia, Zeyu Cui, Gabriela Hug (ETH Zurich) | 2025 | IEEE Transactions on Smart Grid, vol. 16, no. 6, pp. 5556–5572 | [Daline & MATPOWER Benchmark](https://doi.org/10.1109/TSG.2025.3589114) | arXiv HTML: `https://arxiv.org/html/2411.16707v2` |
| 6 | **X-GridAgent: An LLM-Powered Agentic AI System for Assisting Power Grid Analysis** | Yihan (Logon) Wen, Xin Chen (Texas A&M University) | 2025 | arXiv preprint | [Demonstration Video](https://www.youtube.com/watch?v=JUqpwO6NncY) / [arXiv:2512.20789](https://arxiv.org/abs/2512.20789) | arXiv HTML: `https://arxiv.org/html/2512.20789v1` |
| 7 | **PowerChain: Automating Distribution Grid Analysis with Agentic AI Workflows** | Emmanuel O. Badmus, Peng Sang, Dimitrios Stamoulis, Amritanshu Pandey (Univ. of Vermont, UT Austin) | 2025 | arXiv preprint | [arXiv:2508.17094](https://arxiv.org/abs/2508.17094) | arXiv HTML: `https://arxiv.org/html/2508.17094v1` |

---

## 2. Per-Source Harness Design Facts

---

### Source 1: GridMind (Argonne National Laboratory)
*Reference: Jin, Kim, Kwon (2025), arXiv:2509.02494v1*

#### 1. Architecture & Execution Loop
- **Multi-Agent Coordination:** Composed of four specialized agents: (1) Planner Agent (decomposes user requests into workflow steps), (2) ACOPF Agent (economic scheduling and optimal power flow), (3) Contingency Analysis (CA) Agent (systematic $N-1$ outage evaluation and stress screening), and (4) Agent Coordinator (manages state transfer and diffs).
- **Loop:** Deterministic reason-act-reflect cycle: "parse intent $\to$ plan minimal sequence $\to$ invoke typed function tools $\to$ validate results against tolerances $\to$ narrate findings $\to$ persist session state" (Section 3.1 & 3.2.1).
- **Framework:** Implemented using **PydanticAI** (version $\ge 0.7$).

#### 2. Tools & Simulator/Optimiser Interface
- Reaches the power system deterministically via **pandapower** Python bindings (`runpp` for AC power flow and internal OPF routines).
- Explicit tool registrations:
  - **ACOPF Agent:** `solve_acopf_case(case_name: str)`, `modify_bus_load(bus: int, p_mw: float, q_mvar: float)`, `get_network_status()` (Appendix B.3.1).
  - **CA Agent:** `solve_base_case(case_name: str)`, `run_n1_contingency_analysis()`, `analyze_specific_contingency(element_type: str, element_id: int)`, `get_contingency_status()` (Appendix B.3.2).

#### 3. Output Validation & Physics Checks
- **Schema-Level Enforcement:** Tool inputs and outputs serialize to strict Pydantic models (e.g., `ACOPFSolution`, `BranchLoading`, `SolutionQuality`) (Appendix C).
- **Physical Feasibility Checks:** Post-execution checks verify solver convergence (`solved == True`), active/reactive power balance tolerance ($< 10^{-4}\text{ p.u.}$), voltage bounds ($V_{\min} \le V \le V_{\max}$), and branch thermal limits ($I/I_{\max} \le 100\%$).
- **Anti-Hallucination Policy:** "Every numeric in the narrative maps to a field in a stored tool output object... Never fabricate solver outputs; always call tools for numerical data" (Section 3.2.1).

#### 4. Human-in-the-Loop & Autonomy
- Designed as an expert decision-support assistant operating via CLI/chat. Autonomy is bounded to executing read/solve/what-if actions within the current session sandbox. System parameter alterations (load modifications, line trips) are recorded as non-destructive session diffs.

#### 5. Error Feedback & Recovery
- When solver convergence or physical checks fail: "If validation fails, the agent triggers an automatic recovery path (adjust solver tolerances, fall back to an alternative algorithm, or request clarification)" (Section 3.2.1).

#### 6. Memory & Long Time Series / Context Handling
- **Diff Log & Composite Caching:** Structured in-session state captures the active baseline network plus a chronological diff log (load shifts, outages).
- Contingency results are cached under composite keys: `(case_id + outage_id + diff_hash)`. Sibling agents replay diffs without re-solving untouched layers (Section 3.4).

#### 7. Evaluation & Failure Modes
- **Benchmark:** IEEE 14, 30, 57, 118, and 300-bus test systems. Evaluated across GPT-5, GPT-5-mini, GPT-5-nano, GPT-o3, GPT-o4-mini, and Claude 4 Sonnet.
- **Metrics:** Success rate (100% on case118 across all models for ACOPF), execution time (GPT-o3: 24.6s vs GPT-5: 92.7s for case118 CA), critical line identification consistency.
- **Reported Failure Modes:** Reasoning divergence in smaller models (e.g., GPT-5-mini replaced transmission line index 6 with index 9 in critical line rankings, producing 165% overload rather than 137%); high latency variance in heavy reasoning models.

---

### Source 2: Solver-Ready Power System Optimization (USC / UT Arlington / Brookhaven)
*Reference: Hu, Zhao, Yue (2025), arXiv:2508.08147v1*

#### 1. Architecture & Execution Loop
- **Role Separation:** Explicitly treats the LLM as a **Formulation Generator**, never as a direct numerical solver. "Directly using LLMs to produce solutions often leads to infeasible or suboptimal results, as these models lack the numerical precision and constraint-handling capabilities of established optimization solvers" (Section I).
- **Loop:** Natural Language Scenario $S \to$ Schema-Aware Extraction $\to$ Pre-solve Validation $\to$ MILP Model Compilation (Gurobi Python API) $\to$ Commercial Solver Execution $\to$ Post-solve Feasibility Checks $\to$ Diagnosis & Repair Loop (capped at 5 iterations).

#### 2. Tools & Simulator/Optimiser Interface
- Reaches solvers via programmatic Gurobi Python API (`gurobipy`).
- Synthesizes canonical mixed-integer linear programming (MILP) formulations for Unit Commitment (UC) with binary status $u_{i,t}$, continuous dispatch $p_{i,t}$, startup/shutdown events $v_{i,t}, w_{i,t}$, minimum up/down time constraints, and ramp rates.
- Optional solution-enhancement acceleration: Graph Neural Network (GNN) computes branching priorities for binary variables; lightweight LLM configures branch-and-cut cutting plane separators within a guarded parameter interface (Section IV-A, IV-B).

#### 3. Output Validation & Physics Checks
- **Two-Stage Validation:**
  1. *Pre-solve Data Validation:* Unit conversion checks, array shape/horizon matching, parameter bounds ($P_i^{\min} \le P_i^{\max}$, valid ramp rates).
  2. *Post-solve Physical Validation:* Mathematical checks on reserve margins, capacity coupling ($p_{i,t} \le P_i^{\max} u_{i,t}$), minimum run/down trajectories, and ramp limits.

#### 4. Human-in-the-Loop & Autonomy
- Human operator inputs scenario text and reviews final visual dashboard. Diagnosis and repair loop is autonomous up to the 5-iteration budget.

#### 5. Error Feedback & Infeasibility
- When Gurobi returns `INFEASIBLE` or post-solve validation fails: structured feedback (e.g., conflicting spinning reserve requirement at hour $t$, contradictory must-run rules, ramp rate violations across transitions) is formulated as diagnostic prompts to the LLM to patch parameters or relax constraints (Section III-C).

#### 6. Memory & Long Time Series
- Parametric instance generation over 24-hour hourly horizons (small scale: 3, 10, 30, 60 units), 7-day hourly horizons (50–100 units), and 1-month daily horizons. Handles time series by compiling structured array matrices rather than streaming raw numeric tokens into the LLM context.

#### 7. Evaluation & Failure Modes
- **Benchmark:** 1,000 synthetic UC instances and 5,000 small-scale instances.
- **Metrics:** Optimality gap (`MIPGap`), solver wall-clock runtime ratio ($\tau = t_{\text{guided}} / t_{\text{default}}$, showing ~9-10% speedup), formulation accuracy (100% feasibility achieved with repair loop).
- **Reported Failure Modes:** Direct LLM generation without repair omitted reserve coupling, mis-specified ramp trajectories during startup, and broke integer commitment constraints.

---

### Source 3: Grid-Orch (Oak Ridge National Laboratory)
*Reference: Liu, Dong, Lian (2026), arXiv:2605.12728v2*

#### 1. Architecture & Execution Loop
- **Four-Tier Architecture:**
  - *Layer 1 (UI):* Next.js web application with persistent chat, force-directed feeder topology SVG map, and QSTS dashboard.
  - *Layer 2 (LLM Abstraction):* FastAPI service running a provider-agnostic tool-use loop (supports Gemini 2.5 Flash, Claude 3.5, Ollama, llama-cpp).
  - *Layer 3 (MCP Server):* Dedicated process exposing 36 domain tools over the Model Context Protocol (JSON-RPC 2.0).
  - *Layer 4 (Simulation Engine):* OpenDSS via `opendssdirect.py` in-process C-shared library inside Linux Docker containers.
- **Capability Firewall:** "The MCP boundary acts as a capability firewall: the LLM interacts with the simulator only through the 36 defined tools, never through arbitrary code execution" (Section III-A).

#### 2. Tools & Simulator/Optimiser Interface
- 36 domain tools in 11 categories (Table III):
  - *Core Circuit (6):* Load circuit, Newton-Raphson solve, bus/feeder voltage queries, circuit metadata.
  - *LoadShape (6):* Create, edit, assign time-series load profiles.
  - *QSTS Simulation (4):* Run quasi-static time-series simulations, extract voltage/loss time series.
  - *Profile Library (3):* NREL End-Use Load Profiles and custom CSV loaders.
  - *Results Export (2):* CSV/JSON export and HTML reports.
  - *Equipment Control (9):* Capacitor management (3), Reactor management (3), Regulator tap adjustments (3).
  - *Circuit Library (2) & Topology (1):* IEEE 13, 123-bus, SmartDS feeders, bus coordinates.
  - *Skill Invocation (3):* Multi-step optimization workflows.

#### 3. Two-Tier Tool vs. Skill Separation
- Critical architectural pattern:
  - *Tool:* Atomic, single-step, stateless operation (e.g., `solve_power_flow`).
  - *Skill:* In-process deterministic Python class orchestrating 5–50+ simulator iterations using classical algorithms (e.g., Particle Swarm Optimization for capacitor placement, root-cause classification for voltage violations). LLM *only selects* the skill; execution is purely deterministic code (Section IV-B, Table IV).

#### 4. Output Validation & Physics Checks
- Strict JSON Schema validation on every tool call. OpenDSS solves unbalanced three-phase power flow.
- Output JSON envelopes contain explicit engineering units (per-unit voltages, kW losses). Voltage limits checked against ANSI C84.1 Range A (0.95–1.05 p.u.).

#### 5. Air-Gapped & Security Considerations
- First-class support for NERC CIP compliance: utility OT networks prohibit outbound internet traffic, so Grid-Orch supports 100% local operation via Ollama (Llama 3.1 8B) or llama-cpp. Path sanitization prevents directory traversal attacks during circuit DSS uploads.

#### 6. Error Feedback & Self-Correction
- Every tool failure returns an actionable hint field: e.g., `"load the circuit first"` if a solve is attempted without a model, allowing the LLM to self-heal workflow ordering (Section IV-A).

#### 7. Evaluation & Failure Modes
- **Benchmark:** IEEE 13-bus, IEEE 123-bus (28 undervoltage buses resolved via PSO skill), and 2,356-bus SmartDS feeder.
- **Metrics:** Execution time (IEEE 123-bus end-to-end contingency session completed in 19.6s; cloud 4.2–9.1s vs local 8.3–15.6s per workflow). Numerical outputs match direct manual DSS scripting identically ($0.0\%$ distortion).
- **Reported Failure Modes:** Tool catalog bloat (overlapping schemas leading to selection errors as tool count scales); cumulative reasoning drift across long chains; inability of single-agent planner to handle multi-simulator dynamic protection coordination.

---

### Source 4: Grid-Agent (University of Toronto / Concordia University)
*Reference: Zhang, Saber, Youssef, Kundur (2025), arXiv:2508.05702v3*

#### 1. Architecture & Execution Loop
- **Five-Agent State-Driven Workflow:**
  1. *Topology Agent:* Parses topology, builds graph representations, identifies initial violations.
  2. *Planner Agent:* Tool-augmented LLM reasoning engine generating multi-step action sequences.
  3. *Executor Agent:* Translates plans into concrete power flow API calls in a sandbox.
  4. *Validator Agent:* Assesses post-hoc stability and triggers rollbacks if grid state degrades.
  5. *Summarizer Agent:* Generates human-readable explanations and compiles continuous learning datasets.

#### 2. Tools & Action Space
- Actions combine discrete and continuous controls:
  - `update_switch_status(line_id, status)`: Binary line switching $s_{ij} \in \{0, 1\}$.
  - `add_battery(bus_id, p_mw, q_mvar)`: Battery placement $b_i \in \{0, 1\}$ and dispatch $(P_{B,i}^2 + Q_{B,i}^2 \le (b_i S_B^{\max})^2)$.
  - `curtail_load(bus_id, fraction)`: Demand response curtailment $0 \le \gamma_i \le \gamma_{\max}$.
- Strategic action hierarchy enforced via prompt: (1) Reconfiguration $\to$ (2) Battery dispatch $\to$ (3) Load curtailment (last resort).

#### 3. Output Validation, Sandboxing & Rollback
- **Proactive Execution Check:** Power flow solver checks syntax and initial convergence before applying actions.
- **Post-Hoc Assessment:** Validates that target violations are cleared without introducing collateral thermal or voltage violations.
- **Monotonic Progress Guarantee & Automated Rollback:** "If the Validator determines that a plan has failed to improve or has worsened the grid state... an automated rollback mechanism reverts the sandboxed network to its state before the failed attempt" (Section IV-D).

#### 4. Memory & Adaptive Multi-Scale Network Representation
- Solves context window explosion on large grids by using a dual-scale representation:
  - *Full-Component Detail:* Complete component serialization for small networks or local subgraphs.
  - *Semantic Graph Abstraction:* Summarizes healthy grid zones and retains only electrical relations between violated buses and controllable assets (Section IV-C).

#### 5. Evaluation & Failure Modes
- **Benchmark:** IEEE 30-bus (transmission), CIGRE MV 14-bus, IEEE 69-bus (distribution with 29 concurrent violations and disconnected islanded buses). Tested across Gemini 2.5 Pro/Flash/Lite and GPT-4.1/Mini/Nano.
- **Metrics:** Success rate (Gemini 2.5 Flash & GPT-4.1 Mini achieved 100%; GPT-4.1 Nano failed with 44%), action efficiency (violations resolved per action: 3.0), runtime (<6s for Gemini 2.5 Flash vs >16s for GPT-4.1).
- **Reported Failure Modes:** Small models (GPT-4.1 Nano) refused to invoke load curtailment even when physically mandatory, leading to complete task failure; sequential myopic corrections when multi-action coordination failed.

---

### Source 5: Enhancing LLMs for Power System Simulations (ETH Zurich)
*Reference: Jia, Cui, Hug (2025), IEEE Trans. Smart Grid, vol. 16, no. 6 / arXiv:2411.16707v2*

#### 1. Architecture & Execution Loop
- **Multi-Agent Simulation Harness:** Composed of an Enhanced RAG Module, an Enhanced Reasoning Module, and an Environmental Acting Module with Error Feedback (Section I, Fig. 1).
- **Simulation Tools Targeted:** **MATPOWER 8.0** (AC/DC OPF, continuation power flow, Newton-Raphson, Fast-Decoupled, MIPS, Gurobi) and **Daline 1.1.5** (data-driven power flow linearization toolbox).

#### 2. Key Harness Innovations
- **Adaptive Query Planning:** A retrieval agent decomposes user requests into separate *function-related* and *option-related* sub-queries using few-shot Chain-of-Thought (e.g., mapping "AC OPF with de-commitment" to MATPOWER function `runuopf`).
- **Triple-Based Knowledge Base:** Replaces raw manuals with structured triples: `(Option Name & Default, Function Dependency, Detailed Description & Choices)`.
- **Structured Reasoning Framework:** Follows a strict sequence: Function Identification $\to$ Syntax Learning $\to$ Option Extraction $\to$ Code Generation (combining static basic knowledge with dynamic retrieved knowledge).

#### 3. Error Feedback & Environmental Interplay
- Code executes directly in the simulation engine. If an error occurs, an automated Error Report is generated:
  - `Problematic Code`, `Error Message`, `General Hints`, `Correction Request`, `Reminders`, `Chat History`.
- The retrieval agent extracts error keywords, retrieves fresh documentation chunks, and prompts the coding agent to regenerate code (budget: 3 attempts for Daline, 5 for MATPOWER) (Section IV-B).

#### 4. Evaluation & Failure Modes
- **Benchmark:** 69 simulation tasks (34 Daline, 35 MATPOWER), generating 870 validated code files.
- **Metrics:** Simulation accuracy score ($P_{t,i} = 100$ exact, 50 correct with irrelevant flags, 0 incorrect), overall success rate, execution time (~30s), token expense ($0.014 USD/task).
- **Critical Findings & Failure Modes:**
  - Standalone LLMs (GPT-4o, o1-preview) had **0% success** on complex simulation tasks. Standard RAG achieved only 13.8–33.8%. The proposed harness achieved **93.1–96.9%**.
  - **Supervised Fine-Tuning (SFT) Failed:** Fine-tuning GPT-4o on the exact domain tasks yielded only ~52% success because SFT is a lossy compression that fails to memorize fine-grained function options and parameter dependencies (Section V-D).
  - **Non-Execution-Bug Failures:** A major reported failure mode where generated simulation code runs to completion without runtime exceptions ($err == \text{null}$), but executes the wrong mathematical formulation or outputs physically invalid quantities because the simulator could not detect semantic misalignment.

---

### Source 6: X-GridAgent (Texas A&M University)
*Reference: Wen, Chen (2025), arXiv:2512.20789v1*

#### 1. Architecture & Execution Loop
- **Three-Layer Hierarchical Architecture:**
  1. *Planning Layer:* Interprets natural language queries, generates an executable task sequence $\Gamma = \{\mathcal{T}_1 \to \dots \to \mathcal{T}_N\}$ using calibrated system prompts $\pi_{\mathcal{P}}^*$.
  2. *Coordination Layer:* Manages inter-task execution, routes tasks to designated tool servers, and updates short-term memory $\mathcal{M}_i$.
  3. *Action Layer:* Iteratively selects tools, executes computations via MCP, and runs an internal *reflection mechanism* ($r_k = \text{Reflect}(p_k^i, \mathcal{T}_i)$) to verify completeness before moving to the next task (Section II-E).

#### 2. Tools & MCP Server Library
- 8 modular MCP servers backed by **pandapower** and IEC standards:
  1. `Retrieval Server`: Schema-adaptive hybrid RAG over standards (ERCOT Operating Guides) and datasets.
  2. `PowerFlow Server`: `solve_AC_powerflow()`, `solve_DC_powerflow()` (Newton-Raphson, Fast-Decoupled).
  3. `OPF Server`: AC and DC optimal power flow dispatch and cost minimization.
  4. `Contingency Server`: `run_contingency()` for line/transformer $N-1$ analysis.
  5. `ShortCircuit Server`: Fault current calculations conforming to IEC 60909 (`Ikss`, `Skss`).
  6. `Topology Server`: Connectivity graph, island detection, shortest path.
  7. `Edit Server`: Parameter modifications (load scaling, line switching, bus limits).
  8. `Plot Server`: Network topology rendering and data charting.
  - Standardized `NetInit()` and `NetSave()` lifecycle methods across all servers.

#### 3. Output Validation & Data Handling
- **Schema-Adaptive Hybrid RAG:** Traditional RAG fails when querying large power flow result tables (e.g., Texas 2k-bus system with 3,992 line rows and 14 columns). X-GridAgent uses a selection agent to dynamically extract relevant table schemas and extreme-value columns, sorts rows by magnitude, and blends BM25 lexical search with dense semantic embedding (Section III-B3).
- **Automated Prompt Refinement with Human Feedback:** Dual-agent calibration (Judge Agent evaluates discrepancy $d_k$, Edit Agent patches prompts $\pi_{k+1}$) with expert validation in the loop.

#### 4. Evaluation & Results
- **Benchmark:** IEEE 39-bus, IEEE 118-bus, IEEE 300-bus, and the synthetic Texas 2,000-bus grid. Tested across 11 complex query families 30 times each.
- **Metrics:** 100% execution success rate across tested query workflows with temperature = 0.
- **Reported Failure Modes:** Non-convergence under extreme stress (e.g., doubling all loads on IEEE 39 caused AC OPF solver divergence, triggering an explicit infeasibility report rather than hallucinated dispatch numbers).

---

### Source 7: PowerChain (University of Vermont / UT Austin)
*Reference: Badmus, Sang, Stamoulis, Pandey (2025), arXiv:2508.17094v1*

#### 1. Architecture & Execution Loop
- **Dynamic Workflow Generation via Activity-on-Vertex (AOV) Graphs:** Designed specifically to automate unseen distribution grid analysis for resource-constrained rural electric cooperatives (evaluated on real utility data from Vermont Electric Cooperative - VEC).
- **Loop:** User query $q \to$ Dynamic prompt builder concatenating function descriptors $\Delta$, conversation history $\mathcal{H}_k$, and top-$k$ similar expert workflow-query pairs $E_{\text{sub}} \to$ LLM emits candidate workflow $w_k = ((f_1, \theta_1), \dots, (f_m, \theta_m)) \to$ Executor runs sequence against power systems function pool $F$ and utility database $D \to$ Exit strings $Y_k$ captured $\to$ On error, recursive re-prompting until valid or iteration limit reached (Section 2.1).

#### 2. Tools & Domain Capabilities
- Specialized distribution grid analysis functions:
  - Steady-state three-phase unbalanced power flow (`load_network`, `run_powerflow`).
  - Dynamic Hosting Capacity (DHC) with $\ell_1, \ell_2,$ and $\ell_\infty$ curtailment strategies (`run_dhc_l1`, `update_loads_curtailed_power_l1`, `top_curtailed_buses`).
  - Feeder infeasibility analysis and voltage limit screening.

#### 3. In-Context Learning vs. Fine-Tuning
- Proves that fine-tuning is unnecessary and counterproductive for workflow orchestration. Using sentence-transformer embeddings to retrieve the top-$k$ expert workflow-query pairs ($E_{\text{sub}}$) yields higher precision, faster convergence, and lowers token consumption.

#### 4. Evaluation & Failure Modes
- **Benchmark:** Real utility distribution feeders (e.g., South Hero feeder, Vermont). Tested across GPT-4o, GPT-4o-mini, GPT-5, GPT-5-mini, Claude 3.5 Haiku, and locally hosted Qwen3-8B.
- **Metrics:** Success rate (Su), Precision (Pr), Pass@1, Pass@5, Tokens per Success (Tk/Su), Function Calls per Success (FC/Su).
- **Reported Failure Modes:**
  - **Zero Context Failure:** Zero-context prompting (giving tool names without descriptions or workflow exemplars) resulted in **0.00% success** across almost all models.
  - **Context Bloat:** Injecting all historical workflow pairs degraded performance due to attention distraction; optimal subset selection ($E_{\text{sub}}$) was necessary to achieve high success.

---

## 3. Recurring Patterns vs. Coding-Agent Harnesses

| Harness Dimension | Coding Agent Harness (e.g., Pi, omp) | Energy / Power System Agent Harness |
|---|---|---|
| **Action Execution Primitives** | Arbitrary shell commands (`bash`), file edits (`edit`, `write`), AST rewriting, package managers. | Strict, typed RPC/API tool calls to domain solvers (pandapower, OpenDSS, Gurobi, MATPOWER) via MCP or function schemas. Arbitrary code execution is explicitly prohibited by a "capability firewall". |
| **Ground Truth & Validation** | Compilers, linters (`tsc`, `eslint`), unit/integration tests (`pytest`, `npm test`), exit codes. | Physics laws: AC power flow convergence, Kirchhoff's current/voltage laws, voltage bands ($[0.95, 1.05]\text{ p.u.}$), line thermal ratings, solver optimality certificates (`MIPGap`). |
| **State Mutation & Rollback** | Git branches, working tree diffs, stashes, undo commits. | Sandboxed electrical network clones, in-memory diff logs, and state rollback mechanisms to previous feasible grid states upon stability degradation. |
| **Tolerance for Hallucination** | Syntax errors are caught by compilers; logic errors are caught by unit tests. | Zero tolerance. Fabricated voltage or line loadings can trigger real-world equipment damage or blackouts. Every numeric token in the narrative must bind to a stored solver output field. |
| **Long Time Series & Context** | Code text files, documentation markdown, git diffs. | Structured matrices, QSTS profiles (8,760 hours), tabular bus/branch results. Handled via schema-adaptive hybrid RAG, SQL/database queries, or extreme-value filtering. |
| **Workflow Determinism** | Agent writes code; execution is free-form and open-ended. | Two-tier split: LLM plans/selects high-level workflow or "Skill"; internal optimization (PSO, branch-and-bound, Newton-Raphson) executes in deterministic compiled routines. |
| **Deployment & Security Boundaries** | Standard developer machines, cloud environments, containerized CI/CD. | Strict NERC CIP regulatory standards; air-gapped utility operational technology (OT) requirements requiring local models (Ollama, llama-cpp) and on-premise solvers. |

### Key Architectural Patterns in Energy Agent Harnesses
1. **The "Capability Firewall":** The agent is never granted a raw Python interpreter or bash shell connected to the production energy management system. Instead, the harness exposes an MCP server or typed Pydantic tools. All physical mutations go through validated parameter schemas.
2. **Two-Tier Granularity (Tools vs. Skills):** Single operations (e.g., solve AC power flow, read bus voltage) are atomic tools. Multi-step optimization workflows (e.g., capacitor placement via PSO, overvoltage mitigation via tap stepped searches) are implemented as deterministic in-process Python classes. The LLM only handles selection and parameter extraction, eliminating non-deterministic looping errors.
3. **Validation-in-the-Loop & Monotonic Rollback:** Before committing any action sequence, the harness evaluates physical feasibility (power flow convergence, voltage limits, thermal limits). If a plan fails or introduces collateral violations, the harness automatically rolls back the sandboxed grid state to the previous checkpoint.
4. **"Non-Execution-Bug" Detection:** Simulators rarely raise syntax errors when presented with a mathematically feasible but operationally erroneous formulation. Energy harnesses require post-execution semantic checkers that compare results against engineering constraints and user specifications.
5. **Schema-Adaptive Retrieval for Grid Data:** Traditional RAG flattens tables into text passages, failing completely on large electrical grids (e.g., Texas 2k-bus network with thousands of lines). Harnesses must employ schema-aware table filters and extreme-value sorting before passing context to the LLM.

---

## 4. Gaps and Open Questions for ezcross-ems

When mapping these findings to the architecture of **ezcross-ems** (FastAPI backend, Celery task workers, PV/load forecasting, battery/flexibility dispatch optimization, multi-energy sites):

1. **Celery Worker Execution vs. Interactive Agent Loops:**
   - Most literature evaluates synchronous, single-turn or multi-turn conversational scripts running local solvers in-process. In ezcross-ems, optimizations and simulations run as asynchronous background jobs via Celery.
   - *Open Question:* How should the agent harness manage long-running Celery dispatch tasks? Should it poll task state, register webhook callbacks into an agent event loop, or run lightweight proxy solves locally while dispatching heavy MILP/ACOPF jobs to Celery?
2. **Coupled Multi-Energy Site Modeling:**
   - Current power grid agent literature focus almost exclusively on pure electric networks (transmission ACOPF or distribution voltage/var control). ezcross-ems covers multi-energy sites (batteries, heat pumps, thermal storage, PV, EV chargers).
   - *Open Question:* What tool abstractions and schema definitions are needed to expose multi-carrier energy balance (electrical, thermal) without overwhelming the LLM's context window?
3. **Handling Long 8,760-Hour Dispatch Horizons:**
   - Existing harnesses evaluate 24-hour or 168-hour horizons. Long-term flexibility dispatch and tariff optimization span months or full years.
   - *Open Question:* Sending hourly time series (8,760 timesteps) directly to the LLM exceeds context and causes severe degradation. The harness must adopt ezcross-ems database bindings where the LLM manipulates schedule metadata and optimization parameters, leaving the numerical timeseries vectors inside PostgreSQL/NumPy/Polars storage.
4. **Formal Safety Guardrails & Human Authorization Levels:**
   - The literature categorizes control actions into non-disruptive (topology reconfiguration, battery dispatch) and disruptive (load curtailment, blackout recovery).
   - *Open Question:* ezcross-ems needs explicit permission tiers (e.g., Read-Only Simulation $\to$ Advisory Plan Generation $\to$ Direct Dispatch Execution requiring Operator Confirmation) embedded directly into the MCP or FastAPI tool schemas.
5. **Standardization on Model Context Protocol (MCP):**
   - Both Grid-Orch (ORNL) and X-GridAgent (Texas A&M) demonstrate that MCP provides a clean separation between LLM inference and power system backends. Standardizing ezcross-ems toolkits on MCP servers will allow easy swapping of underlying models (Claude, GPT, or local Ollama/vLLM instances) while maintaining strict capability firewalls.
