/**
 * Layout shared by the new-run setup screen and its route `loading.tsx`, so the
 * skeleton lands on exactly the grid the loaded page uses.
 * (Plain module: the server `loading.tsx` cannot import values from a client file.)
 */

/** Structure tree card · configuration panel · run card. */
export const SETUP_GRID =
  'grid grid-cols-1 items-start gap-6 min-[1160px]:grid-cols-[260px_minmax(0,1fr)_360px]'

/** The tree and the run card stay in view while the configuration column scrolls. */
export const SETUP_STICKY = 'min-[1160px]:sticky min-[1160px]:top-4'

/** Configuration column: node header, then section cards straight on the canvas. */
export const SETUP_CONFIG_PANEL = 'flex min-w-0 flex-col gap-6'

/** Height of the locator map across the top of the run card (px). */
export const SETUP_MAP_HEIGHT = 120

/** Tree rows share one height (h-9); each depth moves the icon 20px right. */
export const SETUP_TREE_ROW = 'flex h-9 w-full min-w-0 items-center gap-2.5 rounded-md pr-2.5'
export const SETUP_TREE_INDENT = ['pl-2.5', 'pl-[30px]', 'pl-[50px]'] as const
