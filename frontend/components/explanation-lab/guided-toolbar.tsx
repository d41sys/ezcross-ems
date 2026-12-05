'use client'

import { AlertTriangle, BarChart3, GitBranch, TrendingUp } from '@/components/ui/solar-icons'
import type { ExplanationSelection } from '@/types/explanation-artifact'
import { Text, ToggleGroup, ToggleGroupItem, Toolbar } from '@/components/ui'
import { updateSelection } from '@/lib/explanation-selection'

interface GuidedToolbarProps {
  selection: ExplanationSelection
  onSelectionChange: (s: ExplanationSelection) => void
  workload?: string
}

/**
 * Guided-mode question picker. Questions are workload-aware: solver runs get cost/limit
 * questions, forecasting runs get driver/accuracy questions. The scope ids are shared so switching
 * workload keeps the same slot selected.
 */
const FORECAST_QUESTIONS = [
  { id: 'drivers', label: 'What drove this?', icon: BarChart3, description: 'Inputs most associated with the target, and when they matter' },
  { id: 'baseline', label: 'Why vs baseline?', icon: TrendingUp, description: "Model error against the dataset's reference forecast" },
  { id: 'counterfactual', label: 'What if?', icon: GitBranch, description: 'How the target responded when an input was higher' },
  { id: 'reliability', label: 'Where unreliable?', icon: AlertTriangle, description: 'Hours with the largest misses and how trustworthy the band is' },
] as const

const OPTIMISATION_QUESTIONS = [
  { id: 'drivers', label: 'What drives the cost?', icon: BarChart3, description: 'Objective decomposition by cost term' },
  { id: 'baseline', label: 'Which limits bind?', icon: TrendingUp, description: 'Binding constraints and remaining slack' },
  { id: 'counterfactual', label: 'How close to optimal?', icon: GitBranch, description: 'Solver status and proven optimality gap' },
  { id: 'reliability', label: 'Flexibility headroom?', icon: AlertTriangle, description: 'Slack available for flexibility offers' },
] as const

export function GuidedToolbar({ selection, onSelectionChange, workload }: GuidedToolbarProps) {
  if (selection.mode !== 'guided') return null

  const questions = workload === 'optimisation' ? OPTIMISATION_QUESTIONS : FORECAST_QUESTIONS
  const question = questions.find(q => q.id === selection.scope) ?? questions[0]

  return (
    <Toolbar className="flex-col items-start gap-2 border-0 bg-transparent p-0" role="toolbar" aria-label="Explanation questions">
      <ToggleGroup
        type="single"
        size="sm"
        value={question.id}
        onValueChange={scope => {
          if (scope) onSelectionChange(updateSelection(selection, { scope }))
        }}
        aria-label="Explanation questions"
        className="flex-wrap"
      >
        {questions.map(q => {
          const Icon = q.icon
          return (
            <ToggleGroupItem key={q.id} value={q.id} className="gap-1.5 font-normal">
              <Icon className="size-3.5" aria-hidden="true" />
              <Text as="span" size="xs">{q.label}</Text>
            </ToggleGroupItem>
          )
        })}
      </ToggleGroup>
      <Text size="xs" tone="muted" className="pl-1">{question.description}</Text>
    </Toolbar>
  )
}
