import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { Accordion, Pagination, PaginationContent, PaginationItem, PaginationLink, StatusIndicator, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui'

describe('Accordion', () => {
  it('toggles open state when clicked', () => {
    render(<Accordion items={[{ title: 'Why it matters', content: 'Shared interaction rules.' }]} />)
    const trigger = screen.getByRole('button', { name: /why it matters/i })
    expect(trigger).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(trigger)
    expect(trigger).toHaveAttribute('aria-expanded', 'true')
  })
})

describe('Accordion items shorthand', () => {
  it('collapses siblings and preserves ReactNode titles', () => {
    render(
      <Accordion
        items={[
          { title: <strong>First title</strong>, content: 'Alpha' },
          { title: <strong>Second title</strong>, content: 'Beta' },
        ]}
      />,
    )
    const first = screen.getByRole('button', { name: 'First title' })
    const second = screen.getByRole('button', { name: 'Second title' })
    fireEvent.click(first)
    expect(first).toHaveAttribute('aria-expanded', 'true')
    fireEvent.click(second)
    expect(second).toHaveAttribute('aria-expanded', 'true')
    expect(first).toHaveAttribute('aria-expanded', 'false')
  })
})

describe('Pagination', () => {
  it('renders active and disabled links as truthful navigation controls', () => {
    render(
      <Pagination>
        <PaginationContent>
          <PaginationItem>
            <PaginationLink isDisabled>Previous</PaginationLink>
          </PaginationItem>
          <PaginationItem>
            <PaginationLink href="?page=2" isActive>2</PaginationLink>
          </PaginationItem>
        </PaginationContent>
      </Pagination>,
    )

    const disabled = screen.getByText('Previous').closest('a')
    expect(disabled).toHaveAttribute('aria-disabled', 'true')
    expect(disabled).not.toHaveAttribute('href')
    expect(screen.getByText('2').closest('a')).toHaveAttribute('aria-current', 'page')
  })
})

describe('DataTable', () => {
  it('renders with the shared panel treatment', () => {
    const { container } = render(
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Asset</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          <TableRow>
            <TableCell>Solar</TableCell>
          </TableRow>
        </TableBody>
      </Table>,
    )
    const table = container.querySelector('table')
    expect(table).not.toBeNull()
  })
})
