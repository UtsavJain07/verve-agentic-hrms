"use client";

import { useRef, useState } from "react";
import dynamic from "next/dynamic";
import { useQuery } from "@tanstack/react-query";
import { CircleAlert, Plus } from "lucide-react";
import { toast } from "sonner";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { CHECKLIST_KIND } from "@/lib/onboarding/labels";
import { useTemplateRequests, useTemplateTaskRequests } from "@/lib/onboarding/mutations";
import { templatesOptions } from "@/lib/onboarding/queries";
import type { ChecklistKind, NamedRef, TemplateTaskView, TemplateView } from "@/lib/onboarding/types";
import { departmentsOptions } from "@/lib/people/queries";
import { describeFailure, type ProblemMessage } from "@/lib/problem-messages";

import { TemplatesSkeleton } from "./onboarding-skeletons";
import { TemplateCard } from "./template-card";

/* The two dialogs, with their forms and checks, load when first opened. */
const loadTemplateDialog = () => import("./template-dialog");
const TemplateDialog = dynamic(loadTemplateDialog, { ssr: false });
const loadTaskDialog = () => import("./template-task-dialog");
const TemplateTaskDialog = dynamic(loadTaskDialog, { ssr: false });

const SECTIONS: readonly { kind: ChecklistKind; description: string }[] = [
  {
    kind: "onboarding",
    description: "For people joining. A new person's checklist gathers the tasks of every switched-on onboarding template that fits them.",
  },
  {
    kind: "offboarding",
    description: "For people leaving, made when an exit is recorded. One IT task can be the one Verve ticks when it turns the sign-in off.",
  },
];

interface EditingTemplate {
  /** The template being edited, or null while making one. */
  templateId: string | null;
  kind: ChecklistKind;
}

interface EditingTask {
  templateId: string;
  /** The task being edited, or null while adding one. */
  taskId: string | null;
}

interface Removing {
  template: TemplateView;
  task: TemplateTaskView;
}

/** The template editor: onboarding templates, then offboarding ones, each with its tasks. */
export function TemplateEditor() {
  const templates = useQuery(templatesOptions());
  const departments = useQuery(departmentsOptions());
  const templateRequests = useTemplateRequests();
  const taskRequests = useTemplateTaskRequests();
  const [editing, setEditing] = useState<EditingTemplate | null>(null);
  const [editingTask, setEditingTask] = useState<EditingTask | null>(null);
  const [removing, setRemoving] = useState<Removing | null>(null);
  const [removal, setRemoval] = useState<{ pending: boolean; failure: ProblemMessage | null }>({ pending: false, failure: null });
  const trigger = useRef<HTMLElement | null>(null);

  if (templates.isPending) {
    return <TemplatesSkeleton />;
  }
  if (templates.isError) {
    return <InlineProblem error={templates.error} onRetry={() => void templates.refetch()} />;
  }

  const all = templates.data;
  const departmentRefs: NamedRef[] = departments.data?.map((department) => ({ id: department.id, name: department.name })) ?? [];
  // The dialogs edit what the list holds now, so a reload after someone else's change reaches them.
  const editedTemplate = editing?.templateId ? (all.find((template) => template.id === editing.templateId) ?? null) : null;
  const taskTemplate = editingTask ? (all.find((template) => template.id === editingTask.templateId) ?? null) : null;
  const editedTask = editingTask?.taskId ? (taskTemplate?.tasks.find((task) => task.id === editingTask.taskId) ?? null) : null;

  function openTemplate(next: EditingTemplate, from: HTMLElement) {
    trigger.current = from;
    setEditing(next);
  }

  function openTask(next: EditingTask, from: HTMLElement) {
    trigger.current = from;
    void loadTaskDialog();
    setEditingTask(next);
  }

  async function removeTask(target: Removing) {
    setRemoval({ pending: true, failure: null });
    try {
      await taskRequests.remove(target.task);
      setRemoving(null);
      setRemoval({ pending: false, failure: null });
      toast.success(`Removed “${target.task.title}” from ${target.template.name}`);
    } catch (error) {
      setRemoval({ pending: false, failure: describeFailure(error) });
    }
  }

  return (
    <div className="flex flex-col gap-12">
      {SECTIONS.map(({ kind, description }) => {
        const list = all.filter((template) => template.kind === kind);
        const label = CHECKLIST_KIND[kind].label;
        return (
          <section key={kind} aria-labelledby={`templates-${kind}`} className="flex flex-col gap-5" data-testid={`templates-${kind}`}>
            <header className="flex flex-wrap items-end justify-between gap-4">
              <div className="flex flex-col gap-1">
                <h2 id={`templates-${kind}`} className="text-xl text-fg">
                  {label}
                </h2>
                <p className="max-w-prose text-sm text-fg-muted">{description}</p>
              </div>
              <Button
                variant="secondary"
                onPointerEnter={() => void loadTemplateDialog()}
                onFocus={() => void loadTemplateDialog()}
                onClick={(event) => openTemplate({ templateId: null, kind }, event.currentTarget)}
              >
                <Plus aria-hidden />
                New {label.toLowerCase()} template
              </Button>
            </header>
            {list.length === 0 ? (
              <p className="rounded-card border border-dashed border-grout-strong px-5 py-6 text-md text-fg-muted">
                No {label.toLowerCase()} templates yet, so no {label.toLowerCase()} checklist gets any tasks.
              </p>
            ) : (
              <ul className="grid gap-grout lg:grid-cols-2">
                {list.map((template) => (
                  <li key={template.id}>
                    <TemplateCard
                      template={template}
                      onEdit={(chosen, from) => openTemplate({ templateId: chosen.id, kind: chosen.kind }, from)}
                      onAddTask={(chosen, from) => openTask({ templateId: chosen.id, taskId: null }, from)}
                      onEditTask={(chosen, task, from) => openTask({ templateId: chosen.id, taskId: task.id }, from)}
                      onRemoveTask={(chosen, task) => {
                        setRemoval({ pending: false, failure: null });
                        setRemoving({ template: chosen, task });
                      }}
                    />
                  </li>
                ))}
              </ul>
            )}
          </section>
        );
      })}

      {editing && (editing.templateId === null || editedTemplate) && (
        <TemplateDialog
          template={editedTemplate}
          kind={editing.kind}
          departments={departmentRefs}
          requests={templateRequests}
          onSaved={(name, created) => {
            setEditing(null);
            toast.success(created ? `Created “${name}”` : `Saved “${name}”`);
          }}
          onStale={() => void templates.refetch()}
          onClose={() => setEditing(null)}
          returnFocus={trigger}
        />
      )}

      {editingTask && taskTemplate && (editingTask.taskId === null || editedTask) && (
        <TemplateTaskDialog
          template={taskTemplate}
          task={editedTask}
          requests={taskRequests}
          onSaved={(title, created) => {
            setEditingTask(null);
            toast.success(created ? `Added “${title}” to ${taskTemplate.name}` : `Saved “${title}”`);
          }}
          onStale={() => void templates.refetch()}
          onClose={() => setEditingTask(null)}
          returnFocus={trigger}
        />
      )}

      {removing && (
        <ConfirmDialog
          title={`Remove “${removing.task.title}”?`}
          description={`Checklists made from ${removing.template.name} from now on leave it out. Checklists already made keep their own copy.`}
          confirmLabel="Remove task"
          pendingLabel="Removing…"
          pending={removal.pending}
          onConfirm={() => void removeTask(removing)}
          onCancel={() => setRemoving(null)}
          alert={
            removal.failure && (
              <p role="alert" className="flex items-start gap-2.5 rounded-tile border border-vermilion/45 bg-vermilion/10 px-3 py-2.5 text-md text-fg">
                <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-vermilion" />
                <span>
                  <span className="font-medium">{removal.failure.title}.</span> {removal.failure.detail}
                </span>
              </p>
            )
          }
        />
      )}
    </div>
  );
}
