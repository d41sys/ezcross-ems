# DigiRES User Guide: Explainable AI Features

**Version**: 1.0.0  
**Date**: 2026-07-22  
**Audience**: Energy managers, facility operators, community coordinators

---

## Table of Contents

1. [Introduction](#introduction)
2. [Getting Started](#getting-started)
3. [Understanding Algorithm Recommendations](#understanding-algorithm-recommendations)
4. [Reading SHAP Explanations](#reading-shap-explanations)
5. [Using What-If Analysis](#using-what-if-analysis)
6. [Comparing Multiple Algorithms](#comparing-multiple-algorithms)
7. [Interpreting Rule Extraction](#interpreting-rule-extraction)
8. [Human Override Controls](#human-override-controls)
9. [Compliance Reports](#compliance-reports)
10. [Troubleshooting](#troubleshooting)

---

## Introduction

DigiRES uses advanced AI algorithms to optimize energy dispatch schedules for buildings and districts. This guide explains how to understand and control AI decisions through our Explainable AI (XAI) features.

**What You'll Learn:**
- How AI recommends algorithms for your scenario
- What drives each optimization decision (SHAP explanations)
- How to explore "what-if" scenarios
- How to compare multiple algorithms side-by-side
- When and how to override AI recommendations

**Important**: DigiRES is compliant with EU AI Act Regulation 2024/1689 as a High-Risk AI System. All AI decisions are explainable, logged, and can be overridden by human operators.

---

## Getting Started

### Prerequisites
- Active DigiRES account
- At least one environment with configured buildings and assets
- Completed simulation with one or more algorithms

### Accessing XAI Features

1. Navigate to **Environments** → Select your environment
2. Click **Simulate** → **New Simulation**
3. The system will recommend an algorithm based on your scenario
4. After simulation completes, access explanations in the **Results** page

---

## Understanding Algorithm Recommendations

### Smart Algorithm Selector

When you create a new simulation, DigiRES analyzes your scenario and recommends the best algorithm:

```
┌──────────────────────────────────────────────┐
│ Recommended: SAC (Deep RL)            ⭐    │
│                                              │
│ Why? Single building with 15kWh battery,    │
│ 24-hour optimization horizon.               │
│                                              │
│ SAC provides near-optimal results (95-98%   │
│ of MILP) in <10ms execution time.          │
│                                              │
│ [Use Recommended] [Show All Algorithms]     │
└──────────────────────────────────────────────┘
```

### Recommendation Logic

| Scenario | Recommended Algorithm | Rationale |
|----------|----------------------|-----------|
| Single building, <20 assets | **SAC** (Deep RL) | Fast, near-optimal, best for small problems |
| Single building, high accuracy required | **MILP** (Optimal) | Guaranteed optimal solution, slower |
| District (2+ LECs), network constraints | **QMIX** (Multi-Agent) | Coordinates multiple buildings, handles P2P trading |
| Large problem, speed critical | **Hybrid MILP** | ML warm-start + MILP refinement, fast near-optimal |
| Simple baseline | **Rule-based** | Transparent heuristics, fast, 70-80% optimal |

### Overriding Recommendations

You can always select a different algorithm:

1. Click **Show All Algorithms**
2. Review the full list with expected performance
3. Select your preferred algorithm
4. The system logs your override decision for audit compliance

**Note**: Overrides are logged per EU AI Act Article 14 (Human Oversight).

---

## Reading SHAP Explanations

### What is SHAP?

SHAP (SHapley Additive exPlanations) shows **which factors influenced each decision** in the optimization.

**Important Disclaimer**: SHAP shows **correlation**, not causation. High importance means "this factor was strongly associated with the decision" — not necessarily "this factor caused the decision."

### SHAP Waterfall Chart

After a simulation completes, navigate to the **Explanations** tab:

```
┌─────────────────────────────────────────────────┐
│ SHAP Feature Importance - Hour 18:00           │
│                                                 │
│ Price (€/kWh)        ████████████ +45%         │
│ Battery SOC          ███████ +30%              │
│ PV Generation        ███ +15%                  │
│ Grid Load            ██ +8%                    │
│ Temperature          █ +2%                     │
│                                                 │
│ Decision: Discharge 5.2 kW                     │
│                                                 │
│ [Show All Features] [Simple View]              │
└─────────────────────────────────────────────────┘
```

### Interpreting Feature Importance

- **High Importance (>30%)**: Major decision driver
  - Example: "Price (45%)" means electricity price strongly influenced the discharge decision
  
- **Medium Importance (10-30%)**: Significant factor
  - Example: "Battery SOC (30%)" shows current charge level mattered
  
- **Low Importance (<10%)**: Minor factor
  - Example: "Temperature (2%)" had minimal impact at this hour

### Progressive Disclosure

Click **Show All Features** to see complete breakdown (typically 10-15 features).

Click **Simple View** for top 5 features only (recommended for most users).

---

## Using What-If Analysis

### Counterfactual Scenarios

Explore "What would happen if...?" questions by changing key parameters:

```
┌─────────────────────────────────────────────────┐
│ What-If Analysis                                │
│                                                 │
│ Battery Capacity: [======●====] 15 kWh         │
│                   10 kWh        20 kWh          │
│                                                 │
│ PV Capacity:      [===●=======] 8 kWp          │
│                   0 kWp         15 kWp          │
│                                                 │
│ EV Charge Shift:  [●==========] 0 hours        │
│                   0 hours       6 hours         │
│                                                 │
│ [Generate Counterfactual]                       │
└─────────────────────────────────────────────────┘
```

### Supported Parameters

1. **Battery Capacity** (5-30 kWh)
   - Explore how larger/smaller batteries affect costs
   
2. **PV Capacity** (0-20 kWp)
   - Model adding solar panels or increasing installation size
   
3. **EV Charging Shift** (0-6 hours)
   - Defer EV charging to off-peak hours
   
4. **Price Threshold** (€0.10-€0.50/kWh)
   - Change decision threshold for grid import/export

### Reading Results

After clicking **Generate Counterfactual**, results appear in <10 seconds:

```
┌─────────────────────────────────────────────────┐
│ Counterfactual Result                           │
│                                                 │
│ Scenario: Battery 15 kWh → 20 kWh             │
│                                                 │
│ Cost Impact:    -€3.50/day  (-12%)  ✓         │
│ Grid Import:    -2.3 kWh    (-8%)   ✓         │
│ Self-Consumption: +15%              ✓         │
│                                                 │
│ [View Detailed Comparison]                      │
└─────────────────────────────────────────────────┘
```

**Green checkmarks (✓)**: Improvement vs baseline  
**Red crosses (✗)**: Degradation vs baseline

### Constraints

The system automatically respects **physical constraints**:
- Battery capacity cannot exceed grid connection limits
- PV generation limited by roof area (if defined)
- EV charging must complete before departure time
- Grid limits respected per building connection

**Invalid counterfactuals are rejected** with explanation.

---

## Comparing Multiple Algorithms

### Algorithm Comparison Dashboard

Navigate to **Experiments** → Select simulation → **Compare Algorithms**:

```
┌────────────────────────────────────────────────────────────────┐
│ Algorithm Comparison - Environment: Office Building           │
│                                                                │
│ Selected: 3 algorithms                                         │
│                                                                │
│ ┌──────────┬───────────┬──────────┬───────────┬─────────────┐ │
│ │ Rank │ Algo     │ Cost (€)  │ Time (s) │ Violations │ XAI │ │
│ ├──────────┼───────────┼──────────┼───────────┼─────────────┤ │
│ │ 🏆 1  │ MILP     │ 12.45    │ 8.2      │ 0          │ ✓  │ │
│ │    2  │ SAC      │ 12.51    │ 0.008    │ 0          │ ✓  │ │
│ │    3  │ Rule     │ 14.82    │ 0.002    │ 0          │ ✓  │ │
│ └──────────┴───────────┴──────────┴───────────┴─────────────┘ │
│                                                                │
│ [Sort by Cost ▼] [Export CSV] [Export PNG]                    │
└────────────────────────────────────────────────────────────────┘
```

### Comparison Metrics

- **Cost (€)**: Total daily energy cost (lower is better)
- **Time (s)**: Algorithm execution time
- **Violations**: Count of constraint violations (battery over-discharge, grid limits, etc.)
- **XAI**: Whether explanations are available (✓ = yes)

### Overlaid Time Series Chart

Below the comparison table, view dispatch schedules side-by-side:

```
Power Flow (kW)
     ▲
  10 │     ──── SAC
     │     ──── MILP
   5 │     ──── Rule-based
     │   
   0 ├──────────────────────────────────────►
     │                                    Time
  -5 │
     │
 -10 │
```

**Legend:**
- **Positive values**: Grid import (buying electricity)
- **Negative values**: Grid export (selling electricity)
- **Hover tooltip**: Shows all algorithm values at that timestep

### Toggle Visibility

Click algorithm names in legend to hide/show individual traces.

### Pareto Frontier Plot

For multi-objective comparison (cost vs speed, cost vs emissions):

```
Runtime (s)
     ▲
  10 │                          
     │     ○ Dominated
   5 │     ● MILP (optimal)
     │     
   1 │     ● SAC (non-dominated) 🌟
     │     ● Hybrid (non-dominated)
 0.1 │     ○ Rule-based
     │     
0.01 └──────────────────────────────────────►
     12     13     14     15     16   Cost (€)
```

**Green points (●)**: Pareto-optimal (non-dominated) — no other algorithm is better in ALL dimensions  
**Gray points (○)**: Dominated by at least one other algorithm

**Recommendation**: Choose non-dominated algorithms based on your priorities (cost vs speed).

---

## Interpreting Rule Extraction

### Decision Tree Rules

For Deep RL algorithms (SAC/PPO), we extract human-readable IF-THEN rules:

```
┌─────────────────────────────────────────────────┐
│ Extracted Rules from SAC Policy                 │
│                                                 │
│ Fidelity Score: 92% ✓                          │
│ (Rules match policy actions 92% of the time)   │
│                                                 │
│ Rule 1:                                         │
│ IF price > €0.25/kWh                           │
│    AND soc > 0.8                               │
│    THEN discharge_rate = max                   │
│                                                 │
│ Rule 2:                                         │
│ IF price < €0.15/kWh                           │
│    AND soc < 0.3                               │
│    THEN charge_rate = max                      │
│                                                 │
│ Rule 3:                                         │
│ IF pv_generation > demand                      │
│    AND soc < 0.95                              │
│    THEN charge_from_pv = True                  │
│                                                 │
│ [Show All 8 Rules] [Download PDF]              │
└─────────────────────────────────────────────────┘
```

### Fidelity Score

**Fidelity = accuracy of extracted rules vs actual RL policy**

- **>90%**: Excellent — rules closely approximate policy
- **80-90%**: Good — rules capture most behavior
- **<80%**: Poor — policy too complex for simple rules

**Note**: Low fidelity doesn't mean the policy is wrong, just that it's more nuanced than simple rules can capture.

### Using Extracted Rules

1. **Trust Building**: Verify rules match domain expertise
2. **Debugging**: Identify unexpected policy behaviors
3. **Compliance**: Provide human-readable documentation for audits
4. **Knowledge Transfer**: Share optimization logic with non-technical stakeholders

---

## Human Override Controls

### When to Override

Override AI recommendations when:
- You have domain knowledge the AI lacks (e.g., planned maintenance)
- Compliance or regulatory requirements dictate specific actions
- AI recommendation conflicts with business rules
- Testing alternative strategies

### Override Workflow

1. Navigate to simulation results page
2. Click **Override AI Decision** button (top-right)
3. Select manual algorithm or modify parameters
4. Provide override reason (required for audit trail)
5. Confirm override

```
┌─────────────────────────────────────────────────┐
│ Override AI Recommendation                      │
│                                                 │
│ AI Recommended: SAC (Deep RL)                   │
│                                                 │
│ Override with:                                  │
│ ○ MILP (Optimal)                               │
│ ● Rule-based                                   │
│ ○ Custom parameters                            │
│                                                 │
│ Reason (required):                             │
│ ┌─────────────────────────────────────────┐   │
│ │ Testing conservative baseline strategy  │   │
│ │ for new building commissioning          │   │
│ └─────────────────────────────────────────┘   │
│                                                 │
│ [Cancel] [Confirm Override]                    │
└─────────────────────────────────────────────────┘
```

### Override Logging

All overrides are logged per **EU AI Act Article 14**:
- **Who**: User ID and name
- **What**: Original recommendation vs override choice
- **When**: Timestamp (UTC)
- **Why**: User-provided reason
- **Outcome**: Resulting performance metrics

Access override history: **Settings** → **Audit Trail** → **AI Decision Log**

---

## Compliance Reports

### Generating Reports

For regulatory audits or internal reviews:

1. Navigate to **Compliance** page (sidebar)
2. Select time period and environments
3. Click **Generate Report**
4. Download PDF or CSV format

### Report Contents

```
┌─────────────────────────────────────────────────┐
│ DigiRES Compliance Report                       │
│ EU AI Act Regulation 2024/1689                  │
│                                                 │
│ Generated: 2026-07-22 14:30 UTC                │
│ Period: 2026-06-01 to 2026-06-30               │
│ Environments: Office Building, Warehouse        │
│                                                 │
│ ─── SYSTEM CLASSIFICATION ───                  │
│ High-Risk AI System (Annex III, Point 2)       │
│                                                 │
│ ─── ALGORITHM USAGE ───                        │
│ SAC:         245 simulations                   │
│ MILP:        128 simulations                   │
│ Rule-based:   45 simulations                   │
│ Hybrid MILP:  32 simulations                   │
│                                                 │
│ ─── EXPLAINABILITY ───                         │
│ SHAP explanations generated: 450/450 (100%)    │
│ Average SHAP computation time: 3.2s            │
│ Cache hit rate: 68%                            │
│                                                 │
│ ─── HUMAN OVERSIGHT ───                        │
│ AI recommendations: 450                        │
│ Human overrides: 23 (5.1%)                     │
│ Override reasons documented: 23/23 (100%)      │
│                                                 │
│ ─── AUDIT TRAIL ───                            │
│ All AI decisions logged: ✓                     │
│ Retention period: 5 years                      │
│ Access control: Role-based                     │
│                                                 │
│ [Download Full Report PDF]                     │
└─────────────────────────────────────────────────┘
```

### Compliance Checklist

Per EU AI Act Articles 9-15:

| Article | Requirement | Status |
|---------|-------------|--------|
| 9 | Risk management system | ✓ Complete |
| 10 | Data governance | ✓ Complete |
| 11 | Technical documentation | ✓ Complete |
| 12 | Record-keeping (logs) | ✓ Complete |
| 13 | Transparency & information | ✓ Complete |
| 14 | Human oversight | ✓ Complete |
| 15 | Accuracy, robustness, cybersecurity | ✓ Complete |

Access full documentation: `/docs/compliance/`

---

## Troubleshooting

### SHAP Explanations Missing

**Symptom**: "SHAP explanations not available" message

**Causes**:
1. Explanation still computing in background (wait 5-10s)
2. Algorithm doesn't support SHAP (Rule-based uses templates instead)
3. Simulation failed before completion

**Solution**:
- Refresh page after 10 seconds
- Check simulation status badge (must show "Completed")
- For Rule-based, view extracted rules instead

---

### Counterfactual Generation Fails

**Symptom**: Error message "Invalid counterfactual parameters"

**Causes**:
1. Parameters violate physical constraints
2. Requested configuration exceeds system limits
3. Backend timeout (>10s computation)

**Solution**:
- Reduce parameter changes (e.g., smaller battery capacity increase)
- Check asset limits in environment configuration
- Try single-parameter changes instead of multiple simultaneous

---

### Comparison Dashboard Slow

**Symptom**: Loading spinner for >30s when comparing 5+ algorithms

**Causes**:
1. Too many algorithms selected (>5)
2. Large dataset (annual 8760-hour simulation)
3. Network latency

**Solution**:
- Reduce to 3-4 algorithms for best performance
- Use 24-hour or weekly simulations instead of annual
- Enable "Show top 5 hours only" option for quick comparison

---

### Override Button Disabled

**Symptom**: "Override AI Decision" button grayed out

**Causes**:
1. Insufficient user permissions (requires Editor or Admin role)
2. Simulation not yet completed
3. Already overridden (cannot override twice)

**Solution**:
- Contact workspace admin to upgrade permissions
- Wait for simulation to complete
- To change override, create new simulation

---

## Best Practices

### 1. Start Simple, Add Complexity

- Begin with **Rule-based** algorithm to understand baseline
- Progress to **SAC** for near-optimal performance
- Use **MILP** for validation and high-stakes decisions
- Try **Hybrid MILP** for large problems requiring speed

### 2. Trust But Verify

- Always review SHAP explanations for critical decisions
- Compare AI recommendations against domain expertise
- Use counterfactuals to test edge cases
- Override when business logic dictates

### 3. Document Decisions

- Provide detailed override reasons for audit trail
- Generate monthly compliance reports
- Share extracted rules with stakeholders
- Keep records for 5 years per EU AI Act

### 4. Iterate and Learn

- Use comparison dashboard to understand algorithm trade-offs
- Experiment with what-if analysis for scenario planning
- Track which algorithms work best for your use cases
- Provide feedback to refine AI recommendations

---

## Support

**Technical Issues**: support@digires.eu  
**EU AI Act Compliance Questions**: compliance@digires.eu  
**User Community Forum**: https://community.digires.eu

**Documentation**:
- [API Reference](/docs/API-SPEC.md)
- [Architecture Guide](/docs/ARCHITECTURE.md)
- [EU AI Act Technical Documentation](/docs/compliance/EU_AI_ACT_TECHNICAL_DOCUMENTATION.md)

---

**Last Updated**: 2026-07-22  
**Document Version**: 1.0.0  
**Software Version**: DigiRES 1.0.0
