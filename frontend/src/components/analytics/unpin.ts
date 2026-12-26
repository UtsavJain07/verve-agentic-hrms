import { api } from "@/lib/api/client";
import { settle } from "@/lib/api/request";
import { describeProblem } from "@/lib/problem-messages";

/**
 * Unpins a chart. Returns null when it is gone, else why not, in plain words.
 * A pin that is already gone (unpinned in another tab) counts as done.
 */
export async function unpinChart(pinId: string): Promise<string | null> {
  const result = await settle(api.DELETE("/analytics/pins/{pin_id}", { params: { path: { pin_id: pinId } } }));
  if (result.ok || result.problem.status === 404) {
    return null;
  }
  const { title, detail } = describeProblem(result.problem);
  return `${title}. ${detail}`;
}
