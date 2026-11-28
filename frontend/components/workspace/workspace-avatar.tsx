'use client'

import { cn } from '@/lib/utils'

const WORKSPACE_LOGO_SRC = '/brand/digires.svg'

export interface WorkspaceAvatarProps {
  name: string
  size?: 'sm' | 'md' | 'lg' | 'xl'
  className?: string
}

const SIZE_CLASSES: Record<'sm' | 'md' | 'lg' | 'xl', string> = {
  sm: 'h-5 w-5 bg-contain',
  md: 'size-6 bg-contain',
  lg: 'size-10 bg-contain',
  xl: 'size-16 bg-contain',
}

export function WorkspaceAvatar({ name, size = 'sm', className }: WorkspaceAvatarProps) {
  return (
    <span
      role="img"
      aria-label={`${name} workspace logo`}
      className={cn(
        'flex shrink-0 items-center justify-center bg-center bg-no-repeat text-transparent',
        SIZE_CLASSES[size],
        className,
      )}
      style={{ backgroundImage: `url(${WORKSPACE_LOGO_SRC})` }}
    />
  )
}
