import type { ComponentProps } from "react";
import { cva, type VariantProps } from "class-variance-authority";

import { cn } from "@/lib/utils";

/*
 * shadcn/ui's badge as a Verve chip. Text always uses the main ink colour,
 * so it keeps full contrast in both themes; the tone shows in the tinted fill,
 * the border and the icon colour. Callers pair a tone with an icon and words,
 * because colour alone never carries meaning.
 */
const badgeVariants = cva(
  "inline-flex h-6 w-fit shrink-0 items-center gap-1.5 rounded-chip border px-2.5 text-xs font-medium whitespace-nowrap text-fg [&>svg]:size-3.5 [&>svg]:shrink-0",
  {
    variants: {
      tone: {
        neutral: "border-grout-strong bg-surface-2 [&>svg]:text-fg-muted",
        brand: "border-terracotta/40 bg-terracotta/12 [&>svg]:text-terracotta",
        success: "border-jade/40 bg-jade/12 [&>svg]:text-jade",
        warning: "border-marigold/45 bg-marigold/12 [&>svg]:text-marigold",
        danger: "border-vermilion/45 bg-vermilion/12 [&>svg]:text-vermilion",
        ai: "border-lapis/45 bg-lapis/12 [&>svg]:text-lapis",
        upcoming: "border-dashed border-grout-strong bg-transparent text-fg-muted",
      },
    },
    defaultVariants: {
      tone: "neutral",
    },
  },
);

function Badge({ className, tone, ...props }: ComponentProps<"span"> & VariantProps<typeof badgeVariants>) {
  return (
    <span
      data-slot="badge"
      data-tone={tone ?? "neutral"}
      className={cn(badgeVariants({ tone }), className)}
      {...props}
    />
  );
}

export { Badge, badgeVariants };
