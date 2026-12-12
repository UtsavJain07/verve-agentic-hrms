"use client";

import { useMemo, useRef, useState } from "react";
import dynamic from "next/dynamic";
import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import { LoaderCircle, Plus } from "lucide-react";
import { toast } from "sonner";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { useViewer } from "@/components/session/viewer-provider";
import { Button } from "@/components/ui/button";
import { peopleListOptions } from "@/lib/people/queries";
import { goalScopes } from "@/lib/performance/access";
import { currentCycle } from "@/lib/performance/cycles";
import { toPersonView } from "@/lib/performance/mappers";
import { refreshGoals, useCheckIn, useGoalRequests } from "@/lib/performance/mutations";
import { cyclesOptions, goalsOf, goalsOptions } from "@/lib/performance/queries";
import type { CycleView, GoalScope, GoalView, PersonView } from "@/lib/performance/types";
import type { Viewer } from "@/lib/session/viewer";
import { useApiClock } from "@/lib/time/queries";

import { GoalFilters } from "./goal-filters";
import { GoalList, GoalsByPerson } from "./goal-list";
import { GoalsSkeleton } from "./performance-skeletons";
import { PersonFilter } from "./person-filter";

/* The goal drawer, with its form and checks, loads when first opened. */
const loadGoalDrawer = () => import("./goal-drawer");
const GoalDrawer = dynamic(loadGoalDrawer, { ssr: false });

const EMPTY: Record<GoalScope, string> = {
  mine: "You have no goals here yet. Add one, with a key result or two to measure it by.",
  team: "Nobody in your team has goals here yet.",
  all: "No goals match these filters.",
};

/** The goals page: the viewer's goals, their team's, or (for HR) everyone's, as OKR cards. */
export function Goals() {
  const viewer = useViewer();
  const cycles = useQuery(cyclesOptions());
  if (cycles.isPending) {
    return <GoalsSkeleton />;
  }
  if (cycles.isError) {
    return <InlineProblem error={cycles.error} onRetry={() => void cycles.refetch()} />;
  }
  return <GoalsFor viewer={viewer} cycles={cycles.data} />;
}

/** The viewer as the owner of a goal they add, when they have a person record. */
function viewerAsPerson(viewer: Viewer): PersonView | null {
  const employee = viewer.employee;
  return employee && { id: employee.id, name: employee.name, tileColor: employee.tileColor, title: employee.title, department: null };
}

interface Editing {
  /** The goal being edited, or null while adding one. */
  goalId: string | null;
  goal: GoalView | null;
}

function GoalsFor({ viewer, cycles }: { viewer: Viewer; cycles: readonly CycleView[] }) {
  const queryClient = useQueryClient();
  const clock = useApiClock();
  const scopes = goalScopes(viewer);
  const [scope, setScope] = useState<GoalScope>("mine");
  const [cycleId, setCycleId] = useState(() => currentCycle(cycles)?.id ?? "");
  const [person, setPerson] = useState<PersonView | null>(null);
  const goals = useInfiniteQuery(goalsOptions({ scope, cycle: cycleId || undefined, employee: scope === "all" ? person?.id : undefined }));
  const checkIn = useCheckIn();
  const requests = useGoalRequests();
  const [editing, setEditing] = useState<Editing | null>(null);
  const trigger = useRef<HTMLElement | null>(null);

  const me = viewerAsPerson(viewer);
  // The people a manager may add goals for: their direct reports (the API also allows anyone further down).
  const reports = useInfiniteQuery({
    ...peopleListOptions({ manager_id: me?.id ?? "", status: "active" }),
    enabled: me !== null && scopes.includes("team"),
  });
  const owners = useMemo(() => {
    const people: PersonView[] = me ? [me] : [];
    const others = [...(reports.data?.pages[0]?.items.map((card) => toPersonView(card)) ?? []), ...(person ? [person] : [])];
    for (const other of others) {
      if (!people.some((known) => known.id === other.id)) {
        people.push(other);
      }
    }
    return people;
  }, [me, reports.data, person]);

  const cycleNames = useMemo(() => new Map(cycles.map((cycle) => [cycle.id, cycle.name])), [cycles]);
  const shown = useMemo(
    () => goalsOf(goals.data).map((goal) => ({ ...goal, cycleName: goal.cycleId === null ? null : (cycleNames.get(goal.cycleId) ?? null) })),
    [goals.data, cycleNames],
  );
  // The drawer edits the goal as the list has it now, so a reload after someone else's change reaches it.
  const editedGoal = editing?.goalId ? (shown.find((goal) => goal.id === editing.goalId) ?? editing.goal) : null;

  function openDrawer(goal: GoalView | null, from: HTMLElement) {
    trigger.current = from;
    setEditing({ goalId: goal?.id ?? null, goal });
  }

  function saved(_goalId: string, created: boolean) {
    setEditing(null);
    toast.success(created ? "Goal added" : "Goal saved");
    void refreshGoals(queryClient);
  }

  const cardProps = {
    onEdit: (goal: GoalView, from: HTMLElement) => openDrawer(goal, from),
    onPreloadEdit: () => void loadGoalDrawer(),
    onCheckIn: (goal: GoalView, keyResult: GoalView["keyResults"][number], current: number) => checkIn.mutateAsync({ goal, keyResult, current }),
    today: clock.data?.today,
  };
  const empty = scope === "mine" && me === null ? "Goals belong to people, and your account has no person record." : EMPTY[scope];

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <GoalFilters
          scopes={scopes}
          scope={scope}
          onScopeChange={setScope}
          cycles={cycles}
          cycleId={cycleId}
          onCycleChange={setCycleId}
        >
          {scope === "all" && <PersonFilter value={person} onChange={setPerson} />}
        </GoalFilters>
        {me !== null && (
          <Button onPointerEnter={() => void loadGoalDrawer()} onFocus={() => void loadGoalDrawer()} onClick={(event) => openDrawer(null, event.currentTarget)}>
            <Plus aria-hidden />
            Add goal
          </Button>
        )}
      </div>

      {goals.isPending ? (
        <GoalsSkeleton />
      ) : goals.isError ? (
        <InlineProblem error={goals.error} onRetry={() => void goals.refetch()} />
      ) : (
        <div className={goals.isPlaceholderData ? "opacity-60 transition-opacity duration-ui" : undefined} aria-busy={goals.isPlaceholderData}>
          {scope === "mine" ? <GoalList goals={shown} empty={empty} {...cardProps} /> : <GoalsByPerson goals={shown} empty={empty} {...cardProps} />}
        </div>
      )}

      {goals.hasNextPage && (
        <Button variant="secondary" className="self-center" disabled={goals.isFetchingNextPage} onClick={() => void goals.fetchNextPage()}>
          {goals.isFetchingNextPage && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
          {goals.isFetchingNextPage ? "Loading…" : "Show more goals"}
        </Button>
      )}

      {editing && me !== null && (
        <GoalDrawer
          goal={editedGoal}
          owners={owners}
          defaultOwnerId={scope === "all" && person ? person.id : me.id}
          cycles={cycles}
          defaultCycleId={cycleId || (currentCycle(cycles)?.id ?? null)}
          requests={requests}
          onSaved={saved}
          onStale={() => void refreshGoals(queryClient)}
          onClose={() => setEditing(null)}
          returnFocus={trigger}
        />
      )}
    </div>
  );
}
