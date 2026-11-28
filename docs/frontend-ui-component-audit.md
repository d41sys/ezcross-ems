# DigiRES UI Component Library Audit

Linear issue: D41-16  
Scope: frontend/components/ui/** plus public-import, token, accessibility, test, story, and consumer evidence.  
Decision: Audit complete. No UI component was deleted, renamed, or rewritten in this deliverable.

## Executive decision

Keep the existing Radix/shadcn-compatible foundation and preserve @/components/ui as the only public feature/app import surface. The library is not ready for cleanup by deletion: the folder currently contains canonical primitives, compatibility wrappers, presentation helpers, FX/shader code, Storybook stories, and private support modules. Fix contracts and migrate consumers first; only then remove proven-zero-use aliases or FX files in a separate approved change.

The approved follow-up order is: (1) field and dialog accessibility contracts, (2) Accordion and Card behavior contracts, (3) explicit canonical/compatibility API documentation, (4) token and FX classification, (5) consumer import migration, and (6) deletion only after a clean zero-import/build/test gate.

## Scope and evidence

- 98 tracked files under frontend/components/ui/**: 62 canonical core/form/display primitives, 20 FX or motion files, 4 compatibility/legacy wrappers, 9 Storybook stories, 2 internal support files, and 1 public barrel.
- Public API: frontend/components/ui/index.ts is 229 lines and exports core primitives, chart code, compatibility aliases, typography/layout helpers, and FX/shader components together.
- Production import contract: static import tracing (excluding tests/E2E and the duplicate frontend/frontend/** subtree) found 69 direct leaf imports across 28 production files outside the UI implementation folder. This violates the playbook rule that feature/app code consumes the barrel. The exact list is below.
- Tests: 29 tracked files under frontend/test/components/ui/**, plus cross-feature tests and 9 stories. Coverage is uneven: canonical Button/Input/Card/Table/Dialog paths have contract tests; many exported helpers and FX files have no direct test evidence.
- Token scan: 9 UI files contain literal hex values. Some are legitimate user-entered/color-art-direction values; they still need explicit exception classification. Dialog, OtpInput, and once-classes also use non-canonical token syntax or hardcoded palette values.
- Verification: cd frontend && pnpm ds:check passed for 0 touched files because the worktree is clean and the scanner defaults to Git-touched source. pnpm typecheck and pnpm test test/components/ui could not start because frontend/node_modules is absent (next and vitest not found). This report does not claim a green typecheck or test suite.
- Measurement caveat: the repository also tracks frontend/frontend/app/(dashboard)/experiments/models/page.tsx and frontend/frontend/docs/tmp-from-frontend.md. They are outside the UI library but can pollute broad frontend import scans; exclude or resolve them before using counts as cleanup gates.

## Approved baseline contract

1. Public imports: app and feature composition use @/components/ui; direct leaf imports are allowed only inside components/ui/** or documented exceptions.
2. Primitive APIs: forward refs where DOM focus/measurement is expected; merge className; accept native props; use explicit controlled/uncontrolled semantics; do not add keyboard handlers to native buttons unless behavior cannot be expressed natively.
3. Accessibility: native semantic elements first; icon-only controls require an accessible name; error/help text must be linked with aria-describedby; invalid controls expose aria-invalid; disclosure triggers expose aria-expanded and control/hidden content association; overlays preserve Radix focus management and scroll containment.
4. Tokens: use semantic --surface-*, --text-*, --border-*, state tokens, node tokens, and approved shadow/radius aliases. Literal colors remain only for user-selected values, chart/FX art direction, or a documented escape hatch.
5. Library guardrails: keep Radix/shadcn, Lucide, TanStack Form, TanStack Query, Zustand, and ECharts. Do not perform a wholesale Radix → Base UI or TanStack Form → React Hook Form migration. No Sonner dependency/import exists in the inspected frontend package despite the execution guide naming it; treat that as a dependency decision for D41-21, not a reason to rewrite the current toast channel here.

## Severity-ranked findings

### High

1. Split field anatomy leaves labels, descriptions, and errors disconnected. input.tsx:6-42 owns label/error/hint through FieldShell and keeps deprecated density; internal/field-shell.tsx:17-33 renders help/error text without IDs; form.tsx:62-108 duplicates a FormField API and generates IDs without passing them to the child control. This creates inconsistent API ownership and prevents reliable aria-describedby/aria-invalid wiring. Follow-up: define one Field anatomy while retaining the public Input/Textarea APIs and TanStack Form; migrate each consumer with focused tests.
2. Dialog composition is split across four contracts. Canonical dialog.tsx:16-93, legacy modal.tsx:22-32, direct DialogPrimitive consumers (for example building-detail-dialog.tsx:372-619), and ad-hoc full-screen/modal=false overrides coexist. Several consumers suppress the canonical close button and pass aria-describedby={undefined}. Follow-up: retain Radix, define canonical title/description/close/scroll/full-screen policy, then migrate exceptions.
3. The public barrel contract is not enforced by consumers. 69 direct leaf imports across 28 production files contradict docs/frontend-design-system-playbook.md:9-13. frontend/.dependency-cruiser.js already warns on this boundary. Follow-up: freeze/export-test the barrel, then migrate feature/app imports in batches; preserve aliases during migration.
4. Card is always visually interactive despite being a non-interactive div. card.tsx:36-48 always adds card-hover; app/globals.css:744-758 changes border, surface, transform, and dark-mode shadow on hover. The current implementation has no interactive prop, so static information cards receive action-like affordance. Follow-up: make static behavior the default and add explicit opt-in behavior only for action cards, after identifying clickable consumers.

### Medium

5. AccordionGroup has implementation wiring but insufficient behavioral coverage. accordion-group.tsx:21-64 does wire autoCollapse and openIndex; the execution-guide claim that the fields are entirely unwired is stale. However, accordion.tsx:81-95 uses aria-hidden without associating the trigger to a panel or preventing focus in collapsed content, and the group test only checks shell classes (data-display-contract.test.tsx:15-29). Follow-up: add targeted controlled/uncontrolled, keyboard, aria-controls, and collapsed-focus tests before styling changes.
6. Empty and OTP naming/roles need a canonical decision. There is no empty.tsx or input-otp.tsx in the tree: only EmptyPanel, EmptyState, and OtpInput exist. EmptyPanel has the operational title/description/action API; EmptyState is a fixed explanatory card mostly exercised by tests. OtpInput has good per-digit labels and paste coverage but lacks a controlled value API and uses brand-500/neutral tokens. Follow-up: document EmptyPanel as the operational composition, retain EmptyState as a deliberate composed fallback until consumers are migrated, and keep OtpInput name/API while adding state and error-linkage tests.
7. FX/shader files are mixed into the public primitive surface. 20 files are exported from the barrel although the static production scan found no feature consumers for most of them; grain-overlay.tsx is live from app/layout.tsx. Intentional hardcoded palettes appear in Aurora, GradientMesh, Liquid, Particles, Matrix, Obsidian, and Glitch FX; internal/once-classes.ts:28 also hardcodes the error halo. Follow-up: classify each FX file as semantic product color, caller-configurable art direction, or documented DS escape; do not blindly replace art colors with energy tokens.
8. Token and variant syntax is inconsistent. Dialog uses bg-black/42; OTP uses brand-500, neutral-*, and text-[var(...)]; once-classes.ts mixes token variables with an inline hex mix; Select, DatePicker, DeleteWarningDialog, and overlays use several radius/surface conventions. Follow-up: inventory canonical surface/radius/focus syntax, then normalize only after visual and consumer evidence.
9. Notification implementation is custom Zustand, not Sonner. toast.tsx + toast-provider.tsx are live and tested; no Sonner package/import was found. Toast items use role=alert and aria-live=assertive (toast-provider.tsx:102-108), which is more interruptive than the web-guideline default for routine async updates. Follow-up: resolve the dependency policy in D41-21; do not introduce a second notification channel during this audit.

### Low

10. Compatibility duplication is explicit but undocumented at the public boundary. dropdown-menu.tsx delegates to dropdown.tsx; color-swatch.tsx delegates to ColorInput; user-card.tsx delegates to User; modal.tsx wraps Dialog; Table exports both compound Table and data-driven DataTable; Spinner coexists with LoadingSpinner. These are migration surfaces, not safe deletion candidates.
11. The barrel mixes feature-level ChartCard with primitives and exposes FX/showcase code. index.ts:8 exports from ../charts/chart-card, while lines 92-195 export FX, PremiumCard, and aliases. Decide whether charts and FX get separate public barrels only after compatibility tests exist.
12. Stories and contract tests do not cover every exported file. Stories cover Button, Badge, Card, Input, Select, Skeleton, Spinner, StatusIndicator, and Tabs. Several exported helpers (for example Kbd, LoadingSpinner, LogoCloud, PremiumCard, Timeline, ToggleGroup, and most FX) have no direct test/story evidence. Treat that as a follow-up coverage gap, not evidence of unused code.

## Direct-import violations (production source)

These imports must migrate to the barrel under the approved sequence. Direct imports inside frontend/components/ui/** are implementation details and are not listed as production violations. The internal/field-shell import is different: it is a private-support boundary leak from feature code and must be resolved through the Field contract rather than re-exported.

- frontend/app/(marketing)/about/page.tsx → heading, text
- frontend/app/(dashboard)/experiments/models/page.tsx → skeleton
- frontend/app/(dashboard)/datasets/page.tsx → error-banner, button, skeleton, dialog
- frontend/app/(dashboard)/dashboard/environments/[id]/loading.tsx → skeleton
- frontend/app/not-found.tsx → heading, text
- frontend/components/visualization/kpi-drawer.tsx → text
- frontend/components/visualization/environment-compare-client.tsx → heading, text
- frontend/components/visualization/hourly-dispatch-chart.tsx → heading
- frontend/components/settings/config-params-section.tsx → skeleton, toast
- frontend/components/lec-panel/lec-detail-dialog.tsx → dialog, internal/field-shell
- frontend/components/experiments/model-comparison-table.tsx → card, badge, skeleton
- frontend/components/experiments/accuracy-chart.tsx → skeleton
- frontend/components/experiments/experiment-wizard.tsx → stepper
- frontend/components/workspace/workspace-switcher.tsx → dropdown-menu, button
- frontend/components/datasets/dataset-upload-zone.tsx → text
- frontend/components/datasets/dataset-upload-dialog.tsx → dialog, button, heading, text
- frontend/components/datasets/dataset-grid-editor.tsx → dialog, button, badge, skeleton, error-banner
- frontend/components/datasets/dataset-table.tsx → button
- frontend/components/charts/chart-card.tsx → card, error-banner
- frontend/components/library/references-tab.tsx → button, input, badge, modal, textarea, skeleton, form, select
- frontend/components/library/datasets-tab.tsx → button, input, badge, modal, skeleton, form, select
- frontend/components/library/simulations-tab.tsx → status-badge, skeleton, input, select
- frontend/components/building-panel/building-detail-dialog.tsx → tabs
- frontend/components/spatial-editor/spatial-context-menu.tsx → context-menu
- frontend/components/demos/demo-country-filter.tsx → text
- frontend/components/demos/demo-site-specs.tsx → skeleton, heading, text
- frontend/components/demos/demo-sites-content.tsx → heading, text
- frontend/components/demos/demo-site-card.tsx → heading, text

## File-by-file inventory

Prod is the count of distinct non-test production files that import the component either directly or by a named public-barrel export. Tests is the static count of test files whose imports or source references name the file/component; it is a coverage signal, not a pass/fail metric. A11y reports observed source signals (aria, role, focus) and requires behavioral review. Tokens reports semantic token references or literal-hex count.

| File | Owner/category | Exported API | Barrel | Prod | Tests | A11y signals | Tokens | Disposition |
|---|---|---|---|---:|---:|---|---|---|
| frontend/components/ui/accordion-group.tsx | core | AccordionGroup, AccordionGroupItem | barrel export | 1 | 1 | aria 0 · role 0 · focus 0 | semantic refs 2 | Keep; normalize contract |
| frontend/components/ui/accordion.tsx | core | Accordion, AccordionProps | barrel export | 0 | 1 | aria 2 · role 0 · focus 4 | semantic refs 9 | Keep/exported; verify consumer |
| frontend/components/ui/aurora-fx.tsx | FX | AuroraFx, AuroraFxProps | barrel export | 0 | 1 | aria 1 · role 0 · focus 0 | raw hex 4 | FX exception; classify usage |
| frontend/components/ui/avatar-group.tsx | display/layout | AvatarGroup | barrel export | 0 | 1 | aria 3 · role 1 · focus 0 | semantic refs 3 | Keep/exported; verify consumer |
| frontend/components/ui/avatar.tsx | display/layout | Avatar | barrel export | 0 | 1 | aria 1 · role 0 · focus 0 | no semantic refs | Keep/exported; verify consumer |
| frontend/components/ui/badge.stories.tsx | story | AllVariants, Default, Brand, Success, Warning, Danger, Info, WithDot, WithDotWarning, WithDotDanger, SmallSize, AllDotsGrid | Storybook only | 0 | 0 | aria 0 · role 0 · focus 0 | semantic refs 1 | Keep reference |
| frontend/components/ui/badge.tsx | display/layout | Badge, badgeVariants, BadgeProps | barrel export | 5 | 2 | aria 1 · role 0 · focus 0 | semantic refs 23 | Keep; normalize contract |
| frontend/components/ui/button.stories.tsx | story | AllVariants, Primary, Secondary, Outline, Ghost, Danger, Loading, LoadingDanger, Disabled, DisabledDanger, ExtraSmall, Small, Large, IconOnly, WithLeadingIcon | Storybook only | 0 | 0 | aria 3 · role 0 · focus 0 | semantic refs 1 | Keep reference |
| frontend/components/ui/button.tsx | core | Button, buttonVariants, ButtonProps | barrel export | 16 | 2 | aria 2 · role 0 · focus 0 | semantic refs 17 | Keep; normalize contract |
| frontend/components/ui/card.stories.tsx | story | AllVariants, Default, SubtleSurface, CanvasSurface, Elevated, ElevationNone, WithFooter, WithBadge, EnergyMetricGrid | Storybook only | 0 | 0 | aria 0 · role 0 · focus 0 | semantic refs 5 | Keep reference |
| frontend/components/ui/card.tsx | core | Card, CardHeader, CardTitle, CardDescription, CardContent, CardFooter, CardProps | barrel export | 16 | 2 | aria 0 · role 0 · focus 0 | semantic refs 8 | Keep; normalize contract |
| frontend/components/ui/carousel.tsx | display/layout | Carousel | barrel export | 0 | 1 | aria 13 · role 5 · focus 9 | semantic refs 2 | Keep/exported; verify consumer |
| frontend/components/ui/checkbox.tsx | core | Checkbox, CheckboxProps | barrel export | 3 | 2 | aria 3 · role 0 · focus 4 | semantic refs 7 | Keep; normalize contract |
| frontend/components/ui/chip.tsx | display/layout | Chip, ChipGroup | barrel export | 0 | 1 | aria 1 · role 1 · focus 0 | semantic refs 15 | Keep/exported; verify consumer |
| frontend/components/ui/chromatic-fx.tsx | FX | ChromaticFx, ChromaticFxProps | barrel export | 0 | 0 | aria 2 · role 0 · focus 0 | no semantic refs | FX exception; classify usage |
| frontend/components/ui/color-input.tsx | forms | ColorInput | barrel export | 0 | 1 | aria 5 · role 2 · focus 0 | raw hex 11 | Keep/exported; verify consumer |
| frontend/components/ui/color-swatch.tsx | alias/legacy | ColorSwatch | barrel export | 0 | 0 | aria 0 · role 0 · focus 0 | no semantic refs | Compatibility alias; migrate |
| frontend/components/ui/context-menu.tsx | core | ContextMenu, ContextMenuTrigger, ContextMenuContent, ContextMenuItem, ContextMenuSeparator, ContextMenuLabel, ContextMenuGroup, ContextMenuPortal, ContextMenuSub, ContextMenuRadioGroup | barrel export | 1 | 0 | aria 0 · role 0 · focus 3 | semantic refs 9 | Keep; normalize contract |
| frontend/components/ui/count-fx.tsx | FX | CountFx, CountFxProps | barrel export | 0 | 0 | aria 0 · role 0 · focus 0 | no semantic refs | FX exception; classify usage |
| frontend/components/ui/crt-fx.tsx | FX | CrtFx, CrtFxProps | barrel export | 0 | 1 | aria 3 · role 0 · focus 0 | no semantic refs | FX exception; classify usage |
| frontend/components/ui/date-picker.tsx | forms | DatePicker | barrel export | 0 | 1 | aria 4 · role 0 · focus 0 | semantic refs 7 | Keep/exported; verify consumer |
| frontend/components/ui/delete-warning-dialog.tsx | core | DeleteWarningDialog | barrel export | 2 | 1 | aria 0 · role 0 · focus 0 | semantic refs 3 | Keep; normalize contract |
| frontend/components/ui/dialog.tsx | core | Dialog, DialogTrigger, DialogPortal, DialogClose, DialogOverlay, DialogContent, DialogHeader, DialogFooter, DialogTitle, DialogDescription | barrel export | 7 | 0 | aria 2 · role 0 · focus 4 | semantic refs 4 | Keep; normalize contract |
| frontend/components/ui/dropdown-menu.tsx | alias/legacy | DropdownMenu, DropdownMenuTrigger, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuShortcut, DropdownMenuGroup, DropdownMenuPortal, DropdownMenuSub, DropdownMenuSubContent, DropdownMenuSubTrigger, DropdownMenuRadioGroup, | not exported | 1 | 0 | aria 0 · role 0 · focus 0 | no semantic refs | Compatibility alias; migrate |
| frontend/components/ui/dropdown.tsx | core | DropdownMenu, DropdownMenuTrigger, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuShortcut, DropdownMenuGroup, DropdownMenuPortal, DropdownMenuSub (+3) | barrel export | 1 | 1 | aria 0 · role 0 · focus 5 | semantic refs 9 | Keep; normalize contract |
| frontend/components/ui/empty-panel.tsx | display/layout | EmptyPanel | barrel export | 1 | 1 | aria 0 · role 0 · focus 0 | semantic refs 2 | Keep; normalize contract |
| frontend/components/ui/empty-state.tsx | display/layout | EmptyState | barrel export | 0 | 3 | aria 0 · role 0 · focus 0 | semantic refs 1 | Keep/exported; verify consumer |
| frontend/components/ui/error-banner.tsx | display/layout | ErrorBanner | barrel export | 14 | 3 | aria 0 · role 1 · focus 0 | semantic refs 8 | Keep; normalize contract |
| frontend/components/ui/fade-in.tsx | FX | FadeIn | not exported | 0 | 0 | aria 0 · role 0 · focus 0 | no semantic refs | FX exception; classify usage |
| frontend/components/ui/file-picker-button.tsx | forms | FilePickerButton | not exported | 0 | 0 | aria 1 · role 0 · focus 0 | no semantic refs | Removal candidate after proof |
| frontend/components/ui/file-upload-button.tsx | forms | FileUploadButton | barrel export | 2 | 1 | aria 1 · role 0 · focus 0 | no semantic refs | Keep; normalize contract |
| frontend/components/ui/filter-toolbar.tsx | forms | FilterToolbar, FilterToolbarOption, FilterToolbarStat | barrel export | 1 | 1 | aria 4 · role 1 · focus 0 | semantic refs 6 | Keep; normalize contract |
| frontend/components/ui/form.tsx | forms | Form, FormField, FormProps, FormFieldProps | barrel export | 6 | 0 | aria 0 · role 1 · focus 0 | semantic refs 2 | Keep; normalize contract |
| frontend/components/ui/glitch-fx.tsx | FX | GlitchFx | barrel export | 0 | 0 | aria 0 · role 0 · focus 0 | raw hex 2 | FX exception; classify usage |
| frontend/components/ui/gradient-mesh-fx.tsx | FX | GradientMeshFx, GradientMeshFxProps | barrel export | 0 | 0 | aria 1 · role 0 · focus 0 | raw hex 5 | FX exception; classify usage |
| frontend/components/ui/grain-overlay.tsx | FX | GrainOverlay | barrel export | 0 | 0 | aria 1 · role 0 · focus 0 | no semantic refs | FX exception; classify usage |
| frontend/components/ui/heading.tsx | display/layout | Heading, HeadingProps | barrel export | 24 | 0 | aria 0 · role 0 · focus 0 | semantic refs 1 | Keep; normalize contract |
| frontend/components/ui/holo-fx.tsx | FX | HoloFx | barrel export | 0 | 0 | aria 0 · role 0 · focus 0 | no semantic refs | FX exception; classify usage |
| frontend/components/ui/index.ts | barrel | all public exports | canonical barrel | 0 | 0 | aria 0 · role 0 · focus 0 | no semantic refs | Public API; rationalize sections |
| frontend/components/ui/input.stories.tsx | story | Default, WithHint, WithError, WithErrorAndHint, Disabled, DensityLg, DensityMd, Password, AllVariants | Storybook only | 0 | 0 | aria 0 · role 0 · focus 0 | no semantic refs | Keep reference |
| frontend/components/ui/input.tsx | forms | Input | barrel export | 15 | 2 | aria 0 · role 0 · focus 0 | no semantic refs | Keep; normalize contract |
| frontend/components/ui/internal/field-shell.tsx | internal | FieldShell | private internal | 1 | 0 | aria 0 · role 1 · focus 0 | semantic refs 3 | Keep private; document invariants |
| frontend/components/ui/internal/once-classes.ts | internal | onceButtonBase, onceFieldBase, onceFieldDefaultState, onceFieldErrorState, oncePanelSurface, onceOverlaySurface, onceSelectionHalo | private internal | 0 | 0 | aria 0 · role 0 · focus 9 | raw hex 1 | Keep private; document invariants |
| frontend/components/ui/kbd.tsx | display/layout | Kbd, KbdProps | barrel export | 0 | 1 | aria 0 · role 0 · focus 0 | semantic refs 1 | Keep/exported; verify consumer |
| frontend/components/ui/layout.tsx | display/layout | Box, Row, Column, Grid, BaseLayoutProps, GridProps, SpaceToken, RadiusToken, ShadowToken, SurfaceToken (+1) | barrel export | 0 | 2 | aria 0 · role 0 · focus 0 | semantic refs 9 | Keep/exported; verify consumer |
| frontend/components/ui/letter-fx.tsx | FX | LetterFx, LetterFxProps | barrel export | 0 | 0 | aria 0 · role 0 · focus 0 | no semantic refs | FX exception; classify usage |
| frontend/components/ui/link.tsx | display/layout | Link, LinkProps | barrel export | 2 | 0 | aria 1 · role 0 · focus 0 | semantic refs 5 | Keep; normalize contract |
| frontend/components/ui/liquid-fx.tsx | FX | LiquidFx, LiquidFxProps | barrel export | 0 | 1 | aria 1 · role 0 · focus 0 | raw hex 5 | FX exception; classify usage |
| frontend/components/ui/loading-spinner.tsx | display/layout | LoadingSpinner | barrel export | 0 | 0 | aria 1 · role 1 · focus 0 | no semantic refs | Keep/exported; verify consumer |
| frontend/components/ui/logo-cloud.tsx | display/layout | LogoCloud | barrel export | 0 | 1 | aria 3 · role 2 · focus 0 | semantic refs 3 | Keep/exported; verify consumer |
| frontend/components/ui/matrix-fx.tsx | FX | MatrixFx, BulgeConfig | barrel export | 0 | 0 | aria 1 · role 0 · focus 0 | raw hex 1 | FX exception; classify usage |
| frontend/components/ui/modal.tsx | alias/legacy | Modal | barrel export | 2 | 1 | aria 0 · role 0 · focus 0 | no semantic refs | Keep; normalize contract |
| frontend/components/ui/noise-fx.tsx | FX | NoiseFx, NoiseFxProps | barrel export | 0 | 1 | aria 1 · role 0 · focus 0 | no semantic refs | FX exception; classify usage |
| frontend/components/ui/notification-banner.tsx | display/layout | NotificationBanner | barrel export | 2 | 1 | aria 6 · role 1 · focus 1 | semantic refs 16 | Keep; normalize contract |
| frontend/components/ui/number-input.tsx | forms | NumberInput | barrel export | 0 | 1 | aria 2 · role 0 · focus 0 | semantic refs 1 | Keep/exported; verify consumer |
| frontend/components/ui/obsidian-fx.tsx | FX | ObsidianFx, ObsidianFxProps | barrel export | 0 | 0 | aria 4 · role 0 · focus 0 | raw hex 1 | FX exception; classify usage |
| frontend/components/ui/otp-input.tsx | forms | OtpInput | barrel export | 0 | 1 | aria 2 · role 2 · focus 4 | semantic refs 3 | Keep/exported; verify consumer |
| frontend/components/ui/pagination.tsx | core | Pagination, PaginationContent, PaginationEllipsis, PaginationItem, PaginationLink, PaginationNext, PaginationPrevious | barrel export | 1 | 0 | aria 5 · role 1 · focus 0 | no semantic refs | Keep; normalize contract |
| frontend/components/ui/particles-fx.tsx | FX | ParticlesFx, ParticlesFxProps | barrel export | 0 | 0 | aria 1 · role 0 · focus 0 | raw hex 1 | FX exception; classify usage |
| frontend/components/ui/password-input.tsx | forms | PasswordInput | barrel export | 0 | 1 | aria 6 · role 1 · focus 4 | semantic refs 5 | Keep/exported; verify consumer |
| frontend/components/ui/premium-card.tsx | FX | PremiumCard, PremiumCardHeader, PremiumCardTitle, PremiumCardDescription, PremiumCardContent, PremiumCardFooter | barrel export | 0 | 0 | aria 1 · role 0 · focus 0 | semantic refs 3 | FX exception; classify usage |
| frontend/components/ui/progress-bar.tsx | display/layout | ProgressBar | barrel export | 1 | 2 | aria 4 · role 1 · focus 0 | semantic refs 8 | Keep; normalize contract |
| frontend/components/ui/radio-button.tsx | forms | RadioButton | barrel export | 0 | 1 | aria 2 · role 1 · focus 4 | semantic refs 7 | Keep/exported; verify consumer |
| frontend/components/ui/reveal-fx.tsx | FX | RevealFx | barrel export | 0 | 0 | aria 0 · role 0 · focus 0 | no semantic refs | FX exception; classify usage |
| frontend/components/ui/select.stories.tsx | story | Default, WithPlaceholder, WithGroups, Disabled, DisabledItem, AllVariants | Storybook only | 0 | 0 | aria 10 · role 0 · focus 0 | no semantic refs | Keep reference |
| frontend/components/ui/select.tsx | core | Select, SelectTrigger, SelectValue, SelectContent, SelectItem, SelectGroup, SelectLabel, SelectSeparator | barrel export | 10 | 1 | aria 0 · role 0 · focus 6 | semantic refs 10 | Keep; normalize contract |
| frontend/components/ui/selection-card.tsx | display/layout | SelectionCard, SelectionCardProps | barrel export | 1 | 0 | aria 5 · role 2 · focus 0 | semantic refs 4 | Keep; normalize contract |
| frontend/components/ui/separator.tsx | core | Separator, SeparatorProps | barrel export | 2 | 0 | aria 1 · role 1 · focus 0 | no semantic refs | Keep; normalize contract |
| frontend/components/ui/shine-fx.tsx | FX | ShineFx, ShineFxProps | barrel export | 0 | 0 | aria 0 · role 0 · focus 0 | no semantic refs | FX exception; classify usage |
| frontend/components/ui/skeleton.stories.tsx | story | AllVariants, Text, Circular, Rectangular, CardPlaceholder, TableRowsPlaceholder | Storybook only | 0 | 0 | aria 0 · role 0 · focus 0 | no semantic refs | Keep reference |
| frontend/components/ui/skeleton.tsx | core | Skeleton | barrel export | 17 | 2 | aria 1 · role 0 · focus 0 | no semantic refs | Keep; normalize contract |
| frontend/components/ui/slider.tsx | forms | Slider, SliderProps | barrel export | 0 | 1 | aria 4 · role 0 · focus 2 | semantic refs 4 | Keep/exported; verify consumer |
| frontend/components/ui/spinner.stories.tsx | story | AllVariants, ExtraSmall, Small, Medium, Large, ExtraLarge, WithCustomAriaLabel, InlineWithText | Storybook only | 0 | 0 | aria 0 · role 0 · focus 0 | no semantic refs | Keep reference |
| frontend/components/ui/spinner.tsx | core | Spinner, SpinnerProps | barrel export | 0 | 1 | aria 1 · role 1 · focus 0 | semantic refs 2 | Keep/exported; verify consumer |
| frontend/components/ui/stack.tsx | display/layout | Stack, VStack, HStack, StackProps | barrel export | 5 | 1 | aria 0 · role 0 · focus 0 | no semantic refs | Keep; normalize contract |
| frontend/components/ui/status-badge.tsx | core | StatusBadge, statusBadgeVariant, StatusBadgeProps | barrel export | 4 | 1 | aria 0 · role 0 · focus 0 | no semantic refs | Keep; normalize contract |
| frontend/components/ui/status-indicator.stories.tsx | story | AllVariants, Online, Offline, Warning, Error, SizeSmall, SizeMedium, SizeLarge, InTableRow | Storybook only | 0 | 0 | aria 0 · role 0 · focus 0 | no semantic refs | Keep reference |
| frontend/components/ui/status-indicator.tsx | core | StatusIndicator, StatusIndicatorProps, StatusColor | barrel export | 1 | 1 | aria 1 · role 1 · focus 0 | no semantic refs | Keep; normalize contract |
| frontend/components/ui/stepper.tsx | display/layout | Stepper, StepperProps, Step, Phase | barrel export | 1 | 0 | aria 8 · role 2 · focus 0 | semantic refs 5 | Keep; normalize contract |
| frontend/components/ui/switch.tsx | forms | Switch | barrel export | 0 | 2 | aria 3 · role 1 · focus 4 | semantic refs 8 | Keep/exported; verify consumer |
| frontend/components/ui/table.tsx | core | Table, TableHeader, TableBody, TableFooter, TableRow, TableHead, TableCell, TableCaption, DataTable, DataTableColumn (+2) | barrel export | 6 | 1 | aria 1 · role 4 · focus 3 | semantic refs 7 | Keep; normalize contract |
| frontend/components/ui/tabs.stories.tsx | story | Default, Line, Pills, WithDisabledTrigger, SingleTab, AllVariants | Storybook only | 0 | 0 | aria 0 · role 0 · focus 0 | no semantic refs | Keep reference |
| frontend/components/ui/tabs.tsx | core | Tabs, TabsList, TabsTrigger, TabsContent, tabsListVariants, tabsTriggerVariants, TabsTriggerProps | barrel export | 6 | 2 | aria 0 · role 0 · focus 8 | semantic refs 10 | Keep; normalize contract |
| frontend/components/ui/tag-input.tsx | forms | TagInput | barrel export | 0 | 1 | aria 2 · role 0 · focus 3 | semantic refs 5 | Keep/exported; verify consumer |
| frontend/components/ui/tag.tsx | display/layout | Tag, TagProps | barrel export | 9 | 1 | aria 0 · role 0 · focus 0 | semantic refs 19 | Keep; normalize contract |
| frontend/components/ui/text.tsx | display/layout | Text, TextProps | barrel export | 33 | 0 | aria 0 · role 0 · focus 0 | semantic refs 5 | Keep; normalize contract |
| frontend/components/ui/textarea.tsx | forms | Textarea | barrel export | 6 | 2 | aria 0 · role 0 · focus 0 | no semantic refs | Keep; normalize contract |
| frontend/components/ui/theme-toggle.tsx | display/layout | ThemeToggle | barrel export | 1 | 1 | aria 1 · role 0 · focus 0 | no semantic refs | Keep; normalize contract |
| frontend/components/ui/tilt-fx.tsx | FX | TiltFx | barrel export | 0 | 0 | aria 0 · role 0 · focus 0 | no semantic refs | FX exception; classify usage |
| frontend/components/ui/timeline.tsx | display/layout | Timeline, TimelineItem | barrel export | 0 | 1 | aria 1 · role 2 · focus 0 | semantic refs 5 | Keep/exported; verify consumer |
| frontend/components/ui/toast-provider.tsx | core | ToastProvider | barrel export | 0 | 1 | aria 9 · role 1 · focus 0 | semantic refs 9 | Keep/exported; verify consumer |
| frontend/components/ui/toast.tsx | core | useToast, Toast, ToastType | barrel export | 2 | 2 | aria 0 · role 0 · focus 0 | no semantic refs | Keep; normalize contract |
| frontend/components/ui/toggle-group.tsx | core | ToggleGroup | barrel export | 0 | 0 | aria 0 · role 0 · focus 0 | semantic refs 4 | Keep/exported; verify consumer |
| frontend/components/ui/toggle.tsx | core | Toggle | barrel export | 1 | 1 | aria 3 · role 1 · focus 4 | semantic refs 6 | Keep; normalize contract |
| frontend/components/ui/tooltip.tsx | core | Tooltip, TooltipTrigger, TooltipContent, TooltipProvider | barrel export | 2 | 1 | aria 0 · role 0 · focus 0 | semantic refs 2 | Keep; normalize contract |
| frontend/components/ui/type-fx.tsx | FX | TypeFx, TypeFxProps | barrel export | 0 | 0 | aria 0 · role 0 · focus 0 | no semantic refs | FX exception; classify usage |
| frontend/components/ui/user-card.tsx | alias/legacy | User as UserCard | not exported | 0 | 0 | aria 0 · role 0 · focus 0 | no semantic refs | Removal candidate after proof |
| frontend/components/ui/user.tsx | display/layout | User, UserCard | barrel export | 0 | 1 | aria 3 · role 0 · focus 0 | semantic refs 4 | Keep/exported; verify consumer |

## Production consumer map

The following static import map records exact production consumers. An empty Prod count in the inventory means no static production import was found; it does not prove runtime unreachability through dynamic loading or external Storybook usage.

- frontend/components/ui/accordion-group.tsx — frontend/components/docs/document-page.tsx
- frontend/components/ui/badge.tsx — frontend/components/datasets/dataset-grid-editor.tsx, frontend/components/docs/document-page.tsx, frontend/components/experiments/model-comparison-table.tsx, frontend/components/library/datasets-tab.tsx, frontend/components/library/references-tab.tsx
- frontend/components/ui/button.tsx — frontend/app/(dashboard)/datasets/page.tsx, frontend/app/(dashboard)/environments/[id]/comparison/page.tsx, frontend/app/(dashboard)/environments/[id]/simulations/page.tsx, frontend/app/(dashboard)/experiments/[id]/results/page.tsx, frontend/components/dashboard/dashboard-overview.tsx, frontend/components/dashboard/simulation-workspace.tsx, frontend/components/dashboard/visualization-workspace.tsx, frontend/components/datasets/dataset-grid-editor.tsx, frontend/components/datasets/dataset-table.tsx, frontend/components/datasets/dataset-upload-dialog.tsx, frontend/components/energy-system/asset-cards.tsx, frontend/components/energy-system/environment-editor-toolbar.tsx, frontend/components/lec-panel/lec-detail-dialog.tsx, frontend/components/library/datasets-tab.tsx, frontend/components/library/references-tab.tsx, frontend/components/workspace/workspace-switcher.tsx
- frontend/components/ui/card.tsx — frontend/app/(dashboard)/experiments/[id]/results/page.tsx, frontend/app/(dashboard)/experiments/compare/page.tsx, frontend/app/(dashboard)/schedules/page.tsx, frontend/components/auth/login-form.tsx, frontend/components/auth/register-form.tsx, frontend/components/charts/chart-card.tsx, frontend/components/dashboard/dashboard-overview.tsx, frontend/components/dashboard/environment-workspace-frame.tsx, frontend/components/docs/document-page.tsx, frontend/components/experiments/model-comparison-table.tsx, frontend/components/experiments/results-kpi-card.tsx, frontend/components/experiments/run-log.tsx, frontend/components/lec-panel/lec-detail-dialog.tsx, frontend/components/optimization/strategy-panel.tsx, frontend/components/settings/settings-client.tsx, frontend/components/visualization/environment-compare-client.tsx
- frontend/components/ui/checkbox.tsx — frontend/components/dashboard/building-workspace.tsx, frontend/components/dashboard/dashboard-run-simulation-modal.tsx, frontend/components/dashboard/visualization-workspace.tsx
- frontend/components/ui/context-menu.tsx — frontend/components/spatial-editor/spatial-context-menu.tsx
- frontend/components/ui/delete-warning-dialog.tsx — frontend/app/(dashboard)/schedules/page.tsx, frontend/components/experiments/experiment-card.tsx
- frontend/components/ui/dialog.tsx — frontend/app/(dashboard)/datasets/page.tsx, frontend/app/(dashboard)/schedules/page.tsx, frontend/components/dashboard/create-project-env-modal.tsx, frontend/components/datasets/dataset-grid-editor.tsx, frontend/components/datasets/dataset-upload-dialog.tsx, frontend/components/experiments/experiment-wizard.tsx, frontend/components/lec-panel/lec-detail-dialog.tsx
- frontend/components/ui/dropdown-menu.tsx — frontend/components/workspace/workspace-switcher.tsx
- frontend/components/ui/dropdown.tsx — frontend/components/energy-system/environment-editor-toolbar.tsx
- frontend/components/ui/empty-panel.tsx — frontend/app/(dashboard)/schedules/page.tsx
- frontend/components/ui/error-banner.tsx — frontend/app/(dashboard)/datasets/page.tsx, frontend/app/(dashboard)/experiments/[id]/results/page.tsx, frontend/app/(dashboard)/experiments/page.tsx, frontend/app/(dashboard)/schedules/page.tsx, frontend/components/auth/login-form.tsx, frontend/components/auth/register-form.tsx, frontend/components/building-panel/building-detail-dialog.tsx, frontend/components/charts/chart-card.tsx, frontend/components/dashboard/create-project-env-modal.tsx, frontend/components/dashboard/dashboard-overview.tsx, frontend/components/datasets/dataset-grid-editor.tsx, frontend/components/experiments/experiment-wizard.tsx, frontend/components/optimization/strategy-panel.tsx, frontend/components/settings/settings-client.tsx
- frontend/components/ui/file-upload-button.tsx — frontend/components/dashboard/building-profile-upload.tsx, frontend/components/energy-system/properties-panel.tsx
- frontend/components/ui/filter-toolbar.tsx — frontend/components/experiments/experiment-list.tsx
- frontend/components/ui/form.tsx — frontend/components/auth/login-form.tsx, frontend/components/auth/register-form.tsx, frontend/components/dashboard/create-project-env-modal.tsx, frontend/components/datasets/dataset-edit-panel.tsx, frontend/components/library/datasets-tab.tsx, frontend/components/library/references-tab.tsx
- frontend/components/ui/heading.tsx — frontend/app/(dashboard)/environments/[id]/comparison/page.tsx, frontend/app/(dashboard)/environments/[id]/simulations/page.tsx, frontend/app/(marketing)/about/page.tsx, frontend/app/not-found.tsx, frontend/components/auth/login-form.tsx, frontend/components/dashboard/building-profile-upload.tsx, frontend/components/dashboard/building-workspace.tsx, frontend/components/dashboard/create-project-env-modal.tsx, frontend/components/dashboard/dashboard-create-scenario-modal.tsx, frontend/components/dashboard/dashboard-run-simulation-modal.tsx, frontend/components/dashboard/simulation-workspace.tsx, frontend/components/dashboard/visualization-workspace.tsx, frontend/components/datasets/dataset-upload-dialog.tsx, frontend/components/demos/demo-site-card.tsx, frontend/components/demos/demo-site-specs.tsx, frontend/components/demos/demo-sites-content.tsx, frontend/components/energy-system/environment-editor-toolbar.tsx, frontend/components/energy-system/scenarios/scenario-panel.tsx, frontend/components/experiments/experiment-wizard.tsx, frontend/components/library/datasets-tab.tsx, frontend/components/library/references-tab.tsx, frontend/components/settings/settings-client.tsx, frontend/components/visualization/environment-compare-client.tsx, frontend/components/visualization/hourly-dispatch-chart.tsx
- frontend/components/ui/input.tsx — frontend/app/(dashboard)/environments/[id]/simulations/page.tsx, frontend/app/(dashboard)/schedules/page.tsx, frontend/components/auth/login-form.tsx, frontend/components/auth/register-form.tsx, frontend/components/building-panel/building-info-form.tsx, frontend/components/dashboard/create-project-env-modal.tsx, frontend/components/dashboard/dashboard-create-scenario-modal.tsx, frontend/components/energy-system/properties-panel.tsx, frontend/components/experiments/experiment-wizard.tsx, frontend/components/lec-panel/lec-detail-dialog.tsx, frontend/components/library/datasets-tab.tsx, frontend/components/library/references-tab.tsx, frontend/components/library/simulations-tab.tsx, frontend/components/optimization/strategy-panel.tsx, frontend/components/settings/settings-client.tsx
- frontend/components/ui/internal/field-shell.tsx — frontend/components/lec-panel/lec-detail-dialog.tsx
- frontend/components/ui/link.tsx — frontend/components/auth/login-form.tsx, frontend/components/auth/register-form.tsx
- frontend/components/ui/modal.tsx — frontend/components/library/datasets-tab.tsx, frontend/components/library/references-tab.tsx
- frontend/components/ui/notification-banner.tsx — frontend/components/dashboard/environment-workspace-frame.tsx, frontend/components/docs/document-page.tsx
- frontend/components/ui/pagination.tsx — frontend/components/experiments/experiment-list.tsx
- frontend/components/ui/progress-bar.tsx — frontend/app/(dashboard)/experiments/[id]/results/page.tsx
- frontend/components/ui/select.tsx — frontend/components/dashboard/dashboard-create-scenario-modal.tsx, frontend/components/dashboard/dashboard-run-simulation-modal.tsx, frontend/components/experiments/wizard-steps/step-algorithms.tsx, frontend/components/experiments/wizard-steps/step-dataset.tsx, frontend/components/lec-panel/lec-detail-dialog.tsx, frontend/components/library/datasets-tab.tsx, frontend/components/library/references-tab.tsx, frontend/components/library/simulations-tab.tsx, frontend/components/optimization/strategy-panel.tsx, frontend/components/visualization/environment-visualization-client.tsx
- frontend/components/ui/selection-card.tsx — frontend/components/experiments/wizard-steps/step-dataset.tsx
- frontend/components/ui/separator.tsx — frontend/components/auth/login-form.tsx, frontend/components/layout/marketing-shell.tsx
- frontend/components/ui/skeleton.tsx — frontend/app/(dashboard)/dashboard/environments/[id]/loading.tsx, frontend/app/(dashboard)/datasets/page.tsx, frontend/app/(dashboard)/experiments/[id]/results/page.tsx, frontend/app/(dashboard)/experiments/compare/page.tsx, frontend/app/(dashboard)/experiments/models/page.tsx, frontend/app/(dashboard)/experiments/page.tsx, frontend/app/(dashboard)/schedules/page.tsx, frontend/components/datasets/dataset-grid-editor.tsx, frontend/components/demos/demo-site-specs.tsx, frontend/components/experiments/accuracy-chart.tsx, frontend/components/experiments/model-comparison-table.tsx, frontend/components/experiments/wizard-steps/step-building.tsx, frontend/components/library/datasets-tab.tsx, frontend/components/library/references-tab.tsx, frontend/components/library/simulations-tab.tsx, frontend/components/settings/config-params-section.tsx, frontend/components/visualization/environment-visualization-client.tsx
- frontend/components/ui/stack.tsx — frontend/components/dashboard/building-workspace.tsx, frontend/components/dashboard/dashboard-overview.tsx, frontend/components/dashboard/environment-workspace-frame.tsx, frontend/components/dashboard/simulation-workspace.tsx, frontend/components/dashboard/visualization-workspace.tsx
- frontend/components/ui/status-badge.tsx — frontend/app/(dashboard)/experiments/[id]/results/page.tsx, frontend/components/dashboard/dashboard-overview.tsx, frontend/components/experiments/experiment-card.tsx, frontend/components/library/simulations-tab.tsx
- frontend/components/ui/status-indicator.tsx — frontend/components/dashboard/dashboard-overview.tsx
- frontend/components/ui/stepper.tsx — frontend/components/experiments/experiment-wizard.tsx
- frontend/components/ui/table.tsx — frontend/app/(dashboard)/experiments/[id]/results/page.tsx, frontend/app/(dashboard)/experiments/compare/page.tsx, frontend/components/data-import/csv-upload.tsx, frontend/components/docs/document-page.tsx, frontend/components/lec-panel/lec-detail-dialog.tsx, frontend/components/visualization/environment-compare-client.tsx
- frontend/components/ui/tabs.tsx — frontend/app/(dashboard)/schedules/page.tsx, frontend/components/building-panel/building-detail-dialog.tsx, frontend/components/docs/document-page.tsx, frontend/components/energy-system/environment-editor-toolbar.tsx, frontend/components/experiments/results-chart.tsx, frontend/components/lec-panel/lec-detail-dialog.tsx
- frontend/components/ui/tag.tsx — frontend/app/(dashboard)/experiments/[id]/results/page.tsx, frontend/app/(dashboard)/experiments/compare/page.tsx, frontend/app/(dashboard)/schedules/page.tsx, frontend/components/dashboard/environment-workspace-frame.tsx, frontend/components/docs/document-page.tsx, frontend/components/experiments/results-chart.tsx, frontend/components/experiments/run-log.tsx, frontend/components/experiments/wizard-steps/step-algorithms.tsx, frontend/components/experiments/wizard-steps/step-dataset.tsx
- frontend/components/ui/text.tsx — frontend/app/(dashboard)/environments/[id]/comparison/page.tsx, frontend/app/(dashboard)/environments/[id]/simulations/page.tsx, frontend/app/(dashboard)/experiments/[id]/results/page.tsx, frontend/app/(dashboard)/experiments/compare/page.tsx, frontend/app/(marketing)/about/page.tsx, frontend/app/not-found.tsx, frontend/components/auth/login-form.tsx, frontend/components/auth/register-form.tsx, frontend/components/building-panel/building-detail-dialog.tsx, frontend/components/dashboard/building-profile-upload.tsx, frontend/components/dashboard/building-workspace.tsx, frontend/components/dashboard/create-project-env-modal.tsx, frontend/components/dashboard/dashboard-create-scenario-modal.tsx, frontend/components/dashboard/dashboard-home.tsx, frontend/components/dashboard/dashboard-overview.tsx, frontend/components/dashboard/dashboard-run-simulation-modal.tsx, frontend/components/datasets/dataset-upload-dialog.tsx, frontend/components/datasets/dataset-upload-zone.tsx, frontend/components/demos/demo-country-filter.tsx, frontend/components/demos/demo-site-card.tsx, frontend/components/demos/demo-site-specs.tsx, frontend/components/demos/demo-sites-content.tsx, frontend/components/energy-system/asset-cards.tsx, frontend/components/energy-system/properties-panel.tsx, frontend/components/energy-system/scenarios/scenario-panel.tsx, frontend/components/experiments/experiment-list.tsx, frontend/components/experiments/experiment-wizard.tsx, frontend/components/experiments/results-kpi-card.tsx, frontend/components/experiments/wizard-steps/step-dataset.tsx, frontend/components/lec-panel/lec-detail-dialog.tsx, frontend/components/settings/settings-client.tsx, frontend/components/visualization/environment-compare-client.tsx, frontend/components/visualization/kpi-drawer.tsx
- frontend/components/ui/textarea.tsx — frontend/app/(dashboard)/schedules/page.tsx, frontend/components/building-panel/building-info-form.tsx, frontend/components/dashboard/create-project-env-modal.tsx, frontend/components/datasets/dataset-edit-panel.tsx, frontend/components/energy-system/properties-panel.tsx, frontend/components/library/references-tab.tsx
- frontend/components/ui/theme-toggle.tsx — frontend/components/layout/marketing-shell.tsx
- frontend/components/ui/toast.tsx — frontend/components/settings/config-params-section.tsx, frontend/components/settings/settings-client.tsx
- frontend/components/ui/toggle.tsx — frontend/components/settings/settings-client.tsx
- frontend/components/ui/tooltip.tsx — frontend/components/energy-system/environment-editor-toolbar.tsx, frontend/components/providers/index.tsx

## Approved cleanup and migration sequence

### Phase 0 — Freeze evidence (this audit)

- Keep all 98 tracked UI files.
- Preserve every existing @/components/ui export and compatibility alias.
- Record direct imports, barrel exports, test/story evidence, token/a11y signals, and the duplicate frontend/frontend/** measurement caveat.
- Do not delete, rename, rewrite, format, or bulk-migrate components.

### Phase 1 — Contract foundations

1. Define the canonical Field anatomy. Keep Input, Textarea, Form, and TanStack Form. Connect label, hint, error, aria-describedby, aria-invalid, IDs, and required state consistently.
2. Define the canonical Radix Dialog policy: required title/description, close-button behavior, modal=false exception, full-screen exception, scroll containment, and tokenized overlay/content classes.
3. Add focused tests before consumer edits: Field associations, Dialog accessible name/description, and overlay focus/scroll behavior.

### Phase 2 — Behavior correctness

1. Test AccordionGroup exclusive and independent expansion, controlled open state, keyboard activation, panel association, and collapsed focus behavior.
2. Add explicit Card static/action behavior. Make static default non-interactive; migrate only identified action-card consumers to opt in. Do not add link/button semantics to a static div.
3. Keep the public barrel stable while tests establish observable contracts.

### Phase 3 — Canonical API documentation

Document the chosen roles without deletion:

- EmptyPanel = operational empty state with title/description/action.
- EmptyState = composed explanatory/fallback card, retained only while its use case remains valid.
- OtpInput = canonical OTP control; no second input-otp.tsx exists in this worktree.
- Dropdown = canonical implementation; dropdown-menu = compatibility path until imports migrate.
- FileUploadButton = exported file control; FilePickerButton = unexported, zero-consumer candidate pending proof.
- User = canonical implementation; UserCard = zero-consumer alias candidate pending proof.
- Table/DataTable = separate compound and data-driven contracts; do not merge without consumer evidence.
- Spinner/LoadingSpinner = decide whether the latter is a compatibility alias after import tracing.

### Phase 4 — Token and FX normalization

- Replace only confirmed semantic-color violations with existing CSS tokens.
- Keep user-selected ColorInput values and intentional FX palettes as documented exceptions.
- Align dialog, OTP, form fields, and radius/surface utilities with the playbook and existing globals/tailwind sources.
- Keep FX out of the core primitive baseline; consider a separate FX public surface only after consumer and bundle evidence.

### Phase 5 — Consumer migration

- Migrate the 69 direct production leaf imports to @/components/ui in independently reviewable batches.
- Migrate direct DialogPrimitive usage only when the full-screen/modal=false exception is represented by the canonical Dialog contract.
- Keep private components/ui/internal/** imports private and do not export them from the barrel.
- Re-run import tracing, barrel contract tests, targeted tests, DS checks on touched files, and browser verification for visual changes.

### Phase 6 — Cleanup gate (separate follow-up, not D41-16)

A file or export may be removed only when all gates are true:

1. No production, test, Storybook, dynamic, or documentation imports remain.
2. Canonical replacement is documented and all consumers are migrated.
3. Typecheck, targeted UI tests, build, and dependency-boundary checks pass in an installed frontend environment.
4. Visual browser verification covers affected light/dark and focus/keyboard states.
5. The deletion is explicitly approved in a separate issue/PR.

## Verification record

| Command | Result |
|---|---|
| cd frontend && pnpm ds:check | PASS for 0 touched files; clean worktree scope, not a full-library audit |
| cd frontend && pnpm typecheck | BLOCKED before execution: next: command not found; node_modules absent |
| cd frontend && pnpm test test/components/ui | BLOCKED before execution: vitest: command not found; node_modules absent |
| static tracked-file inventory | PASS: 98 UI files, 29 UI test files, 9 stories, 2 internal support files |
| production import trace | PASS: 69 direct leaf import statements across 28 production files outside UI implementation files after excluding duplicate frontend/frontend/** |

## Acceptance mapping

- File-by-file inventory: 98-path table above, including internal files and stories.
- Severity-ranked findings: 12 findings with High/Medium/Low evidence and follow-up decisions.
- Approved cleanup/migration sequence: seven gated phases; no deletion or broad rewrite in D41-16.
- Known concerns: AccordionGroup wiring validated as present but under-tested; Card hover behavior validated as unconditional; Input/Field split and Dialog composition validated; only two Empty variants and one OTP file exist; FX usage and hardcoded palettes classified for follow-up.
- Public import surface: preserved and explicitly treated as a migration gate.
- Technology constraints: Radix/shadcn, Lucide, TanStack Form, TanStack Query, Zustand, and ECharts retained; no wholesale migrations proposed.

## Files inspected

- frontend/components/ui/**
- frontend/components/ui/index.ts
- frontend/components/ui/internal/**
- frontend/app/globals.css
- frontend/tailwind.config.ts
- frontend/package.json
- frontend/components.json
- frontend/scan.ts
- frontend/.dependency-cruiser.js
- frontend/test/components/ui/**
- docs/frontend-design-system-playbook.md
- docs/superpowers/specs/2026-04-20-digires-design-system.md
