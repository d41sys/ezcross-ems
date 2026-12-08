import type { Metadata } from 'next'

export const metadata: Metadata = {
  title: 'Environment | DigiRES',
  description:
    'Edit the energy system, buildings and community of an environment.',
}

export default function EnvironmentLayout({ children }: { children: React.ReactNode }) {
  return children
}
