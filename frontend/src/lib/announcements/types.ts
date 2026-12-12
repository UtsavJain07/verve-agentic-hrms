/*
 * The announcements pages' own view of posts. Components take these small
 * shapes as props; lib/announcements/mappers.ts builds them from the API's
 * answers.
 */

export type AnnouncementStatus = "draft" | "scheduled" | "published" | "archived";
export type Priority = "normal" | "important";
export type AudienceKind = "everyone" | "departments" | "locations";
export type ReactionKind = "thumbs_up" | "heart" | "party" | "clap" | "bulb";

export interface ReactionView {
  kind: ReactionKind;
  count: number;
  /** Whether the viewer reacted this way. */
  mine: boolean;
}

export interface AudienceView {
  kind: AudienceKind;
  ids: string[];
  /** The departments' or locations' names, for the chips; empty for everyone. */
  labels: string[];
}

export interface AuthorView {
  name: string;
  tileColor: string;
}

export interface PostView {
  id: string;
  title: string;
  /** The post in Markdown. */
  body: string;
  priority: Priority;
  pinned: boolean;
  status: AnnouncementStatus;
  audience: AudienceView;
  author: AuthorView | null;
  /** ISO timestamps. */
  publishAt: string | null;
  publishedAt: string | null;
  /** Every kind, in the bar's order, with its count and whether the viewer chose it. */
  reactions: ReactionView[];
  version: number;
}
