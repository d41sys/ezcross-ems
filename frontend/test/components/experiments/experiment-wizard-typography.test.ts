import { readFileSync } from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'

const WIZARD_SOURCE_FILES = [
  'components/experiments/experiment-wizard.tsx',
  'components/experiments/wizard-steps/step-algorithms.tsx',
  'components/experiments/wizard-steps/step-building.tsx',
  'components/experiments/wizard-steps/step-dataset.tsx',
  'components/experiments/wizard-steps/step-engine.tsx',
  'components/experiments/wizard-steps/step-environment.tsx',
  'components/experiments/wizard-steps/step-kpis.tsx',
  'components/experiments/wizard-steps/step-service.tsx',
]

const WIZARD_STEP_BUILDING = 'components/experiments/wizard-steps/step-building.tsx'

describe('Experiment wizard structure & typography', () => {
  it('keeps wizard source files on design system scale instead of raw text sizes', () => {
    const filesWithRawSizes = WIZARD_SOURCE_FILES.filter((sourceFile) => {
      const content = readFileSync(path.join(process.cwd(), sourceFile), 'utf8')
      return /text-\[\d+px\]/.test(content)
    })

    expect(filesWithRawSizes).toEqual([])
  })

  it('uses the compact building selection surface inside the wizard', () => {
    const stepBuilding = readFileSync(path.join(process.cwd(), WIZARD_STEP_BUILDING), 'utf8')
    expect(stepBuilding).toContain('DemandProfileSelect')
    expect(stepBuilding).not.toContain('BuildingProfileUpload')
  })
})
