import Link from "next/link";

import { ThemeToggle } from "@/components/theme/theme-toggle";
import { Button } from "@/components/ui/button";
import { BrandLink } from "@/components/verve/brand-link";

import { SiteNavLink } from "./site-nav-link";

/** The header of the public pages: home, system status, the app and the theme switch. */
export function SiteHeader() {
  return (
    <header className="relative z-20 mx-auto flex h-16 w-full max-w-6xl items-center justify-between gap-3 px-4 sm:px-6">
      <BrandLink />
      <div className="flex items-center gap-2 sm:gap-3">
        <nav aria-label="Main">
          <ul className="flex items-center gap-1">
            <li className="hidden sm:block">
              <SiteNavLink href="/status">System status</SiteNavLink>
            </li>
          </ul>
        </nav>
        <ThemeToggle />
        <Button asChild size="sm">
          <Link href="/app">Open the app</Link>
        </Button>
      </div>
    </header>
  );
}
