import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import EditForecastPage from '@/app/(dashboard)/forecasting/[taskId]/page'

const { getForecastTaskMock, params } = vi.hoisted(() => ({
  getForecastTaskMock: vi.fn(),
  params: { taskId: '12' },
}))

vi.mock('next/navigation', () => ({
  useParams: () => params,
}))

vi.mock('next-auth/react', () => ({
  useSession: () => ({ data: { user: { accessToken: 'token' } } }),
}))

vi.mock('@/components/layout', () => ({
  DashboardPageShell: ({ children }: { children: React.ReactNode }) => <main>{children}</main>,
  FormLoadingShell: ({ label }: { label: string }) => <p>{label}</p>,
}))

vi.mock('@/components/forecasting/forecasting-workbench', () => ({
  ForecastingWorkbench: ({ initialTask }: { initialTask: { name: string } }) => <h1>{initialTask.name}</h1>,
}))

vi.mock('@/lib/api/forecast-tasks', () => ({
  getForecastTask: getForecastTaskMock,
}))

beforeEach(() => {
  getForecastTaskMock.mockReset()
  getForecastTaskMock.mockResolvedValue({ id: 12, name: 'Campus load' })
})

describe('forecast task page', () => {
  it('opens the playground for a numeric task id', async () => {
    params.taskId = '12'
    render(<EditForecastPage />)
    expect(await screen.findByRole('heading', { name: 'Campus load' })).toBeInTheDocument()
    expect(getForecastTaskMock).toHaveBeenCalledWith(12, 'token')
  })

  it.each(['abc', '0', '-3', '1.5'])('reports a non-task id %s as not found instead of loading forever', async (taskId) => {
    params.taskId = taskId
    render(<EditForecastPage />)
    expect(await screen.findByText('Forecast task not found.')).toBeInTheDocument()
    expect(screen.queryByText('Opening the playground')).toBeNull()
    expect(getForecastTaskMock).not.toHaveBeenCalled()
  })
})
