# 0003. Separating Gross Market Revenue from Avoided Cost Savings

DigiRES explicitly separates gross cash flows from flexibility market participation (`market_revenue_eur`) from retail electricity bill savings (`avoided_cost_eur`) in all economic calculations and projections.

## Context

Prosumers and district planners derive value through two fundamentally distinct economic mechanisms:
1. **Avoided Cost Savings**: Operational cost reduction achieved by consuming self-generated electricity behind the meter rather than buying from the grid at retail tariffs (including taxes and levies).
2. **Market Revenue**: External financial cash flows earned by trading energy or offering ancillary services (Day-Ahead, aFRR, FCR, GOPACS congestion) to grid operators and wholesale markets.

Lumping these into a single "revenue" or "profit" metric conceals market risk, obscures tariff dependency, and violates financial accounting requirements for commercial prosumers.

## Decision

All financial metrics, schemas (`RevenueProjectionResponse`, `ScenarioKPIs`), and optimization objectives must track and present market revenue and avoided cost savings as separate streams:
- `market_revenue_eur` accounts for capacity reservation and energy activation payments subject to market clearing prices and delivery penalties.
- `avoided_cost_eur` accounts for behind-the-meter self-consumption valued at retail import tariffs (taking into account national regulations such as Dutch post-2027 net metering phaseout).

## Consequences

- Financial reporting and scenario comparison cards provide transparent risk-adjusted payback projections.
- Prevents double-counting of self-consumed energy in market settlement ledgers and P2P community accounting.
