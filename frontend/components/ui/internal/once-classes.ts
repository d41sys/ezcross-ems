export const onceButtonBase = [
  'relative inline-flex shrink-0 items-center justify-center whitespace-nowrap font-medium',
  'motion-button select-none',
  'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background',
  'disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-60 disabled:shadow-none',
  '[&_svg]:pointer-events-none [&_svg]:shrink-0',
]

export const onceFieldBase = [
  'motion-field rounded-[var(--radius-md)] border px-4 text-[16px] outline-none',
  'placeholder:text-(--text-soft)',
  'text-(--text-default)',
  'bg-(--surface-bg)',
  'disabled:cursor-not-allowed disabled:opacity-50',
]

export const onceFieldDefaultState = [
  'border-(--border-default)',
  'hover:border-[color:color-mix(in_srgb,var(--interactive-primary-bg)_40%,transparent)]',
  'focus-visible:outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/20',
]

export const onceFieldErrorState = [
  'border-(--danger-border)',
  'bg-(--danger-surface)',
  'focus-visible:outline-none focus-visible:border-(--danger-border) focus-visible:ring-[3px] focus-visible:ring-(--danger-solid)/20',
]

export const oncePanelSurface = [
  'rounded-[var(--radius-lg)]',
  'border border-(--border-subtle)',
  'bg-(--surface-default)',
]

export const onceOverlaySurface = [
  'border border-(--border-subtle)',
  'bg-(--surface-overlay)',
  'shadow-float',
]

export const onceSelectionHalo = [
  'relative',
  'before:pointer-events-none before:absolute before:opacity-0 before:transition-opacity',
  'hover:before:opacity-100 focus-visible:before:opacity-100',
]
