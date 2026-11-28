import { describe, expect, it } from 'vitest'

import {
  EDITOR_FIELD_NUMERIC_CLASS,
  getEditorSidePanelClass,
} from '@/lib/environment-editor-layout'

describe('environment editor layout tokens', () => {
  it('builds side panel classes with logical responsive sizing', () => {
    const collapsed = getEditorSidePanelClass({ expanded: false })
    const expanded = getEditorSidePanelClass({ expanded: true })

    expect(collapsed).toContain('[inline-size:min(100%,var(--editor-panel-inline-size))]')
    expect(collapsed).toContain('[max-inline-size:var(--editor-panel-inline-size)]')
    expect(collapsed).not.toContain('max-w-[20rem]')
    expect(collapsed).not.toContain('w-[20rem]')
    expect(expanded).toContain('[max-block-size:min(72svh,var(--editor-panel-expanded-block-size))]')
  })

  it('uses responsive numeric field sizing without fixed pixel widths', () => {
    expect(EDITOR_FIELD_NUMERIC_CLASS).toContain('[inline-size:min(34%,7rem)]')
    expect(EDITOR_FIELD_NUMERIC_CLASS).not.toContain('w-[92px]')
  })
})
