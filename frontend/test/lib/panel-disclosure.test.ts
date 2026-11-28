import { describe, expect, it } from 'vitest'

import {
  MODAL_PANEL_SHELL_CLASS,
  PANEL_FIELD_CLASS,
  PANEL_GROUP_TITLE_CLASS,
  PANEL_LABEL_CLASS,
  PANEL_MORE_BUTTON_CLASS,
} from '@/lib/panel-disclosure'

const PANEL_CLASSES = [
  MODAL_PANEL_SHELL_CLASS,
  PANEL_MORE_BUTTON_CLASS,
  PANEL_LABEL_CLASS,
  PANEL_FIELD_CLASS,
  PANEL_GROUP_TITLE_CLASS,
]

describe('panel disclosure layout tokens', () => {
  it('uses responsive inline-size constraints instead of fixed modal widths', () => {
    expect(MODAL_PANEL_SHELL_CLASS).toContain(
      '[inline-size:min(100%,var(--platform-dialog-inline-size))]',
    )
    expect(MODAL_PANEL_SHELL_CLASS).toContain(
      '[max-inline-size:var(--platform-dialog-inline-size)]',
    )
    expect(MODAL_PANEL_SHELL_CLASS).not.toContain('max-w-[560px]')
  })

  it('uses semantic compact typography tokens instead of raw 12px classnames', () => {
    for (const className of PANEL_CLASSES) {
      expect(className).not.toMatch(/text-\[\d+px\]/)
    }
    expect(PANEL_LABEL_CLASS).toContain('text-panel-label')
    expect(PANEL_FIELD_CLASS).toContain('text-panel-control')
  })
})
