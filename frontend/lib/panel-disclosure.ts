export const COLLAPSED_PANEL_VISIBLE_ROWS = 5;

export const MODAL_PANEL_SHELL_CLASS =
  "motion-popover relative z-10 flex w-full [inline-size:min(100%,var(--platform-dialog-inline-size))] [max-inline-size:var(--platform-dialog-inline-size)] flex-col overflow-hidden rounded-[var(--radius-dialog)] border border-surface-200 bg-surface-0 shadow-[var(--shadow-lg)]";

export const SIDE_PANEL_SHELL_CLASS =
  "animate-slide-up relative flex flex-col overflow-hidden rounded-[var(--radius-lg)] border border-(--border-subtle) bg-(--surface-default) shadow-[var(--shadow-md)]";

export const PANEL_BOTTOM_FADE_CLASS =
  "pointer-events-none h-10 bg-[linear-gradient(180deg,transparent_0%,color-mix(in_srgb,var(--surface-default)_90%,transparent)_58%,var(--surface-default)_100%)] transition-opacity duration-200";

export const PANEL_MORE_BUTTON_CLASS =
  "h-auto w-full justify-start gap-1.5 rounded-sm px-2 py-2 text-panel-label font-medium text-(--text-soft) hover:bg-(--surface-subtle) hover:text-(--text-default)";

export const PANEL_LABEL_CLASS = "text-panel-label font-medium text-(--text-soft)";

export const PANEL_FIELD_CLASS =
  "h-7 min-h-7 rounded-sm border-transparent bg-(--surface-subtle) px-2 py-1 text-panel-control font-normal text-(--text-soft) shadow-none";

export const PANEL_GROUP_CLASS =
  "rounded-[var(--radius-md)] bg-(--surface-subtle) p-1";

export const PANEL_GROUP_INNER_CLASS =
  "rounded-[var(--radius-sm)] bg-(--surface-default) px-2.5 py-2.5";

export const PANEL_GROUP_TITLE_CLASS =
  "block px-2.5 py-2.5 text-panel-title font-semibold text-(--text-default)";
