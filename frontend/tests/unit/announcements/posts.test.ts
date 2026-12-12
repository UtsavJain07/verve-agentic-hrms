import { describe, expect, it } from "vitest";

import { formatPostDay, formatPostTime } from "@/lib/announcements/format";
import { splitPinned, tilePosts, toAudienceView, toPostView } from "@/lib/announcements/mappers";
import { REACTION_KINDS, allReactions, isReactionKind, toggled } from "@/lib/announcements/reactions";

import { announcementSource } from "../../support/talent";

describe("reactions", () => {
  it("lists every kind in the bar's order, with zero for the kinds nobody chose", () => {
    const reactions = allReactions([
      { kind: "party", count: 2, mine: true },
      { kind: "thumbs_up", count: 5, mine: false },
    ]);
    expect(reactions.map((reaction) => reaction.kind)).toEqual(["thumbs_up", "heart", "party", "clap", "bulb"]);
    expect(reactions.map((reaction) => reaction.count)).toEqual([5, 0, 2, 0, 0]);
    expect(reactions.filter((reaction) => reaction.mine).map((reaction) => reaction.kind)).toEqual(["party"]);
  });

  it("never counts below zero, and leaves out kinds the bar does not have", () => {
    const reactions = allReactions([
      { kind: "heart", count: -1, mine: true },
      { kind: "thumbs_down", count: 2, mine: false },
    ]);
    expect(reactions.find((reaction) => reaction.kind === "heart")).toEqual({ kind: "heart", count: 0, mine: true });
    expect(reactions.map((reaction) => reaction.kind)).not.toContain("thumbs_down");
  });

  it("toggles one kind at a time, adding or taking away the viewer's count", () => {
    const before = allReactions([{ kind: "clap", count: 3, mine: true }]);
    const off = toggled(before, "clap");
    expect(off.find((reaction) => reaction.kind === "clap")).toEqual({ kind: "clap", count: 2, mine: false });
    const on = toggled(off, "clap");
    expect(on.find((reaction) => reaction.kind === "clap")).toEqual({ kind: "clap", count: 3, mine: true });
    expect(toggled(before, "heart").find((reaction) => reaction.kind === "clap")).toEqual(before.find((reaction) => reaction.kind === "clap"));
  });

  it("knows its kinds", () => {
    expect(REACTION_KINDS).toHaveLength(5);
    expect(isReactionKind("party")).toBe(true);
    expect(isReactionKind("thumbs_down")).toBe(false);
  });
});

describe("posts from the API", () => {
  it("map to the view the feed draws", () => {
    const post = toPostView(
      announcementSource("a1", {
        audience: "departments",
        audience_ids: ["d-people", "d-eng"],
        audience_names: ["People", "Engineering"],
        reactions: [{ kind: "thumbs_up", count: 3, mine: true }],
      }),
    );
    expect(post).toMatchObject({
      id: "a1",
      title: "Office closed on Friday",
      body: "The **Bengaluru** office is closed on Friday for maintenance.",
      priority: "normal",
      pinned: false,
      status: "published",
      audience: { kind: "departments", ids: ["d-people", "d-eng"], labels: ["Engineering", "People"] },
      author: { name: "Meera Iyer", tileColor: "#3c8c64" },
      publishAt: null,
      publishedAt: "2026-12-09T04:30:00Z",
      version: 1,
    });
    expect(post.reactions[0]).toEqual({ kind: "thumbs_up", count: 3, mine: true });
  });

  it("keep a post without an author or reactions", () => {
    const post = toPostView(announcementSource("a2", { author: null, reactions: undefined, published_at: undefined }));
    expect(post.author).toBeNull();
    expect(post.publishedAt).toBeNull();
    expect(post.reactions.every((reaction) => reaction.count === 0 && !reaction.mine)).toBe(true);
  });

  it("name their audience in order, counting any names the API could not give", () => {
    expect(toAudienceView("everyone", ["ignored"], ["Ignored"])).toEqual({ kind: "everyone", ids: [], labels: [] });
    expect(toAudienceView("locations", ["l-pune", "l-blr"], ["Pune", "Bengaluru"])).toEqual({ kind: "locations", ids: ["l-pune", "l-blr"], labels: ["Bengaluru", "Pune"] });
    expect(toAudienceView("locations", ["l-blr", "l-gone"], ["Bengaluru"]).labels).toEqual(["Bengaluru", "1 more location"]);
    expect(toAudienceView("departments", ["d-x", "d-y"], []).labels).toEqual(["2 more departments"]);
  });
});

describe("laying out the feed", () => {
  const pinned = toPostView(announcementSource("p", { pinned: true }));
  const scheduledPin = toPostView(announcementSource("s", { pinned: true, status: "scheduled", published_at: null, publish_at: "2026-12-12T04:30:00Z" }));
  const newest = toPostView(announcementSource("n1", { title: "Newest" }));
  const draft = toPostView(announcementSource("d", { status: "draft", published_at: null }));
  const older = toPostView(announcementSource("n2", { title: "Older" }));
  const oldest = toPostView(announcementSource("n3", { title: "Oldest" }));

  it("puts the pinned post that is out first and keeps the API's order for the rest", () => {
    const { pinned: hero, rest } = splitPinned([newest, scheduledPin, pinned, older]);
    expect(hero?.id).toBe("p");
    expect(rest.map((post) => post.id)).toEqual(["n1", "s", "n2"]);
  });

  it("has no hero when nothing pinned is out", () => {
    expect(splitPinned([scheduledPin, newest]).pinned).toBeNull();
  });

  it("gives the Command Center the pinned post and the latest two others that are out", () => {
    const { pinned: hero, latest } = tilePosts([draft, newest, pinned, older, oldest]);
    expect(hero?.id).toBe("p");
    expect(latest.map((post) => post.id)).toEqual(["n1", "n2"]);
    expect(tilePosts([draft]).latest).toEqual([]);
  });
});

describe("post times", () => {
  it("give the day a post went out in the company's time zone", () => {
    expect(formatPostDay("2026-12-09T20:00:00Z")).toBe("9 Dec");
    expect(formatPostDay("2026-12-09T20:00:00Z", "Asia/Kolkata")).toBe("10 Dec");
  });

  it("give the moment in the reader's own time zone", () => {
    expect(formatPostTime("2026-12-09T04:30:00Z")).toMatch(/^\d{1,2} [A-Z][a-z]{2} 2026, \d{2}:\d{2}$/);
  });
});
