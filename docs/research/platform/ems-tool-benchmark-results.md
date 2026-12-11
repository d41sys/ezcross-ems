# EMS Tool Reference Benchmark Results (Issue #38)

Measured comparison of `ezcross-ems` dispatch implementations (`solve_milp`, `MILPDispatch`, `solve_mpc`, `solve_rule_based`) against three independent open-source EMS tool reference LP formulations (**PyPSA** `StorageUnit`, **oemof.solph** `GenericStorage`, and **EMHASS / REopt** behind-the-meter economic dispatch) across 24 h, 168 h, and 8,760 h reference sites.

Companion plan: [`docs/research/platform/ems-scope-and-comparison-plan.md`](./ems-scope-and-comparison-plan.md) (§2.5 RS-1 benchmark).
Pure calculation module: [`backend/app/services/calculations/ems_reference_benchmark.py`](../../../backend/app/services/calculations/ems_reference_benchmark.py).
Executable runner: [`backend/scripts/run_ems_tool_benchmark.py`](../../../backend/scripts/run_ems_tool_benchmark.py).

---

## 1. Executive Summary & Acceptance Criteria Proof

| Criterion (Issue #38) | Status | Measured Evidence |
|---|---|---|
| Reference optimisation agrees with `ezcross-ems` AND at least two open-source tools (PyPSA, oemof.solph, EMHASS/REopt) | **Verified** | Under harmonized conventions, all 4 sparse LP formulations (`ezcross_ems_lp`, `pypsa_ref`, `oemof_solph_ref`, `emhass_reopt_ref`) agree to **`0.000e+00 EUR`** spread across 24 h, 168 h, negative-EPEX 24 h, and 8,760 h RS-1 annual sites. Live backend `solve_milp` agrees within **`8.59e-10` – `3.11e-08 EUR`** (bounded solely by `solve_milp`'s 6-decimal output rounding). Native PyPSA and native `oemof.solph` agree to **`0.000e+00 EUR`**. |
| Differences are thoroughly explained and quantified | **Verified** | Every EUR difference between `ezcross-ems` and each tool's native defaults is decomposed into exact step-by-step additive waterfalls (`0.00e+00 EUR` unexplained residual) across 6 mechanisms: cyclic SoC, standing self-discharge loss, battery degradation cost, peak demand charge, PV curtailment under negative EPEX prices, and cost-min vs export-min objectives. |

---

## 2. Side-by-Side Mathematical Formulations

Let $t \in \{0, \dots, H-1\}$ index steps of duration $\Delta t$ (`dt_hours`), with load $d_t$, PV $p^{\text{pv}}_t$, import/export prices $(c^{\text{imp}}_t, c^{\text{exp}}_t)$, grid caps $(P^{\text{imp}}_{\max}, P^{\text{exp}}_{\max})$, battery capacity $E_{\text{nom}}$, power limits $(P^{\text{ch}}_{\max}, P^{\text{dis}}_{\max})$, SoC bounds $[E_{\min}, E_{\max}]$, initial state $E_0$, and efficiencies $(\eta_c, \eta_d)$.

| Aspect | `ezcross-ems` (`solve_milp`) | `ezcross-engine` (`MILPDispatch`) | **PyPSA** (`StorageUnit`, Brown et al. 2018) | **oemof.solph** (`GenericStorage`, Krien et al. 2020) | **EMHASS / REopt** (Lhardy; NREL `REopt.jl`) |
|---|---|---|---|---|---|
| **Variable structure** | $5H$: $(g^{\text{imp}}_t, g^{\text{exp}}_t, p^{\text{ch}}_t, p^{\text{dis}}_t, E_t)$ | $7H$: $5H$ continuous + $2H$ binaries ($BS_t, PS_t$) | $5H$ block-ordered: $(\text{gen\_imp}, \text{gen\_exp}, p^{\text{store}}, p^{\text{disp}}, \text{soc})$ | $5H + 1$: explicit bus flows + $H+1$ storage content vars $C_0 \dots C_H$ | $6H + 1$: BTM flows + $p^{\text{curt}}_t$ + scalar peak epigraph $P_{\text{peak}}$ |
| **Energy balance** | $g^{\text{imp}}_t - g^{\text{exp}}_t + p^{\text{dis}}_t - p^{\text{ch}}_t = d_t - p^{\text{pv}}_t$ | Same + binary mutual exclusivity | Bus KCL: $\text{gen\_imp}_t - \text{gen\_exp}_t + p^{\text{disp}}_t - p^{\text{store}}_t = d_t - p^{\text{pv}}_t$ | `Bus("electricity")` inflow = outflow | $g^{\text{imp}}_t - g^{\text{exp}}_t + p^{\text{dis}}_t - p^{\text{ch}}_t - p^{\text{curt}}_t = d_t - p^{\text{pv}}_t$ |
| **SoC dynamics** | $E_t = E_{t-1} + \eta_c \Delta t p^{\text{ch}}_t - \frac{\Delta t}{\eta_d} p^{\text{dis}}_t$ | Same | $E_t = (1 - \ell)^{\Delta t} E_{t-1} + \eta_c \Delta t p^{\text{store}}_t - \frac{\Delta t}{\eta_d} p^{\text{disp}}_t$ | $C_{t+1} = (1 - \beta)^{\Delta t} C_t - \gamma \Delta t + \eta_{\text{in}} \Delta t f^{\text{in}}_t - \frac{\Delta t}{\eta_{\text{out}}} f^{\text{out}}_t$ | $E_t = (1 - \ell)^{\Delta t} E_{t-1} + \eta_c \Delta t p^{\text{ch}}_t - \frac{\Delta t}{\eta_d} p^{\text{dis}}_t$ |
| **Terminal SoC default** | Free ($E_{H-1} \in [E_{\min}, E_{\max}]$) | Fixed equality $E_{H-1} = E_0$ | Cyclic: fixed $E_{H-1}=E_0$ or periodic wrap $E_{-1} \equiv E_{H-1}$ | `balanced=True`: $C_H = C_0$ | `socfinal = socinit` ($E_{H-1} = E_0$) or floor $E_{H-1} \ge E_0$ |
| **Objective** | $\min \sum_t \Delta t (c^{\text{imp}}_t g^{\text{imp}}_t - c^{\text{exp}}_t g^{\text{exp}}_t)$ | $\min \sum_t (1.0 \cdot g^{\text{exp}}_t + 10^{-6} g^{\text{imp}}_t)$ (export-min) | $\min \sum_t \Delta t (c^{\text{imp}}_t \text{gen\_imp}_t - c^{\text{exp}}_t \text{gen\_exp}_t + c^{\text{disp}} p^{\text{disp}}_t)$ | $\min \sum_t \Delta t (c^{\text{imp}}_t f^{\text{imp}}_t - c^{\text{exp}}_t f^{\text{exp}}_t + c^{\text{in}} f^{\text{in}}_t + c^{\text{out}} f^{\text{out}}_t)$ | $\min \sum_t \Delta t (c^{\text{imp}}_t g^{\text{imp}}_t - c^{\text{exp}}_t g^{\text{exp}}_t + \frac{c^{\text{deg}}}{2}(p^{\text{ch}}_t + p^{\text{dis}}_t)) + c^{\text{peak}} P_{\text{peak}}$ |
| **Extra tariff / physics** | Hourly import/export prices | Cycle cap, ramp rate, no grid-to-battery export | Standing loss $\ell$, marginal storage cost | Relative loss $\beta$, fixed loss $\gamma$, flow costs | Demand charge $c^{\text{peak}} P_{\text{peak}}$, cycling wear $c^{\text{deg}}$, PV curtailment $p^{\text{curt}}_t$ |

### Harmonized Equivalence Proof

Setting $\ell = \beta = \gamma = 0$, $c^{\text{deg}} = c^{\text{peak}} = c^{\text{disp}} = c^{\text{store}} = 0$, $p^{\text{curt}}_t \equiv 0$, `cyclic = balanced = False`, and using the cost-minimizing objective makes all four LP feasible polytopes linearly isomorphic ($C_{t+1} \leftrightarrow E_t$, $C_0 = E_0$, $P_{\text{peak}}$ slack). Solving all four independent sparse constraint matrices with HiGHS yields identical global optima to floating-point precision (`< 1e-9 EUR` across 24 h, 168 h, and 8,760 h, and `< 1e-7 EUR` across 120 randomized fuzz scenarios).

---

## 3. Measured Benchmark Results

All numbers below were generated directly by running:

```bash
cd backend
unset DATABASE_URL
PYTHONPATH=.:../packages/ezcross-engine:../packages/metalearn \
  python -m scripts.run_ems_tool_benchmark --format markdown
```

### 3.1 Scenario 1 — `reference_office_24h` (24 h, 156.0 kWh load, 60.0 kWh PV)

Matches `backend/scripts/compare_dispatch_copies.py` (18 kWh / 4 kW BESS, 10–90% SoC, $\eta_c=\eta_d=0.95$, 10 kW grid cap; native defaults: standing loss `0.001/h`, degradation `0.02 EUR/kWh`, demand charge `0.40 EUR/kW`).

- **Harmonized LP max spread (4 tools)**: `0.000e+00 EUR`
- **Live `solve_milp` vs harmonized LP**: `3.105e-08 EUR` (6-decimal rounding in `solve_milp`)
- **PyPSA native vs oemof.solph native**: `0.000e+00 EUR`

| Tool / Algorithm | Mode | Energy Cost (EUR) | Total Cost (EUR) | Peak Import (kW) | Self-Cons (%) | Cycles | Term SoC (kWh) | Max Bal Err (kW) | Max SoC Err (kWh) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `ezcross_ems_lp` | harmonized | 21.565768 | 21.565768 | 9.000 | 95.26 | 1.392 | 1.800 | 0.00e+00 | 0.00e+00 |
| `pypsa_ref` | harmonized | 21.565768 | 21.565768 | 9.000 | 95.26 | 1.392 | 1.800 | 0.00e+00 | 0.00e+00 |
| `oemof_solph_ref` | harmonized | 21.565768 | 21.565768 | 9.000 | 95.26 | 1.392 | 1.800 | 0.00e+00 | 0.00e+00 |
| `emhass_reopt_ref` | harmonized | 21.565768 | 21.565768 | 9.000 | 95.26 | 1.392 | 1.800 | 0.00e+00 | 0.00e+00 |
| `ezcross_backend_solve_milp` | platform-harmonized | 21.565768 | 21.565768 | 9.000 | 95.26 | 1.392 | 1.800 | 0.00e+00 | 6.84e-07 |
| `ezcross_backend_solve_mpc` | platform | 21.565768 | 21.565768 | 9.000 | 95.26 | 1.392 | 1.800 | 0.00e+00 | 6.84e-07 |
| `ezcross_backend_rule_based` | platform | 24.488295 | 24.488295 | 8.000 | 95.25 | 0.991 | 1.800 | 0.00e+00 | 6.84e-07 |
| `ezcross_engine_MILPDispatch` | platform | 26.401895 | 26.401895 | 8.000 | 95.26 | 0.801 | 9.000 | 0.00e+00 | 8.88e-16 |
| `pypsa_native` | native | 23.521328 | 23.521328 | 9.000 | 95.33 | 1.202 | 9.000 | 0.00e+00 | 4.44e-16 |
| `pypsa_periodic_wrap` | native_periodic_wrap | 22.506670 | 22.506670 | 9.000 | 95.33 | 1.602 | 1.800 | 0.00e+00 | 4.44e-16 |
| `oemof_solph_native` | native | 23.521328 | 23.521328 | 9.000 | 95.33 | 1.202 | 9.000 | 0.00e+00 | 4.44e-16 |
| `emhass_reopt_native` | native | 23.480968 | 26.657537 | 6.860 | 95.26 | 1.202 | 9.000 | 0.00e+00 | 1.78e-15 |
| `ezcross_engine_export_min_lp` | native_export_min | 26.499600 | 26.499600 | 10.000 | 96.70 | 1.374 | 9.000 | 0.00e+00 | 3.55e-15 |

**Additive convention waterfalls (`0.00e+00 EUR` unexplained residual):**

| Target | Total Delta (EUR) | Exact Decomposition |
|---|---:|---|
| `pypsa_native` | `+1.955559` | `cyclic_terminal_soc`: `+1.915200` + `standing_loss_given_cyclic`: `+0.040359` |
| `oemof_solph_native` | `+1.955559` | `balanced_terminal_soc`: `+1.915200` + `loss_rate_given_balanced`: `+0.040359` |
| `emhass_reopt_native` | `+5.091768` | `cyclic_terminal_soc`: `+1.915200` + `battery_degradation_cost`: `+0.432568` + `peak_demand_charge`: `+2.744000` |
| `ezcross_engine_export_min` | `+4.933832` | `cyclic_terminal_soc`: `+1.915200` + `export_min_vs_cost_min_objective`: `+3.018632` |

---

### 3.2 Scenario 2 — `weekly_tou_high_pv_168h` (168 h, 8,349.7 kWh load, 7,420.2 kWh PV)

RS-1 commercial-scale weekly site (250 kWh / 125 kW BESS, 150 kW grid cap; native defaults: standing loss `0.0005/h`, degradation `0.025 EUR/kWh`, demand charge `2.80 EUR/kW`).

- **Harmonized LP max spread (4 tools)**: `0.000e+00 EUR`
- **Live `solve_milp` vs harmonized LP**: `8.587e-10 EUR`
- **PyPSA native vs oemof.solph native**: `0.000e+00 EUR`

| Tool / Algorithm | Mode | Energy Cost (EUR) | Total Cost (EUR) | Peak Import (kW) | Self-Cons (%) | Cycles | Term SoC (kWh) | Max Bal Err (kW) | Max SoC Err (kWh) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `ezcross_ems_lp` | harmonized | 204.831985 | 204.831985 | 150.000 | 83.41 | 7.710 | 25.000 | 1.42e-14 | 2.84e-14 |
| `pypsa_ref` | harmonized | 204.831985 | 204.831985 | 150.000 | 83.41 | 7.710 | 25.000 | 1.42e-14 | 2.84e-14 |
| `oemof_solph_ref` | harmonized | 204.831985 | 204.831985 | 150.000 | 83.41 | 7.710 | 25.000 | 1.42e-14 | 2.84e-14 |
| `emhass_reopt_ref` | harmonized | 204.831985 | 204.831985 | 150.000 | 83.41 | 7.710 | 25.000 | 1.42e-14 | 2.84e-14 |
| `ezcross_backend_solve_milp` | platform-harmonized | 204.831985 | 204.831985 | 150.000 | 83.41 | 7.710 | 25.000 | 2.84e-14 | 7.89e-07 |
| `ezcross_backend_solve_mpc` | platform | 207.802785 | 207.802785 | 150.000 | 83.91 | 7.636 | 64.089 | 1.42e-14 | 7.89e-07 |
| `ezcross_backend_rule_based` | platform | 352.198214 | 352.198214 | 51.059 | 84.16 | 4.805 | 64.089 | 1.42e-14 | 1.45e-06 |
| `ezcross_engine_MILPDispatch` | platform | 350.987877 | 350.987877 | 51.059 | 84.01 | 4.648 | 125.000 | 2.13e-14 | 5.68e-14 |
| `pypsa_native` | native | 218.126964 | 218.126964 | 150.000 | 83.94 | 7.530 | 125.000 | 1.42e-14 | 2.84e-14 |
| `pypsa_periodic_wrap` | native_periodic_wrap | 215.564517 | 215.564517 | 150.000 | 83.94 | 7.666 | 63.596 | 1.42e-14 | 2.84e-14 |
| `oemof_solph_native` | native | 218.126964 | 218.126964 | 150.000 | 83.94 | 7.530 | 125.000 | 1.42e-14 | 2.84e-14 |
| `emhass_reopt_native` | native | 250.556189 | 402.383367 | 39.399 | 83.78 | 6.642 | 125.000 | 1.42e-14 | 2.84e-14 |
| `ezcross_engine_export_min_lp` | native_export_min | 370.482355 | 370.482355 | 51.059 | 89.52 | 20.205 | 125.000 | 2.13e-14 | 2.84e-14 |

**Additive convention waterfalls (`0.00e+00 EUR` unexplained residual):**

| Target | Total Delta (EUR) | Exact Decomposition |
|---|---:|---|
| `pypsa_native` | `+13.294979` | `cyclic_terminal_soc`: `+12.261437` + `standing_loss_given_cyclic`: `+1.033542` |
| `oemof_solph_native` | `+13.294979` | `balanced_terminal_soc`: `+12.261437` + `loss_rate_given_balanced`: `+1.033542` |
| `emhass_reopt_native` | `+197.551382` | `cyclic_terminal_soc`: `+12.261437` + `battery_degradation_cost`: `+46.716536` + `peak_demand_charge`: `+138.573409` |
| `ezcross_engine_export_min` | `+165.650370` | `cyclic_terminal_soc`: `+12.261437` + `export_min_vs_cost_min_objective`: `+153.388932` |

---

### 3.3 Scenario 3 — `peak_demand_negative_epex_24h` (24 h, 1,063.0 kWh load, 708.0 kWh PV)

Stress site with morning/evening demand spikes, negative midday EPEX prices (import down to `-0.05 EUR/kWh`, export down to `-0.07 EUR/kWh`), 120 kWh / 50 kW BESS, 80 kW grid cap; native defaults: standing loss `0.001/h`, degradation `0.03 EUR/kWh`, demand charge `4.00 EUR/kW`, `allow_pv_curtailment_native=True`.

- **Harmonized LP max spread (4 tools)**: `0.000e+00 EUR`
- **Live `solve_milp` vs harmonized LP**: `8.227e-09 EUR`
- **PyPSA native vs oemof.solph native**: `0.000e+00 EUR`

| Tool / Algorithm | Mode | Energy Cost (EUR) | Total Cost (EUR) | Peak Import (kW) | Self-Cons (%) | Cycles | Term SoC (kWh) | Max Bal Err (kW) | Max SoC Err (kWh) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `ezcross_ems_lp` | harmonized | 129.167774 | 129.167774 | 76.000 | 69.31 | 2.369 | 12.000 | 3.55e-15 | 7.11e-15 |
| `pypsa_ref` | harmonized | 129.167774 | 129.167774 | 76.000 | 69.31 | 2.369 | 12.000 | 3.55e-15 | 7.11e-15 |
| `oemof_solph_ref` | harmonized | 129.167774 | 129.167774 | 76.000 | 69.31 | 2.369 | 12.000 | 3.55e-15 | 7.11e-15 |
| `emhass_reopt_ref` | harmonized | 129.167774 | 129.167774 | 76.000 | 69.31 | 2.369 | 12.000 | 3.55e-15 | 7.11e-15 |
| `ezcross_backend_solve_milp` | platform-harmonized | 129.167774 | 129.167774 | 76.000 | 69.31 | 2.369 | 12.000 | 0.00e+00 | 3.50e-07 |
| `ezcross_backend_solve_mpc` | platform | 129.167774 | 129.167774 | 76.000 | 69.31 | 2.369 | 12.000 | 0.00e+00 | 3.50e-07 |
| `ezcross_backend_rule_based` | platform | 160.723753 | 160.723753 | 76.000 | 67.95 | 0.991 | 12.000 | 7.11e-15 | 6.84e-07 |
| `ezcross_engine_MILPDispatch` | platform | 162.889116 | 162.889116 | 80.000 | 67.95 | 1.372 | 60.000 | 0.00e+00 | 2.13e-14 |
| `pypsa_native` | native | 134.967811 | 134.967811 | 76.000 | 69.35 | 2.580 | 60.000 | 3.55e-15 | 7.11e-15 |
| `pypsa_periodic_wrap` | native_periodic_wrap | 133.935883 | 133.935883 | 76.000 | 69.35 | 2.387 | 12.000 | 3.55e-15 | 7.11e-15 |
| `oemof_solph_native` | native | 134.967811 | 134.967811 | 76.000 | 69.35 | 2.580 | 60.000 | 3.55e-15 | 7.11e-15 |
| `emhass_reopt_native` | native | 125.852987 | 330.378978 | 49.714 | 39.86 | 1.575 | 60.000 | 0.00e+00 | 2.49e-14 |
| `ezcross_engine_export_min_lp` | native_export_min | 165.098500 | 165.098500 | 76.275 | 71.37 | 3.171 | 60.000 | 0.00e+00 | 3.55e-15 |

**Additive convention waterfalls (`0.00e+00 EUR` unexplained residual):**

| Target | Total Delta (EUR) | Exact Decomposition |
|---|---:|---|
| `pypsa_native` | `+5.800036` | `cyclic_terminal_soc`: `+5.573684` + `standing_loss_given_cyclic`: `+0.226352` |
| `oemof_solph_native` | `+5.800036` | `balanced_terminal_soc`: `+5.573684` + `loss_rate_given_balanced`: `+0.226352` |
| `emhass_reopt_native` | `+201.211203` | `cyclic_terminal_soc`: `+5.573684` + `battery_degradation_cost`: `+6.158542` + `peak_demand_charge`: `+203.489134` + `pv_curtailment_option`: `-14.010156` |
| `ezcross_engine_export_min` | `+35.930726` | `cyclic_terminal_soc`: `+5.573684` + `export_min_vs_cost_min_objective`: `+30.357042` |

---

### 3.4 Scenario 4 — `annual_rs1_8760h` (8,760 h full year, 451,922.0 kWh load, 237,865.6 kWh PV)

Full-year RS-1 office site (250 kWh / 125 kW BESS, 150 kW grid cap; native defaults: standing loss `0.0005/h`, degradation `0.02 EUR/kWh`, annual peak demand charge `12.0 EUR/kW`). Dense backend `solve_milp` is omitted at 8,760 h because `backend/app/services/optimization/algorithms/milp.py` allocates a dense `2H × 5H` matrix (~6 GB); all four sparse LP tools solve the full year in seconds.

- **Harmonized LP max spread (4 tools)**: `0.000e+00 EUR`
- **PyPSA native vs oemof.solph native**: `0.000e+00 EUR`

| Tool / Algorithm | Mode | Energy Cost (EUR) | Total Cost (EUR) | Peak Import (kW) | Self-Cons (%) | Cycles | Term SoC (kWh) | Max Bal Err (kW) | Max SoC Err (kWh) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `ezcross_ems_lp` | harmonized | 39,226.089037 | 39,226.089037 | 150.000 | 83.25 | 496.640 | 25.000 | 2.84e-14 | 2.84e-14 |
| `pypsa_ref` | harmonized | 39,226.089037 | 39,226.089037 | 150.000 | 83.25 | 496.640 | 25.000 | 2.84e-14 | 2.84e-14 |
| `oemof_solph_ref` | harmonized | 39,226.089037 | 39,226.089037 | 150.000 | 83.25 | 496.640 | 25.000 | 2.84e-14 | 2.84e-14 |
| `emhass_reopt_ref` | harmonized | 39,226.089037 | 39,226.089037 | 150.000 | 83.25 | 496.640 | 25.000 | 2.84e-14 | 2.84e-14 |
| `ezcross_backend_rule_based` | platform | 50,294.610239 | 50,294.610239 | 87.588 | 89.09 | 104.164 | 25.000 | 2.25e-01 | 1.45e-06 |
| `pypsa_native` | native | 39,339.533341 | 39,339.533341 | 150.000 | 83.29 | 497.032 | 125.000 | 2.84e-14 | 2.84e-14 |
| `pypsa_periodic_wrap` | native_periodic_wrap | 39,336.682270 | 39,336.682270 | 150.000 | 83.29 | 497.032 | 25.000 | 2.84e-14 | 2.84e-14 |
| `oemof_solph_native` | native | 39,339.533341 | 39,339.533341 | 150.000 | 83.29 | 497.032 | 125.000 | 2.84e-14 | 2.84e-14 |
| `emhass_reopt_native` | native | 39,546.986453 | 43,321.789836 | 120.539 | 83.24 | 465.668 | 125.000 | 2.84e-14 | 2.84e-14 |
| `ezcross_engine_export_min_lp` | native_export_min | 50,616.391844 | 50,616.391844 | 87.588 | 92.40 | 411.319 | 125.000 | 2.84e-14 | 5.68e-14 |

**Additive convention waterfalls (`0.00e+00 EUR` unexplained residual):**

| Target | Total Delta (EUR) | Exact Decomposition |
|---|---:|---|
| `pypsa_native` | `+113.444304` | `cyclic_terminal_soc`: `+22.789474` + `standing_loss_given_cyclic`: `+90.654830` |
| `oemof_solph_native` | `+113.444304` | `balanced_terminal_soc`: `+22.789474` + `loss_rate_given_balanced`: `+90.654830` |
| `emhass_reopt_native` | `+4,095.700798` | `cyclic_terminal_soc`: `+22.789474` + `battery_degradation_cost`: `+2,444.767822` + `peak_demand_charge`: `+1,628.143502` |
| `ezcross_engine_export_min` | `+11,390.302807` | `cyclic_terminal_soc`: `+22.789474` + `export_min_vs_cost_min_objective`: `+11,367.513333` |

---

## 4. Detailed Explanation of Every Convention Difference

1. **Terminal / Cyclic SoC Boundary (`cyclic_soc` / `balanced=True`)**
   - `ezcross-ems` `solve_milp` leaves terminal SoC free ($E_{H-1} \ge E_{\min}$), so the optimiser systematically depletes stored initial energy down to $E_{\min}$ at the end of the horizon (`7.2 kWh` on 24 h office, `100.0 kWh` on 168 h and 8,760 h sites).
   - **Impact scales inversely with horizon**: `+1.9152 EUR` (**+8.88%**) on 24 h, `+12.2614 EUR` (**+5.99%**) on 168 h, and `+22.7895 EUR` (**+0.058%**) on 8,760 h. Short-horizon benchmarks comparing free-terminal `solve_milp` against cyclic PyPSA/`oemof.solph`/EMHASS will show a ~6–9% artificial gap unless terminal SoC is harmonized.
   - **PyPSA `periodic_wrap` vs fixed terminal**: PyPSA's native `cyclic_state_of_charge=True` wraps $E_{-1} \equiv E_{H-1}$ without pinning $E_0 = 0.5 E_{\text{nom}}$, letting the optimiser start at a cheaper boundary state (`1.8 kWh` on 24 h, saving `1.015 EUR` relative to fixed `9.0 kWh` return).

2. **Standing Self-Discharge Loss (`standing_loss` / `loss_rate`)**
   - PyPSA (`standing_loss`) and `oemof.solph` (`loss_rate`) apply compounded hourly decay $(1 - \ell)^{\Delta t}$ to stored energy, whereas `ezcross-ems` assumes zero self-discharge.
   - **Impact scales linearly with horizon**: `+0.035 EUR` (standalone) / `+0.040 EUR` (cyclic) on 24 h, `+0.973 EUR` on 168 h, and **`+90.655 EUR/yr`** (+0.23%) on 8,760 h.

3. **Battery Throughput Degradation Cost & Negative-EPEX Dissipative Cycling**
   - EMHASS / REopt penalise cycling wear ($c^{\text{deg}} \cdot \frac{1}{2}(p^{\text{ch}}_t + p^{\text{dis}}_t)$). On `annual_rs1_8760h` (`0.02 EUR/kWh`), cycling drops from `496.64` to `466.15` cycles/yr (`-6.1%`) at a pure electricity-bill increase of only `+112.96 EUR/yr` (plus `2,330.75 EUR/yr` accounting wear cost).
   - **Critical LP artefact under negative EPEX prices (`peak_demand_negative_epex_24h`)**: Without degradation cost, PV curtailment, or binary charge/discharge exclusivity, *all four pure LPs* (`solve_milp`, PyPSA, `oemof.solph`, harmonized EMHASS) simultaneously charge (`50.0 kW`) and discharge (`45.125 kW = 50 * 0.95^2`) during negative-export midday hours to dissipate `4.875 kW` as heat rather than pay `-0.07 EUR/kWh` negative export fees. Adding `0.03 EUR/kWh` degradation cost eliminates simultaneous charge/discharge completely (**`45.125 kW -> 0.000 kW`**) and reduces cycling from `2.369` to `1.392` cycles/day.

4. **Peak Demand Charge (`P_peak` Epigraph in REopt / EMHASS)**
   - Without a demand charge, cost-minimizing LPs pack battery charging into the cheapest hours at full grid capacity (`150.0 kW` on 168 h and 8,760 h), creating artificial tariff-arbitrage import spikes.
   - Adding a peak demand charge shaves peak import dramatically: **`150.000 -> 41.041 kW`** (`-72.6%`) standalone on `weekly_tou_high_pv_168h` (for only `+28.17 EUR` extra energy cost), **`76.000 -> 48.950 kW`** (`-35.6%`) on `peak_demand_negative_epex_24h`, and **`150.000 -> 121.333 kW`** (`-19.1%`) on `annual_rs1_8760h`.

5. **PV Curtailment Under Negative Feed-In Prices**
   - On `peak_demand_negative_epex_24h`, allowing PV curtailment (REopt / EMHASS) curtails `415.0 kWh` during negative-export hours, saving **`-15.316 EUR`** standalone (`-14.010 EUR` marginal in the native waterfall) and lowering the pure energy bill below the harmonized baseline (`125.853 EUR` vs `129.168 EUR`).

6. **Objective Choice: `ezcross-ems` Backend (`solve_milp`) vs Engine (`MILPDispatch`)**
   - `backend/.../milp.py` (`solve_milp`) minimizes **electricity cost**, whereas `ezcross_engine/algorithms/milp.py` (`MILPDispatch`) minimizes **grid export** ($\sum (1.0 \, g^{\text{exp}}_t + 10^{-6} g^{\text{imp}}_t)$) with cyclic terminal SoC and binary exclusivity.
   - Ignoring time-varying prices adds **`+3.019 EUR`** on 24 h, **`+153.389 EUR`** on 168 h, and **`+11,367.513 EUR/yr`** (**+29.0%**) on 8,760 h purely from the objective switch (on top of the cyclic SoC delta). Note also that the export-minimizing objective has multiple cost-degenerate optimal schedules, which explains the minor cost spread between `MILPDispatch` (`26.402 EUR`, with `BD <= BS * max(0, demand-pv)` and binary exclusivity) and the relaxed `ezcross_engine_export_min_lp` (`26.500 EUR`).

7. **Platform Implementation Notes Discovered During Benchmarking**
   - **6-decimal rounding in `solve_milp`**: `backend/app/services/optimization/algorithms/milp.py` rounds dispatch outputs to 6 decimal places, producing `3.5e-7` – `7.9e-7 kWh` SoC recurrence residuals and `8.6e-10` – `3.1e-8 EUR` cost differences vs unrounded HiGHS.
   - **Dense LP matrix in `solve_milp`**: `solve_milp` allocates a dense `2H × 5H` NumPy array (~6 GB at 8,760 h); switching to `scipy.sparse.csc_matrix` (as done in `ems_reference_benchmark.py`) enables sub-second 8,760 h solves.
   - **Receding-horizon MPC myopia (`solve_mpc`)**: Matches global MILP on 24 h (`21.566 EUR`), and incurs a `+2.971 EUR` (`+1.45%`) myopia gap on 168 h (`207.803` vs `204.832 EUR`) because its 24 h lookahead cannot anticipate multi-day cloud/weekend transitions.
   - **Rule-based export clipping (`solve_rule_based`)**: On `annual_rs1_8760h`, `solve_rule_based` clips `grid_export_kw = min(excess_pv, grid_limit_kw)` without an explicit curtailment term, producing a `0.225 kW` balance residual during peak summer weekend solar surplus when the battery is full.
