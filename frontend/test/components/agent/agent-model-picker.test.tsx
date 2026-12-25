import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { codexModel } from '@/components/agent/__fixtures__/model'
import { AgentModelPicker } from '@/components/agent/agent-model-picker'
import type { AgentModel } from '@/lib/agent/frames'

const agent = vi.hoisted(() => ({
  model: null as AgentModel | null,
  setModel: vi.fn(async () => {}),
  working: false,
}))
vi.mock('@/components/agent/agent-provider', () => ({ useAgent: () => agent }))

beforeEach(() => {
  vi.clearAllMocks()
  agent.model = codexModel
  agent.working = false
})

// Picking a level in the submenu needs a real layout: story `ComposerReasoningPicked`.
describe('AgentModelPicker', () => {
  it('picks another model and leaves its level to the host', async () => {
    const user = userEvent.setup()
    render(<AgentModelPicker />)
    await user.click(screen.getByRole('button', { name: 'Model: 6 Sol, Medium reasoning' }))
    expect(await screen.findByRole('menuitemradio', { name: /^6 Sol/ })).toHaveAttribute('aria-checked', 'true')
    await user.click(screen.getByRole('menuitemradio', { name: /^6 Astra/ }))
    expect(agent.setModel).toHaveBeenCalledExactlyOnceWith('gpt-6-astra')
  })

  it('offers no reasoning for a model without levels, and says when the pick takes effect', async () => {
    agent.model = { ...codexModel, id: 'gpt-6-luna', name: '6 Luna', level: undefined }
    agent.working = true
    render(<AgentModelPicker />)
    await userEvent.setup().click(screen.getByRole('button', { name: 'Model: 6 Luna' }))
    expect(await screen.findByText('Model for the next message')).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: /^Reasoning/ })).toBeNull()
  })

  it('only names the model without a list, and shows nothing before one is known', () => {
    agent.model = { id: 'default', name: 'Codex', provider: 'codex', options: [] }
    const { rerender, container } = render(<AgentModelPicker />)
    expect(screen.getByText('Codex')).toBeInTheDocument()
    expect(screen.queryByRole('button')).toBeNull()
    agent.model = null
    rerender(<AgentModelPicker className="h-6" />)
    expect(container).toBeEmptyDOMElement()
  })
})
