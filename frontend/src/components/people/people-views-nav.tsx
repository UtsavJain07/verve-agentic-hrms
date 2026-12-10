import Link from "next/link";
import { Grid3x3, Rows3 } from "lucide-react";

import { cn } from "@/lib/utils";

const VIEWS = [
  { href: "/app/people", label: "Directory", icon: Rows3 },
  { href: "/app/people/mosaic", label: "Mosaic", icon: Grid3x3 },
] as const;

/** Switches between the two ways of seeing everyone: the searchable directory and the mosaic wall. */
export function PeopleViewsNav({ current }: { current: (typeof VIEWS)[number]["href"] }) {
  return (
    <nav aria-label="People views" className="inline-flex w-fit rounded-tile border border-grout bg-surface-1 p-0.5">
      {VIEWS.map(({ href, label, icon: Icon }) => {
        const active = href === current;
        return (
          <Link
            key={href}
            href={href}
            aria-current={active ? "page" : undefined}
            className={cn(
              "flex h-8 items-center gap-1.5 rounded-[8px] px-3 text-md text-fg-muted transition-colors duration-hover hover:text-fg",
              active && "bg-surface-3 text-fg shadow-glaze",
            )}
          >
            <Icon aria-hidden className="size-4" strokeWidth={1.75} />
            {label}
          </Link>
        );
      })}
    </nav>
  );
}
