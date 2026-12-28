import Link from "next/link";
import { ArrowLeft, ArrowRight } from "lucide-react";

import { Button } from "@/components/ui/button";
import type { EvalResult } from "@/lib/api/types";
import type { Settled } from "@/lib/api/request";
import { failureText, formatCount, humanize } from "@/lib/quality/format";
import { resultsHref, type ResultsQuery } from "@/lib/quality/links";
import { cn } from "@/lib/utils";

import { Section } from "./section";

/** How many failing items a page lists. */
export const RESULTS_PAGE_SIZE = 25;

/** The category filter as links: the whole run, or one category. */
function CategoryFilter({ runId, categories, current }: { runId: string; categories: readonly string[]; current: string | undefined }) {
  const choices = [{ key: undefined, label: "All categories" }, ...categories.map((category) => ({ key: category, label: humanize(category) }))];
  return (
    <nav aria-label="Filter by category">
      <ul className="flex flex-wrap gap-2">
        {choices.map((choice) => {
          const active = choice.key === current;
          return (
            <li key={choice.key ?? "all"}>
              <Link
                href={resultsHref(runId, { category: choice.key })}
                aria-current={active ? "page" : undefined}
                data-testid="category-filter"
                data-category={choice.key ?? ""}
                className={cn(
                  "inline-flex min-h-8 items-center rounded-chip border px-3 text-sm transition-colors duration-hover",
                  active ? "border-terracotta/50 bg-terracotta/12 text-fg" : "border-grout-strong text-fg-muted hover:text-fg",
                )}
              >
                {choice.label}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}

function ResultTable({ items }: { items: readonly EvalResult[] }) {
  return (
    <div role="group" aria-labelledby="failing-items-caption" tabIndex={0} className="max-w-full overflow-x-auto rounded-tile border border-grout-strong bg-surface-1">
      <table className="w-full border-collapse text-sm" data-testid="failing-items">
        <caption id="failing-items-caption" className="sr-only">
          Failing items with the grader&apos;s reason
        </caption>
        <thead className="bg-surface-2">
          <tr>
            {["Item", "Trial", "Category", "Outcome", "Reason"].map((name) => (
              <th key={name} scope="col" className="border-b border-grout-strong px-3 py-2 text-left font-medium whitespace-nowrap text-fg">
                {name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {items.map((item) => (
            <tr key={`${item.item_id}-${item.trial}`} className="border-b border-grout last:border-b-0" data-item={item.item_id}>
              <th scope="row" className="px-3 py-1.5 text-left font-mono text-xs font-normal whitespace-nowrap text-fg">
                {item.item_id}
              </th>
              <td className="px-3 py-1.5 text-fg tabular-nums">{item.trial + 1}</td>
              <td className="px-3 py-1.5 text-fg">{humanize(item.category)}</td>
              <td className="px-3 py-1.5 text-fg">{humanize(item.outcome)}</td>
              <td className="px-3 py-1.5 text-fg [overflow-wrap:anywhere]" data-failure={item.failure ?? ""}>
                {failureText(item.failure)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

interface FailingItemsProps {
  runId: string;
  /** Every failing result row of the run, as the run counts them. */
  failures: number;
  categories: readonly string[];
  query: ResultsQuery;
  results: Settled<{ items: EvalResult[]; next_cursor: string | null }>;
}

/**
 * The run's failing items with the grader's reason, a page at a time,
 * filtered by category through the address: plain links, no script.
 */
export function FailingItems({ runId, failures, categories, query, results }: FailingItemsProps) {
  return (
    <Section
      id="failing-items"
      title="Failing items"
      description={`${formatCount(failures)} failing ${failures === 1 ? "result" : "results"} in this run, each with the grader's reason. Items are named by id; their text stays in the dataset.`}
    >
      {categories.length > 1 && <CategoryFilter runId={runId} categories={categories} current={query.category} />}
      {!results.ok ? (
        <p className="text-md text-fg-muted">The failing items could not be read: {results.problem.title}.</p>
      ) : results.data.items.length === 0 ? (
        <p className="text-md text-fg-muted">{query.category ? "No failing items in this category." : "No failing items."}</p>
      ) : (
        <ResultTable items={results.data.items} />
      )}
      {results.ok && (results.data.next_cursor !== null || query.cursor !== undefined) && (
        <nav aria-label="Pages of failing items" className="flex flex-wrap items-center justify-between gap-3">
          {query.cursor !== undefined ? (
            <Button asChild variant="ghost" size="sm">
              <Link href={resultsHref(runId, { category: query.category })}>
                <ArrowLeft aria-hidden />
                Back to the first page
              </Link>
            </Button>
          ) : (
            <span />
          )}
          {results.data.next_cursor !== null && (
            <Button asChild variant="secondary" size="sm">
              <Link href={resultsHref(runId, { category: query.category, cursor: results.data.next_cursor })}>
                Next {RESULTS_PAGE_SIZE}
                <ArrowRight aria-hidden />
              </Link>
            </Button>
          )}
        </nav>
      )}
    </Section>
  );
}
