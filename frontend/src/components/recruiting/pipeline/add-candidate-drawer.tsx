"use client";

import { useState, type FormEvent, type RefObject } from "react";
import { LoaderCircle } from "lucide-react";

import { PersonSearchField } from "@/components/recruiting/jobs/person-search-field";
import { FailureAlert } from "@/components/performance/failure-alert";
import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { SelectField } from "@/components/ui/select-field";
import { TextAreaField } from "@/components/ui/text-area-field";
import { TextField } from "@/components/ui/text-field";
import { FieldMessages, describedBy } from "@/components/ui/field-message";
import { problemStatus } from "@/lib/api/request";
import { explainSaveFailure, type SaveAlert } from "@/lib/forms/save-failure";
import {
  ADD_SOURCES,
  RESUME_ACCEPT,
  candidateFieldFor,
  candidateFormSchema,
  emptyCandidateForm,
  resumeProblem,
  toApplicationFields,
  type AddSource,
  type CandidateField,
  type CandidateFormInput,
} from "@/lib/recruiting/candidate-form";
import { useAddApplication } from "@/lib/recruiting/mutations";
import { SOURCE_LABELS } from "@/lib/recruiting/stages";
import type { ApplicationView, JobSummary } from "@/lib/recruiting/types";

type Errors = Partial<Record<CandidateField, string>>;

/** The fields in the order they are shown, so the first one with a problem takes focus. */
const FIELD_ORDER: readonly CandidateField[] = ["first_name", "last_name", "email", "location", "source", "referred_by", "cover_note", "resume"];

interface AddCandidateDrawerProps {
  job: Pick<JobSummary, "id" | "title">;
  onAdded: (application: ApplicationView) => void;
  /** Closing is the parent's job: the drawer is mounted only while it is open. */
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement | null>;
}

/**
 * HR adds a candidate to a job by hand (a referral, someone sourced, or an
 * agency's), with their resume when there is one. The candidate lands in
 * Applied; the resume's text is read in the background, and the card says
 * when it is ready.
 */
export default function AddCandidateDrawer({ job, onAdded, onClose, returnFocus }: AddCandidateDrawerProps) {
  const addApplication = useAddApplication(job.id);
  const [values, setValues] = useState<CandidateFormInput>(emptyCandidateForm);
  const [resume, setResume] = useState<File | null>(null);
  const [errors, setErrors] = useState<Errors>({});
  const [alert, setAlert] = useState<SaveAlert | null>(null);
  const [saving, setSaving] = useState(false);

  function set<K extends keyof CandidateFormInput>(field: K, value: CandidateFormInput[K]) {
    setValues((current) => ({ ...current, [field]: value }));
  }

  /** Puts focus on the first field with a problem, once the messages have rendered. */
  function focusFirst(found: Errors) {
    const first = FIELD_ORDER.find((field) => found[field] !== undefined);
    if (first) {
      requestAnimationFrame(() => document.querySelector<HTMLElement>(`[data-field="${first}"] input, [data-field="${first}"] select, [data-field="${first}"] textarea`)?.focus());
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setAlert(null);
    const parsed = candidateFormSchema.safeParse(values);
    const found: Errors = {};
    if (!parsed.success) {
      for (const issue of parsed.error.issues) {
        const field = issue.path[0];
        if (typeof field === "string" && !(field in found)) {
          found[field as CandidateField] = issue.message;
        }
      }
    }
    const fileProblem = resumeProblem(resume);
    if (fileProblem) {
      found.resume = fileProblem;
    }
    setErrors(found);
    if (!parsed.success || fileProblem) {
      focusFirst(found);
      return;
    }
    setSaving(true);
    try {
      onAdded(await addApplication(toApplicationFields(parsed.data), resume));
    } catch (error) {
      const status = problemStatus(error);
      if (status === 413 || status === 415) {
        // The file itself was refused: too large, or not a PDF or Word file.
        const message = status === 413 ? "The file is larger than 5 MB. Choose a smaller one." : "Choose a PDF or a Word (.docx) file.";
        setErrors({ resume: message });
        focusFirst({ resume: message });
        return;
      }
      const onField: Errors = {};
      setAlert(
        explainSaveFailure<CandidateField>(error, {
          fieldFor: candidateFieldFor,
          showOnField: (field, message) => {
            onField[field] = message;
          },
          conflict: { field: "email", message: "This person has already applied to this job." },
        }),
      );
      setErrors(onField);
      focusFirst(onField);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Drawer
      eyebrow={job.title}
      title="Add a candidate"
      description="They start in Applied. Add their resume now, or later from their drawer."
      onClose={onClose}
      returnFocus={returnFocus}
      onSubmit={(event) => void submit(event)}
      holdsInput
      footer={
        <>
          {alert && <FailureAlert title={alert.title} detail={alert.detail} />}
          <div className="flex justify-end gap-3">
            <Button type="button" variant="secondary" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={saving} data-testid="save-candidate">
              {saving && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
              {saving ? "Adding…" : "Add candidate"}
            </Button>
          </div>
        </>
      }
    >
      <div className="flex flex-col gap-5">
        <div className="grid gap-5 sm:grid-cols-2">
          <div data-field="first_name">
            <TextField label="First name" autoComplete="off" value={values.first_name} onChange={(event) => set("first_name", event.target.value)} error={errors.first_name} />
          </div>
          <div data-field="last_name">
            <TextField label="Last name" autoComplete="off" value={values.last_name} onChange={(event) => set("last_name", event.target.value)} error={errors.last_name} />
          </div>
        </div>
        <div data-field="email">
          <TextField label="Email" type="email" autoComplete="off" value={values.email} onChange={(event) => set("email", event.target.value)} error={errors.email} />
        </div>
        <div data-field="location">
          <TextField label="Location" optional autoComplete="off" placeholder="Pune" value={values.location} onChange={(event) => set("location", event.target.value)} error={errors.location} />
        </div>
        <div data-field="source">
          <SelectField label="How they came to us" value={values.source} onChange={(event) => set("source", event.target.value as AddSource)} error={errors.source}>
            {ADD_SOURCES.map((source) => (
              <option key={source} value={source}>
                {SOURCE_LABELS[source]}
              </option>
            ))}
          </SelectField>
        </div>
        {values.source === "referral" && (
          <div data-field="referred_by">
            <PersonSearchField label="Referred by (optional)" value={values.referred_by} onChange={(person) => set("referred_by", person)} error={errors.referred_by} />
          </div>
        )}
        <div data-field="cover_note">
          <TextAreaField label="Cover note (optional)" rows={4} value={values.cover_note} onChange={(event) => set("cover_note", event.target.value)} error={errors.cover_note} />
        </div>
        <ResumeInput file={resume} onChange={setResume} error={errors.resume} />
      </div>
    </Drawer>
  );
}

function ResumeInput({ file, onChange, error }: { file: File | null; onChange: (file: File | null) => void; error?: string }) {
  const id = "add-candidate-resume";
  const hint = file ? `${file.name}, ${Math.max(1, Math.round(file.size / 1024))} KB.` : "A PDF or Word (.docx) file, up to 5 MB.";
  return (
    <div data-field="resume" className="flex flex-col gap-1.5">
      <label htmlFor={id} className="text-sm text-fg-muted">
        Resume (optional)
      </label>
      <input
        id={id}
        type="file"
        accept={RESUME_ACCEPT}
        onChange={(event) => onChange(event.target.files?.[0] ?? null)}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy(id, hint, error)}
        className="w-full cursor-pointer rounded-tile border border-grout-strong bg-surface-1 px-3 py-2 text-md text-fg file:mr-3 file:cursor-pointer file:rounded-[6px] file:border-0 file:bg-surface-2 file:px-3 file:py-1 file:text-fg aria-invalid:border-vermilion"
      />
      <FieldMessages id={id} hint={hint} error={error} />
    </div>
  );
}
