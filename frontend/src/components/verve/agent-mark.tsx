import { cn } from "@/lib/utils";

/**
 * Vera's mark: the glowing lapis tile from the logo, on its own. Lapis means
 * "the AI did this" everywhere in Verve, so this mark only ever labels Vera.
 */
export function AgentMark({ className }: { className?: string }) {
  return (
    <span
      aria-hidden
      className={cn(
        "inline-block size-3.5 shrink-0 rotate-6 rounded-[4px] bg-lapis shadow-[0_0_10px_var(--lapis-glow)]",
        className,
      )}
    />
  );
}
