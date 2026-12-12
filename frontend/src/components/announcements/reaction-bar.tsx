"use client";

import { useState } from "react";

import { REACTIONS } from "@/lib/announcements/reactions";
import type { ReactionKind, ReactionView } from "@/lib/announcements/types";
import { cn } from "@/lib/utils";

import styles from "./reaction-bar.module.css";

interface ReactionBarProps {
  /** Every kind, in the bar's order, with its count and whether the viewer chose it. */
  reactions: readonly ReactionView[];
  onToggle: (kind: ReactionKind) => void;
  /** Names the group for screen readers: "Reactions to Office closed on Friday". */
  label: string;
  disabled?: boolean;
}

/**
 * Five reactions as toggle buttons: each says its name and count, and
 * aria-pressed tells whether it is the viewer's. A chosen reaction is filled,
 * bolder and raised, so it never depends on colour alone; adding one pops
 * its emoji.
 */
export function ReactionBar({ reactions, onToggle, label, disabled = false }: ReactionBarProps) {
  // How often each kind was added here; a new count restarts its pop.
  const [pops, setPops] = useState<Partial<Record<ReactionKind, number>>>({});

  return (
    <div role="group" aria-label={label} className="flex flex-wrap gap-1.5" data-testid="reaction-bar">
      {REACTIONS.map(({ kind, emoji, label: name }) => {
        const reaction = reactions.find((candidate) => candidate.kind === kind) ?? { kind, count: 0, mine: false };
        const popped = pops[kind] ?? 0;
        return (
          <button
            key={kind}
            type="button"
            aria-pressed={reaction.mine}
            disabled={disabled}
            data-reaction={kind}
            onClick={() => {
              if (!reaction.mine) {
                setPops((current) => ({ ...current, [kind]: (current[kind] ?? 0) + 1 }));
              }
              onToggle(kind);
            }}
            className={cn(
              "inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-chip border px-2.5 text-sm transition-transform duration-hover ease-snappy active:scale-95 motion-reduce:transition-none motion-reduce:active:scale-100",
              "disabled:cursor-default disabled:opacity-60",
              reaction.mine ? "border-terracotta/50 bg-terracotta/12 font-semibold text-fg shadow-glaze" : "border-grout-strong bg-surface-2 text-fg-muted hover:text-fg",
            )}
          >
            <span key={popped} aria-hidden className={cn(styles.emoji, popped > 0 && styles.pop)}>
              {emoji}
            </span>
            {/* The button's name is "Like 3"; the space takes no room between flex items. */}
            <span className="max-sm:sr-only">{name}</span>{" "}
            <span className="tabular-nums">{reaction.count}</span>
          </button>
        );
      })}
    </div>
  );
}
