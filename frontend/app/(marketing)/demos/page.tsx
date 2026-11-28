import type { DemoSite } from '@/types/demo'
import { DemoSitesContent } from '@/components/demos/demo-sites-content'
import { buildApiUrl, getServerApiBaseUrl } from '@/lib/api-url'

async function getDemoSites(): Promise<DemoSite[]> {
  try {
    const res = await fetch(buildApiUrl('/demos', getServerApiBaseUrl()), {
      next: { revalidate: 3600 },
    })
    if (!res.ok) return []
    return res.json() as Promise<DemoSite[]>
  } catch {
    return []
  }
}

export default async function PublicDemosPage() {
  const sites = await getDemoSites()
  return <DemoSitesContent sites={sites} />
}
