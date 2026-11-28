"use client";
import React, { useEffect, useRef, forwardRef } from "react";
import { cn } from "@/lib/utils";

export interface ParticlesFxProps extends React.HTMLAttributes<HTMLDivElement> {
  count?: number;
  color?: string;
  connections?: boolean;
  maxDistance?: number;
  mouseRepel?: boolean;
  repelRadius?: number;
  speed?: number;
  children?: React.ReactNode;
  reducedMotion?: boolean | "auto";
}

interface Particle {
  x: number;
  y: number;
  vx: number;
  vy: number;
  r: number;
  opacity: number;
}

const ParticlesFx = forwardRef<HTMLDivElement, ParticlesFxProps>(
  (
    {
      count = 60,
      color = "#22c55e",
      connections = true,
      maxDistance = 120,
      mouseRepel = true,
      repelRadius = 100,
      speed = 1,
      children,
      className,
      style,
      reducedMotion = "auto",
      ...rest
    },
    ref,
  ) => {
    const canvasRef = useRef<HTMLCanvasElement>(null);
    const rafRef = useRef<number>(0);
    const visibleRef = useRef<boolean>(true);
    const particlesRef = useRef<Particle[]>([]);
    const mouseRef = useRef<{ x: number; y: number } | null>(null);

    useEffect(() => {
      const canvas = canvasRef.current;
      if (!canvas) return;

      const shouldReduce =
        reducedMotion === true ||
        (reducedMotion === "auto" &&
          typeof window !== "undefined" &&
          window.matchMedia("(prefers-reduced-motion: reduce)").matches);

      const ctx = canvas.getContext("2d");
      if (!ctx) return;

      const initParticles = (w: number, h: number) => {
        particlesRef.current = Array.from({ length: count }, () => ({
          x: Math.random() * w,
          y: Math.random() * h,
          vx: (Math.random() - 0.5) * speed * 0.5,
          vy: (Math.random() - 0.5) * speed * 0.5,
          r: 1 + Math.random() * 2,
          opacity: 0.4 + Math.random() * 0.6,
        }));
      };

      const io = new IntersectionObserver(
        ([entry]) => {
          visibleRef.current = entry.isIntersecting;
        },
        { threshold: 0 },
      );
      io.observe(canvas);

      const ro = new ResizeObserver(() => {
        const parent = canvas.parentElement;
        if (!parent) return;
        const dpr = window.devicePixelRatio || 1;
        canvas.width = parent.clientWidth * dpr;
        canvas.height = parent.clientHeight * dpr;
        canvas.style.width = `${parent.clientWidth}px`;
        canvas.style.height = `${parent.clientHeight}px`;
        ctx.scale(dpr, dpr);
        initParticles(parent.clientWidth, parent.clientHeight);
      });
      if (canvas.parentElement) {
        ro.observe(canvas.parentElement);
        const parent = canvas.parentElement;
        const dpr = window.devicePixelRatio || 1;
        canvas.width = parent.clientWidth * dpr;
        canvas.height = parent.clientHeight * dpr;
        canvas.style.width = `${parent.clientWidth}px`;
        canvas.style.height = `${parent.clientHeight}px`;
        ctx.scale(dpr, dpr);
        initParticles(parent.clientWidth, parent.clientHeight);
      }

      const handleMouseMove = (e: MouseEvent) => {
        const rect = canvas.getBoundingClientRect();
        mouseRef.current = { x: e.clientX - rect.left, y: e.clientY - rect.top };
      };
      const handleMouseLeave = () => {
        mouseRef.current = null;
      };
      canvas.parentElement?.addEventListener("mousemove", handleMouseMove, { passive: true });
      canvas.parentElement?.addEventListener("mouseleave", handleMouseLeave);

      // Parse color for rgba usage
      const hexToRgb = (hex: string) => {
        const shorthand = /^#?([a-f\d])([a-f\d])([a-f\d])$/i;
        const full = hex.replace(shorthand, (_, r, g, b) => r + r + g + g + b + b);
        const result = /^#?([a-f\d]{2})([a-f\d]{2})([a-f\d]{2})$/i.exec(full);
        return result
          ? {
              r: parseInt(result[1], 16),
              g: parseInt(result[2], 16),
              b: parseInt(result[3], 16),
            }
          : { r: 34, g: 197, b: 94 };
      };
      const rgb = hexToRgb(color);

      const draw = () => {
        rafRef.current = requestAnimationFrame(draw);
        if (!visibleRef.current) return;

        const w = canvas.clientWidth || canvas.width;
        const h = canvas.clientHeight || canvas.height;
        if (w === 0 || h === 0) return;

        ctx.clearRect(0, 0, w, h);

        const particles = particlesRef.current;
        const mouse = mouseRef.current;
        const maxConnPerParticle = 5;

        // Update + draw particles
        particles.forEach((p) => {
          if (!shouldReduce) {
            p.x += p.vx;
            p.y += p.vy;

            // Bounce
            if (p.x < 0 || p.x > w) p.vx *= -1;
            if (p.y < 0 || p.y > h) p.vy *= -1;
            p.x = Math.max(0, Math.min(w, p.x));
            p.y = Math.max(0, Math.min(h, p.y));

            // Mouse repulsion
            if (mouseRepel && mouse) {
              const dx = p.x - mouse.x;
              const dy = p.y - mouse.y;
              const dist = Math.sqrt(dx * dx + dy * dy);
              if (dist < repelRadius && dist > 0) {
                const force = ((repelRadius - dist) / repelRadius) * 0.8;
                p.vx += (dx / dist) * force;
                p.vy += (dy / dist) * force;
                // Clamp velocity
                const maxV = 3 * speed;
                const currentSpeed = Math.sqrt(p.vx * p.vx + p.vy * p.vy);
                if (currentSpeed > maxV) {
                  p.vx = (p.vx / currentSpeed) * maxV;
                  p.vy = (p.vy / currentSpeed) * maxV;
                }
              }
            }
          }

          // Draw particle
          ctx.beginPath();
          ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2);
          ctx.fillStyle = `rgba(${rgb.r},${rgb.g},${rgb.b},${p.opacity})`;
          ctx.fill();
        });

        // Draw connections
        if (connections && !shouldReduce) {
          for (let i = 0; i < particles.length; i++) {
            let connCount = 0;
            for (let j = i + 1; j < particles.length; j++) {
              if (connCount >= maxConnPerParticle) break;
              const dx = particles[i].x - particles[j].x;
              const dy = particles[i].y - particles[j].y;
              const dist = Math.sqrt(dx * dx + dy * dy);
              if (dist < maxDistance) {
                const lineOpacity = (1 - dist / maxDistance) * 0.4;
                ctx.beginPath();
                ctx.moveTo(particles[i].x, particles[i].y);
                ctx.lineTo(particles[j].x, particles[j].y);
                ctx.strokeStyle = `rgba(${rgb.r},${rgb.g},${rgb.b},${lineOpacity})`;
                ctx.lineWidth = 0.5;
                ctx.stroke();
                connCount++;
              }
            }
          }
        }
      };

      rafRef.current = requestAnimationFrame(draw);

      return () => {
        cancelAnimationFrame(rafRef.current);
        ro.disconnect();
        io.disconnect();
        canvas.parentElement?.removeEventListener("mousemove", handleMouseMove);
        canvas.parentElement?.removeEventListener("mouseleave", handleMouseLeave);
      };
    }, [count, color, connections, maxDistance, mouseRepel, repelRadius, speed, reducedMotion]);

    return (
      <div
        ref={ref}
        data-slot="particles-fx"
        className={cn("relative overflow-hidden", className)}
        style={style}
        {...rest}
      >
        <canvas
          ref={canvasRef}
          className="absolute inset-0 pointer-events-none"
          aria-hidden="true"
          style={{ width: "100%", height: "100%" }}
        />
        {children && <div className="relative z-10">{children}</div>}
      </div>
    );
  },
);
ParticlesFx.displayName = "ParticlesFx";
export { ParticlesFx };
