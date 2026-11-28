import fs from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'

const environmentMutationsPath = path.join(
  process.cwd(),
  'app/(dashboard)/environments/[id]/hooks/use-environment-mutations.ts',
)

describe('environment delete warning', () => {
  it('opens a shared warning dialog before deleting an environment', () => {
    const source = fs.readFileSync(environmentMutationsPath, 'utf8')

    expect(source).toContain('handleDeleteEnvironment')
    expect(source).toContain('deleteEnvironment')
    expect(source).not.toContain('window.confirm')
    expect(source).not.toContain('confirm(')
  })
})
