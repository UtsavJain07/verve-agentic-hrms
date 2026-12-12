"use client";

import { useEffect, useRef, useState, type RefObject } from "react";
import { useFieldArray, useForm, useWatch, type FieldPath } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { LoaderCircle, Plus, Trash2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { SelectField } from "@/components/ui/select-field";
import { TextAreaField } from "@/components/ui/text-area-field";
import { TextField } from "@/components/ui/text-field";
import { explainSaveFailure, isStale, type SaveAlert } from "@/lib/forms/save-failure";
import { newestFirst } from "@/lib/performance/cycles";
import {
  GOAL_STATUSES,
  createdGoalView,
  emptyGoalForm,
  emptyKeyResultRow,
  goalChanges,
  goalCreateFields,
  goalFieldFor,
  goalFormFor,
  goalFormSchema,
  keyResultFieldFor,
  withGoalPatch,
  withKeyResultChange,
  withNewKeyResult,
  type GoalCreateFields,
  type GoalFormInput,
  type GoalFormValues,
  type GoalPatch,
  type KeyResultFields,
  type SavedRecord,
} from "@/lib/performance/forms";
import { CYCLE_STATUS, GOAL_STATUS } from "@/lib/performance/labels";
import type { CycleView, GoalView, PersonView } from "@/lib/performance/types";

import { FailureAlert } from "./failure-alert";

/** A goal has at most this many key results; more stop being key. */
const MAX_KEY_RESULTS = 10;

/** The requests a save takes, supplied by the page (they carry the API client, If-Match and Idempotency-Key). */
export interface GoalRequests {
  createGoal: (fields: GoalCreateFields) => Promise<SavedRecord>;
  updateGoal: (goalId: string, version: number, patch: GoalPatch) => Promise<SavedRecord>;
  createKeyResult: (goalId: string, fields: KeyResultFields) => Promise<SavedRecord>;
  updateKeyResult: (keyResultId: string, version: number, patch: Partial<KeyResultFields>) => Promise<SavedRecord>;
}

export interface GoalDrawerProps {
  /** The goal to edit (kept current by the page), or null to add one. */
  goal: GoalView | null;
  /** Whose a new goal can be: the viewer first, then the people they may set goals for. */
  owners: readonly PersonView[];
  /** Whose a new goal is unless changed. */
  defaultOwnerId: string;
  cycles: readonly CycleView[];
  /** The cycle a new goal starts in, or null for none. */
  defaultCycleId: string | null;
  requests: GoalRequests;
  /** Everything is saved: the page refreshes its lists, closes the drawer and says so. */
  onSaved: (goalId: string, created: boolean) => void;
  /** The goal changed underneath the form: the page reloads it (what was typed stays). */
  onStale?: () => void;
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement | null>;
}

/** Which request of a save failed: the goal's own, or the key result in a row. */
type Step = { kind: "goal" } | { kind: "keyResult"; index: number };

/**
 * Adding or editing a goal: its title, description, cycle, due date and key
 * results (and, once it exists, its status). Saved key results cannot be
 * removed, only changed; where they stand is changed by checking in on the
 * card. Loaded when first opened.
 */
export default function GoalDrawer({
  goal,
  owners,
  defaultOwnerId,
  cycles,
  defaultCycleId,
  requests,
  onSaved,
  onStale,
  onClose,
  returnFocus,
}: GoalDrawerProps) {
  const [defaults] = useState<GoalFormInput>(() => (goal ? goalFormFor(goal) : emptyGoalForm(defaultOwnerId, defaultCycleId)));
  const form = useForm<GoalFormInput, unknown, GoalFormValues>({ resolver: zodResolver(goalFormSchema), defaultValues: defaults });
  const { fields, append, remove } = useFieldArray({ control: form.control, name: "key_results", keyName: "key" });
  const rows = useWatch({ control: form.control, name: "key_results" });
  const { errors } = form.formState;
  const [alert, setAlert] = useState<SaveAlert | null>(null);
  const [saving, setSaving] = useState(false);
  // What the API already has; each save sends only the difference from it.
  const saved = useRef<GoalView | null>(goal);

  useEffect(() => {
    // A reloaded goal (after someone else's change) is the new baseline, with its new versions.
    if (goal) {
      saved.current = goal;
    }
  }, [goal]);

  // A closed cycle takes no new goals, but a goal already in one keeps it on offer.
  const cycleChoices = newestFirst(cycles).filter((cycle) => cycle.status !== "closed" || cycle.id === goal?.cycleId);

  function showOnField(field: FieldPath<GoalFormInput>, message: string, first: boolean) {
    form.setError(field, { type: "server", message }, { shouldFocus: first });
  }

  async function save(values: GoalFormValues) {
    setAlert(null);
    setSaving(true);
    let step: Step = { kind: "goal" };
    try {
      let current = saved.current;
      if (current === null) {
        const owner = owners.find((person) => person.id === values.employee_id) ?? { id: values.employee_id, name: "", tileColor: "", title: null, department: null };
        const record = await requests.createGoal(goalCreateFields(values));
        current = createdGoalView(values, owner, record);
        saved.current = current;
      }
      const changes = goalChanges(current, values);
      if (Object.keys(changes.goal).length > 0) {
        const record = await requests.updateGoal(current.id, current.version, changes.goal);
        current = withGoalPatch(current, changes.goal, record.version);
        saved.current = current;
      }
      for (const created of changes.created) {
        step = { kind: "keyResult", index: created.index };
        const record = await requests.createKeyResult(current.id, created.fields);
        current = withNewKeyResult(current, created.fields, record);
        saved.current = current;
        // The row now stands for a saved key result, so trying again never adds it twice.
        form.setValue(`key_results.${created.index}.id`, record.id);
      }
      for (const change of changes.updated) {
        step = { kind: "keyResult", index: change.index };
        const record = await requests.updateKeyResult(change.id, change.version, change.patch);
        current = withKeyResultChange(current, change, record.version);
        saved.current = current;
      }
      onSaved(current.id, goal === null);
    } catch (error) {
      const failedStep = step;
      const explained = explainSaveFailure<FieldPath<GoalFormInput>>(error, {
        fieldFor: (apiField) => {
          if (failedStep.kind === "goal") {
            return goalFieldFor(apiField);
          }
          const field = keyResultFieldFor(apiField);
          return field === null ? null : (`key_results.${failedStep.index}.${field}` as const);
        },
        showOnField,
      });
      if (failedStep.kind === "keyResult" && saved.current !== null) {
        setAlert({
          title: "The goal is saved, but not every key result",
          detail: explained?.detail ?? `Check key result ${failedStep.index + 1} and save again.`,
        });
      } else {
        setAlert(explained);
      }
      if (isStale(error)) {
        onStale?.();
      }
    } finally {
      setSaving(false);
    }
  }

  const isNew = goal === null;
  return (
    <Drawer
      eyebrow="Goals"
      title={isNew ? "Add a goal" : "Edit goal"}
      description={isNew ? "Say what you aim for and how you will know: two to four key results work best." : "Change the goal or its key results. Check-ins happen on the card."}
      onClose={onClose}
      returnFocus={returnFocus}
      onSubmit={(event) => void form.handleSubmit(save)(event)}
      holdsInput
      className="md:w-[min(38rem,100vw)]"
      footer={
        <>
          {alert && <FailureAlert title={alert.title} detail={alert.detail} />}
          <div className="flex justify-end gap-3">
            <Button type="button" variant="secondary" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={saving} data-testid="save-goal">
              {saving && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
              {saving ? "Saving…" : isNew ? "Add goal" : "Save changes"}
            </Button>
          </div>
        </>
      }
    >
      <div className="flex flex-col gap-6">
        {isNew && owners.length > 1 && (
          <SelectField label="Whose goal" error={errors.employee_id?.message} {...form.register("employee_id")}>
            {owners.map((person, index) => (
              <option key={person.id} value={person.id}>
                {index === 0 ? `${person.name} (you)` : person.name}
              </option>
            ))}
          </SelectField>
        )}
        <TextField label="Goal" autoComplete="off" placeholder="Make payroll questions rare" error={errors.title?.message} {...form.register("title")} />
        <TextAreaField
          label="Why it matters (optional)"
          rows={3}
          maxLength={2_000}
          error={errors.description?.message}
          {...form.register("description")}
        />
        <div className="grid gap-4 sm:grid-cols-2">
          <SelectField label="Review cycle" error={errors.cycle_id?.message} {...form.register("cycle_id")}>
            <option value="">No cycle</option>
            {cycleChoices.map((cycle) => (
              <option key={cycle.id} value={cycle.id}>
                {cycle.name} ({CYCLE_STATUS[cycle.status].label.toLowerCase()})
              </option>
            ))}
          </SelectField>
          <TextField label="Due date" optional type="date" error={errors.due_on?.message} {...form.register("due_on")} />
          {!isNew && (
            <SelectField label="Status" hint="Done and dropped goals take no more check-ins." error={errors.status?.message} {...form.register("status")}>
              {GOAL_STATUSES.map((status) => (
                <option key={status} value={status}>
                  {GOAL_STATUS[status].label}
                </option>
              ))}
            </SelectField>
          )}
        </div>

        <fieldset className="flex flex-col gap-4">
          <legend className="eyebrow mb-1">Key results</legend>
          {fields.length === 0 && <p className="text-md text-fg-muted">No key results yet. Progress is measured by them, so add at least one.</p>}
          {fields.map((field, index) => {
            const savedRow = (rows[index]?.id ?? null) !== null;
            const rowErrors = errors.key_results?.[index];
            return (
              <fieldset key={field.key} className="grid gap-3 rounded-tile border border-grout bg-surface-1 p-4 sm:grid-cols-6" data-testid="key-result-row">
                <legend className="sr-only">Key result {index + 1}</legend>
                <TextField
                  className="sm:col-span-6"
                  label={`Key result ${index + 1}`}
                  autoComplete="off"
                  placeholder="Payroll tickets per month"
                  error={rowErrors?.title?.message}
                  {...form.register(`key_results.${index}.title`)}
                />
                <TextField
                  className="sm:col-span-2"
                  label="Start"
                  inputMode="decimal"
                  autoComplete="off"
                  error={rowErrors?.start?.message}
                  {...form.register(`key_results.${index}.start`)}
                />
                <TextField
                  className="sm:col-span-2"
                  label="Target"
                  inputMode="decimal"
                  autoComplete="off"
                  error={rowErrors?.target?.message}
                  {...form.register(`key_results.${index}.target`)}
                />
                <TextField
                  className="sm:col-span-2"
                  label="Unit"
                  optional
                  autoComplete="off"
                  placeholder="%"
                  error={rowErrors?.unit?.message}
                  {...form.register(`key_results.${index}.unit`)}
                />
                {savedRow ? (
                  <p className="text-sm text-fg-muted sm:col-span-6">Saved. Check in on the card to record where it stands.</p>
                ) : (
                  <Button type="button" variant="ghost" size="sm" className="w-fit sm:col-span-6" onClick={() => remove(index)}>
                    <Trash2 aria-hidden />
                    Remove key result {index + 1}
                  </Button>
                )}
              </fieldset>
            );
          })}
          {errors.key_results?.root?.message && <p className="text-sm text-fg">{errors.key_results.root.message}</p>}
          {fields.length < MAX_KEY_RESULTS && (
            <Button type="button" variant="secondary" size="sm" className="w-fit" onClick={() => append(emptyKeyResultRow())}>
              <Plus aria-hidden />
              Add a key result
            </Button>
          )}
        </fieldset>
      </div>
    </Drawer>
  );
}
