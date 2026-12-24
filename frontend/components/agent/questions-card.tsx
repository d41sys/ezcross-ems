'use client'

import { useState, type KeyboardEvent } from 'react'
import { Check, ShieldAlert } from 'lucide-react'
import { Alert, Badge, Button, Input, Tabs, TabsContent, TabsList, TabsTrigger, Text } from '@/components/ui'
import { approvalTargetFromQuestion, isApprovalQuestion } from '@/lib/agent/edit-history'
import type { QuestionAnswer, QuestionChoices } from '@/lib/agent/questions'
import { cn } from '@/lib/utils'
import { AgentBlock } from './agent-primitives'

export type QuestionsCardStatus = 'idle' | 'sending' | 'error' | 'answered'

export interface QuestionsCardProps {
  questions: readonly string[]
  /** Options the host offers per question (by question text), shown above the free-text field. */
  choices?: Readonly<Record<string, QuestionChoices>>
  /** Sends the answered pairs; reject to show the inline error. */
  onSubmit: (pairs: QuestionAnswer[]) => Promise<unknown>
  /** Pre-filled answers by index (stories). */
  initialAnswers?: readonly string[]
  /** Starting tab (stories): a question index or `'review'`. */
  initialTab?: number | 'review'
  /** Starting state (stories); the card manages it afterwards. */
  initialStatus?: QuestionsCardStatus
}

const REVIEW = 'review'
const SEND_ERROR = 'The answers could not be sent. Check the connection and try again.'

const tabId = (index: number) => `q${index}`

/**
 * Open questions as a tabbed wizard (Claude Code AskUserQuestion / omp ask flow):
 * one tab per question, then Review. Enter or Next moves on, Skip marks a question
 * skipped, Review sends every answer as one message. Dismiss hides the card locally.
 * A question the host offers options for (`choices`) lists them as buttons above the
 * free-text field; with a single question, picking an option sends it right away.
 */
export function QuestionsCard({ questions, choices, onSubmit, initialAnswers, initialTab = 0, initialStatus = 'idle' }: QuestionsCardProps) {
  const [answers, setAnswers] = useState<string[]>(() => questions.map((_, i) => initialAnswers?.[i] ?? ''))
  const [skipped, setSkipped] = useState<ReadonlySet<number>>(() => new Set())
  const [tab, setTab] = useState(() => (initialTab === REVIEW ? REVIEW : tabId(initialTab)))
  const [navigated, setNavigated] = useState(false)
  const [status, setStatus] = useState<QuestionsCardStatus>(initialStatus)
  const [dismissed, setDismissed] = useState(false)

  if (dismissed) return null

  const isAnswered = (i: number) => !skipped.has(i) && (answers[i] ?? '').trim().length > 0
  const answeredCount = questions.filter((_, i) => isAnswered(i)).length
  const hasApprovals = questions.some(isApprovalQuestion)
  const allApprovalsAnswered = questions.every((q, i) => !isApprovalQuestion(q) || isAnswered(i))
  const sending = status === 'sending'
  const meta = (
    <div className="flex items-center gap-2">
      {hasApprovals && status !== 'answered' && (
        <Badge size="sm" variant="warning">
          Approval required
        </Badge>
      )}
      <Text as="span" size="xs" mono tone="muted" className="text-numeric">
        {answeredCount}/{questions.length} answered
      </Text>
    </div>
  )

  if (status === 'answered') {
    return (
      <AgentBlock title="Questions" aria-label="Questions" meta={meta}>
        <ReviewList questions={questions} answers={answers} isAnswered={isAnswered} className="opacity-70" />
      </AgentBlock>
    )
  }

  const go = (next: string) => {
    setNavigated(true)
    setTab(next)
  }
  const after = (index: number) => (index + 1 < questions.length ? tabId(index + 1) : REVIEW)
  const current = tab === REVIEW ? -1 : Number(tab.slice(1))

  const send = async (pairs: QuestionAnswer[]) => {
    if (sending) return
    setStatus('sending')
    try {
      await onSubmit(pairs)
      setStatus('answered')
    } catch {
      setStatus('error')
    }
  }
  const submit = () => {
    if (answeredCount === 0 || !allApprovalsAnswered) return
    void send(questions.flatMap((question, i) => (isAnswered(i) ? [{ question, answer: answers[i]! }] : [])))
  }

  const choose = (index: number, label: string) => {
    if (sending) return
    setAnswers(prev => prev.map((a, j) => (j === index ? label : a)))
    setSkipped(prev => {
      if (!prev.has(index)) return prev
      const next = new Set(prev)
      next.delete(index)
      return next
    })
    if (status === 'error') setStatus('idle')
    if (questions.length === 1) void send([{ question: questions[0]!, answer: label }])
  }

  const onKeyDown = (index: number) => (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key !== 'Enter' || e.shiftKey || e.nativeEvent.isComposing) return
    e.preventDefault()
    go(after(index))
  }

  const back = (
    <Button type="button" variant="ghost" size="sm" onClick={() => go(current > 0 ? tabId(current - 1) : tabId(questions.length - 1))} disabled={sending}>
      Back
    </Button>
  )

  const currentIsApproval = current >= 0 && isApprovalQuestion(questions[current] ?? '')

  const footer =
    tab === REVIEW ? (
      <div className="flex w-full flex-col gap-2">
        {status === 'error' && (
          <Text as="p" size="xs" tone="danger" role="alert">
            {SEND_ERROR}
          </Text>
        )}
        {!allApprovalsAnswered && (
          <Text as="p" size="xs" tone="muted">
            Answer all approval requests before sending.
          </Text>
        )}
        <div className="ml-auto flex items-center gap-2">
          {back}
          {!hasApprovals && (
            <Button type="button" variant="ghost" size="sm" onClick={() => setDismissed(true)} disabled={sending}>
              Dismiss
            </Button>
          )}
          <Button
            type="button"
            size="sm"
            onClick={() => void submit()}
            disabled={answeredCount === 0 || !allApprovalsAnswered}
            loading={sending}
          >
            Send answers
          </Button>
        </div>
      </div>
    ) : (
      <div className="flex w-full flex-col gap-2">
        {status === 'error' && (
          <Text as="p" size="xs" tone="danger" role="alert">
            {SEND_ERROR}
          </Text>
        )}
        <div className="ml-auto flex items-center gap-2">
          {current > 0 && back}
          {!currentIsApproval && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => {
                setSkipped(prev => new Set(prev).add(current))
                go(after(current))
              }}
            >
              Skip
            </Button>
          )}
          <Button type="button" size="sm" onClick={() => go(after(current))}>
            Next
          </Button>
        </div>
      </div>
    )

  return (
    <AgentBlock title="Questions" aria-label="Questions" meta={meta} footer={footer}>
      <Tabs value={tab} onValueChange={go} className="px-3 pt-1 pb-3">
        <TabsList aria-label="Questions">
          {questions.map((question, i) => (
            <TabsTrigger key={tabId(i)} value={tabId(i)} size="sm" icon={isAnswered(i) ? Check : undefined} title={question}>
              Q{i + 1}
            </TabsTrigger>
          ))}
          <TabsTrigger value={REVIEW} size="sm">
            Review
          </TabsTrigger>
        </TabsList>
        {questions.map((question, i) => {
          const isApproval = isApprovalQuestion(question)
          const approvalTarget = isApproval ? approvalTargetFromQuestion(question) : null
          return (
            <TabsContent key={tabId(i)} value={tabId(i)} className="flex flex-col gap-2">
              {isApproval && (
                <Alert
                  variant="warning"
                  size="compact"
                  icon={<ShieldAlert className="size-3.5" aria-hidden="true" />}
                >
                  Change blocked until answered. Allow or deny to continue.
                </Alert>
              )}
              <Text as="p" variant="body" className="break-words leading-5">
                {question}
              </Text>
              {isApproval && (
                <div role="group" aria-label="Approval actions" className="flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    size="sm"
                    disabled={sending}
                    loading={sending && answers[i] === 'approve'}
                    aria-label={approvalTarget ? `Allow ${approvalTarget}` : 'Allow'}
                    onClick={() => choose(i, 'approve')}
                  >
                    Allow
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={sending}
                    loading={sending && answers[i] === 'deny'}
                    aria-label={approvalTarget ? `Deny ${approvalTarget}` : 'Deny'}
                    onClick={() => choose(i, 'deny')}
                  >
                    Deny
                  </Button>
                </div>
              )}
              <QuestionChoiceList
                choices={choices?.[question]}
                selected={(answers[i] ?? '').trim()}
                disabled={sending}
                onChoose={label => choose(i, label)}
              />
              <Input
                inputSize="sm"
                placeholder={isApproval ? 'Or type a reason to deny…' : 'Your answer'}
                aria-label={question}
                autoFocus={navigated}
                value={answers[i] ?? ''}
                onChange={e => {
                  const value = e.target.value
                  setAnswers(prev => prev.map((a, j) => (j === i ? value : a)))
                  setSkipped(prev => {
                    if (!prev.has(i)) return prev
                    const next = new Set(prev)
                    next.delete(i)
                    return next
                  })
                  if (status === 'error') setStatus('idle')
                }}
                onKeyDown={onKeyDown(i)}
              />
            </TabsContent>
          )
        })}
        <TabsContent value={REVIEW} className="-mx-3 -mb-3">
          <ReviewList questions={questions} answers={answers} isAnswered={isAnswered} onEdit={i => go(tabId(i))} disabled={sending} />
        </TabsContent>
      </Tabs>
    </AgentBlock>
  )
}

function ReviewList({
  questions,
  answers,
  isAnswered,
  onEdit,
  disabled,
  className,
}: {
  questions: readonly string[]
  answers: readonly string[]
  isAnswered: (index: number) => boolean
  onEdit?: (index: number) => void
  disabled?: boolean
  className?: string
}) {
  return (
    <ol className={cn('flex flex-col divide-y divide-(--border-subtle)', className)}>
      {questions.map((question, i) => {
        const body = (
          <>
            <Text as="span" size="xs" mono tone="muted" className="w-6 shrink-0 pt-px leading-5">
              Q{i + 1}
            </Text>
            <span className="flex min-w-0 flex-1 flex-col gap-0.5">
              <Text as="span" variant="body" className="break-words leading-5">
                {question}
              </Text>
              <Text as="span" size="sm" tone={isAnswered(i) ? 'default' : 'muted'} className={cn('break-words leading-5', !isAnswered(i) && 'italic')}>
                {isAnswered(i) ? answers[i]!.trim() : 'Skipped'}
              </Text>
            </span>
          </>
        )
        return (
          <li key={`${i}-${question}`}>
            {onEdit ? (
              <Button
                type="button"
                variant="bare"
                size="bare"
                disabled={disabled}
                onClick={() => onEdit(i)}
                aria-label={`Edit answer to: ${question}`}
                className="flex w-full items-start justify-start gap-3 whitespace-normal rounded-none px-3 py-2.5 text-left font-normal hover:bg-(--surface-hover)"
              >
                {body}
              </Button>
            ) : (
              <div className="flex gap-3 px-3 py-2.5">{body}</div>
            )}
          </li>
        )
      })}
    </ol>
  )
}

function QuestionChoiceList({
  choices,
  selected,
  disabled,
  onChoose,
}: {
  choices: QuestionChoices | undefined
  selected: string
  disabled: boolean
  onChoose: (label: string) => void
}) {
  const issues = choices?.confirmIssues ?? []
  const options = choices?.options ?? []
  if (issues.length === 0 && options.length === 0) return null
  return (
    <div className="flex flex-col gap-2">
      {issues.length > 0 && (
        <ul aria-label="Issues to accept" className="flex flex-col gap-1.5 rounded-(--radius-sm) bg-(--surface-hover) px-3 py-2">
          {issues.map(issue => (
            <li key={issue.id} className="flex flex-col">
              <Text as="span" size="xs" mono tone="muted">
                {issue.id}
              </Text>
              <Text as="span" size="sm" className="leading-5">
                {issue.message}
              </Text>
            </li>
          ))}
        </ul>
      )}
      {options.length > 0 && (
        <div role="group" aria-label="Options" className="flex flex-col gap-1.5">
          {options.map((option, index) => (
            <Button
              key={option.label}
              type="button"
              variant={selected === option.label ? 'secondary' : 'outline'}
              size="sm"
              aria-pressed={selected === option.label}
              disabled={disabled}
              onClick={() => onChoose(option.label)}
              className="h-auto min-h-9 justify-start whitespace-normal py-2 text-left"
            >
              <span className="flex flex-col items-start gap-0.5">
                <span>
                  {option.label}
                  {index === choices?.recommended && (
                    <Text as="span" size="xs" tone="muted">
                      {' '}
                      (recommended)
                    </Text>
                  )}
                </span>
                {option.description && (
                  <Text as="span" size="xs" tone="muted">
                    {option.description}
                  </Text>
                )}
              </span>
            </Button>
          ))}
        </div>
      )}
    </div>
  )
}
