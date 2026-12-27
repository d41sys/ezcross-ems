'use client'

import { useId, useState } from 'react'
import { FileCode2 } from '@/components/ui/solar-icons'
import { Button, Collapse, Text } from '@/components/ui'
import { cn } from '@/lib/utils'
import { AgentBlock, AgentChevron } from './agent-primitives'

export interface FileDiffCardProps {
  /** Target file path, e.g. "experiments/12/config.json". */
  filePath: string
  /** Added lines count. */
  additions?: number
  /** Deleted lines count. */
  deletions?: number
  /** Unified diff text. */
  diff: string
  /** Whether the card starts expanded. */
  defaultExpanded?: boolean
}

type DiffKind = 'add' | 'del' | 'ctx'

interface DiffLine {
  kind: DiffKind
  text: string
  oldNo: number | null
  newNo: number | null
}

interface Hunk {
  header: string | null
  lines: DiffLine[]
}

const HUNK_RE = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/

/** Splits a unified diff into hunks with old/new line numbers; file headers (---/+++) are dropped. */
function parseDiff(diff: string): Hunk[] {
  const hunks: Hunk[] = []
  let current: Hunk | null = null
  let oldNo = 1
  let newNo = 1
  for (const line of diff.split('\n')) {
    if (line.startsWith('---') || line.startsWith('+++')) continue
    const match = HUNK_RE.exec(line)
    if (match) {
      oldNo = Number(match[1])
      newNo = Number(match[2])
      current = { header: line, lines: [] }
      hunks.push(current)
      continue
    }
    if (!current) {
      current = { header: null, lines: [] }
      hunks.push(current)
    }
    if (line.startsWith('+')) current.lines.push({ kind: 'add', text: line.slice(1), oldNo: null, newNo: newNo++ })
    else if (line.startsWith('-')) current.lines.push({ kind: 'del', text: line.slice(1), oldNo: oldNo++, newNo: null })
    else current.lines.push({ kind: 'ctx', text: line.startsWith(' ') ? line.slice(1) : line, oldNo: oldNo++, newNo: newNo++ })
  }
  return hunks
}

const ROW_TINT: Record<DiffKind, string> = {
  add: 'bg-(--success-surface)',
  del: 'bg-(--danger-surface)',
  ctx: '',
}

const SIGN: Record<DiffKind, { mark: string; tone: 'success' | 'danger' | 'muted' }> = {
  add: { mark: '+', tone: 'success' },
  del: { mark: '-', tone: 'danger' },
  ctx: { mark: ' ', tone: 'muted' },
}

/**
 * Codex file-change cell: one frame, a header row (chevron · path · +N −N in
 * mono), and a unified diff with an old/new line-number gutter, token tints
 * for added/removed lines, and collapsible hunks.
 */
export function FileDiffCard({ filePath, additions = 0, deletions = 0, diff, defaultExpanded = false }: FileDiffCardProps) {
  const [expanded, setExpanded] = useState(defaultExpanded)
  const bodyId = useId()

  return (
    <AgentBlock
      title="File changes"
      header={
        <Button
          type="button"
          variant="bare"
          size="bare"
          onClick={() => setExpanded(prev => !prev)}
          aria-expanded={expanded}
          aria-controls={bodyId}
          aria-label={`File change: ${filePath} (+${additions}, -${deletions})`}
          className="flex h-8 w-full justify-start gap-2 rounded-md px-2 font-normal hover:bg-(--surface-hover) active:scale-100 focus-visible:ring-inset focus-visible:ring-offset-0"
        >
          <AgentChevron open={expanded} />
          <FileCode2 className="size-3.5 shrink-0 text-(--text-muted)" aria-hidden="true" />
          <Text as="span" variant="body" weight="medium" truncate className="min-w-0">
            {filePath}
          </Text>
          <Text as="span" size="xs" tone={additions > 0 ? 'success' : 'muted'} className="ml-auto whitespace-nowrap tabular-nums">
            +{additions}
          </Text>
          <Text as="span" size="xs" tone={deletions > 0 ? 'danger' : 'muted'} className="whitespace-nowrap tabular-nums">
            -{deletions}
          </Text>
        </Button>
      }
    >
      <Collapse open={expanded} id={bodyId} lazy scrollIntoViewOnOpen>
        <div className="overflow-x-auto py-1">
          {parseDiff(diff).map((hunk, index) => (
            <DiffHunk key={index} hunk={hunk} />
          ))}
        </div>
      </Collapse>
    </AgentBlock>
  )
}

function DiffHunk({ hunk }: { hunk: Hunk }) {
  const [open, setOpen] = useState(true)
  const linesId = useId()

  return (
    <div className="min-w-fit">
      {hunk.header && (
        <Button
          type="button"
          variant="bare"
          size="bare"
          onClick={() => setOpen(prev => !prev)}
          aria-expanded={open}
          aria-controls={linesId}
          aria-label={`Hunk ${hunk.header}`}
          className="flex h-7 w-full justify-start gap-2 rounded-none px-3 font-normal text-(--text-muted) hover:bg-(--surface-hover) hover:text-(--text-default) active:scale-100 focus-visible:ring-inset focus-visible:ring-offset-0 [&_svg]:size-3"
        >
          <AgentChevron open={open} className="text-current" />
          <Text as="span" size="xs" mono className="whitespace-nowrap">
            {hunk.header}
          </Text>
        </Button>
      )}
      <Collapse open={open} id={linesId} lazy scrollIntoViewOnOpen>
        <div className="font-mono text-xs leading-5">
          {hunk.lines.map((line, index) => (
            <div key={index} className={cn('grid grid-cols-[2.5rem_2.5rem_1rem_1fr] pr-3', ROW_TINT[line.kind])}>
              <Text as="span" size="xs" mono tone="muted" align="right" className="select-none pr-2 opacity-70">
                {line.oldNo ?? ''}
              </Text>
              <Text as="span" size="xs" mono tone="muted" align="right" className="select-none border-r border-(--border-subtle) pr-2 opacity-70">
                {line.newNo ?? ''}
              </Text>
              <Text as="span" size="xs" mono tone={SIGN[line.kind].tone} aria-hidden="true" className="select-none pl-1.5">
                {SIGN[line.kind].mark}
              </Text>
              <Text as="span" size="xs" mono tone="default" className="whitespace-pre">
                {line.text}
              </Text>
            </div>
          ))}
        </div>
      </Collapse>
    </div>
  )
}
