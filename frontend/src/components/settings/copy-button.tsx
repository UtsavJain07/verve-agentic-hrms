"use client";

import { useEffect, useState, type RefObject } from "react";
import { Check, Copy } from "lucide-react";

import { Button } from "@/components/ui/button";

/** How long "Copied" stays on the button. */
const COPIED_MS = 2_000;

type CopyState = "idle" | "copied" | "failed";

interface CopyButtonProps {
  /** Read when the button is pressed, so a value that is cleared is never kept here. */
  text: () => string;
  /** What is copied, said to screen readers after "Copy": "the MCP URL". */
  what: string;
  /** Focus moves here when copying fails, so the text can be selected by hand. */
  fallbackFocus?: RefObject<HTMLInputElement | HTMLElement | null>;
  testId?: string;
}

/**
 * Copies a value to the clipboard and says so: "Copied" on the button and
 * through a live region for screen readers. When the browser refuses, it
 * says how to copy by hand instead.
 */
export function CopyButton({ text, what, fallbackFocus, testId }: CopyButtonProps) {
  const [state, setState] = useState<CopyState>("idle");

  useEffect(() => {
    if (state !== "copied") {
      return;
    }
    const timer = window.setTimeout(() => setState("idle"), COPIED_MS);
    return () => window.clearTimeout(timer);
  }, [state]);

  async function copy() {
    try {
      await navigator.clipboard.writeText(text());
      setState("copied");
    } catch {
      setState("failed");
      const target = fallbackFocus?.current;
      target?.focus();
      if (target instanceof HTMLInputElement) {
        target.select();
      }
    }
  }

  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <Button type="button" variant="secondary" size="sm" data-testid={testId} onClick={() => void copy()}>
        {state === "copied" ? <Check aria-hidden className="text-jade" /> : <Copy aria-hidden />}
        {state === "copied" ? "Copied" : "Copy"} <span className="sr-only">{what}</span>
      </Button>
      <span role="status" aria-live="polite" className={state === "failed" ? "text-sm text-fg-muted" : "sr-only"}>
        {state === "copied" ? "Copied" : state === "failed" ? "The browser did not allow copying: select the text and copy it yourself." : ""}
      </span>
    </span>
  );
}
