# TODO — bring back later

## Experiments (hidden from navigation, 2026-09)

`/experiments/**` is hidden from the sidebar and the command palette. The routes still build and are
reachable by URL; nothing was deleted. Forecasting (`/forecasting/**`) and Optimization
(`/optimization/**`) run their own flows and no longer link into `/experiments/**`.

What to bring back when Experiments returns:

1. **Experiments page** — `app/(dashboard)/experiments/page.tsx` → `components/experiments/experiments-client.tsx`
   (list of forecasting + optimisation runs, experiment wizard `components/experiments/experiment-wizard.tsx`,
   results at `/experiments/[id]/results` with the Explanation Lab tab).
2. **Compare feature** — `/experiments/compare` (multi-experiment comparison). Optimization has its own
   `/optimization/compare`; decide whether one compare view serves both.
3. **Models page** — `/experiments/models` (model comparison / benchmarking).

To re-enable navigation:

- Sidebar: add the entry back to `mainItems` in `components/layout/sidebar.tsx`
  (`{ href: '/experiments', label: 'Experiments', icon: <FlaskConical … /> }`).
- Command palette: add the `experiments` navigation route and the `new-experiment` action back in
  `components/command-palette/command-palette.tsx`.
- Breadcrumb labels for `experiments`, `experiments/compare`, `models`, `results` are still in
  `components/layout/breadcrumb.tsx`.

Still pointing at `/experiments/**` while it is hidden (reachable, but not in the nav):

- Dashboard "View all experiments" and recent-run links — `components/dashboard/dashboard-client.tsx`.
- Schedule result "View result" — `components/schedules/schedule-result-card.tsx`.
- `app/(dashboard)/forecasting/[taskId]/runs/[runId]/page.tsx` renders the experiments results page component.
