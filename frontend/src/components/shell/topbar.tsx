"use client";

import { usePathname } from "next/navigation";

import { ThemeToggle } from "@/components/theme/theme-toggle";
import { BrandLink } from "@/components/verve/brand-link";

import { pageLabel } from "./navigation";

/** The bar above every app page: where you are, and the theme switch. */
export function Topbar() {
  const label = pageLabel(usePathname());

  return (
    <header className="sticky top-0 z-30 flex h-16 items-center justify-between gap-4 border-b border-grout bg-bg px-4 sm:px-6 lg:px-10">
      <BrandLink className="md:hidden" />
      <p className="hidden items-center gap-2 text-md text-fg-muted md:flex">
        Workspace
        {label && (
          <>
            <span aria-hidden className="text-grout-strong">
              /
            </span>
            <span className="text-fg">{label}</span>
          </>
        )}
      </p>
      <ThemeToggle />
    </header>
  );
}
