import type { Decorator, Meta, StoryObj } from '@storybook/nextjs-vite'
import type { Canvas } from 'storybook/internal/csf'
import { expect, within } from 'storybook/test'
// The shared fixture the harness pins to the real `forecast_pipeline` output (ezc-harness pipeline-envelopes test).
import envelopes from '../../../../harness/packages/ezc-harness/test/fixtures/pipeline-envelopes.json'
import { ToolCallList, ToolView } from './tool-view'

const narrow: Decorator = Story => (
  <div className="max-w-md p-4">
    <Story />
  </div>
)

const meta: Meta = {
  title: 'Features/Agent/Tool renderers/forecast_pipeline',
  parameters: { layout: 'fullscreen' },
  decorators: [narrow],
}
export default meta

type Story = StoryObj
type FixtureName = keyof typeof envelopes

/** One open tool row for a fixture world, with the assertions for its state. */
function pipelineStory(name: FixtureName, label: string, assertCard: (canvas: Canvas) => Promise<void>): Story {
  const { args, envelope } = envelopes[name]
  return {
    render: () => (
      <ToolCallList>
        <ToolView
          name="forecast_pipeline"
          args={args}
          result={{
            content: [{ type: 'text', text: JSON.stringify(envelope) }],
            details: { ...envelope, duration_s: 312 },
            isError: envelope.outcome === 'failed',
          }}
          defaultOpen
        />
      </ToolCallList>
    ),
    play: async ({ canvasElement }) => {
      const canvas = within(canvasElement)
      await expect(canvas.getByRole('button', { name: `Tool call: forecast_pipeline (${label})` })).toBeInTheDocument()
      await assertCard(canvas)
    },
  }
}

const startedOnServer = (canvas: Canvas) =>
  expect(canvas.getByText('Run #900 was started and continues on the server.')).toBeInTheDocument()

/** Better than the Nominatie: both MAEs, the delta with its 95 % interval left of 0, link to the run. */
export const Better = pipelineStory('better', 'Success', async canvas => {
  await expect(canvas.getByText('Better than Nominatie')).toBeInTheDocument()
  await expect(canvas.getByRole('progressbar', { name: 'Model: 4,180.40' })).toBeInTheDocument()
  await expect(canvas.getByText('-339.70 [-561.30, -118.40]')).toBeInTheDocument()
  await expect(canvas.getByRole('link', { name: 'Open run #900' })).toHaveAttribute('href', '/forecasting/7/result/900')
  await expect(canvas.getByText('values in target units')).toBeInTheDocument()
})

/** Better, with the pre-flight info notes listed under the numbers. */
export const BetterWithNotes = pipelineStory('better_with_notes', 'Success', async canvas => {
  await expect(canvas.getByText('Better than Nominatie')).toBeInTheDocument()
  await expect(canvas.getByText(/no nomination column/)).toBeInTheDocument()
})

/** The dataset has no Nominatie column: model numbers only, no claim to beat it. */
export const NoBaseline = pipelineStory('no_baseline', 'Success', async canvas => {
  await expect(canvas.getByText('No Nominatie baseline')).toBeInTheDocument()
  await expect(canvas.getByText('Cannot claim it beats the Nominatie.')).toBeInTheDocument()
  await expect(canvas.getByText('4,180.40')).toBeInTheDocument()
  await expect(canvas.queryByText('ΔMAE')).not.toBeInTheDocument()
})

/** Lower MAE, but the interval crosses 0. */
export const NotSignificant = pipelineStory('not_significant', 'Not better than baseline', async canvas => {
  await expect(canvas.getByText('Not significant')).toBeInTheDocument()
  await expect(canvas.getByText('The interval includes 0.')).toBeInTheDocument()
  await expect(canvas.getByText('-80.00 [-300.00, 140.00]')).toBeInTheDocument()
})

/** Higher MAE than the Nominatie, interval right of 0. */
export const Worse = pipelineStory('worse', 'Not better than baseline', async canvas => {
  await expect(canvas.getByText('Worse than Nominatie')).toBeInTheDocument()
  await expect(canvas.getByText('+120.50')).toBeInTheDocument()
})

/** Pre-flight block issue: nothing started; issue id, message and the field it came from. */
export const Blocked = pipelineStory('blocked', 'Blocked', async canvas => {
  await expect(canvas.getByText('Nothing was started')).toBeInTheDocument()
  await expect(canvas.getByText('milestone.temp.issued_late')).toBeInTheDocument()
  await expect(canvas.getByText('task.advanced_config.issued_covariates.temp.lead_hours')).toBeInTheDocument()
})

/** Pre-flight confirm issue: waits for the user's OK. */
export const BlockedConfirm = pipelineStory('blocked_confirm', 'Blocked', async canvas => {
  await expect(canvas.getByText('tft.rollout')).toBeInTheDocument()
  await expect(canvas.getByText(/need your OK/)).toBeInTheDocument()
})

/** The backend refused the request (4xx). */
export const Infeasible = pipelineStory('infeasible', 'Infeasible', async canvas => {
  await expect(canvas.getByText('Request refused (HTTP 404)')).toBeInTheDocument()
  await expect(canvas.getByText('Forecast task not found')).toBeInTheDocument()
})

/** Still running when the pipeline stopped waiting; the run continues on the server. */
export const FailedTimeout = pipelineStory('failed_timeout', 'Failed', async canvas => {
  await expect(canvas.getByText('Still running when the pipeline stopped waiting')).toBeInTheDocument()
  await startedOnServer(canvas)
})

/** Queued, no worker picked it up. */
export const FailedQueued = pipelineStory('failed_queued', 'Failed', async canvas => {
  await expect(canvas.getByText('No worker picked it up')).toBeInTheDocument()
  await startedOnServer(canvas)
})

/** The user stopped the pipeline while it waited. */
export const FailedAborted = pipelineStory('failed_aborted', 'Failed', async canvas => {
  await expect(canvas.getByText('Aborted while waiting')).toBeInTheDocument()
  await startedOnServer(canvas)
})

/** Polling the run list failed after the run was started. */
export const FailedPolling = pipelineStory('failed_polling', 'Failed', async canvas => {
  await expect(canvas.getByText('Polling failed')).toBeInTheDocument()
  await expect(canvas.getByText('backend 500: db down')).toBeInTheDocument()
  await startedOnServer(canvas)
})

/** The run itself failed. */
export const FailedRun = pipelineStory('failed_run', 'Failed', async canvas => {
  await expect(canvas.getByText('Run failed')).toBeInTheDocument()
  await expect(canvas.getByText('no module named darts')).toBeInTheDocument()
  await expect(canvas.getByText('Run #900 was started.')).toBeInTheDocument()
})

/** An envelope with the wrong shape: `[invalid result]` and the raw JSON, no throw. */
export const InvalidResult: Story = {
  render: () => (
    <ToolCallList>
      <ToolView
        name="forecast_pipeline"
        args={{ task_id: 7 }}
        result={{
          content: [],
          details: { outcome: 'ok', data: { verdict: 'better', mae_delta: 'a lot' } },
        }}
        defaultOpen
      />
    </ToolCallList>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.getByText('[invalid result]')).toBeInTheDocument()
    await expect(canvas.getByRole('tab', { name: 'Result' })).toBeInTheDocument()
  },
}
