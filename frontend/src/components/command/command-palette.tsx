"use client";

import { Suspense, useState, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { Command } from "cmdk";
import { CalendarRange, ChartColumn, CornerDownLeft, Grid3x3, KeyRound, LogOut, Monitor, Moon, Search, Sun, UserPlus, UserRound, UsersRound, type LucideIcon } from "lucide-react";
import { Dialog } from "radix-ui";

import { useViewer } from "@/components/session/viewer-provider";
import { NavLinkIcon } from "@/components/shell/nav-list";
import { ADMIN_NAV, GROWTH_NAV, HIRING_NAV, KNOWLEDGE_NAV, PAY_NAV, SYSTEM_NAV, TIME_NAV, WORKSPACE_NAV, visibleTo, type NavLink } from "@/components/shell/navigation";
import { useTheme } from "@/components/theme/theme-provider";
import { AgentMark } from "@/components/verve/agent-mark";
import { TileAvatar } from "@/components/verve/tile-avatar";
import { signOut } from "@/lib/auth/sign-out";
import { useCopilotStore } from "@/lib/copilot/store";
import { can } from "@/lib/session/viewer";

import styles from "./command-palette.module.css";
import { usePaletteStore } from "./palette-store";
import { MIN_SEARCH_LENGTH, usePeopleSearch } from "@/lib/people/use-people-search";

function ItemIcon({ children }: { children: ReactNode }) {
  return <span className="grid size-8 shrink-0 place-items-center rounded-[8px] border border-grout bg-surface-1">{children}</span>;
}

function ActionIcon({ icon: Icon }: { icon: LucideIcon }) {
  return (
    <ItemIcon>
      <Icon aria-hidden className="size-4" strokeWidth={1.75} />
    </ItemIcon>
  );
}

/**
 * What the palette offers: people (from the API, as you type), the pages the
 * viewer may use, and quick actions, Vera's drawer first among them.
 */
function PaletteBody({ onDone }: { onDone: () => void }) {
  const viewer = useViewer();
  const router = useRouter();
  const { setPreference } = useTheme();
  const openVera = useCopilotStore((state) => state.open);
  const [search, setSearch] = useState("");
  const { people, searching } = usePeopleSearch(search);

  const pages: NavLink[] = [
    ...visibleTo(viewer, WORKSPACE_NAV),
    { href: "/app/people/mosaic", label: "People mosaic", icon: Grid3x3 },
    ...(viewer.employee ? [{ href: `/app/people/${viewer.employee.id}`, label: "Your profile", icon: UserRound }] : []),
    ...visibleTo(viewer, TIME_NAV),
    { href: "/app/leave/calendar", label: "Team calendar", icon: CalendarRange },
    ...(can(viewer, "leave.approve") ? [{ href: "/app/attendance/team", label: "Team board", icon: UsersRound }] : []),
    ...visibleTo(viewer, PAY_NAV),
    ...GROWTH_NAV,
    ...visibleTo(viewer, HIRING_NAV),
    ...visibleTo(viewer, KNOWLEDGE_NAV),
    ...visibleTo(viewer, ADMIN_NAV),
    ...SYSTEM_NAV,
  ];

  function go(href: string) {
    onDone();
    router.push(href);
  }

  function act(action: () => void) {
    onDone();
    action();
  }

  return (
    <Command label="Command palette" loop className={styles.palette}>
      <div className="flex items-center gap-3 border-b border-grout px-4">
        <Search aria-hidden className="size-4 shrink-0 text-fg-muted" strokeWidth={1.75} />
        <Command.Input
          value={search}
          onValueChange={setSearch}
          placeholder="Search people, pages and actions"
          className="h-14 min-w-0 flex-1 bg-transparent text-base text-fg outline-none placeholder:text-fg-muted"
        />
        <kbd className="rounded-[6px] border border-grout-strong px-1.5 font-mono text-[0.6875rem] text-fg-muted">esc</kbd>
      </div>

      <Command.List className="max-h-[min(60vh,28rem)] overflow-y-auto overscroll-contain p-2">
        <Command.Empty>Nothing matches “{search}”.</Command.Empty>

        {search.trim().length >= MIN_SEARCH_LENGTH && (
          <Command.Group heading="People">
            {searching && <Command.Loading>Searching the directory…</Command.Loading>}
            {people.map((person) => (
              <Command.Item
                key={person.id}
                value={`person ${person.name} ${person.code}`}
                keywords={[person.title, person.work_email, person.department.name, ...person.skills]}
                onSelect={() => go(`/app/people/${person.id}`)}
              >
                <TileAvatar name={person.name} color={person.tile_color} size="sm" />
                <span className="flex min-w-0 flex-col">
                  <span className="truncate text-md text-fg">{person.name}</span>
                  <span className="truncate text-sm text-fg-muted">
                    {person.title} · {person.department.name}
                  </span>
                </span>
                <span className="ml-auto font-mono text-xs text-fg-muted">{person.code}</span>
              </Command.Item>
            ))}
          </Command.Group>
        )}

        <Command.Group heading="Go to">
          {pages.map((link) => (
            <Command.Item key={link.href} value={`page ${link.label}`} onSelect={() => go(link.href)}>
              <ItemIcon>
                <NavLinkIcon link={link} />
              </ItemIcon>
              <span className="text-md">{link.label}</span>
            </Command.Item>
          ))}
        </Command.Group>

        <Command.Group heading="Actions">
          <Command.Item value="action ask vera copilot question" onSelect={() => act(openVera)}>
            <ItemIcon>
              <AgentMark className="size-3" />
            </ItemIcon>
            <span className="text-md">Ask Vera</span>
          </Command.Item>
          {can(viewer, "analytics.query") && (
            // Opens the Analytics page with its question field ready to type in.
            <Command.Item value="action ask your data analytics question chart sql" onSelect={() => go("/app/analytics?ask=1")}>
              <ActionIcon icon={ChartColumn} />
              <span className="text-md">Ask your data</span>
            </Command.Item>
          )}
          {can(viewer, "mcp.token.manage") && (
            <Command.Item value="action ai connections access token editor agent mcp" onSelect={() => go("/app/settings/ai-connections")}>
              <ActionIcon icon={KeyRound} />
              <span className="text-md">AI connections</span>
            </Command.Item>
          )}
          {can(viewer, "employee.write") && (
            <Command.Item value="action add employee hire" onSelect={() => go("/app/people?add=true")}>
              <ActionIcon icon={UserPlus} />
              <span className="text-md">Add employee</span>
            </Command.Item>
          )}
          <Command.Item value="action dark theme" onSelect={() => act(() => setPreference("dark"))}>
            <ActionIcon icon={Moon} />
            <span className="text-md">Use the dark theme</span>
          </Command.Item>
          <Command.Item value="action light theme" onSelect={() => act(() => setPreference("light"))}>
            <ActionIcon icon={Sun} />
            <span className="text-md">Use the light theme</span>
          </Command.Item>
          <Command.Item value="action system theme" onSelect={() => act(() => setPreference("system"))}>
            <ActionIcon icon={Monitor} />
            <span className="text-md">Match the system theme</span>
          </Command.Item>
          <Command.Item value="action sign out log out" onSelect={() => act(() => void signOut())}>
            <ActionIcon icon={LogOut} />
            <span className="text-md">Sign out</span>
          </Command.Item>
        </Command.Group>
      </Command.List>

      <p className="flex items-center gap-4 border-t border-grout px-4 py-2.5 text-xs text-fg-muted">
        <span>
          <kbd className="font-mono">↑</kbd> <kbd className="font-mono">↓</kbd> to move
        </span>
        <span className="flex items-center gap-1">
          <CornerDownLeft aria-hidden className="size-3" /> to open
        </span>
      </p>
    </Command>
  );
}

/**
 * The ⌘K command palette: jump to any page, find a person by name, code,
 * email, title or skill, or run a quick action. It is a modal dialog, so
 * focus stays inside while it is open and returns to where it was after.
 */
export default function CommandPalette() {
  const open = usePaletteStore((state) => state.open);
  const setOpen = usePaletteStore((state) => state.setOpen);

  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-bg/70 backdrop-blur-sm data-[state=open]:animate-[fade-in_var(--transition-duration-ui)_ease-out]" />
        <Dialog.Content
          aria-describedby={undefined}
          onCloseAutoFocus={(event) => {
            // There is no Dialog.Trigger to fall back on, so focus goes back to where it was by hand.
            event.preventDefault();
            const target = usePaletteStore.getState().returnFocus;
            if (target?.isConnected) {
              target.focus();
            }
          }}
          className="enter-dialog fixed inset-x-0 top-[10vh] z-50 mx-auto w-[min(40rem,calc(100vw-2rem))] overflow-hidden rounded-card border border-grout-strong bg-surface-2 shadow-glaze"
        >
          <Dialog.Title className="sr-only">Command palette</Dialog.Title>
          <Suspense fallback={<p className="p-6 text-md text-fg-muted">Loading…</p>}>
            <PaletteBody onDone={() => setOpen(false)} />
          </Suspense>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
