import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AnnouncementFeed } from "@/components/announcements/announcement-feed";
import { AnnouncementViewsNav } from "@/components/announcements/announcement-views-nav";
import { AudienceChips } from "@/components/announcements/audience-chips";
import { PostActions } from "@/components/announcements/post-actions";
import { PostCard } from "@/components/announcements/post-card";
import { PostRows } from "@/components/announcements/post-rows";
import { ReactionBar } from "@/components/announcements/reaction-bar";
import { AnnouncementsTile } from "@/components/command-center/announcements-tile";
import { formatPostTime } from "@/lib/announcements/format";
import { allReactions } from "@/lib/announcements/reactions";
import { toPostView } from "@/lib/announcements/mappers";
import type { PostView } from "@/lib/announcements/types";
import { announcementViewHref, announcementViewOf } from "@/lib/announcements/views";
import { ProblemError } from "@/lib/problem";

import { announcementSource } from "../../support/talent";

function post(id: string, overrides: Parameters<typeof announcementSource>[1] = {}): PostView {
  return toPostView(announcementSource(id, overrides));
}

const published = post("a1");
const pinned = post("a-pin", { title: "Welcome to the new office", pinned: true, priority: "important" });

describe("the reaction bar", () => {
  it("is a group of five toggles that say their name and count", () => {
    const onToggle = vi.fn();
    render(<ReactionBar reactions={allReactions([{ kind: "heart", count: 4, mine: true }, { kind: "thumbs_up", count: 1, mine: false }])} onToggle={onToggle} label="Reactions to “Office closed”" />);
    const group = screen.getByRole("group", { name: "Reactions to “Office closed”" });
    expect(within(group).getAllByRole("button")).toHaveLength(5);
    expect(screen.getByRole("button", { name: "Love 4" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("button", { name: "Like 1" }).getAttribute("aria-pressed")).toBe("false");
    expect(screen.getByRole("button", { name: "Insightful 0" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Like 1" }));
    expect(onToggle).toHaveBeenCalledWith("thumbs_up");
  });

  it("pops the emoji when a reaction is added, not when it is taken back", () => {
    render(<ReactionBar reactions={allReactions([{ kind: "heart", count: 4, mine: true }])} onToggle={() => {}} label="Reactions" />);
    const like = screen.getByRole("button", { name: "Like 0" });
    const before = like.querySelector("[aria-hidden]");
    fireEvent.click(like);
    expect(like.querySelector("[aria-hidden]")).not.toBe(before);

    const love = screen.getByRole("button", { name: "Love 4" });
    const loveBefore = love.querySelector("[aria-hidden]");
    fireEvent.click(love);
    expect(love.querySelector("[aria-hidden]")).toBe(loveBefore);
  });

  it("can be switched off", () => {
    render(<ReactionBar reactions={allReactions([])} onToggle={() => {}} label="Reactions" disabled />);
    expect(screen.getAllByRole("button").every((button) => (button as HTMLButtonElement).disabled)).toBe(true);
  });
});

describe("a post card", () => {
  it("shows who wrote it and when, who it is for, and the text as Markdown", () => {
    render(<PostCard post={published} />);
    const card = screen.getByRole("article", { name: "Office closed on Friday" });
    expect(within(card).getByText("Meera Iyer")).toBeTruthy();
    expect(within(card).getByText(formatPostTime("2026-12-09T04:30:00Z")).getAttribute("datetime")).toBe("2026-12-09T04:30:00Z");
    expect(within(within(card).getByRole("list", { name: "Audience" })).getByText("Everyone")).toBeTruthy();
    expect(within(card).getByText("Bengaluru").tagName).toBe("STRONG");
    expect(within(card).queryByTestId("important-badge")).toBeNull();
    expect(within(card).queryByRole("group")).toBeNull();
  });

  it("marks important, pinned and unpublished posts in words", () => {
    render(<PostCard post={post("a2", { priority: "important", pinned: true, status: "scheduled", published_at: null, publish_at: "2026-12-11T04:30:00Z" })} />);
    expect(screen.getByTestId("important-badge").textContent).toBe("Important");
    expect(screen.getByText("Pinned")).toBeTruthy();
    expect(screen.getByText("Scheduled")).toBeTruthy();
    expect(screen.getByText(`Goes out ${formatPostTime("2026-12-11T04:30:00Z")}`)).toBeTruthy();
  });

  it("offers reactions on published posts only", () => {
    const onToggleReaction = vi.fn();
    const { rerender } = render(<PostCard post={published} onToggleReaction={onToggleReaction} />);
    fireEvent.click(within(screen.getByRole("group", { name: "Reactions to “Office closed on Friday”" })).getByRole("button", { name: "Celebrate 0" }));
    expect(onToggleReaction).toHaveBeenCalledWith(published, "party");

    rerender(<PostCard post={post("a3", { status: "draft", published_at: null })} onToggleReaction={onToggleReaction} />);
    expect(screen.queryByRole("group")).toBeNull();
  });

  it("folds a long post until the rest is asked for", () => {
    render(<PostCard post={post("a4", { body_md: `${"A long paragraph about the move. ".repeat(60)}\n\nThe end.` })} />);
    const toggle = screen.getByRole("button", { name: "Read the rest" });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(toggle.textContent).toBe("Show less");
  });

  it("lists at most four audience chips, then how many more", () => {
    render(
      <AudienceChips audience={{ kind: "departments", ids: ["1", "2", "3", "4", "5", "6"], labels: ["Design", "Engineering", "Finance", "People", "Sales", "Support"] }} />,
    );
    const chips = within(screen.getByRole("list", { name: "Audience: departments" })).getAllByRole("listitem");
    expect(chips.map((chip) => chip.textContent)).toEqual(["Design", "Engineering", "Finance", "People", "and 2 more"]);
  });
});

describe("the feed", () => {
  it("puts the pinned post first, as the hero, then the rest", () => {
    const onToggleReaction = vi.fn();
    render(<AnnouncementFeed posts={[published, pinned, post("a5", { title: "Payroll runs early" })]} onToggleReaction={onToggleReaction} />);
    const hero = screen.getByTestId("pinned-hero");
    expect(within(hero).getByRole("article", { name: "Welcome to the new office" })).toBeTruthy();
    expect(within(hero).getByTestId("important-badge")).toBeTruthy();
    const rest = screen.getByRole("list", { name: "More announcements" });
    expect(within(rest).getAllByTestId("post-card").map((card) => card.dataset.postId)).toEqual(["a1", "a5"]);

    fireEvent.click(within(hero).getByRole("button", { name: "Like 3" }));
    expect(onToggleReaction).toHaveBeenCalledWith(pinned, "thumbs_up");
  });

  it("is one list when nothing is pinned", () => {
    render(<AnnouncementFeed posts={[published]} onToggleReaction={vi.fn()} />);
    expect(screen.queryByTestId("pinned-hero")).toBeNull();
    expect(screen.getByRole("list", { name: "Announcements" })).toBeTruthy();
  });

  it("says when nothing has been announced", () => {
    render(<AnnouncementFeed posts={[]} onToggleReaction={vi.fn()} />);
    expect(screen.getByText("Nothing has been announced yet.")).toBeTruthy();
  });

  it("fetches older posts on request", () => {
    const onMore = vi.fn();
    const { rerender } = render(<AnnouncementFeed posts={[published]} onToggleReaction={vi.fn()} hasMore onMore={onMore} />);
    fireEvent.click(screen.getByRole("button", { name: "Show older posts" }));
    expect(onMore).toHaveBeenCalled();
    rerender(<AnnouncementFeed posts={[published]} onToggleReaction={vi.fn()} hasMore loadingMore onMore={onMore} />);
    expect((screen.getByRole("button", { name: "Loading…" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("gives each post the managers' buttons", () => {
    render(<AnnouncementFeed posts={[published, pinned]} onToggleReaction={vi.fn()} actionsFor={(item) => <button type="button">Manage {item.id}</button>} />);
    expect(screen.getByRole("button", { name: "Manage a-pin" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Manage a1" })).toBeTruthy();
  });
});

describe("drafts, scheduled and archived posts", () => {
  it("are rows with the start of the text in plain words", () => {
    const scheduled = post("s1", { status: "scheduled", published_at: null, publish_at: "2026-12-11T04:30:00Z" });
    render(<PostRows posts={[scheduled]} empty="No scheduled posts." actionsFor={() => <button type="button">Edit</button>} />);
    const row = screen.getByTestId("post-row");
    expect(within(row).getByRole("heading", { name: "Office closed on Friday" })).toBeTruthy();
    expect(within(row).getByText(`Goes out ${formatPostTime("2026-12-11T04:30:00Z")}`)).toBeTruthy();
    expect(within(row).getByText("The Bengaluru office is closed on Friday for maintenance.")).toBeTruthy();
    expect(within(row).getByRole("button", { name: "Edit" })).toBeTruthy();
  });

  it("say when there are none", () => {
    render(<PostRows posts={[]} empty="No drafts." actionsFor={() => null} />);
    expect(screen.getByText("No drafts.")).toBeTruthy();
  });
});

function actionProps(item: PostView) {
  return { post: item, onEdit: vi.fn(), onArchive: vi.fn().mockResolvedValue(undefined), onDelete: vi.fn().mockResolvedValue(undefined) };
}

describe("a manager's buttons on a post", () => {
  it("edit and delete a draft", async () => {
    const draft = post("d1", { status: "draft", published_at: null });
    const props = actionProps(draft);
    render(<PostActions {...props} />);
    expect(screen.queryByRole("button", { name: /^Archive/ })).toBeNull();

    const edit = screen.getByRole("button", { name: "Edit “Office closed on Friday”" });
    fireEvent.click(edit);
    expect(props.onEdit).toHaveBeenCalledWith(draft, edit);

    fireEvent.click(screen.getByRole("button", { name: "Delete “Office closed on Friday”" }));
    const dialog = screen.getByRole("alertdialog", { name: "Delete the draft “Office closed on Friday”?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete draft" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(props.onDelete).toHaveBeenCalledWith(draft);
  });

  it("archive a published post after saying it also unpins", async () => {
    const props = actionProps(pinned);
    render(<PostActions {...props} />);
    expect(screen.queryByRole("button", { name: /^Delete/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Archive “Welcome to the new office”" }));
    const dialog = screen.getByRole("alertdialog", { name: "Archive “Welcome to the new office”?" });
    expect(within(dialog).getByText("It leaves the feed for everyone and is no longer pinned. It stays in the archived list.")).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Archive" }));
    await waitFor(() => expect(props.onArchive).toHaveBeenCalledWith(pinned));
  });

  it("keep the confirmation open with the reason when the API refuses", async () => {
    const props = actionProps(published);
    props.onArchive.mockRejectedValue(new ProblemError({ type: "urn:verve:problem:announcement-state", title: "Not allowed now", status: 409, detail: "It is archived already." }));
    render(<PostActions {...props} />);
    fireEvent.click(screen.getByRole("button", { name: "Archive “Office closed on Friday”" }));
    const dialog = screen.getByRole("alertdialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Archive" }));
    expect((await within(dialog).findByRole("alert")).textContent).toContain("It is archived already.");
  });

  it("are none on an archived post", () => {
    const { container } = render(<PostActions {...actionProps(post("x1", { status: "archived" }))} />);
    expect(container.querySelector("button")).toBeNull();
  });
});

describe("the views of the announcements page", () => {
  it("read ?view= and link to each view", () => {
    expect(announcementViewOf("drafts")).toBe("drafts");
    expect(announcementViewOf("anything")).toBe("feed");
    expect(announcementViewOf(null)).toBe("feed");
    expect(announcementViewHref("feed")).toBe("/app/announcements");
    expect(announcementViewHref("scheduled")).toBe("/app/announcements?view=scheduled");
  });

  it("mark the current view", () => {
    render(<AnnouncementViewsNav current="scheduled" />);
    const nav = screen.getByRole("navigation", { name: "Announcement views" });
    expect(within(nav).getAllByRole("link").map((link) => link.textContent)).toEqual(["Feed", "Drafts", "Scheduled", "Archived"]);
    expect(within(nav).getByRole("link", { name: "Scheduled" }).getAttribute("aria-current")).toBe("page");
    expect(within(nav).getByRole("link", { name: "Feed" }).getAttribute("aria-current")).toBeNull();
  });
});

describe("the Command Center's announcements tile", () => {
  it("shows the pinned post and the two latest others, on the company's days", () => {
    const posts = [
      pinned,
      post("n1", { title: "Payroll runs early", published_at: "2026-12-09T20:00:00Z", priority: "important" }),
      post("n2", { title: "New coffee machine" }),
      post("n3", { title: "Older news" }),
    ];
    render(<AnnouncementsTile result={{ ok: true, data: posts }} timeZone="Asia/Kolkata" />);
    const tile = screen.getByTestId("announcements-tile");
    expect(within(screen.getByTestId("announcements-tile-pinned")).getByText("Welcome to the new office")).toBeTruthy();
    const latest = within(tile).getByRole("list", { name: "Latest posts" });
    expect(within(latest).getAllByRole("listitem").map((item) => item.firstChild?.textContent)).toEqual(["Payroll runs early", "New coffee machine"]);
    expect(within(latest).getByText("10 Dec")).toBeTruthy();
    expect(within(latest).getByTestId("important-badge")).toBeTruthy();
    expect(within(tile).getByRole("link", { name: "All announcements" }).getAttribute("href")).toBe("/app/announcements");
  });

  it("says when nothing has been announced, or when the feed could not be read", () => {
    const { rerender } = render(<AnnouncementsTile result={{ ok: true, data: [] }} />);
    expect(screen.getByText("Nothing has been announced yet.")).toBeTruthy();
    rerender(<AnnouncementsTile result={{ ok: false, problem: { type: "urn:verve:problem:upstream-unavailable", title: "Unavailable", status: 503 } }} />);
    expect(screen.getByText("This could not be loaded just now.")).toBeTruthy();
  });
});
