"use client";

import { ArrowRight, UserPlus } from "lucide-react";
import { Dialog } from "radix-ui";

import { Button } from "@/components/ui/button";
import { DepartmentChip } from "@/components/verve/department-chip";
import { TileAvatar } from "@/components/verve/tile-avatar";
import type { Employee } from "@/lib/api/types";
import { formatDate } from "@/lib/people/dates";
import { firstNameOf } from "@/lib/people/names";

/** Moves focus to a heading as it appears (a stable function, so it runs once per heading). */
function focusOnMount(node: HTMLElement | null) {
  node?.focus();
}

interface HireSuccessProps {
  employee: Employee;
  onViewProfile: () => void;
  onAddAnother: () => void;
}

/** The moment after a hire: their new tile assembles, with what was recorded and where to go next. */
export function HireSuccess({ employee, onViewProfile, onAddAnother }: HireSuccessProps) {
  const facts = [
    { term: "Employee code", detail: <span className="font-mono">{employee.code}</span> },
    { term: "First working day", detail: formatDate(employee.join_date) },
    { term: "Reports to", detail: employee.manager?.name ?? "No one yet" },
  ];
  return (
    <div className="flex flex-col items-center gap-6 px-6 pt-10 pb-8 text-center">
      <TileAvatar name={employee.name} color={employee.tile_color} size="xl" assemble />
      <div className="flex flex-col items-center gap-2">
        <Dialog.Title
          tabIndex={-1}
          // The form that had focus is gone, so focus lands here and screen readers read the news.
          ref={focusOnMount}
          className="text-2xl text-fg outline-none sm:text-3xl"
        >
          {firstNameOf(employee.name, employee.preferred_name)} is on the team
        </Dialog.Title>
        <Dialog.Description className="max-w-md text-md text-fg-muted">
          {employee.name} joins as {employee.title}, grade {employee.grade}.
        </Dialog.Description>
        <DepartmentChip name={employee.department.name} hue={employee.department.hue} />
      </div>
      <dl className="grid w-full max-w-md grid-cols-3 gap-px overflow-hidden rounded-tile border border-grout bg-grout text-left">
        {facts.map(({ term, detail }) => (
          <div key={term} className="flex flex-col gap-1 bg-surface-1 px-3 py-2.5">
            <dt className="text-xs text-fg-muted">{term}</dt>
            <dd className="truncate text-md text-fg">{detail}</dd>
          </div>
        ))}
      </dl>
      <div className="flex flex-wrap justify-center gap-3">
        <Button onClick={onViewProfile}>
          View profile
          <ArrowRight aria-hidden />
        </Button>
        <Button variant="secondary" onClick={onAddAnother}>
          <UserPlus aria-hidden />
          Add another
        </Button>
        <Dialog.Close asChild>
          <Button variant="ghost">Done</Button>
        </Dialog.Close>
      </div>
    </div>
  );
}
