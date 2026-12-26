"use client";

import { useId, useRef, useState } from "react";
import Link from "next/link";
import { LogOut, UserRound } from "lucide-react";

import { useViewer } from "@/components/session/viewer-provider";
import { Badge } from "@/components/ui/badge";
import { TileAvatar } from "@/components/verve/tile-avatar";
import { signOut } from "@/lib/auth/sign-out";
import { initialsOf } from "@/lib/people/names";
import { ROLE_LABELS } from "@/lib/session/viewer";
import { cn } from "@/lib/utils";

import { NavLinkIcon } from "./nav-list";
import { ADMIN_NAV, BOTTOM_NAV, GROWTH_NAV, HIRING_NAV, KNOWLEDGE_NAV, PAY_NAV, SYSTEM_NAV, TIME_NAV, WORKSPACE_NAV, visibleTo } from "./navigation";

const ITEM =
  "flex h-10 w-full items-center gap-3 rounded-tile px-3 text-md text-fg-muted transition-colors duration-hover hover:bg-surface-3 hover:text-fg";

/**
 * The account menu behind the avatar in the topbar. It is a native popover:
 * the browser opens and closes it, closes it on Escape or an outside click,
 * and returns focus to the button, with no script needed for any of that.
 * On phones it also carries the links the hidden sidebar would show.
 */
export function UserMenu() {
  const viewer = useViewer();
  const menuId = useId();
  const menuRef = useRef<HTMLDivElement>(null);
  const [signingOut, setSigningOut] = useState(false);
  const name = viewer.employee?.name ?? viewer.email;
  const color = viewer.employee?.tileColor ?? "#8c9bb0";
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

  /** Links navigate inside the app, so the open menu is closed by hand. */
  const close = () => menuRef.current?.hidePopover();

  async function handleSignOut() {
    setSigningOut(true);
    await signOut();
  }

  return (
    <>
      <button
        type="button"
        popoverTarget={menuId}
        // The name starts with the initials the button shows, so voice control users can say what they see.
        aria-label={`${initialsOf(name)}, account menu for ${name}`}
        className="grid size-9 place-items-center rounded-tile"
      >
        <TileAvatar name={name} color={color} size="sm" />
      </button>

      <div
        ref={menuRef}
        id={menuId}
        popover="auto"
        className="popover-pop fixed inset-auto top-[4.25rem] right-4 m-0 max-h-[calc(100dvh-5.5rem)] w-72 overflow-y-auto overscroll-contain rounded-card border border-grout-strong bg-surface-2 p-2 text-fg shadow-glaze"
      >
        <div className="flex items-center gap-3 p-3">
          <TileAvatar name={name} color={color} size="md" />
          <div className="flex min-w-0 flex-col">
            <p className="truncate text-base font-medium">{name}</p>
            <p className="truncate text-sm text-fg-muted">{viewer.email}</p>
          </div>
        </div>
        <p className="px-3 pb-3">
          <Badge tone="brand">{ROLE_LABELS[viewer.role]}</Badge>
        </p>

        <ul className="flex flex-col gap-0.5 border-t border-grout pt-2">
          {viewer.employee && (
            <li>
              <Link href={`/app/people/${viewer.employee.id}`} className={ITEM} onClick={close}>
                <UserRound aria-hidden className="size-4" strokeWidth={1.75} />
                Your profile
              </Link>
            </li>
          )}
          {extraLinks.map((link) => (
            <li key={link.href} className="md:hidden">
              <Link href={link.href} className={ITEM} onClick={close}>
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
      </div>
    </>
  );
}
