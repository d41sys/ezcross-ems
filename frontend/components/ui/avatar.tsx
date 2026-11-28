'use client'

import * as React from 'react'
import * as AvatarPrimitive from '@radix-ui/react-avatar'
import { cn } from '@/lib/utils'
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from './tooltip'
import { Badge } from './badge'
import { Skeleton } from './skeleton'
import { Text } from './text'

const sizeClasses: Record<string, string> = {
  xs: 'size-6 text-2xs',
  sm: 'size-7 text-xs',
  md: 'size-9 text-sm',
  lg: 'size-12 text-base',
  xl: 'size-16 text-lg',
}

function getInitials(name?: string): string {
  if (!name) return '?'
  const parts = name.split(' ').filter(Boolean)
  if (parts.length === 0) return '?'
  return parts.length === 1
    ? parts[0].slice(0, 2).toUpperCase()
    : (parts[0][0] + parts[parts.length - 1][0]).toUpperCase()
}

export interface AvatarProps
  extends React.ComponentPropsWithoutRef<typeof AvatarPrimitive.Root> {
  name?: string
  size?: 'xs' | 'sm' | 'md' | 'lg' | 'xl'
  src?: string
}

const Avatar = React.forwardRef<
  React.ElementRef<typeof AvatarPrimitive.Root>,
  AvatarProps
>(({ className, name, size = 'md', src, children, ...props }, ref) => (
  <AvatarPrimitive.Root
    ref={ref}
    aria-label={name}
    data-slot="avatar"
    className={cn(
      'relative flex shrink-0 overflow-hidden rounded-full ring-1 ring-(--border-subtle) bg-(--surface-default) select-none',
      'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background',
      sizeClasses[size],
      className,
    )}
    {...props}
  >
    {src ? (
      <AvatarImage src={src} alt={name || 'Avatar'} />
    ) : null}
    {children}
    {!children && (
      <AvatarFallback>{getInitials(name)}</AvatarFallback>
    )}
  </AvatarPrimitive.Root>
))
Avatar.displayName = 'Avatar'

const AvatarImage = React.forwardRef<
  React.ElementRef<typeof AvatarPrimitive.Image>,
  React.ComponentPropsWithoutRef<typeof AvatarPrimitive.Image>
>(({ className, ...props }, ref) => (
  <AvatarPrimitive.Image
    ref={ref}
    data-slot="avatar-image"
    className={cn('aspect-square h-full w-full object-cover', className)}
    {...props}
  />
))
AvatarImage.displayName = 'AvatarImage'

const AvatarFallback = React.forwardRef<
  React.ElementRef<typeof AvatarPrimitive.Fallback>,
  React.ComponentPropsWithoutRef<typeof AvatarPrimitive.Fallback>
>(({ className, ...props }, ref) => (
  <AvatarPrimitive.Fallback
    ref={ref}
    data-slot="avatar-fallback"
    className={cn(
      'flex h-full w-full items-center justify-center rounded-full bg-(--surface-subtle) text-(--text-soft) font-medium text-numeric',
      className,
    )}
    {...props}
  />
))
AvatarFallback.displayName = 'AvatarFallback'

// ── AvatarGroup ─────────────────────────────────────────────────────────────

export interface AvatarItem {
  name?: string
  src?: string
  value?: string
}

export interface AvatarGroupProps extends React.HTMLAttributes<HTMLDivElement> {
  avatars?: AvatarItem[]
  limit?: number
  size?: 'xs' | 'sm' | 'md' | 'lg' | 'xl'
  reverse?: boolean
  children?: React.ReactNode
}

const overlapClasses: Record<string, string> = {
  xs: '-ml-1.5',
  sm: '-ml-2',
  md: '-ml-2.5',
  lg: '-ml-3.5',
  xl: '-ml-4',
}

export function AvatarGroup({
  avatars,
  limit = 4,
  size = 'md',
  reverse = false,
  className,
  children,
  ...props
}: AvatarGroupProps) {
  const safeAvatars = avatars ?? []
  const shown = safeAvatars.slice(0, limit)
  const overflow = safeAvatars.length - limit
  const list = reverse ? [...shown].reverse() : shown
  const overflowNames = safeAvatars.slice(limit).map((a) => a.name || a.value).filter(Boolean).join(', ')

  if (children) {
    const childArray = React.Children.toArray(children)
    const shownChildren = childArray.slice(0, limit)
    const childOverflow = childArray.length - limit

    return (
      <TooltipProvider delayDuration={150}>
        <div
          role="group"
          aria-label={`${childArray.length} users`}
          data-slot="avatar-group"
          className={cn('flex items-center', className)}
          {...props}
        >
          {shownChildren.map((child, index) => (
            <span
              key={index}
              className={cn(
                'relative inline-flex rounded-full ring-2 ring-(--surface-bg)',
                index > 0 && overlapClasses[size],
              )}
            >
              {child}
            </span>
          ))}
          {childOverflow > 0 && (
            <Text
              as="span"
              className={cn(
                'relative flex items-center justify-center rounded-full bg-(--surface-subtle) font-medium text-numeric text-(--text-muted) ring-2 ring-(--surface-bg)',
                sizeClasses[size],
                overlapClasses[size],
              )}
            >
              +{childOverflow}
            </Text>
          )}
        </div>
      </TooltipProvider>
    )
  }

  return (
    <TooltipProvider delayDuration={150}>
      <div
        role="group"
        aria-label={`${safeAvatars.length} users`}
        data-slot="avatar-group"
        className={cn('flex items-center', className)}
        {...props}
      >
        {list.map((item, index) => {
          const displayName = item.name || item.value || 'User'
          return (
            <Tooltip key={`${displayName}-${index}`}>
              <TooltipTrigger asChild>
                <span
                  tabIndex={0}
                  className={cn(
                    'relative inline-flex rounded-full ring-2 ring-(--surface-bg) focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring cursor-default',
                    index > 0 && overlapClasses[size],
                  )}
                >
                  <Avatar name={displayName} src={item.src} size={size} />
                </span>
              </TooltipTrigger>
              <TooltipContent side="top">{displayName}</TooltipContent>
            </Tooltip>
          )
        })}

        {overflow > 0 && (
          <Tooltip>
            <TooltipTrigger asChild>
              <Text
                as="span"
                tabIndex={0}
                className={cn(
                  'relative flex items-center justify-center rounded-full bg-(--surface-subtle) font-medium text-numeric text-(--text-muted) ring-2 ring-(--surface-bg) focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring cursor-default',
                  sizeClasses[size],
                  overlapClasses[size],
                )}
              >
                +{overflow}
              </Text>
            </TooltipTrigger>
            <TooltipContent side="top">
              {overflowNames || `+${overflow} more`}
            </TooltipContent>
          </Tooltip>
        )}
      </div>
    </TooltipProvider>
  )
}
AvatarGroup.displayName = 'AvatarGroup'

// ── AvatarLabel (replaces User / UserCard) ──────────────────────────────────

export interface AvatarLabelProps extends React.HTMLAttributes<HTMLDivElement> {
  name?: string
  subtitle?: React.ReactNode
  subline?: React.ReactNode
  avatar?: React.ReactNode
  avatarProps?: { src?: string; value?: string }
  tagProps?: { label: string; variant?: string }
  loading?: boolean
  interactive?: boolean
  size?: 'sm' | 'md' | 'lg'
}

export const AvatarLabel = React.forwardRef<HTMLDivElement, AvatarLabelProps>(
  (
    {
      name = '',
      subtitle,
      subline,
      avatar,
      avatarProps,
      tagProps,
      loading = false,
      interactive,
      size = 'md',
      className,
      onClick,
      ...props
    },
    ref,
  ) => {
    const isClickable = interactive ?? Boolean(onClick)
    const resolvedSubtitle = subtitle ?? subline
    const avatarSize = size === 'sm' ? 'sm' : size === 'lg' ? 'lg' : 'md'

    if (loading) {
      return (
        <div
          ref={ref}
          className={cn('flex items-center gap-3', className)}
          {...props}
        >
          <Skeleton variant="circular" className={cn(sizeClasses[avatarSize], 'shrink-0')} />
          <div className="flex flex-col gap-1 min-w-0 flex-1">
            <Skeleton className="h-4 w-24" />
            <Skeleton className="h-3 w-32" />
          </div>
        </div>
      )
    }

    return (
      <div
        ref={ref}
        role={isClickable ? 'button' : undefined}
        tabIndex={isClickable ? 0 : undefined}
        onClick={onClick}
        data-slot="avatar-label"
        className={cn(
          'flex items-center gap-3',
          isClickable &&
            'cursor-pointer rounded-lg p-1.5 transition-colors hover:bg-(--surface-subtle) focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
          className,
        )}
        {...props}
      >
        {avatar ?? (
          <Avatar
            name={name || avatarProps?.value}
            src={avatarProps?.src}
            size={avatarSize}
            className="shrink-0"
          />
        )}

        <div className="flex min-w-0 flex-1 flex-col">
          <div className="flex items-center gap-2">
            <Text as="span" className="font-medium text-sm text-(--text-default) truncate">
              {name || avatarProps?.value}
            </Text>
            {tagProps && (
              <Badge variant="neutral" size="xs">
                {tagProps.label}
              </Badge>
            )}
          </div>
          {resolvedSubtitle && (
            <Text as="span" className="text-xs text-(--text-soft) truncate">
              {resolvedSubtitle}
            </Text>
          )}
        </div>
      </div>
    )
  },
)
AvatarLabel.displayName = 'AvatarLabel'

export { Avatar, AvatarImage, AvatarFallback }
