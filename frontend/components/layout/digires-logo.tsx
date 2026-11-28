import { cn } from '@/lib/utils'
import { DIGIRES_LOCKUP_RATIO, DIGIRES_WORDMARK_RATIO, DigiresLockupArt, DigiresMarkArt, DigiresWordmarkArt } from './digires-logo-art'

/**
 * DigiRES brand logo (designer artwork in `public/brand/digires*.svg`, inlined via `digires-logo-art`).
 *
 * The symbol and the green "RES" keep their brand greens in both themes; the ink "Digi" is
 * `currentColor` (defaults to `--text-default`), so the lockup reads on light and dark surfaces.
 * `tone="mono"` paints every shape in `currentColor` (print, embossing, on a brand-green fill).
 */

type LogoSize = 'sm' | 'md' | 'lg' | 'xl'

/** Height of the logo in px (the mark is square; the lockup is this tall). */
const SIZES: Record<LogoSize, number> = { sm: 20, md: 24, lg: 32, xl: 44 }

export interface DigiresLogoProps {
  /** `mark` = symbol only (collapsed rails, favicons); `wordmark` = "DigiRES" text only (expanded sidebar); `lockup` = both. */
  variant?: 'mark' | 'wordmark' | 'lockup'
  /** Preset, or the height in px. */
  size?: LogoSize | number
  /** `brand` = brand greens + ink wordmark; `mono` = single colour from `currentColor`. */
  tone?: 'brand' | 'mono'
  /** Accessible name; pass `null` when a parent control already names the logo. */
  label?: string | null
  className?: string
}

export function DigiresLogo({
  variant = 'lockup',
  size = 'md',
  tone = 'brand',
  label = 'DigiRES',
  className,
}: DigiresLogoProps) {
  const px = typeof size === 'number' ? size : SIZES[size]
  const a11y = label ? { role: 'img' as const, 'aria-label': label } : { 'aria-hidden': true as const }
  // Size via style so parent `[&_svg]:size-*` rules (e.g. inside Button) cannot shrink the art.
  const art = cn('shrink-0', tone === 'mono' && '[&_path]:fill-current')

  return (
    <span {...a11y} className={cn('inline-flex shrink-0 items-center text-(--text-default)', className)}>
      {variant === 'mark' ? (
        <DigiresMarkArt className={art} style={{ width: px, height: px }} />
      ) : variant === 'wordmark' ? (
        <DigiresWordmarkArt className={art} style={{ height: px, width: Math.round(px * DIGIRES_WORDMARK_RATIO) }} />
      ) : (
        <DigiresLockupArt className={art} style={{ height: px, width: Math.round(px * DIGIRES_LOCKUP_RATIO) }} />
      )}
    </span>
  )
}
