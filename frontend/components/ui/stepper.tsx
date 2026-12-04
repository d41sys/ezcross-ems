import * as React from 'react'
import { Check } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Button } from './button'
import { Text } from './text'

// ────────────────────────────────────────────────────────────────────────────
// Stepper - Multi-step progress indicator with phases
// ────────────────────────────────────────────────────────────────────────────

export interface Step {
  id: string
  label: string
  description?: string
}

export interface Phase {
  label: string
  stepIds: string[]
}

export interface StepperProps {
  /** Current active step (1-indexed) */
  currentStep: number
  /** All steps in order */
  steps: Step[]
  /** Optional phase grouping */
  phases?: Phase[]
  /** Orientation */
  orientation?: 'horizontal' | 'vertical'
  /** Click handler for step */
  onStepClick?: (stepNumber: number) => void
  /** Additional className */
  className?: string
}

export function Stepper({
  currentStep,
  steps,
  phases,
  orientation = 'horizontal',
  onStepClick,
  className,
}: StepperProps) {
  // If phases provided, render phase-grouped stepper
  if (phases && phases.length > 0) {
    return (
      <div className={cn('border-b border-(--border-subtle) px-6 py-3', className)}>
        <div className="flex items-end gap-0" role="navigation" aria-label="Progress steps">
          {phases.map((phase, phaseIndex) => {
            const phaseSteps = phase.stepIds
              .map((sid) => {
                const stepIndex = steps.findIndex((s) => s.id === sid)
                return stepIndex >= 0 ? { step: steps[stepIndex], position: stepIndex + 1 } : null
              })
              .filter((s): s is { step: Step; position: number } => s !== null)

            if (phaseSteps.length === 0) return null

            const phaseActive = phaseSteps.some((s) => s.position === currentStep)
            const phaseComplete = phaseSteps.every((s) => s.position < currentStep)
            const isLastPhase = phaseIndex === phases.length - 1

            return (
              <div
                key={phase.label}
                className={cn('flex flex-col gap-1', !isLastPhase && 'flex-1')}
              >
                {/* Phase label */}
                <Text
                  as="span"
                  className={cn(
                    'text-eyebrow transition-colors',
                    phaseActive ? 'text-(--accent-text)' : 'text-(--text-muted)'
                  )}
                >
                  {phase.label}
                </Text>
                {/* Steps in phase */}
                <div className="flex items-center gap-0">
                  {phaseSteps.map(({ step, position }, stepIndex) => {
                    const isDone = position < currentStep
                    const isActive = position === currentStep
                    const isClickable = onStepClick !== undefined

                    const isConnectorComplete = position < currentStep - 1
                    const isConnectorPartial = position === currentStep - 1

                    return (
                      <div key={step.id} className="flex items-center">
                        <Button
                          variant="bare"
                          size="bare"
                          type="button"
                          onClick={() => isClickable && onStepClick?.(position)}
                          disabled={!isClickable}
                          className={cn(
                            'flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-numeric text-xs font-semibold transition-[transform,background-color,border-color,color,box-shadow] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring active:scale-[0.96] p-0 gap-0 disabled:opacity-100 [&_svg]:size-2.5',
                            isDone &&
                              'bg-(--interactive-primary-bg) text-(--interactive-primary-text)',
                            isActive &&
                              'bg-(--interactive-primary-bg) text-(--interactive-primary-text) ring-2 ring-offset-1 ring-ring',
                            !isDone &&
                              !isActive &&
                              'border border-(--border-strong) bg-(--surface-bg) text-(--text-soft)',
                            isClickable && 'cursor-pointer hover:border-(--border-strong)'
                          )}
                          title={step.label}
                          aria-label={`Step ${position}: ${step.label}`}
                          aria-current={isActive ? 'step' : undefined}
                        >
                          {isDone ? (
                            <Check className="size-2.5" aria-hidden="true" />
                          ) : (
                            position
                          )}
                        </Button>
                        {/* Connector between steps in same phase */}
                        {stepIndex < phaseSteps.length - 1 && (
                          <div
                            className={cn(
                              'h-px w-3 transition-colors',
                              isConnectorComplete
                                ? 'bg-(--interactive-primary-bg)'
                                : isConnectorPartial
                                ? 'bg-gradient-to-r from-(--interactive-primary-bg) to-(--border-default)'
                                : 'bg-(--border-default)'
                            )}
                          />
                        )}
                      </div>
                    )
                  })}

                  {/* Connector to next phase */}
                  {!isLastPhase && (
                    <div
                      className={cn(
                        'h-px flex-1 transition-colors',
                        phaseComplete
                          ? 'bg-(--interactive-primary-bg)'
                          : phaseActive
                          ? 'bg-gradient-to-r from-(--interactive-primary-bg) to-(--border-default)'
                          : 'bg-(--border-default)'
                      )}
                    />
                  )}
                </div>
              </div>
            )
          })}
        </div>
      </div>
    )
  }

  // Simple linear stepper without phases
  return (
    <div
      className={cn(
        'flex items-center',
        orientation === 'vertical' ? 'flex-col items-start gap-3' : 'flex-row w-full',
        className
      )}
      role="navigation"
      aria-label="Progress steps"
    >
      {steps.map((step, index) => {
        const stepNumber = index + 1
        const isDone = stepNumber < currentStep
        const isActive = stepNumber === currentStep
        const isClickable = onStepClick !== undefined
        const isLast = index === steps.length - 1

        const isConnectorComplete = stepNumber < currentStep - 1
        const isConnectorPartial = stepNumber === currentStep - 1

        return (
          <React.Fragment key={step.id}>
            <div className="flex items-center gap-2">
              <Button
                variant="bare"
                size="bare"
                type="button"
                onClick={() => isClickable && onStepClick?.(stepNumber)}
                disabled={!isClickable}
                className={cn(
                  'flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-numeric text-sm font-semibold transition-[transform,background-color,border-color,color,box-shadow] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 active:scale-[0.96] p-0 gap-0 disabled:opacity-100',
                  isDone && 'bg-(--interactive-primary-bg) text-(--interactive-primary-text)',
                  isActive &&
                    'bg-(--interactive-primary-bg) text-(--interactive-primary-text) ring-2 ring-offset-2 ring-ring',
                  !isDone && !isActive && 'border border-(--border-strong) bg-(--surface-bg) text-(--text-soft)',
                  isClickable && 'cursor-pointer hover:border-(--border-strong)'
                )}
                aria-label={`Step ${stepNumber}: ${step.label}`}
                aria-current={isActive ? 'step' : undefined}
              >
                {isDone ? <Check className="size-4" aria-hidden="true" /> : stepNumber}
              </Button>
              <div className="flex flex-col">
                <Text as="span" className="text-sm font-medium text-(--text-default)">{step.label}</Text>
                {step.description && (
                  <Text as="span" className="text-xs text-(--text-soft)">{step.description}</Text>
                )}
              </div>
            </div>

            {/* Connector */}
            {!isLast && (
              <div
                className={cn(
                  orientation === 'vertical' ? 'h-8 w-0.5 ml-4 my-1' : 'h-0.5 flex-1 mx-3',
                  'transition-colors',
                  isConnectorComplete
                    ? 'bg-(--interactive-primary-bg)'
                    : isConnectorPartial
                    ? orientation === 'vertical'
                      ? 'bg-gradient-to-b from-(--interactive-primary-bg) to-(--border-default)'
                      : 'bg-gradient-to-r from-(--interactive-primary-bg) to-(--border-default)'
                    : 'bg-(--border-default)'
                )}
              />
            )}
          </React.Fragment>
        )
      })}
    </div>
  )
}
