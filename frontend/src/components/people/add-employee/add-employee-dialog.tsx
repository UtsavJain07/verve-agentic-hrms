"use client";

import { useEffect, useState, type RefObject } from "react";
import { useRouter } from "next/navigation";
import { useForm, useWatch, type Control } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CircleAlert, LoaderCircle, X } from "lucide-react";
import { Dialog } from "radix-ui";

import { Button } from "@/components/ui/button";
import { TileAvatar } from "@/components/verve/tile-avatar";
import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { newIdempotencyKey, unwrap } from "@/lib/api/request";
import type { Employee, EmployeeCreate } from "@/lib/api/types";
import { explainSaveFailure, type SaveAlert } from "@/lib/forms/save-failure";
import { useApiClock } from "@/lib/time/queries";

import { HireFields } from "./hire-fields";
import { emptyHireForm, hireFieldFor, hireFormSchema, toEmployeeCreate, type HireFormInput, type HireFormValues } from "./hire-schema";
import { HireSuccess } from "./hire-success";

/** The new person's tile, filling in as their name is typed. */
function HirePreview({ control }: { control: Control<HireFormInput, unknown, HireFormValues> }) {
  const [firstName, lastName] = useWatch({ control, name: ["first_name", "last_name"] });
  const name = `${firstName.trim()} ${lastName.trim()}`.trim();
  return <TileAvatar name={name === "" ? "?" : name} color="" size="lg" className="max-sm:hidden" />;
}

interface AddEmployeeDialogProps {
  /** Closes the dialog; the promise settles once the URL no longer asks for it. */
  onClose: () => Promise<unknown>;
  /** Where focus returns after closing: usually the button that opened the dialog. */
  returnFocus?: RefObject<HTMLElement | null>;
}

/**
 * "Add employee" for HR: a form for a new hire that creates their record, an
 * empty private record and, if wanted, a sign-in. It is mounted only while
 * open, so every opening starts clean with a fresh Idempotency-Key. Every
 * submission of one filled-in form carries that same key, so a retry after a
 * dropped connection (or a double click) never hires the same person twice.
 *
 * The first working day starts at the company's today by the API's clock,
 * never the browser's: the two can be days apart, or months on a stack frozen
 * at its anchor date.
 */
export default function AddEmployeeDialog({ onClose, returnFocus }: AddEmployeeDialogProps) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const today = useApiClock().data?.today ?? "";
  const [defaults] = useState(() => emptyHireForm(today));
  const [idempotencyKey, setIdempotencyKey] = useState(newIdempotencyKey);
  const [hired, setHired] = useState<Employee | null>(null);
  const [alert, setAlert] = useState<SaveAlert | null>(null);
  const [escapeHeld, setEscapeHeld] = useState(false);

  const form = useForm<HireFormInput, unknown, HireFormValues>({
    resolver: zodResolver(hireFormSchema),
    defaultValues: defaults,
  });
  const { isDirty } = form.formState;

  // The clock is usually read already. If it arrives after the dialog opened, the date fills in
  // then, unless someone has typed one meanwhile.
  useEffect(() => {
    if (today !== "" && form.getValues("join_date") === "") {
      form.resetField("join_date", { defaultValue: today });
    }
  }, [form, today]);

  const hire = useMutation({
    mutationFn: (body: EmployeeCreate) =>
      unwrap(api.POST("/people", { body, params: { header: { "Idempotency-Key": idempotencyKey } } })),
    onSuccess: (employee) => {
      // Every list, chart and count that includes people is now out of date.
      for (const queryKey of [queryKeys.people.all, queryKeys.org.all, queryKeys.departments, queryKeys.locations]) {
        void queryClient.invalidateQueries({ queryKey });
      }
      setHired(employee);
    },
    onError: (error) => {
      setAlert(
        explainSaveFailure(error, {
          fieldFor: hireFieldFor,
          showOnField: (field, message, first) => form.setError(field, { type: "server", message }, { shouldFocus: first }),
          // The only thing a hire can clash with is someone else's email.
          conflict: { field: "work_email", message: "Someone in Verve already uses this email." },
        }),
      );
    },
  });

  /** "Add another": a clean form with a new key, because it is a different person. */
  function startOver() {
    form.reset(emptyHireForm(today));
    setIdempotencyKey(newIdempotencyKey());
    setHired(null);
    setAlert(null);
    setEscapeHeld(false);
    hire.reset();
  }

  async function viewProfile(employee: Employee) {
    // Close first, so Back from the profile returns to the directory rather than to this dialog.
    await onClose();
    router.push(`/app/people/${employee.id}`);
  }

  return (
    <Dialog.Root
      open
      onOpenChange={(open) => {
        if (!open) {
          void onClose();
        }
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-bg/70 backdrop-blur-sm data-[state=open]:animate-[fade-in_var(--transition-duration-ui)_ease-out]" />
        <Dialog.Content
          // A half-filled form is not thrown away by a stray click outside or by Escape.
          onInteractOutside={(event) => event.preventDefault()}
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            returnFocus?.current?.focus();
          }}
          onEscapeKeyDown={(event) => {
            if (isDirty && hired === null) {
              event.preventDefault();
              setEscapeHeld(true);
            }
          }}
          className="enter-dialog fixed inset-x-0 top-[4dvh] z-50 mx-auto flex max-h-[92dvh] w-[min(46rem,calc(100vw-1rem))] flex-col overflow-hidden rounded-card border border-grout-strong bg-surface-2 shadow-glaze"
        >
          {hired ? (
            <HireSuccess employee={hired} onViewProfile={() => void viewProfile(hired)} onAddAnother={startOver} />
          ) : (
            <form
              noValidate
              onSubmit={form.handleSubmit((values) => {
                setAlert(null);
                hire.mutate(toEmployeeCreate(values));
              })}
              className="flex min-h-0 flex-1 flex-col"
            >
              <header className="flex items-start gap-4 border-b border-grout px-6 pt-6 pb-5">
                <HirePreview control={form.control} />
                <div className="flex min-w-0 flex-1 flex-col gap-1">
                  <p className="eyebrow">New hire</p>
                  <Dialog.Title className="text-2xl text-fg">Add employee</Dialog.Title>
                  <Dialog.Description className="text-md text-fg-muted">
                    They get the next employee code, a private record and, if you like, a sign-in.
                  </Dialog.Description>
                </div>
                <Dialog.Close asChild>
                  <Button variant="ghost" size="icon" aria-label="Close" className="-mt-1 -mr-2">
                    <X aria-hidden />
                  </Button>
                </Dialog.Close>
              </header>

              <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-6 py-6">
                <HireFields form={form} />
              </div>

              <footer className="flex flex-col gap-3 border-t border-grout bg-surface-2 px-6 py-4">
                {alert && (
                  <div role="alert" className="flex items-start gap-2.5 rounded-tile border border-vermilion/45 bg-vermilion/10 px-3 py-2.5">
                    <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-vermilion" />
                    <p className="text-md text-fg">
                      <span className="font-medium">{alert.title}.</span> {alert.detail}
                    </p>
                  </div>
                )}
                <div className="flex flex-wrap items-center justify-end gap-3">
                  <p role="status" className="mr-auto text-sm text-fg-muted">
                    {escapeHeld && isDirty ? "Your details are kept. Use Cancel to discard them." : ""}
                  </p>
                  <Dialog.Close asChild>
                    <Button type="button" variant="secondary">
                      Cancel
                    </Button>
                  </Dialog.Close>
                  <Button type="submit" disabled={hire.isPending}>
                    {hire.isPending && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
                    {hire.isPending ? "Adding…" : "Add employee"}
                  </Button>
                </div>
              </footer>
            </form>
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
