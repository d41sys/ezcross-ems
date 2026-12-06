'use client'

import { useState } from 'react'
import { CheckCircle, ShieldCheck } from '@/components/ui/solar-icons'
import {
  Alert,
  AlertDescription,
  AlertTitle,
  Button,
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Text,
  Textarea,
} from '@/components/ui'
import { cn } from '@/lib/utils'

interface AIDecisionOverrideProps {
  algorithmRecommendation: string
  rationale?: string
  simulationId: number
  onOverride: (reason: string, selectedAlgorithm?: string) => Promise<void>
  className?: string
}

/**
 * AIDecisionOverride — EU AI Act Article 14 human-oversight control.
 * Shows the AI recommendation with an override action; overrides require a logged reason.
 */
export function AIDecisionOverride({
  algorithmRecommendation,
  rationale,
  simulationId: _simulationId,
  onOverride,
  className,
}: AIDecisionOverrideProps) {
  const [isOpen, setIsOpen] = useState(false)
  const [reason, setReason] = useState('')
  const [isSubmitting, setIsSubmitting] = useState(false)

  const handleOverride = async () => {
    if (!reason.trim()) return

    setIsSubmitting(true)
    try {
      await onOverride(reason)
      setIsOpen(false)
      setReason('')
    } catch (error) {
      console.error('Override failed:', error)
    } finally {
      setIsSubmitting(false)
    }
  }

  return (
    <>
      <Alert
        variant="warning"
        className={className}
        action={
          <Button variant="outline" size="sm" onClick={() => setIsOpen(true)}>
            Override decision
          </Button>
        }
      >
        <AlertTitle>AI recommended: {algorithmRecommendation}</AlertTitle>
        {rationale && <AlertDescription>{rationale}</AlertDescription>}
      </Alert>

      <Dialog
        open={isOpen}
        onOpenChange={(next) => {
          if (!isSubmitting) {
            setIsOpen(next)
            if (!next) setReason('')
          }
        }}
      >
        <DialogContent
          size="md"
          className="gap-0 overflow-hidden rounded-xl border-(--border-default) p-0 shadow-none"
        >
          <div className="flex shrink-0 items-start gap-3 border-b border-(--border-subtle) px-5 py-4 pr-12">
            <span
              aria-hidden="true"
              className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-[8px] border border-(--border-subtle) bg-(--surface-subtle) text-(--accent-text)"
            >
              <ShieldCheck className="size-4" />
            </span>
            <DialogHeader className="gap-0.5 pr-0">
              <DialogTitle className="text-base leading-tight">Override AI recommendation</DialogTitle>
              <DialogDescription className="text-xs leading-normal text-(--text-muted)">
                EU AI Act Article 14 — Human oversight
              </DialogDescription>
            </DialogHeader>
          </div>

          <DialogBody className="m-0 flex flex-col gap-3.5 px-5 py-4">
            <Alert variant="warning" size="compact">
              <AlertTitle>AI recommendation: {algorithmRecommendation}</AlertTitle>
              {rationale && <AlertDescription>Rationale: {rationale}</AlertDescription>}
            </Alert>
            <Textarea
              id="override-reason"
              label="Reason for override"
              hint="Your override will be logged for compliance and audit purposes per EU AI Act Article 12."
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder="Explain why you are overriding the AI recommendation. This will be recorded in the audit log."
              rows={4}
              required
              className="resize-none rounded-[7px] text-xs"
            />
          </DialogBody>

          <DialogFooter className="flex-row items-center justify-end gap-2 border-t border-(--border-subtle) bg-(--surface-subtle)/40 px-5 py-3">
            <DialogClose asChild>
              <Button variant="outline" size="sm" disabled={isSubmitting} className="h-8 rounded-[7px] px-3 text-xs">
                Cancel
              </Button>
            </DialogClose>
            <Button onClick={handleOverride} size="sm" disabled={!reason.trim()} loading={isSubmitting} className="h-8 gap-1.5 rounded-[7px] px-3.5 text-xs [&_svg]:size-3.5">
              {isSubmitting ? (
                'Recording override…'
              ) : (
                <>
                  <CheckCircle data-icon="inline-start" aria-hidden="true" />
                  Confirm override
                </>
              )}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  )
}

interface OverrideHistoryItem {
  id: number
  timestamp: string
  userName: string
  originalRecommendation: string
  reason: string
}

interface OverrideHistoryProps {
  overrides: OverrideHistoryItem[]
  className?: string
}

export function OverrideHistory({ overrides, className }: OverrideHistoryProps) {
  if (overrides.length === 0) {
    return null
  }

  return (
    <div className={cn('flex flex-col gap-3', className)}>
      <Text variant="eyebrow">Override history</Text>
      {overrides.map((override) => (
        <div key={override.id} className="flex flex-col gap-1 rounded-lg border border-(--border-default) p-4">
          <div className="flex items-baseline justify-between gap-3">
            <Text size="sm" weight="medium" truncate>
              {override.userName}
            </Text>
            <Text as="span" size="xs" mono tone="muted" className="shrink-0">
              {new Date(override.timestamp).toLocaleString()}
            </Text>
          </div>
          <Text size="sm" tone="soft">
            Overrode: {override.originalRecommendation}
          </Text>
          <Text size="sm" tone="soft" leading="relaxed">
            Reason: {override.reason}
          </Text>
        </div>
      ))}
    </div>
  )
}
