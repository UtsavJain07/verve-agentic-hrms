"use client";

import { useQuery } from "@tanstack/react-query";
import { Sparkles } from "lucide-react";

import { aiModeNote, metaOptions } from "@/lib/ai/meta";

/**
 * "Demo models" or "Replayed answers" above the conversation, on a stack that
 * does not reach live models. Nothing while /meta loads, fails or says live.
 */
export function AiModeNote() {
  const { data } = useQuery(metaOptions());
  const note = data ? aiModeNote(data.ai.mode) : null;
  if (note === null) {
    return null;
  }
  return (
    <p data-testid="ai-mode-note" data-mode={data?.ai.mode} className="flex items-start gap-2 rounded-tile border border-lapis/40 bg-lapis/10 px-3 py-2 text-sm text-fg">
      <Sparkles aria-hidden className="mt-0.5 size-4 shrink-0 text-lapis" />
      <span>
        <span className="font-medium">{note.title}.</span> {note.detail}
      </span>
    </p>
  );
}
