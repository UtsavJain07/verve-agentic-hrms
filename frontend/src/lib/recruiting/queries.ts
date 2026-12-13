import { keepPreviousData, queryOptions } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys, type RequisitionsParams } from "@/lib/api/query-keys";
import { problemStatus, unwrap } from "@/lib/api/request";
import type { RequisitionsPage } from "@/lib/api/types";

import { toApplicationView, toHirePreviewView, toJobSummary, toPipelineView, toRequisitionView, toResumeView, toTimelineEntryView } from "./mappers";
import type { JobSummary, RequisitionStatus, ResumeView } from "./types";

/*
 * What the recruiting pages read. Keys come only from queryKeys.recruiting,
 * so the live events (a new application, a hire, a decided requisition)
 * refresh exactly the lists that show them.
 */

/** Jobs per request: the API's most. A company's jobs fit in a page or two. */
const JOBS_PAGE_SIZE = 100;
/** A ceiling on the pages read for one list, so a runaway cursor never loops. */
const JOBS_MAX_PAGES = 20;

/** The jobs list, every page of it, in the API's order. */
export function requisitionsOptions(params: RequisitionsParams) {
  return queryOptions({
    queryKey: queryKeys.recruiting.requisitions(params),
    queryFn: async ({ signal }): Promise<JobSummary[]> => {
      const jobs: JobSummary[] = [];
      let cursor: string | null = null;
      for (let page = 0; page < JOBS_MAX_PAGES; page += 1) {
        const answer: RequisitionsPage = await unwrap(
          api.GET("/recruiting/requisitions", {
            params: {
              query: {
                status: params.status as RequisitionStatus | undefined,
                department_id: params.department_id,
                cursor: cursor ?? undefined,
                limit: JOBS_PAGE_SIZE,
              },
            },
            signal,
          }),
        );
        jobs.push(...answer.items.map(toJobSummary));
        cursor = answer.next_cursor;
        if (cursor === null) {
          break;
        }
      }
      return jobs;
    },
    // A new filter keeps showing the previous jobs (dimmed) until its own arrive.
    placeholderData: keepPreviousData,
  });
}

/** One job in full, for its drawer. */
export function requisitionOptions(id: string) {
  return queryOptions({
    queryKey: queryKeys.recruiting.requisition(id),
    queryFn: async ({ signal }) => toRequisitionView(await unwrap(api.GET("/recruiting/requisitions/{requisition_id}", { params: { path: { requisition_id: id } }, signal }))),
  });
}

/** A job's board: the job and every application the viewer may see. */
export function pipelineOptions(requisitionId: string) {
  return queryOptions({
    queryKey: queryKeys.recruiting.pipeline(requisitionId),
    queryFn: async ({ signal }) =>
      toPipelineView(await unwrap(api.GET("/recruiting/requisitions/{requisition_id}/pipeline", { params: { path: { requisition_id: requisitionId } }, signal }))),
  });
}

/** One application in full, for the candidate drawer. */
export function applicationOptions(applicationId: string) {
  return queryOptions({
    queryKey: queryKeys.recruiting.application(applicationId),
    queryFn: async ({ signal }) =>
      toApplicationView(await unwrap(api.GET("/recruiting/applications/{application_id}", { params: { path: { application_id: applicationId } }, signal }))),
  });
}

/** What happened to an application: its moves, interviews, scorecards and offer steps. */
export function timelineOptions(applicationId: string) {
  return queryOptions({
    queryKey: queryKeys.recruiting.timeline(applicationId),
    queryFn: async ({ signal }) =>
      (await unwrap(api.GET("/recruiting/applications/{application_id}/timeline", { params: { path: { application_id: applicationId } }, signal }))).map(
        toTimelineEntryView,
      ),
  });
}

/** The version an ETag names ("3", or W/"3"), or null when there is none. */
export function versionFromEtag(etag: string | null): number | null {
  const match = /^(?:W\/)?"(\d+)"$/.exec(etag ?? "");
  return match ? Number(match[1]) : null;
}

/** A request's data and the version its ETag names: the resume carries its version only in the header. */
export async function withVersion<T>(request: Promise<{ data?: T; error?: unknown; response: Response }>): Promise<{ data: T; version: number | null }> {
  let etag: string | null = null;
  const data = await unwrap(
    request.then((result) => {
      etag = result.response.headers.get("ETag");
      return result;
    }),
  );
  return { data, version: versionFromEtag(etag) };
}

/** An application's resume with its version (for If-Match on a replacement), or null when none was uploaded. */
export interface ResumeData {
  resume: ResumeView;
  version: number | null;
}

/** An application's resume: the file's details and the text read out of it; null when it has none (the API's 404). */
export function resumeOptions(applicationId: string) {
  return queryOptions({
    queryKey: queryKeys.recruiting.resume(applicationId),
    queryFn: async ({ signal }): Promise<ResumeData | null> => {
      try {
        const { data, version } = await withVersion(api.GET("/recruiting/applications/{application_id}/resume", { params: { path: { application_id: applicationId } }, signal }));
        return { resume: toResumeView(data), version };
      } catch (error) {
        if (problemStatus(error) === 404) {
          return null;
        }
        throw error;
      }
    },
  });
}

/** Where the resume file downloads from: the API sends it as an attachment, never to show in the page. */
export function resumeFileUrl(applicationId: string): string {
  return `/api/proxy/recruiting/applications/${encodeURIComponent(applicationId)}/resume/file`;
}

/** What a hire will create; read afresh each time the dialog opens, since the offer behind it can change. */
export function hirePreviewOptions(applicationId: string) {
  return queryOptions({
    queryKey: queryKeys.recruiting.hirePreview(applicationId),
    queryFn: async ({ signal }) =>
      toHirePreviewView(await unwrap(api.GET("/recruiting/applications/{application_id}/hire-preview", { params: { path: { application_id: applicationId } }, signal }))),
    staleTime: 0,
    gcTime: 0,
  });
}
