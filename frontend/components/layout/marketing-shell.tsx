import type { ReactNode } from 'react'
import Link from 'next/link'
import { ArrowRight } from 'lucide-react'

import { Badge, Button, Separator, Text, ThemeToggle } from '@/components/ui'
import { cn } from '@/lib/utils'
import { DigiresLogo } from './digires-logo'

interface MarketingShellProps {
  children: ReactNode
  className?: string
}

const primaryNav = [
  { href: '/demos', label: 'Demo sites' },
  { href: '/about', label: 'About' },
]

const footerColumns = [
  {
    title: 'Platform',
    links: [
      { href: '/demos', label: 'Demo sites' },
      { href: '/auth/register', label: 'Get started' },
    ],
  },
  {
    title: 'Resources',
    links: [
      { href: '/about', label: 'Project overview' },
      { href: '/auth/login', label: 'Sign in' },
    ],
  },
  {
    title: 'Legal',
    links: [
      { href: '/about', label: 'Privacy' },
      { href: '/about', label: 'Terms' },
      { href: '/about', label: 'Funding' },
    ],
  },
]

export function MarketingShell({ children, className }: MarketingShellProps) {
  return (
    <div
      data-testid="marketing-shell"
      className={cn(
        'relative min-h-screen overflow-hidden bg-(--surface-canvas) text-(--text-default) transition-colors duration-300',
        className,
      )}
    >
      <div
        aria-hidden="true"
        className="pointer-events-none fixed inset-0 z-0 bg-[radial-gradient(circle_at_16%_8%,color-mix(in_srgb,var(--interactive-primary-bg)_12%,transparent),transparent_28%),radial-gradient(circle_at_84%_18%,color-mix(in_srgb,var(--info-solid)_10%,transparent),transparent_28%),linear-gradient(180deg,var(--surface-canvas)_0%,var(--surface-default)_100%)]"
      />
      <div className="relative z-10 flex min-h-screen flex-col">
        <header className="sticky top-0 z-50 px-5 pt-2 md:px-8" role="banner">
          <div className="mx-auto flex max-w-[1500px] items-center justify-between gap-6 border-b border-(--border-subtle) bg-(--surface-canvas) px-0 py-2">
            <Link href="/" className="flex items-center gap-3 rounded-lg transition-opacity hover:opacity-90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background">
              <DigiresLogo variant="lockup" size="lg" />
              <Separator orientation="vertical" className="hidden h-5 md:block" />
              <Text size="sm" tone="soft" className="hidden whitespace-nowrap md:block">District flexibility platform</Text>
            </Link>

            <nav className="hidden items-center gap-1 lg:flex" aria-label="Site navigation">
              {primaryNav.map((item) => (
                <Button
                  key={item.href}
                  asChild
                  variant="ghost"
                  size="sm"
                  className="rounded-full border-none bg-transparent px-4 text-[0.95rem] hover:bg-(--interactive-ghost-hover)"
                >
                  <Link href={item.href}>{item.label}</Link>
                </Button>
              ))}
            </nav>

            <div className="flex items-center gap-2">
              <div className="hidden items-center gap-2 md:flex">
                <ThemeToggle className="px-3" />
              </div>
              <Button
                asChild
                variant="ghost"
                size="sm"
                className="hidden rounded-full border-none bg-transparent px-4 md:inline-flex"
              >
                <Link href="/auth/login">Sign in</Link>
              </Button>
              <Button asChild size="sm" className="rounded-full px-5">
                <Link href="/auth/register">
                  Get started
                  <ArrowRight size={14} />
                </Link>
              </Button>
            </div>
          </div>

          <nav className="mt-3 flex items-center gap-2 overflow-x-auto lg:hidden" aria-label="Mobile site navigation">
            {primaryNav.map((item) => (
              <Button
                key={item.href}
                asChild
                variant="ghost"
                size="sm"
                className="shrink-0 rounded-full border-none bg-transparent px-4 text-[0.92rem]"
              >
                <Link href={item.href}>{item.label}</Link>
              </Button>
            ))}
          </nav>
        </header>

        <main className="relative z-10 flex-1">{children}</main>

        <footer className="relative z-10 px-5 pb-10 pt-20 md:px-8">
          <div className="mx-auto max-w-[1500px] space-y-10 border-t border-(--border-subtle) pt-10">
            <div className="grid gap-10 lg:grid-cols-[1.1fr_0.9fr]">
              <div className="space-y-5">
                <div className="space-y-2">
                  <DigiresLogo variant="lockup" size="lg" />
                  <Text size="sm" tone="soft">
                    EU-funded flexibility orchestration for district-scale planning.
                  </Text>
                </div>

                <Text size="sm" tone="soft" className="max-w-xl leading-relaxed">
                  DigiRES turns site intake, asset composition, and market-readiness into one continuous operating
                  surface for planners, operators, and portfolio teams.
                </Text>

                <div className="flex flex-wrap gap-3">
                  <Badge variant="brand" mono>
                    CETP-2023-00493
                  </Badge>
                  <Badge variant="neutral" mono>
                    NL · SE · BE
                  </Badge>
                </div>

                <div className="flex flex-wrap gap-3">
                  <Button asChild size="sm" className="rounded-full px-5">
                    <Link href="/auth/register">
                      Launch dashboard
                      <ArrowRight size={14} />
                    </Link>
                  </Button>
                </div>
              </div>

              <div className="grid gap-8 sm:grid-cols-3">
                {footerColumns.map((column) => (
                  <div key={column.title} className="space-y-4">
                    <Text variant="eyebrow" tone="muted">
                      {column.title}
                    </Text>
                    <div className="space-y-2.5">
                      {column.links.map((link) => (
                        <div key={link.label}>
                          <Link href={link.href} className="rounded-sm text-sm text-(--text-soft) transition-colors hover:text-(--text-default) focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                            {link.label}
                          </Link>
                        </div>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </div>

            <Separator />
            <div className="flex flex-col gap-3 text-sm text-(--text-soft) md:flex-row md:items-center md:justify-between">
              <Text size="sm" tone="soft">© DigiRES 2026</Text>
              <div className="flex flex-wrap gap-3">
                <Text as="span" size="sm" tone="soft">Built for district-scale flexibility delivery</Text>
                <Text as="span" size="sm" tone="soft">Open collaboration</Text>
                <Text as="span" size="sm" tone="soft">Theme-aware marketing shell</Text>
              </div>
            </div>
          </div>
        </footer>
      </div>
    </div>
  );
}
