import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { AvatarGroup, Carousel } from '@/components/ui'

describe('AvatarGroup', () => {
  it('renders grouped avatar semantics', () => {
    render(<AvatarGroup avatars={[{ value: 'AK' }, { value: 'BM' }, { value: 'CS' }]} />)
    const group = screen.getByRole('group', { name: /3 users/i })
    expect(group).toBeInTheDocument()
  })
})

describe('Carousel', () => {
  it('renders carousel semantics and controls', () => {
    render(
      <Carousel className="w-full">
        <div className="flex gap-4">
          <div>Solar output 42 kW</div>
          <div>Battery SoC 82%</div>
        </div>
      </Carousel>,
    )
    expect(screen.getByRole('group')).toBeInTheDocument()
  })
})
