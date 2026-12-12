"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { toast } from "sonner";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { useViewer } from "@/components/session/viewer-provider";
import { departmentsOptions } from "@/lib/people/queries";
import { managesCycles } from "@/lib/performance/access";
import { calibrationCycle } from "@/lib/performance/cycles";
import { useNineBoxMove } from "@/lib/performance/mutations";
import type { Cell } from "@/lib/performance/ninebox";
import { cyclesOptions, nineBoxOptions } from "@/lib/performance/queries";
import type { CycleView, PersonView } from "@/lib/performance/types";
import { describeFailure } from "@/lib/problem-messages";

import { NineBoxBoard } from "./ninebox-board";
import { NineBoxFilters } from "./ninebox-filters";
import { NineBoxSkeleton } from "./performance-skeletons";

/** The 9-box page: a cycle (and, for HR, a department), then the board. */
export function NineBox() {
  const viewer = useViewer();
  const cycles = useQuery(cyclesOptions());
  if (cycles.isPending) {
    return <NineBoxSkeleton />;
  }
  if (cycles.isError) {
    return <InlineProblem error={cycles.error} onRetry={() => void cycles.refetch()} />;
  }
  // Drafts have no reviews yet, so only started and closed cycles can be calibrated.
  const calibratable = cycles.data.filter((cycle) => cycle.status !== "draft");
  const first = calibrationCycle(calibratable);
  if (first === null) {
    return (
      <p className="rounded-card border border-dashed border-grout-strong px-5 py-6 text-md text-fg-muted">
        The 9-box opens once a review cycle has started.
      </p>
    );
  }
  return <NineBoxFor cycles={calibratable} firstCycleId={first.id} departmentFilter={managesCycles(viewer)} />;
}

interface NineBoxForProps {
  cycles: readonly CycleView[];
  firstCycleId: string;
  /** HR sees everyone, so they can narrow the board to a department; a manager's board is their own team. */
  departmentFilter: boolean;
}

function NineBoxFor({ cycles, firstCycleId, departmentFilter }: NineBoxForProps) {
  const [cycleId, setCycleId] = useState(firstCycleId);
  const [departmentId, setDepartmentId] = useState("");
  const departments = useQuery({ ...departmentsOptions(), enabled: departmentFilter });
  const board = useQuery(nineBoxOptions(cycleId, departmentId || null));
  const move = useNineBoxMove(cycleId, departmentId || null);

  function onMove(person: PersonView, to: Cell) {
    move.mutate(
      { person, to },
      {
        onError: (error) => {
          const { title, detail } = describeFailure(error);
          toast.error(`${person.name} was not moved: ${title.toLowerCase()}`, { description: detail });
        },
      },
    );
  }

  return (
    <div className="flex flex-col gap-6">
      <NineBoxFilters
        cycles={cycles}
        cycleId={cycleId}
        onCycleChange={setCycleId}
        departments={departmentFilter ? (departments.data?.map((department) => ({ id: department.id, name: department.name })) ?? []) : undefined}
        departmentId={departmentId}
        onDepartmentChange={setDepartmentId}
      />
      {board.isPending ? (
        <NineBoxSkeleton />
      ) : board.isError ? (
        <InlineProblem error={board.error} onRetry={() => void board.refetch()} />
      ) : (
        <div className={board.isPlaceholderData ? "opacity-60 transition-opacity duration-ui" : undefined} aria-busy={board.isPlaceholderData}>
          <NineBoxBoard board={board.data} onMove={onMove} />
        </div>
      )}
    </div>
  );
}
