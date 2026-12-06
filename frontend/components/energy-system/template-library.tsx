'use client'

import { useState } from 'react'
import { BookTemplate, Building2, LayoutGrid, Plus, Trash2, X } from '@/components/ui/solar-icons'
import { Button, EmptyState, Text, Separator, Tabs, TabsList, TabsTrigger, TabsContent, Stack, SlidingHighlight } from '@/components/ui'
import type { SpatialTemplate } from '@/types/environment-metadata'

interface TemplateLibraryProps {
  templates: SpatialTemplate[]
  onApplyTemplate: (template: SpatialTemplate) => void
  onDeleteTemplate: (templateId: string) => void
  onClose: () => void
}

function TemplateCard({
  template,
  onApply,
  onDelete,
}: {
  template: SpatialTemplate
  onApply: () => void
  onDelete: () => void
}) {
  return (
    <div data-template-card="" className="group flex flex-col gap-2 rounded-[9px] border border-(--border-subtle) p-3 transition-colors hover:border-(--border-default)">
      <Stack direction="row" gap={3} align="center" justify="between">
        <div className="flex min-w-0 flex-1 items-center gap-2">
          {template.category === 'building' ? (
            <Building2 size={13} className="shrink-0 text-(--text-soft)" />
          ) : (
            <LayoutGrid size={13} className="shrink-0 text-(--text-soft)" />
          )}
          <Text size="sm" weight="semibold" truncate>
            {template.name}
          </Text>
        </div>
        <Button
          variant="ghost"
          size="icon"
          onClick={onDelete}
          className="pointer-events-none h-5 w-5 shrink-0 rounded-[5px] text-(--text-soft) opacity-0 transition-opacity duration-150 group-focus-within:pointer-events-auto group-focus-within:opacity-100 group-hover:pointer-events-auto group-hover:opacity-100 hover:text-(--danger-foreground) motion-reduce:transition-none [@media(hover:none)]:pointer-events-auto [@media(hover:none)]:opacity-100"
          aria-label="Delete template"
        >
          <Trash2 size={11} />
        </Button>
      </Stack>
      <div className="flex items-center gap-3">
        <Text size="sm" tone="soft" className="text-numeric">
          {template.buildings.length} building{template.buildings.length !== 1 ? 's' : ''}
        </Text>
        {template.connections.length > 0 && (
          <Text size="sm" tone="soft" className="text-numeric">
            {template.connections.length} connection{template.connections.length !== 1 ? 's' : ''}
          </Text>
        )}
      </div>
      <Button
        variant="outline"
        size="sm"
        onClick={onApply}
        className="w-full justify-center rounded-[7px]"
      >
        <Plus size={12} />
        <Text size="sm">Use template</Text>
      </Button>
    </div>
  )
}

export function TemplateLibrary({
  templates,
  onApplyTemplate,
  onDeleteTemplate,
  onClose,
}: TemplateLibraryProps) {
  const [category, setCategory] = useState<'building' | 'layout'>('building')

  const filtered = templates.filter((t) => t.category === category)

  return (
    <div className="flex h-full w-full max-w-[16.25rem] flex-col gap-0 border-l border-(--border-subtle) bg-(--surface-bg)">
      <Stack direction="row" gap={3} align="center" justify="between" className="px-4 py-3">
        <div className="flex items-center gap-2">
          <BookTemplate size={14} className="text-(--text-soft)" />
          <Text size="sm" weight="semibold">
            Templates
          </Text>
        </div>
        <Button
          variant="ghost"
          size="icon"
          onClick={onClose}
          className="h-6 w-6 rounded-full text-(--text-soft)"
          aria-label="Close template library"
        >
          <X size={14} />
        </Button>
      </Stack>

      <Separator />

      <Tabs
        value={category}
        onValueChange={(v) => setCategory(v as 'building' | 'layout')}
        className="flex flex-1 flex-col overflow-hidden"
      >
        <TabsList className="mx-3 mt-3">
          <TabsTrigger value="building">
            Buildings
          </TabsTrigger>
          <TabsTrigger value="layout">
            Layouts
          </TabsTrigger>
        </TabsList>

        <TabsContent value={category} className="flex-1 overflow-y-auto p-3">
          {filtered.length === 0 ? (
            <EmptyState
              size="compact"
              icon={<BookTemplate className="size-4" aria-hidden />}
              title={`No ${category} templates yet`}
              description="Select buildings and save as template."
            />
          ) : (
            <div className="relative isolate flex flex-col gap-2">
              <SlidingHighlight items="[data-template-card]" className="rounded-[9px] bg-(--surface-subtle)" />
              {filtered.map((template) => (
                <TemplateCard
                  key={template.id}
                  template={template}
                  onApply={() => onApplyTemplate(template)}
                  onDelete={() => onDeleteTemplate(template.id)}
                />
              ))}
            </div>
          )}
        </TabsContent>
      </Tabs>
    </div>
  )
}
