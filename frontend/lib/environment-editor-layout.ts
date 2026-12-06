import { SIDE_PANEL_SHELL_CLASS } from '@/lib/panel-disclosure'

const EDITOR_PANEL_LAYOUT_VARS_CLASS =
  '[--editor-panel-inline-size:min(25rem,calc(100dvw-2rem))] [--editor-panel-expanded-block-size:40rem]'

export const EDITOR_FIELD_NUMERIC_CLASS =
  'h-7 min-h-7 [inline-size:min(34%,7rem)] rounded-sm border-transparent bg-surface-50 px-2 py-1 text-right text-sm tabular-nums text-(--text-soft)'

export function getEditorSidePanelClass(
  options: { expanded?: boolean } = {},
): string {
  const expanded = options?.expanded === true
  return [
    SIDE_PANEL_SHELL_CLASS,
    EDITOR_PANEL_LAYOUT_VARS_CLASS,
    'w-full shrink-0 animate-in fade-in-0 slide-in-from-right-4 duration-200',
    '[inline-size:min(100%,var(--editor-panel-inline-size))]',
    '[max-inline-size:var(--editor-panel-inline-size)]',
    expanded
      ? '[max-block-size:min(72svh,var(--editor-panel-expanded-block-size))]'
      : 'h-auto',
  ].join(' ')
}
