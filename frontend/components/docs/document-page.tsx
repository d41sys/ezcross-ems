'use client'

import { useState } from 'react'
import { flushSync } from 'react-dom'
import {
  Button,
  Link,
  PageHeader,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from '@/components/ui'
import { TOC_GROUPS, type DocTab } from './content'
import { DocumentCompliance } from './document-compliance'
import { DocumentContentsRail } from './document-contents-rail'
import { DocumentExamples, DocumentGuidance, DocumentReferences } from './document-sections'

/** First rail section of a tab, or `null` for tabs without anchored sections. */
function firstSection(tab: DocTab) {
  return TOC_GROUPS.find((group) => group.tab === tab)?.sections[0].id ?? null
}

export function DocumentPage({ initialTab = 'guidance' }: { initialTab?: DocTab }) {
  const [tab, setTab] = useState<DocTab>(initialTab)
  const [activeSection, setActiveSection] = useState(() => firstSection(initialTab))

  // Rail sections live inside a tab; switch to it first so the target is mounted.
  function goTo(target: DocTab, id: string) {
    if (tab !== target) flushSync(() => setTab(target))
    setActiveSection(id)
    const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    document.getElementById(id)?.scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth', block: 'start' })
  }

  return (
    // Same header grammar and header→content gap (24px) as every other dashboard page.
    <div className="flex w-full flex-col gap-6">
      <PageHeader
        title="Docs"
        description="Design-system guidance, page composition rules and the EU AI Act compliance reference in one place."
        actions={
          <Button asChild variant="outline" size="sm">
            <Link href="/demos" animation="arrow" variant="subtle">
              View demo sites
            </Link>
          </Button>
        }
      />

      <div className="grid w-full gap-8 lg:grid-cols-[15rem_minmax(0,1fr)]">
        <DocumentContentsRail activeId={activeSection} onNavigate={goTo} />

        <Tabs
          value={tab}
          onValueChange={(value) => {
            setTab(value as DocTab)
            setActiveSection(firstSection(value as DocTab))
          }}
          className="flex min-w-0 flex-col gap-6"
        >
          <TabsList>
            <TabsTrigger value="guidance">Guidance</TabsTrigger>
            <TabsTrigger value="examples">Examples</TabsTrigger>
            <TabsTrigger value="references">References</TabsTrigger>
            <TabsTrigger value="compliance">Compliance</TabsTrigger>
          </TabsList>

          <TabsContent value="guidance" className="flex flex-col gap-8">
            <DocumentGuidance />
          </TabsContent>
          <TabsContent value="examples" className="flex flex-col gap-4">
            <DocumentExamples />
          </TabsContent>
          <TabsContent value="references" className="flex flex-col gap-4">
            <DocumentReferences />
          </TabsContent>
          <TabsContent value="compliance" className="flex flex-col gap-8">
            <DocumentCompliance />
          </TabsContent>
        </Tabs>
      </div>
    </div>
  )
}
