import * as z from "zod/mini";

import type { Topic } from "@/lib/api/types";

/*
 * The events the notification stream sends, checked with a schema before
 * anything reads them. Zod's "mini" build keeps this small enough for code
 * that every app page loads in the background.
 */

/** Every kind of notification, in the API's order. */
export const TOPICS = [
  "leave.requested",
  "leave.decided",
  "leave.cancelled",
  "leave.withdrawn",
  "regularisation.requested",
  "regularisation.decided",
  "approval.reminder",
  "employee.exited",
] as const satisfies readonly Topic[];

// Fails to compile when the API gains a kind this list does not have yet.
type MissingTopic = Exclude<Topic, (typeof TOPICS)[number]>;
export const ALL_TOPICS_LISTED: [MissingTopic] extends [never] ? true : never = true;

/** The data of a `notification` event. */
export const streamNotificationSchema = z.object({
  id: z.string(),
  kind: z.enum(TOPICS),
  title: z.string(),
  link: z.nullable(z.string()),
  created_at: z.string(),
  /** How many notifications are unread now, for the badge. */
  unread: z.number(),
});

export type StreamNotification = z.infer<typeof streamNotificationSchema>;

/** The notification in an event's data, or null when the data is not one. */
export function parseStreamNotification(data: string): StreamNotification | null {
  let value: unknown;
  try {
    value = JSON.parse(data);
  } catch {
    return null;
  }
  const result = streamNotificationSchema.safeParse(value);
  return result.success ? result.data : null;
}
