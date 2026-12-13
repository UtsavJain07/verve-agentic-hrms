import { queryOptions, type QueryClient } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { ifMatch, unwrap } from "@/lib/api/request";
import type { DeclineReason, EmploymentType, Offer, OfferStatus, OfferTemplate } from "@/lib/api/types";
import { formatRupees } from "@/lib/payroll/money";
import type { GradeOption } from "@/lib/performance/grades";
import type { Tone } from "@/lib/performance/labels";
import type { PersonView } from "@/lib/performance/types";
import { addDays, isIsoDate, isWeekend } from "@/lib/time/calendar";

import type { RequisitionView } from "./types";

/*
 * Offers, which only HR sees: the composer's form (terms with the job's
 * defaults, the CTC typed in rupees), where an offer stands, and what can
 * be done with it next. The API writes the letter itself from a template,
 * with every value escaped; it is only shown here.
 */

export type { DeclineReason, OfferStatus };

export const OFFER_STATUS: Record<OfferStatus, { label: string; tone: Tone }> = {
  draft: { label: "Draft", tone: "neutral" },
  sent: { label: "Sent", tone: "brand" },
  accepted: { label: "Accepted", tone: "success" },
  declined: { label: "Declined", tone: "danger" },
  withdrawn: { label: "Withdrawn", tone: "neutral" },
};

export const DECLINE_REASONS: readonly { value: DeclineReason; label: string }[] = [
  { value: "compensation", label: "The pay" },
  { value: "accepted_other_offer", label: "Took another offer" },
  { value: "location", label: "The location" },
  { value: "role_fit", label: "The role" },
  { value: "start_date", label: "The start date" },
  { value: "personal", label: "Personal reasons" },
  { value: "no_response", label: "No answer" },
  { value: "other", label: "Another reason" },
];

export function declineReasonLabel(reason: DeclineReason): string {
  return DECLINE_REASONS.find((item) => item.value === reason)?.label ?? reason;
}

/** Notes and reasons the API keeps with a decline or a withdrawal. */
export const REASON_MAX = 500;

/* ---------------------------------------------------------------- rupees */

/** The API keeps an annual CTC of up to ten digits of rupees, with paise. */
const MAX_WHOLE_DIGITS = 10;
const AMOUNT = /^(\d+)(?:\.(\d{1,2}))?$/;
/** What people type around an amount: spaces, commas in any grouping, and the rupee sign. */
const DECORATION = /[\s,₹]/g;

/** "1850000" → "18,50,000": the last three digits, then pairs, as amounts are written in India. */
export function groupIndian(digits: string): string {
  if (digits.length <= 3) {
    return digits;
  }
  return `${digits.slice(0, -3).replace(/\B(?=(\d{2})+$)/g, ",")},${digits.slice(-3)}`;
}

/** What is wrong with a typed CTC, or null when it is an amount the API takes. */
export function rupeeProblem(text: string): string | null {
  const plain = text.replace(DECORATION, "");
  if (plain === "") {
    return "Enter the annual CTC in rupees.";
  }
  const match = AMOUNT.exec(plain);
  if (match === null) {
    return "Enter an amount in rupees, such as 18,50,000.";
  }
  if (match[1]!.replace(/^0+/, "").length > MAX_WHOLE_DIGITS) {
    return "That amount is too large: check the number of zeros.";
  }
  return Number(plain) > 0 ? null : "The CTC must be more than zero.";
}

/** "₹ 18,50,000" → "1850000.00", the decimal text the API takes; null when it is not an amount it takes. */
export function parseRupees(text: string): string | null {
  if (rupeeProblem(text) !== null) {
    return null;
  }
  const [whole = "", paise = ""] = text.replace(DECORATION, "").split(".");
  return `${whole.replace(/^0+(?=\d)/, "")}.${paise.padEnd(2, "0")}`;
}

/** "1850000.00" → "18,50,000" and "1850000.50" → "18,50,000.50": an amount as the CTC box shows it. */
export function formatRupeeInput(amount: string): string {
  const [whole = "", paise = ""] = amount.split(".");
  return /^0*$/.test(paise) ? groupIndian(whole) : `${groupIndian(whole)}.${paise.padEnd(2, "0")}`;
}

/** "₹18,50,000 a year, about ₹1,54,167 a month." for a typed CTC; null when it is not an amount. */
export function ctcInWords(text: string): string | null {
  const amount = parseRupees(text);
  if (amount === null) {
    return null;
  }
  return `${formatRupees(amount)} a year, about ${formatRupees(Number(amount) / 12)} a month.`;
}

/* ---------------------------------------------------------------- the composer's form */

/** A letter template as the composer offers it. */
export interface OfferTemplateView {
  id: string;
  name: string;
  /** The kind of employment it is written for; null for any. */
  employmentType: EmploymentType | null;
}

/** What the job suggests for its offer: the requisition's title, department, office, type, lowest grade and hiring manager. */
export interface OfferDefaults {
  title: string;
  departmentId: string;
  locationId: string;
  employmentType: EmploymentType;
  gradeFrom: string | null;
  gradeTo: string | null;
  hiringManager: PersonView | null;
}

export interface OfferForm {
  templateId: string;
  title: string;
  grade: string;
  departmentId: string;
  locationId: string;
  /** Who they will report to; null for nobody yet. */
  manager: PersonView | null;
  employmentType: EmploymentType;
  /** Company dates ("2027-01-15"). */
  startDate: string;
  expiresOn: string;
  /** The CTC as typed, such as "18,50,000". */
  annualCtc: string;
}

export type OfferField = keyof OfferForm;

const OFFER_FIELD_ORDER: readonly OfferField[] = [
  "templateId",
  "title",
  "grade",
  "departmentId",
  "locationId",
  "manager",
  "employmentType",
  "annualCtc",
  "startDate",
  "expiresOn",
];

export const TITLE_MAX = 120;
export const GRADE_MAX = 20;

/** The template written for this kind of employment, else one for any kind, else the first. */
export function templateFor(templates: readonly OfferTemplateView[], employmentType: EmploymentType): OfferTemplateView | null {
  return (
    templates.find((template) => template.employmentType === employmentType) ??
    templates.find((template) => template.employmentType === null) ??
    templates[0] ??
    null
  );
}

/** The first working day on or after `date`. */
function workingDayFrom(date: string): string {
  let day = date;
  while (isWeekend(day)) {
    day = addDays(day, 1);
  }
  return day;
}

/** A new offer's form: the job's terms, a start about a month away, a week to answer, and the CTC to type. */
export function newOfferForm(defaults: OfferDefaults, templates: readonly OfferTemplateView[], today: string): OfferForm {
  return {
    templateId: templateFor(templates, defaults.employmentType)?.id ?? "",
    title: defaults.title,
    grade: defaults.gradeFrom ?? "",
    departmentId: defaults.departmentId,
    locationId: defaults.locationId,
    manager: defaults.hiringManager,
    employmentType: defaults.employmentType,
    startDate: workingDayFrom(addDays(today, 30)),
    expiresOn: addDays(today, 7),
    annualCtc: "",
  };
}

/**
 * The ladder's grades within the job's range, lowest first. Without a range
 * every grade is on offer; without a ladder, none (the grade is then typed).
 */
export function gradesInBand(grades: readonly GradeOption[], from: string | null, to: string | null): GradeOption[] {
  const sorted = [...grades].sort((a, b) => a.rank - b.rank);
  const low = sorted.find((grade) => grade.code === from)?.rank ?? -Infinity;
  const high = sorted.find((grade) => grade.code === to)?.rank ?? Infinity;
  return sorted.filter((grade) => grade.rank >= low && grade.rank <= high);
}

function dateProblems(form: OfferForm, today: string): Partial<Record<OfferField, string>> {
  const problems: Partial<Record<OfferField, string>> = {};
  if (!isIsoDate(form.startDate)) {
    problems.startDate = "Choose the start date.";
  } else if (form.startDate < today) {
    problems.startDate = "The start date cannot be in the past.";
  }
  if (!isIsoDate(form.expiresOn)) {
    problems.expiresOn = "Choose the day the offer expires.";
  } else if (form.expiresOn < today) {
    problems.expiresOn = "The offer cannot expire in the past.";
  } else if (isIsoDate(form.startDate) && form.expiresOn > form.startDate) {
    problems.expiresOn = "The offer must expire on or before the start date.";
  }
  return problems;
}

/** What is wrong with the offer before it is saved, field by field; empty when it can go. `today` is the company's date. */
export function offerProblems(form: OfferForm, today: string): Partial<Record<OfferField, string>> {
  const problems: Partial<Record<OfferField, string>> = {};
  if (form.templateId === "") {
    problems.templateId = "Choose the letter template.";
  }
  const title = form.title.trim();
  if (title === "") {
    problems.title = "Give the job title.";
  } else if (title.length > TITLE_MAX) {
    problems.title = `Keep the title to ${TITLE_MAX} characters or fewer.`;
  }
  const grade = form.grade.trim();
  if (grade === "") {
    problems.grade = "Choose the grade.";
  } else if (grade.length > GRADE_MAX) {
    problems.grade = `Keep the grade to ${GRADE_MAX} characters or fewer.`;
  }
  if (form.departmentId === "") {
    problems.departmentId = "Choose the department.";
  }
  if (form.locationId === "") {
    problems.locationId = "Choose the office.";
  }
  const ctc = rupeeProblem(form.annualCtc);
  if (ctc !== null) {
    problems.annualCtc = ctc;
  }
  return { ...problems, ...dateProblems(form, today) };
}

/** The field the first problem is about, in the order the form shows them, or null when there is none. */
export function firstOfferProblem(problems: Partial<Record<OfferField, string>>): OfferField | null {
  return OFFER_FIELD_ORDER.find((field) => problems[field] !== undefined) ?? null;
}

/** An offer's terms as the API takes them: the body of an edit, and of a new offer with its application. */
export interface OfferTermsBody {
  template_id: string;
  title: string;
  grade: string;
  department_id: string;
  location_id: string;
  manager_id: string | null;
  employment_type: EmploymentType;
  start_date: string;
  /** Rupees as decimal text, such as "1850000.00". */
  annual_ctc: string;
  expires_on: string;
}

export interface OfferCreateBody extends OfferTermsBody {
  application_id: string;
}

/** The form's terms as the API takes them; null while the CTC is not an amount. */
export function offerTerms(form: OfferForm): OfferTermsBody | null {
  const annualCtc = parseRupees(form.annualCtc);
  if (annualCtc === null) {
    return null;
  }
  return {
    template_id: form.templateId,
    title: form.title.trim(),
    grade: form.grade.trim(),
    department_id: form.departmentId,
    location_id: form.locationId,
    manager_id: form.manager?.id ?? null,
    employment_type: form.employmentType,
    start_date: form.startDate,
    annual_ctc: annualCtc,
    expires_on: form.expiresOn,
  };
}

export function offerCreateBody(applicationId: string, form: OfferForm): OfferCreateBody | null {
  const terms = offerTerms(form);
  return terms && { application_id: applicationId, ...terms };
}

/**
 * The terms that differ from the saved draft's, for an edit: only what
 * someone changed is sent, so the audit log records just that. Amounts are
 * compared as amounts ("1850000.00" is "1850000").
 */
export function offerChanges(saved: OfferTermsBody, terms: OfferTermsBody): Partial<OfferTermsBody> {
  const changed: Partial<OfferTermsBody> = {};
  for (const key of Object.keys(terms) as (keyof OfferTermsBody)[]) {
    const same = key === "annual_ctc" ? Number(saved.annual_ctc) === Number(terms.annual_ctc) : saved[key] === terms[key];
    if (!same) {
      Object.assign(changed, { [key]: terms[key] });
    }
  }
  return changed;
}

/* ---------------------------------------------------------------- where an offer stands */

export type OfferAction = "send" | "accept" | "decline" | "withdraw";

/**
 * What HR can do with an offer next: a draft is sent (or withdrawn); a sent
 * one is accepted or declined as the candidate answers (or withdrawn); an
 * accepted one can still be withdrawn until the hire. Declined and
 * withdrawn offers are over: another offer can follow.
 */
export function offerActions(status: OfferStatus, hired: boolean): OfferAction[] {
  switch (status) {
    case "draft":
      return ["send", "withdraw"];
    case "sent":
      return ["accept", "decline", "withdraw"];
    case "accepted":
      return hired ? [] : ["withdraw"];
    default:
      return [];
  }
}

/** A sent offer whose answer is past due; nothing expires it, so it is only shown as expired. */
export function isExpired(status: OfferStatus, expiresOn: string, today: string): boolean {
  return status === "sent" && expiresOn < today;
}

/** Whether another offer may be written: none is live (a declined or withdrawn one leaves room). */
export function canMakeOffer(statuses: readonly OfferStatus[]): boolean {
  return statuses.every((status) => status === "declined" || status === "withdrawn");
}

/* ---------------------------------------------------------------- offers as the panel shows them */

export interface OfferView {
  id: string;
  applicationId: string;
  requisitionId: string;
  candidateName: string;
  status: OfferStatus;
  templateId: string;
  title: string;
  grade: string;
  departmentId: string;
  department: string;
  locationId: string;
  location: string;
  manager: PersonView | null;
  employmentType: EmploymentType;
  startDate: string;
  expiresOn: string;
  /** Rupees as decimal text, such as "1850000.00". */
  annualCtc: string;
  /** The letter as the API wrote it from the template (Markdown, merged values escaped). */
  letter: string;
  /** Sent, and the answer is past due. */
  expired: boolean;
  sentAt: string | null;
  sentBy: string | null;
  decidedAt: string | null;
  decidedBy: string | null;
  declineReason: DeclineReason | null;
  declineNote: string | null;
  withdrawReason: string | null;
  createdAt: string;
  createdBy: string;
  version: number;
}

export function toOfferView(source: Offer): OfferView {
  return {
    id: source.id,
    applicationId: source.application_id,
    requisitionId: source.requisition_id,
    candidateName: source.candidate_name,
    status: source.status,
    templateId: source.template_id,
    title: source.title,
    grade: source.grade,
    departmentId: source.department.id,
    department: source.department.name,
    locationId: source.location.id,
    location: source.location.name,
    manager: source.manager && { id: source.manager.id, name: source.manager.name, tileColor: "", title: null, department: null },
    employmentType: source.employment_type,
    startDate: source.start_date,
    expiresOn: source.expires_on,
    annualCtc: source.annual_ctc,
    letter: source.letter_md,
    expired: source.expired,
    sentAt: source.sent_at,
    sentBy: source.sent_by?.name ?? null,
    decidedAt: source.decided_at,
    decidedBy: source.decided_by?.name ?? null,
    declineReason: source.decline_reason,
    declineNote: source.decline_note,
    withdrawReason: source.withdraw_reason,
    createdAt: source.created_at,
    createdBy: source.created_by.name,
    version: source.version,
  };
}

/** A draft's terms in the composer, the CTC grouped as the box shows it. */
export function offerFormFor(offer: OfferView): OfferForm {
  return {
    templateId: offer.templateId,
    title: offer.title,
    grade: offer.grade,
    departmentId: offer.departmentId,
    locationId: offer.locationId,
    manager: offer.manager,
    employmentType: offer.employmentType,
    startDate: offer.startDate,
    expiresOn: offer.expiresOn,
    annualCtc: formatRupeeInput(offer.annualCtc),
  };
}

/** A saved offer's terms as the API takes them, to tell what an edit changed. */
export function offerTermsOf(offer: OfferView): OfferTermsBody {
  return {
    template_id: offer.templateId,
    title: offer.title,
    grade: offer.grade,
    department_id: offer.departmentId,
    location_id: offer.locationId,
    manager_id: offer.manager?.id ?? null,
    employment_type: offer.employmentType,
    start_date: offer.startDate,
    annual_ctc: offer.annualCtc,
    expires_on: offer.expiresOn,
  };
}

/** What a requisition suggests for its offers: its title, department, office, type, grade range and hiring manager. */
export function offerDefaultsFrom(requisition: RequisitionView): OfferDefaults {
  const manager = requisition.hiringManager;
  return {
    title: requisition.title,
    departmentId: requisition.departmentId,
    locationId: requisition.locationId,
    employmentType: requisition.employmentType,
    gradeFrom: requisition.gradeFrom,
    gradeTo: requisition.gradeTo,
    hiringManager: { id: manager.id, name: manager.name, tileColor: manager.tileColor, title: null, department: null },
  };
}

/** The templates HR may choose from: the active ones. */
export function templatesFrom(templates: readonly OfferTemplate[]): OfferTemplateView[] {
  return templates
    .filter((template) => template.active)
    .map((template) => ({ id: template.id, name: template.name, employmentType: template.employment_type }));
}

const LIVE: readonly OfferStatus[] = ["draft", "sent", "accepted"];

/** An application's offer in progress (there is at most one), and the earlier ones that ended, newest first. */
export function splitOffers(offers: readonly OfferView[]): { live: OfferView | null; past: OfferView[] } {
  const newestFirst = [...offers].sort((a, b) => b.createdAt.localeCompare(a.createdAt));
  return {
    live: newestFirst.find((offer) => LIVE.includes(offer.status)) ?? null,
    past: newestFirst.filter((offer) => !LIVE.includes(offer.status)),
  };
}

/** "₹18,50,000 a year". */
export function annualCtcText(amount: string): string {
  return `${formatRupees(amount)} a year`;
}

/* ---------------------------------------------------------------- the API */

/** An application's offers, every one of them (an application has a few at most). */
export function applicationOffersOptions(applicationId: string) {
  return queryOptions({
    queryKey: queryKeys.recruiting.offers({ application_id: applicationId }),
    queryFn: async ({ signal }) =>
      (await unwrap(api.GET("/recruiting/offers", { params: { query: { application_id: applicationId, limit: 100 } }, signal }))).items.map(toOfferView),
  });
}

/** The letter templates; they are seeded and change about never. */
export function offerTemplatesOptions() {
  return queryOptions({
    queryKey: queryKeys.recruiting.offerTemplates,
    queryFn: ({ signal }) => unwrap(api.GET("/recruiting/offer-templates", { signal })),
    staleTime: 10 * 60_000,
  });
}

/** Writes a draft offer for an application; the API answers with the letter written from the template. */
export async function createOffer(body: OfferCreateBody, idempotencyKey: string): Promise<OfferView> {
  return toOfferView(await unwrap(api.POST("/recruiting/offers", { params: { header: { "Idempotency-Key": idempotencyKey } }, body })));
}

/** Changes a draft's terms (only those given); the letter is written again. */
export async function updateOffer(offer: Pick<OfferView, "id" | "version">, changes: Partial<OfferTermsBody>): Promise<OfferView> {
  return toOfferView(
    await unwrap(
      api.PATCH("/recruiting/offers/{offer_id}", {
        params: { path: { offer_id: offer.id }, header: { "If-Match": ifMatch(offer.version) } },
        body: changes,
      }),
    ),
  );
}

/** A step in an offer's life that needs no details: sending it, or recording the candidate's acceptance. */
export async function advanceOffer(offer: Pick<OfferView, "id" | "version">, step: "send" | "accept"): Promise<OfferView> {
  const params = { path: { offer_id: offer.id }, header: { "If-Match": ifMatch(offer.version) } };
  const saved = await unwrap(
    step === "send" ? api.POST("/recruiting/offers/{offer_id}/send", { params }) : api.POST("/recruiting/offers/{offer_id}/accept", { params }),
  );
  return toOfferView(saved);
}

/** Records the candidate's decline, with the reason from the list and an optional note. */
export async function declineOffer(offer: Pick<OfferView, "id" | "version">, reason: DeclineReason, note: string): Promise<OfferView> {
  const trimmed = note.trim();
  return toOfferView(
    await unwrap(
      api.POST("/recruiting/offers/{offer_id}/decline", {
        params: { path: { offer_id: offer.id }, header: { "If-Match": ifMatch(offer.version) } },
        body: trimmed === "" ? { reason } : { reason, note: trimmed },
      }),
    ),
  );
}

/** Withdraws an offer (a draft, a sent one, or an accepted one before the hire), with the reason. */
export async function withdrawOffer(offer: Pick<OfferView, "id" | "version">, reason: string): Promise<OfferView> {
  return toOfferView(
    await unwrap(
      api.POST("/recruiting/offers/{offer_id}/withdraw", {
        params: { path: { offer_id: offer.id }, header: { "If-Match": ifMatch(offer.version) } },
        body: { reason: reason.trim() },
      }),
    ),
  );
}

/** After an offer changed: every offer list, the application (and its timeline) and the boards' cards, which show the offer. */
export async function offersChanged(queryClient: QueryClient, applicationId: string): Promise<void> {
  await Promise.all([
    queryClient.invalidateQueries({ queryKey: queryKeys.recruiting.allOffers }),
    queryClient.invalidateQueries({ queryKey: queryKeys.recruiting.application(applicationId) }),
    queryClient.invalidateQueries({ queryKey: queryKeys.recruiting.allPipelines }),
  ]);
}
