import Link from "next/link";

import { cn } from "@/lib/utils";

import { Logo } from "./logo";

/** The logo and the "Verve" wordmark, linking home. */
export function BrandLink({ className }: { className?: string }) {
  return (
    <Link href="/" className={cn("inline-flex items-center gap-2.5 rounded-tile", className)}>
      <Logo decorative size={28} />
      <span className="font-display text-lg font-semibold tracking-tight text-fg">Verve</span>
    </Link>
  );
}
