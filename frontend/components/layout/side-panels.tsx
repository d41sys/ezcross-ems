'use client'

import dynamic from 'next/dynamic'
import { usePathname, useSearchParams } from 'next/navigation'
import { Link, Sheet, SheetContent, SheetTitle, Spinner, type LinkProps } from '@/components/ui'
import { isDocTab } from '@/components/docs/content'

export type PanelId = 'data' | 'docs'

const loading = () => (
  <div className="flex h-40 items-center justify-center">
    <Spinner />
  </div>
)
// Loaded on first open, so no page pays for the panels' code.
const DatasetsPanel = dynamic(() => import('@/components/datasets/datasets-panel').then((m) => m.DatasetsPanel), { loading })
const DocumentPage = dynamic(() => import('@/components/docs/document-page').then((m) => m.DocumentPage), { loading })

function panelUrl(panel: PanelId | null) {
  const url = new URL(window.location.href)
  if (panel) url.searchParams.set('panel', panel)
  else for (const key of ['panel', 'tab']) url.searchParams.delete(key)
  return url
}

/** Open a side panel over the current page. The panel is part of the URL (`?panel=`), so links can open it too. */
export function openPanel(panel: PanelId) {
  // The History API, not the router: the page under the panel stays as it is, with no server round trip.
  window.history.pushState({ sidePanel: true }, '', panelUrl(panel))
}

function closePanel() {
  // A panel opened here added a history entry: step back over it, so Back does not reopen the panel.
  if (window.history.state?.sidePanel) window.history.back()
  else window.history.replaceState(null, '', panelUrl(null))
}

/** A panel link whose href keeps the current query, including for modifier and middle clicks. */
export function PanelLink({ panel, onClick, ...props }: Omit<LinkProps, 'href'> & { panel: PanelId }) {
  const pathname = usePathname() ?? ''
  const searchParams = useSearchParams()
  const params = new URLSearchParams(searchParams?.toString())
  params.set('panel', panel)

  return (
    <Link
      {...props}
      href={`${pathname}?${params}`}
      onClick={(event) => {
        onClick?.(event)
        if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
        event.preventDefault()
        openPanel(panel)
      }}
    />
  )
}

const PANELS: Array<{ id: PanelId; title: string; width: string }> = [
  { id: 'data', title: 'Datasets', width: 'sm:max-w-3xl' },
  { id: 'docs', title: 'Docs', width: 'sm:max-w-4xl' },
]

/** The Data and Docs panels: they slide over whichever page is open instead of replacing it. */
export function SidePanels() {
  const searchParams = useSearchParams()
  const open = searchParams?.get('panel')
  const tab = searchParams?.get('tab')

  return PANELS.map(({ id, title, width }) => (
    <Sheet key={id} open={open === id} onOpenChange={(next) => !next && closePanel()}>
      <SheetContent overlayClassName="bg-black/25" className={`w-full overflow-y-auto overscroll-contain p-0 ${width}`}>
        <SheetTitle className="sr-only">{title}</SheetTitle>
        {/* Top padding clears the close button. */}
        <div className="px-6 pt-12 pb-6">
          {id === 'data' ? <DatasetsPanel /> : <DocumentPage initialTab={isDocTab(tab) ? tab : undefined} />}
        </div>
      </SheetContent>
    </Sheet>
  ))
}
