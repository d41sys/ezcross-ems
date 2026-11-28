import { render, screen, fireEvent } from '@testing-library/react'
import { describe, it, expect, vi } from 'vitest'
import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardEyebrow,
  CardAction,
  CardContent,
  CardFooter,
  CardStat,
} from '@/components/ui/card'

describe('Card', () => {
  it('renders children', () => {
    render(<Card>Card content</Card>)
    expect(screen.getByText('Card content')).toBeInTheDocument()
  })

  it('renders a labelled region when used as a section', () => {
    render(
      <>
        <Card as="section">
          <CardHeader>
            <CardTitle>Environments</CardTitle>
          </CardHeader>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Plain card</CardTitle>
          </CardHeader>
        </Card>
      </>,
    )
    expect(screen.getByRole('region', { name: 'Environments' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Plain card' })).not.toBeInTheDocument()
  })

  it('merges custom className', () => {
    const { container } = render(<Card className="custom-card">Content</Card>)
    expect(container.firstChild).toHaveClass('custom-card')
  })

  it('exposes single selection as a radio and toggles aria-checked', () => {
    const { rerender } = render(<Card selectable selected={false}>Option A</Card>)
    const card = screen.getByRole('radio', { name: 'Option A' })
    expect(card).toHaveAttribute('aria-checked', 'false')

    rerender(<Card selectable selected>Option A</Card>)
    expect(card).toHaveAttribute('aria-checked', 'true')
  })

  it('exposes multiple selection as a checkbox', () => {
    render(<Card selectable selectionMode="multiple" selected>KPI: peak kW</Card>)
    expect(screen.getByRole('checkbox', { name: 'KPI: peak kW' })).toHaveAttribute('aria-checked', 'true')
  })

  it('activates a selectable card from the keyboard', () => {
    const onClick = vi.fn()
    render(<Card selectable onClick={onClick}>Option B</Card>)
    const card = screen.getByRole('radio', { name: 'Option B' })
    fireEvent.keyDown(card, { key: 'Enter' })
    fireEvent.keyDown(card, { key: ' ' })
    expect(onClick).toHaveBeenCalledTimes(2)
  })

  it('renders loading state with status role and skeletons', () => {
    render(<Card loading loadingLabel="Loading metrics…" />)
    const status = screen.getByRole('status')
    expect(status).toHaveAttribute('aria-label', 'Loading metrics…')
    expect(screen.getByText('Loading metrics…')).toBeInTheDocument()
  })

  it('renders error state with alert and retry button', () => {
    const onRetry = vi.fn()
    render(<Card error="Failed to fetch data" onRetry={onRetry} />)
    expect(screen.getByRole('alert')).toHaveTextContent('Failed to fetch data')
    const retryBtn = screen.getByRole('button', { name: /retry/i })
    fireEvent.click(retryBtn)
    expect(onRetry).toHaveBeenCalledTimes(1)
  })

  it('renders empty state', () => {
    render(<Card empty="No records found" />)
    expect(screen.getByText('No records found')).toBeInTheDocument()
  })
})

describe('CardHeader', () => {
  it('renders children and action', () => {
    render(
      <CardHeader action={<button type="button">Edit</button>}>
        <CardEyebrow>Asset</CardEyebrow>
        <CardTitle>Battery BESS-01</CardTitle>
        <CardDescription>500 kWh capacity</CardDescription>
      </CardHeader>,
    )
    expect(screen.getByText('Asset')).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 3 })).toHaveTextContent('Battery BESS-01')
    expect(screen.getByText('500 kWh capacity')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Edit' })).toBeInTheDocument()
  })
})

describe('CardContent and CardFooter', () => {
  it('renders content and footer', () => {
    render(
      <Card>
        <CardContent>Body</CardContent>
        <CardFooter>Footer</CardFooter>
      </Card>,
    )
    expect(screen.getByText('Body')).toBeInTheDocument()
    expect(screen.getByText('Footer')).toBeInTheDocument()
  })
})

describe('CardStat', () => {
  it('renders label, numeric value, unit and sublabel', () => {
    render(
      <CardStat
        label="SOLAR GENERATION"
        value="482.6"
        unit="kWh"
        sublabel="Today's output"
        delta={12.4}
        tone="yellow"
      />,
    )
    expect(screen.getByText('SOLAR GENERATION')).toBeInTheDocument()
    expect(screen.getByText('482.6')).toBeInTheDocument()
    expect(screen.getByText('kWh')).toBeInTheDocument()
    expect(screen.getByText("Today's output")).toBeInTheDocument()
    expect(screen.getByText('+12.4%')).toBeInTheDocument()
  })
})
