import type { Metadata } from 'next'
import { DayAheadPricePanel } from '@/components/market-prices/day-ahead-price-panel'

export const metadata: Metadata = {
  title: 'Day-Ahead Market Prices | DigiRES',
  description: 'Fetch cached European day-ahead electricity prices and import them as tariff datasets.',
}

export default function MarketPricesPage() {
  return (
    <div className="look-grid min-h-full bg-(--surface-canvas) p-2.5">
      <div className="flex w-full flex-col gap-3">
        <DayAheadPricePanel />
      </div>
    </div>
  )
}
