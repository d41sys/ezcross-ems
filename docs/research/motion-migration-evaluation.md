# framer-motion → motion/react migration: evaluation

Status: evaluation only, 2026-11-11. Closes #36. No code, dependency or animation behaviour was changed.
Related: Dependabot PR #186 (`framer-motion` 12.43.0 → 14.9.0).

## Summary

- The rename is **not a runtime change**. `motion/react` in the `motion` package is a one-line re-export of `framer-motion` (`export * from 'framer-motion'`, read from `motion@14.9.0/dist/es/react.mjs`), and `motion` pins `framer-motion` to the identical version. Bundling the repo's symbols through either specifier gave byte-identical output (below).
- The real risk is the **12 → 14 version jump** in #186, not the package rename. Motion documents no breaking changes for 13 (React API, except `@emotion/is-prop-valid`) or 14, but the 13.x/14.x changelog changes `layoutId`, `AnimatePresence` and `useSpring` behaviour, which this app uses in its sidebar, tabs, toggle group and route transition.
- Recommendation: land the version bump first (with `framer-motion` kept), after visual QA of the layout animations. Do the rename afterwards as one mechanical PR, when convenient. It is low value and low risk, and not urgent.

## 1. Inventory (frontend/ at `origin/dev` 4987f48d)

Every file importing `framer-motion`. All are `'use client'` (or non-React config), so SSR and App Router constraints are unchanged.

| File | Symbols | Notes |
|---|---|---|
| `components/ui/fade-in.tsx` | `motion`, `AnimatePresence`, `type HTMLMotionProps` | `FadeIn`, `StaggerList`/`StaggerItem`, `PageTransition` (`AnimatePresence mode="wait"` keyed on pathname). `PageTransition` is mounted by `components/layout/dashboard-shell.tsx`, so motion is in the shared dashboard chunk. |
| `components/ui/tabs.tsx` | `motion`, `useReducedMotion` | `layoutId` indicator, panel slide, reduced-motion switch |
| `components/ui/toggle-group.tsx` | `motion` | `layoutId` sliding indicator |
| `components/layout/sidebar.tsx` | `LayoutGroup`, `MotionConfig`, `motion` | `layoutId="sidebar-active-pill"`, `MotionConfig reducedMotion="user"` |
| `components/motion/animated-number.tsx` | `useInView`, `useMotionValue`, `useSpring`, `type SpringOptions` | |
| `components/demonstrations/screens/SetupPage.tsx` | `AnimatePresence`, `motion` | `mode="wait"` |
| `app/(dashboard)/environments/[id]/page.tsx` | `AnimatePresence`, `motion` | `initial={false}` |
| `.storybook/vitest.setup.ts` | `MotionGlobalConfig` | `skipAnimations = true` for story tests |
| `test/components/motion/page-transition.test.tsx` | `vi.mock('framer-motion', …)` | only motion mock in the repo; stubs `AnimatePresence` and `motion.div` |

Non-import references to the package name (all need to change in a rename):

| Location | Reference |
|---|---|
| `frontend/package.json:69` | `"framer-motion": "^12.43.0"` (only motion dependency; no `motion`, `motion-dom`, `motion-utils` direct deps) |
| `frontend/next.config.mjs:85` | `experimental.optimizePackageImports: ['framer-motion', …]` |
| `frontend/.storybook/main.ts:24`, `frontend/vitest.config.ts:48` | Vite `optimizeDeps.include` lists `'framer-motion'` |
| docs | `docs/D4.1-architecture-design.md:285`, `docs/frontend-design-system-playbook.md:388,391,404`, `.hallmark/preflight.json:12` (already stale: `^12.38.0`), `docs/superpowers/plans/2026-04-14-echarts-migration.md:56` (historical; leave) |

Not used anywhere: `LazyMotion`/`m`, `motion/react-client`, `Reorder`, drag, `useScroll`, `emotion`/`styled-components` (the removed optional peer in 13.0 is irrelevant here).

## 2. What the migration is, per the official docs

- Upgrade guide (React): "To upgrade to Motion for React, uninstall `framer-motion` and install `motion`… Then simply swap imports from `"framer-motion"` to `"motion/react"`." <https://motion.dev/docs/react-upgrade-guide>
- 13.0 (React): the only change is that `@emotion/is-prop-valid` is no longer an optional dependency; affects styled-components/Emotion wrapping `motion` components. 14.0: "no breaking changes… deprecates some internal APIs… stricter versioning between Motion's internal dependencies." Same page. JS-API 12/13/14 pages: <https://motion.dev/docs/upgrade-guide> (12.0 changes `hover`/`press`/`inView` vanilla callbacks, not used here).
- Next.js: both routers supported; App Router needs `"use client"` or `import * as motion from "motion/react-client"` for server components. <https://motion.dev/docs/react-installation>. All current consumers are already client components, so nothing to change.
- Changelog 12.43 → 14.9: <https://github.com/motiondivision/motion/blob/main/CHANGELOG.md>. 14.0.0 removes internal APIs kept for 13.0–13.4 compatibility; `motion` and `framer-motion` now pin matching internal versions.
- npm metadata (queried 2026-11-11): `motion@14.12.0` depends on `framer-motion@14.12.0` (exact), `tslib`; `framer-motion@14.12.0` is also `latest` and is not deprecated. Both packages release in lockstep; `framer-motion` remains published and maintained. `framer-motion@14.9.0` peers: `react`, `react-dom`, optional `remix`; the `@emotion/is-prop-valid` peer of 12.43.0 is gone (relevant to the lockfile diff in #186, not to our code).

## 3. SSR / App Router

No difference between specifiers, because `motion/react` re-exports `framer-motion`. Existing behaviour is unchanged: all consumers are client components; `PageTransition` keeps `suppressHydrationWarning`. `motion/react-client` would only help if a server component wanted to render `motion.*` directly, which none does, so there is no reason to adopt it as part of this change.

## 4. Bundle impact (measured)

`pnpm build` could not be run: the machine's disk was full (`ERR_PNPM_ENOSPC` during `pnpm install` in this worktree, ~100 MB free while other agents were also installing), so there is no `next build` First Load JS comparison. Substitute measurement: esbuild 0.25, `bundle+minify`, ESM, `NODE_ENV=production`, `react`/`react-dom` external, importing the exact symbols the repo uses, gzip level default. This isolates motion's own cost; Next's own minifier/splitting will differ slightly.

| Imported symbols | framer-motion 12.43.0 | framer-motion 14.9.0 | `motion@14.9.0` `motion/react` |
|---|---|---|---|
| All repo symbols (`motion`, `AnimatePresence`, `LayoutGroup`, `MotionConfig`, `useInView`, `useMotionValue`, `useSpring`, `useReducedMotion`) | 129.7 kB min / **43.4 kB gz** | 140.6 kB / **48.2 kB gz** | 140.6 kB / **48.2 kB gz** (identical) |
| `animated-number` only (`useInView`, `useMotionValue`, `useSpring`) | 25.4 / 9.9 kB gz | 13.9 / 5.6 kB gz | identical |
| `tabs` only (`motion`, `useReducedMotion`) | 121.2 / 40.2 kB gz | 130.3 / 44.3 kB gz | identical |
| Reference, not used: `LazyMotion` + `m` + `domMax` | 121.5 / 40.3 kB gz | 130.7 / 44.4 kB gz | identical |
| Reference, not used: `LazyMotion` + `m` + `domAnimation` | 75.1 / 26.8 kB gz | 82.1 / 29.9 kB gz | identical |

Findings:

1. Rename: **0 bytes**.
2. 12.43.0 → 14.9.0: **+4.8 kB gzip (+11%)** for the full set of repo symbols, on every route that includes the shared dashboard chunk (`PageTransition`, `Tabs`, sidebar). Only the hook-only chunk (`animated-number`) shrinks (-4.3 kB gz; changelog: `useSpring` 30% smaller in 14.7.0).
3. `LazyMotion` is not a win here. The app relies on `layoutId` (sidebar, tabs, toggle group), which needs `domMax`; that saves only ~3.9 kB gz vs full `motion` (matches the guide, which puts `domMax` at +38 kB and `domAnimation` at +24 kB, <https://motion.dev/docs/react-reduce-bundle-size>). `domAnimation` would cost the layout animations, a behaviour change out of scope. Do not bundle it into the rename.
4. Disk size (`npm view`): `framer-motion` unpackedSize 4.8 MB (12.43.0) vs 8.0 MB (14.9.0); `motion` itself 1.0 MB. This affects install size and CI cache, not the shipped bundle.

Reproduce: in a scratch dir `npm i esbuild fm12@npm:framer-motion@12.43.0 fm14@npm:framer-motion@14.9.0 motion14@npm:motion@14.9.0 react react-dom`, then `esbuild.build({stdin:{contents:"import {…} from 'fm12'"}, bundle:true, minify:true, format:'esm', external:['react','react-dom'], define:{'process.env.NODE_ENV':'"production"'}})` and gzip the output. A real `pnpm build` before/after #186 is still worth running once disk is available.

## 5. Tests

- Only one mock: `test/components/motion/page-transition.test.tsx` mocks `'framer-motion'`. `vi.mock` is keyed on the module specifier, so it must change to `'motion/react'` in the same commit as `fade-in.tsx`, otherwise the mock silently stops applying and the real library runs (the assertion would probably still pass, hiding the break).
- `.storybook/vitest.setup.ts` sets `MotionGlobalConfig.skipAnimations` on the `framer-motion` module instance. Components must resolve to the **same** instance. With `motion` (exact-pinned to a matching `framer-motion`) and no direct `framer-motion` dependency, pnpm resolves one copy. A half-migrated state (some files on `framer-motion`, some on `motion/react`, both direct deps at different versions) can load two copies and the skip-animations flag stops reaching story components. Migrate all sources, the setup file and the mock together and drop the direct `framer-motion` dependency.
- Vite `optimizeDeps.include`: replace `'framer-motion'` with `'motion/react'` in both places. [INFERENCE] Vite should also discover the nested `framer-motion` import itself; confirm with `pnpm test:storybook` that no mid-run re-optimisation occurs (the stated reason for the list).
- The upgrade guide's 11.0 note (render scheduling moved to a microtask; tests asserting styles synchronously must await a frame) predates our 12.43.0 baseline and is already in effect; no action.

## 6. Migration steps (when proceeding)

1. Land #186 (or a newer 14.x bump, see §7) first; verify per §8.
2. Single PR, branch `refactor/<n>-motion-react`:
   - `pnpm remove framer-motion && pnpm add motion@<exact current framer-motion version>` (the lockfile is the only dep change; do not hand-edit it).
   - Rewrite imports (7 source files + setup file + test mock), e.g. `git grep -l "framer-motion" -- frontend/app frontend/components frontend/test frontend/.storybook frontend/vitest.config.ts | xargs sed -i '' -e "s#'framer-motion'#'motion/react'#g" -e 's#"framer-motion"#"motion/react"#g'`, then review with `git diff`. (A community script exists, <https://github.com/motiondivision/motion/discussions/3268>, but it is unofficial and the sed above is equivalent for these files; none uses default or namespace imports.)
   - `next.config.mjs`: `optimizePackageImports` entry `'framer-motion'` → `'motion'`. [INFERENCE] Because `motion/react` is a barrel over `framer-motion`, confirm in a build that the entry does not increase the bundle versus removing it (Next's default list does not include motion, <https://nextjs.org/docs/app/api-reference/config/next-config-js/optimizePackageImports>; both packages declare `sideEffects: false`).
   - Update `.storybook/main.ts`, `vitest.config.ts` (`optimizeDeps.include`), and docs listed in §1 (also fix `.hallmark/preflight.json` version drift).
   - Prose mentions of "framer-motion" in comments (`tabs.tsx`, `toggle-group.tsx`) may stay as library-history wording; update only if the PR wants consistency.
3. Verify: `pnpm typecheck`, `pnpm lint`, `pnpm test`, `pnpm test:storybook`, `pnpm build`; `git grep framer-motion frontend/` should only show comments/docs and the lockfile's transitive entry.

## 7. Interaction with #186

- #186 bumps `frontend/package.json` and `frontend/pnpm-lock.yaml` only (`framer-motion` 12.43.0 → 14.9.0, state OPEN, mergeable). It is a major bump, so Dependabot's `frontend-minor-patch` group (`.github/dependabot.yml`) correctly excluded it. #190 (the minor/patch group) is separate.
- `latest` is already 14.12.0 (2026-11-10). Prefer merging #186 rebased or superseded by 14.12.0 so QA covers a current release; if another agent folds #186 into a combined deps PR, that PR owns the 14.x bump and this migration must be sequenced after it.
- Do not merge the rename concurrently with #186: both modify the same dependency line and lockfile section and conflict. After #186 lands, `pnpm add motion@<same version>` is a trivial follow-up.
- If the rename lands first instead, Dependabot would then track `motion` and close #186 as obsolete; #186's 12→14 risk would simply move to the next `motion` major PR. Sequencing bump-then-rename keeps the two risks separately revertible.

## 8. Risks and QA focus (for the 12 → 14 bump, not the rename)

| Risk | Source | Where it shows up | Check |
|---|---|---|---|
| `layoutId` now animates relative to the nearest `layoutRoot` ancestor; `layoutId` changeable after mount; shared-layout double-scale fix; remount replay fix; rotate/skew interpolation fix | changelog 14.7.0 (layoutRoot, `layoutId` mutable), 14.6.0 (double-scale, replay), 14.3.1 (rotate/skew) | sidebar pill (`LayoutGroup`), tabs underline and vertical rail (Settings), toggle group indicator | Visual: sidebar nav, tabs in Settings, toggle groups; sliding still works inside scroll containers; no jump on route change |
| `AnimatePresence` `mode="wait"` fixes (no dropped children during React transitions; no dropped child while another exit completes; no sticking on reentry); `popLayout` positioning | 13.4.4–13.4.6, 14.7.0 | `PageTransition`, `SetupPage`, environments page | Navigate fast between dashboard routes; confirm content always appears after exit |
| `useSpring` retargeting/size changes (80% faster retarget in 13.3.0; target-switch fix in 14.3.0; 30% smaller in 14.7.0) | changelog 13.3.0, 14.3.0, 14.7.0 | `AnimatedNumber` | Number counters reach final value; replay on re-entry |
| +4.8 kB gz in shared chunk | §4 | all dashboard routes | `pnpm build` First Load JS before/after |
| Removed internal APIs | 14.0.0 | none (no deep imports of `motion-dom`/`motion-utils`; confirmed by grep) | n/a |

Rollback: both changes are pure dependency + import edits. Bump rollback = revert the lockfile/`package.json` commit (`framer-motion@12.43.0`). Rename rollback = revert the single rename commit, which restores `framer-motion` and the original specifiers, with the mock and `optimizeDeps` entries in the same commit so nothing can be half-reverted. Keep the two as separate PRs/commits for that reason.

## 9. Recommendation

1. Treat #186 (or 14.12.0) as the real work: QA per §8, merge when the layout/presence checks pass.
2. Then do the rename as one small mechanical PR (about 12 files, 0 bytes bundle change). The benefit is alignment with the official package name and docs/tooling (upgrade guide, `motion/react-client`, `motion/react-m`); there is no performance or correctness gain. It is safe to defer indefinitely: `framer-motion` is not deprecated and publishes in lockstep.
3. Do not adopt `LazyMotion`/`m` as part of either change (§4.3).
