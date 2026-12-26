"use client";

import { useEffect, useState } from "react";
import { Check, Copy } from "lucide-react";

import { Button } from "@/components/ui/button";

/** How long "Copied" stays on the button. */
const COPIED_MS = 2000;

type CopyState = "idle" | "copied" | "failed";

/** Copies the statement as the API sent it (not the laid-out text), and says so for two seconds. */
export function CopyButton({ text }: { text: string }) {
  const [state, setState] = useState<CopyState>("idle");

  useEffect(() => {
    if (state === "idle") {
      return;
    }
    const timer = window.setTimeout(() => setState("idle"), COPIED_MS);
    return () => window.clearTimeout(timer);
  }, [state]);

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setState("copied");
    } catch {
      setState("failed");
    }
  }

  return (
    <div className="flex items-center gap-2">
      <Button type="button" variant="secondary" size="sm" onClick={() => void copy()} data-testid="sql-copy">
        {state === "copied" ? <Check aria-hidden className="text-jade" /> : <Copy aria-hidden />}
        {state === "copied" ? "Copied" : "Copy"}
      </Button>
      <span role="status" className="text-sm text-fg-muted">
        {state === "failed" ? "Copying is blocked here: select the text instead." : state === "copied" ? <span className="sr-only">SQL copied</span> : null}
      </span>
    </div>
  );
}
