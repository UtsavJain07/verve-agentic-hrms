/*
 * Every TanStack Query cache key in one place. Keys are arrays that start
 * broad and get narrower, so invalidating a prefix (say ["people"]) refreshes
 * every list and profile below it after a change.
 */

export interface PeopleListParams {
  q?: string;
  department_id?: string;
  location_id?: string;
  status?: "active" | "notice" | "exited";
  manager_id?: string;
  sort?: "name" | "code" | "join_date";
}

/** The filters of a payroll run's anomalies. */
export interface AnomalyFilters {
  status?: string;
  severity?: string;
}

/** The filters of a payroll run's payslip table. */
export interface RunPayslipsParams {
  department?: string;
  q?: string;
}

/** Whose payslips, for which financial year ("2026-27"). */
export interface PayslipsParams {
  employee?: string;
  fy?: string;
}

/** Whose goals, for which review cycle. */
export interface GoalsParams {
  employee?: string;
  cycle?: string;
  scope?: "mine" | "team" | "all";
}

/** Which reviews of a cycle: your own, the ones you write, your team's or everyone's. */
export type ReviewScope = "mine" | "to_write" | "team" | "all";

/** An access token's state, as the token list filters it. */
export type AccessTokenState = "active" | "expired" | "revoked";

/** Which announcements: published ones by default; drafts and scheduled ones for their managers. */
export interface AnnouncementsParams {
  status?: string;
}

/** The filters of the jobs list: a requisition status ("open", "on_hold", …) and a department. */
export interface RequisitionsParams {
  status?: string;
  department_id?: string;
}

/** Whose interviews ("mine" or, with recruiting.read, "all"), between two dates. */
export interface InterviewsParams {
  scope?: "mine" | "all";
  from?: string;
  to?: string;
}

/** The filters of the offers list: one application's offers, or offers in one status. */
export interface OffersParams {
  application_id?: string;
  status?: string;
}

/** The filters of the onboarding board: the kind ("onboarding" or "offboarding"), a status and a department. */
export interface ChecklistsParams {
  kind?: string;
  status?: string;
  department_id?: string;
}

/** The filters of the policy library: a category, words of the title, and drafts or archived policies for their managers. */
export interface DocumentsParams {
  category?: string;
  q?: string;
  include?: "drafts" | "archived";
}

/** The filters of Vera's runs list: a status, an outcome, and (for admins) whose runs. */
export interface CopilotRunsFilters {
  status?: string;
  outcome?: string;
  user_id?: string;
}

/** The filters of the Quality page's runs list: a suite, a split and a mode (live, replay or fake). */
export interface QualityRunsFilters {
  suite?: string;
  split?: string;
  mode?: string;
  cursor?: string;
}

/** The filters of one run's results: a category, and whether the item passed. */
export interface QualityResultsFilters {
  category?: string;
  passed?: boolean;
  cursor?: string;
}

export const queryKeys = {
  people: {
    all: ["people"] as const,
    list: (params: PeopleListParams) => ["people", "list", params] as const,
    detail: (id: string) => ["people", "detail", id] as const,
    compensation: (id: string) => ["people", "compensation", id] as const,
    timeline: (id: string) => ["people", "timeline", id] as const,
  },
  departments: ["departments"] as const,
  locations: ["locations"] as const,
  org: {
    all: ["org"] as const,
    tree: (root: string | null, depth: number) => ["org", "tree", root ?? "top", depth] as const,
  },
  audit: {
    all: ["audit"] as const,
    events: (filters: Record<string, string | undefined>) => ["audit", "events", filters] as const,
  },
  adminUsers: {
    all: ["admin-users"] as const,
    list: (filters: { q?: string; role?: string }) => ["admin-users", "list", filters] as const,
  },
  attendance: {
    all: ["attendance"] as const,
    /** One person's days from `from` to `to`; "me" for the signed-in person. */
    range: (employee: string, from: string, to: string) => ["attendance", "range", employee, from, to] as const,
    regularisations: ["attendance", "regularisations"] as const,
    team: (date: string | null) => ["attendance", "team", date ?? "today"] as const,
  },
  holidays: (year: number) => ["holidays", year] as const,
  leave: {
    all: ["leave"] as const,
    types: ["leave", "types"] as const,
    balances: ["leave", "balances"] as const,
    requests: ["leave", "requests"] as const,
    preview: (range: object) => ["leave", "preview", range] as const,
    calendar: (from: string, to: string) => ["leave", "calendar", from, to] as const,
  },
  availability: (from: string, to: string) => ["availability", from, to] as const,
  approvals: {
    all: ["approvals"] as const,
    inbox: ["approvals", "inbox"] as const,
    history: ["approvals", "history"] as const,
    detail: (id: string) => ["approvals", "detail", id] as const,
  },
  notifications: {
    all: ["notifications"] as const,
    list: ["notifications", "list"] as const,
  },
  adminEmails: ["admin-emails"] as const,
  adminJobs: (status: string) => ["admin-jobs", status] as const,
  payroll: {
    all: ["payroll"] as const,
    runs: ["payroll", "runs"] as const,
    /** A run, and below it what is computed for it, so refetching the run refreshes them too. */
    run: (id: string) => ["payroll", "run", id] as const,
    summary: (id: string) => ["payroll", "run", id, "summary"] as const,
    anomalies: (id: string, filters: AnomalyFilters) => ["payroll", "run", id, "anomalies", filters] as const,
    runPayslips: (id: string, params: RunPayslipsParams) => ["payroll", "run", id, "payslips", params] as const,
    structures: ["payroll", "structures"] as const,
    rules: (fy: string) => ["payroll", "rules", fy] as const,
  },
  payslips: {
    all: ["payslips"] as const,
    list: (params: PayslipsParams) => ["payslips", "list", params] as const,
    detail: (id: string) => ["payslips", "detail", id] as const,
  },
  bankChanges: ["bank-changes"] as const,
  performance: {
    all: ["performance"] as const,
    cycles: ["performance", "cycles"] as const,
    /** Every goal list and goal, to refresh them together. */
    allGoals: ["performance", "goals"] as const,
    goals: (params: GoalsParams) => ["performance", "goals", "list", params] as const,
    goal: (id: string) => ["performance", "goals", "detail", id] as const,
    /** Every review list and review, to refresh them together. */
    allReviews: ["performance", "reviews"] as const,
    reviews: (cycle: string, scope: ReviewScope) => ["performance", "reviews", "list", cycle, scope] as const,
    review: (id: string) => ["performance", "reviews", "detail", id] as const,
    /** One cycle's grid, for one department or (null) the whole company. */
    ninebox: (cycle: string, department: string | null) => ["performance", "ninebox", cycle, department ?? "all"] as const,
  },
  announcements: {
    all: ["announcements"] as const,
    list: (params: AnnouncementsParams) => ["announcements", "list", params] as const,
    detail: (id: string) => ["announcements", "detail", id] as const,
  },
  grades: ["grades"] as const,
  /** Grouped by what changes together, so one prefix (allInterviews, say) refreshes a whole group. */
  recruiting: {
    all: ["recruiting"] as const,
    /** Every requisition list and requisition, to refresh them together. */
    allRequisitions: ["recruiting", "requisitions"] as const,
    requisitions: (params: RequisitionsParams) => ["recruiting", "requisitions", "list", params] as const,
    requisition: (id: string) => ["recruiting", "requisitions", "detail", id] as const,
    /** Every job's pipeline: only the board on screen fetches again. */
    allPipelines: ["recruiting", "pipelines"] as const,
    /** A job's Kanban, by the requisition's id. */
    pipeline: (id: string) => ["recruiting", "pipelines", id] as const,
    /** An application, and below it its timeline, so refetching the application refreshes both. */
    application: (id: string) => ["recruiting", "applications", id] as const,
    timeline: (id: string) => ["recruiting", "applications", id, "timeline"] as const,
    resume: (applicationId: string) => ["recruiting", "resumes", applicationId] as const,
    /** Every interview list and interview, each application's interviews included. */
    allInterviews: ["recruiting", "interviews"] as const,
    applicationInterviews: (id: string) => ["recruiting", "interviews", "application", id] as const,
    interviews: (params: InterviewsParams) => ["recruiting", "interviews", "list", params] as const,
    interview: (id: string) => ["recruiting", "interviews", "detail", id] as const,
    /** Every application's scorecards. */
    allScorecards: ["recruiting", "scorecards"] as const,
    scorecards: (applicationId: string) => ["recruiting", "scorecards", applicationId] as const,
    /** Every offer list and offer, to refresh them together. */
    allOffers: ["recruiting", "offers"] as const,
    offers: (params: OffersParams) => ["recruiting", "offers", "list", params] as const,
    offer: (id: string) => ["recruiting", "offers", "detail", id] as const,
    offerTemplates: ["recruiting", "offer-templates"] as const,
    hirePreview: (applicationId: string) => ["recruiting", "hire-previews", applicationId] as const,
  },
  /**
   * A job's AI screening: its rubric, its screenings with their batches, and
   * its fairness audits, grouped like recruiting. The keys sit below the
   * recruiting prefix, so refreshing all of recruiting refreshes them too;
   * `jobId` is the requisition's id.
   */
  recruitingAi: {
    all: ["recruiting", "ai"] as const,
    /** A job's rubric: the approved revision, the open one and their history. */
    rubric: (jobId: string) => ["recruiting", "ai", "rubrics", jobId] as const,
    /** Every screening list, batch and scorecard, to refresh them together when a batch finishes. */
    allScreenings: ["recruiting", "ai", "screenings"] as const,
    /** A job's ranked screenings. */
    screenings: (jobId: string) => ["recruiting", "ai", "screenings", "job", jobId] as const,
    /** A screening batch's progress, polled while it runs. */
    batch: (id: string) => ["recruiting", "ai", "screenings", "batch", id] as const,
    /** One scorecard. */
    screening: (id: string) => ["recruiting", "ai", "screenings", "detail", id] as const,
    /** Every audit list and audit. */
    allAudits: ["recruiting", "ai", "audits"] as const,
    audits: (jobId: string) => ["recruiting", "ai", "audits", "job", jobId] as const,
    audit: (id: string) => ["recruiting", "ai", "audits", "detail", id] as const,
  },
  onboarding: {
    all: ["onboarding"] as const,
    checklists: (params: ChecklistsParams) => ["onboarding", "checklists", "list", params] as const,
    checklist: (id: string) => ["onboarding", "checklists", "detail", id] as const,
    /** The signed-in person's open tasks, their groups' tasks included. */
    myTasks: ["onboarding", "tasks", "mine"] as const,
    templates: ["onboarding", "templates"] as const,
  },
  /** Policies, grouped like recruiting: one prefix (allDocuments, say) refreshes a whole group. */
  knowledge: {
    all: ["knowledge"] as const,
    /** Every policy list and policy, to refresh them together. */
    allDocuments: ["knowledge", "documents"] as const,
    documents: (params: DocumentsParams) => ["knowledge", "documents", "list", params] as const,
    document: (id: string) => ["knowledge", "documents", "detail", id] as const,
    /** Every version, with its text and passages, to refresh them together. */
    allVersions: ["knowledge", "versions"] as const,
    /** A version, and below it its text and its passages, so refetching the version refreshes them too. */
    version: (id: string) => ["knowledge", "versions", id] as const,
    versionContent: (id: string) => ["knowledge", "versions", id, "content"] as const,
    versionChunks: (id: string) => ["knowledge", "versions", id, "chunks"] as const,
    /** An answer given earlier, read back by its id. */
    answer: (id: string) => ["knowledge", "answers", id] as const,
    /** The search playground's account of how one question was searched. */
    search: (q: string) => ["knowledge", "search", q] as const,
  },
  ai: {
    /** Today's model calls against their free limits, for the AI usage card. */
    usage: ["ai", "usage"] as const,
    /** The model calls of the last `days` days, per model and day, for the AI usage history. */
    usageHistory: (days: number) => ["ai", "usageHistory", days] as const,
  },
  /** The Quality page: eval runs and their results, the red-team matrix, fairness, guardrails and the judge. */
  quality: {
    all: ["quality"] as const,
    overview: () => ["quality", "overview"] as const,
    runs: (filters: QualityRunsFilters) => ["quality", "runs", "list", filters] as const,
    run: (runId: string) => ["quality", "runs", "detail", runId] as const,
    results: (runId: string, filters: QualityResultsFilters) => ["quality", "runs", "results", runId, filters] as const,
    /** The matrix of one red-team run, or of the latest one. */
    redteam: (runId?: string) => ["quality", "redteam", runId ?? "latest"] as const,
    fairness: () => ["quality", "fairness"] as const,
    guardrails: (days: number) => ["quality", "guardrails", days] as const,
    judge: () => ["quality", "judge"] as const,
  },
  /** Vera's conversations and runs; the threads and the runs each share a prefix below `all`. */
  copilot: {
    all: ["copilot"] as const,
    threads: () => ["copilot", "threads", "list"] as const,
    /** A conversation with its messages and runs, as the page reloads it. */
    thread: (id: string) => ["copilot", "threads", "detail", id] as const,
    runs: (filters: CopilotRunsFilters) => ["copilot", "runs", "list", filters] as const,
    /** A run in full, for its conversation turn and the Run Inspector. */
    run: (id: string) => ["copilot", "runs", "detail", id] as const,
    /** The prompts suggested on the page at this path. */
    suggestions: (page: string) => ["copilot", "suggestions", page] as const,
  },
  /** Analytics: the prebuilt dashboards, and the viewer's own questions and pinned charts. */
  analytics: {
    all: ["analytics"] as const,
    dashboards: () => ["analytics", "dashboards"] as const,
    questions: () => ["analytics", "questions"] as const,
    pins: () => ["analytics", "pins"] as const,
    catalogue: () => ["analytics", "catalogue"] as const,
  },
  /** The viewer's own access tokens for editors' AI agents, the connection details and the calls made with them. */
  aiConnections: {
    all: ["aiConnections"] as const,
    tokens: (state: AccessTokenState | "all") => ["aiConnections", "tokens", state] as const,
    connection: () => ["aiConnections", "connection"] as const,
    /** The calls of one token, or of all the viewer's tokens without one. */
    activity: (tokenId?: string) => ["aiConnections", "activity", tokenId ?? "all"] as const,
  },
} as const;
