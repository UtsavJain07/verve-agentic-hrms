"use client";

import { Suspense } from "react";

import { Badge } from "@/components/ui/badge";
import { useViewer } from "@/components/session/viewer-provider";
import { AgentMark } from "@/components/verve/agent-mark";
import { BrandLink } from "@/components/verve/brand-link";

import { LiveNavList } from "./nav-list";
import {
  ADMIN_NAV,
  GROWTH_NAV,
  HIRING_NAV,
  KNOWLEDGE_NAV,
  PAY_NAV,
  SYSTEM_NAV,
  TIME_NAV,
  UPCOMING_AREAS,
  WORKSPACE_NAV,
  openToAll,
  visibleTo,
} from "./navigation";

/** Everyone's workspace pages, plus analytics for the people who may question the company's data. */
function WorkspaceLinks() {
  return <LiveNavList title="Workspace" links={visibleTo(useViewer(), WORKSPACE_NAV)} />;
}

/** The admin links this viewer may use; nothing at all for roles without any. */
function AdminLinks() {
  const links = visibleTo(useViewer(), ADMIN_NAV);
  return links.length > 0 ? <LiveNavList title="Admin" links={links} /> : null;
}

/** Everyone's payslips, plus the payroll runs for the people who run them. */
function PayLinks() {
  return <LiveNavList title="Pay" links={visibleTo(useViewer(), PAY_NAV)} />;
}

/** Interviews and onboarding, plus recruiting for the people who hire. */
function HiringLinks() {
  return <LiveNavList title="Hiring" links={visibleTo(useViewer(), HIRING_NAV)} />;
}

/** The policies and their answers, plus the search playground for the people who manage policies. */
function KnowledgeLinks() {
  return <LiveNavList title="Knowledge" links={visibleTo(useViewer(), KNOWLEDGE_NAV)} />;
}

/**
 * Areas still being built, as text under "Arriving next". The block is kept
 * for later areas and draws nothing while the list is empty.
 */
function UpcomingAreas() {
  if (UPCOMING_AREAS.length === 0) {
    return null;
  }
  return (
    <div className="flex flex-col gap-2">
      <p id="arriving-next" className="eyebrow px-3">
        Arriving next
      </p>
      <ul aria-labelledby="arriving-next" className="flex flex-col gap-0.5">
        {UPCOMING_AREAS.map(({ label, icon: Icon }) => (
          <li key={label} className="flex h-8 items-center gap-3 px-3 text-md text-fg-muted">
            {Icon ? <Icon aria-hidden className="size-4" strokeWidth={1.75} /> : <AgentMark className="mx-px size-3" />}
            {label}
            <Badge tone="upcoming" className="ml-auto">
              Soon
            </Badge>
          </li>
        ))}
      </ul>
    </div>
  );
}

/**
 * The desktop sidebar (768 px and wider). Below that, BottomNav takes over.
 * The links that are everyone's arrive with the first paint; the analytics,
 * payroll, recruiting, search playground and admin links depend on the
 * viewer's role and appear a moment later. The lower block is pinned to the
 * bottom, so it never moves when they do.
 */
export function Sidebar({ version, release }: { version: string; release: string }) {
  return (
    <div className="sticky top-0 flex h-dvh flex-col gap-7 overflow-y-auto border-r border-grout bg-surface-1 px-4 py-5">
      <BrandLink className="px-2" prefetch={false} />

      <nav aria-label="Main" className="flex flex-col gap-6">
        <Suspense fallback={<LiveNavList title="Workspace" links={openToAll(WORKSPACE_NAV)} />}>
          <WorkspaceLinks />
        </Suspense>
        <LiveNavList title="Time and leave" links={TIME_NAV} />
        <Suspense fallback={<LiveNavList title="Pay" links={openToAll(PAY_NAV)} />}>
          <PayLinks />
        </Suspense>
        <LiveNavList title="Growth" links={GROWTH_NAV} />
        <Suspense fallback={<LiveNavList title="Hiring" links={openToAll(HIRING_NAV)} />}>
          <HiringLinks />
        </Suspense>
        <Suspense fallback={<LiveNavList title="Knowledge" links={openToAll(KNOWLEDGE_NAV)} />}>
          <KnowledgeLinks />
        </Suspense>
        <Suspense fallback={null}>
          <AdminLinks />
        </Suspense>
        <LiveNavList title="System" links={SYSTEM_NAV} />
      </nav>

      <div className="mt-auto flex flex-col gap-5">
        <UpcomingAreas />
        <p className="rounded-tile border border-grout px-3 py-2.5 text-sm text-fg-muted">
          {release} release <span className="font-mono text-fg">v{version}</span>
        </p>
      </div>
    </div>
  );
}
