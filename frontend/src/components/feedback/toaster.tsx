"use client";

import { Toaster } from "sonner";

import { useTheme } from "@/components/theme/theme-provider";

/** Sonner's toaster in Verve's colours; toasts slide in at the bottom right. */
export default function VerveToaster() {
  const { resolvedTheme } = useTheme();
  return (
    <Toaster
      theme={resolvedTheme ?? "dark"}
      position="bottom-right"
      // Above the bottom navigation on phones.
      mobileOffset={{ bottom: 88 }}
      closeButton
      className="print:hidden"
      toastOptions={{
        classNames: {
          toast: "!rounded-tile !border-grout-strong !bg-surface-2 !text-fg !shadow-glaze !font-sans",
          description: "!text-fg-muted",
          actionButton: "!bg-terracotta !text-on-accent !rounded-[6px]",
        },
      }}
    />
  );
}
