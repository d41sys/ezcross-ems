import { redirect } from 'next/navigation'

export default async function LegacyEnvironmentSimulationsPage({
  params,
}: {
  params: Promise<{ id: string }>
}) {
  const { id } = await params
  redirect(`/environments/${id}/simulations`)
}
