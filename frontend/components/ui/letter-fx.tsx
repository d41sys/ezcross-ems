"use client";
import React, { useState, useRef, useCallback, useEffect, forwardRef, type ReactNode } from "react";
import { cn } from "@/lib/utils";

const defaultCharset = ["X", "$", "@", "a", "H", "z", "o", "0", "y", "#", "?", "*", "0", "1", "+"];

function getRandomCharacter(charset: string[]): string {
  return charset[Math.floor(Math.random() * charset.length)];
}

function createEventHandler(
  originalText: string,
  setText: React.Dispatch<React.SetStateAction<string>>,
  inProgress: boolean,
  setInProgress: React.Dispatch<React.SetStateAction<boolean>>,
  speed: "fast" | "medium" | "slow",
  charset: string[],
  setHasAnimated?: React.Dispatch<React.SetStateAction<boolean>>,
) {
  const speedSettings = {
    fast:   { BASE_DELAY: 10,  REVEAL_DELAY: 10,  INITIAL_RANDOM_DURATION: 100 },
    medium: { BASE_DELAY: 30,  REVEAL_DELAY: 30,  INITIAL_RANDOM_DURATION: 300 },
    slow:   { BASE_DELAY: 60,  REVEAL_DELAY: 60,  INITIAL_RANDOM_DURATION: 600 },
  };
  const { BASE_DELAY, REVEAL_DELAY, INITIAL_RANDOM_DURATION } = speedSettings[speed];
  const generateRandom = () =>
    originalText.split("").map((c) => (c === " " ? " " : getRandomCharacter(charset))).join("");

  return async () => {
    if (inProgress) return;
    setInProgress(true);
    let rand = generateRandom();
    const end = Date.now() + INITIAL_RANDOM_DURATION;
    while (Date.now() < end) {
      setText(rand);
      await new Promise((r) => setTimeout(r, BASE_DELAY));
      rand = generateRandom();
    }
    for (let i = 0; i < originalText.length; i++) {
      await new Promise((r) => setTimeout(r, REVEAL_DELAY));
      setText(`${originalText.substring(0, i + 1)}${rand.substring(i + 1)}`);
    }
    setInProgress(false);
    setHasAnimated?.(true);
  };
}

type LetterFxProps = {
  children: ReactNode;
  trigger?: "hover" | "instant" | "custom";
  speed?: "fast" | "medium" | "slow";
  charset?: string[];
  onTrigger?: (triggerFn: () => void) => void;
  className?: string;
  style?: React.CSSProperties;
};

const LetterFx = forwardRef<HTMLSpanElement, LetterFxProps>(
  (
    {
      children,
      trigger = "hover",
      speed = "medium",
      charset = defaultCharset,
      onTrigger,
      className,
      style,
    },
    ref,
  ) => {
    const [text, setText] = useState<string>(typeof children === "string" ? children : "");
    const [inProgress, setInProgress] = useState(false);
    const [hasAnimated, setHasAnimated] = useState(false);
    const originalText = useRef<string>(typeof children === "string" ? children : "");

    const eventHandler = useCallback(() => {
      createEventHandler(
        originalText.current,
        setText,
        inProgress,
        setInProgress,
        speed,
        charset,
        trigger === "instant" ? setHasAnimated : undefined,
      )();
    }, [inProgress, speed, charset, trigger]);

    const [prevChildren, setPrevChildren] = useState(children);
    if (typeof children === "string" && prevChildren !== children) {
      setPrevChildren(children);
      setText(children);
    }

    useEffect(() => {
      if (typeof children === "string") {
        originalText.current = children;
        if (trigger === "instant" && !hasAnimated) {
          const timer = window.setTimeout(eventHandler, 0);
          return () => window.clearTimeout(timer);
        }
      }
    }, [children, trigger, eventHandler, hasAnimated]);

    useEffect(() => {
      if (trigger === "custom" && onTrigger) onTrigger(eventHandler);
    }, [trigger, onTrigger, eventHandler]);

    return (
      <span
        ref={ref}
        className={cn(className)}
        style={style}
        onMouseOver={trigger === "hover" ? eventHandler : undefined}
      >
        {text}
      </span>
    );
  },
);
LetterFx.displayName = "LetterFx";
export { LetterFx };
export type { LetterFxProps };
