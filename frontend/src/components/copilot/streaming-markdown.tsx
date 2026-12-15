"use client";

import { useMemo } from "react";

import type { AnswerSentence, RunCitation } from "@/lib/copilot/events";
import { answerMarkdown, withMarks } from "@/lib/copilot/markdown";
import { renderMarkdown } from "@/lib/markdown/render";

import { CitationHover } from "./citation-hover";
import styles from "./copilot.module.css";

interface StreamingMarkdownProps {
  /** The released sentences, in order. */
  sentences: readonly AnswerSentence[];
  /** The numbered sources the sentences cite. */
  sources: readonly RunCitation[];
  /** More sentences may come: the caret follows the newest one. */
  streaming: boolean;
}

/**
 * Vera's answer as it arrives: each released sentence appended to the text,
 * rendered as Verve's Markdown (lists, emphasis, links), with every "[n]"
 * turned into a chip whose hovercard shows the source. Screen readers hear
 * the sentences from the turn's announcer, not from here, so this text is
 * not live itself.
 */
export function StreamingMarkdown({ sentences, sources, streaming }: StreamingMarkdownProps) {
  const content = useMemo(() => {
    const source = answerMarkdown(sentences, streaming);
    return withMarks(renderMarkdown(source), {
      citation: (numbers, key) => (
        <span key={key} className="whitespace-nowrap">
          {numbers.map((n) => (
            <CitationHover key={n} n={n} source={sources.find((candidate) => candidate.n === n)} />
          ))}
        </span>
      ),
      caret: (key) => <span key={key} aria-hidden data-testid="vera-caret" className={styles.caret} />,
    });
  }, [sentences, sources, streaming]);

  if (sentences.length === 0) {
    return null;
  }
  return (
    <div data-testid="vera-answer" className="space-y-3 text-base break-words text-fg">
      {content}
    </div>
  );
}
