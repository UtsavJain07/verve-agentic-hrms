"use client";

import { useId, useRef, useState, type FormEvent, type RefObject } from "react";

import { FieldMessages } from "@/components/ui/field-message";
import { FormDialog } from "@/components/ui/form-dialog";
import { SegmentedChoice } from "@/components/ui/segmented-choice";
import { TextField } from "@/components/ui/text-field";
import { newIdempotencyKey } from "@/lib/api/request";
import type { AccessTokenCreate, AccessTokenScope, CreatedAccessToken, McpScopeInfo } from "@/lib/api/types";
import { explainSaveFailure, type SaveAlert } from "@/lib/forms/save-failure";
import { describeFailure, isProblemOf } from "@/lib/problem-messages";
import {
  DEFAULT_EXPIRY,
  EXPIRY_CHOICES,
  NAME_MAX,
  UNAVAILABLE_REASON,
  createBody,
  expiryOf,
  nameProblem,
  scopesProblem,
  toolCountText,
  withScope,
  type ExpiryDays,
} from "@/lib/settings/scopes";
import { cn } from "@/lib/utils";

type Field = "name" | "scopes";

/** The form's field for each body field the API may complain about. */
const API_FIELDS: Readonly<Record<string, Field>> = { name: "name", scopes: "scopes" };

/* Refusals shown above the buttons; a clash with another token's name goes on the name field instead. */
const ALERT_SLUGS = ["token-limit", "scope-not-available"] as const;

/** The server's messages without the one for `field`, once that field is edited. */
function without(errors: Partial<Record<Field, string>>, field: Field): Partial<Record<Field, string>> {
  const rest = { ...errors };
  delete rest[field];
  return rest;
}

export interface CreateTokenDialogProps {
  /** The scopes from GET /me/mcp, in their order, each saying whether the viewer's role may give it. */
  scopes: McpScopeInfo[];
  /** Sends the request with its Idempotency-Key; throws the API's problem when refused. */
  onCreate: (body: AccessTokenCreate, idempotencyKey: string) => Promise<CreatedAccessToken>;
  /** The token exists: the parent closes the form and opens the reveal. */
  onCreated: (created: CreatedAccessToken) => void;
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement | null>;
}

/**
 * A new token: a name, what it may do and how long it works. Each scope says
 * how many tools it opens, and lists them on request; one the viewer's role
 * cannot give is shown disabled, with the reason. Ticking "Make HR changes"
 * ticks "Read HR data" too. Sending the same form again reuses its
 * Idempotency-Key, so a retry after a lost answer never makes a second token.
 */
export default function CreateTokenDialog({ scopes, onCreate, onCreated, onClose, returnFocus }: CreateTokenDialogProps) {
  const [name, setName] = useState("");
  const [selected, setSelected] = useState<ReadonlySet<AccessTokenScope>>(new Set());
  const [expiry, setExpiry] = useState<ExpiryDays>(DEFAULT_EXPIRY);
  const [checked, setChecked] = useState(false);
  const [sending, setSending] = useState(false);
  const [alert, setAlert] = useState<SaveAlert | null>(null);
  const [serverErrors, setServerErrors] = useState<Partial<Record<Field, string>>>({});
  const keys = useRef(new Map<string, string>());
  const nameField = useRef<HTMLInputElement>(null);
  const firstScope = useRef<HTMLInputElement>(null);
  const scopesId = useId();

  const problems = { name: nameProblem(name), scopes: scopesProblem(selected) };
  const order = scopes.map((info) => info.scope);

  function keyFor(body: AccessTokenCreate): string {
    const typed = JSON.stringify(body);
    let key = keys.current.get(typed);
    if (key === undefined) {
      key = newIdempotencyKey();
      keys.current.set(typed, key);
    }
    return key;
  }

  function showFailure(error: unknown) {
    if (isProblemOf(error, "token-name-taken")) {
      const { title, detail } = describeFailure(error);
      setServerErrors({ name: `${title}. ${detail}` });
      nameField.current?.focus();
      return;
    }
    if (ALERT_SLUGS.some((slug) => isProblemOf(error, slug))) {
      setAlert(describeFailure(error));
      return;
    }
    setAlert(
      explainSaveFailure<Field>(error, {
        fieldFor: (apiField) => API_FIELDS[apiField] ?? null,
        showOnField: (field, message, first) => {
          setServerErrors((all) => ({ ...all, [field]: message }));
          if (first) {
            (field === "name" ? nameField : firstScope).current?.focus();
          }
        },
      }),
    );
  }

  async function send(body: AccessTokenCreate) {
    setAlert(null);
    setServerErrors({});
    setSending(true);
    try {
      onCreated(await onCreate(body, keyFor(body)));
    } catch (error) {
      showFailure(error);
    } finally {
      setSending(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setChecked(true);
    if (problems.name) {
      nameField.current?.focus();
      return;
    }
    if (problems.scopes) {
      firstScope.current?.focus();
      return;
    }
    if (!sending) {
      void send(createBody(name, selected, expiry, order));
    }
  }

  function toggle(scope: AccessTokenScope, ticked: boolean) {
    setSelected((current) => withScope(current, scope, ticked));
    setServerErrors((all) => without(all, "scopes"));
  }

  const nameError = (checked ? problems.name : null) ?? serverErrors.name;
  const scopesError = (checked ? problems.scopes : null) ?? serverErrors.scopes;
  const firstAvailable = scopes.find((info) => info.available)?.scope;

  return (
    <FormDialog
      eyebrow="AI connections"
      title="Create a token"
      description="For one editor or tool. It acts as you, within what you tick here, until it expires or you revoke it."
      submitLabel="Create token"
      pendingLabel="Creating…"
      pending={sending}
      alert={alert}
      onSubmit={submit}
      onClose={onClose}
      returnFocus={returnFocus}
    >
      <div className="flex flex-col gap-6">
        <TextField
          ref={nameField}
          label="Name"
          hint="Where you will use it, such as VS Code or Laptop."
          autoComplete="off"
          autoFocus
          maxLength={NAME_MAX}
          value={name}
          onChange={(event) => {
            setName(event.target.value);
            setServerErrors((all) => without(all, "name"));
          }}
          error={nameError ?? undefined}
          data-testid="token-name"
        />

        <fieldset className="flex min-w-0 flex-col gap-2" aria-describedby={scopesError ? `${scopesId}-error` : undefined}>
          <legend className="mb-1.5 text-sm text-fg-muted">What it may do</legend>
          <ul className="flex flex-col gap-2">
            {scopes.map((info, index) => (
              <ScopeOption
                key={info.scope}
                id={`${scopesId}-${index}`}
                info={info}
                ticked={selected.has(info.scope)}
                onToggle={(ticked) => toggle(info.scope, ticked)}
                inputRef={info.scope === firstAvailable ? firstScope : undefined}
              />
            ))}
          </ul>
          <FieldMessages id={scopesId} error={scopesError ?? undefined} />
        </fieldset>

        <SegmentedChoice legend="Expires after" choices={EXPIRY_CHOICES} value={`${expiry}`} onChange={(value) => setExpiry(expiryOf(value))} />
      </div>
    </FormDialog>
  );
}

interface ScopeOptionProps {
  id: string;
  info: McpScopeInfo;
  ticked: boolean;
  onToggle: (ticked: boolean) => void;
  inputRef?: RefObject<HTMLInputElement | null>;
}

/** One scope: its checkbox and label, what it lets a client do, and its tools behind a disclosure. */
function ScopeOption({ id, info, ticked, onToggle, inputRef }: ScopeOptionProps) {
  const about = info.available ? info.description : `${info.description} ${UNAVAILABLE_REASON}`;
  return (
    <li className={cn("flex flex-col gap-1.5 rounded-tile border border-grout bg-surface-1 px-3 py-2.5", !info.available && "border-dashed")} data-scope={info.scope}>
      <div className="flex items-start gap-3">
        <input
          ref={inputRef}
          id={id}
          type="checkbox"
          className="mt-0.5 size-5 shrink-0 accent-terracotta disabled:cursor-not-allowed"
          checked={ticked}
          disabled={!info.available}
          onChange={(event) => onToggle(event.target.checked)}
          aria-describedby={`${id}-about`}
        />
        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
          <label htmlFor={id} className={cn("text-md", info.available ? "cursor-pointer text-fg" : "text-fg-muted")}>
            {info.label}
          </label>
          <p id={`${id}-about`} className="text-sm text-fg-muted">
            {about}
          </p>
        </div>
      </div>
      {info.tools.length > 0 && (
        <details className="group pl-8">
          <summary className="w-fit cursor-pointer py-0.5 text-sm text-fg-muted hover:text-fg">{toolCountText(info.tools)}</summary>
          <ul aria-label={`Tools of ${info.label}`} className="mt-1 flex flex-wrap gap-x-3 gap-y-1">
            {info.tools.map((tool) => (
              <li key={tool} className="font-mono text-xs text-fg">
                {tool}
              </li>
            ))}
          </ul>
        </details>
      )}
    </li>
  );
}
