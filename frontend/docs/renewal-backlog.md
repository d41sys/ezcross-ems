# Frontend Renewal Backlog

Prioritized world-class FE refactoring work. Items are ordered by impact and
dependency. Mark items `[x]` when completed and update the progress document.

## P0 — Foundation (Accessibility & Error Resilience)

- [ ] Add error boundaries to all dashboard routes
  Routes: every `(dashboard)/**/page.tsx` missing `error.tsx` (currently only dashboard, settings, visualization, root have them)
  Impact: prevents blank-screen failures; users see a recovery UI instead of a crashed page

- [ ] Add skip-to-content link and landmark roles to dashboard shell
  Route: `layout/dashboard-shell.tsx`
  Impact: keyboard and screen-reader users can bypass the sidebar and reach main content

- [ ] Add `aria-label` and `role` attributes to sidebar navigation links
  Route: `layout/sidebar.tsx`
  Impact: screen-reader users understand navigation structure; only 2 files in 269 components have ARIA attributes

- [ ] Add focus-visible management to all dialog components
  Routes: `building-detail-dialog`, `lec-detail-dialog`, `create-lec-dialog`, `dataset-upload-dialog`, modals
  Impact: keyboard users can navigate and close dialogs without getting trapped

## P1 — Interaction (Power-User Navigation & Forms)

- [ ] Add global Cmd+K command palette
  Route: dashboard layout
  Impact: power users navigate instantly without sidebar clicks; search across environments, datasets, experiments

- [ ] Add keyboard shortcuts for common actions
  Routes: dashboard shell
  Impact: Cmd+S to save, Cmd+N to create, Escape to close; reduces mouse dependency

- [ ] Add unified form validation UX with inline errors
  Routes: all forms (login, register, create-environment, settings, LEC creation)
  Impact: consistent error feedback; users see inline field errors instead of toast messages

- [ ] Add keyboard navigation to data tables
  Routes: datasets, experiments, library, optimization
  Impact: arrow-key navigation through table rows; Enter to open; Escape to deselect

## P2 — Polish (Perceived Performance & Visual Coherence)

- [ ] Add page transition animations between routes
  Routes: all dashboard transitions
  Impact: reduces jarring page loads; perceived performance improvement

- [ ] Standardize skeleton loading patterns across all routes
  Routes: inconsistent skeletons across dashboard, datasets, experiments, settings
  Impact: visual coherence; users see consistent loading placeholders

- [ ] Unify empty state component usage
  Routes: all list pages (datasets, experiments, library, optimization)
  Impact: branded empty states with illustrations and CTAs instead of raw "No data" text

- [ ] Add `not-found.tsx` for 404 pages in all route groups
  Routes: `(dashboard)`, `(auth)`
  Impact: users see a helpful 404 page instead of a raw error

## P3 — Data (Tables, Search, Real-Time)

- [ ] Build unified DataTable component with sort, filter, pagination
  Routes: datasets, experiments, library
  Impact: consistent data experience; eliminates per-page table reimplementation

- [ ] Add global search across environments, datasets, experiments
  Route: dashboard header
  Impact: users find any resource instantly without navigating to specific pages

- [ ] Add optimistic UI updates for common mutations
  Routes: all create/update/delete actions
  Impact: instant feedback on user actions; reduced perceived latency

- [ ] Add data freshness indicators (stale-while-revalidate)
  Routes: dashboard overview, environment detail, experiment results
  Impact: users know when data is fresh vs cached

## P4 — Mobile (Responsive Layout & Touch)

- [ ] Add responsive sidebar collapse for tablet/mobile
  Route: `layout/dashboard-shell.tsx`, `layout/sidebar.tsx`
  Impact: usable on tablets and small laptops; sidebar collapses to icon rail

- [ ] Add mobile bottom navigation for dashboard
  Route: dashboard layout
  Impact: thumb-friendly navigation on phones; replaces sidebar with bottom tabs

- [ ] Audit and fix touch targets (min 44px) on all interactive elements
  Routes: all
  Impact: mobile usability; WCAG 2.5.5 compliance

- [ ] Add swipe gestures for navigation between detail pages
  Routes: environment detail tabs, experiment tabs
  Impact: natural mobile interaction pattern
