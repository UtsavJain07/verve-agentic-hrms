"use client";

import { useEffect, useRef } from "react";
import { useRouter } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { QueryProvider } from "@/components/providers/query-provider";
import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { newIdempotencyKey, problemStatus, unwrap } from "@/lib/api/request";
import type { BankChangeRequest } from "@/lib/api/types";
import { redirectToSignIn } from "@/lib/auth/sign-in-redirect";
import type { BankChangeInput } from "@/lib/payroll/bank-change";
import { bankChangeOf } from "@/lib/payroll/map";
import { myBankChangesOptions } from "@/lib/payroll/queries";
import type { BankChangeView } from "@/lib/payroll/views";

import { BankChangeTrigger } from "./bank-change-trigger";

export interface BankChangeControlProps {
  /** The account pay goes to now, masked; null when there is none on record. */
  currentMasked: string | null;
  /** Your bank account changes as the page read them on the server; null when that read failed. */
  changes: BankChangeRequest[] | null;
}

/**
 * "Change bank account" wired to the API, for your own private record.
 * Loaded after the page, so the profile's first load stays as it was. The
 * list of your changes stays in the shared query cache, where the live
 * connection refreshes it when HR decides; an approval then reads the page
 * again, because the account on it is drawn on the server.
 */
export default function BankChangeControl(props: BankChangeControlProps) {
  return (
    <QueryProvider>
      <Control {...props} />
    </QueryProvider>
  );
}

function approvedIds(changes: readonly BankChangeRequest[]): string[] {
  return changes.filter((change) => change.status === "approved").map((change) => change.id);
}

/** A refused request still throws; an ended session goes to sign-in first. */
async function sent<T>(request: Promise<T>): Promise<T> {
  try {
    return await request;
  } catch (error) {
    if (problemStatus(error) === 401) {
      redirectToSignIn();
    }
    throw error;
  }
}

function Control({ currentMasked, changes }: BankChangeControlProps) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const list = useQuery({ ...myBankChangesOptions(), initialData: changes ?? undefined, staleTime: Infinity });
  // One key per request typed: sending the same again is the same request; another number is a new one.
  const keys = useRef(new Map<string, string>());
  // Approved changes the page already shows: the server's readings, and every list seen since.
  const shown = useRef<ReadonlySet<string> | null>(null);

  // The server's reading is the newest when the page renders (or refreshes): the cache takes it.
  useEffect(() => {
    if (changes) {
      queryClient.setQueryData(queryKeys.bankChanges, changes);
      shown.current = new Set([...(shown.current ?? []), ...approvedIds(changes)]);
    }
  }, [changes, queryClient]);

  // A change approved since moved the account: the page is read again to show it.
  useEffect(() => {
    if (list.data === undefined) {
      return;
    }
    const approved = approvedIds(list.data);
    const before = shown.current;
    shown.current = new Set([...(before ?? []), ...approved]);
    if (before !== null && approved.some((id) => !before.has(id))) {
      router.refresh();
    }
  }, [list.data, router]);

  function keyFor(input: BankChangeInput): string {
    const typed = `${input.accountNumber}:${input.reason ?? ""}`;
    let key = keys.current.get(typed);
    if (key === undefined) {
      key = newIdempotencyKey();
      keys.current.set(typed, key);
    }
    return key;
  }

  async function request(input: BankChangeInput): Promise<BankChangeView> {
    const created = await sent(
      unwrap(
        api.POST("/me/bank-account-changes", {
          params: { header: { "Idempotency-Key": keyFor(input) } },
          body: { account_number: input.accountNumber, reason: input.reason },
        }),
      ),
    );
    void queryClient.invalidateQueries({ queryKey: queryKeys.bankChanges });
    return bankChangeOf(created);
  }

  async function cancel(change: BankChangeView): Promise<void> {
    await sent(unwrap(api.POST("/me/bank-account-changes/{change_id}/cancel", { params: { path: { change_id: change.id } } })));
    void queryClient.invalidateQueries({ queryKey: queryKeys.bankChanges });
  }

  const waiting = list.data?.find((change) => change.status === "pending");
  return <BankChangeTrigger currentMasked={currentMasked} pending={waiting ? bankChangeOf(waiting) : null} onRequest={request} onCancel={cancel} />;
}
