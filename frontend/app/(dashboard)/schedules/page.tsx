'use client'

import { useEffect, useState } from 'react'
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
  updateSchedule,
  type Schedule,
} from '@/lib/api/schedules'

export default function SchedulesPage() {
  const { data: session } = useSession()
  const [schedules, setSchedules] = useState<Schedule[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [deletingScheduleId, setDeletingScheduleId] = useState<number | null>(null)
  const [deletePending, setDeletePending] = useState(false)
  const [createOpen, setCreateOpen] = useState(false)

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

  async function handleToggle(s: Schedule) {
    try {
      const updated = await updateSchedule(s.id, { enabled: !s.enabled }, token)
      setSchedules((prev) => prev.map((x) => (x.id === s.id ? updated : x)))
    } catch {
      setError('Failed to update schedule.')
    }
  }

  async function handleConfirmDelete() {
    if (deletingScheduleId == null) return
    setDeletePending(true)
    try {
      await deleteSchedule(deletingScheduleId, token)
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
          onToggle={handleToggle}
          onRequestDelete={(s) => setDeletingScheduleId(s.id)}
        />
      )}

      <ScheduleCreateDialog
        open={createOpen}
        token={token}
        onClose={() => setCreateOpen(false)}
        onCreated={(created) => setSchedules((prev) => [created, ...prev])}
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
