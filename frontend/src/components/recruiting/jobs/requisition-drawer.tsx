"use client";

import { useState, type FormEvent, type RefObject } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { LoaderCircle, SquareKanban } from "lucide-react";
import { toast } from "sonner";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { FailureAlert } from "@/components/performance/failure-alert";
import { FactList, NotGiven, type Fact } from "@/components/profile/fact-list";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Drawer } from "@/components/ui/drawer";
import { SegmentedChoice } from "@/components/ui/segmented-choice";
import { SelectField } from "@/components/ui/select-field";
import { Skeleton } from "@/components/ui/skeleton";
import { TextAreaField } from "@/components/ui/text-area-field";
import { TextField } from "@/components/ui/text-field";
import { useViewer } from "@/components/session/viewer-provider";
import { StateStepper } from "@/components/verve/state-stepper";
import { explainSaveFailure, isStale, type SaveAlert } from "@/lib/forms/save-failure";
import { Markdown } from "@/lib/markdown/render";
import { formatDate } from "@/lib/people/dates";
import { EMPLOYMENT_TYPE_LABELS } from "@/lib/people/labels";
import { departmentsOptions, locationsOptions } from "@/lib/people/queries";
import { gradeChoices, type GradeOption } from "@/lib/performance/grades";
import { gradesOptions } from "@/lib/performance/grade-query";
import { describeFailure } from "@/lib/problem-messages";
import { useRequisitionRequests, type CloseJobInput } from "@/lib/recruiting/mutations";
import { requisitionOptions } from "@/lib/recruiting/queries";
import {
  DESCRIPTION_MAX,
  EMPLOYMENT_TYPES,
  emptyRequisitionForm,
  requisitionChanges,
  requisitionFieldFor,
  requisitionFormFor,
  requisitionFormSchema,
  toRequisitionFields,
  type RequisitionField,
  type RequisitionFormInput,
} from "@/lib/recruiting/requisition-form";
import { REQUISITION_STEPS, hasPipeline, hiredText, requisitionStep } from "@/lib/recruiting/requisitions";
import type { PersonChoice, RequisitionAction, RequisitionView } from "@/lib/recruiting/types";
import type { Viewer } from "@/lib/session/viewer";
import { companyDateOf } from "@/lib/recruiting/pipeline";

import { CloseJobDialog } from "./close-job-dialog";
import { PersonSearchField } from "./person-search-field";
import { RequisitionStatusBadge } from "./requisition-status-badge";

/** The company's time zone, for the dates a job opened and closed. */
const COMPANY_TIME_ZONE = "Asia/Kolkata";

interface RequisitionDrawerProps {
  /** The job to show, or null for a new one. */
  jobId: string | null;
  /** Closing is the parent's job: the drawer is mounted only while it is open. */
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement | null>;
}

/**
 * A job's drawer: where it stands (Draft, Pending approval, Open, Closed, with
 * On hold as a badge), its details and description, and the steps the viewer
 * may take next, as the API lists them. Edit, and New job, turn it into the
 * form; a new job is saved as a draft and stays open here, ready to submit.
 */
export default function RequisitionDrawer({ jobId, onClose, returnFocus }: RequisitionDrawerProps) {
  const [currentId, setCurrentId] = useState(jobId);
  const [editing, setEditing] = useState(jobId === null);
  const requisition = useQuery({ ...requisitionOptions(currentId ?? ""), enabled: currentId !== null });

  if (currentId === null || editing) {
    const job = currentId === null ? null : (requisition.data ?? null);
    if (currentId !== null && job === null) {
      return <LoadingDrawer onClose={onClose} returnFocus={returnFocus} problem={requisition.error} onRetry={() => void requisition.refetch()} />;
    }
    return (
      <RequisitionForm
        requisition={job}
        onSaved={(saved) => {
          setCurrentId(saved.id);
          setEditing(false);
        }}
        onCancel={() => (currentId === null ? onClose() : setEditing(false))}
        onClose={onClose}
        returnFocus={returnFocus}
      />
    );
  }
  if (requisition.data === undefined) {
    return <LoadingDrawer onClose={onClose} returnFocus={returnFocus} problem={requisition.error} onRetry={() => void requisition.refetch()} />;
  }
  return <RequisitionDetails requisition={requisition.data} onEdit={() => setEditing(true)} onDeleted={onClose} onClose={onClose} returnFocus={returnFocus} />;
}

function LoadingDrawer({ onClose, returnFocus, problem, onRetry }: { onClose: () => void; returnFocus?: RefObject<HTMLElement | null>; problem: Error | null; onRetry: () => void }) {
  return (
    <Drawer eyebrow="Job" title="Job" description={problem ? "This job could not be opened." : "Opening the job."} onClose={onClose} returnFocus={returnFocus}>
      {problem ? (
        <InlineProblem error={problem} onRetry={onRetry} />
      ) : (
        <div role="status" className="flex flex-col gap-4">
          <span className="sr-only">Loading the job</span>
          <Skeleton className="h-16" />
          <Skeleton className="h-64 rounded-card" />
        </div>
      )}
    </Drawer>
  );
}

/** The buttons for a job's next steps, in the order they are offered. */
const ACTIONS: readonly { action: Exclude<RequisitionAction, "update" | "add_application">; label: string; tone: "primary" | "secondary" }[] = [
  { action: "submit", label: "Submit for approval", tone: "primary" },
  { action: "reopen", label: "Reopen", tone: "primary" },
  { action: "hold", label: "Put on hold", tone: "secondary" },
  { action: "withdraw", label: "Withdraw the request", tone: "secondary" },
  { action: "close", label: "Close the job", tone: "secondary" },
  { action: "delete", label: "Delete the draft", tone: "secondary" },
];

/** What each step did, for the toast that confirms it. */
const DONE: Record<"submit" | "reopen" | "hold" | "withdraw", string> = {
  submit: "Sent for approval",
  reopen: "Reopened",
  hold: "Put on hold",
  withdraw: "Back to draft",
};

function gradeBand(requisition: RequisitionView) {
  return requisition.gradeFrom && requisition.gradeTo ? `${requisition.gradeFrom} to ${requisition.gradeTo}` : <NotGiven>No band</NotGiven>;
}

function dateOf(timestamp: string | null) {
  return timestamp ? formatDate(companyDateOf(timestamp, COMPANY_TIME_ZONE)) : <NotGiven>Not yet</NotGiven>;
}

interface RequisitionDetailsProps {
  requisition: RequisitionView;
  onEdit: () => void;
  onDeleted: () => void;
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement | null>;
}

function RequisitionDetails({ requisition, onEdit, onDeleted, onClose, returnFocus }: RequisitionDetailsProps) {
  const requests = useRequisitionRequests();
  const [busy, setBusy] = useState<RequisitionAction | null>(null);
  const [closing, setClosing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const step = requisitionStep(requisition.status);
  const allowed = new Set(requisition.allowedActions);
  const facts: Fact[] = [
    { term: "Department", detail: requisition.department },
    { term: "Office", detail: requisition.office },
    { term: "Employment", detail: EMPLOYMENT_TYPE_LABELS[requisition.employmentType] },
    { term: "Grade band", detail: gradeBand(requisition) },
    { term: "Openings", detail: hiredText(requisition) },
    { term: "Hiring manager", detail: requisition.hiringManager.name },
    { term: "Opened", detail: dateOf(requisition.openedAt) },
  ];
  if (requisition.status === "closed") {
    facts.push({ term: "Closed", detail: dateOf(requisition.closedAt) });
    facts.push({ term: "Why", detail: requisition.closedReason === "filled" ? "Every opening is filled" : "The hiring was called off" });
  }

  async function run(action: "submit" | "reopen" | "hold" | "withdraw") {
    setBusy(action);
    try {
      await requests[action](requisition);
      toast.success(`${requisition.title}: ${DONE[action].toLowerCase()}`);
    } catch (error) {
      const { title, detail } = describeFailure(error);
      toast.error(`${requisition.title} did not change: ${title.toLowerCase()}`, { description: detail });
      if (isStale(error)) {
        void requests.refresh();
      }
    } finally {
      setBusy(null);
    }
  }

  async function close(input: CloseJobInput) {
    setBusy("close");
    try {
      await requests.close(requisition, input);
      setClosing(false);
      toast.success(`${requisition.title} is closed`);
    } finally {
      setBusy(null);
    }
  }

  async function remove() {
    setBusy("delete");
    try {
      await requests.remove(requisition);
      toast.success(`The draft ${requisition.title} is deleted`);
      onDeleted();
    } catch (error) {
      const { title, detail } = describeFailure(error);
      toast.error(`${requisition.title} was not deleted: ${title.toLowerCase()}`, { description: detail });
      setDeleting(false);
    } finally {
      setBusy(null);
    }
  }

  const offered = ACTIONS.filter(({ action }) => allowed.has(action));
  return (
    <Drawer
      eyebrow="Job"
      title={requisition.title}
      description={`${requisition.department} · ${requisition.office}`}
      onClose={onClose}
      returnFocus={returnFocus}
      className="md:w-[min(38rem,100vw)]"
      footer={
        offered.length > 0 || allowed.has("update") ? (
          <div className="flex flex-wrap justify-end gap-3">
            {allowed.has("update") && (
              <Button type="button" variant="secondary" onClick={onEdit}>
                Edit
              </Button>
            )}
            {offered.map(({ action, label, tone }) => (
              <Button
                key={action}
                type="button"
                variant={tone}
                disabled={busy !== null}
                onClick={() => {
                  if (action === "close") {
                    setClosing(true);
                  } else if (action === "delete") {
                    setDeleting(true);
                  } else {
                    void run(action);
                  }
                }}
              >
                {busy === action && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
                {label}
              </Button>
            ))}
          </div>
        ) : undefined
      }
    >
      <div className="flex flex-col gap-6" data-testid="requisition-details">
        <div className="flex flex-col gap-3">
          <div className="flex flex-wrap items-center gap-3">
            <RequisitionStatusBadge status={requisition.status} />
            {hasPipeline(requisition.status) && (
              <Link href={`/app/recruiting/jobs/${requisition.id}`} className="inline-flex items-center gap-1.5 text-md text-terracotta underline-offset-4 hover:underline">
                <SquareKanban aria-hidden className="size-4" />
                Open the pipeline
              </Link>
            )}
          </div>
          <StateStepper steps={REQUISITION_STEPS} current={step.current} complete={step.complete} label="Where the job stands" />
        </div>
        <FactList facts={facts} />
        <section aria-labelledby={`description-${requisition.id}`} className="flex flex-col gap-3">
          <h3 id={`description-${requisition.id}`} className="text-lg text-fg">
            Description
          </h3>
          <Markdown source={requisition.descriptionMd} />
        </section>
      </div>

      {closing && <CloseJobDialog title={requisition.title} pending={busy === "close"} onClose={() => setClosing(false)} onConfirm={close} />}
      {deleting && (
        <ConfirmDialog
          title={`Delete the draft ${requisition.title}?`}
          description="Only drafts can be deleted. It cannot be brought back."
          confirmLabel="Delete the draft"
          pendingLabel="Deleting…"
          pending={busy === "delete"}
          onConfirm={() => void remove()}
          onCancel={() => setDeleting(false)}
        />
      )}
    </Drawer>
  );
}

type Errors = Partial<Record<RequisitionField, string>>;

/** The fields in the order they are shown, so the first one with a problem takes focus. */
const FIELD_ORDER: readonly RequisitionField[] = ["title", "department_id", "location_id", "employment_type", "grade_from", "grade_to", "openings", "hiring_manager", "description_md"];

/** A manager's new job has them as its hiring manager to begin with; HR chooses. */
function ownChoice(viewer: Viewer): PersonChoice | null {
  const person = viewer.employee;
  if (person === null || viewer.role !== "manager") {
    return null;
  }
  return { id: person.id, name: person.name, code: person.code, title: person.title, tile_color: person.tileColor };
}

interface RequisitionFormProps {
  /** The job being edited, or null for a new one. */
  requisition: RequisitionView | null;
  onSaved: (saved: RequisitionView) => void;
  onCancel: () => void;
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement | null>;
}

function RequisitionForm({ requisition, onSaved, onCancel, onClose, returnFocus }: RequisitionFormProps) {
  const viewer = useViewer();
  const requests = useRequisitionRequests();
  const departments = useQuery(departmentsOptions());
  const locations = useQuery(locationsOptions());
  const grades = useQuery(gradesOptions());
  const [values, setValues] = useState<RequisitionFormInput>(() => (requisition ? requisitionFormFor(requisition) : emptyRequisitionForm(ownChoice(viewer))));
  const [errors, setErrors] = useState<Errors>({});
  const [alert, setAlert] = useState<SaveAlert | null>(null);
  const [saving, setSaving] = useState(false);
  const [showPreview, setShowPreview] = useState<"write" | "preview">("write");
  const ladder: readonly GradeOption[] = grades.data ?? [];

  function set<K extends keyof RequisitionFormInput>(field: K, value: RequisitionFormInput[K]) {
    setValues((current) => ({ ...current, [field]: value }));
  }

  function focusFirst(found: Errors) {
    const first = FIELD_ORDER.find((field) => found[field] !== undefined);
    if (first) {
      requestAnimationFrame(() => document.querySelector<HTMLElement>(`[data-field="${first}"] input, [data-field="${first}"] select, [data-field="${first}"] textarea`)?.focus());
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setAlert(null);
    const schema = requisitionFormSchema({
      grades: ladder,
      hired: requisition?.hired ?? 0,
      kept: requisition ? { gradeFrom: requisition.gradeFrom, gradeTo: requisition.gradeTo } : undefined,
    });
    const parsed = schema.safeParse(values);
    if (!parsed.success) {
      const found: Errors = {};
      for (const issue of parsed.error.issues) {
        const field = issue.path[0];
        if (typeof field === "string" && !(field in found)) {
          found[field as RequisitionField] = issue.message;
        }
      }
      setErrors(found);
      focusFirst(found);
      return;
    }
    setErrors({});
    setSaving(true);
    try {
      if (requisition === null) {
        onSaved(await requests.create(toRequisitionFields(parsed.data)));
      } else {
        const changes = requisitionChanges(requisition, parsed.data);
        onSaved(Object.keys(changes).length === 0 ? requisition : await requests.update(requisition, changes));
      }
    } catch (error) {
      const onField: Errors = {};
      setAlert(
        explainSaveFailure<RequisitionField>(error, {
          fieldFor: requisitionFieldFor,
          showOnField: (field, message) => {
            onField[field] = message;
          },
        }),
      );
      setErrors(onField);
      focusFirst(onField);
      if (isStale(error)) {
        void requests.refresh();
      }
    } finally {
      setSaving(false);
    }
  }

  const isNew = requisition === null;
  return (
    <Drawer
      eyebrow="Job"
      title={isNew ? "New job" : `Edit ${requisition.title}`}
      description={isNew ? "Saved as a draft. Submit it for approval when it is ready; it opens once approved." : "Change what the job asks for. Openings never go below the people hired."}
      onClose={onClose}
      returnFocus={returnFocus}
      onSubmit={(event) => void submit(event)}
      holdsInput
      className="md:w-[min(38rem,100vw)]"
      footer={
        <>
          {alert && <FailureAlert title={alert.title} detail={alert.detail} />}
          <div className="flex justify-end gap-3">
            <Button type="button" variant="secondary" onClick={onCancel}>
              Cancel
            </Button>
            <Button type="submit" disabled={saving} data-testid="save-job">
              {saving && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
              {saving ? "Saving…" : isNew ? "Save draft" : "Save changes"}
            </Button>
          </div>
        </>
      }
    >
      <div className="flex flex-col gap-5">
        <div data-field="title">
          <TextField label="Title" autoComplete="off" placeholder="Senior Backend Engineer" value={values.title} onChange={(event) => set("title", event.target.value)} error={errors.title} />
        </div>
        <div className="grid gap-5 sm:grid-cols-2">
          <div data-field="department_id">
            <SelectField label="Department" value={values.department_id} onChange={(event) => set("department_id", event.target.value)} error={errors.department_id}>
              <option value="">Choose a department</option>
              {(departments.data ?? []).map((department) => (
                <option key={department.id} value={department.id}>
                  {department.name}
                </option>
              ))}
            </SelectField>
          </div>
          <div data-field="location_id">
            <SelectField label="Office" value={values.location_id} onChange={(event) => set("location_id", event.target.value)} error={errors.location_id}>
              <option value="">Choose an office</option>
              {(locations.data ?? []).map((location) => (
                <option key={location.id} value={location.id}>
                  {location.name}
                </option>
              ))}
            </SelectField>
          </div>
          <div data-field="employment_type">
            <SelectField
              label="Employment"
              value={values.employment_type}
              onChange={(event) => set("employment_type", event.target.value as RequisitionFormInput["employment_type"])}
              error={errors.employment_type}
            >
              {EMPLOYMENT_TYPES.map((type) => (
                <option key={type} value={type}>
                  {EMPLOYMENT_TYPE_LABELS[type]}
                </option>
              ))}
            </SelectField>
          </div>
          <div data-field="openings">
            <TextField label="Openings" inputMode="numeric" autoComplete="off" value={values.openings} onChange={(event) => set("openings", event.target.value)} error={errors.openings} />
          </div>
          <GradeEnd label="Lowest grade" field="grade_from" ladder={ladder} value={values.grade_from} onChange={(value) => set("grade_from", value)} error={errors.grade_from} />
          <GradeEnd label="Highest grade" field="grade_to" ladder={ladder} value={values.grade_to} onChange={(value) => set("grade_to", value)} error={errors.grade_to} />
        </div>
        <div data-field="hiring_manager">
          <PersonSearchField label="Hiring manager" value={values.hiring_manager} onChange={(person) => set("hiring_manager", person)} error={errors.hiring_manager} />
        </div>
        <div data-field="description_md" className="flex flex-col gap-3">
          <SegmentedChoice
            legend="Description"
            choices={[
              { value: "write", label: "Write" },
              { value: "preview", label: "Preview" },
            ]}
            value={showPreview}
            onChange={setShowPreview}
          />
          {showPreview === "write" ? (
            <TextAreaField
              label="Description (Markdown)"
              rows={10}
              hint={`Headings, lists and links in Markdown. Up to ${DESCRIPTION_MAX.toLocaleString("en-IN")} characters.`}
              value={values.description_md}
              onChange={(event) => set("description_md", event.target.value)}
              error={errors.description_md}
            />
          ) : (
            <div className="min-h-40 rounded-tile border border-grout-strong bg-surface-1 p-4" data-testid="description-preview">
              {values.description_md.trim() === "" ? <NotGiven>Nothing to preview yet.</NotGiven> : <Markdown source={values.description_md} />}
            </div>
          )}
        </div>
      </div>
    </Drawer>
  );
}

interface GradeEndProps {
  label: string;
  field: "grade_from" | "grade_to";
  ladder: readonly GradeOption[];
  value: string;
  onChange: (value: string) => void;
  error?: string;
}

/** One end of the grade band: a choice from the ladder, or a short label while the install has no ladder. */
function GradeEnd({ label, field, ladder, value, onChange, error }: GradeEndProps) {
  return (
    <div data-field={field}>
      {ladder.length > 0 ? (
        <SelectField label={`${label} (optional)`} value={value} onChange={(event) => onChange(event.target.value)} error={error}>
          <option value="">No band</option>
          {gradeChoices(ladder, value).map((choice) => (
            <option key={choice.value} value={choice.value}>
              {choice.label}
            </option>
          ))}
        </SelectField>
      ) : (
        <TextField label={label} optional autoComplete="off" placeholder="L4" value={value} onChange={(event) => onChange(event.target.value)} error={error} />
      )}
    </div>
  );
}
