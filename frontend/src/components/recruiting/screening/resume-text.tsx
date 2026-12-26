import { Fragment } from "react";

import { resumeNodes, type QuoteSpan, type ResumeNode } from "@/lib/recruiting/screening";

import styles from "./scorecard.module.css";

interface ResumeTextProps {
  text: string;
  /** The verified quotes' spans, as string indices, with their anchor ids. */
  quotes: readonly QuoteSpan[];
  /** Spans set aside as instructions aimed at an AI, as string indices. */
  quarantined: readonly (readonly [number, number])[];
}

/**
 * The screened resume with each verified quote highlighted as a focusable
 * anchor its link jumps to, and text flagged as instructions shaded with a
 * label. The resume is untrusted text: it only ever becomes React text
 * nodes, never markup.
 */
export function ResumeText({ text, quotes, quarantined }: ResumeTextProps) {
  return (
    <div className="font-mono text-sm leading-relaxed whitespace-pre-wrap break-words text-fg" data-testid="screened-text">
      <Nodes nodes={resumeNodes(text, quotes, quarantined)} />
    </div>
  );
}

function Nodes({ nodes }: { nodes: readonly ResumeNode[] }) {
  return nodes.map((node) => {
    if (node.kind === "mark") {
      return (
        <mark key={node.key} id={node.anchorId ?? undefined} tabIndex={node.anchorId === null ? undefined : -1} data-quote={node.quoteId} className={styles.quote}>
          <Nodes nodes={node.children} />
        </mark>
      );
    }
    if (!node.quarantined) {
      return <Fragment key={node.key}>{node.text}</Fragment>;
    }
    return (
      <span key={node.key} className={styles.quarantined} data-quarantined>
        {node.quarantineStart && <span className={styles.quarantineLabel}>Flagged as instructions, never evidence</span>}
        {node.text}
      </span>
    );
  });
}
