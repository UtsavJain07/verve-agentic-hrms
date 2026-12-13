"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { LoaderCircle } from "lucide-react";

import { FailureAlert } from "@/components/performance/failure-alert";
import { Button } from "@/components/ui/button";
import { TextField } from "@/components/ui/text-field";
import { problemStatus } from "@/lib/api/request";
import { explainSaveFailure, type SaveAlert } from "@/lib/forms/save-failure";
import { toDisplayProblem } from "@/lib/problem";
import { candidateChanges, candidateDetailsFor, candidateDetailsSchema, detailsFieldFor, type CandidateDetailsInput, type DetailsField } from "@/lib/recruiting/candidate-form";
import { useUpdateCandidate } from "@/lib/recruiting/mutations";
import type { ApplicationView } from "@/lib/recruiting/types";

type Errors = Partial<Record<DetailsField, string>>;

/** The fields in the order they are shown, so the first one with a problem takes focus. */
const FIELD_ORDER: readonly DetailsField[] = ["first_name", "last_name", "email", "location"];

interface CandidateDetailsFormProps {
  applicationId: string;
  candidate: ApplicationView["candidate"];
  /** Saved, or cancelled: the profile shows the details again. */
  onDone: () => void;
}

/**
 * HR and admins correct a candidate's names, email and location from the
 * drawer. Only what changed is sent, against the version shown; an email
 * another candidate has is refused at the email field, and a change someone
 * else saved first is reloaded before saving again.
 */
export function CandidateDetailsForm({ applicationId, candidate, onDone }: CandidateDetailsFormProps) {
  const update = useUpdateCandidate(applicationId);
  const [values, setValues] = useState<CandidateDetailsInput>(() => candidateDetailsFor(candidate));
  const [errors, setErrors] = useState<Errors>({});
  const [alert, setAlert] = useState<SaveAlert | null>(null);
  const form = useRef<HTMLFormElement>(null);

  useEffect(() => {
    form.current?.querySelector<HTMLInputElement>('[data-field="first_name"] input')?.focus();
  }, []);

  function set<K extends DetailsField>(field: K, value: string) {
    setValues((current) => ({ ...current, [field]: value }));
  }

  function showErrors(found: Errors) {
    setErrors(found);
    const first = FIELD_ORDER.find((field) => found[field] !== undefined);
    if (first) {
      requestAnimationFrame(() => form.current?.querySelector<HTMLInputElement>(`[data-field="${first}"] input`)?.focus());
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setAlert(null);
    const parsed = candidateDetailsSchema.safeParse(values);
    if (!parsed.success) {
      const found: Errors = {};
      for (const issue of parsed.error.issues) {
        const field = issue.path[0];
        if (typeof field === "string" && !(field in found)) {
          found[field as DetailsField] = issue.message;
        }
      }
      showErrors(found);
      return;
    }
    const changes = candidateChanges(candidate, parsed.data);
    if (Object.keys(changes).length === 0) {
      onDone();
      return;
    }
    setErrors({});
    update.mutate(
      { candidate, changes },
      {
        onSuccess: onDone,
        onError: (error) => {
          if (problemStatus(error) === 409) {
            showErrors({ email: toDisplayProblem(error).detail ?? "Another candidate has this email address." });
            return;
          }
          const onField: Errors = {};
          setAlert(
            explainSaveFailure<DetailsField>(error, {
              fieldFor: detailsFieldFor,
              showOnField: (field, message) => {
                onField[field] = message;
              },
            }),
          );
          showErrors(onField);
        },
      },
    );
  }

  return (
    <form ref={form} noValidate onSubmit={submit} aria-label={`Edit ${candidate.name}'s details`} className="flex flex-col gap-4" data-testid="candidate-details-form">
      <div className="grid gap-4 sm:grid-cols-2">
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
        <TextField label="Location" optional autoComplete="off" value={values.location} onChange={(event) => set("location", event.target.value)} error={errors.location} />
      </div>
      {alert && <FailureAlert title={alert.title} detail={alert.detail} />}
      <div className="flex justify-end gap-3">
        <Button type="button" variant="secondary" onClick={onDone}>
          Cancel
        </Button>
        <Button type="submit" disabled={update.isPending}>
          {update.isPending && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
          {update.isPending ? "Saving…" : "Save details"}
        </Button>
      </div>
    </form>
  );
}
