"use client";

import { useRef, useState } from "react";
import dynamic from "next/dynamic";
import { PenLine } from "lucide-react";

import { Button } from "@/components/ui/button";
import type { EmployeePrivate } from "@/lib/api/types";

function loadDialog() {
  return import("./edit-private-dialog");
}
const EditPrivateDialog = dynamic(loadDialog, { ssr: false });

/** "Edit" on your own contact details: the button, and the form it opens (loaded when first wanted). */
export function EditPrivate({ record }: { record: EmployeePrivate }) {
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  return (
    <>
      <Button
        ref={button}
        variant="secondary"
        size="sm"
        aria-label="Edit your contact details"
        onPointerEnter={() => void loadDialog()}
        onFocus={() => void loadDialog()}
        onClick={() => setOpen(true)}
      >
        <PenLine aria-hidden />
        Edit
      </Button>
      {open && <EditPrivateDialog record={record} onClose={() => setOpen(false)} returnFocus={button} />}
    </>
  );
}
