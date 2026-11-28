'use client'

import { use } from 'react'
import { SimulationsClient } from '@/components/simulations/simulations-client'

interface SimulationsPageProps {
  params: Promise<{ id: string }>
}

export default function SimulationsPage({ params }: SimulationsPageProps) {
  const { id } = use(params)

  return <SimulationsClient envId={Number(id)} />
}
