import { Suspense, type ReactNode } from "react";
import Link from "next/link";

import { ThemeToggle } from "@/components/theme/theme-toggle";
import { Button } from "@/components/ui/button";
import { BrandLink } from "@/components/verve/brand-link";

import { SiteNavLink } from "./site-nav-link";

/** A header link as it looks for a page it does not point at. */
function PlainNavLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <Link href={href} className="inline-flex h-9 items-center rounded-tile px-3 text-md text-fg-muted hover:text-fg">
      {children}
    </Link>
  );
}

/**
 * A header link that marks the page being shown. A job's page has an id in
 * its address, known only per request, so there the plain link is sent first
 * and the marked one replaces it a moment later; every other public page is
 * built with the right link marked from the start.
 */
function NavItem({ href, children }: { href: string; children: string }) {
  return (
    <li className="hidden sm:block">
      <Suspense fallback={<PlainNavLink href={href}>{children}</PlainNavLink>}>
        <SiteNavLink href={href}>{children}</SiteNavLink>
      </Suspense>
    </li>
  );
}

/**
 * The header of the public pages: home, the open jobs, system status, the
 * app and the theme switch. On a phone only the brand, the theme switch and
 * the app fit; the landing page's tiles and the footer lead to the rest there.
 */
export function SiteHeader() {
  return (
    <header className="relative z-20 mx-auto flex h-16 w-full max-w-6xl items-center justify-between gap-3 px-4 sm:px-6">
      <BrandLink />
      <div className="flex items-center gap-2 sm:gap-3">
        <nav aria-label="Main">
          <ul className="flex items-center gap-1">
            <NavItem href="/careers">Careers</NavItem>
            <NavItem href="/status">System status</NavItem>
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
