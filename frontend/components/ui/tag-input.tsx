"use client"

import * as React from 'react'
import { Plus } from '@/components/ui/solar-icons'
import { Badge } from './badge'
import { Button } from './button'
import { FieldDescription, FieldError, FieldLabel } from './input'
import { Text } from './text'
import { cn } from '@/lib/utils'

export interface TagInputProps {
  value: string[]
  onChange: (tags: string[]) => void
  label?: string
  placeholder?: string
  /** Helper text under the field. */
  hint?: string
  /** Error text; also marks the field invalid. */
  error?: string
  maxTags?: number
  /** Quick-add chips shown under the field (already-added ones are hidden). */
  suggestions?: string[]
  className?: string
  disabled?: boolean
}

/**
 * Chips + inline input in one field. Enter or comma adds, Backspace on an
 * empty input removes the last chip, duplicates flash the existing chip.
 * Chips are DS Badges (one removable-chip style across the DS).
 */
export function TagInput({
  value: tags,
  onChange,
  label,
  placeholder = 'Add tag…',
  hint,
  error,
  maxTags,
  suggestions,
  className,
  disabled = false,
}: TagInputProps) {
  const [inputValue, setInputValue] = React.useState('')
  const [flashed, setFlashed] = React.useState<string | null>(null)
  const inputRef = React.useRef<HTMLInputElement>(null)
  const id = React.useId()
  const hintId = hint ? `${id}-hint` : undefined
  const errorId = error ? `${id}-error` : undefined

  const full = maxTags !== undefined && tags.length >= maxTags
  const canAdd = !disabled && !full

  React.useEffect(() => {
    if (!flashed) return
    const timer = window.setTimeout(() => setFlashed(null), 600)
    return () => clearTimeout(timer)
  }, [flashed])

  const addTag = (raw: string) => {
    const trimmed = raw.trim()
    if (!trimmed || !canAdd) return
    const existing = tags.find((t) => t.toLowerCase() === trimmed.toLowerCase())
    if (existing) {
      setFlashed(existing)
      setInputValue('')
      return
    }
    onChange([...tags, trimmed])
    setInputValue('')
  }

  const removeTag = (idx: number) => {
    onChange(tags.filter((_, i) => i !== idx))
    inputRef.current?.focus()
  }

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter' || e.key === ',') {
      e.preventDefault()
      addTag(inputValue)
    } else if (e.key === 'Backspace' && !inputValue && tags.length > 0) {
      removeTag(tags.length - 1)
    }
  }

  const handleChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const val = e.target.value
    if (val.endsWith(',')) addTag(val.slice(0, -1))
    else setInputValue(val)
  }

  const openSuggestions = (suggestions ?? []).filter((s) => !tags.some((t) => t.toLowerCase() === s.toLowerCase()))

  return (
    <div className="flex w-full flex-col gap-1.5" data-slot="tag-input">
      {(label || maxTags !== undefined) && (
        <div className="flex items-baseline justify-between gap-2">
          {label && <FieldLabel htmlFor={id}>{label}</FieldLabel>}
          {maxTags !== undefined && (
            <Text as="span" mono size="xs" tone="muted" className="ml-auto" aria-live="polite">
              {tags.length}/{maxTags}
            </Text>
          )}
        </div>
      )}

      <div
        className={cn(
          'flex min-h-10 flex-wrap items-center gap-1.5 rounded-md border border-(--border-default) bg-(--surface-bg) py-[5px] pl-[5px] pr-2.5',
          'cursor-text transition-[border-color,box-shadow] duration-150 hover:border-(--border-strong)',
          'focus-within:border-ring focus-within:ring-[3px] focus-within:ring-ring/20',
          error && 'border-(--danger-border) focus-within:border-(--danger-border) focus-within:ring-(--danger-solid)/20',
          disabled && 'pointer-events-none cursor-not-allowed opacity-50',
          className
        )}
        onClick={() => inputRef.current?.focus()}
      >
        {tags.map((tag, idx) => (
          <Badge
            key={tag}
            variant="neutral"
            size="md"
            shape="rounded"
            onRemove={disabled ? undefined : () => removeTag(idx)}
            removeLabel={`Remove tag ${tag}`}
            className={cn(
              'h-7 transition-[background-color,box-shadow] duration-200',
              flashed === tag && 'bg-(--warning-surface) ring-1 ring-(--warning-border)'
            )}
          >
            {tag}
          </Badge>
        ))}
        <input
          ref={inputRef}
          id={id}
          type="text"
          value={inputValue}
          onChange={handleChange}
          onKeyDown={handleKeyDown}
          onBlur={() => addTag(inputValue)}
          disabled={!canAdd}
          placeholder={full ? 'Limit reached' : tags.length === 0 ? placeholder : ''}
          aria-label={label ?? 'Tag input'}
          aria-invalid={error ? true : undefined}
          aria-describedby={[hintId, errorId].filter(Boolean).join(' ') || undefined}
          className="h-7 min-w-24 flex-1 bg-transparent pl-1.5 text-sm text-(--text-default) outline-none placeholder:text-(--text-muted) focus-visible:shadow-none disabled:cursor-not-allowed"
        />
      </div>

      {openSuggestions.length > 0 && canAdd && (
        <div className="flex flex-wrap items-center gap-1.5" aria-label="Suggested tags">
          <Text as="span" variant="eyebrow" className="text-eyebrow-sm">Suggested</Text>
          {openSuggestions.map((s) => (
            <Button
              key={s}
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => addTag(s)}
              className="h-6 gap-1 rounded-full border border-dashed border-(--border-strong) px-2 text-xs font-normal text-(--text-soft) hover:border-solid hover:text-(--text-default)"
            >
              <Plus className="size-3" aria-hidden="true" />
              {s}
            </Button>
          ))}
        </div>
      )}

      {hint && !error && <FieldDescription id={hintId}>{hint}</FieldDescription>}
      {error && <FieldError id={errorId}>{error}</FieldError>}
    </div>
  )
}
