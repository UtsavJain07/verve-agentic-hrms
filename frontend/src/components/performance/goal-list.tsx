"use client";

import type { ReactNode } from "react";
import { Target } from "lucide-react";

import { TileAvatar } from "@/components/verve/tile-avatar";
import type { GoalView, PersonView } from "@/lib/performance/types";

import { GoalCard, type GoalCardProps } from "./goal-card";

/** What every card of a list shares: who may edit, and what editing and checking in do. */
export type GoalListCardProps = Omit<GoalCardProps, "goal" | "index" | "showOwner">;

interface GoalListProps extends GoalListCardProps {
  goals: readonly GoalView[];
  showOwner?: boolean;
  /** Said when there are no goals, with what to do about it. */
  empty: ReactNode;
}

/** The empty state of a list of goals: a dashed slot with a word on what to do next. */
export function GoalsEmpty({ children }: { children: ReactNode }) {
  return (
    <div className="flex items-start gap-3 rounded-card border border-dashed border-grout-strong px-5 py-6 text-md text-fg-muted">
      <Target aria-hidden className="mt-0.5 size-4 shrink-0" />
      <div className="flex flex-col gap-2">{children}</div>
    </div>
  );
}

/** Goals as a grid of OKR cards, two across on wide screens. */
export function GoalList({ goals, showOwner = false, empty, ...cardProps }: GoalListProps) {
  if (goals.length === 0) {
    return <GoalsEmpty>{empty}</GoalsEmpty>;
  }
  return (
    <ul className="grid gap-grout lg:grid-cols-2">
      {goals.map((goal, index) => (
        <li key={goal.id} className={index < 12 ? "enter-tile" : undefined} style={index < 12 ? { "--stagger": index } : undefined}>
          <GoalCard goal={goal} index={index} showOwner={showOwner} {...cardProps} />
        </li>
      ))}
    </ul>
  );
}

interface PersonGoals {
  person: PersonView;
  goals: GoalView[];
}

/** Goals grouped by whose they are, people in name order, each person's goals in the order given. */
export function groupByOwner(goals: readonly GoalView[]): PersonGoals[] {
  const groups = new Map<string, PersonGoals>();
  for (const goal of goals) {
    const group = groups.get(goal.owner.id) ?? { person: goal.owner, goals: [] };
    group.goals.push(goal);
    groups.set(goal.owner.id, group);
  }
  return [...groups.values()].sort((a, b) => a.person.name.localeCompare(b.person.name));
}

interface GoalsByPersonProps extends GoalListCardProps {
  goals: readonly GoalView[];
  empty: ReactNode;
}

/** A team's goals, one section per person: how managers and HR look across people. */
export function GoalsByPerson({ goals, empty, ...cardProps }: GoalsByPersonProps) {
  const groups = groupByOwner(goals);
  if (groups.length === 0) {
    return <GoalsEmpty>{empty}</GoalsEmpty>;
  }
  return (
    <div className="flex flex-col gap-8">
      {groups.map(({ person, goals: theirs }) => {
        const headingId = `goals-of-${person.id}`;
        return (
          <section key={person.id} aria-labelledby={headingId} className="flex flex-col gap-3" data-testid="person-goals">
            <div className="flex items-center gap-3">
              <TileAvatar name={person.name} color={person.tileColor} size="sm" />
              <div className="flex min-w-0 flex-col">
                <h2 id={headingId} className="truncate text-lg text-fg">
                  {person.name}
                </h2>
                <p className="truncate text-sm text-fg-muted">
                  {[person.title, person.department].filter(Boolean).join(" · ")}
                  {person.title || person.department ? " · " : ""}
                  {theirs.length} {theirs.length === 1 ? "goal" : "goals"}
                </p>
              </div>
            </div>
            <GoalList goals={theirs} empty={empty} {...cardProps} headingLevel={3} />
          </section>
        );
      })}
    </div>
  );
}
