"use client";

import { useRef, useState } from "react";
import { useFieldArray, useForm, useWatch, type FieldPath } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { ArrowDown, ArrowUp, CircleCheck, CircleAlert, LoaderCircle, Plus, Send, Trash2 } from "lucide-react";

import { FailureAlert } from "@/components/performance/failure-alert";
import { Button } from "@/components/ui/button";
import { TextAreaField } from "@/components/ui/text-area-field";
import { TextField } from "@/components/ui/text-field";
import { problemStatus } from "@/lib/api/request";
import { explainSaveFailure, isStale, type SaveAlert } from "@/lib/forms/save-failure";
import {
  DESCRIPTION_MAX,
  MAX_CRITERIA,
  MIN_CRITERIA,
  NAME_MAX,
  WEIGHT_TOTAL,
  emptyCriterionRow,
  rebalanceWeights,
  rubricBody,
  rubricFormFor,
  rubricFormSchema,
  weightTotal,
  weightsAfterAdding,
  weightsAfterRemoving,
  type Rubric,
  type RubricCriterionIn,
  type RubricFormValues,
} from "@/lib/recruiting/rubric";

import { WeightControl } from "./weight-control";

type Field = FieldPath<RubricFormValues>;

/** The requests behind the editor's two buttons, supplied by the page (they carry If-Match). */
export interface RubricRequests {
  /** Saves the criteria: creates the draft when `rubric` is null, else replaces its criteria. */
  save: (rubric: Rubric | null, body: { criteria: RubricCriterionIn[] }) => Promise<Rubric>;
  /** Sends a saved draft for approval. */
  submit: (rubric: Rubric) => Promise<Rubric>;
}

interface RubricEditorProps {
  /** The draft being edited, or null for one not saved yet. */
  rubric: Rubric | null;
  initial: RubricFormValues;
  requests: RubricRequests;
  /** The draft was saved (or created): the page keeps it. */
  onSaved: (rubric: Rubric) => void;
  /** The draft is waiting for approval now. */
  onSubmitted: (rubric: Rubric) => void;
  /** The draft changed underneath the form: the page reads it again. */
  onStale: () => void;
  /** Leaves a rubric that was never saved; absent for a saved draft. */
  onDiscard?: () => void;
}

/** The API's "criteria/2/name" pointer as the form's field, or null. */
function fieldFor(apiField: string, deeper: string[]): Field | null {
  const [index, name] = deeper;
  if (apiField !== "criteria") {
    return null;
  }
  if (index === undefined || name === undefined) {
    return "criteria";
  }
  const formName = name === "must_have" ? "mustHave" : name;
  return ["name", "description", "weight", "mustHave"].includes(formName) ? (`criteria.${Number(index)}.${formName}` as Field) : "criteria";
}

/**
 * A rubric draft's criteria, four to eight rows of a name, what evidence of
 * it looks like, whether it is a must-have, and a weight. Weights always add
 * up to 100: changing one shares the difference among the others in
 * proportion. Rows are added, removed and reordered with buttons. "Save"
 * keeps the draft; "Send for approval" saves it first if it changed.
 */
export function RubricEditor({ rubric, initial, requests, onSaved, onSubmitted, onStale, onDiscard }: RubricEditorProps) {
  const form = useForm<RubricFormValues>({ resolver: zodResolver(rubricFormSchema), defaultValues: initial });
  const { fields, append, remove, move } = useFieldArray({ control: form.control, name: "criteria", keyName: "key" });
  const rows = useWatch({ control: form.control, name: "criteria" }) ?? [];
  const weights = rows.map((row) => row.weight);
  const total = weightTotal(weights);
  const { errors, isDirty, isSubmitted } = form.formState;
  const [alert, setAlert] = useState<SaveAlert | null>(null);
  const [busy, setBusy] = useState<"save" | "submit" | null>(null);
  const [announcement, setAnnouncement] = useState("");
  const list = useRef<HTMLOListElement>(null);
  // The draft as last saved: a second save replaces it, with its newer version.
  const saved = useRef<Rubric | null>(rubric);

  function setWeights(next: readonly number[]) {
    next.forEach((weight, index) => form.setValue(`criteria.${index}.weight`, weight, { shouldDirty: true, shouldValidate: isSubmitted }));
  }

  function labelOf(index: number): string {
    return rows[index]?.name.trim() || `criterion ${index + 1}`;
  }

  function changeWeight(index: number, weight: number) {
    setWeights(rebalanceWeights(weights, index, weight));
  }

  function addRow() {
    const next = weightsAfterAdding(weights);
    append(emptyCriterionRow(next.at(-1) ?? 0), { focusName: `criteria.${weights.length}.name` });
    setWeights(next.slice(0, -1));
    setAnnouncement(`Added criterion ${weights.length + 1}. The weights were shared again.`);
  }

  function removeRow(index: number) {
    const label = labelOf(index);
    const next = weightsAfterRemoving(weights, index);
    remove(index);
    setWeights(next);
    setAnnouncement(`Removed ${label}. Its weight went to the others.`);
    const focusIndex = Math.min(index, next.length - 1);
    requestAnimationFrame(() => form.setFocus(`criteria.${focusIndex}.name`));
  }

  function moveRow(index: number, to: number) {
    const key = fields[index]?.key;
    const label = labelOf(index);
    move(index, to);
    setAnnouncement(`Moved ${label} to position ${to + 1} of ${fields.length}.`);
    // The row moved in the page; the button pressed (or, at an end, its pair) keeps the focus.
    const direction = to < index ? "up" : "down";
    requestAnimationFrame(() => {
      const wanted = list.current?.querySelector<HTMLButtonElement>(`[data-row="${key}"] [data-move="${direction}"]:not(:disabled)`);
      const fallback = list.current?.querySelector<HTMLButtonElement>(`[data-row="${key}"] [data-move="${direction === "up" ? "down" : "up"}"]`);
      (wanted ?? fallback)?.focus();
    });
  }

  function showOnField(field: Field, message: string, first: boolean) {
    form.setError(field, { type: "server", message }, { shouldFocus: first });
  }

  async function saveValues(values: RubricFormValues): Promise<Rubric> {
    const record = await requests.save(saved.current, rubricBody(values));
    saved.current = record;
    // The saved criteria carry their ids now, so the next save keeps them.
    form.reset(rubricFormFor(record.criteria));
    onSaved(record);
    return record;
  }

  async function run(action: "save" | "submit", values: RubricFormValues) {
    setAlert(null);
    setBusy(action);
    try {
      const current = saved.current === null || isDirty || action === "save" ? await saveValues(values) : saved.current;
      if (action === "submit") {
        onSubmitted(await requests.submit(current));
      }
    } catch (error) {
      setAlert(explainSaveFailure<Field>(error, { fieldFor, showOnField }));
      // A stale version, or a draft someone else submitted or replaced meanwhile: the page reads it again.
      if (isStale(error) || problemStatus(error) === 409) {
        onStale();
      }
    } finally {
      setBusy(null);
    }
  }

  const listError = errors.criteria?.root?.message ?? errors.criteria?.message;

  return (
    <form
      noValidate
      aria-label="Rubric criteria"
      className="flex flex-col gap-5"
      onSubmit={(event) => void form.handleSubmit((values) => run("save", values))(event)}
      data-testid="rubric-editor"
    >
      <ol ref={list} className="flex flex-col gap-4">
        {fields.map((field, index) => {
          const rowErrors = errors.criteria?.[index];
          const label = labelOf(index);
          return (
            <li key={field.key} data-row={field.key} className="rounded-tile border border-grout bg-surface-1 p-4" data-testid="criterion-row">
              <fieldset className="flex flex-col gap-4">
                <legend className="sr-only">
                  Criterion {index + 1} of {fields.length}
                  {rows[index]?.name.trim() ? `: ${rows[index]?.name.trim()}` : ""}
                </legend>
                <div className="flex items-center justify-between gap-3">
                  <p aria-hidden className="font-mono text-sm text-fg-muted tabular-nums">
                    {String(index + 1).padStart(2, "0")}
                  </p>
                  <div className="flex items-center gap-1">
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      aria-label={`Move ${label} up`}
                      disabled={index === 0 || busy !== null}
                      onClick={() => moveRow(index, index - 1)}
                      data-move="up"
                    >
                      <ArrowUp aria-hidden />
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      aria-label={`Move ${label} down`}
                      disabled={index === fields.length - 1 || busy !== null}
                      onClick={() => moveRow(index, index + 1)}
                      data-move="down"
                    >
                      <ArrowDown aria-hidden />
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      aria-label={`Remove ${label}`}
                      disabled={fields.length <= MIN_CRITERIA || busy !== null}
                      onClick={() => removeRow(index)}
                    >
                      <Trash2 aria-hidden />
                    </Button>
                  </div>
                </div>
                <div className="grid gap-4 md:grid-cols-[minmax(0,1fr)_auto] md:items-end">
                  <TextField label="Name" maxLength={NAME_MAX} error={rowErrors?.name?.message} {...form.register(`criteria.${index}.name`)} />
                  <label className="flex h-10 cursor-pointer items-center gap-2.5 rounded-tile border border-grout px-3 text-md text-fg has-checked:border-terracotta/50">
                    <input type="checkbox" className="size-4 shrink-0 accent-terracotta" {...form.register(`criteria.${index}.mustHave`)} />
                    Must-have
                  </label>
                </div>
                <TextAreaField
                  label="What evidence of it looks like"
                  rows={2}
                  maxLength={DESCRIPTION_MAX}
                  error={rowErrors?.description?.message}
                  {...form.register(`criteria.${index}.description`)}
                />
                <WeightControl
                  label={label}
                  value={rows[index]?.weight ?? 0}
                  onChange={(weight) => changeWeight(index, weight)}
                  disabled={busy !== null}
                  error={rowErrors?.weight?.message}
                />
              </fieldset>
            </li>
          );
        })}
      </ol>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <Button type="button" variant="secondary" disabled={fields.length >= MAX_CRITERIA || busy !== null} onClick={addRow}>
          <Plus aria-hidden />
          Add a criterion
        </Button>
        <WeightTotal total={total} />
      </div>
      <p className="text-sm text-fg-muted">
        Weights always add up to {WEIGHT_TOTAL}: changing one shares the difference among the others. {MIN_CRITERIA} to {MAX_CRITERIA} criteria.
      </p>
      <p role="status" className="sr-only">
        {announcement}
      </p>

      {listError && (
        <p className="flex items-start gap-1.5 text-sm text-fg" role="alert">
          <CircleAlert aria-hidden className="mt-0.5 size-3.5 shrink-0 text-vermilion" />
          {listError}
        </p>
      )}
      {alert && <FailureAlert title={alert.title} detail={alert.detail} />}

      <div className="flex flex-wrap justify-end gap-3">
        {onDiscard && (
          <Button type="button" variant="ghost" disabled={busy !== null} onClick={onDiscard}>
            Discard
          </Button>
        )}
        <Button type="submit" variant="secondary" disabled={busy !== null} data-testid="save-rubric">
          {busy === "save" && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
          {busy === "save" ? "Saving…" : "Save"}
        </Button>
        <Button
          type="button"
          disabled={busy !== null}
          onClick={(event) => void form.handleSubmit((values) => run("submit", values))(event)}
          data-testid="submit-rubric"
        >
          {busy === "submit" ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <Send aria-hidden />}
          {busy === "submit" ? "Sending…" : "Send for approval"}
        </Button>
      </div>
    </form>
  );
}

/** The weights' sum as it stands, with a tick when it is 100. */
function WeightTotal({ total }: { total: number }) {
  const right = total === WEIGHT_TOTAL;
  return (
    <p className="flex items-center gap-2 text-md text-fg tabular-nums" data-testid="weight-total">
      {right ? <CircleCheck aria-hidden className="size-4 text-jade" /> : <CircleAlert aria-hidden className="size-4 text-marigold" />}
      Total {total} of {WEIGHT_TOTAL}
    </p>
  );
}
