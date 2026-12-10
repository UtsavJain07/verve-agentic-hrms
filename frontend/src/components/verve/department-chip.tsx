import { hueBackground } from "@/lib/people/department-hue";
import { cn } from "@/lib/utils";

/**
 * A department's name with a small tile in its colour. The name is always
 * written out, so the colour only ever repeats what the text says.
 */
export function DepartmentChip({ name, hue, className }: { name: string; hue: number; className?: string }) {
  return (
    <span className={cn("inline-flex min-w-0 items-center gap-1.5", className)}>
      <span aria-hidden className={cn("size-2.5 shrink-0 rotate-6 rounded-[3px]", hueBackground(hue))} />
      <span className="truncate">{name}</span>
    </span>
  );
}
