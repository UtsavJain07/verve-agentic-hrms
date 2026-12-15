"use client";

import { Suspense } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { cn } from "@/lib/utils";

import { NavLinkIcon } from "./nav-list";
import { BOTTOM_NAV, isActiveLink } from "./navigation";

function BottomNavLinks({ pathname }: { pathname: string | null }) {
  return (
    <ul className="mx-auto flex max-w-md items-stretch justify-around">
      {BOTTOM_NAV.map((link) => {
        const { href, label } = link;
        const active = pathname !== null && isActiveLink(pathname, link);
        return (
          <li key={href} className="flex-1">
            <Link
              href={href}
              aria-current={active ? "page" : undefined}
              className={cn(
                "relative flex h-16 flex-col items-center justify-center gap-1 text-xs font-medium",
                active ? "text-fg" : "text-fg-muted",
              )}
            >
              {active && <span aria-hidden className="absolute top-0 h-0.5 w-10 rounded-chip bg-terracotta" />}
              <NavLinkIcon link={link} className="size-5" />
              {label === "Command Center" ? "Home" : label}
            </Link>
          </li>
        );
      })}
    </ul>
  );
}

function CurrentBottomNavLinks() {
  return <BottomNavLinks pathname={usePathname()} />;
}

/**
 * Bottom navigation for screens narrower than 768 px, where the sidebar is
 * hidden. It holds the four pages used most; the others are in the account
 * menu there. On pages whose address holds an id,
 * the plain links come first and the current one is marked a moment later.
 */
export function BottomNav() {
  return (
    <nav
      aria-label="Main"
      className="fixed inset-x-0 bottom-0 z-40 border-t border-grout bg-surface-1 pb-[env(safe-area-inset-bottom)] md:hidden print:hidden"
    >
      <Suspense fallback={<BottomNavLinks pathname={null} />}>
        <CurrentBottomNavLinks />
      </Suspense>
    </nav>
  );
}
