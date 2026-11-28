"use client";
import React, { useId, forwardRef } from "react";
import { cn } from "@/lib/utils";

export interface GradientMeshFxProps extends React.HTMLAttributes<HTMLDivElement> {
  colors?: string[];
  speed?: number;
  blur?: number;
  children?: React.ReactNode;
  reducedMotion?: boolean | "auto";
}

const DEFAULT_COLORS = ["#22c55e", "#06b6d4", "#8b5cf6", "#f97316", "#3b82f6"];

const GradientMeshFx = forwardRef<HTMLDivElement, GradientMeshFxProps>(
  (
    {
      colors = DEFAULT_COLORS,
      speed = 1,
      blur = 80,
      children,
      className,
      style,
      reducedMotion = "auto",
      ...rest
    },
    ref,
  ) => {
    const rawId = useId().replace(/:/g, "");

    // We check reducedMotion purely in CSS via the @media rule baked into the style tag.
    // For the JS "true" override we disable animation via animationName.
    const forceReduce = reducedMotion === true;

    const palette = [...colors];
    while (palette.length < 5) palette.push(...colors);

    const blobs = [
      { color: palette[0], left: "10%",  top: "20%", width: "60%", height: "50%", dur: 8  / speed },
      { color: palette[1], left: "50%",  top: "10%", width: "50%", height: "60%", dur: 10 / speed },
      { color: palette[2], left: "20%",  top: "50%", width: "70%", height: "50%", dur: 12 / speed },
      { color: palette[3], left: "60%",  top: "40%", width: "40%", height: "60%", dur: 9  / speed },
      { color: palette[4], left: "30%",  top: "70%", width: "50%", height: "40%", dur: 11 / speed },
    ];

    const keyframesCSS = blobs
      .map(
        (_, i) => `
      @keyframes mesh-${rawId}-${i} {
        0%,100% { transform: translate(0,0) scale(1); }
        25%  { transform: translate(${i % 2 === 0 ? 30 : -25}px, ${i % 2 === 0 ? -20 : 30}px) scale(${i % 2 === 0 ? 1.05 : 1.08}); }
        50%  { transform: translate(${i % 2 === 0 ? -10 : 15}px, ${i % 2 === 0 ? 25 : -10}px) scale(${i % 2 === 0 ? 0.97 : 0.95}); }
        75%  { transform: translate(${i % 2 === 0 ? 15 : -20}px, ${i % 2 === 0 ? -10 : 20}px) scale(${i % 2 === 0 ? 1.02 : 1.03}); }
      }
      @media (prefers-reduced-motion: reduce) {
        .mesh-blob-${rawId}-${i} { animation: none !important; }
      }
    `,
      )
      .join("\n");

    return (
      <div
        ref={ref}
        data-slot="gradient-mesh-fx"
        className={cn("relative overflow-hidden", className)}
        style={{ background: "var(--page-bg)", ...style }}
        {...rest}
      >
        <style>{keyframesCSS}</style>

        {/* Blur layer with animated blobs */}
        <div
          className="absolute inset-0"
          style={{ filter: `blur(${blur}px)` }}
          aria-hidden="true"
        >
          {blobs.map((blob, i) => (
            <div
              key={i}
              className={`mesh-blob-${rawId}-${i}`}
              style={{
                position: "absolute",
                left: blob.left,
                top: blob.top,
                width: blob.width,
                height: blob.height,
                borderRadius: "50%",
                background: blob.color,
                opacity: 0.7,
                animationName: forceReduce ? "none" : `mesh-${rawId}-${i}`,
                animationDuration: `${blob.dur}s`,
                animationTimingFunction: "ease-in-out",
                animationIterationCount: "infinite",
                willChange: "transform",
              }}
            />
          ))}
        </div>

        {children && <div className="relative z-10">{children}</div>}
      </div>
    );
  },
);
GradientMeshFx.displayName = "GradientMeshFx";
export { GradientMeshFx };
