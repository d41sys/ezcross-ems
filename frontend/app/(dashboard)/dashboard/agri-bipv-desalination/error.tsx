'use client'

import { RouteError } from '@/components/layout'

interface ErrorPageProps {
  error: Error & { digest?: string }
  reset: () => void
}

export default function ErrorPage({ error, reset }: ErrorPageProps) {
  return <RouteError error={error} reset={reset} label="Agri, BIPV & Desalination" />
}
