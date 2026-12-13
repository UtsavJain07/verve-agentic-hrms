"use client";

import { useRef, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { toast } from "sonner";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { problemStatus } from "@/lib/api/request";
import { isStale } from "@/lib/forms/save-failure";
import { useOfficeToday } from "@/lib/onboarding/clock";
import { useTaskRequests } from "@/lib/onboarding/mutations";
import { checklistOptions } from "@/lib/onboarding/queries";
import type { NoteMode } from "@/lib/onboarding/tasks";
import type { TaskView } from "@/lib/onboarding/types";
import { describeFailure } from "@/lib/problem-messages";

import { ChecklistHeader } from "./checklist-header";
import { ChecklistSkeleton } from "./onboarding-skeletons";
import { TaskGroups } from "./task-groups";

/* The note dialog, for completing and skipping, loads when first opened. */
const loadNoteDialog = () => import("./task-note-dialog");
const TaskNoteDialog = dynamic(loadNoteDialog, { ssr: false });

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

const DONE: Record<NoteMode, string> = { complete: "Task completed", skip: "Task skipped" };

interface Noting {
  mode: NoteMode;
  taskId: string;
}

/** Said when the address names no checklist the viewer may see; the API answers both the same way. */
function NotThere() {
  return (
    <div className="flex flex-col items-start gap-3 rounded-card border border-dashed border-grout-strong px-5 py-6" data-testid="checklist-missing">
      <p className="text-md text-fg">This checklist is not there, or it is not one you may see.</p>
      <Link href="/app/onboarding" className="rounded-tile text-md text-terracotta underline underline-offset-2 hover:no-underline">
        Back to the onboarding board
      </Link>
    </div>
  );
}

/**
 * One checklist: whose it is and how far along, then its tasks by owner,
 * each with the buttons the API allows the viewer. The checklist's id is read
 * here in the browser, so the page around it stays prerendered.
 */
export function ChecklistDetail() {
  const { id } = useParams<{ id: string }>();
  const today = useOfficeToday();
  const known = UUID.test(id);
  const checklist = useQuery({ ...checklistOptions(id), enabled: known });
  const requests = useTaskRequests();
  const [noting, setNoting] = useState<Noting | null>(null);
  const [pendingTaskId, setPendingTaskId] = useState<string | null>(null);
  const trigger = useRef<HTMLElement | null>(null);

  if (!known) {
    return <NotThere />;
  }
  if (checklist.isPending || today === null) {
    return <ChecklistSkeleton />;
  }
  if (checklist.isError) {
    return problemStatus(checklist.error) === 404 ? <NotThere /> : <InlineProblem error={checklist.error} onRetry={() => void checklist.refetch()} />;
  }

  const data = checklist.data;
  // The dialog acts on the task as the checklist has it now, so a reload after someone else's change reaches it.
  const notingTask = noting ? data.tasks.find((task) => task.id === noting.taskId) : undefined;

  function openNote(mode: NoteMode, task: TaskView, from: HTMLElement) {
    trigger.current = from;
    void loadNoteDialog();
    setNoting({ mode, taskId: task.id });
  }

  async function reopen(task: TaskView) {
    setPendingTaskId(task.id);
    try {
      await requests.reopen(task);
      toast.success(`“${task.title}” is open again`);
    } catch (error) {
      const { title, detail } = describeFailure(error);
      toast.error(`“${task.title}” was not reopened: ${title.toLowerCase()}`, { description: detail });
      if (isStale(error)) {
        void checklist.refetch();
      }
    } finally {
      setPendingTaskId(null);
    }
  }

  return (
    <div className="flex flex-col gap-10">
      <ChecklistHeader checklist={data} today={today} />
      <TaskGroups
        checklist={data}
        today={today}
        pendingTaskId={pendingTaskId}
        onComplete={(task, from) => openNote("complete", task, from)}
        onSkip={(task, from) => openNote("skip", task, from)}
        onReopen={(task) => void reopen(task)}
      />
      {noting && notingTask && (
        <TaskNoteDialog
          mode={noting.mode}
          task={notingTask}
          send={(note) => (noting.mode === "complete" ? requests.complete(notingTask, note) : requests.skip(notingTask, note ?? ""))}
          onDone={() => {
            setNoting(null);
            toast.success(DONE[noting.mode]);
          }}
          onStale={() => void checklist.refetch()}
          onClose={() => setNoting(null)}
          returnFocus={trigger}
        />
      )}
    </div>
  );
}
