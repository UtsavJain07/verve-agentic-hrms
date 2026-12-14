"use client";

import { useEffect, useRef, useState } from "react";
import dynamic from "next/dynamic";
import { useQuery } from "@tanstack/react-query";
import { MessageCircleQuestionMark, Upload } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { useViewer } from "@/components/session/viewer-provider";
import { Button } from "@/components/ui/button";
import type { DocumentsParams } from "@/lib/api/query-keys";
import { isReading } from "@/lib/knowledge/labels";
import { documentsOptions } from "@/lib/knowledge/queries";
import type { DocumentCardView } from "@/lib/knowledge/types";
import { can } from "@/lib/session/viewer";
import { useApiClock } from "@/lib/time/queries";

import { DocumentTile } from "./document-tile";
import { LibraryEmpty } from "./library-empty";
import { LibraryFilters, isFiltered, startingFilters, type LibraryFilterValues } from "./library-filters";
import { LibrarySkeleton } from "./library-skeleton";

/* The drawers load the first time they open. */
const UploadDrawer = dynamic(() => import("../upload/upload-drawer"), { ssr: false });
const AskDrawer = dynamic(() => import("./ask-drawer"), { ssr: false });

/** How long typing in the title box rests before the library is asked again. */
const TYPING_PAUSE_MS = 250;
/** While a draft in the list is still being read, the list is asked again this often, so its badge moves on. */
const READING_REFRESH_MS = 2000;

type OpenDrawer = "upload" | "ask" | null;

function anyReading(documents: readonly DocumentCardView[] | undefined): boolean {
  return (documents ?? []).some((document) => document.draft !== null && isReading(document.draft.ingestStatus));
}

function paramsOf(filters: LibraryFilterValues, q: string): DocumentsParams {
  return {
    category: filters.category === "" ? undefined : filters.category,
    q: q === "" ? undefined : q,
    include: filters.include === "" ? undefined : filters.include,
  };
}

/**
 * The policy library: every policy the viewer may read as a tile, filtered
 * by category and title; "Ask policies" beside it, and for the people who
 * manage policies "Upload policy" and the drafts waiting to be published.
 */
export function Library() {
  const viewer = useViewer();
  const manages = can(viewer, "knowledge.manage");
  const [filters, setFilters] = useState<LibraryFilterValues>(() => startingFilters(manages));
  const [q, setQ] = useState("");
  const documents = useQuery({
    ...documentsOptions(paramsOf(filters, q)),
    refetchInterval: (query) => (anyReading(query.state.data) ? READING_REFRESH_MS : false),
  });
  const clock = useApiClock();
  const [open, setOpen] = useState<OpenDrawer>(null);
  // Where focus returns when a drawer closes: whatever opened it.
  const opener = useRef<HTMLElement | null>(null);

  useEffect(() => {
    const words = filters.q.trim();
    const timer = window.setTimeout(() => setQ(words), TYPING_PAUSE_MS);
    return () => window.clearTimeout(timer);
  }, [filters.q]);

  function openDrawer(drawer: OpenDrawer) {
    opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    setOpen(drawer);
  }

  const filtered = isFiltered(filters);
  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <LibraryFilters value={filters} onChange={setFilters} manages={manages} />
        <div className="flex flex-wrap gap-3">
          <Button type="button" variant="secondary" aria-haspopup="dialog" onClick={() => openDrawer("ask")} data-testid="ask-policies">
            <MessageCircleQuestionMark aria-hidden />
            Ask policies
          </Button>
          {manages && (
            <Button type="button" aria-haspopup="dialog" onClick={() => openDrawer("upload")} data-testid="upload-policy">
              <Upload aria-hidden />
              Upload policy
            </Button>
          )}
        </div>
      </div>

      {documents.isPending || clock.isPending ? (
        <LibrarySkeleton withFilters={false} />
      ) : documents.isError ? (
        <InlineProblem error={documents.error} onRetry={() => void documents.refetch()} />
      ) : clock.isError ? (
        <InlineProblem error={clock.error} onRetry={() => void clock.refetch()} />
      ) : documents.data.length === 0 ? (
        <LibraryEmpty filtered={filtered} onUpload={manages ? () => openDrawer("upload") : undefined} />
      ) : (
        <ul
          aria-label="Policies"
          aria-busy={documents.isPlaceholderData}
          className={
            documents.isPlaceholderData
              ? "grid gap-4 opacity-60 transition-opacity duration-ui sm:grid-cols-2 xl:grid-cols-3"
              : "grid gap-4 sm:grid-cols-2 xl:grid-cols-3"
          }
          data-testid="library"
        >
          {documents.data.map((document) => (
            <li key={document.id}>
              <DocumentTile document={document} today={clock.data.today} />
            </li>
          ))}
        </ul>
      )}

      {open === "upload" && clock.data && (
        <UploadDrawer target={{ kind: "document" }} today={clock.data.today} onClose={() => setOpen(null)} returnFocus={opener} />
      )}
      {open === "ask" && <AskDrawer onClose={() => setOpen(null)} returnFocus={opener} />}
    </div>
  );
}
