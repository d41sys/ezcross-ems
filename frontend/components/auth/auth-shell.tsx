import type { ReactNode } from 'react'

import { DigiresLogo } from '@/components/layout/digires-logo'
import { Card, Separator, Stack, Text } from '@/components/ui'
import { cn } from '@/lib/utils'

export interface AuthShellProps {
  title: string
  description?: string
  /** Optional custom logo/wordmark. Defaults to the DigiRES brand mark. */
  logo?: ReactNode
  /** The form itself. */
  children: ReactNode
  /** Rendered above the form when set (e.g. Alert with role="alert"). */
  banner?: ReactNode
  /** Cross-link to the sibling auth screen, below a hairline rule. */
  footer?: ReactNode
  /** Optional aside slot — e.g. demo credentials hint. Shares card surface. */
  aside?: ReactNode
  /** Optional className for the card container. */
  className?: string
}

export function AuthShell({
  title,
  description,
  logo,
  children,
  banner,
  footer,
  aside,
  className,
}: AuthShellProps) {
  const brandLogo = logo ?? <DigiresLogo variant="lockup" size="lg" />

  return (
    <Card
      rounded="lg"
      surface="default"
      className={cn('w-full max-w-[26rem] p-5 sm:p-6', className)}
    >
      <Stack gap={6}>
        <Stack gap={3} align="center" className="text-center">
          {brandLogo}
          <Stack gap={1} align="center" className="text-center">
            <Text as="h1" variant="title" align="center">
              {title}
            </Text>
            {description && (
              <Text tone="soft" size="sm" align="center" leading="relaxed">
                {description}
              </Text>
            )}
          </Stack>
        </Stack>

        {banner}

        {children}

        {aside}

        {footer && (
          <Stack gap={4}>
            <Separator variant="solid" />
            <div className="text-center">
              {footer}
            </div>
          </Stack>
        )}
      </Stack>
    </Card>
  )
}
