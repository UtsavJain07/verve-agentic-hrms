import Link from "next/link";
import { Mail, Network } from "lucide-react";

import { PersonStatus } from "@/components/people/person-status";
import { Button } from "@/components/ui/button";
import { DepartmentChip } from "@/components/verve/department-chip";
import { TileAvatar } from "@/components/verve/tile-avatar";
import type { Employee } from "@/lib/api/types";
import { formatDate, tenure } from "@/lib/people/dates";
import { load, pageApi } from "@/lib/server/page-api";
import type { Viewer } from "@/lib/session/viewer";
import { can } from "@/lib/session/viewer";

import { EditEmployee } from "./edit-employee";

/**
 * "· 2 yrs 3 mos": time at the company up to today by the API's clock, never
 * this server's (the two can be days apart, or months on a stack frozen at
 * its anchor date). When the API cannot say what day it is, the join date
 * stands alone.
 */
async function Tenure({ joinDate }: { joinDate: string }) {
  const api = await pageApi();
  const meta = await load(api.GET("/meta"));
  return meta.ok ? <span className="text-fg-muted">· {tenure(joinDate, meta.data.clock.today)}</span> : null;
}

/** The top of a profile: the person's tile assembling, who they are, and what can be done. */
export function ProfileHeader({ employee, viewer }: { employee: Employee; viewer: Viewer | null }) {
  const isSelf = viewer?.employee?.id === employee.id;
  return (
    <header className="glaze relative flex flex-col gap-6 overflow-hidden rounded-card border border-grout p-6 sm:p-8">
      <div className="flex flex-col gap-6 sm:flex-row sm:items-start">
        <TileAvatar name={employee.name} color={employee.tile_color} size="xl" assemble className="shrink-0" />
        <div className="flex min-w-0 flex-1 flex-col gap-3">
          <p className="eyebrow">{isSelf ? "Your profile" : "Profile"}</p>
          <h1 className="text-3xl break-words text-fg sm:text-4xl">
            {employee.name}
            {employee.preferred_name && <span className="text-fg-muted"> ({employee.preferred_name})</span>}
          </h1>
          <p className="text-lg text-fg-muted">
            {employee.title} · grade {employee.grade}
          </p>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-md">
            <DepartmentChip name={employee.department.name} hue={employee.department.hue} />
            <span className="text-fg-muted">
              {employee.location.name}, {employee.location.city}
            </span>
            <PersonStatus status={employee.status} />
          </div>
        </div>
        <div className="flex flex-wrap gap-2 sm:flex-col sm:items-end">
          <Button asChild variant="secondary">
            <Link href={`/app/org?focus=${employee.id}`}>
              <Network aria-hidden />
              See in the org chart
            </Link>
          </Button>
          {viewer && can(viewer, "employee.write") && <EditEmployee employee={employee} />}
        </div>
      </div>
      <dl className="grid gap-px overflow-hidden rounded-tile border border-grout bg-grout sm:grid-cols-2 lg:grid-cols-4">
        <div className="flex flex-col gap-1 bg-surface-1 px-4 py-3">
          <dt className="text-xs text-fg-muted">Employee code</dt>
          <dd className="font-mono text-md text-fg">{employee.code}</dd>
        </div>
        <div className="flex min-w-0 flex-col gap-1 bg-surface-1 px-4 py-3">
          <dt className="text-xs text-fg-muted">Work email</dt>
          <dd className="min-w-0 truncate text-md">
            <a href={`mailto:${employee.work_email}`} className="inline-flex max-w-full items-center gap-1.5 text-fg hover:underline">
              <Mail aria-hidden className="size-3.5 shrink-0 text-fg-muted" />
              <span className="truncate">{employee.work_email}</span>
            </a>
          </dd>
        </div>
        <div className="flex min-w-0 flex-col gap-1 bg-surface-1 px-4 py-3">
          <dt className="text-xs text-fg-muted">Reports to</dt>
          <dd className="truncate text-md text-fg">
            {employee.manager ? (
              <Link href={`/app/people/${employee.manager.id}`} className="hover:underline">
                {employee.manager.name}
              </Link>
            ) : (
              <span className="text-fg-muted">No one: top of the company</span>
            )}
          </dd>
        </div>
        <div className="flex flex-col gap-1 bg-surface-1 px-4 py-3">
          <dt className="text-xs text-fg-muted">Joined</dt>
          <dd className="text-md text-fg">
            {formatDate(employee.join_date)} <Tenure joinDate={employee.join_date} />
          </dd>
        </div>
      </dl>
    </header>
  );
}
