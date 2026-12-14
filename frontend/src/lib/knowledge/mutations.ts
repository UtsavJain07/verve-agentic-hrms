import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { ifMatch, problemStatus, unwrap } from "@/lib/api/request";
import type { components } from "@/lib/api/schema";
import { idempotencyKeys } from "@/lib/performance/idempotency";

import { toDocumentView, toVersionView } from "./mappers";
import type { DocumentView, VersionView } from "./types";
import { uploadFormData, type NewDocumentFields, type NewVersionFields } from "./upload-form";

/*
 * What the knowledge pages change: a new policy and a new version (each a
 * multipart upload through the web app's proxy, which adds the CSRF
 * header), publishing a draft, discarding one, and archiving a policy. A
 * retried upload reuses its Idempotency-Key, so it is created once; publish
 * and archive name the version they change (If-Match), so two people never
 * overwrite each other unseen.
 */

type Schemas = components["schemas"];

/** The file's identity for an Idempotency-Key: the same fields with the same file are the same request. */
function fileSignature(file: File) {
  return { name: file.name, size: file.size, modified: file.lastModified };
}

/** Everything about policies and versions is stale after a change: the library, each policy, each version. */
function refreshKnowledge(queryClient: ReturnType<typeof useQueryClient>) {
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: queryKeys.knowledge.allDocuments }),
    queryClient.invalidateQueries({ queryKey: queryKeys.knowledge.allVersions }),
  ]);
}

/** Uploads a new policy: version 1 as a draft, which the API starts reading at once. */
export function useCreateDocument() {
  const queryClient = useQueryClient();
  const [keys] = useState(idempotencyKeys);
  return async function createDocument(fields: NewDocumentFields, file: File): Promise<DocumentView> {
    const signature = { ...fields, file: fileSignature(file) };
    const target = "document";
    const saved = await unwrap(
      api.POST("/knowledge/documents", {
        params: { header: { "Idempotency-Key": keys.keyFor(target, signature) } },
        // The file travels as multipart form data; this placeholder only satisfies the generated type.
        body: { ...fields, file: "" } satisfies Schemas["Body_create_document"],
        bodySerializer: () => uploadFormData(fields, file),
      }),
    );
    keys.settled(target, signature);
    await queryClient.invalidateQueries({ queryKey: queryKeys.knowledge.allDocuments });
    return toDocumentView(saved);
  };
}

/** Uploads a new version of a policy, as a draft beside the version in force. */
export function useUploadVersion(documentId: string) {
  const queryClient = useQueryClient();
  const [keys] = useState(idempotencyKeys);
  return async function uploadVersion(fields: NewVersionFields, file: File): Promise<VersionView> {
    const signature = { ...fields, file: fileSignature(file) };
    const target = `version ${documentId}`;
    const saved = await unwrap(
      api.POST("/knowledge/documents/{document_id}/versions", {
        params: { path: { document_id: documentId }, header: { "Idempotency-Key": keys.keyFor(target, signature) } },
        body: { ...fields, file: "" } satisfies Schemas["Body_upload_document_version"],
        bodySerializer: () => uploadFormData(fields, file),
      }),
    );
    keys.settled(target, signature);
    const version = toVersionView(saved);
    queryClient.setQueryData(queryKeys.knowledge.version(version.id), version);
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: queryKeys.knowledge.document(documentId) }),
      queryClient.invalidateQueries({ queryKey: queryKeys.knowledge.allDocuments }),
    ]);
    return version;
  };
}

/** A stale version (412) or a missing If-Match (428): the version on screen is refreshed for the next try. */
function refreshOnStale(queryClient: ReturnType<typeof useQueryClient>, key: readonly unknown[], error: unknown) {
  const status = problemStatus(error);
  if (status === 412 || status === 428) {
    void queryClient.invalidateQueries({ queryKey: key });
  }
}

/** Publishes a draft: in force from its date, or scheduled when the date is still to come. */
export function usePublishVersion() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ versionId, version }: { versionId: string; version: number }): Promise<VersionView> =>
      toVersionView(
        await unwrap(
          api.POST("/knowledge/versions/{version_id}/publish", {
            params: { path: { version_id: versionId }, header: { "If-Match": ifMatch(version) } },
          }),
        ),
      ),
    onSuccess: async (published) => {
      queryClient.setQueryData(queryKeys.knowledge.version(published.id), published);
      await refreshKnowledge(queryClient);
    },
    onError: (error, { versionId }) => refreshOnStale(queryClient, queryKeys.knowledge.version(versionId), error),
  });
}

/** Discards a draft; a policy whose only version it was goes with it. */
export function useDiscardVersion() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ versionId }: { versionId: string }): Promise<void> => {
      await unwrap(api.DELETE("/knowledge/versions/{version_id}", { params: { path: { version_id: versionId } } }));
    },
    onSuccess: async (_nothing, { versionId }) => {
      queryClient.removeQueries({ queryKey: queryKeys.knowledge.version(versionId) });
      await refreshKnowledge(queryClient);
    },
  });
}

/** Archives a policy: no version is searched or listed any more. A waiting draft has to be discarded first. */
export function useArchiveDocument(documentId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ version }: { version: number }): Promise<DocumentView> =>
      toDocumentView(
        await unwrap(
          api.POST("/knowledge/documents/{document_id}/archive", {
            params: { path: { document_id: documentId }, header: { "If-Match": ifMatch(version) } },
          }),
        ),
      ),
    onSuccess: async (archived) => {
      queryClient.setQueryData(queryKeys.knowledge.document(documentId), archived);
      await refreshKnowledge(queryClient);
    },
    onError: (error) => refreshOnStale(queryClient, queryKeys.knowledge.document(documentId), error),
  });
}
