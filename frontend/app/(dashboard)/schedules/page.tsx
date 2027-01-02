'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import { useSession } from 'next-auth/react'
import { CalendarClock, Plus } from '@/components/ui/solar-icons'
import { DashboardPageShell } from '@/components/layout'
import { SchedulesClient } from '@/components/schedules/schedules-client'
import { ScheduleCreateDialog } from '@/components/schedules/schedule-create-dialog'
import {
  Alert,
  Button,
  ConfirmDialog,
  EmptyState,
  PageHeader,
  Skeleton,
} from '@/components/ui'
import {
  deleteSchedule,
  getSchedules,
  isUnderWay,
  runScheduleNow,
  updateSchedule,
  type Schedule,
} from '@/lib/api/schedules'

const ASK_AGAIN_MS = 5000

export default function SchedulesPage() {
  const { data: session } = useSession()
  const [schedules, setSchedules] = useState<Schedule[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [deletingScheduleId, setDeletingScheduleId] = useState<number | null>(null)
  const [deletePending, setDeletePending] = useState(false)
  const [createOpen, setCreateOpen] = useState(false)
  const [startingId, setStartingId] = useState<number | null>(null)
  // A list that was asked for before a change can have the schedule as it was.
  const changes = useRef(0)

  const token = session?.user?.accessToken ?? ''
  const deletingSchedule =
    deletingScheduleId == null
      ? null
      : schedules.find((s) => s.id === deletingScheduleId) ?? null

  useEffect(() => {
    if (!token) return
    let cancelled = false
    getSchedules(token)
      .then((loadedSchedules) => {
        if (!cancelled) setSchedules(loadedSchedules)
      })
      .catch(() => {
        if (!cancelled) setError('Failed to load schedules.')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [token])

  const readAgain = useCallback(async () => {
    const before = changes.current
    const now = await getSchedules(token)
    if (changes.current === before) setSchedules(now)
  }, [token])

  const following = schedules.some((s) => s.recentRuns.some(isUnderWay))
  useEffect(() => {
    if (!following) return
    // A time that could not be read is made up for by the next one.
    const timer = setInterval(() => void readAgain().catch(() => undefined), ASK_AGAIN_MS)
    return () => clearInterval(timer)
  }, [following, readAgain])

  async function handleRunNow(s: Schedule) {
    setError(null)
    setStartingId(s.id)
    try {
      await runScheduleNow(s.id, token)
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : 'The run could not be started.')
    }
    await readAgain().catch(() => setError('Failed to load schedules.'))
    setStartingId(null)
  }

  async function handleToggle(s: Schedule) {
    setError(null)
    try {
      const updated = await updateSchedule(s.id, { enabled: !s.enabled }, token)
      changes.current += 1
      // The answer comes without the runs.
      setSchedules((prev) =>
        prev.map((x) => (x.id === s.id ? { ...updated, recentRuns: x.recentRuns } : x)),
      )
    } catch {
      setError('Failed to update schedule.')
    }
  }

  async function handleConfirmDelete() {
    if (deletingScheduleId == null) return
    setDeletePending(true)
    try {
      await deleteSchedule(deletingScheduleId, token)
      changes.current += 1
      setSchedules((prev) => prev.filter((s) => s.id !== deletingScheduleId))
    } catch {
      setError('Failed to delete schedule.')
    } finally {
      setDeletePending(false)
      setDeletingScheduleId(null)
    }
  }

  return (
    <DashboardPageShell
      header={
        <PageHeader
          title="Schedules"
          description="Recurring experiment runs dispatched automatically by the Celery beat worker."
          actions={
            <Button
              type="button"
              size="sm"
              className="shrink-0"
              onClick={() => setCreateOpen(true)}
            >
              <Plus className="size-4" aria-hidden="true" />
              New schedule
            </Button>
          }
        />
      }
    >
      {error && <Alert variant="danger" description={error} />}

      {loading && (
        <div className="flex flex-col gap-2">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-16 w-full" />
          ))}
        </div>
      )}

      {!loading && schedules.length === 0 && !error && (
        <EmptyState
          icon={<CalendarClock className="size-5" aria-hidden="true" />}
          title="No schedules yet"
          description="Create a recurring schedule to run experiments automatically."
          action={
            <Button
              size="sm"
              variant="outline"
              className="shrink-0"
              onClick={() => setCreateOpen(true)}
            >
              <Plus className="size-4" aria-hidden="true" />
              Create a schedule
            </Button>
          }
        />
      )}

      {!loading && schedules.length > 0 && (
        <SchedulesClient
          schedules={schedules}
          startingId={startingId}
          onRunNow={(s) => void handleRunNow(s)}
          onToggle={handleToggle}
          onRequestDelete={(s) => setDeletingScheduleId(s.id)}
        />
      )}

      <ScheduleCreateDialog
        open={createOpen}
        token={token}
        onClose={() => setCreateOpen(false)}
        onCreated={(created) => {
          changes.current += 1
          setSchedules((prev) => [created, ...prev])
        }}
      />

      <ConfirmDialog
        open={deletingScheduleId !== null}
        onOpenChange={(open) => {
          if (!open) setDeletingScheduleId(null)
        }}
        title="Delete schedule"
        itemKind="Schedule"
        itemName={deletingSchedule?.name ?? 'Selected schedule'}
        description="This removes the recurring automation from the workspace."
        consequence="Future automatic runs for this schedule will stop. Experiments already created by the schedule stay available."
        confirmLoading={deletePending}
        onConfirm={() => void handleConfirmDelete()}
      />
    </DashboardPageShell>
  )
}
