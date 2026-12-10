"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { Badge } from "@/components/ui/badge";
import { AgentMark } from "@/components/verve/agent-mark";
import { BrandLink } from "@/components/verve/brand-link";
import { cn } from "@/lib/utils";

import { PRIMARY_NAV, UPCOMING_AREAS, isActivePath } from "./navigation";

/** The desktop sidebar (768 px and wider). Below that, BottomNav takes over. */
export function Sidebar({ version }: { version: string }) {
  const pathname = usePathname();

  return (
    <div className="sticky top-0 flex h-dvh flex-col gap-8 overflow-y-auto border-r border-grout bg-surface-1 px-4 py-5">
      <BrandLink className="px-2" />

      <nav aria-label="Main" className="flex flex-col gap-2">
        <p className="eyebrow px-3">Workspace</p>
        <ul className="flex flex-col gap-1">
          {PRIMARY_NAV.map(({ href, label, icon: Icon }) => {
            const active = isActivePath(pathname, href);
            return (
              <li key={href}>
                <Link
                  href={href}
                  aria-current={active ? "page" : undefined}
                  className={cn(
                    "relative flex h-10 items-center gap-3 rounded-tile px-3 text-md",
                    active ? "bg-surface-3 text-fg shadow-glaze" : "text-fg-muted hover:bg-surface-2 hover:text-fg",
                  )}
                >
                  {active && <span aria-hidden className="absolute inset-y-2.5 left-0 w-0.5 rounded-chip bg-terracotta" />}
                  <Icon aria-hidden className="size-4" strokeWidth={1.75} />
                  {label}
                </Link>
              </li>
            );
          })}
        </ul>
      </nav>

      <div className="flex flex-col gap-2">
        <p id="arriving-next" className="eyebrow px-3">
          Arriving next
        </p>
        <ul aria-labelledby="arriving-next" className="flex flex-col gap-0.5">
          {UPCOMING_AREAS.map(({ label, icon: Icon }) => (
            <li key={label} className="flex h-9 items-center gap-3 px-3 text-md text-fg-muted">
              {Icon ? <Icon aria-hidden className="size-4" strokeWidth={1.75} /> : <AgentMark className="mx-px size-3" />}
              {label}
              <Badge tone="upcoming" className="ml-auto">
                Soon
              </Badge>
            </li>
          ))}
        </ul>
      </div>

      <p className="mt-auto rounded-tile border border-grout px-3 py-2.5 text-sm text-fg-muted">
        Foundations release <span className="font-mono text-fg">v{version}</span>
      </p>
    </div>
  );
}
