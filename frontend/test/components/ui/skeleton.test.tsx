import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { Skeleton, SkeletonTable, SkeletonText } from '@/components/ui/skeleton'

describe('Skeleton', () => {
  it('is hidden from assistive tech by default', () => {
    const { container } = render(<Skeleton />)
    expect(container.firstChild).toHaveAttribute('aria-hidden', 'true')
  })

  it('applies numeric and string sizes as inline styles', () => {
    const { container } = render(<Skeleton width={120} height="2rem" />)
    const el = container.firstChild as HTMLElement
    expect(el.style.width).toBe('120px')
    expect(el.style.height).toBe('2rem')
  })

  it('renders the requested number of text lines and table cells', () => {
    const text = render(<SkeletonText lines={4} />)
    expect(text.container.querySelectorAll('[data-slot=skeleton]')).toHaveLength(4)
    const table = render(<SkeletonTable rows={3} columns={2} />)
    // header row + 3 body rows, 2 cells each
    expect(table.container.querySelectorAll('[data-slot=skeleton]')).toHaveLength(8)
  })
})
