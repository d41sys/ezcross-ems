# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

The primary user is a district energy planner (confirmed by the owner, 2026-11-20). They model a district with its buildings and energy assets, run forecasting and optimisation studies on it, and decide which market services the flexibility should go to.

`docs/problem-statement.md` names TU/e PhDs and researchers as primary users, with TU/e staff and students after them. The owner did not pick that reading in this round; it is recorded here as an open difference, not as a second confirmed audience.

## Product Purpose

Every study is a run that can be rerun, compared with a baseline and handed to the next person (confirmed by the owner, 2026-11-20). The app covers the path from a modelled site to a result: environment, demand profiles, forecasting, optimisation, comparison.

Success for a result is a delta against a baseline scenario. The project KPIs are all written that way (`CONTEXT.md`, "Objectives and target KPIs").

## Positioning

A run in this app keeps what produced it: the site, the data, the algorithm and its settings, and the baseline it is measured against. A notebook or a results folder does not. Two runs can therefore be put side by side, and a new person can repeat one.

## Operating Context

- Runs in a browser and in a desktop window (Electron, ADR 0012) that starts the backend, the frontend and the worker on the user's machine. A lab server is the second place it runs (ADR 0009).
- Heavy calculations cover 8,760 hourly steps and run in a background worker, so a run has waiting, running, failed and finished states.
- Work is organised per environment (one site). Several environments can be open at once. The owner's model for the structure (2026-11-20, "take Canva as a case"): to work on an environment you open it as a tab; inside the tab is a playground where everything is configured and where forecasting and optimisation are run; a dashboard for monitoring exists separately from the tabs.
- Pages today: dashboard, environments (map, assets, simulations, comparison, visualisation, LEC), forecasting (tasks, runs, results), optimisation (new, run, compare), experiments (models, results, compare), schedules, workspaces, library, activity, settings, sign-in and registration, and three public pages.
- Countries in scope: the Netherlands, Sweden, Belgium.

## Capabilities and Constraints

- Terms are fixed in `CONTEXT.md`: Environment, Building, Asset, LEC, baseline, run, day-ahead, Flexibility Region. Asset types: Solar PV, BESS, EV charger, heat pump, thermal storage, CHP, P2X.
- Planning and simulation only. The app does not control devices and is not an operational EMS (`docs/problem-statement.md`, section 3).
- All interface code uses the components in `frontend/components/ui`. Every dashboard page has a loading state. API calls go through `frontend/lib/api.ts`.
- Demo credentials stay on the sign-in page: `demo@digires.eu` / `demo1234`.
- Not binding for the redesign (owner, 2026-11-20): the look decisions of ADR 0015 (decisions 5 and 7), and the Data and Docs panels of decision 8. Environment tabs are kept, as described under Operating Context.
- Undecided: whether the app is called DigiRES in the long run. ADR 0006 and the desktop package call it ezcross-ems; the screens say DigiRES.

## Brand Commitments

Binding (owner, 2026-11-20):

- The name "DigiRES" on screen.
- The current logo mark: `frontend/public/brand/digires.svg`, `digires-full.svg`, `digires-wordmark.svg`.
- The green `#0B6E3B` as the brand colour (also ADR 0015 decisions 3 and 6).

## Evidence on Hand

- A local database with real environments (ids 11 to 14, among them "LEC Template" and "Demo District"), a forecasting task with a finished run, and a finished optimisation run.
- Demonstration sites and partners listed in `CONTEXT.md`.
- Measured page timings for the current build in PR #263.
- No testimonials, customer names, prices or benchmark claims exist. Future work must not invent them. Numbers on screen come from the database or are labelled as sample data.

## Product Principles

1. A result is a difference from a named baseline, never a bare number.
2. The run is the unit of work: it can be repeated, compared and passed on.
3. Real data only. Sample data is labelled as sample data.
4. The site model comes first. Forecasts and optimisations are run inside an environment (owner, 2026-11-20). ADR 0006 asks for the opposite for the separate IoE platform; that applies to `ioe-digires`, not to this app.
5. It plans and simulates. It does not operate equipment.
