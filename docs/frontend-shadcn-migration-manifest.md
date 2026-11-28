# Frontend Shadcn UI Migration Manifest

> Auto-generated inventory for the shadcn/ui migration. Every primitive, consumer, and raw control is classified.

---

## Canonical Shadcn Primitives (to install/overwrite)

| Primitive | Source File | Status | Consumers |
|-----------|-------------|--------|-----------|
| accordion | `components/ui/accordion.tsx` | **replace** | barrel only |
| alert | N/A | **install** | N/A (new) |
| alert-dialog | N/A | **install** | N/A (new) |
| avatar | `components/ui/avatar.tsx` | **replace** | barrel only |
| badge | `components/ui/badge.tsx` | **replace** | 6 consumers (see below) |
| button | `components/ui/button.tsx` | **replace** | 15+ consumers (see below) |
| calendar | N/A | **install** | N/A (new) |
| card | `components/ui/card.tsx` | **replace** | barrel only |
| carousel | `components/ui/carousel.tsx` | **replace** | barrel only |
| checkbox | `components/ui/checkbox.tsx` | **replace** | barrel only |
| command | N/A | **install** | N/A (new) |
| context-menu | `components/ui/context-menu.tsx` | **replace** | 1 consumer |
| dialog | `components/ui/dialog.tsx` | **replace** | 4 consumers |
| dropdown-menu | `components/ui/dropdown.tsx` | **replace** | 2 consumers |
| empty | N/A | **install** | N/A (new) |
| field | N/A | **install** | N/A (new) |
| input | `components/ui/input.tsx` | **replace** | 8 consumers |
| input-group | N/A | **install** | N/A (new) |
| input-otp | N/A | **install** | N/A (new) |
| kbd | `components/ui/kbd.tsx` | **replace** | 2 consumers |
| label | N/A | **install** | N/A (new) |
| pagination | `components/ui/pagination.tsx` | **replace** | barrel only |
| popover | N/A | **install** | N/A (new) |
| progress | N/A | **install** | N/A (new) |
| radio-group | N/A | **install** | N/A (new) |
| select | `components/ui/select.tsx` | **replace** | 3 consumers |
| separator | `components/ui/separator.tsx` | **replace** | barrel only |
| sheet | N/A | **install** | N/A (new) |
| skeleton | `components/ui/skeleton.tsx` | **replace** | 8 consumers |
| slider | `components/ui/slider.tsx` | **replace** | barrel only |
| sonner | N/A | **install** | N/A (new) |
| spinner | `components/ui/spinner.tsx` | **replace** | barrel only |
| switch | `components/ui/switch.tsx` | **replace** | barrel only |
| table | `components/ui/table.tsx` | **replace** | 1 consumer |
| tabs | `components/ui/tabs.tsx` | **replace** | 1 consumer |
| textarea | `components/ui/textarea.tsx` | **replace** | 5 consumers |
| toggle | `components/ui/toggle.tsx` | **replace** | barrel only |
| toggle-group | `components/ui/toggle-group.tsx` | **replace** | barrel only |
| tooltip | `components/ui/tooltip.tsx` | **replace** | barrel only |

---

## Legacy APIs to Eliminate

| Legacy Symbol | Source File | Classification | Consumers |
|---------------|-------------|----------------|-----------|
| Modal | `components/ui/modal.tsx` | **remove** | 2 consumers |
| FormDialog | `components/ui/form-dialog.tsx` | **remove** | 1 consumer |
| DeleteWarningDialog | `components/ui/delete-warning-dialog.tsx` | **remove** | 1 consumer |
| ToastProvider | `components/ui/toast-provider.tsx` | **remove** | root provider |
| useToast | `components/ui/toast.ts` | **remove** | 1 consumer |
| ErrorBanner | `components/ui/error-banner.tsx` | **remove** | 2 consumers |
| NotificationBanner | `components/ui/notification-banner.tsx` | **remove** | barrel only |
| EmptyPanel | `components/ui/empty-panel.tsx` | **remove** | barrel only |
| EmptyState | `components/ui/empty-state.tsx` | **remove** | barrel only |
| ProgressBar | `components/ui/progress-bar.tsx` | **remove** | barrel only |
| LoadingSpinner | `components/ui/loading-spinner.tsx` | **remove** | barrel only |
| StatusBadge | `components/ui/status-badge.tsx` | **remove** | 1 consumer |
| StatusIndicator | `components/ui/status-indicator.tsx` | **remove** | barrel only |
| Tag | `components/ui/tag.tsx` | **remove** | barrel only |
| Chip | `components/ui/chip.tsx` | **remove** | barrel only |
| RadioButton | `components/ui/radio-button.tsx` | **remove** | barrel only |
| OtpInput | `components/ui/otp-input.tsx` | **remove** | barrel only |
| TextField | `components/ui/text-field.tsx` | **remove** | Input/Textarea aliases |
| Form | `components/ui/form.tsx` | **remove** | 3 consumers |
| FormField | `components/ui/form.tsx` | **remove** | barrel only |
| Text | `components/ui/text.tsx` | **remove** | 12 consumers |
| Heading | `components/ui/heading.tsx` | **remove** | 6 consumers |
| Box | `components/ui/layout.tsx` | **remove** | barrel only |
| Row | `components/ui/layout.tsx` | **remove** | barrel only |
| Column | `components/ui/layout.tsx` | **remove** | barrel only |
| Grid | `components/ui/layout.tsx` | **remove** | barrel only |
| Stack | `components/ui/stack.tsx` | **remove** | barrel only |
| VStack | `components/ui/stack.tsx` | **remove** | barrel only |
| HStack | `components/ui/stack.tsx` | **remove** | barrel only |
| InformationCard | `components/ui/information-card.tsx` | **remove** | 7 consumers |
| HeroOverview | `components/ui/hero-overview.tsx` | **remove** | 4 consumers |
| DataPanel | `components/ui/data-panel.tsx` | **remove** | barrel only |
| SelectionCard | `components/ui/selection-card.tsx` | **remove** | barrel only |
| PremiumCard | `components/ui/premium-card.tsx` | **remove** | barrel only |
| AccordionGroup | `components/ui/accordion-group.tsx` | **remove** | barrel only |

---

## Visual FX to Remove (no production consumers)

| FX Component | Source File | Status |
|--------------|-------------|--------|
| LetterFx | `components/ui/letter-fx.tsx` | **remove** |
| TypeFx | `components/ui/type-fx.tsx` | **remove** |
| ShineFx | `components/ui/shine-fx.tsx` | **remove** |
| TiltFx | `components/ui/tilt-fx.tsx` | **remove** |
| GlitchFx | `components/ui/glitch-fx.tsx` | **remove** |
| RevealFx | `components/ui/reveal-fx.tsx` | **remove** |
| HoloFx | `components/ui/holo-fx.tsx` | **remove** |
| CrtFx | `components/ui/crt-fx.tsx` | **remove** |
| NoiseFx | `components/ui/noise-fx.tsx` | **remove** |
| AuroraFx | `components/ui/aurora-fx.tsx` | **remove** |
| LiquidFx | `components/ui/liquid-fx.tsx` | **remove** |
| ParticlesFx | `components/ui/particles-fx.tsx` | **remove** |
| GradientMeshFx | `components/ui/gradient-mesh-fx.tsx` | **remove** |
| ChromaticFx | `components/ui/chromatic-fx.tsx` | **remove** |
| ObsidianFx | `components/ui/obsidian-fx.tsx` | **remove** |
| CountFx | `components/ui/count-fx.tsx` | **remove** |
| MatrixFx | `components/ui/matrix-fx.tsx` | **remove** |

---

## Retained Non-Primitive Components

| Component | Source File | Reason |
|-----------|-------------|--------|
| GrainOverlay | `components/ui/grain-overlay.tsx` | **relocate** to `components/layout/grain-overlay.tsx` |
| DataTable | `components/ui/table.tsx` | **move** to `components/shared/data-table.tsx` |
| FilterToolbar | `components/ui/filter-toolbar.tsx` | **retain** as feature component |
| Stepper | `components/ui/stepper.tsx` | **retain** (no Shadcn equivalent) |
| ThemeToggle | `components/ui/theme-toggle.tsx` | **retain** |
| IconTile | `components/ui/icon-tile.tsx` | **retain** |
| Link | `components/ui/link.tsx` | **retain** |
| LogoCloud | `components/ui/logo-cloud.tsx` | **retain** |
| Timeline | `components/ui/timeline.tsx` | **retain** |
| User/UserCard | `components/ui/user.tsx` | **retain** |
| AvatarGroup | `components/ui/avatar-group.tsx` | **retain** |
| ColorInput | `components/ui/color-input.tsx` | **retain** (specialized) |
| ColorSwatch | `components/ui/color-swatch.tsx` | **retain** (specialized) |
| FileUploadButton | `components/ui/file-upload-button.tsx` | **retain** (native file input) |
| TagInput | `components/ui/tag-input.tsx` | **retain** (specialized) |
| NumberInput | `components/ui/number-input.tsx` | **retain** (specialized) |
| PasswordInput | `components/ui/password-input.tsx` | **remove** (use InputGroup) |
| DatePicker | `components/ui/date-picker.tsx` | **remove** (use Popover+Calendar) |
| DateInput | `components/ui/date-input.tsx` | **remove** (use DatePicker) |

---

## Consumer Lists by Primitive Family

### Button Consumers
```
frontend/app/(dashboard)/datasets/page.tsx
frontend/components/dashboard/create-project-env-modal.tsx
frontend/components/datasets/dataset-upload-dialog.tsx
frontend/components/datasets/datasets-client.tsx
frontend/components/library/datasets-tab.tsx
frontend/components/library/references-tab.tsx
frontend/components/optimization/ai-decision-override.tsx
frontend/components/workspace/workspace-management-panel.tsx
frontend/components/workspace/workspace-switcher.tsx
+ barrel re-exports
```

### Input Consumers
```
frontend/components/library/datasets-tab.tsx
frontend/components/library/references-tab.tsx
frontend/components/library/simulations-tab.tsx
frontend/components/visualization/comparison-client.tsx
frontend/components/workspace/workspace-management-panel.tsx
+ barrel re-exports
```

### Badge Consumers
```
frontend/components/datasets/dataset-grid-editor.tsx
frontend/components/datasets/datasets-client.tsx
frontend/components/library/datasets-tab.tsx
frontend/components/library/references-tab.tsx
frontend/components/library/simulations-tab.tsx
frontend/components/experiments/model-comparison-table.tsx
+ barrel re-exports
```

### Dialog Consumers
```
frontend/components/datasets/dataset-grid-editor.tsx
frontend/components/lec-panel/lec-detail-dialog.tsx
frontend/components/simulations/simulations-form-dialog.tsx
+ barrel re-exports
```

### DropdownMenu Consumers
```
frontend/components/layout/topbar.tsx
frontend/components/workspace/workspace-switcher.tsx
+ barrel re-exports
```

### Select Consumers
```
frontend/components/library/datasets-tab.tsx
frontend/components/library/references-tab.tsx
frontend/components/library/simulations-tab.tsx
+ barrel re-exports
```

### Tabs Consumers
```
frontend/components/library/library-client.tsx
+ barrel re-exports
```

### Skeleton Consumers
```
frontend/components/datasets/dataset-grid-editor.tsx
frontend/components/datasets/datasets-client.tsx
frontend/components/demos/demo-site-specs.tsx
frontend/components/experiments/accuracy-chart.tsx
frontend/components/experiments/model-comparison-table.tsx
frontend/components/library/datasets-tab.tsx
frontend/components/library/references-tab.tsx
frontend/components/library/simulations-tab.tsx
frontend/components/settings/config-params-section.tsx
+ barrel re-exports
```

### Text Consumers
```
frontend/app/not-found.tsx
frontend/components/demos/demo-country-filter.tsx
frontend/components/demos/demo-site-card.tsx
frontend/components/demos/demo-site-specs.tsx
frontend/components/demos/demo-sites-content.tsx
frontend/components/datasets/dataset-upload-zone.tsx
frontend/components/experiments/model-comparison-table.tsx
frontend/components/visualization/environment-compare-client.tsx
frontend/components/visualization/kpi-drawer.tsx
frontend/components/datasets/dataset-edit-panel.tsx
+ barrel re-exports
```

### Heading Consumers
```
frontend/app/not-found.tsx
frontend/components/demos/demo-site-card.tsx
frontend/components/demos/demo-site-specs.tsx
frontend/components/demos/demo-sites-content.tsx
frontend/components/visualization/environment-compare-client.tsx
frontend/components/visualization/hourly-dispatch-chart.tsx
+ barrel re-exports
```

### InformationCard Consumers
```
frontend/components/datasets/datasets-client.tsx
frontend/components/experiments/experiments-client.tsx
frontend/components/schedules/schedules-client.tsx
frontend/components/settings/config-params-section.tsx
frontend/components/settings/settings-client.tsx
frontend/components/simulations/simulations-client.tsx
frontend/components/visualization/comparison-client.tsx
+ barrel re-exports
```

### HeroOverview Consumers
```
frontend/components/datasets/datasets-client.tsx
frontend/components/experiments/experiments-client.tsx
frontend/components/library/library-client.tsx
frontend/components/schedules/schedules-client.tsx
+ barrel re-exports
```

### ErrorBanner Consumers
```
frontend/components/datasets/dataset-grid-editor.tsx
frontend/components/datasets/datasets-client.tsx
+ barrel re-exports
```

### Modal Consumers
```
frontend/components/library/datasets-tab.tsx
frontend/components/library/references-tab.tsx
+ barrel re-exports
```

### FormDialog Consumers
```
frontend/components/simulations/simulations-form-dialog.tsx
+ barrel re-exports
```

### DeleteWarningDialog Consumers
```
frontend/app/(dashboard)/datasets/page.tsx
+ barrel re-exports
```

### StatusBadge Consumers
```
frontend/components/library/simulations-tab.tsx
+ barrel re-exports
```

### useToast Consumers
```
frontend/components/settings/config-params-section.tsx
+ barrel re-exports
```

### Kbd Consumers
```
frontend/components/command-palette/command-palette.tsx
frontend/components/layout/topbar.tsx
+ barrel re-exports
```

### ContextMenu Consumers
```
frontend/components/spatial-editor/spatial-context-menu.tsx
+ barrel re-exports
```

### TextField Consumers (legacy)
```
Input (alias with multiline=false)
Textarea (alias with multiline=true)
+ barrel re-exports
```

### Form/FormField Consumers
```
frontend/components/library/datasets-tab.tsx
frontend/components/library/references-tab.tsx
frontend/components/datasets/dataset-edit-panel.tsx
+ barrel re-exports
```

---

## Raw Controls Inventory

### Labels (semantic `<label>` — replace with Field + FieldLabel)
```
frontend/app/(dashboard)/schedules/page.tsx:224
frontend/app/test-design/_components/management-forms.tsx:387
frontend/components/auth/login-form.tsx:84
frontend/components/building-panel/building-detail-dialog.tsx:335
frontend/components/building-panel/building-info-form.tsx:103,116,131
frontend/components/dashboard/dashboard-run-simulation-modal.tsx:132
frontend/components/dashboard/simulation-workspace.tsx:76,94
frontend/components/dashboard/visualization-workspace.tsx:137,148
frontend/components/datasets/dataset-edit-panel.tsx:40,48,60
frontend/components/datasets/dataset-upload-dialog.tsx:189,200,213
frontend/components/energy-system/asset-cards.tsx:259
frontend/components/energy-system/create-lec-dialog.tsx:106,120,141
frontend/components/energy-system/properties-panel.tsx:329
frontend/components/library/datasets-tab.tsx:138,163
frontend/components/library/references-tab.tsx:138,209
frontend/components/optimization/algorithm-filter-bar.tsx:102
frontend/components/schedules/schedule-create-dialog.tsx:149
frontend/components/visualization/comparison-client.tsx:254
frontend/components/workspace/workspace-management-panel.tsx:237,245,250,372,382,464,473
frontend/components/ui/form.tsx:88
frontend/components/ui/internal/field-shell.tsx:21
frontend/components/ui/number-input.tsx:79
frontend/components/ui/tag-input.tsx:68
frontend/components/ui/color-input.tsx:91
```

### Tables (semantic `<table>` — replace with Shadcn Table)
```
frontend/app/(dashboard)/experiments/[id]/results/page.tsx:418
frontend/components/assets/sizing-recommendations.tsx:78
frontend/components/dashboard/simulation-workspace.tsx:45
frontend/components/datasets/dataset-grid-editor.tsx:143
frontend/components/energy-system/scenarios/scenario-panel.tsx:387
frontend/components/library/datasets-tab.tsx:289
frontend/components/ui/table.tsx:84
```

### Fieldsets
```
frontend/components/optimization/strategy-panel.tsx:376
```

### Buttons (raw `<button>` — replace with Shadcn Button)
```
frontend/components/optimization/ai-decision-override.tsx (multiple)
frontend/components/library/references-tab.tsx (multiple)
```

### Inputs (raw `<input>` — replace with Shadcn Input)
```
frontend/components/building-panel/building-info-form.tsx (multiple)
frontend/components/datasets/dataset-edit-panel.tsx (multiple)
frontend/components/datasets/dataset-upload-dialog.tsx (multiple)
frontend/components/library/references-tab.tsx (multiple)
```

### Selects (raw `<select>` — replace with Shadcn Select)
```
frontend/components/building-panel/building-info-form.tsx
frontend/components/datasets/dataset-edit-panel.tsx
frontend/components/datasets/dataset-upload-dialog.tsx
```

---

## Validation

```bash
rg -n 'TODO|TBD|unknown|decide later' docs/frontend-shadcn-migration-manifest.md
```

Expected: no matches.

---

## Migration Order (per plan)

1. **Task 3**: Pin Shadcn + theme contract
2. **Task 4**: Button + Spinner
3. **Task 5**: Text entry + forms (Input, Textarea, Field, etc.)
4. **Task 6**: Choice controls (Checkbox, Radio, Switch, etc.)
5. **Task 7**: Display + data (Card, Badge, Avatar, Table, etc.)
6. **Task 8**: Feedback + overlays (Alert, Dialog, Toast, etc.)
7. **Task 9**: Layout + typography retirement
8. **Task 10**: DS gate enforcement
9. **Task 11**: Coverage + regression
10. **Task 12**: Final verification
