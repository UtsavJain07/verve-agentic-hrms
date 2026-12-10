"use client";

import { DepartmentChip } from "@/components/verve/department-chip";
import type { EmployeeCard } from "@/lib/api/types";
import { cn } from "@/lib/utils";

import { MORPHING_AVATARS, PersonLink } from "./person-link";
import { PersonStatus } from "./person-status";

/** The directory as glazed tiles: avatar, name, title, department and place. */
export function PeopleGrid({ people }: { people: EmployeeCard[] }) {
  return (
    <ul className="grid gap-grout sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4" aria-label="People">
      {people.map((person, index) => (
        <li
          key={person.id}
          className={cn(index < 12 && "enter-tile")}
          style={index < 12 ? { "--stagger": index } : undefined}
        >
          <article className="glaze relative flex h-full flex-col gap-4 rounded-card p-4 transition-transform duration-ui ease-snappy hover:-translate-y-0.5 motion-reduce:transition-none motion-reduce:hover:translate-y-0">
            <PersonLink person={person} detail={person.title} size="md" stretch morph={index < MORPHING_AVATARS} />
            <div className="flex flex-wrap items-center justify-between gap-2 text-sm text-fg-muted">
              <DepartmentChip name={person.department.name} hue={person.department.hue} />
              <span>{person.location.city}</span>
            </div>
            {person.status !== "active" && <PersonStatus status={person.status} />}
          </article>
        </li>
      ))}
    </ul>
  );
}
