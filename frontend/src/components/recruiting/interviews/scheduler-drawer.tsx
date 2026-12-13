"use client";

import { useState, type FormEvent, type RefObject } from "react";
import { queryOptions, useQuery } from "@tanstack/react-query";
import { Building2, CalendarClock, CircleAlert, Clock3, LoaderCircle, Video } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { SegmentedChoice } from "@/components/ui/segmented-choice";
import { SelectField } from "@/components/ui/select-field";
import { TextField } from "@/components/ui/text-field";
import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";
import type { Absence } from "@/lib/api/types";
import { explainSaveFailure, type SaveAlert } from "@/lib/forms/save-failure";
import { describeFailure, isProblemOf } from "@/lib/problem-messages";
import {
  COMPANY_ZONE,
  COMPANY_ZONE_NAME,
  INTERVIEW_KINDS,
  INTERVIEW_MODES,
  durationChoices,
  firstSchedulerProblem,
  formatDuration,
  formatSlot,
  leaveOnDay,
  schedulerProblems,
  slotOf,
  startTimeChoices,
  type InterviewKind,
  type InterviewMode,
  type PanelLeave,
  type SchedulerField,
  type SchedulerForm,
} from "@/lib/recruiting/interviews";
import { isIsoDate } from "@/lib/time/calendar";

import { focusField } from "./focus-field";
import { PanelPicker } from "./panel-picker";

/** Refusals about the interview itself, which the alert explains in Verve's words. */
const INTERVIEW_PROBLEMS = ["interview-slot", "panel-invalid", "interview-state"];

/** The form's field for each body field the API may complain about. */
const API_FIELDS: Readonly<Record<string, SchedulerField>> = {
  kind: "kind",
  starts_at: "start",
  ends_at: "minutes",
  mode: "mode",
  location_id: "locationId",
  panel: "panel",
};

const MODE_CHOICES = INTERVIEW_MODES.map((mode) => ({ ...mode, icon: mode.value === "video" ? Video : Building2 }));

const NOBODY_AWAY: ReadonlyMap<string, PanelLeave> = new Map();

/** Who is out on `date`, from the public availability: dates and status only, never the kind of leave. */
function availabilityOn(date: string) {
  return queryOptions({
    queryKey: queryKeys.availability(date, date),
    queryFn: ({ signal }) => unwrap(api.GET("/availability", { params: { query: { from: date, to: date } }, signal })),
    enabled: isIsoDate(date),
    staleTime: 60_000,
  });
}

export interface SchedulerDrawerProps {
  /** A new interview, or moving one (its kind then stays as it is). */
  purpose: "schedule" | "reschedule";
  candidateName: string;
  initial: SchedulerForm;
  /** Moving an interview: the people whose scorecard is in, who stay on its panel. */
  lockedPanel?: readonly string[];
  /** The offices an interview can be held at. */
  offices: readonly { id: string; name: string }[];
  /** The API's clock: the company's date and the time now (an interview starts in the future by it). */
  today: string;
  now: number;
  /** Sends the form; settles once the API has it, and rejects with its problem when it refused it. */
  onSubmit: (form: SchedulerForm) => Promise<unknown>;
  /** Closing is the parent's job: the drawer is mounted only while it is open. */
  onClose: () => void;
  /** Where focus returns after closing, usually the button that opened the drawer. */
  returnFocus?: RefObject<HTMLElement | null>;
}

/**
 * Scheduling an interview, or moving one: its kind, the day, start and
 * length in India Standard Time (read back with the zone, whatever the
 * device's clock says), a video call or an office, and the panel with each
 * person's leave for that day beside them. Loaded when first opened.
 */
export default function SchedulerDrawer(props: SchedulerDrawerProps) {
  const { purpose, candidateName, initial, lockedPanel, offices, today, now, onSubmit, onClose, returnFocus } = props;
  const [form, setForm] = useState<SchedulerForm>(initial);
  const [checked, setChecked] = useState(false);
  const [sending, setSending] = useState(false);
  const [alert, setAlert] = useState<SaveAlert | null>(null);
  const [serverErrors, setServerErrors] = useState<Partial<Record<SchedulerField, string>>>({});

  const availability = useQuery(availabilityOn(form.date));
  const problems = schedulerProblems(form, now);
  const errorOf = (field: SchedulerField) => (checked ? problems[field] : undefined) ?? serverErrors[field];
  const slot = slotOf(form.date, form.start, form.minutes);
  const leave = leaveFor(form, availability.data, availability.isError);
  const moving = purpose === "reschedule";

  function change(patch: Partial<SchedulerForm>) {
    setForm((current) => ({ ...current, ...patch }));
  }

  async function send() {
    setAlert(null);
    setServerErrors({});
    setSending(true);
    try {
      await onSubmit(form);
    } catch (error) {
      setAlert(explain(error, (field, message) => setServerErrors((all) => ({ ...all, [field]: message }))));
    } finally {
      setSending(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setChecked(true);
    const first = firstSchedulerProblem(problems);
    if (first !== null) {
      focusField(event.currentTarget, first);
      return;
    }
    if (!sending) {
      void send();
    }
  }

  return (
    <Drawer
      eyebrow="Interview"
      title={moving ? "Move the interview" : "Schedule an interview"}
      description={`With ${candidateName}. Times are ${COMPANY_ZONE_NAME}.`}
      onClose={onClose}
      returnFocus={returnFocus}
      onSubmit={submit}
      holdsInput
      footer={
        <>
          {alert && <SaveAlertBox alert={alert} />}
          <div className="flex justify-end gap-3">
            <Button type="button" variant="secondary" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={sending}>
              {sending ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <CalendarClock aria-hidden />}
              {submitLabel(moving, sending)}
            </Button>
          </div>
        </>
      }
    >
      <div className="flex flex-col gap-6">
        <SelectField
          data-field="kind"
          label="Kind of interview"
          value={form.kind}
          onChange={(event) => change({ kind: event.target.value as InterviewKind })}
          disabled={moving}
          hint={moving ? "The kind stays when an interview moves." : undefined}
          error={errorOf("kind")}
        >
          {INTERVIEW_KINDS.map((kind) => (
            <option key={kind.value} value={kind.value}>
              {kind.label}
            </option>
          ))}
        </SelectField>

        <fieldset className="flex flex-col gap-3">
          <legend className="mb-1 text-md font-medium text-fg">When</legend>
          <div className="grid gap-4 sm:grid-cols-3">
            <TextField
              data-field="date"
              type="date"
              label="Day"
              min={today}
              value={form.date}
              onChange={(event) => change({ date: event.target.value })}
              error={errorOf("date")}
            />
            <SelectField
              data-field="start"
              label={`Start (${COMPANY_ZONE})`}
              value={form.start}
              onChange={(event) => change({ start: event.target.value })}
              error={errorOf("start")}
            >
              {startTimeChoices(initial.start).map((time) => (
                <option key={time} value={time}>
                  {time}
                </option>
              ))}
            </SelectField>
            <SelectField
              data-field="minutes"
              label="Length"
              value={form.minutes}
              onChange={(event) => change({ minutes: Number(event.target.value) })}
              error={errorOf("minutes")}
            >
              {durationChoices(initial.minutes).map((minutes) => (
                <option key={minutes} value={minutes}>
                  {formatDuration(minutes)}
                </option>
              ))}
            </SelectField>
          </div>
          <p className="flex items-center gap-2 text-md text-fg" data-testid="slot-preview">
            <Clock3 aria-hidden className="size-4 shrink-0 text-fg-muted" />
            {slot ? formatSlot(slot.startsAt, slot.endsAt) : "Choose a day and a start time."}
          </p>
          <p className="text-sm text-fg-muted">
            Times are in {COMPANY_ZONE_NAME} ({COMPANY_ZONE}), the offices&apos; time, whatever your device&apos;s clock says.
          </p>
        </fieldset>

        <div className="flex flex-col gap-3">
          <SegmentedChoice legend="Where" choices={MODE_CHOICES} value={form.mode} onChange={(mode: InterviewMode) => change({ mode })} />
          {form.mode === "onsite" ? (
            <SelectField
              data-field="locationId"
              label="Office"
              value={form.locationId}
              onChange={(event) => change({ locationId: event.target.value })}
              error={errorOf("locationId")}
            >
              <option value="">Choose an office</option>
              {offices.map((office) => (
                <option key={office.id} value={office.id}>
                  {office.name}
                </option>
              ))}
            </SelectField>
          ) : (
            <p className="text-sm text-fg-muted">The interview gets its own video link once it is scheduled.</p>
          )}
        </div>

        <fieldset className="flex flex-col gap-3" data-field="panel">
          <legend className="mb-1 text-md font-medium text-fg">Panel</legend>
          <PanelPicker panel={form.panel} onChange={(panel) => change({ panel })} leave={leave} locked={lockedPanel} error={errorOf("panel")} />
          {availability.isError && <p className="text-sm text-fg-muted">Leave for that day could not be checked just now.</p>}
        </fieldset>
      </div>
    </Drawer>
  );
}

/** Who on the panel is away on the form's day; null while that is still being looked up. */
function leaveFor(form: SchedulerForm, absences: Absence[] | undefined, failed: boolean): ReadonlyMap<string, PanelLeave> | null {
  if (!isIsoDate(form.date) || failed) {
    return NOBODY_AWAY;
  }
  return absences ? leaveOnDay(absences, form.date, form.start, form.minutes) : null;
}

function submitLabel(moving: boolean, sending: boolean): string {
  if (moving) {
    return sending ? "Moving…" : "Move interview";
  }
  return sending ? "Scheduling…" : "Schedule interview";
}

/** A refusal in plain words: the interview's own problems with Verve's headline, anything else as every form explains it. */
function explain(error: unknown, showOnField: (field: SchedulerField, message: string) => void): SaveAlert | null {
  if (INTERVIEW_PROBLEMS.some((slug) => isProblemOf(error, slug))) {
    return describeFailure(error);
  }
  return explainSaveFailure<SchedulerField>(error, { fieldFor: (apiField) => API_FIELDS[apiField] ?? null, showOnField });
}

function SaveAlertBox({ alert }: { alert: SaveAlert }) {
  return (
    <div role="alert" className="flex items-start gap-2.5 rounded-tile border border-vermilion/45 bg-vermilion/10 px-3 py-2.5">
      <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-vermilion" />
      <p className="text-md text-fg">
        <span className="font-medium">{alert.title}.</span> {alert.detail}
      </p>
    </div>
  );
}
