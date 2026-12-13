"use client";

import { useEffect, useId, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Download, LoaderCircle } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Button } from "@/components/ui/button";
import { FieldMessages, describedBy } from "@/components/ui/field-message";
import { Skeleton } from "@/components/ui/skeleton";
import { problemStatus } from "@/lib/api/request";
import { describeFailure } from "@/lib/problem-messages";
import { RESUME_ACCEPT, resumeProblem } from "@/lib/recruiting/candidate-form";
import { useUploadResume } from "@/lib/recruiting/mutations";
import { resumeFileUrl, resumeOptions, type ResumeData } from "@/lib/recruiting/queries";
import type { ResumeView } from "@/lib/recruiting/types";

/** While the text is being read, the panel asks again every 2 seconds… */
const POLL_MS = 2_000;
/** …for up to 30 seconds, then offers to check again. */
const POLL_FOR_MS = 30_000;

interface ResumePanelProps {
  /** The application whose resume is shown. */
  applicationId: string;
  /** Whether the viewer may replace the file: HR and admins. */
  canReplace: boolean;
}

/** "ira-kulkarni.pdf · 2 pages · 184 KB". */
function fileLine(resume: ResumeView): string {
  const size = resume.sizeBytes >= 1024 * 1024 ? `${(resume.sizeBytes / (1024 * 1024)).toFixed(1)} MB` : `${Math.max(1, Math.round(resume.sizeBytes / 1024))} KB`;
  const pages = resume.pages === null ? null : resume.pages === 1 ? "1 page" : `${resume.pages} pages`;
  return [resume.filename, pages, size].filter((part): part is string => part !== null).join(" · ");
}

/**
 * The candidate drawer's Resume tab: the text read out of the resume (never
 * the file itself in the page: the API sends it only as a download), how far
 * reading it got, and the file to download. HR and admins upload a resume,
 * or replace the one there.
 */
export function ResumePanel({ applicationId, canReplace }: ResumePanelProps) {
  const headingId = `resume-${applicationId}`;
  const [waitedOut, setWaitedOut] = useState(false);
  const resume = useQuery({
    ...resumeOptions(applicationId),
    refetchInterval: (query) => (query.state.data?.resume.status === "pending" && !waitedOut ? POLL_MS : false),
  });
  const pending = resume.data?.resume.status === "pending";

  useEffect(() => {
    if (!pending || waitedOut) {
      return;
    }
    const timer = setTimeout(() => setWaitedOut(true), POLL_FOR_MS);
    return () => clearTimeout(timer);
  }, [pending, waitedOut]);

  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-4 rounded-card border border-grout p-5" data-testid="resume">
      <h3 id={headingId} className="text-lg text-fg">
        Resume
      </h3>
      {resume.isPending ? (
        <div role="status" className="flex flex-col gap-3">
          <span className="sr-only">Loading the resume</span>
          <Skeleton className="h-6 w-56" />
          <Skeleton className="h-40" />
        </div>
      ) : resume.isError ? (
        <InlineProblem error={resume.error} onRetry={() => void resume.refetch()} />
      ) : resume.data === null ? (
        <p className="text-md text-fg-muted">No resume yet.</p>
      ) : (
        <ResumeFile
          applicationId={applicationId}
          data={resume.data}
          waitedOut={waitedOut}
          onCheckAgain={() => {
            setWaitedOut(false);
            void resume.refetch();
          }}
        />
      )}
      {canReplace && resume.isSuccess && (
        <ResumeUpload applicationId={applicationId} current={resume.data} onUploaded={() => setWaitedOut(false)} />
      )}
    </section>
  );
}

interface ResumeFileProps {
  applicationId: string;
  data: ResumeData;
  waitedOut: boolean;
  onCheckAgain: () => void;
}

function ResumeFile({ applicationId, data, waitedOut, onCheckAgain }: ResumeFileProps) {
  const { resume } = data;
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-fg-muted">
          {fileLine(resume)}
          {resume.uploadedBy && <>, uploaded by {resume.uploadedBy}</>}
        </p>
        <a href={resumeFileUrl(applicationId)} download className="inline-flex items-center gap-1.5 text-md text-terracotta underline-offset-4 hover:underline">
          <Download aria-hidden className="size-4" />
          Download <span className="sr-only">{resume.filename}</span>
        </a>
      </div>
      <ResumeText resume={resume} waitedOut={waitedOut} onCheckAgain={onCheckAgain} />
    </div>
  );
}

function ResumeText({ resume, waitedOut, onCheckAgain }: { resume: ResumeView; waitedOut: boolean; onCheckAgain: () => void }) {
  if (resume.status === "pending") {
    return waitedOut ? (
      <div className="flex flex-wrap items-center gap-3">
        <p className="text-md text-fg-muted">Reading the resume is taking longer than usual.</p>
        <Button type="button" variant="secondary" size="sm" onClick={onCheckAgain}>
          Check again
        </Button>
      </div>
    ) : (
      <p role="status" className="flex items-center gap-2 text-md text-fg-muted">
        <LoaderCircle aria-hidden className="size-4 animate-spin motion-reduce:animate-none" />
        Reading the resume…
      </p>
    );
  }
  if (resume.status === "parsed" && resume.text) {
    return (
      <div className="flex flex-col gap-2 rounded-tile border border-grout bg-surface-1 p-4">
        <p className="text-md whitespace-pre-wrap break-words text-fg" data-testid="resume-text">
          {resume.text}
        </p>
        {resume.truncated && <p className="text-sm text-fg-muted">The text stops here; the rest is in the file.</p>}
      </div>
    );
  }
  if (resume.status === "encrypted") {
    return <p className="text-md text-fg-muted">The file is password-protected.</p>;
  }
  if (resume.status === "unreadable" || resume.status === "timed_out") {
    return <p className="text-md text-fg-muted">The text could not be read.</p>;
  }
  return <p className="text-md text-fg-muted">No text found: the file may be a scan.</p>;
}

/** Why an upload was refused, in words for the file field. */
function uploadFailure(error: unknown): string {
  const status = problemStatus(error);
  if (status === 413) {
    return "The file is larger than 5 MB. Choose a smaller one.";
  }
  if (status === 415) {
    return "Choose a PDF or a Word (.docx) file.";
  }
  if (status === 412 || status === 428) {
    return "Someone replaced the resume a moment ago. It has been reloaded: check it, then upload again.";
  }
  const { title, detail } = describeFailure(error);
  return `${title}. ${detail}`;
}

interface ResumeUploadProps {
  applicationId: string;
  /** The resume there now, or null when there is none yet. */
  current: ResumeData | null;
  onUploaded: () => void;
}

function ResumeUpload({ applicationId, current, onUploaded }: ResumeUploadProps) {
  const id = useId();
  const upload = useUploadResume(applicationId);
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState<string | undefined>(undefined);
  const replacing = current !== null;

  function send() {
    const problem = file === null ? "Choose a file first." : resumeProblem(file);
    if (problem !== null || file === null) {
      setError(problem ?? undefined);
      input.current?.focus();
      return;
    }
    setError(undefined);
    upload.mutate(
      { file, version: current?.version ?? null },
      {
        onSuccess: () => {
          setFile(null);
          if (input.current) {
            input.current.value = "";
          }
          onUploaded();
        },
        onError: (failure) => {
          setError(uploadFailure(failure));
          input.current?.focus();
        },
      },
    );
  }

  const hint = "A PDF or Word (.docx) file, up to 5 MB.";
  return (
    <div className="flex flex-col gap-1.5 border-t border-grout pt-4">
      <label htmlFor={id} className="text-sm text-fg-muted">
        {replacing ? "Replace the resume" : "Upload a resume"}
      </label>
      <div className="flex flex-wrap items-center gap-3">
        <input
          ref={input}
          id={id}
          type="file"
          accept={RESUME_ACCEPT}
          onChange={(event) => setFile(event.target.files?.[0] ?? null)}
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy(id, hint, error)}
          className="min-w-0 flex-1 cursor-pointer rounded-tile border border-grout-strong bg-surface-1 px-3 py-2 text-md text-fg file:mr-3 file:cursor-pointer file:rounded-[6px] file:border-0 file:bg-surface-2 file:px-3 file:py-1 file:text-fg aria-invalid:border-vermilion"
        />
        <Button type="button" size="sm" disabled={upload.isPending} onClick={send}>
          {upload.isPending && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
          {upload.isPending ? "Uploading…" : replacing ? "Replace" : "Upload"}
        </Button>
      </div>
      <FieldMessages id={id} hint={hint} error={error} />
    </div>
  );
}
