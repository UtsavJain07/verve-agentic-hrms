import { Upload } from "lucide-react";

import { Button } from "@/components/ui/button";
import { MosaicIllustration } from "@/components/verve/mosaic-illustration";

interface LibraryEmptyProps {
  /** Whether the list is narrowed by filters (then the filters are the reason it is empty). */
  filtered: boolean;
  /** Offers the first upload, for the people who manage policies. */
  onUpload?: () => void;
}

/**
 * The library with nothing in it: a filter that matches no policy, no policy
 * shared with the viewer yet, or, for the people who manage policies, none
 * uploaded yet.
 */
export function LibraryEmpty({ filtered, onUpload }: LibraryEmptyProps) {
  if (filtered) {
    return (
      <p className="rounded-card border border-dashed border-grout-strong px-5 py-6 text-md text-fg-muted" data-testid="library-empty">
        No policies match these filters.
      </p>
    );
  }
  return (
    <div className="flex flex-col items-center gap-4 rounded-card border border-dashed border-grout-strong px-5 py-10 text-center" data-testid="library-empty">
      <MosaicIllustration variant="missing" />
      <h2 className="text-xl text-fg">{onUpload ? "Upload the first policy" : "No policies are shared with you yet"}</h2>
      <p className="max-w-md text-md text-fg-muted">
        {onUpload
          ? "Policies you upload are read into passages, so everyone they are meant for can read them here and ask about them."
          : "When HR shares a policy with you, it appears here, and you can ask about it."}
      </p>
      {onUpload && (
        <Button type="button" aria-haspopup="dialog" onClick={onUpload}>
          <Upload aria-hidden />
          Upload a policy
        </Button>
      )}
    </div>
  );
}
