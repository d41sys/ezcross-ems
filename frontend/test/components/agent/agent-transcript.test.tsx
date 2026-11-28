import { describe, expect, it } from 'vitest'
import { ToolView } from '@/components/agent/tool-render/tool-view'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import {
  AgentTurn,
  FileDiffCard,
} from '@/components/agent/agent-transcript'
import { messageWithReasoning, messages } from '@/components/agent/__fixtures__/agent'

describe('AgentTranscript', () => {
  it('renders user message as chat bubble and assistant message as document style', () => {
    const { container } = render(
      <div>
        <AgentTurn message={messages[0]} />
        <AgentTurn message={messages[3]} />
      </div>,
    )

    const userTurn = container.querySelector('[data-role="user"]')
    expect(userTurn).toBeInTheDocument()

    const assistantTurn = container.querySelector('[data-role="assistant"]')
    expect(assistantTurn).toBeInTheDocument()
  })

  it('renders "Thought for 12s" and reveals reasoning summary on click', async () => {
    const user = userEvent.setup()
    render(<AgentTurn message={messageWithReasoning} />)

    const thoughtBtn = screen.getByRole('button', { name: /thought for 12s/i })
    expect(thoughtBtn).toBeInTheDocument()
    expect(thoughtBtn).toHaveAttribute('aria-expanded', 'false')

    await user.click(thoughtBtn)
    expect(thoughtBtn).toHaveAttribute('aria-expanded', 'true')
    expect(
      screen.getByText(/identified 4 assets from environment graph/i),
    ).toBeInTheDocument()
  })

  it('ToolView shows the tool, its arguments and result', async () => {
    const user = userEvent.setup()
    const { container } = render(
      <ToolView
        name="custom_query"
        args={{ dataset: 'pv' }}
        result={{ content: [], isError: false, details: { result: { rows: 96 }, duration_s: 0.214 } }}
      />,
    )

    const trigger = screen.getByRole('button', { name: /tool call: custom_query \(success\)/i })
    await user.click(trigger)
    // CodeBlock tokenises JSON, so assert on the rendered text.
    expect(container.textContent).toContain('"dataset": "pv"')
    await user.click(screen.getByRole('tab', { name: 'Result' }))
    expect(container.textContent).toContain('"rows": 96')
  })

  it('FileDiffCard renders path, badges, and formatted diff lines', async () => {
    const user = userEvent.setup()
    const diff = '@@ -1,2 +1,3 @@\n- old_val\n+ new_val\n  context'
    render(
      <FileDiffCard
        filePath="Plan v3"
        additions={1}
        deletions={1}
        diff={diff}
      />,
    )

    expect(screen.getByText('Plan v3')).toBeInTheDocument()
    expect(screen.getByText('+1')).toBeInTheDocument()
    expect(screen.getByText('-1')).toBeInTheDocument()

    const trigger = screen.getByRole('button', { name: /file change:/i })
    await user.click(trigger)

    expect(screen.getByText('new_val')).toBeInTheDocument()
  })
})
