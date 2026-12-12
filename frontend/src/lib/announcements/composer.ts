import { z } from "@/lib/zod";

import type { AudienceKind, PostView, Priority } from "./types";

/*
 * The composer: its fields, the checks that run before anything is sent,
 * and the requests that saving takes. The limits are the API's own: titles
 * of 3–140 characters, bodies up to 20,000, a schedule at least a minute
 * ahead, and at least one department or location when the post is not for
 * everyone.
 */

export const TITLE_MAX = 140;
export const BODY_MAX = 20_000;
/** A scheduled post goes out at least this long after it is saved (the API refuses anything sooner). */
export const MIN_SCHEDULE_LEAD_MS = 60_000;

export type PublishChoice = "draft" | "now" | "schedule";

/** "2026-12-11T09:30" (a datetime-local value, in the browser's time zone) as an ISO timestamp, or null. */
export function localInputToIso(value: string): string | null {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value)) {
    return null;
  }
  const time = new Date(value).getTime();
  return Number.isNaN(time) ? null : new Date(time).toISOString();
}

/** An ISO timestamp as a datetime-local value in the browser's time zone. */
export function isoToLocalInput(iso: string): string {
  const date = new Date(iso);
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

/** The checks, with `now` (milliseconds, ideally the API's clock) deciding what "a minute ahead" means. */
export function composerSchema(now: () => number) {
  return z
    .object({
      title: z.string().trim().min(3, "Give the post a title of at least 3 characters.").max(TITLE_MAX, `Keep the title to ${TITLE_MAX} characters or fewer.`),
      body: z.string().trim().min(1, "Write the post.").max(BODY_MAX, "Keep the post to 20,000 characters or fewer."),
      priority: z.enum(["normal", "important"]),
      audience: z.enum(["everyone", "departments", "locations"]),
      department_ids: z.array(z.string()),
      location_ids: z.array(z.string()),
      pinned: z.boolean(),
      when: z.enum(["draft", "now", "schedule"]),
      publish_at: z.string(),
    })
    .superRefine((values, context) => {
      if (values.audience === "departments" && values.department_ids.length === 0) {
        context.addIssue({ code: "custom", path: ["department_ids"], message: "Choose at least one department." });
      }
      if (values.audience === "locations" && values.location_ids.length === 0) {
        context.addIssue({ code: "custom", path: ["location_ids"], message: "Choose at least one location." });
      }
      if (values.when === "schedule") {
        const at = localInputToIso(values.publish_at);
        if (at === null) {
          context.addIssue({ code: "custom", path: ["publish_at"], message: "Choose the date and time it goes out." });
        } else if (Date.parse(at) < now() + MIN_SCHEDULE_LEAD_MS) {
          context.addIssue({ code: "custom", path: ["publish_at"], message: "Choose a time at least a minute from now." });
        }
      }
    });
}

export type ComposerInput = z.input<ReturnType<typeof composerSchema>>;
export type ComposerValues = z.output<ReturnType<typeof composerSchema>>;

export function emptyComposer(): ComposerInput {
  return {
    title: "",
    body: "",
    priority: "normal",
    audience: "everyone",
    department_ids: [],
    location_ids: [],
    pinned: false,
    when: "now",
    publish_at: "",
  };
}

/** The composer filled in from an existing post, to edit it. */
export function composerFor(post: PostView): ComposerInput {
  return {
    title: post.title,
    body: post.body,
    priority: post.priority,
    audience: post.audience.kind,
    department_ids: post.audience.kind === "departments" ? [...post.audience.ids] : [],
    location_ids: post.audience.kind === "locations" ? [...post.audience.ids] : [],
    pinned: post.pinned,
    when: post.status === "scheduled" ? "schedule" : post.status === "draft" ? "draft" : "now",
    publish_at: post.publishAt ? isoToLocalInput(post.publishAt) : "",
  };
}

/** Audience and priority are fixed once a post is out: the API refuses to change them. */
export function audienceLocked(post: PostView | null): boolean {
  return post !== null && (post.status === "published" || post.status === "archived");
}

export interface PostFields {
  title: string;
  body_md: string;
  priority: Priority;
  audience: AudienceKind;
  audience_ids: string[];
}

export function postFields(values: ComposerValues): PostFields {
  const ids = values.audience === "departments" ? values.department_ids : values.audience === "locations" ? values.location_ids : [];
  return { title: values.title, body_md: values.body, priority: values.priority, audience: values.audience, audience_ids: [...ids] };
}

/** What publishing sends: when it goes out (left out for now) and whether it is pinned as it does. */
export interface PublishFields {
  publish_at?: string;
  pinned: boolean;
}

/**
 * One request of a save, in order. A post is always created as a draft
 * (drafts cannot be pinned); publishing, now or at a time, is its own
 * request and carries the pin. A post that is already out or scheduled
 * changes its pin with its other changes.
 */
export type ComposerStep =
  | { kind: "create"; fields: PostFields }
  | { kind: "update"; patch: Partial<PostFields> & { pinned?: boolean } }
  | { kind: "publish"; fields: PublishFields };

function changedFields(post: PostView, fields: PostFields, locked: boolean): Partial<PostFields> {
  const patch: Partial<PostFields> = {};
  if (fields.title !== post.title) {
    patch.title = fields.title;
  }
  if (fields.body_md !== post.body) {
    patch.body_md = fields.body_md;
  }
  if (!locked && fields.priority !== post.priority) {
    patch.priority = fields.priority;
  }
  const sameAudience = fields.audience === post.audience.kind && [...fields.audience_ids].sort().join() === [...post.audience.ids].sort().join();
  if (!locked && !sameAudience) {
    patch.audience = fields.audience;
    patch.audience_ids = fields.audience_ids;
  }
  return patch;
}

/** Whether saving publishes: a draft that is to go out, or a scheduled post that is to go now or at another time. */
function publishes(post: PostView | null, when: PublishChoice, publishAt: string | null): boolean {
  const status = post?.status ?? "draft";
  if (status === "draft") {
    return when !== "draft";
  }
  if (status === "scheduled") {
    return when === "now" || (when === "schedule" && publishAt !== null && Date.parse(publishAt) !== Date.parse(post?.publishAt ?? ""));
  }
  return false;
}

/** The requests that saving the composer takes, for a new post (`post` null) or an existing one. */
export function composerPlan(post: PostView | null, values: ComposerValues): ComposerStep[] {
  const fields = postFields(values);
  const publishAt = values.when === "schedule" ? localInputToIso(values.publish_at) : null;
  const status = post?.status ?? "draft";
  const steps: ComposerStep[] = [];

  let patch: (Partial<PostFields> & { pinned?: boolean }) | null = null;
  if (post === null) {
    steps.push({ kind: "create", fields });
  } else {
    patch = changedFields(post, fields, audienceLocked(post));
  }
  const publishing = publishes(post, values.when, publishAt);
  // Only a scheduled or published post can be pinned; archiving unpins.
  const outAfterSaving = status === "published" || status === "scheduled" || (status === "draft" && values.when !== "draft");
  const wantsPin = values.pinned && outAfterSaving;

  if (patch !== null && !publishing && wantsPin !== (post?.pinned ?? false)) {
    // Already out or scheduled: the pin travels with the other changes in one request.
    patch.pinned = wantsPin;
  }
  if (patch !== null && Object.keys(patch).length > 0) {
    steps.push({ kind: "update", patch });
  }
  if (publishing) {
    // The pin is always sent with a publish, so it never depends on what an absent one would mean.
    steps.push({ kind: "publish", fields: publishAt === null ? { pinned: wantsPin } : { publish_at: publishAt, pinned: wantsPin } });
  }
  return steps;
}

export type ComposerField = keyof ComposerInput;

const DIRECT_FIELDS: ReadonlyMap<string, ComposerField> = new Map<string, ComposerField>([
  ["title", "title"],
  ["body_md", "body"],
  ["priority", "priority"],
  ["audience", "audience"],
  ["pinned", "pinned"],
  ["publish_at", "publish_at"],
]);

/** The composer's field for a field the API named; audience ids go to the list being chosen from. */
export function composerFieldFor(apiField: string, audience: AudienceKind): ComposerField | null {
  if (apiField === "audience_ids") {
    return audience === "locations" ? "location_ids" : "department_ids";
  }
  return DIRECT_FIELDS.get(apiField) ?? null;
}
