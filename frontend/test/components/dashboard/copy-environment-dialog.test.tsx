import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { CopyEnvironmentDialog } from '@/components/dashboard/copy-environment-dialog'
import { copyEnvironment, type Environment } from '@/lib/api'
import type * as ApiModule from '@/lib/api'

const push = vi.fn()

vi.mock('next/navigation', () => ({ useRouter: () => ({ push }) }))

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof ApiModule>()),
  copyEnvironment: vi.fn(),
}))

const submit = () => fireEvent.click(screen.getByRole('button', { name: 'Make a copy' }))

describe('CopyEnvironmentDialog', () => {
  beforeEach(() => {
    push.mockReset()
    vi.mocked(copyEnvironment).mockReset().mockResolvedValue({ id: 9 } as Environment)
  })

  it('suggests a name, sends it trimmed and opens the copy', async () => {
    render(<CopyEnvironmentDialog environment={{ id: 7, name: 'Harbour' }} token="token" onClose={() => {}} />)
    const name = screen.getByRole('textbox', { name: /name of the copy/i })
    expect(name).toHaveValue('Copy of Harbour')

    fireEvent.change(name, { target: { value: '  Harbour, more solar ' } })
    submit()

    await waitFor(() => expect(push).toHaveBeenCalledWith('/environments/9'))
    expect(copyEnvironment).toHaveBeenCalledWith('token', 7, 'Harbour, more solar')
  })

  it('keeps a suggested name inside the limit of the server and refuses an empty one', () => {
    render(<CopyEnvironmentDialog environment={{ id: 7, name: 'x'.repeat(200) }} token="token" onClose={() => {}} />)
    const name = screen.getByRole<HTMLInputElement>('textbox', { name: /name of the copy/i })
    expect(name.value).toHaveLength(200)

    fireEvent.change(name, { target: { value: '   ' } })
    expect(screen.getByRole('button', { name: 'Make a copy' })).toBeDisabled()
  })

  it('makes no copy when the last edits cannot be saved, and can be tried again', async () => {
    const beforeCopy = vi.fn().mockRejectedValueOnce(new Error('Server is away')).mockResolvedValue(undefined)
    render(<CopyEnvironmentDialog environment={{ id: 7, name: 'Harbour' }} token="token" beforeCopy={beforeCopy} onClose={() => {}} />)

    submit()
    expect(await screen.findByText('Server is away')).toBeInTheDocument()
    expect(copyEnvironment).not.toHaveBeenCalled()

    submit()
    await waitFor(() => expect(push).toHaveBeenCalledWith('/environments/9'))
    expect(screen.queryByText('Server is away')).not.toBeInTheDocument()
  })
})
