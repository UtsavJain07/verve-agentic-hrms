"use client";

import { useId, useRef } from "react";
import dynamic from "next/dynamic";

import { useViewer } from "@/components/session/viewer-provider";
import { TileAvatar } from "@/components/verve/tile-avatar";
import { afterPageLoad } from "@/lib/browser/after-load";
import { initialsOf } from "@/lib/people/names";

/** The role and the links arrive after the page itself: nobody opens the menu before that. */
const UserMenuLinks = dynamic(() => afterPageLoad().then(() => import("./user-menu-links")), { ssr: false });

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
  const name = viewer.employee?.name ?? viewer.email;
  const color = viewer.employee?.tileColor ?? "#8c9bb0";

  /** Links navigate inside the app, so the open menu is closed by hand. */
  const close = () => menuRef.current?.hidePopover();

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
        <UserMenuLinks onNavigate={close} />
      </div>
    </>
  );
}
