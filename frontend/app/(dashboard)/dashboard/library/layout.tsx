import type { Metadata } from 'next'

export const metadata: Metadata = {
  title: 'Library | DigiRES',
  description:
    'Workspace-wide resources: simulations, datasets, and reference documents.',
}

export default function LibraryLayout({ children }: { children: React.ReactNode }) {
  return children
}
