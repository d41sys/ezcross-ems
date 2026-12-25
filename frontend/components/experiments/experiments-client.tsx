'use client'

import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'next/navigation'
import { AlertCircle, CheckCircle2, FlaskConical, Loader2, Plus } from '@/components/ui/solar-icons'
import { DashboardPageShell } from '@/components/layout'
import { ExperimentList } from '@/components/experiments/experiment-list'
import { ExperimentWizard } from '@/components/experiments/experiment-wizard'
import {
  Alert,
  Button,
  PageHeader,
  SkeletonTable,
} from '@/components/ui'
import {
  getExperiments,
  deleteExperiment,
  cloneExperiment,
  type Experiment,
  type ExperimentStatus,
} from '@/lib/api/experiments'
import { getEnvironments, type Environment } from '@/lib/api/environments'
import type { EnvironmentMetadata } from '@/lib/environment-metadata'

function countByStatus(experiments: Experiment[]) {
  const counts: Record<ExperimentStatus, number> = { queued: 0, running: 0, completed: 0, failed: 0, cancelled: 0 }
  for (const e of experiments) {
    counts[e.status]++
  }
  return counts
}

// ─── Client component ─────────────────────────────────────────────────────────

interface ExperimentsClientProps {
  token: string
}

export function ExperimentsClient({ token }: ExperimentsClientProps) {
  const [experiments, setExperiments] = useState<Experiment[]>([])
  const [environments, setEnvironments] = useState<{ id: number; name: string; metadata?: EnvironmentMetadata | null }[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  // Nothing loaded is not the same as nothing there: the counts and "No experiments yet" stay out.
  const [loadFailed, setLoadFailed] = useState(false)
  const searchParams = useSearchParams()
  const [wizardOpen, setWizardOpen] = useState(() => {
    if (typeof window === 'undefined') return false
    // Reopen when returning from the environment editor with a draft in
    // progress (?wizard=reopen), or on first visit with an unsent draft.
    return sessionStorage.getItem('wizard_draft') !== null
      || searchParams.get('wizard') === 'reopen'
  })
  const [editingExperiment, setEditingExperiment] = useState<Experiment | undefined>(undefined)

  useEffect(() => {
    if (!token) return
    let cancelled = false
    Promise.all([getExperiments(token), getEnvironments(token)])
      .then(([exps, envs]: [Experiment[], Environment[]]) => {
        if (cancelled) return
        setExperiments(exps)
        setEnvironments(envs.map(e => ({ id: e.id, name: e.name, metadata: e.metadata })))
      })
      .catch(() => {
        if (cancelled) return
        setError('Failed to load experiments.')
        setLoadFailed(true)
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [token])

  const statusCounts = useMemo(() => countByStatus(experiments), [experiments])
  const forecastingCount = useMemo(
    () => experiments.filter(e => e.service === 'forecasting').length,
    [experiments],
  )
  const optimisationCount = experiments.length - forecastingCount
  const known = !loading && !loadFailed

  function handleEdit(experiment: Experiment) {
    setEditingExperiment(experiment)
    setWizardOpen(true)
  }

  function handleDelete(id: number) {
    // Drop the row only once the API confirmed: a failed delete leaves the experiment in place.
    void deleteExperiment(id, token)
      .then(() => setExperiments(prev => prev.filter(e => e.id !== id)))
      .catch(() => setError('Failed to delete experiment.'))
  }

  function handleDuplicate(id: number) {
    void cloneExperiment(id, token)
      .then(clone => setExperiments(prev => [clone, ...prev]))
      .catch(() => setError('Failed to duplicate experiment.'))
  }

  return (
    <DashboardPageShell
      header={
        <PageHeader
          title="Experiments"
          description="Run and track forecasting & optimisation experiments"
          actions={
            <Button
              type="button"
              onClick={() => setWizardOpen(true)}
              size="sm"
              className="shrink-0"
            >
              <Plus className="size-4" aria-hidden="true" />
              New experiment
            </Button>
          }
          stats={[
            { label: 'Total experiments', value: known ? experiments.length : '–', sublabel: known ? `${forecastingCount} forecasting · ${optimisationCount} optimisation` : 'Forecasting and optimisation', icon: <FlaskConical />, tone: 'blue' },
            { label: 'Completed', value: known ? statusCounts.completed : '–', sublabel: 'Results available', icon: <CheckCircle2 />, tone: 'success' },
            { label: 'In progress', value: known ? statusCounts.running + statusCounts.queued : '–', sublabel: known ? `${statusCounts.running} running · ${statusCounts.queued} queued` : 'Running and queued', icon: <Loader2 />, tone: 'warning' },
            { label: 'Failed', value: known ? statusCounts.failed : '–', sublabel: 'Need a re-run', icon: <AlertCircle />, tone: 'danger' },
          ]}
        />
      }
    >
      {error && <Alert variant="danger" description={error} />}
      {loading ? (
        <div aria-label="Loading experiments">
          <SkeletonTable rows={6} columns={4} />
        </div>
      ) : loadFailed ? null : (
        <ExperimentList
          experiments={experiments}
          onOpen={() => {}}
          onEdit={handleEdit}
          onDelete={handleDelete}
          onDuplicate={handleDuplicate}
        />
      )}

      <ExperimentWizard
        open={wizardOpen}
        onClose={() => { setWizardOpen(false); setEditingExperiment(undefined) }}
        environments={environments}
        token={token}
        editingExperiment={editingExperiment}
      />
    </DashboardPageShell>
  )
}
