import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import MarketingLayout from '@/app/(marketing)/layout'
import { MarketingLanding } from '@/components/marketing/marketing-landing'

describe('MarketingLanding', () => {
  it('renders the hero, workflow stage index, and every stage section', () => {
    render(<MarketingLanding />)

    expect(
      screen.getByRole('heading', { level: 1, name: /district energy orchestration for planners/i }),
    ).toBeInTheDocument()
    expect(
      screen.getByText(
        /move from district site intake to simulation-ready portfolios, forecasting, optimization, and market qualification without switching tools/i,
      ),
    ).toBeInTheDocument()
    expect(screen.getAllByRole('link', { name: /launch dashboard/i })).toHaveLength(2)

    const stageNav = screen.getByRole('navigation', { name: /platform workflow stages/i })
    for (const [href, name] of [
      ['#intake', /define the district scope/i],
      ['#compose', /configure the asset mix/i],
      ['#simulate', /run the annual model/i],
      ['#qualify', /score market eligibility/i],
    ] as const) {
      expect(within(stageNav).getByRole('link', { name })).toHaveAttribute('href', href)
      expect(screen.getByRole('heading', { level: 2, name })).toBeInTheDocument()
    }

    expect(screen.getByText(/rooftop and ground-mount generation/i)).toBeInTheDocument()
    expect(screen.getByText(/hourly timesteps per annual simulation/i)).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: /begin at stage 1\.0 with your own district/i })).toBeInTheDocument()
  })

  it('renders the public shell with a theme toggle and structured footer navigation', () => {
    render(
      <MarketingLayout>
        <MarketingLanding />
      </MarketingLayout>,
    )

    expect(screen.getByRole('radio', { name: /dark mode/i })).toBeInTheDocument()
    expect(screen.getByText(/^Platform$/i)).toBeInTheDocument()
    expect(screen.getByText(/^Resources$/i)).toBeInTheDocument()
    expect(screen.getByText(/^Legal$/i)).toBeInTheDocument()
    expect(screen.getByText(/cetp-2023-00493/i)).toBeInTheDocument()
  })

  it('uses DigiRES-specific proof instead of unrelated generic brand logos', () => {
    render(<MarketingLanding />)

    expect(screen.getByText(/eu-funded faas platform/i)).toBeInTheDocument()
    const markets = screen.getByRole('table', {
      name: /grid operator, reserve services, and spot markets per supported country/i,
    })
    for (const operator of ['TenneT', 'Svenska Kraftnät', 'Elia']) {
      expect(within(markets).getByText(operator)).toBeInTheDocument()
    }
    expect(screen.queryByRole('img', { name: /google logo/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('img', { name: /stripe logo/i })).not.toBeInTheDocument()
  })
})
