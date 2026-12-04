'use client'

import { useState } from 'react'
import { FlaskConical, Database, BookOpen, type LucideIcon } from '@/components/ui/solar-icons'
import { useWorkspaceStore } from '@/stores/workspace-store'
import { DatasetsTab } from '@/components/library/datasets-tab'
import { ReferencesTab } from '@/components/library/references-tab'
import { SimulationsTab } from '@/components/library/simulations-tab'
import {
  EmptyState,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Text,
} from '@/components/ui'

type LibraryTab = 'simulations' | 'datasets' | 'references'

interface TabMeta {
  id: LibraryTab
  label: string
  icon: LucideIcon
  description: string
}

const TABS: TabMeta[] = [
  {
    id: 'simulations',
    label: 'Experiments',
    icon: FlaskConical,
    description: 'Completed experiment runs associated with this workspace.',
  },
  {
    id: 'datasets',
    label: 'Datasets',
    icon: Database,
    description: 'CSV, Excel, and JSON files shared across the workspace.',
  },
  {
    id: 'references',
    label: 'References',
    icon: BookOpen,
    description: 'Papers, reports, links, and notes in the shared knowledge base.',
  },
]

function NoWorkspaceBanner() {
  return (
    <EmptyState
      variant="dashed"
      icon={<BookOpen className="size-6" strokeWidth={1.5} />}
      title="No workspace selected"
      description="Select a workspace in the top bar to access experiments, datasets, and references."
    />
  )
}

export interface LibraryClientProps {
  token: string
}

export function LibraryClient({ token }: LibraryClientProps) {
  const { activeWorkspaceId } = useWorkspaceStore()
  const [activeTab, setActiveTab] = useState<LibraryTab>('simulations')

  const activeTabMeta = TABS.find((t) => t.id === activeTab)

  return (
    <div className="flex flex-col gap-6">
      {!activeWorkspaceId ? (
        <NoWorkspaceBanner />
      ) : (
        <Tabs
          value={activeTab}
          onValueChange={(v) => setActiveTab(v as LibraryTab)}
        >
          <TabsList className="w-full" aria-label="Library sections">
            {TABS.map((tab) => (
              <TabsTrigger key={tab.id} value={tab.id} icon={tab.icon}>
                {tab.label}
              </TabsTrigger>
            ))}
          </TabsList>

          {activeTabMeta && (
            <Text size="sm" className="sr-only" role="status">
              {activeTabMeta.description}
            </Text>
          )}

          <TabsContent value="simulations" className="mt-4 pt-0">
            <SimulationsTab token={token} workspaceId={activeWorkspaceId} />
          </TabsContent>

          <TabsContent value="datasets" className="mt-4 pt-0">
            <DatasetsTab token={token} workspaceId={activeWorkspaceId} />
          </TabsContent>

          <TabsContent value="references" className="mt-4 pt-0">
            <ReferencesTab token={token} workspaceId={activeWorkspaceId} />
          </TabsContent>
        </Tabs>
      )}
    </div>
  )
}
