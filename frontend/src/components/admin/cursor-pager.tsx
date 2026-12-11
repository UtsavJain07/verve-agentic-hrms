import Link from "next/link";
import { ArrowLeft, ArrowRight } from "lucide-react";

import { Button } from "@/components/ui/button";

interface CursorPagerProps {
  /** The page's own address, with any filters but without a cursor. */
  href: string;
  /** The cursor of the next (older) page, when there is one. */
  next: string | null;
  /** Whether this is a later page, so "back to the newest" makes sense. */
  paged: boolean;
}

function withCursor(href: string, cursor: string): string {
  return `${href}${href.includes("?") ? "&" : "?"}cursor=${encodeURIComponent(cursor)}`;
}

/** Links through a newest-first list, page by page; plain links, so the page needs no script. */
export function CursorPager({ href, next, paged }: CursorPagerProps) {
  if (next === null && !paged) {
    return null;
  }
  return (
    <nav aria-label="Pages" className="flex flex-wrap items-center justify-between gap-3">
      {paged ? (
        <Button asChild variant="ghost" size="sm">
          <Link href={href}>
            <ArrowLeft aria-hidden />
            Back to the newest
          </Link>
        </Button>
      ) : (
        <span />
      )}
      {next !== null && (
        <Button asChild variant="secondary" size="sm">
          <Link href={withCursor(href, next)}>
            Older
            <ArrowRight aria-hidden />
          </Link>
        </Button>
      )}
    </nav>
  );
}
