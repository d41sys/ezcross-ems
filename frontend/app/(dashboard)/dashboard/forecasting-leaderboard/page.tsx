import { Suspense } from 'react'
import { type Metadata } from 'next'

import { ChampionLeaderboardLoading } from '@/components/forecasting/champion-leaderboard-loading'
import { ForecastingLeaderboardClient } from '@/components/forecasting/forecasting-leaderboard-client'

export const metadata: Metadata = {
  title: 'Forecasting Leaderboard | DigiRES',
  description:
    'Champion/challenger model leaderboard, automatic promotion policies, and audit trail for forecasting tasks.',
}

export default function ForecastingLeaderboardPage() {
  return (
    <Suspense fallback={<ChampionLeaderboardLoading />}>
      <ForecastingLeaderboardClient />
    </Suspense>
  )
}
