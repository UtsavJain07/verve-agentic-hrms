"use client";

import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { ifMatch, unwrap } from "@/lib/api/request";
import { idempotencyKeys } from "@/lib/performance/idempotency";

import { toTaskView, toTemplateView } from "./mappers";
import type { TemplateCreateBody, TemplatePatch, TemplateTaskFormValues, TemplateTaskPatch } from "./template-forms";
import type { TaskView, TemplateTaskView, TemplateView } from "./types";

/*
 * What the onboarding pages change. Closing or reopening a task carries the
 * version it was seen at (If-Match), so it never acts on a task someone else
 * changed meanwhile; creating a template or a template task carries an
 * Idempotency-Key, so a retry never makes a second one. After each change the
 * lists that show it are read again.
 */

/** Completing, reopening and skipping tasks. Each changes the checklist, the board and someone's open tasks. */
export function useTaskRequests() {
  const queryClient = useQueryClient();
  const changed = () => queryClient.invalidateQueries({ queryKey: queryKeys.onboarding.all });
  return {
    async complete(task: TaskView, note: string | null): Promise<TaskView> {
      const saved = await unwrap(
        api.POST("/onboarding/tasks/{task_id}/complete", {
          params: { path: { task_id: task.id }, header: { "If-Match": ifMatch(task.version) } },
          body: note === null ? {} : { note },
        }),
      );
      await changed();
      return toTaskView(saved);
    },
    async reopen(task: TaskView): Promise<TaskView> {
      const saved = await unwrap(
        api.POST("/onboarding/tasks/{task_id}/reopen", { params: { path: { task_id: task.id }, header: { "If-Match": ifMatch(task.version) } } }),
      );
      await changed();
      return toTaskView(saved);
    },
    async skip(task: TaskView, note: string): Promise<TaskView> {
      const saved = await unwrap(
        api.POST("/onboarding/tasks/{task_id}/skip", {
          params: { path: { task_id: task.id }, header: { "If-Match": ifMatch(task.version) } },
          body: { note },
        }),
      );
      await changed();
      return toTaskView(saved);
    },
  };
}

/** Making, renaming and switching off templates. */
export function useTemplateRequests() {
  const queryClient = useQueryClient();
  const [keys] = useState(idempotencyKeys);
  const changed = () => queryClient.invalidateQueries({ queryKey: queryKeys.onboarding.templates });
  return {
    async create(body: TemplateCreateBody): Promise<TemplateView> {
      const saved = await unwrap(api.POST("/onboarding/templates", { params: { header: { "Idempotency-Key": keys.keyFor("template", body) } }, body }));
      keys.settled("template", body);
      await changed();
      return toTemplateView(saved);
    },
    async update(template: TemplateView, patch: TemplatePatch): Promise<TemplateView> {
      const saved = await unwrap(
        api.PATCH("/onboarding/templates/{template_id}", {
          params: { path: { template_id: template.id }, header: { "If-Match": ifMatch(template.version) } },
          body: patch,
        }),
      );
      await changed();
      return toTemplateView(saved);
    },
  };
}

/** Adding, editing and removing a template's tasks. A checklist keeps its own copies, so none of this changes one. */
export function useTemplateTaskRequests() {
  const queryClient = useQueryClient();
  const [keys] = useState(idempotencyKeys);
  const changed = () => queryClient.invalidateQueries({ queryKey: queryKeys.onboarding.templates });
  return {
    async add(template: TemplateView, task: TemplateTaskFormValues): Promise<void> {
      const body = { title: task.title, description: task.description, owner_role: task.owner_role, due_offset_days: task.due_offset_days, action: task.action };
      const target = `template-task ${template.id}`;
      await unwrap(
        api.POST("/onboarding/templates/{template_id}/tasks", {
          params: { path: { template_id: template.id }, header: { "Idempotency-Key": keys.keyFor(target, body) } },
          body,
        }),
      );
      keys.settled(target, body);
      await changed();
    },
    async update(task: TemplateTaskView, patch: TemplateTaskPatch): Promise<void> {
      await unwrap(
        api.PATCH("/onboarding/template-tasks/{template_task_id}", {
          params: { path: { template_task_id: task.id }, header: { "If-Match": ifMatch(task.version) } },
          body: patch,
        }),
      );
      await changed();
    },
    async remove(task: TemplateTaskView): Promise<void> {
      await unwrap(api.DELETE("/onboarding/template-tasks/{template_task_id}", { params: { path: { template_task_id: task.id } } }));
      await changed();
    },
  };
}
