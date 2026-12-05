'use client'

import { useState } from 'react'
import { AlertCircle, CheckCircle2, Clock, ListChecks } from '@/components/ui/solar-icons'
import {
  Alert,
  Badge,
  Card,
  CardContent,
  CardStat,
  EmptyState,
  Link,
  Separator,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
  Toolbar,
  ToolbarActiveFilters,
  ToolbarFacetFilter,
  ToolbarFilters,
  ToolbarSearch,
} from '@/components/ui'
import {
  AI_ALGORITHMS,
  COMPLIANCE_ARTICLES,
  COMPLIANCE_STATUS_ORDER,
  DOCUMENTATION_LINKS,
  SYSTEM_CLASSIFICATION,
  type ComplianceStatus,
} from './content'
import { DocSection } from './document-sections'

const STATUS_CONFIG: Record<ComplianceStatus, { label: string; variant: 'success' | 'warning' | 'neutral'; icon: typeof CheckCircle2 }> = {
  completed: { label: 'Completed', variant: 'success', icon: CheckCircle2 },
  'in-progress': { label: 'In Progress', variant: 'warning', icon: Clock },
  planned: { label: 'Planned', variant: 'neutral', icon: AlertCircle },
}

const inProgress = COMPLIANCE_ARTICLES.filter((item) => item.status === 'in-progress')

const SUMMARY = [
  {
    label: 'Articles met',
    value: COMPLIANCE_ARTICLES.filter((item) => item.status === 'completed').length,
    unit: `/ ${COMPLIANCE_ARTICLES.length}`,
    note: 'Articles 9–15',
  },
  { label: 'In progress', value: inProgress.length, note: inProgress.map((item) => item.article).join(', ') || 'None' },
  { label: 'AI systems', value: AI_ALGORITHMS.length, note: 'All with manual override' },
  { label: 'Documents', value: DOCUMENTATION_LINKS.length, note: 'Technical file & checklist' },
]

/** Compliance tab: EU AI Act reference (static content, no API), anchored sections listed in the contents rail. */
export function DocumentCompliance() {
  const [search, setSearch] = useState('')
  const [statuses, setStatuses] = useState<string[]>([])
  const needle = search.trim().toLowerCase()
  const visible = COMPLIANCE_ARTICLES.filter(
    (item) =>
      (statuses.length === 0 || statuses.includes(item.status)) &&
      (!needle || `${item.article} ${item.title}`.toLowerCase().includes(needle)),
  )
  const statusOptions = COMPLIANCE_STATUS_ORDER.map((status) => ({
    value: status,
    label: STATUS_CONFIG[status].label,
    count: COMPLIANCE_ARTICLES.filter((item) => item.status === status).length,
  })).filter((option) => option.count > 0)
  const reset = () => {
    setSearch('')
    setStatuses([])
  }

  return (
    <>
      <Alert
        variant="info"
        title="Explainable by design"
        description="All optimisation algorithms include explainability features (SHAP, counterfactuals, rule extraction), human oversight mechanisms (manual override buttons), and comprehensive audit logging to meet transparency and accountability requirements."
      />

      <DocSection
        id="compliance-classification"
        title="System classification"
        intro="DigiRES optimisation algorithms influence energy grid operations and building energy management, qualifying as high-risk AI under EU AI Act Article 6 and Annex III (Regulation (EU) 2024/1689)."
      >
        <Card>
          <CardContent className="pt-5">
            <dl className="flex flex-col gap-3">
              <div className="flex items-center justify-between gap-4">
                <Text as="dt" size="sm" tone="soft">Risk level</Text>
                <Text as="dd">
                  <Badge variant="warning" size="sm" dot>High-risk AI system</Badge>
                </Text>
              </div>
              {SYSTEM_CLASSIFICATION.map((row) => (
                <div key={row.label} className="flex flex-col gap-3">
                  <Separator />
                  <div className="flex items-baseline justify-between gap-4">
                    <Text as="dt" size="sm" tone="soft" className="shrink-0">{row.label}</Text>
                    <Text as="dd" size="sm" weight="medium" leading="snug" className="min-w-0 text-right">
                      {row.value}
                    </Text>
                  </div>
                </div>
              ))}
            </dl>
          </CardContent>
        </Card>
        <Card className="grid grid-cols-2 gap-px overflow-hidden bg-(--border-subtle) lg:grid-cols-4">
          {SUMMARY.map((item) => (
            <CardStat
              key={item.label}
              className="bg-(--surface-bg) p-5"
              label={item.label}
              value={item.value}
              unit={item.unit}
              sublabel={<span className="truncate">{item.note}</span>}
            />
          ))}
        </Card>
      </DocSection>

      <Separator />

      <DocSection
        id="compliance-requirements"
        title="Article requirements"
        intro="Conformity status per EU AI Act article. All core requirements are implemented; post-market monitoring (Article 72) is in progress."
      >
        <div className="flex flex-col gap-2">
          <Toolbar aria-label="Requirement filters">
            <ToolbarSearch
              aria-label="Search requirements"
              placeholder="Search articles"
              value={search}
              onValueChange={setSearch}
            />
            <ToolbarFilters>
              <ToolbarFacetFilter
                title="Status"
                options={statusOptions}
                selected={statuses}
                onSelectedChange={setStatuses}
              />
            </ToolbarFilters>
          </Toolbar>
          <ToolbarActiveFilters
            filters={[
              ...(needle ? [{ key: 'search', label: `“${search.trim()}”`, onRemove: () => setSearch('') }] : []),
              ...statuses.map((status) => ({
                key: status,
                label: STATUS_CONFIG[status as ComplianceStatus].label,
                onRemove: () => setStatuses((prev) => prev.filter((s) => s !== status)),
              })),
            ]}
            onClearAll={reset}
          />
        </div>
        {visible.length === 0 ? (
          <EmptyState
            variant="dashed"
            size="compact"
            icon={<ListChecks />}
            title="No matching requirements"
            description="Change the search or status filter to see more articles."
            onReset={reset}
          />
        ) : (
          <Table framed>
            <TableHeader>
              <TableRow>
                <TableHead className="w-32">Article</TableHead>
                <TableHead>Requirement</TableHead>
                <TableHead className="text-right">Status</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {visible.map((item) => {
                const config = STATUS_CONFIG[item.status]
                return (
                  <TableRow key={item.article}>
                    <TableCell>
                      <Text as="span" variant="inherit" mono tone="muted">{item.article}</Text>
                    </TableCell>
                    <TableCell>
                      <Text as="span" variant="inherit" weight="medium">{item.title}</Text>
                    </TableCell>
                    <TableCell className="text-right">
                      <Badge variant={config.variant} size="sm" icon={config.icon}>
                        {config.label}
                      </Badge>
                    </TableCell>
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>
        )}
      </DocSection>

      <Separator />

      <DocSection
        id="compliance-documentation"
        title="Documentation & reports"
        intro="The technical file behind the classification. Per-simulation reports with SHAP explanations, extracted rules and override history are available from each experiment's results page."
      >
        <Card>
          <CardContent className="flex flex-col gap-3 pt-5">
            {DOCUMENTATION_LINKS.map((doc, index) => (
              <div key={doc.href} className="flex flex-col gap-3">
                {index > 0 && <Separator />}
                <div className="flex items-start justify-between gap-4">
                  <div className="flex min-w-0 flex-col gap-1">
                    <Link href={doc.href} external size="sm" className="self-start font-medium">
                      {doc.title}
                    </Link>
                    <Text size="sm" tone="soft" leading="relaxed">{doc.description}</Text>
                  </div>
                  <Text size="xs" tone="muted" mono className="shrink-0 whitespace-nowrap">{doc.article}</Text>
                </div>
              </div>
            ))}
          </CardContent>
        </Card>
      </DocSection>

      <Separator />

      <DocSection
        id="compliance-algorithms"
        title="AI algorithms"
        intro="Every optimisation algorithm subject to EU AI Act requirements, with its explainability method and human-oversight path."
      >
        <Table framed>
          <TableHeader>
            <TableRow>
              <TableHead>Algorithm</TableHead>
              <TableHead>Explainability</TableHead>
              <TableHead>Human oversight</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {AI_ALGORITHMS.map((algo) => (
              <TableRow key={algo.name}>
                <TableCell>
                  <div className="flex flex-col gap-0.5">
                    <Text as="span" variant="inherit" weight="medium">{algo.name}</Text>
                    <Text variant="caption">{algo.type}</Text>
                  </div>
                </TableCell>
                <TableCell wrap>
                  <Text as="span" variant="inherit" tone="soft">{algo.explainability}</Text>
                </TableCell>
                <TableCell wrap>
                  <Text as="span" variant="inherit" tone="soft">{algo.humanOversight}</Text>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </DocSection>
    </>
  )
}
