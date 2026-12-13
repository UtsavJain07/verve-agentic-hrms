import { FileText, Lock } from "lucide-react";

import { Markdown } from "@/lib/markdown/render";

interface LetterPreviewProps {
  /** The letter as the API wrote it from the template: Markdown, with every value it merged in escaped. */
  letter: string;
  /** Whether the letter has gone out: a sent letter never changes. */
  sent: boolean;
}

/**
 * The offer letter as the candidate reads it. It is shown with Verve's
 * Markdown subset, never as HTML, and the API escaped every value it merged
 * in, so a name such as "[x](javascript:…)" or "<b>" reads as the text it is.
 * A draft's letter is the last one saved; edits show once they are saved.
 */
export function LetterPreview({ letter, sent }: LetterPreviewProps) {
  const Icon = sent ? Lock : FileText;
  return (
    <article aria-label="Offer letter" className="flex flex-col rounded-tile border border-grout bg-surface-1 shadow-glaze" data-testid="letter-preview">
      <p className="flex items-center gap-2 border-b border-grout px-4 py-2.5 text-sm text-fg-muted">
        <Icon aria-hidden className="size-3.5 shrink-0" />
        {sent ? "The letter as sent. A sent letter never changes." : "The letter as last saved. Save your changes to see them here."}
      </p>
      <Markdown source={letter} className="px-5 py-4 sm:px-6" />
    </article>
  );
}
