"use client";

import { useState } from "react";
import { useMutation, useQueryClient, type QueryClient } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { ifMatch, problemStatus, unwrap } from "@/lib/api/request";

import type { CycleCreateFields, CyclePatch } from "./cycles";
import type { GoalCreateFields, GoalPatch, KeyResultFields, SavedRecord } from "./forms";
import { idempotencyKeys } from "./idempotency";
import { toCycleView, toKeyResultView, toReviewView, withCheckIn } from "./mappers";
import { moveOnBoard, withPlacementVersion, type Cell } from "./ninebox";
import { nineBoxOptions, withGoal, type GoalsData } from "./queries";
import type { CycleView, GoalView, KeyResultView, NineBoxBoard, PersonView, Rating, ReviewView } from "./types";

/*
 * What the performance pages change. Creates carry an Idempotency-Key, so a
 * retry never makes a second record; edits carry the version they were made
 * against (If-Match), so they never overwrite someone else's newer change;
 * state actions (start, close, submit) need neither. After each change the
 * lists that show it are read again.
 */

/** Every goal list (the prefix of queryKeys.performance.goals). */
const GOAL_LISTS = [...queryKeys.performance.allGoals, "list"] as const;
/** Every review list. */
const REVIEW_LISTS = [...queryKeys.performance.allReviews, "list"] as const;

/** A number as the API's decimal text: "12.5". */
function decimal(value: number): string {
  return String(value);
}

export interface CheckIn {
  goal: GoalView;
  keyResult: KeyResultView;
  current: number;
}

/**
 * A key result's new value, shown at once on its card (the key result's bar
 * and the goal's, worked out as the API does) and put back if the API
 * refuses it.
 */
export function useCheckIn() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ keyResult, current }: CheckIn) =>
      unwrap(
        api.PATCH("/performance/key-results/{key_result_id}", {
          params: { path: { key_result_id: keyResult.id }, header: { "If-Match": ifMatch(keyResult.version) } },
          body: { current_value: decimal(current) },
        }),
      ),
    onMutate: async ({ goal, keyResult, current }) => {
      // A refetch already on its way would overwrite the new value, so it is cancelled first.
      await queryClient.cancelQueries({ queryKey: queryKeys.performance.allGoals });
      const previous = queryClient.getQueriesData<GoalsData>({ queryKey: GOAL_LISTS });
      queryClient.setQueriesData<GoalsData>({ queryKey: GOAL_LISTS }, (data) => withGoal(data, goal.id, (old) => withCheckIn(old, keyResult.id, current)));
      return { previous };
    },
    onError: (_error, _checkIn, context) => {
      for (const [key, data] of context?.previous ?? []) {
        queryClient.setQueryData(key, data);
      }
    },
    onSuccess: (saved, { goal }) => {
      // The API's answer carries the key result's new version, for the next check-in.
      const fresh = toKeyResultView(saved);
      queryClient.setQueriesData<GoalsData>({ queryKey: GOAL_LISTS }, (data) =>
        withGoal(data, goal.id, (old) => ({ ...old, keyResults: old.keyResults.map((keyResult) => (keyResult.id === fresh.id ? fresh : keyResult)) })),
      );
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: queryKeys.performance.allGoals }),
  });
}

/** The goal drawer's requests: the goal, then each new or changed key result. */
export function useGoalRequests() {
  const [keys] = useState(idempotencyKeys);
  return {
    async createGoal(fields: GoalCreateFields): Promise<SavedRecord> {
      const goal = await unwrap(
        api.POST("/performance/goals", { params: { header: { "Idempotency-Key": keys.keyFor("goal", fields) } }, body: fields }),
      );
      keys.settled("goal", fields);
      return { id: goal.id, version: goal.version };
    },
    async updateGoal(goalId: string, version: number, patch: GoalPatch): Promise<SavedRecord> {
      const goal = await unwrap(
        api.PATCH("/performance/goals/{goal_id}", { params: { path: { goal_id: goalId }, header: { "If-Match": ifMatch(version) } }, body: patch }),
      );
      return { id: goal.id, version: goal.version };
    },
    async createKeyResult(goalId: string, fields: KeyResultFields): Promise<SavedRecord> {
      const target = `key-result ${goalId}`;
      const keyResult = await unwrap(
        api.POST("/performance/goals/{goal_id}/key-results", {
          params: { path: { goal_id: goalId }, header: { "Idempotency-Key": keys.keyFor(target, fields) } },
          body: fields,
        }),
      );
      keys.settled(target, fields);
      return { id: keyResult.id, version: keyResult.version };
    },
    async updateKeyResult(keyResultId: string, version: number, patch: Partial<KeyResultFields>): Promise<SavedRecord> {
      const keyResult = await unwrap(
        api.PATCH("/performance/key-results/{key_result_id}", {
          params: { path: { key_result_id: keyResultId }, header: { "If-Match": ifMatch(version) } },
          body: patch,
        }),
      );
      return { id: keyResult.id, version: keyResult.version };
    },
  };
}

/** Reads every goal list again (after the drawer saved, or found the goal changed underneath it). */
export function refreshGoals(queryClient: QueryClient): Promise<void> {
  return queryClient.invalidateQueries({ queryKey: queryKeys.performance.allGoals });
}

/** HR's review-cycle requests: create and edit a draft, start it, close it. */
export function useCycleRequests() {
  const queryClient = useQueryClient();
  const [keys] = useState(idempotencyKeys);
  const cyclesChanged = () => queryClient.invalidateQueries({ queryKey: queryKeys.performance.cycles });
  // Starting or closing a cycle creates or freezes reviews, and changes what the 9-box and goal filters offer.
  const everythingChanged = () => queryClient.invalidateQueries({ queryKey: queryKeys.performance.all });
  return {
    async create(fields: CycleCreateFields): Promise<CycleView> {
      const body = { kind: fields.kind, year: fields.year, name: fields.name, self_due: fields.self_due, manager_due: fields.manager_due };
      const cycle = await unwrap(api.POST("/performance/cycles", { params: { header: { "Idempotency-Key": keys.keyFor("cycle", body) } }, body }));
      keys.settled("cycle", body);
      await cyclesChanged();
      return toCycleView(cycle);
    },
    async update(cycle: CycleView, patch: CyclePatch): Promise<CycleView> {
      const saved = await unwrap(
        api.PATCH("/performance/cycles/{cycle_id}", { params: { path: { cycle_id: cycle.id }, header: { "If-Match": ifMatch(cycle.version) } }, body: patch }),
      );
      await cyclesChanged();
      return toCycleView(saved);
    },
    async activate(cycle: CycleView): Promise<CycleView> {
      const saved = await unwrap(api.POST("/performance/cycles/{cycle_id}/activate", { params: { path: { cycle_id: cycle.id } } }));
      await everythingChanged();
      return toCycleView(saved);
    },
    async close(cycle: CycleView): Promise<CycleView> {
      const saved = await unwrap(api.POST("/performance/cycles/{cycle_id}/close", { params: { path: { cycle_id: cycle.id } } }));
      await everythingChanged();
      return toCycleView(saved);
    },
    /** Reads the cycles again (after a save was refused because one changed). */
    refresh: cyclesChanged,
  };
}

export interface ReviewSubmission {
  rating: Rating;
  text: string;
}

/** The lists with one review replaced by the API's answer, so a submitted review moves on at once. */
function withReview(queryClient: QueryClient, review: ReviewView) {
  queryClient.setQueriesData<ReviewView[]>({ queryKey: REVIEW_LISTS }, (reviews) =>
    reviews?.map((existing) => (existing.id === review.id ? review : existing)),
  );
}

/** Self reviews and managers' assessments: sent once, then read-only. */
export function useReviewRequests() {
  const queryClient = useQueryClient();
  const submitted = async (review: ReviewView) => {
    withReview(queryClient, review);
    await queryClient.invalidateQueries({ queryKey: queryKeys.performance.allReviews });
    return review;
  };
  return {
    async submitSelf(review: ReviewView, submission: ReviewSubmission): Promise<ReviewView> {
      const saved = await unwrap(api.POST("/performance/reviews/{review_id}/self", { params: { path: { review_id: review.id } }, body: submission }));
      return submitted(toReviewView(saved));
    },
    async submitManager(review: ReviewView, submission: ReviewSubmission): Promise<ReviewView> {
      const saved = await unwrap(api.POST("/performance/reviews/{review_id}/manager", { params: { path: { review_id: review.id } }, body: submission }));
      return submitted(toReviewView(saved));
    },
  };
}

export interface Move {
  person: PersonView;
  to: Cell;
}

/** The version If-Match needs for `personId`'s placement, or null when they have none yet (a first placement sends none). */
function placementVersion(board: NineBoxBoard | undefined, personId: string): number | null {
  return board?.placed.find((placement) => placement.person.id === personId)?.version ?? null;
}

/**
 * Moves someone on the 9-box: the board changes at once and goes back if
 * the API refuses. Moves run one after another, so each one sends the
 * version the one before it produced. A refusal because the board changed
 * underneath (412, or 428 when someone placed them first) reads it again.
 */
export function useNineBoxMove(cycleId: string, departmentId: string | null) {
  const queryClient = useQueryClient();
  const { queryKey } = nineBoxOptions(cycleId, departmentId);
  return useMutation({
    scope: { id: `ninebox-${cycleId}` },
    mutationFn: ({ person, to }: Move) => {
      const version = placementVersion(queryClient.getQueryData(queryKey), person.id);
      return unwrap(
        api.PUT("/performance/ninebox/{cycle_id}/{employee_id}", {
          params: { path: { cycle_id: cycleId, employee_id: person.id }, header: version === null ? {} : { "If-Match": ifMatch(version) } },
          body: { performance: to.performance, potential: to.potential },
        }),
      );
    },
    onMutate: async ({ person, to }) => {
      await queryClient.cancelQueries({ queryKey });
      const previous = queryClient.getQueryData(queryKey);
      if (previous) {
        queryClient.setQueryData(queryKey, moveOnBoard(previous, person.id, to));
      }
      return { previous };
    },
    onError: (error, _move, context) => {
      if (context?.previous) {
        queryClient.setQueryData(queryKey, context.previous);
      }
      const status = problemStatus(error);
      if (status === 412 || status === 428) {
        void queryClient.invalidateQueries({ queryKey });
      }
    },
    onSuccess: (placement, { person }) => {
      queryClient.setQueryData(queryKey, (board) => (board ? withPlacementVersion(board, person.id, placement.version) : board));
    },
  });
}
