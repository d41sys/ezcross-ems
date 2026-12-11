'use client'

import { useState } from 'react'
import { Calendar } from '@/components/ui/solar-icons'
import {
  Alert,
  Button,
  Collapse,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  FieldLabel,
  Input,
  ToggleGroup,
  ToggleGroupItem,
} from '@/components/ui'
import { createSchedule, type Schedule } from '@/lib/api/schedules'
import { formatCron, formatInterval } from './cron-utils'
import {
  TEMPLATE_PRESETS,
  TemplateJsonEditor,
  checkTemplate,
  stringifyTemplate,
} from './template-json-editor'

const DEFAULT_TEMPLATE_JSON = stringifyTemplate(TEMPLATE_PRESETS[0].config)

export interface ScheduleCreateDialogProps {
  open: boolean
  token: string
  onClose: () => void
  onCreated: (schedule: Schedule) => void
}

export function ScheduleCreateDialog({ open, token, onClose, onCreated }: ScheduleCreateDialogProps) {
  const [newName, setNewName] = useState('')
  const [newInterval, setNewInterval] = useState('86400')
  const [newCron, setNewCron] = useState('')
  const [templateJson, setTemplateJson] = useState(DEFAULT_TEMPLATE_JSON)
  const [scheduleMode, setScheduleMode] = useState<'interval' | 'cron'>('interval')
  const [formError, setFormError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)

  function resetForm() {
    setNewName('')
    setNewInterval('86400')
    setNewCron('')
    setTemplateJson(DEFAULT_TEMPLATE_JSON)
    setScheduleMode('interval')
    setFormError(null)
  }

  function handleOpenChange(isOpen: boolean) {
    if (!isOpen) {
      resetForm()
      onClose()
    }
  }

  async function handleCreate() {
    setFormError(null)
    if (!newName.trim()) {
      setFormError('Name is required.')
      return
    }

    const intervalSec = scheduleMode === 'interval' ? Number(newInterval) : null
    const cron = scheduleMode === 'cron' ? newCron.trim() : null

    if (scheduleMode === 'interval' && (!intervalSec || intervalSec < 60)) {
      setFormError('Interval must be at least 60 seconds.')
      return
    }

    if (scheduleMode === 'cron' && !cron) {
      setFormError('Cron expression is required.')
      return
    }

    const template = checkTemplate(templateJson)
    if (!template.ok) {
      setFormError('Fix the template JSON before creating the schedule.')
      return
    }
    const parsedTemplate = template.value

    setSubmitting(true)
    try {
      const created = await createSchedule(
        {
          name: newName.trim(),
          templateConfig: parsedTemplate,
          intervalSeconds: intervalSec,
          cronExpression: cron,
        },
        token,
      )
      onCreated(created)
      resetForm()
      onClose()
    } catch (err) {
      setFormError(
        err instanceof Error ? err.message : 'Failed to create schedule. Check your input.',
      )
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent
        size="lg"
        className="gap-0 overflow-hidden rounded-xl border-(--border-default) p-0 shadow-none"
      >
        <div className="flex shrink-0 items-start gap-3 border-b border-(--border-subtle) px-5 py-4 pr-12">
          <span
            aria-hidden="true"
            className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-[8px] border border-(--border-subtle) bg-(--surface-subtle) text-(--accent-text)"
          >
            <Calendar className="size-4" />
          </span>
          <DialogHeader className="gap-0.5 pr-0">
            <DialogTitle className="text-base leading-tight">Create a schedule</DialogTitle>
            <DialogDescription className="text-xs leading-normal text-(--text-muted)">
              Define a recurring experiment run dispatched by the Celery beat worker.
            </DialogDescription>
          </DialogHeader>
        </div>

        <DialogBody className="m-0 flex flex-col gap-3.5 px-5 py-4">
          {formError && <Alert variant="danger" size="compact" description={formError} />}

          {/* Schedule Name */}
          <Input
            id="schedule-name"
            label="Name"
            placeholder="Daily forecast"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            className="h-8 rounded-[7px] text-xs"
          />

          {/* Schedule type: option switch + the matching timing field */}
          <div className="flex flex-col gap-1.5">
            <FieldLabel id="schedule-type-label" className="text-xs font-medium text-(--text-soft)">Schedule type</FieldLabel>
            <div className="flex flex-col gap-3 rounded-[10px] border border-(--border-subtle) bg-(--surface-bg) p-3.5">
              <ToggleGroup
                type="single"
                size="sm"
                equalWidth
                value={scheduleMode}
                onValueChange={(v) => v && setScheduleMode(v as 'interval' | 'cron')}
                aria-label="Schedule type"
                className="h-8 w-full"
              >
                <ToggleGroupItem value="interval" className="text-xs">
                  Interval
                </ToggleGroupItem>
                <ToggleGroupItem value="cron" className="text-xs">
                  Cron
                </ToggleGroupItem>
              </ToggleGroup>

              <div>
                <Collapse open={scheduleMode === 'interval'} innerClassName="-m-1 p-1">
                  <Input
                    id="schedule-interval"
                    type="number"
                    stepper
                    min={60}
                    step={60}
                    label="Interval"
                    unit="s"
                    value={newInterval}
                    onChange={(e) => setNewInterval(e.target.value)}
                    placeholder="86400"
                    hint={`${formatInterval(Number(newInterval) || null)} · minimum 60 s, 86400 for daily`}
                  />
                </Collapse>
                <Collapse open={scheduleMode === 'cron'} innerClassName="-m-1 p-1">
                  <Input
                    id="schedule-cron"
                    label="Cron expression"
                    value={newCron}
                    onChange={(e) => setNewCron(e.target.value)}
                    placeholder="0 6 * * *"
                    className="h-8 rounded-[7px] font-mono text-xs"
                    hint={
                      formatCron(newCron) ??
                      '5-field cron: minute hour day month weekday (e.g. 0 6 * * 1-5)'
                    }
                  />
                </Collapse>
              </div>
            </div>
          </div>

          <TemplateJsonEditor
            id="schedule-template-json"
            value={templateJson}
            onChange={setTemplateJson}
            hint="Payload passed to the experiment runner when the schedule fires."
          />
        </DialogBody>

        <DialogFooter className="flex-row items-center justify-end gap-2 border-t border-(--border-subtle) bg-(--surface-subtle)/40 px-5 py-3">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => handleOpenChange(false)}
            disabled={submitting}
            className="h-8 rounded-[7px] px-3 text-xs"
          >
            Cancel
          </Button>
          <Button
            type="button"
            size="sm"
            loading={submitting}
            onClick={() => void handleCreate()}
            className="h-8 rounded-[7px] px-3.5 text-xs"
          >
            Create schedule
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
