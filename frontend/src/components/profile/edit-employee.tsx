"use client";

import { useRef, useState } from "react";
import dynamic from "next/dynamic";
import { PenLine } from "lucide-react";

import { Button } from "@/components/ui/button";
import type { Employee } from "@/lib/api/types";

function loadDialog() {
  return import("./edit-employee-dialog");
}
const EditEmployeeDialog = dynamic(loadDialog, { ssr: false });

/** "Edit details" for HR: the button, and the form it opens (loaded when first wanted). */
export function EditEmployee({ employee }: { employee: Employee }) {
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  return (
    <>
      <Button ref={button} onPointerEnter={() => void loadDialog()} onFocus={() => void loadDialog()} onClick={() => setOpen(true)}>
        <PenLine aria-hidden />
        Edit details
      </Button>
      {open && <EditEmployeeDialog employee={employee} onClose={() => setOpen(false)} returnFocus={button} />}
    </>
  );
}
