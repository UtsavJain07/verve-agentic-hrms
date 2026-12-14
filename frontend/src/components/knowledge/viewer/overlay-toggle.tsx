import { Layers, LoaderCircle } from "lucide-react";

import { Button } from "@/components/ui/button";
import { passagesText } from "@/lib/knowledge/labels";

interface OverlayToggleProps {
  on: boolean;
  onToggle: () => void;
  /** The version's passages, once loaded: their number, and how many search can already find by meaning. */
  passages: { total: number; embedded: number } | null;
  loading: boolean;
}

/**
 * "See it the way search sees it": shows each passage search cuts the
 * policy into over the text, and a short key to what the marks mean.
 */
export function OverlayToggle({ on, onToggle, passages, loading }: OverlayToggleProps) {
  return (
    <div className="flex flex-col gap-2">
      <Button type="button" variant="secondary" aria-pressed={on} onClick={onToggle} className="w-fit" data-testid="overlay-toggle">
        {on && loading ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <Layers aria-hidden />}
        See it the way search sees it
      </Button>
      {on && passages !== null && (
        <p className="max-w-3xl text-sm text-fg-muted" data-testid="overlay-key">
          {passagesText(passages.total)}, each tinted in its own colour and numbered where it starts. Hatched: a sentence two passages share,
          so neither loses its context. Point at a passage, or tab to its number, to see the header search reads with it.
          {passages.embedded < passages.total && ` ${passages.total - passages.embedded} still have no vector: keyword search finds them until the embeddings finish.`}
        </p>
      )}
    </div>
  );
}
