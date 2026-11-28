# Research Report: LLM Agent Harnesses for Building / Home Energy Management and Demand Response

## 1. Sources Summary

| # | Title | Authors / Organization | Year | Venue | Code URL | Source Opened |
|---|---|---|---|---|---|---|
| 1 | **OptAgent: an Agentic AI framework for Intelligent Building Operations** | Zixin Jiang, Weili Xu, Bing Dong (Syracuse Univ, PNNL) | 2026 | arXiv:2601.20005 [eess.SY] | Proprietary / FAST-MCP on BESTOpt | arXiv Abstract & 26-page PDF (`https://arxiv.org/pdf/2601.20005.pdf`) |
| 2 | **EnergyPlus-MCP: A model-context-protocol server for ai-driven building energy modeling** | Han Li, Yujie Xu, Tianzhen Hong (Lawrence Berkeley National Laboratory) | 2025 | SoftwareX, Vol. 32, 102367 | `https://github.com/LBNL-ETA/EnergyPlus-MCP` | ScienceDirect / LBNL Open Access PDF (`1-s2.0-s2352711025003334-main_0.pdf`) |
| 3 | **Agentic AI Home Energy Management System: A Large Language Model Framework for Residential Load Scheduling** | Reda El Makroum, Sebastian Zwickl-Bernhard, Lukas Kranzl (TU Wien, NTNU) | 2025 | arXiv:2510.26603 [cs.AI] | `https://github.com/RedaElMakroum/agentic-ai-hems` | arXiv Abstract & 25-page PDF (`https://arxiv.org/pdf/2510.26603.pdf`) |
| 4 | **Context-aware LLM-based AI Agents for Human-centered Energy Management Systems in Smart Buildings** | Tianzhi He, Farrokh Jazizadeh (UT San Antonio, Virginia Tech) | 2025 | arXiv:2512.25055 [cs.AI] | Open prototype on Pecan Street DataPort | arXiv Abstract & 18-page PDF (`https://arxiv.org/pdf/2512.25055.pdf`) |
| 5 | **Office-in-the-Loop: an investigation into Agentic AI for advanced building HVAC control systems** | Tomoya Sawada, Masahiro Mizuno, Takaomi Hasegawa, Keiichi Yokoyama, Mayuka Kono (Mitsubishi Electric, Matsuo Institute, NAIST) | 2025 | Data-Centric Engineering, Vol. 6, e31, Cambridge Univ Press | Proprietary cyber-physical deployment | Cambridge Open Access PDF (`S2632673625100105a.pdf`) |
| 6 | **Pre-Trained Large Language Models for Industrial Control** | Lei Song, Chuheng Zhang, Li Zhao, Jiang Bian (Microsoft Research Asia) | 2023 | arXiv:2308.03028 [cs.AI] | Tested on BEAR benchmark environment | arXiv Abstract & 18-page PDF (`https://arxiv.org/pdf/2308.03028.pdf`) |
| 7 | **Automatic Building Energy Model Development and Debugging Using Large Language Models Agentic Workflow** | Liang Zhang, Vitaly Ford, Zhelun Chen, Jianli Chen (Univ of Arizona, NREL, Drexel, Tongji, Utah) | 2025 | Energy and Buildings, Vol. 327, 115116 (OSTI: 2480816) | Python workflow with EnergyPlus CLI | DOE OSTI Peer-Reviewed Manuscript PDF (`/tmp/zhang2025.txt`) |
| 8 | **Multi-Agent Home Energy Management Assistant (HEMA)** | Wooyoung Jung (University of Arizona) | 2026 | arXiv:2602.15219 [cs.HC] / SoftwareX | `https://github.com/humanbuildingsynergy/HEMA` | arXiv Abstract & 18-page PDF (`https://arxiv.org/pdf/2602.15219.pdf`) |

---

## 2. Per-Source Harness Design Analysis

### Source 1: OptAgent (Jiang et al., Syracuse / PNNL, 2026)

- **Tools & Ecosystem:**
  - 72 FastMCP domain-specific tools exposed over a Model Context Protocol (MCP) server. Tools span building configuration, HVAC control, DER management (battery/PV), simulation execution, comparative performance analytics, and visualization (Section 2.1.1, Table 1).
  - Tools are registered via JSON schemas using FastMCP and called over a unified runtime BUS.
- **Agent Loop & Coordination Architecture:**
  - Hierarchical structure: User $\leftrightarrow$ Concierge Agent $\leftrightarrow$ Orchestrator Agent $\leftrightarrow$ Specialist Agent Pool (11 specialist agents including `hvac_agent`, `der_agent`, `simulation_agent`, `comparison_agent`).
  - Tested across 3 intelligence modes:
    1. *Centralized Single-Stage (C-1):* Orchestrator generates tool-level plan with all 72 schemas in one prompt.
    2. *Centralized Two-Stage (C-2):* Orchestrator generates high-level agent/tool routing first, then retrieves full schemas only for selected tools to parameterize instructions.
    3. *Decentralized (D):* Orchestrator sets goal and sequence; specialists independently select tools and extract arguments.
  - Dynamic "HR-like" Agent Management: Orchestrator dynamically spawns or mutates agent YAML configuration cards if required tools fall outside existing agent scopes (Section 2.1.1).
- **Physical/Simulated System Interaction:**
  - Interfaces with BESTOpt, a Physics-Informed Machine Learning (PIML) runtime environment.
  - BESTOpt organizes physical entities into a 4-tier hierarchy: *Cluster $\rightarrow$ Domain (thermal/electric/water) $\rightarrow$ System/Building $\rightarrow$ Controllable Component (fans, coils, batteries, EVs)*.
  - Data representation follows a standardized *State–Action–Disturbance–Observation* vector flow synchronized at each simulation timestep (Section 2.2, Figure 4).
- **Validation & Constraint Checking:**
  - Multi-tier validation: Orchestrator prompt specifies expected output types, valid parameter ranges, and pre-condition validation checks (Section 2.1.1).
  - Ground truth comparison: Evaluates baseline vs. upgraded parameters (e.g., HVAC COP 4.5, battery capacity 20 kWh, 2-hour 2°C precooling) across 4 coupled physical domains: energy consumption, operating cost, thermal comfort violations, and grid flexibility (Section 2.3.1).
- **Human-in-the-Loop & Autonomy Levels:**
  - High workflow autonomy. Concierge agent clarifies ambiguous user goals; once passed to the Orchestrator, multi-step execution proceeds autonomously across tools and simulation engines. Section 4.1.5 stresses "human-agent co-adaptation" through structured templates and progressive guidance.
- **Error Feedback & Recovery:**
  - In C-2, routing errors are caught before parameter elaboration. Execution failures logged over MCP BUS trigger specialist retry routines.
  - Tool execution logs provide feedback to revise agent cards and refine prompts (Section 4.1.4).
- **Long Time-Series & Data Handling:**
  - Time series (weather, dynamic tariffs, 15-min building load profiles) remain inside BESTOpt dynamic disturbance modules. The agent interacts with time series via specialized aggregation and comparison tools, avoiding token-heavy raw sensor arrays in the LLM context.
- **Evaluation Metrics & Benchmark:**
  - Benchmark of 3,975 runs on 50 standardized test cases across 4 complexity classes: Single-Agent Single-Tool (SAST), Single-Agent Multi-Tool (SAMT), Multi-Agent Single-Tool (MAST), Multi-Agent Multi-Tool (MAMT).
  - Evaluated across 25 orchestrator-specialist model pairs (from 1.7B to API-class GPT-4o-mini).
  - Metrics: Tool Selection Accuracy ($Acc_{tool}$, expected-set recall), Agent Selection Accuracy ($Acc_{agent}$), Plan Step Order Subsequence Accuracy ($Acc_{plan}$), Argument Key and Value Accuracy ($Acc_{key}, Acc_{val}$), Planning/Execution/Synthesis Latency, Token Consumption, and Inference Cost (Table 5).
- **Reported Failure Modes:**
  - *"All-or-nothing" execution collapse:* 50.0% of runs achieved >70% accuracy, while 46.1% scored <30% (only 3.8% in the middle). Early planning errors cascaded to total workflow breakdown (Section 3.2.3).
  - *Prompt Explosion:* Exposing all 72 tool schemas simultaneously in C-1 collapsed planning accuracy to 0.22, whereas C-2 restored accuracy to 0.67 while cutting orchestrator tokens by 16% (Section 3.2.1).
  - *Mid-Sized Model Regression ("Mean well but do harm"):* The 4B model performed worse than the 1.7B model (49.3% vs 45.2% complete failure rate). 1.7B acted as a faithful instruction follower; 4B attempted unguided planning and introduced workflow drift (Section 3.2.2).
  - *Harmful Local Reasoning / Plan Deviation:* In 17.3% of cases where specialists deviated from the orchestrator's plan, tool removal (59% of deviations) caused a 39.1% drop in task accuracy (Section 3.2.4).
  - *Human-Centric Tool Impedance:* Tools designed with nested dictionaries and optional fields caused high parameter extraction failure rates; agent-native flat schemas are required (Section 4.1.4).
- **Key Reference:** *"OptAgent: an Agentic AI framework for Intelligent Building Operations"*, arXiv:2601.20005, Sections 2.1–4.1.

---

### Source 2: EnergyPlus-MCP (Li, Xu, Hong, LBNL, 2025)

- **Tools & Ecosystem:**
  - 35 specialized MCP tools built on FastMCP, structured into 5 functional layers (Table 1):
    1. *Server Management & Logging (5):* `get_server_status`, `get_server_configuration`, `get_server_logs`, `get_error_logs`, `clear_logs`.
    2. *Model Config & Loading (9):* `load_idf_model`, `copy_file`, `list_available_files`, `get_model_summary`, `validate_idf`, `check_simulation_settings`, `discover_hvac_loops`, `get_loop_topology`, `visualize_loop_diagram`.
    3. *Model Inspection (9):* `list_zones`, `get_surfaces`, `get_materials`, `inspect_schedules`, `inspect_people`, `inspect_lights`, `inspect_electric_equipment`, `get_output_variables`, `get_output_meters`.
    4. *Model Modification (8):* `modify_people`, `modify_lights`, `modify_electric_equipment`, `modify_simulation_control`, `modify_run_period`, `change_infiltration_by_mult`, `add_window_film_outside`, `add_coating_outside`.
    5. *Simulation & Results (4):* `add_output_variables`, `add_output_meters`, `run_energyplus_simulation`, `create_interactive_plot`.
- **Agent Loop & Coordination Architecture:**
  - Five-tier layered architecture: MCP Protocol Layer (FastMCP / JSON-RPC) $\rightarrow$ Orchestration Layer (EnergyPlus Manager) $\rightarrow$ Tools Layer $\rightarrow$ EnergyPlus Integration Layer (`eppy` object-oriented IDF manipulation) $\rightarrow$ Simulation Engine (EnergyPlus 25.1.0 in Docker).
  - Model-agnostic server: any MCP-compatible client (GitHub Copilot, Claude Desktop, custom agent) connects via standard STDIO or SSE protocol.
- **Physical/Simulated System Interaction:**
  - Direct execution of whole-building physics simulations in EnergyPlus 25.1.0. Model files manipulated via Python `eppy` library; HVAC loop topologies parsed via NetworkX graph algorithms and rendered via Graphviz (Section 2.3).
- **Validation & Constraint Checking:**
  - Syntax and physics validation tools: `validate_idf` checks IDF schema consistency before simulation; `check_simulation_settings` checks weather file compatibility and timestep settings; simulation outputs verified against expected meter variables (Section 2.1).
- **Human-in-the-Loop & Autonomy Levels:**
  - Conversational supervisory control. The user issues natural language energy efficiency measure (EEM) requests; the agent conducts multi-step discovery $\rightarrow$ inspection $\rightarrow$ modification $\rightarrow$ simulation $\rightarrow$ Plotly visualization, presenting interactive summaries for human approval (Section 3).
- **Error Feedback & Recovery:**
  - Dedicated logging and error diagnostic tools (`get_error_logs`, `get_server_logs`). Domain-specific Python exceptions are caught and converted into structured MCP error responses so the LLM client can adjust parameters and retry.
- **Long Time-Series & Data Handling:**
  - High-resolution simulation results (sub-hourly meter outputs, thermal zone temperatures) are processed inside the server using `pandas` and rendered as standalone interactive HTML files via `Plotly`. Only high-level aggregated metrics and file pointers are returned into the LLM context window, preventing context overflow (Section 2.3).
- **Evaluation Metrics & Benchmark:**
  - Qualitative and empirical validation using the DOE reference building `5ZoneAirCooled.idf` with Chicago TMY3 weather data. Verified multi-zone retrofit workflow: lighting power density reduction, window film application, cooling load reduction analysis (Section 3).
- **Reported Failure Modes:**
  - Inability to build complex geometries from scratch: current tools excel at inspection and modification, but generating multi-zone geometry from scratch remains brittle (Section 5).
  - Sensitivity to user query ambiguity: under-specified queries lead to incorrect zone selection or improper schedule multipliers.
  - Native engine dependency: inherits all convergence issues and numerical instabilities of EnergyPlus.
- **Key Reference:** *"EnergyPlus-MCP: A model-context-protocol server for ai-driven building energy modeling"*, SoftwareX 32 (2025) 102367, Section 2.1–2.3, Table 1. Code: `https://github.com/LBNL-ETA/EnergyPlus-MCP`.

---

### Source 3: Agentic AI HEMS (El Makroum, Zwickl-Bernhard, Kranzl, TU Wien, 2025)

- **Tools & Ecosystem:**
  - 6 Orchestrator tools: `get_electricity_prices` (ENTSO-E API), `get_calendar_ev_constraint` (Google Calendar API), `calculate_window_sums` (price window optimizer), `call_appliance_agent` (specialist delegation), `schedule_appliance` (binary setpoint committer), `finish` (summary generator) (Section 2.2).
  - Specialist agents have access to `calculate_window_sums` with appliance-specific duration parameters.
- **Agent Loop & Coordination Architecture:**
  - Hierarchical 2-tier ReAct architecture:
    - *Central Orchestrator:* Executes iterative ReAct loops (Thought $\rightarrow$ Action $\rightarrow$ Observation $\rightarrow$ Thought) without hardcoded workflows.
    - *3 Specialist Agents:* Washing Machine (WM, 2.0 kW, 8 slots), Dishwasher (DW, 1.8 kW, 6 slots), EV Charger (7.4 kW, 24 slots). Specialists operate in *single-turn* interactions to minimize latency and token expenditure, returning structured JSON recommendations (start slot, duration, cost, rationale) (Section 2.1).
  - LLM backends evaluated: Llama-3.3-70B, Qwen-3-32B, GPT-OSS-120B hosted on Cerebras wafer-scale engine (~2,500 tokens/s, temperature 0.0).
- **Physical/Simulated System Interaction:**
  - Connects to real-time external APIs: ENTSO-E Transparency Platform (96 15-minute Austrian day-ahead spot prices) and Google Calendar API (OAuth2 context extraction for EV departure deadlines). Outputs 96-element binary schedule arrays (`[0, 1, ...]`) committed to smart home device files (Section 2.2).
- **Validation & Constraint Checking:**
  - *Mathematical Ground Truth Benchmark:* Every agent schedule is benchmarked against the global cost-optimal solution solved via Mixed-Integer Linear Programming (MILP) (Section 2.3, Appendix C).
  - *Pre-LLM Multi-Layer Security Architecture:*
    1. Layer 1: Rate limiting (20 req/min) and strict input boundaries ($\le 150$ characters, $\le 30$ words).
    2. Layer 2: 50+ compiled regex injection patterns intercepting instruction overrides, role manipulation, and prompt leakage before hitting LLM APIs.
    3. Layer 3: XML tag isolation (`<user_input>`) enforcing untrusted data boundaries (Section 4.5).
- **Human-in-the-Loop & Autonomy Levels:**
  - End-to-end autonomous coordination from conversational intent (e.g., *"Schedule all my loads tomorrow for minimal cost"*) to device commit. Domain scope validator rejects any non-HEMS queries immediately (Appendix A.1).
- **Error Feedback & Recovery:**
  - ReAct observation loop catches tool format mismatches or infeasible deadlines and prompts corrective re-planning. Text-based action tokens parsed deterministically without relying on brittle native tool calling.
- **Long Time-Series & Data Handling:**
  - Raw 96-slot price time series are processed via the native Python tool `calculate_window_sums` rather than forcing the LLM to perform sliding-window mental arithmetic. Final schedules are formatted as compact 96-slot bit arrays.
- **Evaluation Metrics & Benchmark:**
  - 75 real-time experimental runs evaluated on October 14–15, 2025 Austrian day-ahead electricity prices.
  - Metrics: Scheduling Optimality (% matching MILP cost minimum), ReAct Iterations, Token Usage, and Wall-Clock Latency across Single-Appliance, Multi-Appliance, and Analytical Query scenarios (Tables 2–4).
- **Reported Failure Modes:**
  - *Multi-Appliance Coordination Breakdown:* Llama-3.3-70B achieved 100% (5/5) MILP optimality across all appliances. However, Qwen-3-32B dropped to 20% success (failed EV deadline integration), and GPT-OSS-120B collapsed to 0% (scheduled WM, then terminated without delegating to DW or EV) (Table 3, Figure 5).
  - *Analytical Query Blindness:* Under Baseline prompting, 0% of models autonomously invoked `calculate_window_sums` to answer price questions (attempted hallucinated estimation). Required Stage 3 "Explicit Workflow" guidance to achieve 100% correct tool invocation (Figure 7).
  - *Inference Latency Bottleneck:* Fast execution (14.7s for 3 appliances) required 2,500 token/s hardware; standard 50–150 token/s APIs would take 4–12 minutes per scheduling cycle (Section 4.2).
- **Key Reference:** *"Agentic AI Home Energy Management System: A Large Language Model Framework for Residential Load Scheduling"*, arXiv:2510.26603, Sections 2.1–4.5. Code: `https://github.com/RedaElMakroum/agentic-ai-hems`.

---

### Source 4: Context-Aware BEMS AI Agent (He & Jazizadeh, UT San Antonio / Virginia Tech, 2025)

- **Tools & Ecosystem:**
  - Built on OpenAI Assistants API (`gpt-4o`). Tools include built-in Code Interpreter (Python execution) and File Search, plus 10 custom simulated smart-home tools: `action-meters-QUERY`, `action-devices-SYNC`, `action-devices-QUERY`, `action-devices-EXECUTE`, `action-schedule-CREATE/SYNC/CHANGE`, and `action-memory-CREATE/SYNC/CHANGE` (Section 3.2.2, Algorithm 1).
- **Agent Loop & Coordination Architecture:**
  - 3-module cybernetic loop: Perception (Sensing) $\rightarrow$ Brain (Reasoning & Memory) $\rightarrow$ Action (Actuation & User Interaction) (Figure 1).
  - Intent reasoning combines Chain-of-Thought (CoT) with Tree-of-Thought (ToT) intent decomposition: 6 primary categories (Energy, Cost, Device, Schedule, Memory, General) branching into 24 secondary intents (Table 2).
- **Physical/Simulated System Interaction:**
  - Evaluated on real-world residential datasets from Pecan Street DataPort: 4 homes (TX-01, TX-02, NY-01, NY-02) with 1-minute eGauge circuit-level power meters, rooftop solar, EV chargers, and HVAC (Table 1). Actuation simulated through state-changing JSON files.
- **Validation & Constraint Checking:**
  - *Sync-Query-Execute Pattern:* Agent is strictly required to synchronize and query device status JSON before calling `action-devices-EXECUTE` to prevent hallucinating unmonitored devices or invalid actions (Figure 2).
  - Code Interpreter generates Python verification code to cross-check calculations before returning answers.
- **Human-in-the-Loop & Autonomy Levels:**
  - Conversational interaction with explicit long-term memory governance: users can review, modify, or command the agent to forget stored preferences (Section 3.1.2).
- **Error Feedback & Recovery:**
  - Algorithmic exception branching: if device execution fails or required parameters are absent, agent prompts user for missing values or suggests alternative actions (Algorithm 1, Step 3b).
- **Long Time-Series & Data Handling:**
  - Historical 15-minute energy time series (2,880–2,976 data points per month) are stored as local CSV files. The Brain module offloads time-series analytics to the Code Interpreter, generating on-the-fly Python scripts rather than ingesting raw time-series into prompt tokens (Section 3.2.2).
  - Persistent memory layer separates short-term context (active device state) from long-term memory (user comfort rules, recurring schedules) stored in structured JSON.
- **Evaluation Metrics & Benchmark:**
  - 120 unique user queries evaluated across 4 homes (480 experimental trials). Evaluated via one-way ANOVA across testbeds to prove cross-building generalizability (Table 3).
  - Metrics: Latency (s), Intent Classification Accuracy (Primary & Secondary), Tool Call Accuracy (0/0.5/1.0), Response Accuracy (3-tier: 1.0 correct, 0.5 partial, 0.0 incorrect against ground truth), Token Counts, and API Cost ($).
- **Reported Failure Modes:**
  - *Cost Calculation Collapse:* While device control achieved 86% accuracy and memory tasks scored 97%, cost estimation accuracy dropped to 49% due to errors in handling multi-tier TOU tariffs and net metering math (Section 4.2).
  - *Severe Latency on Code Execution:* Cost management queries averaged 49s (with outliers exceeding 600s), and energy queries averaged 27s, caused by iterative Python script generation and execution cycles in Code Interpreter (Section 4.2).
  - *Secondary Intent Degradation:* Primary intent classification achieved 91% accuracy, but secondary classification dropped to 76%, leading to tool misrouting (Table 3).
- **Key Reference:** *"Context-aware LLM-based AI Agents for Human-centered Energy Management Systems in Smart Buildings"*, arXiv:2512.25055, Sections 3.1–4.2.

---

### Source 5: Office-in-the-Loop (Sawada et al., Mitsubishi Electric / Cambridge Univ Press, 2025)

- **Tools & Ecosystem:**
  - Cyber-physical sensing and actuation pipeline: indoor/outdoor temperature sensors, Soracom illuminance sensors, Bluetooth Low Energy (BLE) worker location tracking via MELRemo-IPS, 7-point thermal comfort survey app, cloud-based Prompt Generator, Multimodal Foundation Models (GPT-4 / GPT-4V), and office thermostat control units (Figures 2–5).
- **Agent Loop & Coordination Architecture:**
  - 2-hour periodic closed-loop Cyber-Physical System (CPS):
    1. Sensors collect environmental telemetry and occupant votes.
    2. Spatial interpolation creates an overhead temperature/occupant heatmap.
    3. GPT-4V converts the visual heatmap into structured semantic descriptions of hot/cold zones.
    4. Prompt Generator synthesizes sensor data, thermal comfort votes, estimated power consumption, and historical demonstrations.
    5. GPT-4 predicts optimal temperature setpoints for each of the 7 HVAC units.
    6. Guardrail validation and human operator check.
    7. Physical thermostats adjusted; impact observed 2 hours later.
- **Physical/Simulated System Interaction:**
  - Deployed in a real 322 m² commercial office in Yokohama Dia Building, Japan, operating 7 HVAC units serving ~19 employees.
- **Validation & Constraint Checking:**
  - *Hard Temperature Guardrails:* Control setpoints strictly clamped between 18°C and 26°C.
  - *Self-Consistency Voting:* Executes 10 stochastic inferences per decision step; selects the mode (most frequent value) to prevent wild setpoint swings.
  - *Human Operator Double-Check:* Human facility manager reviews and confirms setpoints before physical transmission.
  - *Data-Driven Reasoning Prompting:* Prompts the model to supply physical rationales connecting predicted setpoints to sensor readings, which significantly improved prediction stability (Section 4.1).
- **Human-in-the-Loop & Autonomy Levels:**
  - "Office-in-the-Loop" paradigm: integrates active occupant comfort feedback ($-3$ to $+3$ PMV scale) directly into the optimization objective, with human operator supervisory safety gating.
- **Error Feedback & Recovery:**
  - Rolling 2-hour demonstration buffer: pairs previous setpoint predictions with actual observed indoor temperatures 2 hours later, forcing the LLM to learn the physical thermal response of the specific office space in-context (Section 4.1).
- **Long Time-Series & Data Handling:**
  - Multimodal spatial compression: converts continuous spatial sensor readings into visual heatmap images, allowing GPT-4V to process complex 2D thermal dynamics without tokenizing thousands of coordinate points.
  - Demonstrations accumulate every 2 hours as rolling historical few-shot examples.
- **Evaluation Metrics & Benchmark:**
  - Real-world operational office deployment evaluated over months.
  - Metrics: HVAC electricity consumption (kWh) compared to baseline, occupant comfort satisfaction rate (% improvement), and multivariate regression robustness against outdoor temperature and occupancy confounders.
- **Reported Failure Modes:**
  - *Unconstrained Numerical Instability:* Preliminary tests feeding raw mathematical reward functions to GPT-4 resulted in erratic control values, with only 30% of trials yielding physically consistent magnitude relationships (Section 3.1).
  - *Spatial Heatmap Hallucination:* GPT-4V occasionally misidentified exact coordinates or local temperature values from layout images, though it remained reliable for coarse zone categorization (Section 3.4).
- **Key Reference:** *"Office-in-the-Loop: an investigation into Agentic AI for advanced building HVAC control systems"*, Data-Centric Engineering (2025) 6: e31, Sections 3.1–4.1.

---

### Source 6: Pre-Trained LLMs for Industrial Control (Song et al., Microsoft Research Asia, 2023)

- **Tools & Ecosystem:**
  - Evaluated on the BEAR industrial benchmark. Implements 5 specialized prompt translators:
    1. `metaTranslator`: extracts building type and climate metadata.
    2. `instructionTranslator`: switches heating vs. cooling operational rules based on ambient temperature.
    3. `stateTranslator`: converts numeric sensor vectors into natural language descriptions, rounding continuous floats to nearest integers.
    4. `actionTranslator`: maps discrete integer outputs ($-100$ to $100$) back to continuous valve positions ($-1.0$ to $1.0$).
    5. `feedbackTranslator`: converts environmental step rewards and temperature deltas into qualitative feedback comments.
  - Supported by an Online Buffer and KNN / K-means demonstration selector using Universal Sentence Encoder embeddings (Section 3).
- **Agent Loop & Coordination Architecture:**
  - Closed-loop In-Context Learning (ICL) control loop:
    $s_t \rightarrow \text{Translators} \rightarrow \text{KNN Demonstration Retrieval} \rightarrow \text{GPT-4} \rightarrow a_t \rightarrow \text{BEAR Simulator} \rightarrow \text{FeedbackTranslator} \rightarrow \text{Buffer}$.
- **Physical/Simulated System Interaction:**
  - Interacts with the BEAR HVAC simulation environment (DOE commercial prototype models: OfficeSmall, OfficeMedium, OfficeLarge across ColdDry, CoolDry, WarmDry, MixedDry climates).
- **Validation & Constraint Checking:**
  - Multi-objective physical reward function: penalizes comfort deviation from 22°C (quadratic penalty) and energy consumption (absolute valve opening $|a_i|$).
  - Benchmarked against PPO (trained for 100 million steps) and an MPC oracle with 10-step lookahead ground truth (Section 4.1).
- **Human-in-the-Loop & Autonomy Levels:**
  - Fully autonomous closed-loop operation across 240 simulation steps (10-day continuous control) without human intervention.
- **Error Feedback & Recovery:**
  - Feedback comments injected into historical demonstrations explicitly tell the model how to correct its previous errors (e.g., *"The action for Room 1 shall be decreased as its temperature is higher than the target temperature"*).
- **Long Time-Series & Data Handling:**
  - Floating-point time series tokenization problem addressed by *integer rounding*: rounding all floating-point temperatures to nearest integers significantly boosted GPT-4 reward (1.16 vs 1.07) by improving numerical comprehension (Table 5).
  - KNN retrieval using 512-dimensional embeddings selects only the most relevant historical steps, keeping prompt lengths bounded.
- **Evaluation Metrics & Benchmark:**
  - 10-day (240-step) continuous control trials across 5 seeds. Metrics: Mean reward and standard deviation; robustness under Gaussian noise added to ambient temperature ($\mu=0, \sigma=2$).
- **Reported Failure Modes:**
  - *Negative Transfer from Cross-Building Demonstrations:* Expert demonstrations from other buildings or weather conditions severely degraded performance (reward dropped from 1.23 to 0.86). Historical interactions from the *target* building were vastly superior (Table 2).
  - *Self-Critique Collapse:* Asking GPT-4 to generate its own "self-comments" on demonstrations collapsed reward from 1.16 to 0.59, proving that ungrounded LLM self-reflection induces destructive policy drift (Table 3).
  - *Prompt Over-Specification Conflict:* Combining detailed procedural rules with general task descriptions degraded performance (1.12 $\rightarrow$ 1.07) due to rule conflicts in edge cases (Table 4).
- **Key Reference:** *"Pre-Trained Large Language Models for Industrial Control"*, arXiv:2308.03028, Sections 3–4.

---

### Source 7: Automatic BEM Development & Debugging (Zhang et al., Univ of Arizona / NREL, 2025)

- **Tools & Ecosystem:**
  - 4 specialized agents executing a procedural pipeline:
    1. `Building Description Pre-Processing Agent`: standardizes natural language geometry and loads into metric units.
    2. `IDF Object Information Extraction Agent`: decomposes building into materials, constructions, internal loads, and HVAC loops.
    3. `Single IDF Object Generator Suite`: synthesizes IDF syntax using pre-engineered object templates.
    4. `Debugging Agent`: Python function executing EnergyPlus simulations and parsing `.err` error files (Section 2.2).
- **Agent Loop & Coordination Architecture:**
  - Sequential generation followed by an *iterative simulation-in-the-loop debugging loop*.
  - Debugging Agent operates in closed-loop: runs EnergyPlus $\rightarrow$ extracts severe/fatal errors $\rightarrow$ checks EnergyPlus Input Data Dictionary (IDD) schema $\rightarrow$ surgically patches IDF string $\rightarrow$ re-runs simulation until error count equals zero (Section 2.2.4).
- **Physical/Simulated System Interaction:**
  - Executes EnergyPlus CLI directly via Python subprocess. Generates complete, runnable IDF models from unstructured text descriptions.
- **Validation & Constraint Checking:**
  - *Physics and Syntax Verification via Native Engine:* Relies on EnergyPlus compiler `.err` log. Explicitly searches for `** Severe **` and `** Fatal **` tokens.
  - Template and IDD dictionary matching ensures strict keyword, unit, and field count compliance.
- **Human-in-the-Loop & Autonomy Levels:**
  - Autonomous end-to-end translation and debugging. Case study demonstrated translating building specifications of the NREL iUnit modular building into a fully running model without human code intervention (Section 3).
- **Error Feedback & Recovery:**
  - The Debugging Agent retains a short-term memory buffer of previous error logs across iterations. It isolates specific faulty class and object identifiers and regenerates *only* the erroneous objects while strictly preserving already-validated components (Listing 6).
- **Long Time-Series & Data Handling:**
  - Large simulation logs are pre-filtered: warning messages are suppressed, passing only severe/fatal error strings and relevant IDD schema blocks into the prompt.
- **Evaluation Metrics & Benchmark:**
  - Evaluated on NREL iUnit modular building and comparative benchmarks against naive zero-shot prompting, chain-of-thought, and manual modeling. Metrics: Syntactic correctness, Severe/Fatal error elimination rate, simulation convergence, and modeling turnaround time.
- **Reported Failure Modes:**
  - *Cascading / Hidden Error Trap:* EnergyPlus compiler aborts on early syntax errors, masking downstream HVAC loop connectivity errors. Zero-shot generation fails 100% of the time. Error resolution requires multi-turn iterative feedback (Section 2.2.4).
  - *Catastrophic Overwrite:* Naive LLM debuggers attempt to regenerate the entire IDF file, fixing one error while introducing three new syntax mistakes. Constraining the agent to surgically patch *only* the identified faulty object was required (Section 2.2.4).
- **Key Reference:** *"Automatic Building Energy Model Development and Debugging Using Large Language Models Agentic Workflow"*, Energy and Buildings 327 (2025) 115116 (OSTI: 2480816), Sections 2.1–3.

---

### Source 8: Multi-Agent HEMA (Jung, University of Arizona, 2026)

- **Tools & Ecosystem:**
  - 36 purpose-built domain tools across 3 specialized agents (Section 2.2, Appendix A):
    - *Analysis Agent (18 tools):* `load_energy_data`, `analyze_consumption`, `analyze_appliances`, `compare_energy_periods`, `analyze_peak_hours`, `calculate_rolling_average`, `compare_weekday_weekend`, `analyze_usage_variability`, `estimate_savings`, `identify_phantom_loads`, etc.
    - *Knowledge Agent (8 tools):* RAG vector search over DOE guides and ENERGY STAR manuals, utility rebate lookup, and Open-Meteo weather API.
    - *Control Agent (10 tools):* Smart device discovery, status inspection, parameter bounds validation, schedule creation, and automation rule configuration.
- **Agent Loop & Coordination Architecture:**
  - 3-layer architecture: React/Vite UI $\leftrightarrow$ FastAPI backend $\leftrightarrow$ LangChain/LangGraph multi-agent system (Figure 1).
  - *Self-Consistency Classifier:* routes incoming queries via 4 parallel Chain-of-Thought classification runs with majority voting (Figure 3). Ambiguous ties trigger clarification prompts rather than guessing.
  - Multi-LLM provider cascading fallback: primary model failure triggers automatic failover across OpenAI $\rightarrow$ Ollama $\rightarrow$ Google $\rightarrow$ Anthropic.
- **Physical/Simulated System Interaction:**
  - Ingests real-world household consumption datasets (Pecan Street / Austin Energy). Actuation interacts with a simulated smart-home REST API with JSON device states matching commercial IoT specifications.
- **Validation & Constraint Checking:**
  - *Discovery-First Control Guardrail:* Control Agent must inspect device inventory and operating limits before issuing commands.
  - *Hard Parameter Boundaries:* Thermostat setpoints strictly clamped to 60–85°F; validates mode appropriateness against season.
  - *Two-Stage Safety Gate:* Requires explicit action explanation followed by mandatory user confirmation before mutating device state (Section 2.2).
- **Human-in-the-Loop & Autonomy Levels:**
  - Tiered autonomy: read-only analysis and educational explanations execute autonomously; device state modifications require human-in-the-loop confirmation.
- **Error Feedback & Recovery:**
  - Routing ties route to a `fallback_handler` asking clarifying questions. Tool errors trigger ReAct iterative retries.
- **Long Time-Series & Data Handling:**
  - Raw 15-minute energy consumption CSV files are never dumped into prompt context; 18 deterministic Python analysis tools calculate statistical rollups, rolling averages, and peak-hour metrics on disk, passing only summary JSON to the LLM (Section 2.2).
- **Evaluation Metrics & Benchmark:**
  - Evaluated via LLM-as-simulated-user methodology across 3 personas (budget-conscious parent, newcomer, tech-savvy homeowner) and 7 scenarios (105 test runs).
  - 23 objective metrics across 4 categories: Task Performance (Goal Achievement Rate = 98.1%), Factual Accuracy (Claim Accuracy = 95.9% across 778 verified numerical claims), Interaction Quality (Appropriate Response Rate = 87.0%), and System Efficiency (Latency = 35.6s $\pm$ 103.9s) (Table 1).
- **Reported Failure Modes:**
  - *Turn-Budget Exhaustion:* In multi-device coordination (e.g., preparing house for vacation), extended multi-turn negotiation exceeded maximum conversational turn limits (2 of 105 runs failed) (Section 3.2).
  - *High Latency Chains:* Multi-step data analysis involving sequential tool calls produced high average response latency (35.6s, with variance up to 103s) (Table 1).
- **Key Reference:** *"Multi-Agent Home Energy Management Assistant"*, arXiv:2602.15219, Sections 2–3. Code: `https://github.com/humanbuildingsynergy/HEMA`.

---

## 3. Recurring Patterns & Divergence from Coding-Agent Harnesses

### A. Recurring Architectural Patterns Across Energy/EMS Agent Harnesses

1. **Hierarchical Orchestrator–Specialist Decomposition:**
   - Universal pattern: A central orchestrator (or router classifier) decomposes high-level intent and dispatches tasks to domain specialists (HVAC, DER, Battery, EV, Rates, Verification).
   - Seen in: OptAgent (Orchestrator + 11 Specialists), HEMA (Classifier + 3 Specialists), Agentic HEMS (Orchestrator + WM/DW/EV Specialists), Zhang et al. (4 procedural agents).
2. **Two-Stage Planning to Prevent "Prompt Explosion":**
   - Energy systems require large toolsets (35–72 tools). Injecting all schemas into a single prompt causes catastrophic routing failure. Successful harnesses use two-stage planning: lightweight metadata routing first, followed by just-in-time schema injection for selected tools.
   - Demonstrated quantitatively in OptAgent ($Acc_{plan}$ jumped from 0.22 in C-1 to 0.67 in C-2) and HEMA (classifier routes to sub-agent before exposing the 18 analysis tools).
3. **Offloading Numerical Calculation to Deterministic Helper Tools:**
   - LLMs fail at continuous math, sliding-window cost sums, and multi-tier TOU billing. Every reliable harness embeds dedicated computational tools (`calculate_window_sums`, `eppy`, `pandas`, `Code Interpreter`) rather than allowing the LLM to perform arithmetic.
   - In Agentic HEMS, shifting window cost math to a Python tool enabled 100% MILP optimality. In Song et al., integer rounding was necessary for basic numerical reasoning.
4. **Simulation / Solver in the Verification Loop:**
   - No energy harness trusts LLM outputs directly. Outputs are verified against physics simulation engines (EnergyPlus, BESTOpt, BEAR) or mathematical solvers (MILP).
   - Zhang et al. uses EnergyPlus `.err` logs to drive iterative self-debugging; El Makroum et al. benchmarks against MILP ground truth; OptAgent verifies thermal comfort violations in BESTOpt.
5. **Physical Guardrails and Tiered Autonomy:**
   - Every physical actuation system implements hardcoded parameter clamps (e.g., thermostat 18–26°C or 60–85°F, battery SOC limits) and requires human-in-the-loop confirmation before committing state changes.
   - Seen in Office-in-the-Loop (human double-check + self-consistency mode of 10), HEMA (two-stage user confirmation), and Agentic HEMS (pre-LLM regex defense).

---

### B. Explicit Differences: Energy/EMS Harnesses vs. Coding Agent Harnesses

| Dimension | Coding Agent Harness (e.g., Pi, omp, SWE-bench) | Energy / EMS Agent Harness (ezcross-ems target) |
|---|---|---|
| **Environment & Feedback** | Discrete, deterministic, text-based compiler/test runner (pytest, tsc). Exact stack trace and line numbers. | Continuous, coupled, stochastic cyber-physical systems (thermodynamics, grid frequency, variable solar/weather). Feedback is time-series state. |
| **Verification & Ground Truth** | Unit tests pass/fail ($0$ or $1$), lint checks, build success. | Multi-objective trade-offs: cost vs. thermal comfort vs. battery degradation vs. grid peak. Evaluated via MILP solvers or multi-hour physics simulations. |
| **Action Space** | Textual edits (patch, diff, write file), CLI bash invocations. Infinite discrete token sequences. | Parametric physical setpoints (temperature °C, battery kW charge/discharge, binary appliance start times). Must adhere to hard physical bounds. |
| **State / Data Volume** | Source code files, ASTs, git history (hundreds of lines of text). | Multi-channel, high-frequency continuous time series (1-min to 15-min power, temperature, solar irradiance, TOU price curves). Raw data cannot be pasted into prompt; must be queried via aggregators. |
| **Failure Consequences** | Syntax error, test failure, git rollback ($0$ physical risk). | Thermal discomfort, peak demand penalty, equipment damage (battery overcharging/thermal runaway), power outage, safety hazards. |
| **Autonomy & Safety** | Autonomous edit $\rightarrow$ run test $\rightarrow$ fix loop until green. | Tiered autonomy: read-only analytics can run autonomously; physical actuation requires hard guardrails, feasibility verification, and human confirmation. |
| **Model Scaling Dynamics** | Larger reasoning models monotonically outperform smaller models. | Mid-sized models often fail ("mean well but do harm" plan deviations in OptAgent); small deterministic instruction-following models paired with strong orchestrators frequently beat larger unconstrained models. |

---

## 4. Gaps and Open Questions for ezcross-ems

1. **Closed-Loop LLM + MPC / MILP Hybrid Coupling:**
   - Existing systems either use MILP purely as an external offline benchmark (Agentic HEMS) or use LLMs to guess control setpoints directly (Song et al., Sawada et al.).
   - *Open Question for ezcross-ems:* How should the harness structure a true hybrid where the LLM formulates/updates objective weights, constraint relaxations, and comfort bands based on user dialogue, while the Celery worker dispatches a deterministic MILP/MPC solver to guarantee mathematical feasibility?
2. **Handling Streaming Forecast Uncertainty & Real-Time Receding Horizons:**
   - Current energy agent harnesses evaluate single-day static snapshots (e.g., day-ahead 96-slot prices).
   - *Open Question for ezcross-ems:* How does an LLM agent manage receding-horizon dispatch when PV generation drops abruptly or real-time balancing prices spike mid-day? Does the agent re-plan every 15 minutes, or does it set high-level policy bands for a local deterministic controller?
3. **Agent-Native Tool API Design for Energy Systems:**
   - OptAgent highlighted that human-centric nested schemas cause LLM tool invocation failures.
   - *Open Question for ezcross-ems:* How should FastAPI endpoints and Celery tasks be exposed to FastMCP? Best practice indicates flat, strongly-typed arguments with validated default ranges and minimal nesting.
4. **Multi-Building / Multi-Energy Coordination Scalability:**
   - Almost all evaluated sources focus on single homes or single office zones. District-scale multi-energy hubs (cooling, heating, electricity, hydrogen) with shared grid transformer limits remain unaddressed in multi-agent LLM harnesses.
   - *Open Question for ezcross-ems:* Can hierarchical department-based agent routing (as proposed in OptAgent Lesson 2) scale to multi-asset microgrids without exponential token inflation?
5. **Prompt Injection & Adversarial Security in Grid-Interactive Systems:**
   - Agentic HEMS introduced pre-LLM regex filtering, but demand response signals from aggregators could become an untrusted attack vector (e.g., malicious DR signals triggering grid destabilization). Robust cyber-physical isolation mechanisms are still missing in the literature.
