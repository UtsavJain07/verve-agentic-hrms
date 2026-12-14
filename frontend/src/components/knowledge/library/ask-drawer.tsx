"use client";

import { useEffect, useEffectEvent, useState, type RefObject } from "react";
import { usePathname, useSearchParams } from "next/navigation";

import { AskPanel } from "@/components/knowledge/ask/ask-panel";
import { Drawer } from "@/components/ui/drawer";

interface AskDrawerProps {
  /** Asks about this one policy; left out, about every policy the person may read. */
  document?: { id: string; title: string };
  onClose: () => void;
  /** Where focus goes once it closes: the button that opened it, or the cited passage a source's link led to. */
  returnFocus?: RefObject<HTMLElement | null>;
}

/**
 * Questions about the policies, beside the library ("Ask policies") or
 * beside one policy ("Ask about this document"), answered with their
 * sources. It loads the first time it opens, and closes when a source's
 * link leads anywhere, the policy already open behind it included, so focus
 * is free to go to the cited passage.
 */
export default function AskDrawer({ document, onClose, returnFocus }: AskDrawerProps) {
  const location = `${usePathname()}?${useSearchParams().toString()}`;
  const [openedAt] = useState(location);
  const close = useEffectEvent(onClose);

  useEffect(() => {
    if (location !== openedAt) {
      close();
    }
  }, [location, openedAt]);

  return (
    <Drawer
      eyebrow={document?.title ?? "Policies"}
      title={document ? "Ask about this policy" : "Ask policies"}
      description={
        document
          ? "Answers come from this policy only, each sentence with its source."
          : "Answers come from the policies you may read, each sentence with its source."
      }
      onClose={onClose}
      returnFocus={returnFocus}
      holdsInput
      className="md:w-[min(40rem,100vw)]"
    >
      <AskPanel documentId={document?.id} compact />
    </Drawer>
  );
}
