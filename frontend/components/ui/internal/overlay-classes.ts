/**
 * One panel grammar for every floating surface: DropdownMenu, ContextMenu,
 * Select content, Command, Popover, Combobox, Tooltip.
 *
 * - Panel `rounded-md` (10px) with `p-1`; items `rounded-xs` (6px) so the
 *   corners stay concentric and the inset is equal on all four sides.
 * - Items: `px-2` on both sides, 1px gap, 36px rows.
 * - No shadow: a soft `--border-default` hairline separates the panel.
 */

export const OVERLAY_PANEL =
  'rounded-md border border-(--border-default) bg-popover text-(--text-default) outline-none'

export const OVERLAY_ANIMATION =
  'data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0 data-[state=closed]:zoom-out-98 data-[state=open]:zoom-in-98 data-[side=bottom]:slide-in-from-top-1 data-[side=top]:slide-in-from-bottom-1 data-[side=left]:slide-in-from-right-1 data-[side=right]:slide-in-from-left-1'

/** Inner list of a menu panel: 4px padding, 1px gap between rows. */
export const MENU_LIST = 'flex flex-col gap-px p-1'

export const MENU_ITEM =
  'relative flex min-h-9 cursor-default select-none items-center gap-2 whitespace-nowrap rounded-xs px-2 text-sm text-(--text-default) outline-none transition-colors duration-100 data-[disabled]:pointer-events-none data-[disabled]:opacity-50 [&_svg]:size-4 [&_svg]:shrink-0 [&_svg]:text-(--text-muted)'

export const MENU_ITEM_DANGER =
  'text-(--danger-foreground) [&_svg]:text-(--danger-foreground) [&_[data-slot=menu-shortcut]]:text-(--danger-foreground)/70'

export const MENU_LABEL = 'text-eyebrow px-2 pb-1 pt-1.5 text-(--text-muted)'

export const MENU_SEPARATOR = '-mx-1 my-1 h-px bg-(--border-subtle)'

export const MENU_SHORTCUT = 'ml-auto pl-4 font-sans text-xs tracking-widest text-(--text-muted)'

/** Check / radio indicator slot inside an item (left-aligned, 16px). */
export const MENU_INDICATOR = 'absolute left-2 flex size-4 items-center justify-center text-(--accent-text)'

export const TOOLTIP_PANEL =
  'z-50 rounded-md border border-(--border-subtle) bg-popover px-2.5 py-1.5 text-xs text-(--text-default) outline-none'

/**
 * Menu panels render one `SlidingHighlight` that glides to the highlighted row
 * (items paint no hover background of their own). The container is `relative isolate`.
 */
export const MENU_HIGHLIGHT = 'rounded-xs bg-(--surface-subtle) data-[variant=danger]:bg-(--danger-surface)'

/** Active row in a Radix menu/select: the highlighted item, or a sub-trigger whose submenu is open. */
export const MENU_ACTIVE = '[data-highlighted], [aria-haspopup=menu][data-state=open]'
