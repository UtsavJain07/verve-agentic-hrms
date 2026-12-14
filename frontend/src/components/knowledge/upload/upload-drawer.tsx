"use client";

import { useState, type RefObject } from "react";
import { useQuery } from "@tanstack/react-query";

import { problemStatus } from "@/lib/api/request";
import { explainSaveFailure, type SaveAlert } from "@/lib/forms/save-failure";
import { useCreateDocument, useUploadVersion } from "@/lib/knowledge/mutations";
import type { DocumentView, NamedRef } from "@/lib/knowledge/types";
import {
  documentFieldFor,
  documentFileProblem,
  documentFormSchema,
  emptyDocumentForm,
  emptyVersionForm,
  titleFromFileName,
  toDocumentFields,
  toVersionFields,
  versionFieldFor,
  versionFormSchema,
  type DocumentField,
  type DocumentFormInput,
  type VersionField,
  type VersionFormInput,
} from "@/lib/knowledge/upload-form";
import { departmentsOptions, locationsOptions } from "@/lib/people/queries";
import { isProblemOf } from "@/lib/problem-messages";

import { UploadFrame, type Started } from "./upload-frame";
import { DocumentFields, VersionFields } from "./upload-fields";

/** What the drawer uploads: a new policy, or a new version of one. */
export type UploadTarget = { kind: "document" } | { kind: "version"; document: DocumentView };

interface UploadDrawerProps {
  target: UploadTarget;
  /** The API's today: the default effective date, and the earliest a new version may take. */
  today: string;
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement | null>;
}

type Errors<F extends string> = Partial<Record<F, string>>;

/** Puts focus on the first field with a problem, once the messages have rendered. */
function focusFirst<F extends string>(order: readonly F[], found: Errors<F>) {
  const first = order.find((field) => found[field] !== undefined);
  if (first) {
    requestAnimationFrame(() =>
      document.querySelector<HTMLElement>(`[data-field="${first}"] input, [data-field="${first}"] select, [data-field="${first}"] textarea`)?.focus(),
    );
  }
}

/** The messages for a file the API itself refused (too large, a kind it does not read, empty); null for other failures. */
function fileRefusal(error: unknown): string | null {
  const status = problemStatus(error);
  if (status === 413) {
    return "The file is larger than 5 MB. Choose a smaller one.";
  }
  if (status === 415) {
    return "Choose a PDF, a Word (.docx), a Markdown (.md) or a text (.txt) file, without a password.";
  }
  if (isProblemOf(error, "empty-file")) {
    return "The file is empty. Choose one with the policy in it.";
  }
  if (isProblemOf(error, "version-unchanged")) {
    return "This is the same file as the latest version. Choose the updated file.";
  }
  return null;
}

/**
 * Uploading a policy, or a new version of one: the form, then the file
 * being read stage by stage, then "Open the document" and "Publish". It
 * loads the first time it opens.
 */
export default function UploadDrawer({ target, today, onClose, returnFocus }: UploadDrawerProps) {
  return target.kind === "document" ? (
    <NewPolicy today={today} onClose={onClose} returnFocus={returnFocus} />
  ) : (
    <NewVersion document={target.document} today={today} onClose={onClose} returnFocus={returnFocus} />
  );
}

const DOCUMENT_ORDER: readonly DocumentField[] = ["file", "title", "category", "effective_from", "roles", "department_ids", "location_ids", "owner", "change_note"];

function NewPolicy({ today, onClose, returnFocus }: Omit<UploadDrawerProps, "target">) {
  const createDocument = useCreateDocument();
  const departments = useQuery(departmentsOptions());
  const locations = useQuery(locationsOptions());
  const [values, setValues] = useState<DocumentFormInput>(() => emptyDocumentForm(today));
  const [file, setFile] = useState<File | null>(null);
  // The title follows the file's name until it is typed in.
  const [titleTyped, setTitleTyped] = useState(false);
  const [errors, setErrors] = useState<Errors<DocumentField>>({});
  const [alert, setAlert] = useState<SaveAlert | null>(null);
  const [saving, setSaving] = useState(false);

  function set<K extends keyof DocumentFormInput>(field: K, value: DocumentFormInput[K]) {
    if (field === "title") {
      setTitleTyped(true);
    }
    setValues((current) => ({ ...current, [field]: value }));
  }

  function chooseFile(chosen: File | null) {
    setFile(chosen);
    setErrors((current) => ({ ...current, file: undefined }));
    if (chosen !== null && !titleTyped) {
      setValues((current) => ({ ...current, title: titleFromFileName(chosen.name) }));
    }
  }

  async function submit(): Promise<Started | null> {
    setAlert(null);
    const parsed = documentFormSchema.safeParse(values);
    const found: Errors<DocumentField> = {};
    if (!parsed.success) {
      for (const issue of parsed.error.issues) {
        const field = issue.path[0];
        if (typeof field === "string" && !(field in found)) {
          found[field as DocumentField] = issue.message;
        }
      }
    }
    const problem = documentFileProblem(file);
    if (problem) {
      found.file = problem;
    }
    setErrors(found);
    if (!parsed.success || problem || file === null) {
      focusFirst(DOCUMENT_ORDER, found);
      return null;
    }
    setSaving(true);
    try {
      const created = await createDocument(toDocumentFields(parsed.data), file);
      const draft = created.draft ?? created.versions[0];
      return draft ? { documentId: created.id, versionId: draft.id, title: created.title } : null;
    } catch (error) {
      const refused = fileRefusal(error);
      if (refused) {
        setErrors({ file: refused });
        focusFirst(DOCUMENT_ORDER, { file: refused });
        return null;
      }
      const onField: Errors<DocumentField> = {};
      setAlert(
        explainSaveFailure<DocumentField>(error, {
          fieldFor: documentFieldFor,
          showOnField: (field, message) => {
            onField[field] = message;
          },
          conflict: { field: "title", message: "A policy with this title is already in the library. Upload a new version of it instead, or change the title." },
        }),
      );
      setErrors(onField);
      focusFirst(DOCUMENT_ORDER, onField);
      return null;
    } finally {
      setSaving(false);
    }
  }

  const refs = (list: readonly NamedRef[] | undefined) => (list ?? []).map((item) => ({ id: item.id, name: item.name }));
  return (
    <UploadFrame
      title="Upload a policy"
      description="It is read into passages for search, then waits as a draft until you publish it."
      fields={
        <DocumentFields
          values={values}
          errors={errors}
          file={file}
          onFile={chooseFile}
          onChange={set}
          departments={refs(departments.data)}
          locations={refs(locations.data)}
        />
      }
      onSubmit={submit}
      saving={saving}
      alert={alert}
      today={today}
      onClose={onClose}
      returnFocus={returnFocus}
    />
  );
}

const VERSION_ORDER: readonly VersionField[] = ["file", "effective_from", "change_note", "title"];

function NewVersion({ document, today, onClose, returnFocus }: Omit<UploadDrawerProps, "target"> & { document: DocumentView }) {
  const uploadVersion = useUploadVersion(document.id);
  const inForceFrom = document.current?.effectiveFrom ?? null;
  const [values, setValues] = useState<VersionFormInput>(() => emptyVersionForm(today));
  const [file, setFile] = useState<File | null>(null);
  const [errors, setErrors] = useState<Errors<VersionField>>({});
  const [alert, setAlert] = useState<SaveAlert | null>(null);
  const [saving, setSaving] = useState(false);

  function set<K extends keyof VersionFormInput>(field: K, value: VersionFormInput[K]) {
    setValues((current) => ({ ...current, [field]: value }));
  }

  async function submit(): Promise<Started | null> {
    setAlert(null);
    const parsed = versionFormSchema(today, inForceFrom).safeParse(values);
    const found: Errors<VersionField> = {};
    if (!parsed.success) {
      for (const issue of parsed.error.issues) {
        const field = issue.path[0];
        if (typeof field === "string" && !(field in found)) {
          found[field as VersionField] = issue.message;
        }
      }
    }
    const problem = documentFileProblem(file);
    if (problem) {
      found.file = problem;
    }
    setErrors(found);
    if (!parsed.success || problem || file === null) {
      focusFirst(VERSION_ORDER, found);
      return null;
    }
    setSaving(true);
    try {
      const version = await uploadVersion(toVersionFields(parsed.data), file);
      return { documentId: document.id, versionId: version.id, title: version.title };
    } catch (error) {
      const refused = fileRefusal(error);
      if (refused) {
        setErrors({ file: refused });
        focusFirst(VERSION_ORDER, { file: refused });
        return null;
      }
      const onField: Errors<VersionField> = {};
      setAlert(
        explainSaveFailure<VersionField>(error, {
          fieldFor: versionFieldFor,
          showOnField: (field, message) => {
            onField[field] = message;
          },
        }),
      );
      setErrors(onField);
      focusFirst(VERSION_ORDER, onField);
      return null;
    } finally {
      setSaving(false);
    }
  }

  return (
    <UploadFrame
      eyebrow={document.title}
      title="Upload a new version"
      description="It waits as a draft beside the version in force until you publish it."
      fields={<VersionFields values={values} errors={errors} file={file} onFile={setFile} onChange={set} today={today} currentTitle={document.title} />}
      onSubmit={submit}
      saving={saving}
      alert={alert}
      today={today}
      onClose={onClose}
      returnFocus={returnFocus}
    />
  );
}
