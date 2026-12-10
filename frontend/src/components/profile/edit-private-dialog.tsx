"use client";

import { useState, type RefObject } from "react";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { toast } from "sonner";

import { FormDialog } from "@/components/ui/form-dialog";
import { FormSection } from "@/components/ui/form-section";
import { TextField } from "@/components/ui/text-field";
import { api } from "@/lib/api/client";
import { ifMatch, unwrap } from "@/lib/api/request";
import type { EmployeePrivate } from "@/lib/api/types";
import { explainSaveFailure, isStale, type SaveAlert } from "@/lib/forms/save-failure";

import { editPrivateSchema, formForPrivate, privateChanges, privateFieldFor, type PrivateInput, type PrivateValues } from "./edit-private-schema";

interface EditPrivateDialogProps {
  record: EmployeePrivate;
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement | null>;
}

/**
 * People keep their own phone, address and emergency contact up to date.
 * Only the parts that changed are sent, with the version the form was filled
 * from, so an older form never overwrites a newer save.
 */
export default function EditPrivateDialog({ record, onClose, returnFocus }: EditPrivateDialogProps) {
  const router = useRouter();
  const [alert, setAlert] = useState<SaveAlert | null>(null);
  const [saving, setSaving] = useState(false);
  const form = useForm<PrivateInput, unknown, PrivateValues>({ resolver: zodResolver(editPrivateSchema), defaultValues: formForPrivate(record) });
  const { register } = form;
  const { errors } = form.formState;

  async function save(values: PrivateValues) {
    const change = privateChanges(record, values);
    if (Object.keys(change).length === 0) {
      onClose();
      return;
    }
    setAlert(null);
    setSaving(true);
    try {
      await unwrap(api.PATCH("/me/private", { params: { header: { "If-Match": ifMatch(record.version) } }, body: change }));
      toast.success("Saved your contact details");
      onClose();
      router.refresh();
    } catch (error) {
      setAlert(
        explainSaveFailure(error, {
          fieldFor: privateFieldFor,
          showOnField: (field, message, first) => form.setError(field, { type: "server", message }, { shouldFocus: first }),
        }),
      );
      if (isStale(error)) {
        router.refresh();
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <FormDialog
      eyebrow="Your private record"
      title="Edit your contact details"
      description="Only you, your managers, HR and admins can see these. Empty a whole section to remove it."
      submitLabel="Save changes"
      pendingLabel="Saving…"
      pending={saving}
      alert={alert}
      onSubmit={form.handleSubmit(save)}
      onClose={onClose}
      returnFocus={returnFocus}
    >
      <div className="flex flex-col gap-7">
        <FormSection legend="Phone">
          <TextField
            label="Phone number"
            type="tel"
            optional
            autoComplete="tel"
            hint="Digits, spaces, brackets and dashes; start with + for a country code."
            error={errors.phone?.message}
            {...register("phone")}
          />
        </FormSection>
        <FormSection legend="Address">
          <TextField
            className="sm:col-span-2"
            label="Address line 1"
            autoComplete="address-line1"
            error={errors.address?.line1?.message}
            {...register("address.line1")}
          />
          <TextField
            className="sm:col-span-2"
            label="Address line 2"
            optional
            autoComplete="address-line2"
            error={errors.address?.line2?.message}
            {...register("address.line2")}
          />
          <TextField label="City" autoComplete="address-level2" error={errors.address?.city?.message} {...register("address.city")} />
          <TextField label="State" autoComplete="address-level1" error={errors.address?.state?.message} {...register("address.state")} />
          <TextField
            label="PIN or postal code"
            autoComplete="postal-code"
            error={errors.address?.postal_code?.message}
            {...register("address.postal_code")}
          />
          <TextField label="Country" autoComplete="country-name" error={errors.address?.country?.message} {...register("address.country")} />
        </FormSection>
        <FormSection legend="Emergency contact">
          <TextField label="Their name" autoComplete="off" error={errors.emergency?.name?.message} {...register("emergency.name")} />
          <TextField
            label="Relationship"
            autoComplete="off"
            hint="For example spouse, parent or friend."
            error={errors.emergency?.relationship?.message}
            {...register("emergency.relationship")}
          />
          <TextField
            label="Their phone number"
            type="tel"
            autoComplete="off"
            error={errors.emergency?.phone?.message}
            {...register("emergency.phone")}
          />
        </FormSection>
      </div>
    </FormDialog>
  );
}
