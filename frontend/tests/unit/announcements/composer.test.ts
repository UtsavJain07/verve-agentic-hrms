import { describe, expect, it } from "vitest";

import {
  audienceLocked,
  composerFieldFor,
  composerFor,
  composerPlan,
  composerSchema,
  emptyComposer,
  isoToLocalInput,
  localInputToIso,
  postFields,
  type ComposerInput,
  type ComposerValues,
} from "@/lib/announcements/composer";
import { toPostView } from "@/lib/announcements/mappers";
import type { PostView } from "@/lib/announcements/types";

import { announcementSource } from "../../support/talent";

const NOW = Date.parse("2026-12-10T10:00:00Z");
const schema = composerSchema(() => NOW);

function values(overrides: Partial<ComposerInput> = {}): ComposerValues {
  return schema.parse({ ...emptyComposer(), title: "Office closed on Friday", body: "The office is closed.", ...overrides });
}

function problemsOf(input: Partial<ComposerInput>): Record<string, string> {
  const result = schema.safeParse({ ...emptyComposer(), title: "Office closed on Friday", body: "The office is closed.", ...input });
  return result.success ? {} : Object.fromEntries(result.error.issues.map((issue) => [issue.path.join("."), issue.message]));
}

const tomorrow = isoToLocalInput("2026-12-11T04:30:00Z");

function post(overrides: Parameters<typeof announcementSource>[1] = {}): PostView {
  return toPostView(announcementSource("a1", overrides));
}

const draftPost = post({ status: "draft", published_at: null });
const scheduledPost = post({ status: "scheduled", published_at: null, publish_at: "2026-12-11T04:30:00Z" });
const publishedPost = post();

describe("the composer's checks", () => {
  it("want a title and the text", () => {
    expect(problemsOf({ title: " A ", body: "  " })).toEqual({
      title: "Give the post a title of at least 3 characters.",
      body: "Write the post.",
    });
  });

  it("want a department or an office when the post is not for everyone", () => {
    expect(problemsOf({ audience: "departments" })).toEqual({ department_ids: "Choose at least one department." });
    expect(problemsOf({ audience: "locations" })).toEqual({ location_ids: "Choose at least one location." });
    expect(problemsOf({ audience: "locations", location_ids: ["l-blr"] })).toEqual({});
  });

  it("want a schedule at least a minute from the API's now", () => {
    expect(problemsOf({ when: "schedule" })).toEqual({ publish_at: "Choose the date and time it goes out." });
    expect(problemsOf({ when: "schedule", publish_at: isoToLocalInput("2026-12-10T10:00:30Z") })).toEqual({
      publish_at: "Choose a time at least a minute from now.",
    });
    expect(problemsOf({ when: "schedule", publish_at: tomorrow })).toEqual({});
    expect(problemsOf({ when: "now", publish_at: "not a time" })).toEqual({});
  });

  it("trim what is sent", () => {
    expect(values({ title: "  Office closed  " }).title).toBe("Office closed");
  });
});

describe("schedule times", () => {
  it("go between the browser's local time and ISO", () => {
    expect(localInputToIso(isoToLocalInput("2026-12-11T04:30:00Z"))).toBe("2026-12-11T04:30:00.000Z");
    expect(localInputToIso("")).toBeNull();
    expect(localInputToIso("2026-12-11")).toBeNull();
  });
});

describe("the composer for an existing post", () => {
  it("fills in what the post has", () => {
    const scheduled = toPostView(
      announcementSource("a9", { status: "scheduled", publish_at: "2026-12-11T04:30:00Z", audience: "locations", audience_ids: ["l-blr"], priority: "important", pinned: true }),
    );
    expect(composerFor(scheduled)).toEqual({
      title: "Office closed on Friday",
      body: "The **Bengaluru** office is closed on Friday for maintenance.",
      priority: "important",
      audience: "locations",
      department_ids: [],
      location_ids: ["l-blr"],
      pinned: true,
      when: "schedule",
      publish_at: tomorrow,
    });
    expect(composerFor(draftPost).when).toBe("draft");
    expect(composerFor(publishedPost).when).toBe("now");
  });

  it("locks priority and audience once the post is out", () => {
    expect(audienceLocked(null)).toBe(false);
    expect(audienceLocked(draftPost)).toBe(false);
    expect(audienceLocked(scheduledPost)).toBe(false);
    expect(audienceLocked(publishedPost)).toBe(true);
    expect(audienceLocked(post({ status: "archived" }))).toBe(true);
  });

  it("sends the ids of the audience chosen, and none for everyone", () => {
    expect(postFields(values({ audience: "departments", department_ids: ["d-eng"], location_ids: ["l-blr"] })).audience_ids).toEqual(["d-eng"]);
    expect(postFields(values({ audience: "everyone", department_ids: ["d-eng"] })).audience_ids).toEqual([]);
  });
});

describe("what saving sends", () => {
  it("creates a new post as a draft, then publishes it", () => {
    expect(composerPlan(null, values())).toEqual([
      { kind: "create", fields: { title: "Office closed on Friday", body_md: "The office is closed.", priority: "normal", audience: "everyone", audience_ids: [] } },
      { kind: "publish", fields: { pinned: false } },
    ]);
  });

  it("only creates a draft", () => {
    expect(composerPlan(null, values({ when: "draft", pinned: true })).map((step) => step.kind)).toEqual(["create"]);
  });

  it("schedules a new post with its pin in the one publish request", () => {
    expect(composerPlan(null, values({ when: "schedule", publish_at: tomorrow, pinned: true })).slice(1)).toEqual([
      { kind: "publish", fields: { publish_at: "2026-12-11T04:30:00.000Z", pinned: true } },
    ]);
  });

  it("sends a draft's changes before publishing it", () => {
    expect(composerPlan(draftPost, values({ ...composerFor(draftPost), title: "Office closed on Monday", when: "now" }))).toEqual([
      { kind: "update", patch: { title: "Office closed on Monday" } },
      { kind: "publish", fields: { pinned: false } },
    ]);
  });

  it("sends nothing when nothing changed", () => {
    expect(composerPlan(publishedPost, values(composerFor(publishedPost)))).toEqual([]);
    expect(composerPlan(scheduledPost, values(composerFor(scheduledPost)))).toEqual([]);
    expect(composerPlan(draftPost, values(composerFor(draftPost)))).toEqual([]);
  });

  it("changes a published post's text and pin in one request, and never its audience", () => {
    const edited = values({ ...composerFor(publishedPost), body: "Closed on Friday and Saturday.", pinned: true, audience: "departments", department_ids: ["d-eng"], priority: "important" });
    expect(composerPlan(publishedPost, edited)).toEqual([{ kind: "update", patch: { body_md: "Closed on Friday and Saturday.", pinned: true } }]);
  });

  it("unpins a scheduled post", () => {
    const pinnedLater = post({ status: "scheduled", published_at: null, publish_at: "2026-12-11T04:30:00Z", pinned: true });
    expect(composerPlan(pinnedLater, values({ ...composerFor(pinnedLater), pinned: false }))).toEqual([{ kind: "update", patch: { pinned: false } }]);
  });

  it("publishes a scheduled post again to send it now or at another time, keeping or changing its pin", () => {
    expect(composerPlan(scheduledPost, values({ ...composerFor(scheduledPost), when: "now" }))).toEqual([{ kind: "publish", fields: { pinned: false } }]);
    const later = isoToLocalInput("2026-12-12T04:30:00Z");
    expect(composerPlan(scheduledPost, values({ ...composerFor(scheduledPost), publish_at: later, pinned: true }))).toEqual([
      { kind: "publish", fields: { publish_at: "2026-12-12T04:30:00.000Z", pinned: true } },
    ]);
    const pinnedLater = post({ status: "scheduled", published_at: null, publish_at: "2026-12-11T04:30:00Z", pinned: true });
    expect(composerPlan(pinnedLater, values({ ...composerFor(pinnedLater), title: "Office closed today", when: "now" }))).toEqual([
      { kind: "update", patch: { title: "Office closed today" } },
      { kind: "publish", fields: { pinned: true } },
    ]);
  });

  it("pins a draft only as it goes out", () => {
    expect(composerPlan(draftPost, values({ ...composerFor(draftPost), pinned: true, when: "now" }))).toEqual([{ kind: "publish", fields: { pinned: true } }]);
    expect(composerPlan(draftPost, values({ ...composerFor(draftPost), pinned: true, when: "draft" }))).toEqual([]);
  });
});

describe("the API's field names", () => {
  it("map to the composer's fields", () => {
    expect(composerFieldFor("body_md", "everyone")).toBe("body");
    expect(composerFieldFor("publish_at", "everyone")).toBe("publish_at");
    expect(composerFieldFor("audience_ids", "locations")).toBe("location_ids");
    expect(composerFieldFor("audience_ids", "departments")).toBe("department_ids");
    expect(composerFieldFor("status", "everyone")).toBeNull();
  });
});
