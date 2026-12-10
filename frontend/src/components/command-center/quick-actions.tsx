import Link from "next/link";
import { Building2, Grid3x3, Network, ScrollText, UserCog, UserPlus, Users, type LucideIcon } from "lucide-react";

import type { Permission } from "@/lib/api/types";
import { can, type Viewer } from "@/lib/session/viewer";

interface QuickAction {
  href: string;
  label: string;
  description: string;
  icon: LucideIcon;
  requires?: Permission;
}

const ACTIONS: readonly QuickAction[] = [
  { href: "/app/people?add=true", label: "Add employee", description: "Hire someone and place them in the org.", icon: UserPlus, requires: "employee.write" },
  { href: "/app/people", label: "Find someone", description: "Search by name, code, title or skill.", icon: Users },
  { href: "/app/org", label: "Org chart", description: "Who reports to whom, top to bottom.", icon: Network },
  { href: "/app/people/mosaic", label: "People mosaic", description: "The whole company as one picture.", icon: Grid3x3 },
  { href: "/app/departments", label: "Departments", description: "Teams, their heads and their size.", icon: Building2 },
  { href: "/app/admin/audit", label: "Audit log", description: "Every change, in a tamper-evident chain.", icon: ScrollText, requires: "audit.read" },
  { href: "/app/admin/users", label: "Users and roles", description: "Accounts, roles and sign-in sessions.", icon: UserCog, requires: "admin.users" },
];

/** Shortcuts for the viewer's role: HR sees "Add employee", admins see user management, and so on. */
export function QuickActions({ viewer }: { viewer: Viewer }) {
  const actions = ACTIONS.filter((action) => action.requires === undefined || can(viewer, action.requires));
  return (
    <section aria-labelledby="actions-heading" className="flex flex-col gap-4">
      <h2 id="actions-heading" className="text-xl text-fg">
        Jump in
      </h2>
      <ul className="grid gap-grout sm:grid-cols-2 lg:grid-cols-3">
        {actions.map(({ href, label, description, icon: Icon }) => (
          <li key={href}>
            <Link
              href={href}
              className="group/action flex h-full items-start gap-4 rounded-card border border-grout bg-surface-1 p-4 transition-colors duration-hover hover:border-grout-strong hover:bg-surface-2"
            >
              <span className="grid size-10 shrink-0 place-items-center rounded-tile border border-grout bg-surface-2 text-fg transition-transform duration-ui ease-snappy group-hover/action:-rotate-6 motion-reduce:transition-none motion-reduce:group-hover/action:rotate-0">
                <Icon aria-hidden className="size-5" strokeWidth={1.75} />
              </span>
              <span className="flex flex-col gap-0.5">
                <span className="text-base font-medium text-fg">{label}</span>
                <span className="text-md text-fg-muted">{description}</span>
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
