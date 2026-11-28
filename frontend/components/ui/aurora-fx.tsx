"use client"
import React, { forwardRef, useMemo } from "react"
import { cn } from "@/lib/utils"

export interface AuroraFxProps extends React.HTMLAttributes<HTMLDivElement> {
  colors?: string[]
  speed?: number
  intensity?: number
  background?: string
  bandCount?: number
  children?: React.ReactNode
  reducedMotion?: boolean | "auto"
}

const DEFAULT_COLORS = ["#22c55e", "#06b6d4", "#8b5cf6", "#3b82f6"]

const BLOB_CONFIGS = [
  { top: "-15%", left: "5%",  width: "55%", height: "70%", delay: "0s"   },
  { top: "10%",  left: "50%", width: "45%", height: "60%", delay: "-3s"  },
  { top: "30%",  left: "20%", width: "50%", height: "55%", delay: "-6s"  },
  { top: "-5%",  left: "65%", width: "40%", height: "50%", delay: "-9s"  },
  { top: "40%",  left: "5%",  width: "35%", height: "45%", delay: "-12s" },
]

const AuroraFx = forwardRef<HTMLDivElement, AuroraFxProps>(
  (
    {
      colors = DEFAULT_COLORS,
      speed = 1,
      intensity = 1,
      background = "var(--page-bg)",
      bandCount = 4,
      children,
      className,
      style,
      reducedMotion = "auto",
      ...rest
    },
    ref,
  ) => {
    const count = Math.max(1, Math.min(bandCount, 5))
    const palette = useMemo(() => {
      const p = [...colors]
      while (p.length < count) p.push(...colors)
      return p.slice(0, count)
    }, [colors, count])

    const dur = `${8 / speed}s`

    return (
      <div
        ref={ref}
        data-slot="aurora-fx"
        className={cn("relative overflow-hidden", className)}
        style={{ background, ...style }}
        {...rest}
      >
        <style>{`
          @keyframes aurora-drift {
            0%,100% { transform: translate(0,0) scale(1); }
            33%      { transform: translate(12px,-10px) scale(1.08); }
            66%      { transform: translate(-8px,8px) scale(0.96); }
          }
        `}</style>

        {palette.map((color, i) => {
          const cfg = BLOB_CONFIGS[i]
          return (
            <div
              key={i}
              data-aurora-blob
              aria-hidden="true"
              style={{
                position: "absolute",
                top: cfg.top,
                left: cfg.left,
                width: cfg.width,
                height: cfg.height,
                borderRadius: "50%",
                background: color,
                opacity: intensity * 0.35,
                filter: "blur(40px)",
                animation: `aurora-drift ${dur} ease-in-out infinite`,
                animationDelay: cfg.delay,
                willChange: "transform",
                ...(reducedMotion === true ? { animation: "none" } : {}),
              }}
            />
          )
        })}

        {children && <div className="relative z-10">{children}</div>}
      </div>
    )
  },
)
AuroraFx.displayName = "AuroraFx"
export { AuroraFx }

