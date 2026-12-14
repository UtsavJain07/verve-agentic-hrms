/*
 * The knowledge pages' own view of policies, their versions, their text and
 * the passages search cuts them into. Components take these small shapes as
 * props; lib/knowledge/mappers.ts builds them from the API's answers, so the
 * components never depend on how the API happens to name a field.
 *
 * Every character offset here counts UTF-16 code units, as JavaScript
 * strings do: the mappers convert the API's offsets on the way in.
 */

export type DocumentCategory =
  | "leave"
  | "attendance"
  | "remote_work"
  | "travel_expense"
  | "conduct"
  | "benefits"
  | "payroll"
  | "it_security"
  | "on_call"
  | "management"
  | "compensation"
  | "office"
  | "onboarding"
  | "general";

/** A version's life: a draft is published (in force from its date), later superseded, or archived. */
export type VersionStatus = "draft" | "published" | "superseded" | "archived";

/** How far reading a version's file has got. */
export type IngestStatus = "queued" | "parsing" | "chunking" | "embedding" | "indexed" | "failed";

export type BlockKind = "heading" | "paragraph" | "list_item" | "table";

/** The roles an audience can name. */
export type AudienceRole = "employee" | "manager" | "hr" | "admin";

/** A department, an office or a person, by id and name. */
export interface NamedRef {
  id: string;
  name: string;
}

/** Who may read a policy. Every list empty means everyone; each list that is not narrows it. */
export interface AudienceView {
  roles: AudienceRole[];
  departments: NamedRef[];
  locations: NamedRef[];
}

/** A version as lists show it: its number, where it stands and how far it was read. */
export interface VersionSummaryView {
  id: string;
  number: number;
  title: string;
  status: VersionStatus;
  /** "YYYY-MM-DD". */
  effectiveFrom: string;
  /** The version in effect today, by the API's clock. */
  inForce: boolean;
  /** Published, with an effective date after today: readable, and searched from that date. */
  scheduled: boolean;
  ingestStatus: IngestStatus;
  /** Its passages, and how many of them search can already find by meaning. */
  chunkCount: number;
  embeddedCount: number;
}

/** A policy as the library shows it. */
export interface DocumentCardView {
  id: string;
  docKey: string;
  title: string;
  category: DocumentCategory;
  audience: AudienceView;
  /** The employee who answers for the policy, when one is named. */
  owner: NamedRef | null;
  /** Whether a version is published, so readers in its audience see it. */
  listed: boolean;
  archived: boolean;
  /** The version in effect today, the one that follows it, and a draft (only managers see drafts). */
  current: VersionSummaryView | null;
  scheduled: VersionSummaryView | null;
  draft: VersionSummaryView | null;
  /** For If-Match on archiving. */
  version: number;
}

/** One policy, as its page shows it: the card, and every version the viewer may see. */
export interface DocumentView extends DocumentCardView {
  versions: VersionSummaryView[];
}

/** What reading a version has counted so far; each count is null until its step has run. */
export interface IngestCountsView {
  blocks: number | null;
  chunks: number | null;
  embedded: number | null;
  /** The passages' tokens together, headers included. */
  tokens: number | null;
  parseMs: number | null;
  chunkMs: number | null;
  embedMs: number | null;
}

/** One version in full: its file, how far it was read, and who published it. */
export interface VersionView extends VersionSummaryView {
  documentId: string;
  filename: string;
  sizeBytes: number;
  /** A PDF's pages; null for the other kinds of file. */
  pages: number | null;
  /** Why it could not be read, when it failed. */
  ingestError: string | null;
  counts: IngestCountsView;
  changeNote: string | null;
  uploadedBy: NamedRef | null;
  publishedAt: string | null;
  /** For If-Match on publishing. */
  version: number;
}

/** A block of a version's text, from `start` up to (not including) `end`. */
export interface ContentBlockView {
  kind: BlockKind;
  /** A heading's level (1 is the top); 0 for every other block. */
  level: number;
  start: number;
  end: number;
  page: number | null;
}

/** The text a version was read into, as search sees it, and its blocks. */
export interface VersionContentView {
  text: string;
  blocks: ContentBlockView[];
}

/** A passage: the span of the text search finds and cites, with the header it is embedded under. */
export interface ChunkView {
  id: string;
  ordinal: number;
  sectionPath: string[];
  page: number | null;
  start: number;
  end: number;
  /** A table's header row repeated at the start of the passage, absent from the text: its length. */
  leadChars: number;
  header: string;
  /** Header and body together, as the embedding model counts them. */
  tokenCount: number;
  embedded: boolean;
}

/** A span of the text: from `start` up to, but not including, `end`. */
export interface TextRange {
  start: number;
  end: number;
}
