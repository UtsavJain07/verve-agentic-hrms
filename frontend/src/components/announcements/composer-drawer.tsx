"use client";

import { useId, useRef, useState, type RefObject } from "react";
import { Controller, useForm, useWatch } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { CalendarClock, Eye, FilePen, LoaderCircle, PenLine, Send } from "lucide-react";

import { FailureAlert } from "@/components/performance/failure-alert";
import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { FieldMessages } from "@/components/ui/field-message";
import { SegmentedChoice, type Choice } from "@/components/ui/segmented-choice";
import { TextAreaField } from "@/components/ui/text-area-field";
import { TextField } from "@/components/ui/text-field";
import {
  BODY_MAX,
  MIN_SCHEDULE_LEAD_MS,
  TITLE_MAX,
  audienceLocked,
  composerFieldFor,
  composerFor,
  composerPlan,
  composerSchema,
  emptyComposer,
  isoToLocalInput,
  type ComposerInput,
  type ComposerValues,
  type PostFields,
  type PublishChoice,
  type PublishFields,
} from "@/lib/announcements/composer";
import { readerTimeZone } from "@/lib/announcements/format";
import type { AudienceKind, PostView, Priority } from "@/lib/announcements/types";
import { explainSaveFailure, isStale, type SaveAlert } from "@/lib/forms/save-failure";
import { Markdown } from "@/lib/markdown/render";
import { isProblemOf } from "@/lib/problem-messages";

/** The requests a save takes, supplied by the page; each answers with the post as the API now has it. */
export interface ComposerRequests {
  create: (fields: PostFields) => Promise<PostView>;
  update: (post: PostView, patch: Partial<PostFields> & { pinned?: boolean }) => Promise<PostView>;
  publish: (post: PostView, fields: PublishFields) => Promise<PostView>;
}

export interface ComposerDrawerProps {
  /** The post to edit (kept current by the page), or null to write a new one. */
  post: PostView | null;
  departments: readonly { id: string; name: string }[];
  locations: readonly { id: string; name: string }[];
  requests: ComposerRequests;
  /** The API's clock in milliseconds, for "at least a minute from now". */
  now?: () => number;
  /** Everything is saved: the page refreshes its lists, closes the drawer and says so. */
  onSaved: (post: PostView, created: boolean) => void;
  /** The post changed underneath the form: the page reloads it (what was typed stays). */
  onStale?: () => void;
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement | null>;
}

const PRIORITIES: readonly Choice<Priority>[] = [
  { value: "normal", label: "Normal" },
  { value: "important", label: "Important" },
];

const AUDIENCES: readonly Choice<AudienceKind>[] = [
  { value: "everyone", label: "Everyone" },
  { value: "departments", label: "Departments" },
  { value: "locations", label: "Offices" },
];

/** What saving can do with the post, by where it stands now. */
function whenChoices(post: PostView | null): readonly Choice<PublishChoice>[] {
  if (post?.status === "scheduled") {
    return [
      { value: "now", label: "Publish now", icon: Send },
      { value: "schedule", label: "Keep scheduled", icon: CalendarClock },
    ];
  }
  return [
    { value: "now", label: "Publish now", icon: Send },
    { value: "schedule", label: "Schedule", icon: CalendarClock },
    { value: "draft", label: "Save as draft", icon: FilePen },
  ];
}

function submitLabel(post: PostView | null, when: PublishChoice): string {
  if (post?.status === "published") {
    return "Save changes";
  }
  if (when === "draft") {
    return "Save draft";
  }
  if (when === "schedule") {
    return post?.status === "scheduled" ? "Save changes" : "Schedule";
  }
  return "Publish";
}

/** A list of checkboxes for choosing departments or offices. */
function IdChecklist({
  legend,
  options,
  value,
  onChange,
  error,
  disabled,
}: {
  legend: string;
  options: readonly { id: string; name: string }[];
  value: readonly string[];
  onChange: (ids: string[]) => void;
  error?: string;
  disabled: boolean;
}) {
  const id = useId();
  return (
    <fieldset disabled={disabled} aria-describedby={error ? `${id}-error` : undefined} className="flex flex-col gap-2">
      <legend className="mb-1 text-sm text-fg-muted">{legend}</legend>
      <ul className="grid gap-1.5 sm:grid-cols-2">
        {[...options]
          .sort((a, b) => a.name.localeCompare(b.name))
          .map((option) => (
            <li key={option.id}>
              <label className="flex cursor-pointer items-center gap-2.5 rounded-tile border border-grout bg-surface-1 px-3 py-2 text-md text-fg has-checked:border-terracotta/50 has-disabled:cursor-default has-disabled:opacity-60">
                <input
                  type="checkbox"
                  className="size-4 shrink-0 accent-terracotta"
                  checked={value.includes(option.id)}
                  onChange={(event) => onChange(event.target.checked ? [...value, option.id] : value.filter((chosen) => chosen !== option.id))}
                />
                {option.name}
              </label>
            </li>
          ))}
      </ul>
      <FieldMessages id={id} error={error} />
    </fieldset>
  );
}

/**
 * Writing or editing a post: title, the text with a preview, priority,
 * audience, pinning, and whether it goes out now, at a set time or stays a
 * draft. Saving may take several requests (a post is always created as a
 * draft, then published with its pin); if one fails, trying again sends
 * only what is still missing. Loaded when first opened.
 */
export default function ComposerDrawer({
  post,
  departments,
  locations,
  requests,
  now = Date.now,
  onSaved,
  onStale,
  onClose,
  returnFocus,
}: ComposerDrawerProps) {
  const pinId = useId();
  const [defaults] = useState<ComposerInput>(() => (post ? composerFor(post) : emptyComposer()));
  const [schema] = useState(() => composerSchema(now));
  const form = useForm<ComposerInput, unknown, ComposerValues>({ resolver: zodResolver(schema), defaultValues: defaults });
  const { errors } = form.formState;
  const [body, audience, when, pinned] = useWatch({ control: form.control, name: ["body", "audience", "when", "pinned"] });
  const [tab, setTab] = useState<"write" | "preview">("write");
  const [alert, setAlert] = useState<SaveAlert | null>(null);
  const [saving, setSaving] = useState(false);
  // The post as the API has it; each save sends only the difference from it.
  const saved = useRef<PostView | null>(post);
  const locked = audienceLocked(post);
  const published = post?.status === "published";

  async function save(values: ComposerValues) {
    setAlert(null);
    setSaving(true);
    let failedStep: string | null = null;
    try {
      let current = saved.current;
      const steps = composerPlan(current, values);
      for (const step of steps) {
        failedStep = step.kind;
        if (step.kind === "create") {
          current = await requests.create(step.fields);
        } else if (current === null) {
          break;
        } else if (step.kind === "update") {
          current = await requests.update(current, step.patch);
        } else {
          current = await requests.publish(current, step.fields);
        }
        saved.current = current;
      }
      if (current === null || steps.length === 0) {
        onClose();
        return;
      }
      onSaved(current, post === null);
    } catch (error) {
      if (isProblemOf(error, "publish-in-past")) {
        form.setError("publish_at", { type: "server", message: "Choose a time at least a minute from now." }, { shouldFocus: true });
      } else if (isProblemOf(error, "audience-invalid")) {
        const field = values.audience === "locations" ? "location_ids" : "department_ids";
        form.setError(field, { type: "server", message: "One of these no longer exists. Reload the page and choose again." });
      } else {
        const explained = explainSaveFailure(error, {
          fieldFor: (apiField) => composerFieldFor(apiField, values.audience),
          showOnField: (field, message, first) => form.setError(field, { type: "server", message }, { shouldFocus: first }),
        });
        const partly = saved.current !== null && post === null;
        if (partly && failedStep === "publish") {
          setAlert({ title: "Saved as a draft, but not sent out", detail: explained?.detail ?? "Try again to publish it." });
        } else {
          setAlert(explained);
        }
      }
      if (isStale(error)) {
        onStale?.();
      }
    } finally {
      setSaving(false);
    }
  }

  const earliest = isoToLocalInput(new Date(now() + MIN_SCHEDULE_LEAD_MS).toISOString());
  return (
    <Drawer
      eyebrow="Announcements"
      title={post ? "Edit post" : "New post"}
      description={
        published ? "The title, the text and the pin can still change; priority and audience are fixed now." : "Write it, check the preview, choose who sees it and when."
      }
      onClose={onClose}
      returnFocus={returnFocus}
      onSubmit={(event) =>
        void form.handleSubmit(save, (invalid) => {
          // A problem with the text is shown where the text is written.
          if (invalid.body) {
            setTab("write");
          }
        })(event)
      }
      holdsInput
      className="md:w-[min(42rem,100vw)]"
      footer={
        <>
          {alert && <FailureAlert title={alert.title} detail={alert.detail} />}
          <div className="flex justify-end gap-3">
            <Button type="button" variant="secondary" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={saving} data-testid="save-post">
              {saving ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <Send aria-hidden />}
              {saving ? "Saving…" : submitLabel(post, when)}
            </Button>
          </div>
        </>
      }
    >
      <div className="flex flex-col gap-6">
        <TextField label="Title" autoComplete="off" maxLength={TITLE_MAX} error={errors.title?.message} {...form.register("title")} />

        <div className="flex flex-col gap-3">
          <SegmentedChoice
            legend="Text view"
            hideLegend
            className="w-full sm:w-64"
            choices={[
              { value: "write", label: "Write", icon: PenLine },
              { value: "preview", label: "Preview", icon: Eye },
            ]}
            value={tab}
            onChange={setTab}
          />
          {tab === "write" ? (
            <TextAreaField
              label="Text"
              rows={10}
              maxLength={BODY_MAX}
              hint="Supports **bold**, *italic*, `code`, lists, > quotes, ### headings and https: links."
              error={errors.body?.message}
              {...form.register("body")}
            />
          ) : (
            <div className="flex flex-col gap-1.5">
              <p className="text-sm text-fg-muted">Preview</p>
              <div className="min-h-40 rounded-tile border border-grout-strong bg-surface-1 px-4 py-3" data-testid="post-preview">
                {body.trim() === "" ? <p className="text-md text-fg-muted">Nothing to preview yet.</p> : <Markdown source={body} />}
              </div>
              {errors.body?.message && <FieldMessages id="composer-body-preview" error={errors.body.message} />}
            </div>
          )}
        </div>

        <Controller
          control={form.control}
          name="priority"
          render={({ field }) => (
            <SegmentedChoice
              legend="Priority"
              choices={PRIORITIES}
              value={field.value}
              onChange={field.onChange}
              disabled={locked}
              className="w-full sm:w-80"
            />
          )}
        />
        <p className="-mt-4 text-xs text-fg-muted">Important posts also notify everyone in the audience when they go out.</p>

        <div className="flex flex-col gap-3">
          <Controller
            control={form.control}
            name="audience"
            render={({ field }) => <SegmentedChoice legend="Who sees it" choices={AUDIENCES} value={field.value} onChange={field.onChange} disabled={locked} />}
          />
          {audience === "departments" && (
            <Controller
              control={form.control}
              name="department_ids"
              render={({ field, fieldState }) => (
                <IdChecklist legend="Departments" options={departments} value={field.value} onChange={field.onChange} error={fieldState.error?.message} disabled={locked} />
              )}
            />
          )}
          {audience === "locations" && (
            <Controller
              control={form.control}
              name="location_ids"
              render={({ field, fieldState }) => (
                <IdChecklist legend="Offices" options={locations} value={field.value} onChange={field.onChange} error={fieldState.error?.message} disabled={locked} />
              )}
            />
          )}
        </div>

        {!published && (
          <div className="flex flex-col gap-3">
            <Controller
              control={form.control}
              name="when"
              render={({ field }) => <SegmentedChoice legend="When it goes out" choices={whenChoices(post)} value={field.value} onChange={field.onChange} />}
            />
            {when === "schedule" && (
              <TextField
                label="Date and time"
                type="datetime-local"
                min={earliest}
                hint={`In your time zone (${readerTimeZone()}).`}
                error={errors.publish_at?.message}
                {...form.register("publish_at")}
              />
            )}
          </div>
        )}

        <label className="flex cursor-pointer items-start gap-3 rounded-tile border border-grout bg-surface-1 p-3 has-checked:border-terracotta/50 has-disabled:cursor-default has-disabled:opacity-60">
          <Controller
            control={form.control}
            name="pinned"
            render={({ field }) => (
              <input
                ref={field.ref}
                type="checkbox"
                aria-labelledby={`${pinId}-label`}
                aria-describedby={`${pinId}-hint`}
                className="mt-1 size-4 shrink-0 accent-terracotta"
                // A draft cannot be pinned; the choice is kept for when it goes out.
                disabled={when === "draft" && !published}
                checked={field.value}
                onChange={(event) => field.onChange(event.target.checked)}
                onBlur={field.onBlur}
              />
            )}
          />
          <span className="flex flex-col gap-0.5">
            <span id={`${pinId}-label`} className="text-md text-fg">
              Pin to the top of the feed
            </span>
            <span id={`${pinId}-hint`} className="text-sm text-fg-muted">
              {when === "draft" && !published
                ? "Only a post that is out, or scheduled, can be pinned."
                : pinned && !post?.pinned
                  ? "It replaces the post pinned now."
                  : "One post is pinned at a time."}
            </span>
          </span>
        </label>
      </div>
    </Drawer>
  );
}
