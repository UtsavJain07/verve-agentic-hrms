import { z } from "@/lib/zod";

import type { PersonChoice } from "@/lib/recruiting/types";

import { AUDIENCE_ROLES } from "./audience";
import { formatLongDate, isIsoDate } from "./dates";
import { CATEGORIES } from "./labels";
import type { AudienceRole, DocumentCategory } from "./types";

/*
 * The upload drawer's forms: a new policy and a new version of one. The
 * checks here run before anything is sent and mirror the API's limits; the
 * file's size and type are only a hint, since the API reads the file itself.
 */

export const TITLE_MIN = 3;
export const TITLE_MAX = 160;
export const CHANGE_NOTE_MAX = 500;
/** The largest file the API takes: 5 MiB. */
export const DOCUMENT_MAX_BYTES = 5 * 1024 * 1024;
/** What the file input offers. */
export const DOCUMENT_ACCEPT = ".pdf,.docx,.md,.txt";

const EXTENSIONS = [".pdf", ".docx", ".md", ".txt"];

/** Why `file` will not do as a policy, before it is sent, or null when it looks right. */
export function documentFileProblem(file: File | null): string | null {
  if (file === null) {
    return "Choose the file to upload.";
  }
  const name = file.name.toLowerCase();
  if (!EXTENSIONS.some((extension) => name.endsWith(extension))) {
    return "Choose a PDF, a Word (.docx), a Markdown (.md) or a text (.txt) file.";
  }
  if (file.size === 0) {
    return "The file is empty. Choose one with the policy in it.";
  }
  if (file.size > DOCUMENT_MAX_BYTES) {
    return "The file is larger than 5 MB. Choose a smaller one.";
  }
  return null;
}

/** A title made from a file name: "leave_policy-2026.md" gives "Leave policy 2026". */
export function titleFromFileName(fileName: string): string {
  const stem = fileName.replace(/\.[A-Za-z0-9]{1,5}$/, "");
  const words = stem
    .replace(/[_\-.]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  const title = words.charAt(0).toUpperCase() + words.slice(1);
  return title.slice(0, TITLE_MAX).trim();
}

const title = z
  .string()
  .trim()
  .min(TITLE_MIN, `Give the policy a title of at least ${TITLE_MIN} characters.`)
  .max(TITLE_MAX, `Keep the title to ${TITLE_MAX} characters or fewer.`);

const changeNote = z.string().trim().max(CHANGE_NOTE_MAX, `Keep the change note to ${CHANGE_NOTE_MAX} characters or fewer.`);

const effectiveFrom = z.string().refine(isIsoDate, "Choose the date it takes effect.");

export const documentFormSchema = z.object({
  title,
  category: z.enum(CATEGORIES as [DocumentCategory, ...DocumentCategory[]]),
  roles: z.array(z.enum(AUDIENCE_ROLES as [AudienceRole, ...AudienceRole[]])),
  department_ids: z.array(z.string()),
  location_ids: z.array(z.string()),
  effective_from: effectiveFrom,
  change_note: changeNote,
  owner: z.custom<PersonChoice>().nullable(),
});

export type DocumentFormInput = z.input<typeof documentFormSchema>;
export type DocumentFormValues = z.output<typeof documentFormSchema>;
export type DocumentField = keyof DocumentFormInput | "file";

/** A new policy's form: everyone may read it, it takes effect `today`. */
export function emptyDocumentForm(today: string): DocumentFormInput {
  return { title: "", category: "general", roles: [], department_ids: [], location_ids: [], effective_from: today, change_note: "", owner: null };
}

/**
 * A new version's form. A later version takes effect on `today` or after,
 * and after the version in force (`inForceFrom`) when there is one: the API
 * checks this when the version is published, the form says so sooner.
 */
export function versionFormSchema(today: string, inForceFrom: string | null) {
  return z.object({
    title: z.union([z.literal(""), title]),
    effective_from: effectiveFrom
      .refine((date) => !isIsoDate(date) || date >= today, "Choose today or a later date.")
      .refine(
        (date) => !isIsoDate(date) || inForceFrom === null || date > inForceFrom,
        inForceFrom === null ? "" : `Choose a date after ${formatLongDate(inForceFrom)}, when the version in force took effect.`,
      ),
    change_note: changeNote,
  });
}

export type VersionFormInput = z.input<ReturnType<typeof versionFormSchema>>;
export type VersionFormValues = z.output<ReturnType<typeof versionFormSchema>>;
export type VersionField = keyof VersionFormInput | "file";

/** A new version's form: the title stays as it is unless it is changed. */
export function emptyVersionForm(today: string): VersionFormInput {
  return { title: "", effective_from: today, change_note: "" };
}

/** A new policy as the multipart body names its fields; the file travels beside them. */
export interface NewDocumentFields {
  title: string;
  category: DocumentCategory;
  audience_roles: AudienceRole[];
  audience_department_ids: string[];
  audience_location_ids: string[];
  effective_from: string;
  change_note: string | null;
  owner_id: string | null;
}

/** A new version as the multipart body names its fields; the file travels beside them. */
export interface NewVersionFields {
  effective_from: string;
  change_note: string | null;
  title: string | null;
}

export function toDocumentFields(values: DocumentFormValues): NewDocumentFields {
  return {
    title: values.title,
    category: values.category,
    audience_roles: AUDIENCE_ROLES.filter((role) => values.roles.includes(role)),
    audience_department_ids: [...values.department_ids],
    audience_location_ids: [...values.location_ids],
    effective_from: values.effective_from,
    change_note: values.change_note === "" ? null : values.change_note,
    owner_id: values.owner?.id ?? null,
  };
}

export function toVersionFields(values: VersionFormValues): NewVersionFields {
  return {
    effective_from: values.effective_from,
    change_note: values.change_note === "" ? null : values.change_note,
    title: values.title === "" ? null : values.title,
  };
}

/** The multipart body: each field with a value (a list as the same name repeated), then the file. */
export function uploadFormData(fields: NewDocumentFields | NewVersionFields, file: File): FormData {
  const form = new FormData();
  for (const [name, value] of Object.entries(fields) as [string, string | string[] | null][]) {
    if (Array.isArray(value)) {
      for (const item of value) {
        form.append(name, item);
      }
    } else if (value !== null && value !== "") {
      form.append(name, value);
    }
  }
  form.append("file", file, file.name);
  return form;
}

const DOCUMENT_FIELDS: Readonly<Record<string, DocumentField>> = {
  file: "file",
  title: "title",
  category: "category",
  audience_roles: "roles",
  audience_department_ids: "department_ids",
  audience_location_ids: "location_ids",
  effective_from: "effective_from",
  change_note: "change_note",
  owner_id: "owner",
};

/** The new-policy form's field for an API body field, or null. */
export function documentFieldFor(apiField: string): DocumentField | null {
  return DOCUMENT_FIELDS[apiField] ?? null;
}

const VERSION_FIELDS: Readonly<Record<string, VersionField>> = { file: "file", title: "title", effective_from: "effective_from", change_note: "change_note" };

/** The new-version form's field for an API body field, or null. */
export function versionFieldFor(apiField: string): VersionField | null {
  return VERSION_FIELDS[apiField] ?? null;
}
