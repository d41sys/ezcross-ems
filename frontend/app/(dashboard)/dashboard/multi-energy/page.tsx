import { type Metadata } from 'next'
import { MultiEnergyWorkbench } from '@/components/multi-energy/multi-energy-workbench'

export const metadata: Metadata = {
  title: 'Multi-energy district | DigiRES',
  description:
    'ISO 13790 5R1C thermal envelope flexibility, multi-carrier sector coupling, and 4GDH / 5GDHC district heating workbench.',
}

export default function MultiEnergyPage() {
  return <MultiEnergyWorkbench />
}
