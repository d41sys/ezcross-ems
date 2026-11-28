import { describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ToolView } from '@/components/agent/tool-render/tool-view'

const ok = (details: unknown) => ({ content: [], isError: false, details })

describe('dataset_inspect renderer', () => {
  it('renders summary with dataset, rows, and resolution', () => {
    render(
      <ToolView
        name="dataset_inspect"
        args={{ dataset: 'pv_bengtsfors_2025', rows: 35040, resolution: '15min' }}
      />,
    )
    expect(screen.getByText('pv_bengtsfors_2025 · 35,040 rows · 15min')).toBeInTheDocument()
  })

  it('renders [invalid arguments] when args have invalid types', () => {
    const { container } = render(
      <ToolView
        name="dataset_inspect"
        args={{ dataset: 12345, rows: 'many_rows' }}
      />,
    )
    expect(container.querySelector('[data-slot=tool-invalid]')?.textContent).toBe('[invalid arguments]')
  })

  it('renders columns table with coverage, resolution, and date range', async () => {
    const user = userEvent.setup()
    render(
      <ToolView
        name="dataset_inspect"
        args={{ dataset: 'grid_substation_a' }}
        result={ok({
          outcome: 'ok',
          data: {
            dataset: 'grid_substation_a',
            resolution: '15min',
            columns: [
              {
                name: 'active_power_kw',
                type: 'float',
                coverage: 0.998,
                resolution: '15min',
                date_range: ['2025-01-01', '2025-12-31'],
              },
              {
                name: 'ambient_temp_c',
                coverage: 1.0,
                start_date: '2025-01-01',
                end_date: '2025-12-31',
              },
            ],
          },
        })}
      />,
    )
    await user.click(screen.getByRole('button', { name: /tool call: dataset_inspect/i }))

    expect(screen.getByText('active_power_kw')).toBeInTheDocument()
    expect(screen.getByText('(float)')).toBeInTheDocument()
    expect(screen.getByText('99.8%')).toBeInTheDocument()
    expect(screen.getByText('100.0%')).toBeInTheDocument()
    expect(screen.getAllByText('2025-01-01 → 2025-12-31')).toHaveLength(2)
  })

  it('renders dataset metadata properties when columns list is empty (edge case)', async () => {
    const user = userEvent.setup()
    render(
      <ToolView
        name="dataset_inspect"
        args={{ dataset: 'pv_profile' }}
        result={ok({
          outcome: 'ok',
          data: {
            dataset: 'pv_profile',
            rows: 8760,
            resolution: 'hourly',
            start_date: '2025-01-01',
            end_date: '2025-12-31',
          },
        })}
      />,
    )
    await user.click(screen.getByRole('button', { name: /tool call: dataset_inspect/i }))

    expect(screen.getByText('Rows')).toBeInTheDocument()
    expect(screen.getByText('8,760')).toBeInTheDocument()
    expect(screen.getByText('hourly')).toBeInTheDocument()
    expect(screen.getByText('2025-01-01 → 2025-12-31')).toBeInTheDocument()
  })

  it('renders [invalid result] when result details has invalid shape', async () => {
    const user = userEvent.setup()
    const { container } = render(
      <ToolView
        name="dataset_inspect"
        args={{ dataset: 'pv_profile' }}
        result={ok({
          outcome: 'ok',
          data: {
            rows: -100, // negative rows invalid
          },
        })}
      />,
    )
    await user.click(screen.getByRole('button', { name: /tool call: dataset_inspect/i }))
    expect(container.textContent).toContain('[invalid result]')
  })
})

describe('explanation / evidence tools', () => {
  it('renders artifact title in summary', () => {
    render(
      <ToolView
        name="get_explanation_artifact"
        args={{ artifact_id: 42 }}
        result={ok({
          outcome: 'ok',
          data: { title: 'SHAP Peak Attributions' },
        })}
      />,
    )
    expect(screen.getByText('SHAP Peak Attributions')).toBeInTheDocument()
  })

  it('renders target/workload in summary when title is omitted', () => {
    render(
      <ToolView
        name="get_explanation_artifact"
        args={{ artifact_id: 15 }}
        result={ok({
          outcome: 'ok',
          data: { workload: 'forecast', target: 'grid_import_kw' },
        })}
      />,
    )
    expect(screen.getByText('forecast: grid_import_kw')).toBeInTheDocument()
  })

  it('renders fallback Artifact #ID when data has no title', () => {
    render(
      <ToolView
        name="get_explanation_artifact"
        args={{ artifact_id: 99 }}
      />,
    )
    expect(screen.getByText('Artifact #99')).toBeInTheDocument()
  })

  it('renders AgentMarkdown body and evidence list', async () => {
    const user = userEvent.setup()
    render(
      <ToolView
        name="get_explanation_artifact"
        args={{ artifact_id: 42 }}
        result={ok({
          outcome: 'ok',
          data: {
            title: 'Peak Attribution',
            markdown: '### Summary\n\nHigh irradiance drove the midday forecast peak.',
            evidence: [
              {
                block_id: 'block_1',
                title: 'Solar irradiance feature weight',
                method: 'shap',
                importance: 0.42,
                description: 'Clear sky index was the top contributor between 11:00 and 14:00.',
              },
            ],
          },
        })}
      />,
    )
    await user.click(screen.getByRole('button', { name: /tool call: get_explanation_artifact/i }))

    expect(screen.getByText('Summary')).toBeInTheDocument()
    expect(screen.getByText(/High irradiance drove the midday forecast peak/)).toBeInTheDocument()
    expect(screen.getByText('Evidence (1)')).toBeInTheDocument()
    expect(screen.getByText('Solar irradiance feature weight')).toBeInTheDocument()
    expect(screen.getByText('shap')).toBeInTheDocument()
    expect(screen.getByText('imp: +0.42')).toBeInTheDocument()
    expect(screen.getByText(/Clear sky index was the top contributor/)).toBeInTheDocument()
  })

  it('works for get_evidence_block as well', async () => {
    const user = userEvent.setup()
    render(
      <ToolView
        name="get_evidence_block"
        args={{ artifact_id: 42, block_id: 'blk_abc' }}
        result={ok({
          outcome: 'ok',
          data: {
            title: 'Counterfactual Scenario A',
            markdown: 'Increasing battery reserve reduces peak tariff costs.',
          },
        })}
      />,
    )
    expect(screen.getByText('Counterfactual Scenario A')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /tool call: get_evidence_block/i }))
    expect(screen.getByText(/Increasing battery reserve reduces peak tariff costs/)).toBeInTheDocument()
  })
})
