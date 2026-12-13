import type { Metadata } from 'next'

import { TariffsWorkbench } from '@/components/tariffs/tariffs-workbench'

export const metadata: Metadata = {
  title: 'Tariffs | DigiRES',
  description:
    'Configure structured electricity tariffs, EU capacity charges (NL kWmax, BE VREG, SE Effektavgift), CSV price strips, and baseline-vs-controlled billing comparisons.',
}

export default function TariffsPage() {
  return <TariffsWorkbench />
}
