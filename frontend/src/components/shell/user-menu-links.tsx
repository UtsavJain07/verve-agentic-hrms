"use client";

import { useState } from "react";
import Link from "next/link";
import { KeyRound, LogOut, UserRound } from "lucide-react";

import { useViewer } from "@/components/session/viewer-provider";
import { Badge } from "@/components/ui/badge";
import { signOut } from "@/lib/auth/sign-out";
import { ROLE_LABELS } from "@/lib/session/viewer";
import { cn } from "@/lib/utils";

import { NavLinkIcon } from "./nav-list";
import { ADMIN_NAV, BOTTOM_NAV, GROWTH_NAV, HIRING_NAV, KNOWLEDGE_NAV, PAY_NAV, SYSTEM_NAV, TIME_NAV, WORKSPACE_NAV, visibleTo } from "./navigation";

const ITEM =
  "flex h-10 w-full items-center gap-3 rounded-tile px-3 text-md text-fg-muted transition-colors duration-hover hover:bg-surface-3 hover:text-fg";

/**
 * The account menu's role and links. They load after the page has, so the
 * shell's first download stays the same size however many links it gains.
 * `onNavigate` closes the menu, since links move inside the app without a
 * page load.
 */
export default function UserMenuLinks({ onNavigate }: { onNavigate: () => void }) {
  const viewer = useViewer();
  const [signingOut, setSigningOut] = useState(false);
  // On phones, every page the bottom bar has no room for.
  const extraLinks = [
    ...visibleTo(viewer, WORKSPACE_NAV),
    ...visibleTo(viewer, TIME_NAV),
    ...visibleTo(viewer, PAY_NAV),
    ...GROWTH_NAV,
    ...visibleTo(viewer, HIRING_NAV),
    ...visibleTo(viewer, KNOWLEDGE_NAV),
    ...visibleTo(viewer, ADMIN_NAV),
    ...SYSTEM_NAV,
  ].filter((link) => !BOTTOM_NAV.includes(link));

  async function handleSignOut() {
    setSigningOut(true);
    await signOut();
  }

  return (
    <>
      <p className="px-3 pb-3">
        <Badge tone="brand">{ROLE_LABELS[viewer.role]}</Badge>
      </p>

      <ul className="flex flex-col gap-0.5 border-t border-grout pt-2">
        {viewer.employee && (
          <li>
            <Link href={`/app/people/${viewer.employee.id}`} className={ITEM} onClick={onNavigate}>
              <UserRound aria-hidden className="size-4" strokeWidth={1.75} />
              Your profile
            </Link>
          </li>
        )}
        <li>
          <Link href="/app/settings/ai-connections" className={ITEM} onClick={onNavigate}>
            <KeyRound aria-hidden className="size-4" strokeWidth={1.75} />
            AI connections
          </Link>
        </li>
        {extraLinks.map((link) => (
          <li key={link.href} className="md:hidden">
            <Link href={link.href} className={ITEM} onClick={onNavigate}>
              <NavLinkIcon link={link} />
              {link.label}
            </Link>
          </li>
        ))}
        <li>
          <button type="button" className={cn(ITEM, "cursor-pointer")} onClick={handleSignOut} disabled={signingOut}>
            <LogOut aria-hidden className="size-4" strokeWidth={1.75} />
            {signingOut ? "Signing out…" : "Sign out"}
          </button>
        </li>
      </ul>
    </>
  );
}
