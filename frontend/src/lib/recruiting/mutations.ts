"use client";

import { useState } from "react";
import { useMutation, useQueryClient, type QueryClient } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { ifMatch, problemStatus, unwrap } from "@/lib/api/request";
import type { AddApplicationBody, CandidateUpdate, UploadResumeBody } from "@/lib/api/types";
import { idempotencyKeys } from "@/lib/performance/idempotency";
import { clockOptions } from "@/lib/time/queries";

import { applicationFormData } from "./candidate-form";
import { toApplicationView, toCandidateCard, toCandidateView, toRequisitionView, toResumeView } from "./mappers";
import { findCard, moveOnPipeline, withCard } from "./pipeline";
import { pipelineOptions, withVersion, type ResumeData } from "./queries";
import type { RequisitionFields } from "./requisition-form";
import type { ApplicationView, CandidateCard, JobClosedReason, MoveChoice, RequisitionView } from "./types";

/*
 * What the recruiting pages change. Creates carry an Idempotency-Key, so a
 * retry never makes a second record; moves, edits and status changes carry
 * the version they were made against (If-Match), so they never overwrite
 * someone else's newer change. After each change the lists that show it are
 * read again; the live events do the same for everyone else's changes.
 */

export interface MoveRequestInput {
  card: Pick<CandidateCard, "id" | "version">;
  choice: MoveChoice;
}

/**
 * Now by the API's clock, as an instant: the browser's clock moved by the
 * offset the API's clock reported (they can be days apart, or months on a
 * stack frozen at its anchor date). The board shows only once that clock has
 * been read; were it not, the browser's own time would stand in.
 */
function apiNowIso(queryClient: QueryClient): string {
  const offsetMs = queryClient.getQueryData(clockOptions().queryKey)?.offsetMs ?? 0;
  return new Date(Date.now() + offsetMs).toISOString();
}

/**
 * A move on a job's board, shown at once: the card goes to its new column
 * (waiting there, without further moves, for the API's answer) and goes back
 * if the API refuses. A refusal because the application changed (409 for a
 * stage the move no longer fits, 412 for a stale version) reads the board
 * again, so it shows what is true now.
 */
export function useMoveApplication(requisitionId: string) {
  const queryClient = useQueryClient();
  const { queryKey } = pipelineOptions(requisitionId);
  return useMutation({
    mutationFn: ({ card, choice }: MoveRequestInput) =>
      unwrap(
        api.POST("/recruiting/applications/{application_id}/move", {
          params: { path: { application_id: card.id }, header: { "If-Match": ifMatch(card.version) } },
          body: { to_stage: choice.to, reason: choice.reason, note: choice.note },
        }),
      ),
    onMutate: async ({ card, choice }) => {
      // A refetch already on its way would put the card back before the API answers, so it is cancelled first.
      await queryClient.cancelQueries({ queryKey });
      const board = queryClient.getQueryData(queryKey);
      const before = board ? findCard(board, card.id) : null;
      if (board) {
        queryClient.setQueryData(queryKey, moveOnPipeline(board, card.id, choice.to, apiNowIso(queryClient)));
      }
      return { before };
    },
    onError: (error, _input, context) => {
      // Only this card goes back, so another move made meanwhile keeps its place.
      const before = context?.before;
      if (before) {
        queryClient.setQueryData(queryKey, (board) => (board ? withCard(board, before) : board));
      }
      const status = problemStatus(error);
      if (status === 409 || status === 412 || status === 428) {
        void queryClient.invalidateQueries({ queryKey });
      }
    },
    onSuccess: (answer) => {
      // The API's card: its new version and the moves it allows from its new stage.
      queryClient.setQueryData(queryKey, (board) => (board ? withCard(board, toCandidateCard(answer)) : board));
    },
    onSettled: (_answer, _error, { card }) => {
      // The application (and its timeline below it) and the jobs list's counts change with every move.
      void queryClient.invalidateQueries({ queryKey: queryKeys.recruiting.application(card.id) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.recruiting.allRequisitions });
    },
  });
}

/** Every jobs list (the prefix of queryKeys.recruiting.requisitions). */
const JOB_LISTS = [...queryKeys.recruiting.allRequisitions, "list"] as const;

/**
 * After a job changed: its drawer shows the API's answer at once, and its
 * lists and board are read again (a held or closed job allows fewer moves).
 */
function jobChanged(queryClient: QueryClient, saved?: RequisitionView): Promise<void> {
  if (saved) {
    queryClient.setQueryData(queryKeys.recruiting.requisition(saved.id), saved);
  }
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: saved ? JOB_LISTS : queryKeys.recruiting.allRequisitions }),
    queryClient.invalidateQueries({ queryKey: queryKeys.recruiting.allPipelines }),
  ]).then(() => undefined);
}

export interface CloseJobInput {
  reason: JobClosedReason;
  /** Reject the applications still open, with "the position is filled" or as cancelled. */
  rejectRemaining: boolean;
}

/** The requisition drawer's requests: create, edit, and each step of a job's life. */
export function useRequisitionRequests() {
  const queryClient = useQueryClient();
  const [keys] = useState(idempotencyKeys);
  // Submitting and withdrawing put a request in, or take it out of, an approver's inbox.
  const approvalsChanged = () => queryClient.invalidateQueries({ queryKey: queryKeys.approvals.all });
  const path = (job: Pick<RequisitionView, "id" | "version">) => ({ path: { requisition_id: job.id }, header: { "If-Match": ifMatch(job.version) } });

  return {
    async create(fields: RequisitionFields): Promise<RequisitionView> {
      const saved = await unwrap(api.POST("/recruiting/requisitions", { params: { header: { "Idempotency-Key": keys.keyFor("requisition", fields) } }, body: fields }));
      keys.settled("requisition", fields);
      const view = toRequisitionView(saved);
      await jobChanged(queryClient, view);
      return view;
    },
    async update(job: Pick<RequisitionView, "id" | "version">, changes: Partial<RequisitionFields>): Promise<RequisitionView> {
      const saved = await unwrap(api.PATCH("/recruiting/requisitions/{requisition_id}", { params: path(job), body: changes }));
      const view = toRequisitionView(saved);
      await jobChanged(queryClient, view);
      return view;
    },
    async submit(job: Pick<RequisitionView, "id" | "version">): Promise<RequisitionView> {
      const saved = await unwrap(api.POST("/recruiting/requisitions/{requisition_id}/submit", { params: path(job) }));
      const view = toRequisitionView(saved);
      await Promise.all([jobChanged(queryClient, view), approvalsChanged()]);
      return view;
    },
    async withdraw(job: Pick<RequisitionView, "id" | "version">): Promise<RequisitionView> {
      const saved = await unwrap(api.POST("/recruiting/requisitions/{requisition_id}/withdraw", { params: path(job) }));
      const view = toRequisitionView(saved);
      await Promise.all([jobChanged(queryClient, view), approvalsChanged()]);
      return view;
    },
    async hold(job: Pick<RequisitionView, "id" | "version">): Promise<RequisitionView> {
      const saved = await unwrap(api.POST("/recruiting/requisitions/{requisition_id}/hold", { params: path(job) }));
      const view = toRequisitionView(saved);
      await jobChanged(queryClient, view);
      return view;
    },
    async reopen(job: Pick<RequisitionView, "id" | "version">): Promise<RequisitionView> {
      const saved = await unwrap(api.POST("/recruiting/requisitions/{requisition_id}/reopen", { params: path(job) }));
      const view = toRequisitionView(saved);
      await jobChanged(queryClient, view);
      return view;
    },
    async close(job: Pick<RequisitionView, "id" | "version">, { reason, rejectRemaining }: CloseJobInput): Promise<RequisitionView> {
      const saved = await unwrap(
        api.POST("/recruiting/requisitions/{requisition_id}/close", { params: path(job), body: { reason, reject_remaining: rejectRemaining } }),
      );
      const view = toRequisitionView(saved);
      await jobChanged(queryClient, view);
      return view;
    },
    async remove(job: Pick<RequisitionView, "id" | "version">): Promise<void> {
      await unwrap(api.DELETE("/recruiting/requisitions/{requisition_id}", { params: path(job) }));
      queryClient.removeQueries({ queryKey: queryKeys.recruiting.requisition(job.id) });
      await jobChanged(queryClient);
    },
    /** Reads the job again (after a change was refused because someone else's came first). */
    refresh: () => jobChanged(queryClient),
  };
}

/** A candidate as the add-candidate drawer sends them; the resume travels beside them as a file. */
export type NewApplicationFields = Omit<AddApplicationBody, "resume">;

/** Adds a candidate to a job, with their resume when there is one (multipart, as the API takes it). */
export function useAddApplication(requisitionId: string) {
  const queryClient = useQueryClient();
  const [keys] = useState(idempotencyKeys);
  return async function addApplication(fields: NewApplicationFields, resume: File | null): Promise<ApplicationView> {
    // The same person with the same file is the same request: a retry reuses its key.
    const signature = { ...fields, resume: resume ? { name: resume.name, size: resume.size, modified: resume.lastModified } : null };
    const target = `application ${requisitionId}`;
    const saved = await unwrap(
      api.POST("/recruiting/requisitions/{requisition_id}/applications", {
        params: { path: { requisition_id: requisitionId }, header: { "Idempotency-Key": keys.keyFor(target, signature) } },
        body: fields,
        bodySerializer: (body) => applicationFormData(body, resume),
      }),
    );
    keys.settled(target, signature);
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: queryKeys.recruiting.pipeline(requisitionId) }),
      queryClient.invalidateQueries({ queryKey: queryKeys.recruiting.allRequisitions }),
    ]);
    return toApplicationView(saved);
  };
}

/**
 * A resume for an application, new or in place of the last one (HR and
 * admins), as a multipart upload. A replacement names the version it
 * replaces (If-Match), so two people never overwrite each other unseen. The
 * API answers at once with the resume waiting to be read; the drawer then
 * polls until the text is there, and the board's card shows it reading.
 */
export function useUploadResume(applicationId: string) {
  const queryClient = useQueryClient();
  const resumeKey = queryKeys.recruiting.resume(applicationId);
  return useMutation({
    mutationFn: async ({ file, version }: { file: File; version: number | null }): Promise<ResumeData> => {
      const { data, version: saved } = await withVersion(
        api.PUT("/recruiting/applications/{application_id}/resume", {
          params: { path: { application_id: applicationId }, header: version === null ? {} : { "If-Match": ifMatch(version) } },
          // The file travels as multipart form data; this placeholder only satisfies the generated type.
          body: { resume: "" } satisfies UploadResumeBody,
          bodySerializer: () => {
            const form = new FormData();
            form.append("resume", file, file.name);
            return form;
          },
        }),
      );
      return { resume: toResumeView(data), version: saved };
    },
    onSuccess: (saved) => {
      queryClient.setQueryData(resumeKey, saved);
      void queryClient.invalidateQueries({ queryKey: queryKeys.recruiting.allPipelines });
    },
    onError: (error) => {
      const status = problemStatus(error);
      if (status === 412 || status === 428) {
        void queryClient.invalidateQueries({ queryKey: resumeKey });
      }
    },
  });
}

export interface CandidateEdit {
  candidate: Pick<ApplicationView["candidate"], "id" | "version">;
  changes: CandidateUpdate;
}

/**
 * A change to a candidate's details from their drawer, made against the
 * version the drawer shows (If-Match). The drawer shows the API's answer at
 * once; the boards are read again, since their cards show the name. When
 * someone else changed the candidate first, the application is read again so
 * the next save starts from what is true now.
 */
export function useUpdateCandidate(applicationId: string) {
  const queryClient = useQueryClient();
  const applicationKey = queryKeys.recruiting.application(applicationId);
  return useMutation({
    mutationFn: ({ candidate, changes }: CandidateEdit) =>
      unwrap(
        api.PATCH("/recruiting/candidates/{candidate_id}", {
          params: { path: { candidate_id: candidate.id }, header: { "If-Match": ifMatch(candidate.version) } },
          body: changes,
        }),
      ),
    onSuccess: (saved) => {
      queryClient.setQueryData<ApplicationView>(applicationKey, (view) => (view ? { ...view, candidate: toCandidateView(saved) } : view));
      void queryClient.invalidateQueries({ queryKey: queryKeys.recruiting.allPipelines });
    },
    onError: (error) => {
      const status = problemStatus(error);
      if (status === 412 || status === 428) {
        void queryClient.invalidateQueries({ queryKey: applicationKey });
      }
    },
  });
}

export interface HireOutcome {
  employeeId: string;
  employeeCode: string;
  checklistId: string | null;
}

/**
 * The hire: the person, their user, their onboarding checklist and the
 * application's last move, in one request. `idempotencyKey` comes from the
 * dialog's keys (made once per opening), so pressing Hire twice, or retrying
 * after a lost answer, with the same work email hires once.
 */
export function useHire() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ application, workEmail, idempotencyKey }: { application: Pick<ApplicationView, "id" | "version">; workEmail: string; idempotencyKey: string }) =>
      unwrap(
        api.POST("/recruiting/applications/{application_id}/hire", {
          params: { path: { application_id: application.id }, header: { "If-Match": ifMatch(application.version), "Idempotency-Key": idempotencyKey } },
          body: { work_email: workEmail },
        }),
      ),
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.recruiting.all }),
        queryClient.invalidateQueries({ queryKey: queryKeys.people.all }),
        queryClient.invalidateQueries({ queryKey: queryKeys.onboarding.all }),
      ]),
  });
}

/** The API's answer to a hire, as the dialog's success step shows it. */
export function toHireOutcome(answer: { employee_id: string; employee_code: string; checklist_id: string | null }): HireOutcome {
  return { employeeId: answer.employee_id, employeeCode: answer.employee_code, checklistId: answer.checklist_id };
}
