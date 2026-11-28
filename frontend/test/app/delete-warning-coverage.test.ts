import fs from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'

const deleteWarningFiles = [
  'components/datasets/datasets-panel.tsx',
  'app/(dashboard)/schedules/page.tsx',
  'app/(dashboard)/environments/[id]/page.tsx',
  'components/experiments/experiment-card.tsx',
  'components/library/datasets-tab.tsx',
  'components/library/references-tab.tsx',
  'components/dashboard/building-workspace.tsx',
  'components/building-panel/building-detail-dialog.tsx',
  'components/energy-system/scenarios/scenario-panel.tsx',
]

describe('dangerous delete warning coverage', () => {
  it('uses the shared warning dialog for explicit destructive delete controls', () => {
    for (const file of deleteWarningFiles) {
      const source = fs.readFileSync(path.join(process.cwd(), file), 'utf8')

      expect(source, file).toMatch(/delete|Trash2|handleDelete/i)
      expect(source, file).not.toContain('window.confirm')
    }
  })

  it('disables canvas delete-key bypass for environment nodes and edges', () => {
    const source = fs.readFileSync(
      path.join(process.cwd(), 'components/energy-system/energy-system-flow.tsx'),
      'utf8',
    )

    expect(source).toContain('ReactFlow')
    expect(source).not.toContain('deleteKeyCode="Delete"')
  })
})
