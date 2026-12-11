import { api } from "@/lib/api/client";
import { settle } from "@/lib/api/request";
import { describeProblem } from "@/lib/problem-messages";

/** Queues a failed job to run again. Returns null when it worked, else why not, in plain words. */
export async function retryJob(jobId: number): Promise<string | null> {
  const result = await settle(api.POST("/admin/jobs/{job_id}/retry", { params: { path: { job_id: jobId } } }));
  if (result.ok) {
    return null;
  }
  const { title, detail } = describeProblem(result.problem);
  return `${title}. ${detail}`;
}
