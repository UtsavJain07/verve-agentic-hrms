import type {
  Audience,
  ChunkView as ChunkSource,
  DocumentCard,
  DocumentVersion,
  IngestCounts,
  KnowledgeDocument,
  VersionContent,
  VersionSummary,
} from "@/lib/api/types";

import { codePointIndexer } from "./offsets";
import type {
  AudienceView,
  ChunkView,
  ContentBlockView,
  DocumentCardView,
  DocumentView,
  IngestCountsView,
  NamedRef,
  VersionContentView,
  VersionSummaryView,
  VersionView,
} from "./types";

/*
 * From the API's answers to the knowledge pages' view models, so the
 * components never depend on how the API happens to name a field. Character
 * offsets are moved here, once, from the API's count (code points) to
 * string indices.
 */

function toRef(source: { id: string; name: string }): NamedRef {
  return { id: source.id, name: source.name };
}

export function toAudienceView(source: Audience): AudienceView {
  return { roles: [...source.roles], departments: source.departments.map(toRef), locations: source.locations.map(toRef) };
}

export function toVersionSummaryView(source: VersionSummary): VersionSummaryView {
  return {
    id: source.id,
    number: source.number,
    title: source.title,
    status: source.status,
    effectiveFrom: source.effective_from,
    inForce: source.in_force,
    scheduled: source.scheduled,
    ingestStatus: source.ingest_status,
    chunkCount: source.chunk_count,
    embeddedCount: source.embedded_count,
  };
}

function summaryOrNull(source: VersionSummary | null): VersionSummaryView | null {
  return source === null ? null : toVersionSummaryView(source);
}

export function toDocumentCardView(source: DocumentCard): DocumentCardView {
  return {
    id: source.id,
    docKey: source.doc_key,
    title: source.title,
    category: source.category,
    audience: toAudienceView(source.audience),
    owner: source.owner && toRef(source.owner),
    listed: source.listed,
    archived: source.archived_at !== null,
    current: summaryOrNull(source.current),
    scheduled: summaryOrNull(source.scheduled),
    draft: summaryOrNull(source.draft),
    version: source.version,
  };
}

export function toDocumentView(source: KnowledgeDocument): DocumentView {
  return { ...toDocumentCardView(source), versions: source.versions.map(toVersionSummaryView) };
}

function count(value: number | null | undefined): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

export function toIngestCountsView(source: IngestCounts): IngestCountsView {
  return {
    blocks: count(source.blocks),
    chunks: count(source.chunks),
    embedded: count(source.embedded),
    tokens: count(source.tokens),
    parseMs: count(source.ms_parse),
    chunkMs: count(source.ms_chunk),
    embedMs: count(source.ms_embed),
  };
}

export function toVersionView(source: DocumentVersion): VersionView {
  return {
    id: source.id,
    number: source.number,
    title: source.title,
    status: source.status,
    effectiveFrom: source.effective_from,
    inForce: source.in_force,
    scheduled: source.scheduled,
    ingestStatus: source.ingest_status,
    chunkCount: source.chunk_count,
    embeddedCount: source.embedded_count,
    documentId: source.document_id,
    filename: source.filename,
    sizeBytes: source.size_bytes,
    pages: source.pages,
    ingestError: source.ingest_error,
    counts: toIngestCountsView(source.ingest_counts),
    changeNote: source.change_note,
    uploadedBy: source.uploaded_by && toRef(source.uploaded_by),
    publishedAt: source.published_at,
    version: source.version,
  };
}

/** The text and its blocks, their offsets turned into string indices. */
export function toContentView(source: VersionContent): VersionContentView {
  const indexOf = codePointIndexer(source.text);
  return {
    text: source.text,
    blocks: source.blocks.map((block): ContentBlockView => ({
      kind: block.kind,
      level: block.level,
      start: indexOf(block.start),
      end: indexOf(block.end),
      page: block.page,
    })),
  };
}

/**
 * A version's passages in reading order, their offsets turned into string
 * indices of the version's text (which the passages arrive without).
 */
export function toChunkViews(sources: readonly ChunkSource[], text: string): ChunkView[] {
  const indexOf = codePointIndexer(text);
  return sources
    .map((source) => ({
      id: source.id,
      ordinal: source.ordinal,
      sectionPath: [...source.section_path],
      page: source.page,
      start: indexOf(source.char_start),
      end: indexOf(source.char_end),
      leadChars: source.lead_chars,
      header: source.header,
      tokenCount: source.token_count,
      embedded: source.embedded,
    }))
    .sort((a, b) => a.ordinal - b.ordinal);
}
