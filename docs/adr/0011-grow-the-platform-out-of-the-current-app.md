# 0011. Grow the Platform out of the Current App, in Place

The platform is built by changing the current app step by step, not by rebuilding it next to the app. Decided by the owner on 2026-11-13, from the inventory in `docs/research/platform/reuse-inventory.md` (issue #201).

## Context

The current app has 33 pages, 75 design-system components, 194 API endpoints, 21 calculation modules with no database access, 38 tables and two agent loops (counts and sources in the inventory). The proposed architecture (`docs/architecture/`) adds parts that have nothing today: a site model with shared rules, a new agent core and a desktop shell.

Options put to the owner: change in place; rebuild next to the app and switch over once; or a mix in which only the canvas and site model are built as a new package. The research has no estimate and no success case for the rebuild, and Goose reverted a combined UI and backend rewrite (`desktop-app-survey.md`).

## Decision

1. **Change in place**, in the roadmap order. New folders only for the site model, the agent core and the desktop shell.
2. **Python agent loop** (`backend/app/services/agent/`): kept until the new agent core passes 20 of 20 evaluation cases with no invented numbers (#222); then retired. Its run, plan and audit tables stay.
3. **Saved environments**: every saved environment migrates to the new site model with no loss. The migration needs test cases built from real saved data.
4. **Duplicate algorithms** (MILP, MPC, QMIX, rule-based in both `backend/app/services/optimization/algorithms/` and `packages/ezcross-engine/`): not decided. They are first compared on one site; the copy to keep is chosen from that result.
5. **Marketing pages** (`frontend/app/(marketing)`, `frontend/components/marketing`): deleted. The login page with the demo credentials stays (AGENTS.md).

## Consequences

- Existing tests keep guarding each step; there is never a second product to maintain.
- Old shapes (the canvas JSON, two version fields) stay until the site-model work replaces them, so the order of steps matters.
- Two agent loops and two algorithm copies exist for a while; each has an exit condition above.
- The lossless promise makes the site-model migration part of #208 and needs fixtures from real data.
- Deleting the marketing pages conflicts with issue #26 (marketing landing page redesign) and its open worktree. Whether `components/demos`, `components/demonstrations` and `components/docs` go with them is checked in the deletion issue before anything is removed.
