"use client";

import { useId } from "react";
import { useQuery } from "@tanstack/react-query";
import { Sparkles } from "lucide-react";

import { suggestionsOptions } from "@/lib/copilot/queries";

interface SuggestionsProps {
  /** The page the asker is on (a path), which decides what is suggested. */
  page: string;
  disabled: boolean;
  onPick: (message: string) => void;
}

/**
 * Where to start a new conversation: up to four prompts that fit the
 * asker's role and the page they are on. Picking one sends it. Nothing shows
 * while they load or if they cannot be read: the message box works anyway.
 */
export function Suggestions({ page, disabled, onPick }: SuggestionsProps) {
  const suggestions = useQuery(suggestionsOptions(page));
  const headingId = useId();
  const prompts = suggestions.data?.prompts ?? [];
  if (prompts.length === 0) {
    return null;
  }
  return (
    <div data-testid="vera-suggestions" className="flex flex-col gap-2">
      <p id={headingId} className="flex items-center gap-1.5 text-sm text-fg-muted">
        <Sparkles aria-hidden className="size-3.5 text-lapis" />
        Try asking
      </p>
      <ul aria-labelledby={headingId} className="flex flex-wrap gap-2">
        {prompts.map((prompt) => (
          <li key={prompt.message}>
            <button
              type="button"
              disabled={disabled}
              onClick={() => onPick(prompt.message)}
              className="rounded-chip border border-grout-strong bg-surface-1 px-3 py-1.5 text-left text-sm text-fg transition-colors duration-hover hover:border-lapis/50 hover:bg-lapis/10 disabled:opacity-50"
            >
              {prompt.label}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
