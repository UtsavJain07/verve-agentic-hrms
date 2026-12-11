import Link from "next/link";
import { ArrowRight } from "lucide-react";

/** The link at the foot of a Command Center tile, to the page with everything. */
export function TileFooterLink({ href, children }: { href: string; children: string }) {
  return (
    <Link href={href} className="mt-auto flex min-h-6 w-fit items-center gap-1 rounded-tile text-md text-fg-muted hover:text-fg">
      {children}
      <ArrowRight aria-hidden className="size-4" />
    </Link>
  );
}
