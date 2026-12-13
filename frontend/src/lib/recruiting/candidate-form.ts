import { z } from "@/lib/zod";

import type { CandidateUpdate } from "@/lib/api/types";

import type { NewApplicationFields } from "./mutations";
import type { ApplicationView, PersonChoice } from "./types";

/*
 * The add-candidate drawer's form: the checks that run before anything is
 * sent, with the API's own limits, and the request body. The resume's size
 * and type are checked here only as a hint: the API checks the file itself.
 */

export const NAME_MAX = 100;
export const LOCATION_MAX = 80;
export const COVER_NOTE_MAX = 2000;
export const EMAIL_MAX = 254;
/** The largest resume the API takes: 5 MiB. */
export const RESUME_MAX_BYTES = 5 * 1024 * 1024;
/** What the file input offers. */
export const RESUME_ACCEPT = ".pdf,.docx";

/** How a candidate added by hand came to the job (careers-page applications arrive by themselves). */
export const ADD_SOURCES = ["referral", "sourced", "agency"] as const;
export type AddSource = (typeof ADD_SOURCES)[number];

const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

/** Who the candidate is and how to reach them: the fields the add form and the edit form share. */
const candidateDetails = {
  first_name: z.string().trim().min(1, "Give their first name.").max(NAME_MAX, `Keep the first name to ${NAME_MAX} characters or fewer.`),
  last_name: z.string().trim().min(1, "Give their last name.").max(NAME_MAX, `Keep the last name to ${NAME_MAX} characters or fewer.`),
  email: z
    .string()
    .trim()
    .min(1, "Give their email address.")
    .max(EMAIL_MAX, `Keep the email address to ${EMAIL_MAX} characters or fewer.`)
    // An empty box already has its message; this one is for an address that is not whole.
    .refine((email) => email === "" || EMAIL.test(email), "Enter a full email address, such as name@example.com."),
  location: z.string().trim().max(LOCATION_MAX, `Keep the location to ${LOCATION_MAX} characters or fewer.`),
};

/** The drawer's "Edit details" form: names, email and location, as HR and admins change them. */
export const candidateDetailsSchema = z.object(candidateDetails);

export type CandidateDetailsInput = z.input<typeof candidateDetailsSchema>;
export type CandidateDetailsValues = z.output<typeof candidateDetailsSchema>;
export type DetailsField = keyof CandidateDetailsInput;

/** The edit form filled in from the candidate as saved. */
export function candidateDetailsFor(candidate: ApplicationView["candidate"]): CandidateDetailsInput {
  return { first_name: candidate.firstName, last_name: candidate.lastName, email: candidate.email, location: candidate.location ?? "" };
}

/** Only what changed, so an edit never sends back what it did not touch; an emptied location is sent as null, which clears it. */
export function candidateChanges(candidate: ApplicationView["candidate"], values: CandidateDetailsValues): CandidateUpdate {
  const changes: CandidateUpdate = {};
  if (values.first_name !== candidate.firstName) {
    changes.first_name = values.first_name;
  }
  if (values.last_name !== candidate.lastName) {
    changes.last_name = values.last_name;
  }
  if (values.email !== candidate.email) {
    changes.email = values.email;
  }
  const location = values.location === "" ? null : values.location;
  if (location !== candidate.location) {
    changes.location = location;
  }
  return changes;
}

const DETAILS_FIELDS: ReadonlySet<string> = new Set<DetailsField>(["first_name", "last_name", "email", "location"]);

/** The edit form's field for an API body field (they share names), or null. */
export function detailsFieldFor(apiField: string): DetailsField | null {
  return DETAILS_FIELDS.has(apiField) ? (apiField as DetailsField) : null;
}

export const candidateFormSchema = z.object({
  ...candidateDetails,
  source: z.enum(ADD_SOURCES),
  referred_by: z.custom<PersonChoice>().nullable(),
  cover_note: z.string().trim().max(COVER_NOTE_MAX, "Keep the cover note to 2,000 characters or fewer."),
});

export type CandidateFormInput = z.input<typeof candidateFormSchema>;
export type CandidateFormValues = z.output<typeof candidateFormSchema>;
export type CandidateField = keyof CandidateFormInput | "resume";

export function emptyCandidateForm(): CandidateFormInput {
  return { first_name: "", last_name: "", email: "", location: "", source: "sourced", referred_by: null, cover_note: "" };
}

/** Why `file` will not do as a resume, before it is sent, or null when it looks right. */
export function resumeProblem(file: File | null): string | null {
  if (file === null) {
    return null;
  }
  const name = file.name.toLowerCase();
  if (!name.endsWith(".pdf") && !name.endsWith(".docx")) {
    return "Choose a PDF or a Word (.docx) file.";
  }
  if (file.size > RESUME_MAX_BYTES) {
    return "The file is larger than 5 MB. Choose a smaller one.";
  }
  return null;
}

/** The request body for a checked form; a referrer is sent only for a referral. */
export function toApplicationFields(values: CandidateFormValues): NewApplicationFields {
  return {
    first_name: values.first_name,
    last_name: values.last_name,
    email: values.email,
    location: values.location === "" ? null : values.location,
    source: values.source,
    referred_by: values.source === "referral" ? (values.referred_by?.id ?? null) : null,
    cover_note: values.cover_note === "" ? null : values.cover_note,
  };
}

/** The multipart body the API takes: each field that has a value, then the resume file. */
export function applicationFormData(fields: NewApplicationFields, resume: File | null): FormData {
  const form = new FormData();
  for (const [name, value] of Object.entries(fields)) {
    if (value !== null && value !== undefined && value !== "") {
      form.append(name, String(value));
    }
  }
  if (resume) {
    form.append("resume", resume, resume.name);
  }
  return form;
}

const API_FIELDS: ReadonlySet<string> = new Set<CandidateField>(["first_name", "last_name", "email", "location", "source", "referred_by", "cover_note", "resume"]);

/** The form field an API body field belongs to (they share names), or null. */
export function candidateFieldFor(apiField: string): CandidateField | null {
  return API_FIELDS.has(apiField) ? (apiField as CandidateField) : null;
}
