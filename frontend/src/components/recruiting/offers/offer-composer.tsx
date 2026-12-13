"use client";

import { useId, useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { LoaderCircle, Save } from "lucide-react";
import { toast } from "sonner";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { FailureAlert } from "@/components/performance/failure-alert";
import { focusField } from "@/components/recruiting/interviews/focus-field";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { explainSaveFailure, isStale, type SaveAlert } from "@/lib/forms/save-failure";
import { departmentsOptions, locationsOptions } from "@/lib/people/queries";
import { gradesOptions } from "@/lib/performance/grade-query";
import type { GradeOption } from "@/lib/performance/grades";
import { idempotencyKeys } from "@/lib/performance/idempotency";
import { describeFailure, isProblemOf } from "@/lib/problem-messages";
import {
  applicationOffersOptions,
  createOffer,
  firstOfferProblem,
  gradesInBand,
  newOfferForm,
  offerChanges,
  offerCreateBody,
  offerDefaultsFrom,
  offerFormFor,
  offerProblems,
  offerTemplatesOptions,
  offerTerms,
  offerTermsOf,
  offersChanged,
  templatesFrom,
  updateOffer,
  type OfferDefaults,
  type OfferField,
  type OfferForm,
  type OfferTemplateView,
  type OfferView,
} from "@/lib/recruiting/offers";
import { requisitionOptions } from "@/lib/recruiting/queries";
import { useApiClock } from "@/lib/time/queries";

import { OfferFields } from "./offer-fields";

/** The form's field for each body field the API may complain about. */
const API_FIELDS: Readonly<Record<string, OfferField>> = {
  template_id: "templateId",
  title: "title",
  grade: "grade",
  department_id: "departmentId",
  location_id: "locationId",
  manager_id: "manager",
  employment_type: "employmentType",
  start_date: "startDate",
  annual_ctc: "annualCtc",
  expires_on: "expiresOn",
};

/** Refusals about one field, shown beside it in Verve's words. */
const FIELD_PROBLEMS: readonly [slug: string, field: OfferField][] = [
  ["grade-band-invalid", "grade"],
  ["unknown-grade", "grade"],
  ["offer-template-invalid", "templateId"],
];

/** Refusals about the offer or the application as a whole: the alert says them, and the offers are read again. */
const STATE_PROBLEMS = ["offer-exists", "offer-state", "application-stage"];

interface Option {
  id: string;
  name: string;
}

export interface OfferComposerProps {
  applicationId: string;
  requisitionId: string;
  candidateName: string;
  /** The draft being edited, or null for a new offer. */
  offer: OfferView | null;
  /** Called once the draft is saved, or when the composer is put away without saving. */
  onDone: () => void;
}

/**
 * Writing an offer, or changing a draft: the terms with the job's defaults,
 * the CTC typed in rupees and the dates. Saving writes the letter from the
 * template, to check before anything is sent. Loaded when first opened.
 */
export default function OfferComposer(props: OfferComposerProps) {
  const requisition = useQuery(requisitionOptions(props.requisitionId));
  const templates = useQuery({ ...offerTemplatesOptions(), select: templatesFrom });
  const departments = useQuery({ ...departmentsOptions(), select: (list): Option[] => list.map(({ id, name }) => ({ id, name })) });
  const offices = useQuery({ ...locationsOptions(), select: (list): Option[] => list.map(({ id, name }) => ({ id, name })) });
  const grades = useQuery(gradesOptions());
  const clock = useApiClock();

  const failed = [requisition, templates, departments, offices, grades, clock].find((query) => query.isError);
  if (failed) {
    return (
      <InlineProblem
        error={failed.error}
        onRetry={() => {
          for (const query of [requisition, templates, departments, offices, grades, clock]) {
            if (query.isError) {
              void query.refetch();
            }
          }
        }}
      />
    );
  }
  if (!requisition.data || !templates.data || !departments.data || !offices.data || !grades.data || !clock.data) {
    return (
      <div role="status">
        <span className="sr-only">Loading the offer&apos;s terms</span>
        <Skeleton className="h-[28rem]" />
      </div>
    );
  }
  const defaults = offerDefaultsFrom(requisition.data);
  return (
    <ComposerForm
      {...props}
      defaults={defaults}
      templates={templates.data}
      departments={departments.data}
      offices={offices.data}
      grades={gradesInBand(grades.data, defaults.gradeFrom, defaults.gradeTo)}
      today={clock.data.today}
    />
  );
}

interface ComposerFormProps extends OfferComposerProps {
  defaults: OfferDefaults;
  templates: readonly OfferTemplateView[];
  departments: readonly Option[];
  offices: readonly Option[];
  grades: readonly GradeOption[];
  today: string;
}

function ComposerForm({ applicationId, candidateName, offer, onDone, defaults, templates, departments, offices, grades, today }: ComposerFormProps) {
  const queryClient = useQueryClient();
  const headingId = useId();
  const [form, setForm] = useState<OfferForm>(() => (offer ? offerFormFor(offer) : newOfferForm(defaults, templates, today)));
  const [checked, setChecked] = useState(false);
  const [serverErrors, setServerErrors] = useState<Partial<Record<OfferField, string>>>({});
  const [alert, setAlert] = useState<SaveAlert | null>(null);
  const [saving, setSaving] = useState(false);
  const [keys] = useState(idempotencyKeys);
  // A draft that changed underneath is read again, so saving once more goes through.
  const [version, setVersion] = useState(offer?.version ?? 0);

  const problems = offerProblems(form, today);
  const errors = { ...serverErrors, ...(checked ? problems : {}) };

  function change(patch: Partial<OfferForm>) {
    setForm((current) => ({ ...current, ...patch }));
    setServerErrors((current) => {
      const next = { ...current };
      for (const field of Object.keys(patch) as OfferField[]) {
        delete next[field];
      }
      return next;
    });
  }

  function explain(error: unknown): SaveAlert | null {
    const onField = FIELD_PROBLEMS.find(([slug]) => isProblemOf(error, slug));
    if (onField) {
      setServerErrors((current) => ({ ...current, [onField[1]]: describeFailure(error).detail }));
      return null;
    }
    if (STATE_PROBLEMS.some((slug) => isProblemOf(error, slug))) {
      void offersChanged(queryClient, applicationId);
      return describeFailure(error);
    }
    return explainSaveFailure<OfferField>(error, {
      fieldFor: (apiField) => API_FIELDS[apiField] ?? null,
      showOnField: (field, message) => setServerErrors((current) => ({ ...current, [field]: message })),
    });
  }

  async function save() {
    setSaving(true);
    setAlert(null);
    setServerErrors({});
    try {
      if (offer === null) {
        const body = offerCreateBody(applicationId, form);
        if (body === null) {
          return;
        }
        await createOffer(body, keys.keyFor(applicationId, body));
        keys.settled(applicationId, body);
        toast.success(`Draft offer saved for ${candidateName}. Check the letter, then send it.`);
      } else {
        const terms = offerTerms(form);
        const changes = terms && offerChanges(offerTermsOf(offer), terms);
        if (changes && Object.keys(changes).length > 0) {
          await updateOffer({ id: offer.id, version }, changes);
          toast.success("Draft offer saved. The letter has been written again.");
        }
      }
      await offersChanged(queryClient, applicationId);
      onDone();
    } catch (error) {
      if (offer !== null && isStale(error)) {
        const fresh = await queryClient.fetchQuery(applicationOffersOptions(applicationId)).catch(() => []);
        const latest = fresh.find((item) => item.id === offer.id);
        if (latest) {
          setVersion(latest.version);
        }
      }
      setAlert(explain(error));
    } finally {
      setSaving(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setChecked(true);
    const first = firstOfferProblem(problems);
    if (first !== null) {
      focusField(event.currentTarget, first);
      return;
    }
    if (!saving) {
      void save();
    }
  }

  return (
    <form noValidate onSubmit={submit} aria-labelledby={headingId} className="flex flex-col gap-6" data-testid="offer-composer">
      <div className="flex flex-col gap-1">
        <h4 id={headingId} className="text-base font-medium text-fg">
          {offer ? "Edit the draft offer" : `A new offer for ${candidateName}`}
        </h4>
        <p className="text-sm text-fg-muted">Nothing goes to the candidate until you send it. Saving writes the letter from the template, to check first.</p>
      </div>
      <OfferFields
        form={form}
        onChange={change}
        errors={errors}
        templates={templates}
        departments={departments}
        offices={offices}
        grades={grades}
        today={today}
      />
      {alert && <FailureAlert title={alert.title} detail={alert.detail} />}
      <div className="flex flex-wrap justify-end gap-3">
        <Button type="button" variant="secondary" onClick={onDone}>
          {offer ? "Keep the draft as it was" : "Discard"}
        </Button>
        <Button type="submit" disabled={saving}>
          {saving ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <Save aria-hidden />}
          {saving ? "Saving…" : "Save draft"}
        </Button>
      </div>
    </form>
  );
}
