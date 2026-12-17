import { forwardRef } from 'react'
import NextLink, { type LinkProps as NextLinkProps } from 'next/link'
import { cva, type VariantProps } from 'class-variance-authority'
import { ArrowRight, ArrowUpRight, ExternalLink } from '@/components/ui/solar-icons'
import { cn } from '@/lib/utils'

/**
 * Link — Next.js link with the DS text-link treatment.
 *
 * Hover / keyboard-focus motion is picked with `animation` (CSS transitions only,
 * reduced-motion users get the static end state):
 *  - `default` / `grow` — underline grows from the left
 *  - `slide` — underline slides in from the left and exits to the right
 *  - `center` — underline grows from the centre
 *  - `highlight` — a soft `--accent-surface` background sweeps in behind the text
 *  - `arrow` — trailing ArrowRight (ArrowUpRight when external) nudges forward
 *  - `none` — colour change only
 * External links open in a new tab and show an icon that nudges up-right.
 *
 * @example
 * <Link href="/dashboard">Dashboard</Link>
 * <Link href="https://example.com">External site</Link>
 * <Link href="/docs" variant="subtle">Documentation</Link>
 */

const linkVariants = cva(
  'group/link inline-flex items-center gap-1 rounded-xs transition-colors duration-200 ease-[cubic-bezier(0.22,1,0.36,1)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background',
  {
    variants: {
      variant: {
        default: 'text-(--accent-text)',
        subtle: 'text-(--text-soft) hover:text-(--text-default) focus-visible:text-(--text-default)',
        muted: 'text-(--text-muted) hover:text-(--text-soft) focus-visible:text-(--text-soft)',
      },
      size: {
        sm: 'text-sm',
        md: 'text-sm',
        lg: 'text-lg',
      },
    },
    defaultVariants: {
      variant: 'default',
      size: 'md',
    },
  }
)

/** Underline drawn as a 1px currentColor gradient growing from the left. */
const UNDERLINE_GROW =
  'bg-[linear-gradient(currentColor,currentColor)] bg-no-repeat bg-left-bottom bg-[length:0%_1px] pb-px ' +
  'transition-[background-size] duration-200 ease-[cubic-bezier(0.22,1,0.36,1)] ' +
  'group-hover/link:bg-[length:100%_1px] group-focus-visible/link:bg-[length:100%_1px] ' +
  'motion-reduce:transition-none motion-reduce:bg-[length:100%_1px]'

/** Underline drawn as a 1px currentColor gradient growing symmetrically from the center. */
const UNDERLINE_CENTER =
  'bg-[linear-gradient(currentColor,currentColor)] bg-no-repeat bg-bottom bg-[length:0%_1px] pb-px ' +
  'transition-[background-size] duration-200 ease-[cubic-bezier(0.22,1,0.36,1)] ' +
  'group-hover/link:bg-[length:100%_1px] group-focus-visible/link:bg-[length:100%_1px] ' +
  'motion-reduce:transition-none motion-reduce:bg-[length:100%_1px]'

/** Underline that slides in from left on enter, and exits to the right on leave. */
const UNDERLINE_SLIDE =
  'relative pb-px after:pointer-events-none after:absolute after:bottom-0 after:left-0 after:h-px after:w-full after:bg-current ' +
  'after:origin-bottom-right after:scale-x-0 ' +
  'group-hover/link:after:origin-bottom-left group-hover/link:after:scale-x-100 ' +
  'group-focus-visible/link:after:origin-bottom-left group-focus-visible/link:after:scale-x-100 ' +
  'after:transition-transform after:duration-250 after:ease-[cubic-bezier(0.22,1,0.36,1)] ' +
  'motion-reduce:after:transition-none motion-reduce:after:scale-x-100 motion-reduce:after:origin-bottom-left'

/** Soft background sweep behind the text using --accent-surface token. */
const HIGHLIGHT_SWEEP =
  'bg-[linear-gradient(var(--accent-surface),var(--accent-surface))] bg-no-repeat bg-left-center bg-[length:0%_100%] rounded-xs px-1 -mx-1 ' +
  'transition-[background-size] duration-200 ease-[cubic-bezier(0.22,1,0.36,1)] ' +
  'group-hover/link:bg-[length:100%_100%] group-focus-visible/link:bg-[length:100%_100%] ' +
  'motion-reduce:transition-none motion-reduce:bg-[length:100%_100%]'

export type LinkAnimation = 'default' | 'grow' | 'slide' | 'center' | 'highlight' | 'arrow' | 'none'

export interface LinkProps
  extends Omit<React.AnchorHTMLAttributes<HTMLAnchorElement>, 'href'>,
    Omit<NextLinkProps, 'as' | 'passHref' | 'legacyBehavior' | 'href'>,
    VariantProps<typeof linkVariants> {
  href?: NextLinkProps['href']
  /** Is external link (opens in new tab) */
  external?: boolean
  /** Show external icon (default true for external links, ignored if animation="arrow") */
  showExternalIcon?: boolean
  /** Hover / focus animation style */
  animation?: LinkAnimation
  /** Color variant */
  variant?: 'default' | 'subtle' | 'muted'
  /** Text size */
  size?: 'sm' | 'md' | 'lg'
}

export const Link = forwardRef<HTMLAnchorElement, LinkProps>(
  (
    {
      href,
      external = false,
      showExternalIcon = true,
      animation = 'default',
      variant,
      size,
      className,
      children,
      ...props
    },
    ref
  ) => {
    const isExternal = external || (typeof href === 'string' && href.startsWith('http'))

    const externalProps = isExternal
      ? {
          target: '_blank',
          rel: 'noopener noreferrer',
        }
      : {}

    const anim = animation === 'default' ? 'grow' : animation

    let textAnimClass = ''
    if (anim === 'grow') {
      textAnimClass = UNDERLINE_GROW
    } else if (anim === 'center') {
      textAnimClass = UNDERLINE_CENTER
    } else if (anim === 'slide') {
      textAnimClass = UNDERLINE_SLIDE
    } else if (anim === 'highlight') {
      textAnimClass = HIGHLIGHT_SWEEP
    }

    let icon: React.ReactNode = null
    if (anim === 'arrow') {
      if (isExternal) {
        icon = (
          <ArrowUpRight
            className="size-3.5 shrink-0 transition-transform duration-200 ease-[cubic-bezier(0.22,1,0.36,1)] group-hover/link:-translate-y-0.5 group-hover/link:translate-x-0.5 group-focus-visible/link:-translate-y-0.5 group-focus-visible/link:translate-x-0.5 motion-reduce:transition-none motion-reduce:transform-none"
            aria-hidden="true"
          />
        )
      } else {
        icon = (
          <ArrowRight
            className="size-3.5 shrink-0 transition-transform duration-200 ease-[cubic-bezier(0.22,1,0.36,1)] group-hover/link:translate-x-1 group-focus-visible/link:translate-x-1 motion-reduce:transition-none motion-reduce:transform-none"
            aria-hidden="true"
          />
        )
      }
    } else if (isExternal && showExternalIcon) {
      icon = (
        <ExternalLink
          className="size-3 shrink-0 transition-transform duration-200 ease-[cubic-bezier(0.22,1,0.36,1)] group-hover/link:-translate-y-0.5 group-hover/link:translate-x-0.5 group-focus-visible/link:-translate-y-0.5 group-focus-visible/link:translate-x-0.5 motion-reduce:transition-none motion-reduce:transform-none"
          aria-hidden="true"
        />
      )
    }

    // Animation classes use `group-hover/link:` variants, which only match descendants of the
    // anchor, so the text always sits in its own span (the anchor itself is the group).
    const content = (
      <>
        {textAnimClass ? (
          <span data-slot="link-label" className={cn('inline-flex items-center gap-1', textAnimClass)}>{children}</span>
        ) : (
          children
        )}
        {icon}
      </>
    )

    const classes = cn(linkVariants({ variant, size }), className)

    if (!href) {
      return (
        <a ref={ref} className={classes} {...props}>
          {content}
        </a>
      )
    }

    return (
      <NextLink
        ref={ref}
        href={href}
        className={classes}
        {...externalProps}
        {...props}
      >
        {content}
      </NextLink>
    )
  }
)

Link.displayName = 'Link'
