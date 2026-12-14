import { Fragment } from "react";

import { CitationChip } from "@/components/knowledge/citations/citation-chip";
import type { AnswerDeltaEvent, CitationEvent } from "@/lib/knowledge/ask-events";
import { citationFor, sentenceParts } from "@/lib/knowledge/citations";

import styles from "./answer.module.css";

function Caret() {
  return <span aria-hidden data-testid="ask-caret" className={styles.caret} />;
}

/** One released sentence: its words, and a chip for each source it cites, where the sentence cites it. */
function Sentence({ sentence, sources, caret }: { sentence: AnswerDeltaEvent; sources: readonly CitationEvent[]; caret: boolean }) {
  const parts = sentenceParts(sentence.text, sentence.citations);
  return (
    <p data-testid="ask-sentence" data-index={sentence.index} className="enter-rise">
      {parts.map((part, index) =>
        part.kind === "text" ? (
          <Fragment key={index}>{part.text}</Fragment>
        ) : (
          <span key={index} className="whitespace-nowrap">
            {part.numbers.map((n) => {
              const source = sources.find((candidate) => candidate.n === n);
              return <CitationChip key={n} n={n} source={source} citation={citationFor(sentence.citations, n)} snippet={source?.snippet} />;
            })}
          </span>
        ),
      )}
      {caret && <Caret />}
    </p>
  );
}

interface AnswerTextProps {
  sentences: readonly AnswerDeltaEvent[];
  sources: readonly CitationEvent[];
  streaming: boolean;
}

/**
 * The answer's sentences as they are released, each rising into place, with
 * the lapis caret after the newest one while more may come. Before the first
 * sentence a line says what is happening.
 */
export function AnswerText({ sentences, sources, streaming }: AnswerTextProps) {
  if (sentences.length === 0) {
    if (!streaming) {
      return null;
    }
    return (
      <p className="text-md text-fg-muted">
        {sources.length > 0 ? `Writing the answer from ${sources.length === 1 ? "1 passage" : `${sources.length} passages`}…` : "Searching the policies you can read…"}
        <Caret />
      </p>
    );
  }
  return (
    <div data-testid="ask-answer-text" className="flex flex-col gap-2 text-base text-fg">
      {sentences.map((sentence, index) => (
        <Sentence key={sentence.index} sentence={sentence} sources={sources} caret={streaming && index === sentences.length - 1} />
      ))}
    </div>
  );
}
