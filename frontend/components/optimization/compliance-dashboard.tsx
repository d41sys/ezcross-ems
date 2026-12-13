'use client'

import { useState, useEffect, useCallback, startTransition } from 'react'
import {
  Download,
  ShieldCheck,
  FileText,
} from '@/components/ui/solar-icons'
import {
  Accordion,
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  EmptyState,
  Progress,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
} from '@/components/ui'
import {
  getComplianceReport,
  getComplianceChecklist,
} from '@/lib/api/compliance'
import type {
  ComplianceReport,
  ShapFeature,
  ExtractedRule,
  OverrideRecord,
} from '@/lib/api/compliance'

interface ComplianceChecklist {
  checks: Array<{
    requirement: string
    status: string
    details: string
  }>
}

interface ComplianceDashboardProps {
  simulationId: number
}

const HTML_ESCAPE_MAP: Record<string, string> = {
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
}

export function escapeHtml(value: unknown): string {
  if (value == null) return ''
  return String(value).replace(/[&<>"']/g, (char) => HTML_ESCAPE_MAP[char] ?? char)
}

export function buildCompliancePrintHtml(
  report: ComplianceReport,
  simulationId: number | string,
): string {
  const sections: string[] = []
  sections.push(`<h1>EU AI Act compliance report — simulation ${escapeHtml(simulationId)}</h1>`)
  sections.push(
    `<p><strong>Algorithm:</strong> ${escapeHtml(report.algorithm_summary?.algorithm_used || 'N/A')}</p>`,
  )
  sections.push(
    `<p><strong>Status:</strong> ${escapeHtml(report.algorithm_summary?.status || 'N/A')}</p>`,
  )

  if (report.extracted_rules?.rules?.length) {
    sections.push('<h2>Extracted decision rules</h2><ul>')
    for (const rule of report.extracted_rules.rules) {
      const confidencePct = Number.isFinite(rule.confidence)
        ? (rule.confidence * 100).toFixed(0)
        : '0'
      sections.push(
        `<li><strong>IF</strong> ${escapeHtml(rule.if)} <strong>THEN</strong> ${escapeHtml(rule.then)} (confidence: ${escapeHtml(confidencePct)}%)</li>`,
      )
    }
    sections.push('</ul>')
  }

  if (report.override_history?.overrides?.length) {
    sections.push('<h2>Override history</h2><ul>')
    for (const o of report.override_history.overrides) {
      sections.push(
        `<li>${escapeHtml(o.timestamp ?? '')}: ${escapeHtml(o.reason ?? 'No reason provided')}</li>`,
      )
    }
    sections.push('</ul>')
  }

  return `<!DOCTYPE html><html><head><meta charset="utf-8"><title>Compliance report</title>
      <style>body{font-family:sans-serif;max-width:800px;margin:0 auto;padding:20px}
      h1{border-bottom:2px solid currentColor;padding-bottom:8px}ul{line-height:1.8}</style></head>
      <body>${sections.join('')}</body></html>`
}

export function ComplianceDashboard({ simulationId }: ComplianceDashboardProps) {
  const [report, setReport] = useState<ComplianceReport | null>(null)
  const [checklist, setChecklist] = useState<ComplianceChecklist | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const loadReport = useCallback(async () => {
    setIsLoading(true)
    setError(null)

    try {
      const [reportData, checklistData] = await Promise.all([
        getComplianceReport(simulationId),
        getComplianceChecklist(simulationId),
      ])

      startTransition(() => {
        setReport(reportData)
        setChecklist(checklistData)
        setIsLoading(false)
      })
    } catch (err) {
      startTransition(() => {
        setError(err instanceof Error ? err.message : 'Failed to load compliance report')
        setIsLoading(false)
      })
    }
  }, [simulationId])

  useEffect(() => {
    loadReport()
  }, [simulationId, loadReport])


  const getComplianceStatus = () => {
    if (!checklist) return null

    const completedCount = checklist.checks.filter(
      (c: { requirement: string; status: string; details: string }) => c.status === 'completed'
    ).length
    const totalCount = checklist.checks.length
    const percentage = Math.round((completedCount / totalCount) * 100)

    return { completedCount, totalCount, percentage }
  }

  const handleExportJson = useCallback(() => {
    if (!report) return
    const blob = new Blob([JSON.stringify(report, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `compliance-report-sim-${simulationId}.json`
    link.click()
    URL.revokeObjectURL(url)
  }, [report, simulationId])

  const handleDownloadPdf = useCallback(() => {
    if (!report) return
    const html = buildCompliancePrintHtml(report, simulationId)

    const printWindow = window.open('', '_blank')
    if (printWindow) {
      printWindow.opener = null
      printWindow.document.write(html)
      printWindow.document.close()
      printWindow.print()
    }
  }, [report, simulationId])

  const complianceStatus = getComplianceStatus()

  if (isLoading || error) {
    return (
      <Card
        loading={isLoading}
        loadingLabel="Loading compliance report…"
        error={error}
        onRetry={loadReport}
      />
    )
  }

  return (
    <div className="space-y-6">
        {/* ── Compliance Summary ── */}
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <ShieldCheck className="h-5 w-5 text-(--success-solid)" aria-hidden="true" />
              EU AI Act compliance report
            </CardTitle>
          </CardHeader>
          <CardContent>
            {complianceStatus && (
              <div className="mb-6">
                <div className="flex items-center justify-between mb-2">
                  <Text as="span" variant="eyebrow">Overall compliance</Text>
                  <Text as="span" size="xl" weight="bold" mono tone="success">
                    {complianceStatus.percentage}%
                  </Text>
                </div>
                <Progress
                  value={complianceStatus.percentage}
                  variant="success"
                  aria-label={`Compliance progress: ${complianceStatus.percentage}%`}
                />
                <Text size="sm" tone="soft" className="mt-2">
                  <Text as="span" mono className="text-numeric">{complianceStatus.completedCount}</Text> of{' '}
                  <Text as="span" mono className="text-numeric">{complianceStatus.totalCount}</Text> requirements met
                </Text>
              </div>
            )}

            <dl className="grid grid-cols-2 gap-4">
              <div className="flex flex-col gap-1">
                <Text as="dt" variant="eyebrow">Report ID</Text>
                <Text as="dd" size="sm" mono>{report?.report_id}</Text>
              </div>
              <div className="flex flex-col gap-1">
                <Text as="dt" variant="eyebrow">Generated</Text>
                <Text as="dd" size="sm" mono>
                  {report?.generated_at ? new Date(report.generated_at).toLocaleString() : '—'}
                </Text>
              </div>
              <div className="flex flex-col gap-1">
                <Text as="dt" variant="eyebrow">Algorithm</Text>
                <Text as="dd">
                  <Badge variant="neutral" size="sm">
                    {report?.algorithm_summary?.algorithm_used || 'Unknown'}
                  </Badge>
                </Text>
              </div>
              <div className="flex flex-col gap-1">
                <Text as="dt" variant="eyebrow">Status</Text>
                <Text as="dd">
                  <Badge status={report?.algorithm_summary?.status || 'draft'} size="sm" />
                </Text>
              </div>
            </dl>

            <div className="mt-5 flex gap-2">
              <Button variant="outline" size="sm" onClick={handleDownloadPdf}>
                <Download aria-hidden="true" data-icon="inline-start" />
                Download PDF report
              </Button>
              <Button variant="outline" size="sm" onClick={handleExportJson}>
                <FileText aria-hidden="true" data-icon="inline-start" />
                Export JSON
              </Button>
            </div>
          </CardContent>
        </Card>

        {/* ── Compliance Checklist ── */}
        {checklist && (
          <Card>
            <CardHeader>
              <CardTitle>EU AI Act requirements</CardTitle>
            </CardHeader>
            <CardContent>
              <Table aria-label="EU AI Act compliance requirements checklist">
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-28">Status</TableHead>
                    <TableHead>Requirement</TableHead>
                    <TableHead>Details</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {checklist.checks.map(
                    (check: { requirement: string; status: string; details: string }, idx: number) => (
                      <TableRow key={idx}>
                        <TableCell><Badge status={check.status} size="sm" /></TableCell>
                        <TableCell>
                          {check.requirement}
                        </TableCell>
                        <TableCell wrap>{check.details}</TableCell>
                      </TableRow>
                    )
                  )}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        )}

        {/* ── Algorithm Summary ── */}
        {report?.algorithm_summary && (
          <Card>
            <CardHeader>
              <CardTitle>Algorithm summary</CardTitle>
            </CardHeader>
            <CardContent>
              <dl className="grid grid-cols-2 gap-x-6 gap-y-4 sm:grid-cols-3">
                {[
                  { label: 'Algorithm', value: report.algorithm_summary.algorithm_used },
                  { label: 'Type', value: report.algorithm_summary.algorithm_type },
                  { label: 'Objective', value: report.algorithm_summary.objective },
                  { label: 'Total cost', value: report.algorithm_summary.total_cost_eur != null ? `€${report.algorithm_summary.total_cost_eur.toFixed(2)}` : '—', mono: true },
                  { label: 'Solve time', value: report.algorithm_summary.solve_time_s != null ? `${report.algorithm_summary.solve_time_s.toFixed(2)}s` : '—', mono: true },
                  { label: 'Violations', value: report.algorithm_summary.violations || 0, mono: true },
                ].map((item) => (
                  <div key={item.label} className="flex flex-col gap-1">
                    <Text as="dt" variant="eyebrow">{item.label}</Text>
                    <Text as="dd" size="sm" weight="medium" mono={item.mono}>{item.value}</Text>
                  </div>
                ))}
              </dl>
            </CardContent>
          </Card>
        )}

        {/* ── SHAP Summary ── */}
        {report?.shap_summary?.available && (
          <Card>
            <CardHeader>
              <CardTitle>Feature importance (SHAP)</CardTitle>
            </CardHeader>
            <CardContent>
              {report.shap_summary.disclaimer && (
                <Text size="sm" tone="soft" className="italic mb-4">
                  {report.shap_summary.disclaimer}
                </Text>
              )}
              {report.shap_summary.top_features && report.shap_summary.top_features.length > 0 ? (
                <div className="space-y-2">
                  {report.shap_summary.top_features.map((feature: ShapFeature, idx: number) => (
                    <div key={idx} className="flex items-center justify-between">
                      <Text size="sm">{feature.name}</Text>
                      <Badge
                        variant={feature.shap_value > 0 ? 'success' : 'neutral'}
                        size="sm"
                      >
                        <Text as="span" mono className="text-numeric">
                          {feature.shap_value > 0 ? '+' : ''}{feature.shap_value.toFixed(4)}
                        </Text>
                      </Badge>
                    </div>
                  ))}
                </div>
              ) : (
                <EmptyState variant="dashed" size="compact" title="No SHAP features available" />
              )}
            </CardContent>
          </Card>
        )}

        {/* ── Extracted Rules ── */}
        {report?.extracted_rules?.available &&
          report.extracted_rules.rules &&
          report.extracted_rules.rules.length > 0 && (
            <Card>
              <CardHeader>
                <CardTitle>Extracted decision rules</CardTitle>
              </CardHeader>
              <CardContent>
                {report.extracted_rules.fidelity_score != null && (
                  <Text size="sm" tone="soft" className="mb-4">
                    Fidelity score{' '}
                    <Text as="span" weight="bold" mono tone="success">
                      {(report.extracted_rules.fidelity_score * 100).toFixed(1)}%
                    </Text>{' '}
                    (rules match policy)
                  </Text>
                )}
                <Accordion
                  variant="separated"
                  items={report.extracted_rules.rules.map((rule: ExtractedRule, idx: number) => ({
                    title: `Rule ${idx + 1}: IF ${rule.if} THEN ${rule.then}`,
                    content: (
                      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
                        <Text as="dt" size="sm" weight="medium">Condition</Text>
                        <Text as="dd" size="sm" tone="soft">{rule.if}</Text>
                        <Text as="dt" size="sm" weight="medium">Action</Text>
                        <Text as="dd" size="sm" tone="soft">{rule.then}</Text>
                        <Text as="dt" size="sm" weight="medium">Confidence</Text>
                        <Text as="dd" size="sm" tone="soft" mono>{(rule.confidence * 100).toFixed(1)}%</Text>
                      </dl>
                    ),
                  }))}
                />
              </CardContent>
            </Card>
          )}

        {/* ── Override History ── */}
        {report?.override_history?.available && (
          <Card>
            <CardHeader>
              <CardTitle>Human override history</CardTitle>
            </CardHeader>
            <CardContent>
              {report.override_history.total_overrides > 0 && report.override_history.overrides ? (
                <Table aria-label="Human override history">
                  <TableHeader>
                    <TableRow>
                      <TableHead>Timestamp</TableHead>
                      <TableHead>User</TableHead>
                      <TableHead>Original decision</TableHead>
                      <TableHead>Override action</TableHead>
                      <TableHead>Reason</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {report.override_history.overrides.map(
                      (override: OverrideRecord, idx: number) => (
                        <TableRow key={idx}>
                          <TableCell className="text-numeric">
                            {override.timestamp
                              ? new Date(override.timestamp).toLocaleString()
                              : '—'}
                          </TableCell>
                          <TableCell>{override.user ?? override.user_id}</TableCell>
                          <TableCell>{override.original_decision}</TableCell>
                          <TableCell>{override.action ?? override.override_action}</TableCell>
                          <TableCell wrap>{override.reason}</TableCell>
                        </TableRow>
                      )
                    )}
                  </TableBody>
                </Table>
              ) : (
                <EmptyState
                  variant="dashed"
                  size="compact"
                  title="No human overrides recorded"
                  description="Planner overrides of AI dispatch decisions appear here for audit."
                />
              )}
            </CardContent>
          </Card>
        )}
      </div>
  )
}
