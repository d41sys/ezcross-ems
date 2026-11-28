import { redirect } from 'next/navigation'

export default async function LegacyEnvironmentLecPage({
  params,
}: {
  params: Promise<{ id: string }>
}) {
  const { id } = await params
  // The energy community is edited on the environment page; a separate /lec page never existed.
  redirect(`/environments/${id}`)
}
