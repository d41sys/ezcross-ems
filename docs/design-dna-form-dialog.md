# Form Dialog Design DNA

> Locked reference for DigiRES form dialogs. All new dialogs must follow this pattern.

---

## Visual Architecture

### Two-Layer Card Pattern
```
┌─────────────────────────────────────────────────┐
│  Title (bold, sm)                     [× close] │  ← --surface-100 (gray)
│  Description (xs, muted)                        │
│ ┌─────────────────────────────────────────────┐ │
│ │  Form fields                                 │ │  ← --surface-default (white)
│ │  Error banners                               │ │
│ └─────────────────────────────────────────────┘ │
│                          Cancel  [Create]       │  ← footer
└─────────────────────────────────────────────────┘
```

---

## Components

### FormDialog (Shell)
- **Outer:** `rounded-[var(--radius-lg)] bg-(--surface-100)` — no border
- **Inner:** `rounded-[var(--radius-md)] bg-(--surface-default) p-2.5` — white inset
- **Header:** `px-5 pb-3 pt-4` — title (bold, sm) + description (xs, muted)
- **Footer:** `mx-1.5 mb-1.5` — right-aligned buttons

### TextField (Input/Textarea)
- **Default:** `border border-transparent bg-(--surface-canvas)` — no visible border
- **Borderless:** `border border-transparent bg-(--surface-100)` — sidebar bg, green border on interaction
- **Sidebar:** `border border-(--border-subtle) bg-(--surface-100)` — gray bg, green border on interaction
- **Focus:** `border-(--interactive-primary-bg) shadow-none`
- **Error:** `border-(--danger-border) bg-(--danger-surface)`

### Button
- **Primary (accent):** `bg-(--interactive-primary-bg) text-(--interactive-primary-text)` — green bg, white text
- **Secondary:** `bg-(--surface-default) border border-(--border-subtle)` — white bg, gray border
- **Ghost:** `bg-transparent text-(--text-muted)` — transparent bg

---

## Form Patterns

### Required Field
```tsx
<FormField name="field" label="Label" error={error} required>
  <TextField type="text" borderless placeholder="..." />
</FormField>
```

### Optional Field
```tsx
<FormField name="field" label="Label" description="Optional — hint text">
  <TextField multiline rows={3} borderless placeholder="..." />
</FormField>
```

### Error State
```tsx
<FormField name="field" label="Label" error={errorMessage}>
  <TextField type="text" borderless />
</FormField>
```

### Submit Button (Loading State)
```tsx
<Button type="submit" variant="accent" disabled={loading}>
  {loading ? (
    <><Loader2 size={14} className="animate-spin" aria-hidden="true" />Creating…</>
  ) : (
    <><Plus size={14} aria-hidden="true" />Create</>
  )}
</Button>
```

---

## Tokens Used

| Token | Value | Usage |
|-------|-------|-------|
| `--surface-100` | `#f0f2f1` | Outer card bg, input bg |
| `--surface-default` | `#ffffff` | Inner card bg |
| `--surface-subtle` | `#e5e7eb` | Icon bg, hover bg |
| `--interactive-primary-bg` | `#0B6E3B` | Green accent, button bg |
| `--interactive-primary-text` | `#ffffff` | Button text |
| `--interactive-primary-hover` | `color-mix(...)` | Button hover |
| `--border-subtle` | `rgba(0,0,0,0.06)` | Default border |
| `--text-default` | `#111827` | Primary text |
| `--text-soft` | `#374151` | Secondary text |
| `--text-muted` | `#9ca3af` | Tertiary text |
| `--danger-border` | `rgba(239,68,68,0.42)` | Error border |
| `--danger-surface` | `rgba(239,68,68,0.08)` | Error bg |

---

## Spacing Scale

| Element | Value |
|---------|-------|
| Card outer padding | `px-5 pb-3 pt-4` |
| Card inner margin | `mx-1.5 mb-1.5` |
| Card inner padding | `p-2.5` |
| Form gap | `gap-5` |
| Footer padding | `mt-6` |
| Button gap | `gap-2.5` |

---

## Typography

| Element | Size | Weight | Color |
|---------|------|--------|-------|
| Dialog title | `text-sm` | `font-bold` | `--text-default` |
| Dialog description | `text-xs` | `font-normal` | `--text-muted` |
| Field label | `text-sm` | `font-semibold` | `--text-default` |
| Field input | `text-sm` | `font-normal` | `--text-default` |
| Button text | `text-sm` | `font-medium` | Inherits from variant |
| Error text | `text-sm` | `font-normal` | `--danger-text` |

---

## Interaction States

### Input Focus
- Border: `--interactive-primary-bg` (green)
- Shadow: `none` (no ring)
- Duration: `150ms ease-out`

### Input Error
- Border: `--danger-border` (red)
- Background: `--danger-surface` (light red)
- Focus ring: `0 0 0 3px rgba(239,68,68,0.18)`

### Button Hover
- Primary: `bg-(--interactive-primary-hover)` — darker green
- Secondary: `bg-(--surface-subtle) border-(--border-default)` — lighter bg, darker border

### Button Active
- `translate-y-px` — 1px press down
- Duration: `75ms`

---

## Example: New Environment Dialog

```tsx
<FormDialog
  title="New environment"
  description="Set up a low-voltage grid for Energy Communities, buildings, and assets."
  busy={loading}
  footer={<>Cancel + Create buttons</>}
>
  <Form id="create-env-form" onSubmit={handleSubmit} className="gap-5">
    <FormField name="env-name" label="Name" error={nameError} required>
      <Input type="text" borderless placeholder="e.g. Eindhoven North" autoFocus />
    </FormField>

    <FormField name="env-description" label="Description" description="Optional — describe the scope, location, or goals">
      <Textarea borderless rows={3} placeholder="Describe the scope, location or goals…" />
    </FormField>

    {submitError ? <ErrorBanner message={submitError} /> : null}
  </Form>
</FormDialog>
```

---

## Anti-Patterns to Avoid

1. **Don't use `<Text>` inside buttons** — it overrides the button's text color
2. **Don't use `borderless` without `bg-(--surface-100)`** — inputs need a background
3. **Don't mix `borderless` and `sidebar`** — they're mutually exclusive
4. **Don't use `rounded-full` on dialog buttons** — use default `rounded` for consistency
5. **Don't add extra padding between form fields** — `gap-5` on Form handles it
