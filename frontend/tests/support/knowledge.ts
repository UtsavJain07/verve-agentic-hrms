import type {
  ChunkView as ChunkSource,
  ContentBlock,
  DocumentCard,
  DocumentVersion,
  KnowledgeDocument,
  Permission,
  Role,
  VersionContent,
  VersionSummary,
} from "@/lib/api/types";
import type { IngestSnapshot } from "@/lib/knowledge/pipeline";
import type { BlockKind, IngestCountsView, IngestStatus } from "@/lib/knowledge/types";
import type { Viewer } from "@/lib/session/viewer";

import { viewerAs } from "./talent";

/*
 * Fixtures for the knowledge tests, shaped like the API's answers. The
 * policies are made up for the tests, and so is everyone in them.
 */

export const DOCUMENT_ID = "0b7c4e2a-5f1d-4c3b-9a8e-1d2c3b4a5f60";
export const VERSION_ID = "6a1f0c9e-2b3d-4e5f-8a7b-9c0d1e2f3a41";
export const DRAFT_ID = "6a1f0c9e-2b3d-4e5f-8a7b-9c0d1e2f3a42";

/** A UUID-shaped id for the n-th passage, as links to passages need. */
export function chunkId(ordinal: number): string {
  return `c0ffee00-0000-4000-8000-${String(ordinal).padStart(12, "0")}`;
}

export function versionSummarySource(overrides: Partial<VersionSummary> = {}): VersionSummary {
  return {
    id: VERSION_ID,
    number: 1,
    title: "Desk booking policy",
    status: "published",
    effective_from: "2026-04-01",
    in_force: true,
    scheduled: false,
    ingest_status: "indexed",
    chunk_count: 4,
    embedded_count: 4,
    created_at: "2026-03-20T05:00:00Z",
    published_at: "2026-03-20T05:30:00Z",
    ...overrides,
  };
}

/** A draft that is still being read. */
export function draftSummarySource(overrides: Partial<VersionSummary> = {}): VersionSummary {
  return versionSummarySource({
    id: DRAFT_ID,
    number: 2,
    status: "draft",
    effective_from: "2026-11-01",
    in_force: false,
    ingest_status: "embedding",
    chunk_count: 4,
    embedded_count: 1,
    published_at: null,
    ...overrides,
  });
}

export function documentCardSource(overrides: Partial<DocumentCard> = {}): DocumentCard {
  return {
    id: DOCUMENT_ID,
    doc_key: "desk-booking-policy",
    title: "Desk booking policy",
    category: "office",
    audience: { roles: [], departments: [], locations: [] },
    owner: { id: "emp-meera-iyer", name: "Meera Iyer" },
    listed: true,
    archived_at: null,
    current: versionSummarySource(),
    scheduled: null,
    draft: null,
    updated_at: "2026-03-20T05:30:00Z",
    version: 3,
    ...overrides,
  };
}

export function documentSource(overrides: Partial<KnowledgeDocument> = {}): KnowledgeDocument {
  return {
    ...documentCardSource(),
    created_at: "2026-03-20T05:00:00Z",
    created_by: { id: "user-hr", name: "Meera Iyer" },
    versions: [versionSummarySource()],
    ...overrides,
  };
}

export function versionSource(overrides: Partial<DocumentVersion> = {}): DocumentVersion {
  return {
    ...versionSummarySource(),
    document_id: DOCUMENT_ID,
    filename: "desk-booking-policy.md",
    content_type: "text/markdown",
    size_bytes: 1834,
    pages: null,
    ingest_error: null,
    ingest_counts: { blocks: 9, chunks: 4, embedded: 4, tokens: 1240, ms_parse: 42, ms_chunk: 18, ms_embed: 940 },
    ingest_started_at: "2026-03-20T05:00:01Z",
    ingest_finished_at: "2026-03-20T05:00:03Z",
    embedding_model: "bge-small-en-v1.5",
    change_note: null,
    uploaded_by: { id: "user-hr", name: "Meera Iyer" },
    published_by: { id: "user-hr", name: "Meera Iyer" },
    updated_at: "2026-03-20T05:30:00Z",
    version: 2,
    ...overrides,
  };
}

export interface BlockSpec {
  kind: BlockKind;
  level?: number;
  text: string;
  page?: number;
}

/** A version's text and blocks from the blocks' own text, joined by blank lines, with every offset worked out. */
export function contentSource(specs: readonly BlockSpec[]): VersionContent {
  let text = "";
  const blocks: ContentBlock[] = [];
  for (const spec of specs) {
    if (text !== "") {
      text += "\n\n";
    }
    const start = [...text].length;
    text += spec.text;
    blocks.push({ kind: spec.kind, level: spec.kind === "heading" ? (spec.level ?? 1) : 0, start, end: [...text].length, page: spec.page ?? null });
  }
  return { text, blocks };
}

export const DESK_TABLE = ["| Zone | Floor | Desks |", "| --- | --- | --- |", "| Quiet | 3 | 40 |", "| Team | 4 | 120 |", "| Visitors | 1 | 12 |"].join("\n");

/** A short policy with a heading of each level it uses, a paragraph, a list and a table. */
export const DESK_POLICY: readonly BlockSpec[] = [
  { kind: "heading", level: 1, text: "# Desk booking policy", page: 1 },
  { kind: "paragraph", text: "This policy explains how to book a desk at any office. It applies to everyone who works from an office.", page: 1 },
  { kind: "heading", level: 2, text: "## Booking a desk", page: 1 },
  { kind: "list_item", level: 0, text: "- Book a desk up to 14 days ahead.", page: 1 },
  { kind: "list_item", level: 0, text: "- Cancel a booking you no longer need by 10:00 on the day.", page: 1 },
  { kind: "heading", level: 2, text: "## Desk zones", page: 2 },
  { kind: "table", text: DESK_TABLE, page: 2 },
  { kind: "paragraph", text: "Questions go to the workplace team at workplace@example.com.", page: 2 },
];

/** A passage from the first character of `from` to the last of `to`, as the API reports one. */
export function chunkSource(text: string, ordinal: number, from: string, to: string, overrides: Partial<ChunkSource> = {}): ChunkSource {
  const start = text.indexOf(from);
  const end = text.indexOf(to, start) + to.length;
  if (start < 0 || end < start + to.length) {
    throw new Error(`The passage "${from}" … "${to}" is not in the text.`);
  }
  return {
    id: chunkId(ordinal),
    ordinal,
    section_path: [],
    page: 1,
    char_start: start,
    char_end: end,
    lead_chars: 0,
    header: `Desk booking policy (v1, effective 1 April 2026)`,
    token_count: 120,
    embedded: true,
    ...overrides,
  };
}

/** The desk policy's passages: the second repeats the first one's last sentence, the last repeats the table's header row. */
export function deskChunks(text: string): ChunkSource[] {
  return [
    chunkSource(text, 0, "# Desk booking policy", "works from an office.", { section_path: ["Desk booking policy"] }),
    chunkSource(text, 1, "It applies to everyone", "10:00 on the day.", { section_path: ["Desk booking policy", "Booking a desk"] }),
    chunkSource(text, 2, "## Desk zones", "| Team | 4 | 120 |", { section_path: ["Desk booking policy", "Desk zones"], page: 2 }),
    chunkSource(text, 3, "| Visitors |", "workplace@example.com.", {
      section_path: ["Desk booking policy", "Desk zones"],
      page: 2,
      lead_chars: "| Zone | Floor | Desks |".length + 1,
    }),
  ];
}

const NO_COUNTS: IngestCountsView = { blocks: null, chunks: null, embedded: null, tokens: null, parseMs: null, chunkMs: null, embedMs: null };

/** A moment of a reading: each status brings the counts its stages have made by then. */
export function snapshot(status: IngestStatus, overrides: Partial<IngestSnapshot> = {}): IngestSnapshot {
  const parsed = status !== "queued" && status !== "parsing";
  const chunked = parsed && status !== "chunking";
  const embedded = status === "indexed";
  return {
    status,
    counts: {
      ...NO_COUNTS,
      ...(parsed ? { blocks: 41, parseMs: 380 } : {}),
      ...(chunked ? { chunks: 14, tokens: 5068, chunkMs: 120 } : {}),
      ...(embedded ? { embedded: 14, embedMs: 2400 } : {}),
    },
    pages: parsed ? 3 : null,
    chunkCount: chunked ? 14 : 0,
    embeddedCount: embedded ? 14 : status === "embedding" ? 5 : 0,
    error: null,
    ...overrides,
  };
}

const KNOWLEDGE_PERMISSIONS: Partial<Record<Role, Permission[]>> = { hr: ["knowledge.manage"], admin: ["knowledge.manage"] };

/** A viewer as the talent tests make one, with the knowledge pages' permission for HR and admins. */
export function knowledgeViewer(role: Role, name: string | null): Viewer {
  const viewer = viewerAs(role, name);
  return { ...viewer, permissions: [...viewer.permissions, ...(KNOWLEDGE_PERMISSIONS[role] ?? [])] };
}
