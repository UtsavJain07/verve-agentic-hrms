"use client";

import { Suspense } from "react";
import { usePathname } from "next/navigation";

import { CommandLauncher } from "@/components/command/command-launcher";
import { CopilotLauncher } from "@/components/copilot/copilot-launcher";
import { NotificationBell } from "@/components/notifications/notification-bell";
import { ThemeToggle } from "@/components/theme/theme-toggle";
import { BrandLink } from "@/components/verve/brand-link";

import { breadcrumbFor } from "./navigation";
import { UserMenu } from "./user-menu";

/** Where you are: "Workspace / People / Profile". */
function Breadcrumb({ trail }: { trail: string[] }) {
  return (
    <p className="hidden items-center gap-2 text-md text-fg-muted md:flex">
      Workspace
      {trail.map((label) => (
        <span key={label} className="flex items-center gap-2">
          <span aria-hidden className="text-grout-strong">
            /
          </span>
          <span className="text-fg">{label}</span>
        </span>
      ))}
    </p>
  );
}

function CurrentBreadcrumb() {
  return <Breadcrumb trail={breadcrumbFor(usePathname())} />;
}

/** The bar above every app page: where you are, search (⌘K), Vera (⌘J), the theme switch, notifications and the account menu. */
export function Topbar() {
  return (
    <header className="sticky top-0 z-30 flex h-16 items-center justify-between gap-3 border-b border-grout bg-bg/85 px-4 backdrop-blur-md sm:px-6 lg:px-10 print:hidden">
      <BrandLink className="md:hidden" prefetch={false} />
      {/* Pages whose address holds an id learn it per request: until then the trail starts at "Workspace". */}
      <Suspense fallback={<Breadcrumb trail={[]} />}>
        <CurrentBreadcrumb />
      </Suspense>
      <div className="flex items-center gap-2">
        <CommandLauncher />
        <CopilotLauncher />
        <ThemeToggle />
        <NotificationBell />
        {/* The avatar needs the viewer; a same-size placeholder keeps the bar still meanwhile. */}
        <Suspense fallback={<span aria-hidden className="size-9 rounded-tile bg-surface-2" />}>
          <UserMenu />
        </Suspense>
      </div>
    </header>
  );
}
