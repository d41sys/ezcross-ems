# 0001. Grid-Centric Flexibility Directionality

DigiRES adopts the European grid-centric convention for flexibility directionality: Upward Flexibility (`flex_up`) denotes increasing net power injection into the grid or decreasing net withdrawal, while Downward Flexibility (`flex_down`) denotes decreasing injection or increasing withdrawal.

## Context

Prosumers and asset operators frequently conceptualize asset activation—such as charging a battery or turning on a heat pump—as "powering up." However, in European electricity transmission and distribution systems (ENTSO-E, TenneT, Elia, SvK), grid stability requires balancing supply and demand from the network's perspective:
- When grid frequency is low (generation deficit), the system requires upward regulation: assets must inject more power or curtail consumption.
- When grid frequency is high (generation surplus), the system requires downward regulation: assets must curtail injection or consume surplus energy.

## Decision

All calculation engines, optimization algorithms (Rule-Based, MILP, MPC, QMIX), database schemas (`FlexibilityEstimate`), and UI visualizations in DigiRES must adhere to the grid-centric perspective:
- **`flex_up`**: Battery discharging, solar generation boost (if curtailed), heat pump load reduction, EV charging throttling/V2G discharge.
- **`flex_down`**: Battery charging, solar curtailment, heat pump pre-heating/cooling load increase, EV charging acceleration.

## Consequences

- Asset-level metrics (e.g. battery charge state) must be explicitly translated into grid impact at the boundary before market bidding or aggregation.
- Prevents inverted bidding in balancing markets (aFRR, FCR, mFRR) and eliminates sign ambiguity in P2P settlement calculations.
