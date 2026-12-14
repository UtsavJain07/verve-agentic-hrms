import { keepPreviousData, queryOptions } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys, type DocumentsParams } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";
import type { DocumentCategory, DocumentsPage } from "@/lib/api/types";

import { toContentView, toDocumentCardView, toDocumentView, toVersionView } from "./mappers";
import { isFinished } from "./pipeline";
import type { DocumentCardView } from "./types";

/*
 * What the knowledge pages read. Keys come only from queryKeys.knowledge, so
 * the live events (a version read further, a policy ready) refresh exactly
 * what shows them.
 */

/** Policies per request: the API's most. A company's policies fit in a page or two. */
const DOCUMENTS_PAGE_SIZE = 100;
/** A ceiling on the pages read for one list, so a runaway cursor never loops. */
const DOCUMENTS_MAX_PAGES = 20;
/** How often a version still being read is asked for again, besides the live updates. */
export const READING_POLL_MS = 1000;

/** The library, every page of it, in the API's order. */
export function documentsOptions(params: DocumentsParams) {
  return queryOptions({
    queryKey: queryKeys.knowledge.documents(params),
    queryFn: async ({ signal }): Promise<DocumentCardView[]> => {
      const documents: DocumentCardView[] = [];
      let cursor: string | null = null;
      for (let page = 0; page < DOCUMENTS_MAX_PAGES; page += 1) {
        const answer: DocumentsPage = await unwrap(
          api.GET("/knowledge/documents", {
            params: {
              query: {
                category: params.category === undefined ? undefined : (params.category as DocumentCategory),
                q: params.q,
                include: params.include === undefined ? undefined : [params.include],
                cursor: cursor ?? undefined,
                limit: DOCUMENTS_PAGE_SIZE,
              },
            },
            signal,
          }),
        );
        documents.push(...answer.items.map(toDocumentCardView));
        cursor = answer.next_cursor;
        if (cursor === null) {
          break;
        }
      }
      return documents;
    },
    // A new filter keeps showing the previous policies (dimmed) until its own arrive.
    placeholderData: keepPreviousData,
  });
}

/** One policy, with every version the viewer may see. */
export function documentOptions(id: string) {
  return queryOptions({
    queryKey: queryKeys.knowledge.document(id),
    queryFn: async ({ signal }) => toDocumentView(await unwrap(api.GET("/knowledge/documents/{document_id}", { params: { path: { document_id: id } }, signal }))),
  });
}

/**
 * One version in full. While its file is still being read it is asked for
 * again every second, so a closed live connection never stalls the
 * pipeline; once read, only events refresh it.
 */
export function versionOptions(id: string) {
  return queryOptions({
    queryKey: queryKeys.knowledge.version(id),
    queryFn: async ({ signal }) => toVersionView(await unwrap(api.GET("/knowledge/versions/{version_id}", { params: { path: { version_id: id } }, signal }))),
    refetchInterval: (query) => (query.state.data === undefined || !isFinished(query.state.data.ingestStatus) ? READING_POLL_MS : false),
  });
}

/** A version's text and its blocks, as the viewer lays them out. A version's text never changes once read. */
export function versionContentOptions(id: string) {
  return queryOptions({
    queryKey: queryKeys.knowledge.versionContent(id),
    queryFn: async ({ signal }) =>
      toContentView(await unwrap(api.GET("/knowledge/versions/{version_id}/content", { params: { path: { version_id: id } }, signal }))),
    staleTime: Infinity,
  });
}

/**
 * A version's passages as the API sends them. Their offsets count the API's
 * characters; `toChunkViews` turns them into indices of the version's text.
 */
export function versionChunksOptions(id: string) {
  return queryOptions({
    queryKey: queryKeys.knowledge.versionChunks(id),
    queryFn: async ({ signal }) => unwrap(api.GET("/knowledge/versions/{version_id}/chunks", { params: { path: { version_id: id } }, signal })),
  });
}

/** Where the browser downloads a version's original file, through the web app's proxy. */
export function versionFileHref(id: string): string {
  return `/api/proxy/knowledge/versions/${encodeURIComponent(id)}/file`;
}
