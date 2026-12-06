import { describe, expect, it, vi } from 'vitest'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AgentDrawer } from '@/components/agent/agent-drawer'
import { AgentProvider } from '@/components/agent/agent-provider'
import {
  EMPTY_EDIT_HISTORY,
  approvalTargetFromQuestion,
  extractAgentEditFromToolResult,
  isApprovalQuestion,
  latestRedoableEdit,
  latestUndoableEdit,
  recordAgentEdit,
  redoAgentEdit,
  undoAgentEdit,
  type AgentEditRecord,
} from '@/lib/agent/edit-history'
import { ezcWireSource, type WireSocket } from '@/lib/agent/ezc-wire-source'
import { AgentStore } from '@/lib/agent/store'
import type * as AgentApi from '@/lib/api/agent'

vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: { user: { accessToken: 'token' } } }),
}))

vi.mock('@/lib/api/agent', async importOriginal => ({
  ...(await importOriginal<typeof AgentApi>()),
  listConversations: vi.fn(async () => []),
}))

class FakeSocket {
  readyState = 1
  sent: Record<string, unknown>[] = []
  #onMessage: ((event: { data: string }) => void)[] = []

  addEventListener(type: string, fn: (event: { data: string }) => void) {
    if (type === 'message') this.#onMessage.push(fn)
  }
  removeEventListener() {}
  send(data: string) {
    this.sent.push(JSON.parse(data) as Record<string, unknown>)
  }
  close() {}
  receive(frame: unknown) {
    act(() => {
      for (const fn of this.#onMessage) fn({ data: JSON.stringify(frame) })
    })
  }
  framesOf(type: string) {
    return this.sent.filter(frame => frame.t === type)
  }
}

interface MountOptions {
  onUndoAgentEdit?: (record: AgentEditRecord) => Promise<void> | void
  onRedoAgentEdit?: (record: AgentEditRecord) => Promise<void> | void
}

async function mountPanel(options: MountOptions = {}) {
  const sockets: FakeSocket[] = []
  const source = ezcWireSource({
    getToken: () => 'token',
    openSocket: async () => {
      const socket = new FakeSocket()
      sockets.push(socket)
      return socket as unknown as WireSocket
    },
  })
  let tick = 1_000
  const store = new AgentStore({ now: () => (tick += 100) })
  const user = userEvent.setup()

  render(
    <AgentProvider
      source={source}
      store={store}
      initialOpen
      onUndoAgentEdit={options.onUndoAgentEdit}
      onRedoAgentEdit={options.onRedoAgentEdit}
    >
      <AgentDrawer />
    </AgentProvider>,
  )

  await waitFor(() => expect(sockets).toHaveLength(1))
  const socket = sockets[0]!
  socket.receive({ t: 'welcome', proto: 2, state: { isStreaming: false, queuedMessageCount: 0 } })
  socket.receive({ t: 'snapshot', sessionId: 'user-1-abc', isStreaming: false, messages: [], activeTools: [] })

  return { socket, store, user }
}

describe('edit-history pure model', () => {
  it('records, deduplicates, undoes, and redoes edits in LIFO order', () => {
    let tick = 100
    const now = () => (tick += 10)

    let history = recordAgentEdit(
      EMPTY_EDIT_HISTORY,
      {
        toolCallId: 'call-1',
        label: 'Resize PV array',
        target: 'PV array',
        before: { capacityKw: 50 },
        after: { capacityKw: 80 },
      },
      now,
    )
    // Duplicate toolCallId is ignored (reference preserved).
    expect(
      recordAgentEdit(
        history,
        {
          toolCallId: 'call-1',
          label: 'Resize PV array',
          target: 'PV array',
          before: { capacityKw: 50 },
          after: { capacityKw: 80 },
        },
        now,
      ),
    ).toBe(history)

    history = recordAgentEdit(
      history,
      {
        toolCallId: 'call-2',
        label: 'Update battery capacity',
        target: 'Battery storage',
        before: { capacityKwh: 100 },
        after: { capacityKwh: 250 },
      },
      now,
    )

    expect(latestUndoableEdit(history)?.target).toBe('Battery storage')
    expect(latestRedoableEdit(history)).toBeNull()

    history = undoAgentEdit(history, 'edit_call-2', now)
    expect(history[1]?.undone).toBe(true)
    expect(latestUndoableEdit(history)?.target).toBe('PV array')
    expect(latestRedoableEdit(history)?.target).toBe('Battery storage')

    history = undoAgentEdit(history, 'edit_call-1', now)
    expect(latestUndoableEdit(history)).toBeNull()
    expect(latestRedoableEdit(history)?.target).toBe('PV array')

    history = redoAgentEdit(history, 'edit_call-1')
    expect(history[0]?.undone).toBe(false)
    expect(latestRedoableEdit(history)?.target).toBe('Battery storage')
  })

  it('extracts reversible edits only from successful mutating tool payloads', () => {
    expect(
      extractAgentEditFromToolResult('c1', 'read_timeseries', { outcome: 'ok', data: { rows: 8760 } }),
    ).toBeNull()

    expect(
      extractAgentEditFromToolResult('c2', 'update_asset', {
        outcome: 'denied',
        edit: { target: 'Battery', before: 100, after: 200 },
      }),
    ).toBeNull()

    expect(
      extractAgentEditFromToolResult('c3', 'update_building_asset', {
        outcome: 'ok',
        edit: { target: 'Battery storage', label: 'Set battery to 250 kWh', before: { kwh: 100 }, after: { kwh: 250 } },
      }),
    ).toEqual({
      toolCallId: 'c3',
      target: 'Battery storage',
      label: 'Set battery to 250 kWh',
      before: { kwh: 100 },
      after: { kwh: 250 },
    })
  })

  it('identifies blocking approval questions and extracts their target', () => {
    const q = 'Allow update_building_asset (resize battery)? Arguments: {"kwh":250}. Reply "approve" to run it or "deny" to block it.'
    expect(isApprovalQuestion(q)).toBe(true)
    expect(approvalTargetFromQuestion(q)).toBe('update_building_asset (resize battery)')
    expect(isApprovalQuestion('Which month should the study cover?')).toBe(false)
  })
})

describe('Agent panel approval blocking and undoable agent edits', () => {
  it('blocks a mutating change until answered and applies it only after Allow', async () => {
    const { socket, store, user } = await mountPanel()

    await user.type(screen.getByLabelText('Agent message input'), 'Increase battery to 250 kWh{Enter}')
    await waitFor(() => expect(socket.framesOf('prompt')).toHaveLength(1))

    socket.receive({
      t: 'approval-request',
      id: 'call-edit-1',
      toolCallId: 'call-edit-1',
      toolName: 'update_building_asset',
      intent: 'set battery to 250 kWh',
      args: { target: 'Battery storage', capacity_kwh: 250 },
      level: 'mutate',
    })

    // Approval card explicitly signals the change is blocked until answered and cannot be skipped.
    expect(await screen.findByText('Approval required')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent(/Change blocked until answered/i)
    expect(screen.queryByRole('button', { name: 'Skip' })).toBeNull()
    expect(store.getSnapshot().editHistory).toHaveLength(0)

    // Attempting to send another message while approval is pending queues it instead of bypassing.
    await user.type(screen.getByLabelText('Agent message input'), 'apply anyway{Enter}')
    expect(await screen.findByText('1 queued')).toBeInTheDocument()
    expect(socket.framesOf('prompt')).toHaveLength(1)

    // Click Allow -> host receives approve and gate closes.
    await user.click(screen.getByRole('button', { name: /Allow update_building_asset/i }))
    await waitFor(() => expect(socket.framesOf('approve')).toEqual([{ t: 'approve', id: 'call-edit-1' }]))
    expect(store.getSnapshot().questions).toBeNull()

    // Host runs the approved mutating tool and reports its before/after snapshot.
    socket.receive({
      t: 'event',
      event: {
        type: 'tool_execution_start',
        toolCallId: 'call-edit-1',
        toolName: 'update_building_asset',
        args: { capacity_kwh: 250 },
      },
    })
    socket.receive({
      t: 'event',
      event: {
        type: 'tool_execution_end',
        toolCallId: 'call-edit-1',
        toolName: 'update_building_asset',
        result: {
          outcome: 'ok',
          edit: {
            target: 'Battery storage',
            label: 'Set capacity to 250 kWh',
            before: { capacity_kwh: 100 },
            after: { capacity_kwh: 250 },
          },
        },
      },
    })
    socket.receive({ t: 'event', event: { type: 'agent_end' } })

    const editsRegion = await screen.findByRole('region', { name: 'Agent edits' })
    expect(within(editsRegion).getByText('Battery storage')).toBeInTheDocument()
    expect(within(editsRegion).getByRole('button', { name: 'Undo Battery storage' })).toBeEnabled()
  })

  it('keeps a mutating change blocked/cancelled when the user clicks Deny', async () => {
    const { socket, store, user } = await mountPanel()

    await user.type(screen.getByLabelText('Agent message input'), 'Delete PV inverter{Enter}')
    await waitFor(() => expect(socket.framesOf('prompt')).toHaveLength(1))

    socket.receive({
      t: 'approval-request',
      id: 'call-deny-1',
      toolCallId: 'call-deny-1',
      toolName: 'delete_building_asset',
      args: { target: 'PV inverter' },
      level: 'mutate',
    })

    expect(await screen.findByText('Approval required')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /Deny delete_building_asset/i }))

    await waitFor(() => expect(socket.framesOf('deny')).toEqual([{ t: 'deny', id: 'call-deny-1' }]))
    expect(socket.framesOf('approve')).toHaveLength(0)

    socket.receive({
      t: 'event',
      event: {
        type: 'tool_execution_end',
        toolCallId: 'call-deny-1',
        toolName: 'delete_building_asset',
        result: { outcome: 'denied' },
        isError: true,
      },
    })
    socket.receive({ t: 'event', event: { type: 'agent_end' } })

    expect(store.getSnapshot().editHistory).toHaveLength(0)
    expect(screen.queryByRole('region', { name: 'Agent edits' })).toBeNull()
  })

  it('undoes an applied agent edit via onUndoAgentEdit with before/after snapshots and redoes via onRedoAgentEdit', async () => {
    const onUndoAgentEdit = vi.fn(async () => {})
    const onRedoAgentEdit = vi.fn(async () => {})
    const { store, user } = await mountPanel({ onUndoAgentEdit, onRedoAgentEdit })

    act(() => {
      store.recordAgentEdit({
        toolCallId: 'call-battery',
        target: 'Battery storage',
        label: 'Update capacity from 100 to 250 kWh',
        before: { capacity_kwh: 100 },
        after: { capacity_kwh: 250 },
      })
    })

    const editsRegion = await screen.findByRole('region', { name: 'Agent edits' })
    expect(within(editsRegion).getByText('Applied')).toBeInTheDocument()

    await user.click(within(editsRegion).getByRole('button', { name: 'Undo Battery storage' }))

    await waitFor(() => expect(onUndoAgentEdit).toHaveBeenCalledTimes(1))
    expect(onUndoAgentEdit).toHaveBeenCalledWith(
      expect.objectContaining({
        id: 'edit_call-battery',
        toolCallId: 'call-battery',
        target: 'Battery storage',
        before: { capacity_kwh: 100 },
        after: { capacity_kwh: 250 },
        undone: false,
      }),
    )

    expect(store.getSnapshot().editHistory[0]?.undone).toBe(true)
    expect(within(editsRegion).getByText('Undone')).toBeInTheDocument()

    await user.click(within(editsRegion).getByRole('button', { name: 'Redo Battery storage' }))

    await waitFor(() => expect(onRedoAgentEdit).toHaveBeenCalledTimes(1))
    expect(onRedoAgentEdit).toHaveBeenCalledWith(
      expect.objectContaining({
        id: 'edit_call-battery',
        target: 'Battery storage',
        before: { capacity_kwh: 100 },
        after: { capacity_kwh: 250 },
        undone: true,
      }),
    )
    expect(store.getSnapshot().editHistory[0]?.undone).toBe(false)
    expect(within(editsRegion).getByRole('button', { name: 'Undo Battery storage' })).toBeEnabled()
  })

  it('preserves applied state and renders an accessible error alert when undo rejects', async () => {
    const onUndoAgentEdit = vi.fn(async () => {
      throw new Error('Failed to revert building asset')
    })
    const { store, user } = await mountPanel({ onUndoAgentEdit })

    act(() => {
      store.recordAgentEdit({
        toolCallId: 'call-fail',
        target: 'Heat pump',
        label: 'Raise thermal limit to 40 kW',
        before: { thermal_kw: 25 },
        after: { thermal_kw: 40 },
      })
    })

    const editsRegion = await screen.findByRole('region', { name: 'Agent edits' })
    await user.click(within(editsRegion).getByRole('button', { name: 'Undo Heat pump' }))

    const alert = await within(editsRegion).findByRole('alert')
    expect(alert).toHaveTextContent('Failed to revert building asset')

    // Edit remains applied and undoable.
    expect(store.getSnapshot().editHistory[0]?.undone).toBe(false)
    expect(within(editsRegion).getByText('Applied')).toBeInTheDocument()
    expect(within(editsRegion).getByRole('button', { name: 'Undo Heat pump' })).toBeEnabled()
  })

  it('undoes multiple sequential agent edits in strict LIFO order and resets cleanly on session clear', async () => {
    const undoneOrder: string[] = []
    const redoneOrder: string[] = []
    const onUndoAgentEdit = vi.fn(async (record: AgentEditRecord) => {
      undoneOrder.push(record.target)
    })
    const onRedoAgentEdit = vi.fn(async (record: AgentEditRecord) => {
      redoneOrder.push(record.target)
    })
    const { socket, store, user } = await mountPanel({ onUndoAgentEdit, onRedoAgentEdit })

    act(() => {
      store.recordAgentEdit({
        toolCallId: 'call-1',
        target: 'PV array',
        label: 'Resize PV to 80 kWp',
        before: { kwp: 50 },
        after: { kwp: 80 },
      })
      store.recordAgentEdit({
        toolCallId: 'call-2',
        target: 'Battery storage',
        label: 'Resize battery to 250 kWh',
        before: { kwh: 100 },
        after: { kwh: 250 },
      })
    })

    const editsRegion = await screen.findByRole('region', { name: 'Agent edits' })
    expect(within(editsRegion).getByText('2 applied')).toBeInTheDocument()

    // LIFO: newest edit (Battery storage) is undoable first; earlier edit (PV array) waits.
    const undoBattery = within(editsRegion).getByRole('button', { name: 'Undo Battery storage' })
    const undoPv = within(editsRegion).getByRole('button', { name: 'Undo PV array' })
    expect(undoBattery).toBeEnabled()
    expect(undoPv).toBeDisabled()

    await user.click(undoBattery)
    await waitFor(() => expect(undoneOrder).toEqual(['Battery storage']))

    // Now PV array is top of stack and becomes undoable.
    await waitFor(() => expect(within(editsRegion).getByRole('button', { name: 'Undo PV array' })).toBeEnabled())
    await user.click(within(editsRegion).getByRole('button', { name: 'Undo PV array' }))
    await waitFor(() => expect(undoneOrder).toEqual(['Battery storage', 'PV array']))
    expect(within(editsRegion).getByText('All undone')).toBeInTheDocument()

    // Redo proceeds in forward application order: PV array first, then Battery storage.
    expect(within(editsRegion).getByRole('button', { name: 'Redo PV array' })).toBeEnabled()
    expect(within(editsRegion).getByRole('button', { name: 'Redo Battery storage' })).toBeDisabled()

    await user.click(within(editsRegion).getByRole('button', { name: 'Redo PV array' }))
    await waitFor(() => expect(redoneOrder).toEqual(['PV array']))
    await waitFor(() => expect(within(editsRegion).getByRole('button', { name: 'Redo Battery storage' })).toBeEnabled())
    await user.click(within(editsRegion).getByRole('button', { name: 'Redo Battery storage' }))
    await waitFor(() => expect(redoneOrder).toEqual(['PV array', 'Battery storage']))

    // Clearing / switching sessions (new_session empty snapshot) resets edit history cleanly.
    socket.receive({ t: 'snapshot', sessionId: 'user-1-new', isStreaming: false, messages: [], activeTools: [] })
    await waitFor(() => expect(store.getSnapshot().editHistory).toHaveLength(0))
    expect(screen.queryByRole('region', { name: 'Agent edits' })).toBeNull()
  })
})
