import { queryOptions } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { ifMatch, unwrap } from "@/lib/api/request";
import type { Rubric, RubricCriterionIn, RubricView } from "@/lib/recruiting/rubric";

/*
 * What the rubric page reads and changes. Edits and the submission carry the
 * draft's version (If-Match), so they never overwrite a newer change.
 */

/** A job's rubrics: the approved revision, the open one and the history. */
export function rubricOptions(jobId: string) {
  return queryOptions({
    queryKey: queryKeys.recruitingAi.rubric(jobId),
    queryFn: async ({ signal }): Promise<RubricView> =>
      unwrap(api.GET("/recruiting/requisitions/{requisition_id}/rubric", { params: { path: { requisition_id: jobId } }, signal })),
  });
}

/** Drafts a rubric from the job's description with AI; it starts as a draft. */
export function draftRubric(jobId: string): Promise<Rubric> {
  return unwrap(api.POST("/recruiting/requisitions/{requisition_id}/rubric/draft", { params: { path: { requisition_id: jobId } } }));
}

/** Saves criteria: a new draft when `rubric` is null, else the draft's criteria replaced. */
export function saveRubric(jobId: string, rubric: Rubric | null, body: { criteria: RubricCriterionIn[] }): Promise<Rubric> {
  if (rubric === null) {
    return unwrap(api.POST("/recruiting/requisitions/{requisition_id}/rubric", { params: { path: { requisition_id: jobId } }, body }));
  }
  return unwrap(
    api.PUT("/recruiting/rubrics/{rubric_id}", {
      params: { path: { rubric_id: rubric.id }, header: { "If-Match": ifMatch(rubric.version) } },
      body,
    }),
  );
}

/** Sends a saved draft for approval by another HR person. */
export function submitRubric(rubric: Rubric): Promise<Rubric> {
  return unwrap(
    api.POST("/recruiting/rubrics/{rubric_id}/submit", {
      params: { path: { rubric_id: rubric.id }, header: { "If-Match": ifMatch(rubric.version) } },
    }),
  );
}
