"use client"
import React, { forwardRef } from "react"
import { cn } from "@/lib/utils"

export interface CrtFxProps extends React.HTMLAttributes<HTMLDivElement> {
  scanlineOpacity?: number
  aberration?: boolean
  flicker?: boolean
  vignette?: boolean
  phosphor?: boolean
  fps?: number
  children?: React.ReactNode
  reducedMotion?: boolean | "auto"
}

const CrtFx = forwardRef<HTMLDivElement, CrtFxProps>(
  (
    {
      scanlineOpacity = 0.08,
      aberration = true,
      flicker = true,
      vignette = true,
      phosphor = true,
      children,
      className,
      style,
      reducedMotion = "auto",
      ...rest
    },
    ref,
  ) => {
    const chromaticFilter = aberration
      ? "drop-shadow(-1.5px 0 0 rgba(255,0,0,0.25)) drop-shadow(1.5px 0 0 rgba(0,180,255,0.25))"
      : undefined

    return (
      <div
        ref={ref}
        data-slot="crt-fx"
        className={cn("relative overflow-hidden", className)}
        style={style}
        {...rest}
      >
        <div className="relative z-10" style={chromaticFilter ? { filter: chromaticFilter } : undefined}>
          {children}
        </div>

        <div
          data-crt-scanlines
          aria-hidden="true"
          className="absolute inset-0 pointer-events-none z-20"
          style={{
            background: `repeating-linear-gradient(
              0deg,
              transparent 0px,
              transparent 2px,
              rgba(0,0,0,${scanlineOpacity}) 2px,
              rgba(0,0,0,${scanlineOpacity}) 3px
            )`,
          }}
        />

        {vignette && (
          <div
            data-crt-vignette
            aria-hidden="true"
            className="absolute inset-0 pointer-events-none z-20"
            style={{ background: "radial-gradient(ellipse at center, transparent 40%, rgba(0,0,0,0.5) 100%)" }}
          />
        )}

        {phosphor && (
          <div
            data-crt-phosphor
            aria-hidden="true"
            className="absolute inset-0 pointer-events-none z-20"
            style={{
              background: "rgba(0,255,128,0.015)",
              animation: flicker && reducedMotion !== true ? "crt-flicker 8s step-end infinite" : "none",
            }}
          />
        )}

        <style>{`
          @keyframes crt-flicker {
            0%,95%,100% { opacity: 1; }
            96%          { opacity: 0.97; }
            97%          { opacity: 1; }
            98%          { opacity: 0.98; }
          }
          @media (prefers-reduced-motion: reduce) {
            [data-crt-phosphor] { animation: none !important; }
          }
        `}</style>
      </div>
    )
  },
)
CrtFx.displayName = "CrtFx"
export { CrtFx }
