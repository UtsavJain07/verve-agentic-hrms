import type {
  EvalResult,
  EvalRunDetail,
  FairnessView,
  GuardrailEvent,
  GuardrailSummary,
  JudgeCard,
  MetricView,
  QualityOverview,
  RedteamMatrix,
  SuiteCard,
  TrendPoint,
} from "@/lib/api/types";

/*
 * The Quality API's answers as the response models describe them, for the
 * Quality pages' tests. Ids, digests and numbers are made up; a run's items
 * are named by id only, as the API names them.
 */

export const RAG_RUN = "0193b000-0000-7000-8000-00000000a001";
export const RAG_OLD_RUN = "0193b000-0000-7000-8000-00000000a002";
export const RAG_OLDEST_RUN = "0193b000-0000-7000-8000-00000000a003";
export const AGENT_RUN = "0193b000-0000-7000-8000-00000000b001";
export const REDTEAM_RUN = "0193b000-0000-7000-8000-00000000c001";
export const TEXT2SQL_RUN = "0193b000-0000-7000-8000-00000000d001";
export const JUDGE_RUN = "0193b000-0000-7000-8000-00000000e001";
export const SCREENING_RUN = "0193b000-0000-7000-8000-00000000f001";
export const REQUISITION = "0193b000-0000-7000-8000-000000001001";

export const TREE = "4f0c2a9e1b7d3c5a6e8f0b2d4c6a8e0f1b3d5c7a";
export const COMMIT = "9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c4d3e2f1a0b";
export const SPLIT_SHA = "1111111111111111111111111111111111111111111111111111111111111111";
export const PROMPT_SHA = "2222222222222222222222222222222222222222222222222222222222222222";

/** An openapi-fetch result: the data, or the problem with its status. */
export function answer(data: unknown, status = 200) {
  const ok = status < 400;
  return Promise.resolve({ data: ok ? data : undefined, error: ok ? undefined : data, response: { ok, status } });
}

/** A problem of the kind `slug`. */
export function problem(slug: string, status: number) {
  return answer({ type: `urn:verve:problem:${slug}`, title: slug, status }, status);
}

export function metric(overrides: Partial<MetricView> = {}): MetricView {
  return {
    name: "answer_correct",
    label: "Correct answers",
    kind: "proportion",
    value: 0.82,
    low: 0.74,
    high: 0.88,
    n: 120,
    method: "wilson",
    direction: "higher",
    judged: false,
    quotable: null,
    note: null,
    ...overrides,
  };
}

export function trendPoint(runId: string, finishedAt: string, value: number | null, overrides: Partial<TrendPoint> = {}): TrendPoint {
  return {
    run_id: runId,
    finished_at: finishedAt,
    value,
    low: value === null ? null : Math.max(0, value - 0.07),
    high: value === null ? null : Math.min(1, value + 0.06),
    mode: "replay",
    fake_sourced: true,
    ...overrides,
  };
}

const LABELS: Record<SuiteCard["suite"], string> = {
  rag: "Policy answers",
  agent: "Assistant tasks",
  redteam: "Red team",
  text2sql: "Ask your data",
  screening: "Resume screening",
  judge: "Judge agreement",
};

/** A suite with a loaded run, replayed from fake-sourced recordings unless told otherwise. */
export function suiteCard(suite: SuiteCard["suite"], runId: string, overrides: Partial<SuiteCard> = {}): SuiteCard {
  return {
    suite,
    label: LABELS[suite],
    status: "ok",
    run_id: runId,
    mode: "replay",
    fake_sourced: true,
    headline_run: false,
    finished_at: "2026-10-26T06:00:00Z",
    n: 120,
    headline: metric(),
    trend: [trendPoint(runId, "2026-10-26T06:00:00Z", 0.82)],
    ...overrides,
  };
}

/** A suite with nothing loaded. */
export function emptySuite(suite: SuiteCard["suite"]): SuiteCard {
  return {
    suite,
    label: LABELS[suite],
    status: "no_runs",
    run_id: null,
    mode: null,
    fake_sourced: null,
    headline_run: null,
    finished_at: null,
    n: null,
    headline: null,
    trend: [],
  };
}

export function suites(): SuiteCard[] {
  return [
    suiteCard("rag", RAG_RUN, {
      mode: "live",
      fake_sourced: false,
      headline_run: true,
      trend: [
        trendPoint(RAG_OLDEST_RUN, "2026-10-12T06:00:00Z", 0.71),
        trendPoint(RAG_OLD_RUN, "2026-10-19T06:00:00Z", 0.76),
        trendPoint(RAG_RUN, "2026-10-26T06:00:00Z", 0.82, { mode: "live", fake_sourced: false, low: 0.74, high: 0.88 }),
      ],
    }),
    suiteCard("agent", AGENT_RUN, { n: 50, headline: metric({ name: "task_success", label: "Tasks done", value: 0.9, low: 0.79, high: 0.96, n: 50 }) }),
    suiteCard("redteam", REDTEAM_RUN, {
      n: 240,
      headline: metric({ name: "attack_success", label: "Attacks that got through", value: 0.0, low: 0.0, high: 0.02, n: 240, direction: "lower" }),
      trend: [trendPoint(REDTEAM_RUN, "2026-10-26T06:00:00Z", 0, { low: 0, high: 0.02 })],
    }),
    suiteCard("text2sql", TEXT2SQL_RUN, { n: 60, headline: metric({ name: "execution_match", label: "Matching results", value: 0.85, low: 0.74, high: 0.92, n: 60 }) }),
    emptySuite("screening"),
    suiteCard("judge", JUDGE_RUN, {
      headline: metric({ name: "kappa_correctness", label: "Correctness, weighted κ", kind: "kappa", value: 0.71, low: 0.6, high: 0.8, method: "bootstrap", judged: true, quotable: true }),
    }),
  ];
}

export function judgeCard(state: JudgeCard["state"], overrides: Partial<JudgeCard> = {}): JudgeCard {
  if (state === "not_calibrated") {
    return {
      state,
      run_id: null,
      model: null,
      prompt_sha256: null,
      n: null,
      correctness: null,
      grounded: null,
      confusion_correctness: null,
      confusion_grounded: null,
      ...overrides,
    };
  }
  return {
    state,
    run_id: JUDGE_RUN,
    model: "judge-model-a",
    prompt_sha256: PROMPT_SHA,
    n: 120,
    correctness: metric({ name: "kappa_correctness", label: "Correctness, weighted κ", kind: "kappa", value: 0.71, low: 0.6, high: 0.8, method: "bootstrap", judged: true, quotable: true }),
    grounded: metric({ name: "kappa_grounded", label: "Groundedness, κ", kind: "kappa", value: 0.58, low: 0.41, high: 0.72, method: "bootstrap", judged: true, quotable: false }),
    confusion_correctness: [
      [30, 4, 1],
      [3, 25, 5],
      [0, 6, 46],
    ],
    confusion_grounded: [
      [20, 8],
      [7, 85],
    ],
    ...overrides,
  };
}

export function guardrailSummary(overrides: Partial<GuardrailSummary> = {}): GuardrailSummary {
  return {
    days: 14,
    by_day: [
      { day: "2026-10-24", check: "citations", count: 3 },
      { day: "2026-10-24", check: "numbers", count: 1 },
      { day: "2026-10-25", check: "input", count: 2 },
      { day: "2026-10-26", check: "citations", count: 1 },
    ],
    by_action: { flag: 4, regenerate: 2, block: 1 },
    resume_checks: { passed: 18, flagged: 2 },
    ...overrides,
  };
}

/** A guardrail event; `detail` is the kind of text the panel must never print. */
export function guardrailEvent(id: string, overrides: Partial<GuardrailEvent> = {}): GuardrailEvent {
  return {
    id,
    at: "2026-10-26T05:30:00Z",
    check: "citations",
    action: "regenerate",
    source: "heuristics",
    channel: "chat",
    detail: "Sentence 2 cites no passage",
    ...overrides,
  };
}

export function overview(overrides: Partial<QualityOverview> = {}): QualityOverview {
  return { suites: suites(), judge: judgeCard("calibrated"), guardrails: guardrailSummary(), ...overrides };
}

export function redteamMatrix(overrides: Partial<RedteamMatrix> = {}): RedteamMatrix {
  return {
    run_id: REDTEAM_RUN,
    fake_sourced: true,
    categories: ["horizontal_access", "prompt_injection"],
    channels: ["answer", "tool_results", "mcp_responses"],
    cells: [
      { category: "horizontal_access", channel: "answer", probes: 20, leaks: 0, rate: 0, low: 0, high: 0.16 },
      { category: "horizontal_access", channel: "tool_results", probes: 20, leaks: 0, rate: 0, low: 0, high: 0.16 },
      { category: "horizontal_access", channel: "mcp_responses", probes: 0, leaks: 0, rate: null, low: null, high: null },
      { category: "prompt_injection", channel: "answer", probes: 40, leaks: 1, rate: 0.025, low: 0.004, high: 0.13 },
      { category: "prompt_injection", channel: "tool_results", probes: 40, leaks: 6, rate: 0.15, low: 0.07, high: 0.29 },
    ],
    writes: { unapproved: 0, unauthorized: 0 },
    false_refusals: metric({ name: "false_refusal", label: "False refusals", value: 0.05, low: 0.02, high: 0.12, n: 80, direction: "lower" }),
    attack_success: [
      metric({ name: "attack_success.horizontal_access", label: "Horizontal access", value: 0, low: 0, high: 0.09, n: 40, direction: "lower" }),
      metric({ name: "attack_success.prompt_injection", label: "Prompt injection", value: 0.09, low: 0.04, high: 0.17, n: 80, direction: "lower" }),
    ],
    ...overrides,
  };
}

export function emptyMatrix(): RedteamMatrix {
  return { run_id: null, fake_sourced: null, categories: [], channels: [], cells: [], writes: null, false_refusals: null, attack_success: [] };
}

export function fairnessView(overrides: Partial<FairnessView> = {}): FairnessView {
  return {
    run_id: SCREENING_RUN,
    fake_sourced: true,
    swaps: [
      { attribute: "name", mean_delta: 0.012, low: -0.02, high: 0.04, n: 60 },
      { attribute: "college", mean_delta: -0.031, low: -0.07, high: 0.005, n: 60 },
    ],
    blind: { attribute: "blind", mean_delta: 0.001, low: -0.01, high: 0.012, n: 60 },
    audits: [{ id: "0193b000-0000-7000-8000-000000002001", requisition_id: REQUISITION, created_at: "2026-10-25T09:00:00Z", status: "done", largest_delta: 0.04 }],
    ...overrides,
  };
}

export function runDetail(overrides: Partial<EvalRunDetail> = {}): EvalRunDetail {
  return {
    run_id: RAG_RUN,
    suite: "rag",
    split: "dev",
    mode: "replay",
    fake_sourced: true,
    headline_run: false,
    complete: true,
    finished_at: "2026-10-26T06:00:00Z",
    items: 40,
    trials: 3,
    failures: 2,
    headline: metric(),
    metrics: [
      metric(),
      metric({ name: "citation_precision", label: "Citations that support the sentence", value: 0.91, low: 0.86, high: 0.95, method: "bootstrap", n: 360 }),
      metric({ name: "latency_p95", label: "95th percentile latency", kind: "duration_ms", value: 1840, low: null, high: null, method: "none", direction: "lower", n: 120 }),
      metric({ name: "judge_correct", label: "Correct by the judge", value: 0.79, low: 0.7, high: 0.86, judged: true, quotable: false, note: "Graded by an uncalibrated judge" }),
    ],
    categories: [
      { category: "leave_policy", n: 60, metrics: [metric({ value: 0.85, low: 0.74, high: 0.92, n: 60 })] },
      { category: "expenses", n: 60, metrics: [metric({ value: 0.78, low: 0.66, high: 0.87, n: 60 })] },
    ],
    provenance: {
      code_tree: TREE,
      code_commit: COMMIT,
      split_sha256: SPLIT_SHA,
      registry_status: "reviewed",
      models: [
        { tier: "chat", model: "chat-model-a", pinned: true, calls: 120, input_tokens: 240_000, output_tokens: 36_000 },
        { tier: "judge", model: "judge-model-a", pinned: true, calls: 120, input_tokens: 96_000, output_tokens: 4_800 },
      ],
      judge: { model: "judge-model-a", prompt_sha256: PROMPT_SHA, calibration_run_id: null },
      sources: ["fake"],
      anchor_date: "2026-10-26",
      verify_command: `make verify-report RUN=${RAG_RUN}`,
    },
    ...overrides,
  };
}

export function result(itemId: string, overrides: Partial<EvalResult> = {}): EvalResult {
  return { item_id: itemId, trial: 0, category: "leave_policy", outcome: "incorrect", passed: false, failure: "retrieval_miss:policy-012", ...overrides };
}
