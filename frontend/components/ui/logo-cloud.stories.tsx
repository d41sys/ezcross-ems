import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import { LogoCloud } from './logo-cloud'

const meta: Meta<typeof LogoCloud> = {
  title: 'Components/LogoCloud',
  component: LogoCloud,
  tags: ['autodocs'],
}

export default meta
type Story = StoryObj<typeof LogoCloud>

const GRID_OPERATORS = [
  { name: 'TenneT TSO', href: 'https://www.tennet.eu' },
  { name: 'Enexis Netbeheer', href: 'https://www.enexis.nl' },
  { name: 'Alliander DSO', href: 'https://www.alliander.com' },
  { name: 'Stedin Group', href: 'https://www.stedin.net' },
  { name: 'Eneco Energy', href: 'https://www.eneco.com' },
  { name: 'Vattenfall Nord', href: 'https://www.vattenfall.com' },
]

export const GridOperators: Story = {
  args: {
    logos: GRID_OPERATORS,
    limit: 6,
    className: 'max-w-2xl p-6 rounded-lg border border-(--border-subtle) bg-(--surface-canvas)',
  },
}

export const RotatingPartnerCloud: Story = {
  args: {
    logos: [
      ...GRID_OPERATORS,
      { name: 'Elia Transmission' },
      { name: 'Svenska Kraftnät' },
      { name: 'Energinet' },
    ],
    limit: 4,
    rotationInterval: 3000,
    className: 'max-w-xl p-6 rounded-lg border border-(--border-subtle) bg-(--surface-canvas)',
  },
}
