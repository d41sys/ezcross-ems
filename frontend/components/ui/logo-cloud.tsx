"use client"

import Image from 'next/image'
import { useState, useEffect } from 'react'
import { cn } from '@/lib/utils'
import { Link } from './link'
import { Text } from './text'
import { SlidingHighlight } from './internal/sliding-highlight'

interface LogoItem {
  name: string
  src?: string
  href?: string
}

interface LogoCloudProps {
  logos: LogoItem[]
  limit?: number
  rotationInterval?: number
  className?: string
}

function LogoItemDisplay({ logo }: { logo: LogoItem }) {
  const content = logo.src ? (
    <div className="relative h-8 w-auto min-w-[4rem] max-w-[8rem]">
      <Image
        src={logo.src}
        alt={logo.name}
        fill
        className="object-contain"
        sizes="128px"
      />
    </div>
  ) : (
    <Text
      as="span"
      size="xs"
      weight="semibold"
      tone="soft"
      className="inline-flex items-center rounded-md border border-(--border-subtle) bg-[color:color-mix(in_srgb,var(--surface-default)_82%,transparent)] px-3 py-1.5 uppercase tracking-wide"
    >
      {logo.name.slice(0, 4)}
    </Text>
  )

  const classes = cn(
    'flex items-center justify-center',
    'rounded-lg px-3 py-2 opacity-60 transition-opacity duration-200 hover:opacity-100 motion-reduce:transition-none',
    logo.href && 'cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background',
  )

  if (logo.href) {
    return (
      <Link
        data-slot="logo-item"
        href={logo.href}
        external
        showExternalIcon={false}
        aria-label={logo.name}
        className={cn(classes, '[&>span]:no-underline [&>span]:bg-none')}
      >
        {content}
      </Link>
    )
  }

  return <div data-slot="logo-item" className={classes} aria-label={logo.name}>{content}</div>
}

export function LogoCloud({ logos, limit = 6, rotationInterval = 5000, className }: LogoCloudProps) {
  const [offset, setOffset] = useState(0)

  const shouldRotate = logos.length > limit
  const visible = shouldRotate
    ? logos.slice(offset, offset + limit).concat(
        offset + limit > logos.length ? logos.slice(0, (offset + limit) % logos.length) : []
      ).slice(0, limit)
    : logos

  useEffect(() => {
    if (!shouldRotate) return
    const t = setInterval(() => {
      setOffset((o) => (o + 1) % logos.length)
    }, rotationInterval)
    return () => clearInterval(t)
  }, [shouldRotate, logos.length, rotationInterval])

  return (
    <div
      className={cn(
        'relative isolate flex flex-wrap items-center justify-center gap-4',
        className,
      )}
      role="list"
      aria-label="Partner logos"
    >
      <SlidingHighlight items="[data-slot=logo-item]" className="rounded-lg bg-(--surface-default)/54" />
      {visible.map((logo, i) => (
        <div key={`${logo.name}-${i}`} role="listitem">
          <LogoItemDisplay logo={logo} />
        </div>
      ))}
    </div>
  )
}
