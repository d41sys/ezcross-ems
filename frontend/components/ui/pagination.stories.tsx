import { useState } from 'react'
import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { DataPagination } from './pagination'

const meta: Meta<typeof DataPagination> = {
  title: 'Components/Pagination',
  component: DataPagination,
  parameters: { layout: 'padded' },
  decorators: [
    (Story) => (
      <div className="max-w-3xl rounded-lg border border-(--border-subtle) bg-(--surface-bg) p-3">
        <Story />
      </div>
    ),
  ],
}

export default meta
type Story = StoryObj<typeof DataPagination>

function Stateful({ total, pageSize: initialSize, compact, withSize }: { total: number; pageSize: number; compact?: boolean; withSize?: boolean }) {
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(initialSize)
  const pageCount = Math.max(1, Math.ceil(total / pageSize))
  return (
    <DataPagination
      page={Math.min(page, pageCount)}
      pageCount={pageCount}
      onPageChange={setPage}
      total={total}
      pageSize={pageSize}
      onPageSizeChange={withSize ? (size) => { setPageSize(size); setPage(1) } : undefined}
      pageSizeOptions={withSize ? [10, 25, 50] : undefined}
      itemLabel="meter readings"
      compact={compact}
    />
  )
}

/** 42 datasets, 7 per page. */
export const Default: Story = {
  render: () => <Stateful total={42} pageSize={7} />,
}

/** 1,284 smart-meter readings: page numbers collapse into ellipses. */
export const ManyPages: Story = {
  render: () => <Stateful total={1284} pageSize={25} />,
}

export const WithPageSize: Story = {
  render: () => <Stateful total={1284} pageSize={25} withSize />,
}

/** Dense footer for side panels: summary + prev/next only. */
export const Compact: Story = {
  render: () => <Stateful total={96} pageSize={12} compact />,
}
