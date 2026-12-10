import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";

/** shadcn/ui's skeleton as a tile-shaped shimmer. Decorative: loading text lives elsewhere. */
function Skeleton({ className, ...props }: ComponentProps<"div">) {
  return (
    <div
      aria-hidden
      data-slot="skeleton"
      className={cn("skeleton-shimmer rounded-tile", className)}
      {...props}
    />
  );
}

export { Skeleton };
