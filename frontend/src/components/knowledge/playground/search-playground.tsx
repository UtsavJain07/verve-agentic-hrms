"use client";

import { useId, useState, type FormEvent } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Button } from "@/components/ui/button";
import { passageTags, SEARCH_MAX, SEARCH_MIN, searchOptions, STAGES, verdictOf, type SearchExplain } from "@/lib/knowledge/search";

import { FinalPassages } from "./final-passages";
import { ResultsSkeleton } from "./playground-skeleton";
import { SearchSummary } from "./search-summary";
import { StageColumn } from "./stage-column";

/** What a finished search says to screen readers, once. */
function summaryOf(explain: SearchExplain): string {
  const picked = explain.selected.length === 1 ? "1 passage" : `${explain.selected.length} passages`;
  return `Search finished. ${verdictOf(explain.abstention)}, with ${picked} picked.`;
}

function Results({ explain }: { explain: SearchExplain }) {
  const tags = passageTags(explain);
  const picked = new Set(explain.selected.map((hit) => hit.chunk_id));
  const columnsId = useId();
  return (
    <div className="flex flex-col gap-10">
      <SearchSummary explain={explain} />
      <FinalPassages explain={explain} tags={tags} />
      <section aria-labelledby={columnsId} className="flex flex-col gap-4">
        <header className="flex flex-col gap-0.5">
          <h2 id={columnsId} className="text-xl text-fg">
            Stage by stage
          </h2>
          <p className="text-sm text-fg-muted">Each passage keeps its letter in every column; the ones an answer would cite are tinted.</p>
        </header>
        <div className="grid gap-grout md:grid-cols-2 xl:grid-cols-4">
          {STAGES.map((stage) => (
            <StageColumn key={stage.id} explain={explain} stage={stage} tags={tags} picked={picked} />
          ))}
        </div>
      </section>
    </div>
  );
}

/**
 * A question searched the way an answer would search it, under the
 * viewer's own access, with every stage's list side by side. Nothing is
 * written and no model is asked to answer.
 */
export function SearchPlayground() {
  const [draft, setDraft] = useState("");
  const [question, setQuestion] = useState("");
  const boxId = useId();
  const hintId = useId();
  const search = useQuery({ ...searchOptions(question), placeholderData: keepPreviousData });
  const ready = draft.trim().length >= SEARCH_MIN;

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const next = draft.trim();
    if (next.length < SEARCH_MIN) {
      return;
    }
    if (next === question) {
      void search.refetch();
      return;
    }
    setQuestion(next);
  }

  return (
    <div className="flex flex-col gap-8">
      <form role="search" data-testid="playground-form" onSubmit={handleSubmit} className="flex flex-col gap-1.5">
        <label htmlFor={boxId} className="text-sm text-fg-muted">
          Question to search for
        </label>
        <div className="flex flex-wrap gap-2">
          <input
            id={boxId}
            type="search"
            value={draft}
            maxLength={SEARCH_MAX}
            onChange={(event) => setDraft(event.target.value)}
            aria-describedby={hintId}
            placeholder="Can I carry forward unused sick leave?"
            className="h-10 min-w-0 flex-1 rounded-tile border border-grout-strong bg-surface-1 px-3 text-md text-fg placeholder:text-fg-muted"
          />
          <Button type="submit" disabled={!ready || search.isFetching}>
            <Search aria-hidden />
            Search
          </Button>
        </div>
        <p id={hintId} className="text-xs text-fg-muted">
          Searched under your own access, like an answer would be. No answer is written.
        </p>
      </form>

      <p role="status" className="sr-only" data-testid="playground-announcement">
        {search.isSuccess && !search.isFetching ? summaryOf(search.data) : ""}
      </p>

      {question !== "" && (
        <div data-testid="playground-results" aria-busy={search.isFetching} className="flex flex-col gap-6">
          {search.isError ? (
            <InlineProblem error={search.error} onRetry={() => void search.refetch()} />
          ) : search.data ? (
            <Results explain={search.data} />
          ) : (
            <ResultsSkeleton />
          )}
        </div>
      )}
    </div>
  );
}
