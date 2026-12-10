import Link from "next/link";

import { PROFILE_TABS, profileTabHref, type ProfileTab } from "@/lib/people/profile-tabs";
import { cn } from "@/lib/utils";

/**
 * The profile's sections as links (each is its own URL), styled as tabs. The
 * current one is marked for screen readers with aria-current.
 */
export function ProfileTabsNav({ employeeId, current }: { employeeId: string; current: ProfileTab }) {
  return (
    <nav aria-label="Profile sections" className="-mb-px overflow-x-auto border-b border-grout">
      <ul className="flex gap-1">
        {PROFILE_TABS.map((tab) => {
          const active = tab.id === current;
          return (
            <li key={tab.id}>
              <Link
                href={profileTabHref(employeeId, tab.id)}
                scroll={false}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "relative flex h-11 items-center px-4 text-md whitespace-nowrap text-fg-muted transition-colors duration-hover hover:text-fg",
                  active && "text-fg after:absolute after:inset-x-3 after:-bottom-px after:h-0.5 after:rounded-full after:bg-terracotta",
                )}
              >
                {tab.label}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
