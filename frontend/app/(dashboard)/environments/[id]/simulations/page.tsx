import { SimulationsClient } from '@/components/simulations/simulations-client'

interface SimulationsPageProps {
  params: Promise<{ id: string }>
  searchParams: Promise<{ simulationId?: string }>
}

export default async function SimulationsPage({ params, searchParams }: SimulationsPageProps) {
  const [{ id }, { simulationId }] = await Promise.all([params, searchParams])

  return <SimulationsClient envId={Number(id)} simulationId={simulationId} />
}
