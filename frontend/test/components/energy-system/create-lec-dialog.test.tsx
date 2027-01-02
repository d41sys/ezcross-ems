import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'

import { CreateLecDialog } from '@/components/energy-system/create-lec-dialog'
import * as envApi from '@/lib/api/environments'
import type { Building, LEC } from '@/lib/api/environments'

it('goes on with the community it created when adding a building failed', async () => {
  const lec = { id: 9, name: 'Campus' } as LEC
  const create = vi.spyOn(envApi, 'createLec').mockResolvedValue(lec)
  vi.spyOn(envApi, 'updateLec').mockResolvedValue(lec)
  const add = vi.spyOn(envApi, 'addBuildingToLec').mockRejectedValueOnce(new Error('offline')).mockResolvedValue(lec)
  const onClose = vi.fn()
  render(
    <CreateLecDialog
      open
      envId={7}
      token="token"
      buildings={[{ id: 3, name: 'Library' } as Building]}
      onClose={onClose}
      onSuccess={vi.fn()}
    />,
  )
  fireEvent.change(screen.getByLabelText(/Community name/), { target: { value: 'Campus' } })
  fireEvent.click(screen.getByRole('checkbox', { name: 'Library' }))

  fireEvent.click(screen.getByRole('button', { name: 'Create' }))
  expect(await screen.findByText('offline')).toBeInTheDocument()
  fireEvent.click(await screen.findByRole('button', { name: 'Create' }))

  await waitFor(() => expect(onClose).toHaveBeenCalled())
  expect(create).toHaveBeenCalledTimes(1)
  expect(add).toHaveBeenLastCalledWith('token', 9, 3)
})
