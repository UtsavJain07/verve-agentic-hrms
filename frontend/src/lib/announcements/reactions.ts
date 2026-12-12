import type { ReactionKind, ReactionView } from "./types";

/*
 * The five reactions, in the order the bar shows them. The emoji is
 * decoration; the label is what screen readers announce.
 */

export const REACTIONS: readonly { kind: ReactionKind; emoji: string; label: string }[] = [
  { kind: "thumbs_up", emoji: "👍", label: "Like" },
  { kind: "heart", emoji: "❤️", label: "Love" },
  { kind: "party", emoji: "🎉", label: "Celebrate" },
  { kind: "clap", emoji: "👏", label: "Applause" },
  { kind: "bulb", emoji: "💡", label: "Insightful" },
];

export const REACTION_KINDS: readonly ReactionKind[] = REACTIONS.map((reaction) => reaction.kind);

export function isReactionKind(value: string): value is ReactionKind {
  return (REACTION_KINDS as readonly string[]).includes(value);
}

/** Every kind in the bar's order, from whatever counts the API sent (missing kinds count 0). */
export function allReactions(counts: readonly { kind: string; count: number; mine: boolean }[]): ReactionView[] {
  return REACTION_KINDS.map((kind) => {
    const found = counts.find((count) => count.kind === kind);
    return { kind, count: Math.max(0, found?.count ?? 0), mine: found?.mine ?? false };
  });
}

/** The bar after the viewer toggles `kind`, before the API has answered. */
export function toggled(reactions: readonly ReactionView[], kind: ReactionKind): ReactionView[] {
  return reactions.map((reaction) =>
    reaction.kind === kind ? { ...reaction, mine: !reaction.mine, count: Math.max(0, reaction.count + (reaction.mine ? -1 : 1)) } : reaction,
  );
}
