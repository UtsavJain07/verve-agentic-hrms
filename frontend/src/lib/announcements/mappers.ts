import { allReactions } from "./reactions";
import type { AnnouncementStatus, AudienceKind, AudienceView, PostView, Priority } from "./types";

/*
 * From the API's answers to the pages' view of posts. The "source" below
 * lists exactly the fields the pages read, named as the API names them.
 */

export interface AnnouncementSource {
  id: string;
  title: string;
  body_md: string;
  priority: Priority;
  pinned: boolean;
  audience: AudienceKind;
  audience_ids: string[];
  /** The departments' or locations' names, in the same order as their ids. */
  audience_names: string[];
  status: AnnouncementStatus;
  publish_at?: string | null;
  published_at?: string | null;
  /** Null when whoever wrote it has no employee record. */
  author?: { name: string; tile_color?: string | null } | null;
  /** Counts per kind; `mine` marks the viewer's own. */
  reactions?: { kind: string; count: number; mine: boolean }[];
  version: number;
}

export function toAudienceView(kind: AudienceKind, ids: readonly string[], names: readonly string[]): AudienceView {
  if (kind === "everyone") {
    return { kind, ids: [], labels: [] };
  }
  const known = names.filter((name) => name.trim() !== "");
  const unknown = Math.max(0, ids.length - known.length);
  const noun = kind === "departments" ? "department" : "location";
  // A name the API could not give (say, a department closed since) still shows as a count.
  const labels = [...known].sort((a, b) => a.localeCompare(b));
  return { kind, ids: [...ids], labels: unknown > 0 ? [...labels, `${unknown} more ${noun}${unknown === 1 ? "" : "s"}`] : labels };
}

export function toPostView(source: AnnouncementSource): PostView {
  return {
    id: source.id,
    title: source.title,
    body: source.body_md,
    priority: source.priority,
    pinned: source.pinned,
    status: source.status,
    audience: toAudienceView(source.audience, source.audience_ids, source.audience_names),
    author: source.author ? { name: source.author.name, tileColor: source.author.tile_color ?? "" } : null,
    publishAt: source.publish_at ?? null,
    publishedAt: source.published_at ?? null,
    reactions: allReactions(source.reactions ?? []),
    version: source.version,
  };
}

/** The feed as the page lays it out: the pinned post as the hero, then the rest in the API's order (newest first). */
export function splitPinned(posts: readonly PostView[]): { pinned: PostView | null; rest: PostView[] } {
  const pinned = posts.find((post) => post.pinned && post.status === "published") ?? null;
  return { pinned, rest: posts.filter((post) => post !== pinned) };
}

/** The Command Center's pick: the pinned post, and the latest two others that are out. */
export function tilePosts(posts: readonly PostView[], latest = 2): { pinned: PostView | null; latest: PostView[] } {
  const { pinned, rest } = splitPinned(posts);
  return { pinned, latest: rest.filter((post) => post.status === "published").slice(0, latest) };
}
