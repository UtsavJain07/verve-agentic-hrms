"use client";

import { useState, type RefObject } from "react";
import { Controller, useForm, useWatch } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";

import { FormDialog } from "@/components/ui/form-dialog";
import { problemStatus } from "@/lib/api/request";
import { SegmentedChoice } from "@/components/ui/segmented-choice";
import { TextField } from "@/components/ui/text-field";
import { explainSaveFailure, isStale, type SaveAlert } from "@/lib/forms/save-failure";
import { formatDate } from "@/lib/people/dates";
import {
  cycleChanges,
  cycleDates,
  cycleFieldFor,
  cycleFormFor,
  cycleFormSchema,
  defaultCycleName,
  emptyCycleForm,
  suggestedDues,
  type CycleCreateFields,
  type CycleFormInput,
  type CycleFormValues,
  type CyclePatch,
} from "@/lib/performance/cycles";
import { CYCLE_KIND } from "@/lib/performance/labels";
import type { CycleKind, CycleView } from "@/lib/performance/types";
import { isProblemOf } from "@/lib/problem-messages";

const KINDS = [
  { value: "h1", label: "H1 (January to June)" },
  { value: "h2", label: "H2 (July to December)" },
] as const;

/** The requests saving takes, supplied by the page. */
export interface CycleRequests {
  create: (fields: CycleCreateFields) => Promise<unknown>;
  update: (cycle: CycleView, patch: CyclePatch) => Promise<unknown>;
}

export interface CycleDialogProps {
  /** The draft cycle to edit, or null to create one. */
  cycle: CycleView | null;
  /** Every cycle, to suggest the half after the newest. */
  cycles: readonly CycleView[];
  /** "YYYY-MM-DD", for the first cycle's suggestion. */
  today: string;
  requests: CycleRequests;
  /** Saved: the page refreshes the cycles, closes the dialog and says so. */
  onSaved: (name: string, created: boolean) => void;
  onStale?: () => void;
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement | null>;
}

/**
 * HR creates a review cycle for a half year, or corrects a draft's dates.
 * Choosing the half or the year fills in its usual dates (and its name, until
 * someone renames it); the API checks that start ≤ self due ≤ manager due.
 * Loaded when first opened.
 */
export default function CycleDialog({ cycle, cycles, today, requests, onSaved, onStale, onClose, returnFocus }: CycleDialogProps) {
  const [defaults] = useState<CycleFormInput>(() => (cycle ? cycleFormFor(cycle) : emptyCycleForm(today, cycles)));
  const form = useForm<CycleFormInput, unknown, CycleFormValues>({ resolver: zodResolver(cycleFormSchema), defaultValues: defaults });
  const { errors } = form.formState;
  const [kindValue, yearValue] = useWatch({ control: form.control, name: ["kind", "year"] });
  const [alert, setAlert] = useState<SaveAlert | null>(null);
  const [saving, setSaving] = useState(false);
  // The name the form last suggested: it follows the half and year until someone types another.
  const [suggestedName, setSuggestedName] = useState(defaults.name);

  /** Fills in the usual due dates (and name) for the chosen half and year. */
  function refill() {
    const { kind, year, name } = form.getValues();
    const dues = suggestedDues(kind, year);
    if (dues === null) {
      return;
    }
    form.setValue("self_due", dues.self_due, { shouldDirty: true });
    form.setValue("manager_due", dues.manager_due, { shouldDirty: true });
    const suggestion = defaultCycleName(kind, Number(year));
    if (name === suggestedName) {
      form.setValue("name", suggestion, { shouldDirty: true });
    }
    setSuggestedName(suggestion);
  }

  async function save(values: CycleFormValues) {
    setAlert(null);
    if (cycle && Object.keys(cycleChanges(cycle, values)).length === 0) {
      onClose();
      return;
    }
    setSaving(true);
    try {
      if (cycle) {
        await requests.update(cycle, cycleChanges(cycle, values));
      } else {
        await requests.create(values);
      }
      onSaved(values.name, cycle === null);
    } catch (error) {
      // A 409 that is not about the cycle's state is the unique half year: there is one already.
      if (problemStatus(error) === 409 && !isProblemOf(error, "cycle-state")) {
        form.setError("year", { type: "server", message: "There is already a cycle for this half year." }, { shouldFocus: true });
      } else {
        setAlert(
          explainSaveFailure(error, {
            fieldFor: cycleFieldFor,
            showOnField: (field, message, first) => form.setError(field, { type: "server", message }, { shouldFocus: first }),
          }),
        );
      }
      if (isStale(error)) {
        onStale?.();
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <FormDialog
      eyebrow="Review cycles"
      title={cycle ? `Edit ${cycle.name}` : "New review cycle"}
      description={cycle ? "The name and due dates can change until the cycle starts." : "One cycle per half year. Starting it creates everyone's reviews."}
      submitLabel={cycle ? "Save changes" : "Create cycle"}
      pendingLabel="Saving…"
      pending={saving}
      alert={alert}
      onSubmit={(event) => void form.handleSubmit(save)(event)}
      onClose={onClose}
      returnFocus={returnFocus}
    >
      <div className="grid gap-4 sm:grid-cols-2">
        {cycle ? (
          <p className="text-md text-fg sm:col-span-2">
            {CYCLE_KIND[cycle.kind]}, {cycle.year}
          </p>
        ) : (
          <>
            <Controller
              control={form.control}
              name="kind"
              render={({ field }) => (
                <SegmentedChoice<CycleKind>
                  legend="Half year"
                  className="sm:col-span-2"
                  choices={KINDS}
                  value={field.value}
                  onChange={(kind) => {
                    field.onChange(kind);
                    refill();
                  }}
                />
              )}
            />
            <TextField label="Year" inputMode="numeric" autoComplete="off" error={errors.year?.message} {...form.register("year", { onChange: refill })} />
          </>
        )}
        <TextField label="Name" autoComplete="off" error={errors.name?.message} {...form.register("name")} />
        <HalfYearDates kind={kindValue} year={yearValue} />
        <TextField label="Self reviews due" type="date" error={errors.self_due?.message} {...form.register("self_due")} />
        <TextField label="Manager reviews due" type="date" error={errors.manager_due?.message} {...form.register("manager_due")} />
      </div>
    </FormDialog>
  );
}

/** When the half year runs: its dates follow from the half and the year. */
function HalfYearDates({ kind, year }: { kind: CycleKind; year: string }) {
  const dues = suggestedDues(kind, year);
  const dates = dues === null ? null : cycleDates(kind, Number(year));
  return (
    <p className="self-end pb-2 text-sm text-fg-muted" aria-live="polite">
      {dates === null ? "Runs for the half year chosen." : `Runs ${formatDate(dates.starts_on)} to ${formatDate(dates.ends_on)}.`}
    </p>
  );
}
