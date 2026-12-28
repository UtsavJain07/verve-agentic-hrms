import type { components } from "./schema";

/*
 * Short names for the API's schema types. They all come from schema.d.ts,
 * which `pnpm gen-api` generates from openapi.json, so they always match
 * what the API sends.
 */

type Schemas = components["schemas"];

export type Role = Schemas["Role"];
export type Permission = Schemas["Permission"];
export type Persona = Schemas["Persona"];
export type PersonaCard = Schemas["PersonaCard"];
export type Me = Schemas["Me"];
export type TokenPair = Schemas["TokenPair"];

export type EmployeeCard = Schemas["EmployeeCard"];
export type Employee = Schemas["Employee"];
export type EmployeeCreate = Schemas["EmployeeCreate"];
export type EmployeeUpdate = Schemas["EmployeeUpdate"];
export type EmployeePrivate = Schemas["EmployeePrivate"];
export type EmployeeStatus = Schemas["EmployeeStatus"];
export type EmploymentType = Schemas["EmploymentType"];
export type PrivateSelfUpdate = Schemas["PrivateSelfUpdate"];
export type Compensation = Schemas["Compensation"];
export type PeopleSort = Schemas["PeopleSort"];
export type PeoplePage = Schemas["Page_EmployeeCard_"];

export type OrgNode = Schemas["OrgNode"];
export type Department = Schemas["Department"];
export type DepartmentRef = Schemas["DepartmentRef"];
export type Location = Schemas["Location"];
export type DashboardSummary = Schemas["DashboardSummary"];

export type AdminUser = Schemas["AdminUser"];
export type AdminUserUpdate = Schemas["AdminUserUpdate"];
export type AdminUsersPage = Schemas["Page_AdminUser_"];

export type AuditEvent = Schemas["AuditEvent"];
export type AuditEventsPage = Schemas["Page_AuditEvent_"];
export type AuditVerifyResult = Schemas["AuditVerifyResult"];

// Guardrail events: what a check flagged, refused or withheld, with its reasons and ids, never
// the text it read.
export type GuardrailEvent = Schemas["GuardrailEvent"];
export type GuardrailEventsPage = Schemas["Page_GuardrailEvent_"];
export type GuardrailChannel = Schemas["GuardrailChannel"];
export type GuardrailSource = Schemas["GuardrailSource"];
export type GuardCheck = Schemas["GuardCheck"];

// AI connections: personal access tokens, the MCP connection, its activity and the changes it asks
// for. The token itself is only in CreatedAccessToken, shown once.
export type AccessToken = Schemas["AccessToken"];
export type AccessTokenCreate = Schemas["AccessTokenCreate"];
export type CreatedAccessToken = Schemas["CreatedAccessToken"];
export type AccessTokensPage = Schemas["Page_AccessToken_"];
export type AccessTokenScope = Schemas["Scope"];
export type AccessTokenState = Schemas["TokenState"];
export type TokenRevokedReason = Schemas["TokenRevokedReason"];
export type McpConnection = Schemas["McpConnection"];
export type McpLimits = Schemas["McpLimits"];
export type McpScopeInfo = Schemas["McpScopeInfo"];
export type McpCall = Schemas["McpCall"];
export type McpCallsPage = Schemas["Page_McpCall_"];
export type McpCallMethod = Schemas["McpCallMethod"];
export type McpCallStatus = Schemas["McpCallStatus"];
export type McpActionStatus = Schemas["McpActionStatus"];
export type McpActionSubject = Schemas["McpActionSubject"];

export type AttendanceDay = Schemas["AttendanceDay"];
export type AttendanceMonth = Schemas["AttendanceMonth"];
export type AttendanceStatus = Schemas["AttendanceStatus"];
export type WorkMode = Schemas["WorkMode"];
export type ClockRequest = Schemas["ClockRequest"];
export type Regularisation = Schemas["Regularisation"];
export type RegularisationCreate = Schemas["RegularisationCreate"];
export type TeamBoard = Schemas["TeamBoard"];
export type TeamMemberDay = Schemas["TeamMemberDay"];
export type Holiday = Schemas["Holiday"];

export type Half = Schemas["Half"];
export type LeaveType = Schemas["LeaveType"];
export type Balance = Schemas["Balance"];
export type Balances = Schemas["Balances"];
export type LeaveRange = Schemas["LeaveRange"];
export type LeaveApplication = Schemas["LeaveApplication"];
export type LeavePreview = Schemas["Preview"];
export type PreviewFlag = Schemas["PreviewFlag"];
export type LeaveRequest = Schemas["LeaveRequest"];
export type LeaveRequestsPage = Schemas["Page_LeaveRequest_"];
export type RequestStatus = Schemas["RequestStatus"];
export type Absence = Schemas["Absence"];
export type TeamCalendar = Schemas["TeamCalendar"];

export type Approval = Schemas["Approval"];
export type ApprovalDetail = Schemas["ApprovalDetail"];
export type ApprovalStatus = Schemas["ApprovalStatus"];
export type ApprovalSubjectType = Schemas["SubjectType"];
export type ApprovalsPage = Schemas["Page_Approval_"];
export type ImpactBrief = Schemas["ImpactBrief"];
export type ImpactFlag = Schemas["ImpactFlag"];
export type Decision = Schemas["Decision"];
export type BulkDecisionResult = Schemas["BulkDecisionResult"];
export type BulkItemResult = Schemas["BulkItemResult"];

export type Topic = Schemas["Topic"];
export type NotificationItem = Schemas["NotificationItem"];
export type NotificationPage = Schemas["NotificationPage"];

export type Email = Schemas["Email"];
export type EmailsPage = Schemas["Page_Email_"];
export type Job = Schemas["Job"];
export type JobStatus = Schemas["JobStatus"];
export type JobsPage = Schemas["Page_Job_"];

export type UserRef = Schemas["UserRef"];
export type SalaryStructure = Schemas["SalaryStructure"];
export type SalaryStructureCreate = Schemas["SalaryStructureCreate"];
export type SalaryStructureUpdate = Schemas["SalaryStructureUpdate"];
export type StructureRef = Schemas["StructureRef"];
export type CompensationCreate = Schemas["CompensationCreate"];

export type PayrollRun = Schemas["PayrollRun"];
export type PayrollRunCreate = Schemas["PayrollRunCreate"];
export type PayrollRunSubmit = Schemas["PayrollRunSubmit"];
export type PayrollRunReopen = Schemas["PayrollRunReopen"];
export type PayrollRunStatus = Schemas["PayrollRunStatus"];
export type PayrollAction = Schemas["PayrollAction"];
export type PayrollRunsPage = Schemas["Page_PayrollRun_"];
export type RunSummary = Schemas["RunSummary"];
export type DepartmentPay = Schemas["DepartmentPay"];
export type ComponentTotal = Schemas["ComponentTotal"];
export type RunPayslipRow = Schemas["RunPayslipRow"];
export type RunPayslipsPage = Schemas["Page_RunPayslipRow_"];
export type PayrollRules = Schemas["PayrollRules"];
export type PayrollRuleSource = Schemas["PayrollRuleSource"];

export type PayrollAnomaly = Schemas["PayrollAnomaly"];
export type AnomalyRule = Schemas["AnomalyRule"];
export type AnomalySeverity = Schemas["AnomalySeverity"];
export type AnomalyStatus = Schemas["AnomalyStatus"];
export type AnomalyCounts = Schemas["AnomalyCounts"];
export type AnomalyAccept = Schemas["AnomalyAccept"];
export type BulkAnomalyAccept = Schemas["BulkAnomalyAccept"];
export type BulkAnomalyItem = Schemas["BulkAnomalyItem"];
export type BulkAnomalyItemResult = Schemas["BulkAnomalyItemResult"];
export type BulkAnomalyResult = Schemas["BulkAnomalyResult"];

export type Payslip = Schemas["Payslip"];
export type PayslipLine = Schemas["PayslipLine"];
export type LineKind = Schemas["LineKind"];
export type TaxProjection = Schemas["TaxProjection"];
export type PayslipListItem = Schemas["PayslipListItem"];
export type PayslipsPage = Schemas["Page_PayslipListItem_"];

export type BankChangeCreate = Schemas["BankChangeCreate"];
export type BankChangeRequest = Schemas["BankChangeRequest"];
export type BankChangeStatus = Schemas["BankChangeStatus"];
export type PayrollRunSubject = Schemas["PayrollRunSubject"];
export type BankChangeSubject = Schemas["BankChangeSubject"];

export type Grade = Schemas["Grade"];

export type ReviewCycle = Schemas["ReviewCycle"];
export type ReviewCycleCreate = Schemas["ReviewCycleCreate"];
export type ReviewCycleUpdate = Schemas["ReviewCycleUpdate"];
export type CycleKind = Schemas["CycleKind"];
export type CycleStatus = Schemas["CycleStatus"];
export type Goal = Schemas["Goal"];
export type GoalCreate = Schemas["GoalCreate"];
export type GoalUpdate = Schemas["GoalUpdate"];
export type GoalStatus = Schemas["GoalStatus"];
export type GoalsPage = Schemas["Page_Goal_"];
export type KeyResult = Schemas["KeyResult"];
export type KeyResultCreate = Schemas["KeyResultCreate"];
export type KeyResultUpdate = Schemas["KeyResultUpdate"];
export type Review = Schemas["Review"];
export type ReviewStatus = Schemas["ReviewStatus"];
export type ReviewsPage = Schemas["Page_Review_"];
export type SelfReviewSubmit = Schemas["SelfReviewSubmit"];
export type ManagerReviewSubmit = Schemas["ManagerReviewSubmit"];
export type NineBox = Schemas["NineBox"];
export type NineBoxPlacement = Schemas["NineBoxPlacement"];
export type NineBoxCandidate = Schemas["NineBoxCandidate"];
export type NineBoxPlace = Schemas["NineBoxPlace"];

export type Announcement = Schemas["Announcement"];
export type AnnouncementCreate = Schemas["AnnouncementCreate"];
export type AnnouncementUpdate = Schemas["AnnouncementUpdate"];
export type AnnouncementStatus = Schemas["AnnouncementStatus"];
export type AnnouncementPriority = Schemas["AnnouncementPriority"];
export type AnnouncementsPage = Schemas["Page_Announcement_"];
export type AudienceKind = Schemas["AudienceKind"];
export type ReactionKind = Schemas["ReactionKind"];
export type ReactionCount = Schemas["ReactionCount"];
export type PublishRequest = Schemas["PublishRequest"];

export type Requisition = Schemas["Requisition"];
export type RequisitionCard = Schemas["RequisitionCard"];
export type RequisitionCreate = Schemas["RequisitionCreate"];
export type RequisitionUpdate = Schemas["RequisitionUpdate"];
export type RequisitionStatus = Schemas["RequisitionStatus"];
export type RequisitionClose = Schemas["RequisitionClose"];
export type ClosedReason = Schemas["ClosedReason"];
export type RequisitionAction = Schemas["RequisitionAction"];
export type StageCounts = Schemas["StageCounts"];
export type RequisitionSubject = Schemas["RequisitionSubject"];
export type Pipeline = Schemas["Pipeline"];
export type PipelineColumn = Schemas["PipelineColumn"];
export type ApplicationCard = Schemas["ApplicationCard"];
export type Application = Schemas["Application"];
export type ApplicationStage = Schemas["ApplicationStage"];
export type AllowedMove = Schemas["AllowedMove"];
export type MoveRequest = Schemas["MoveRequest"];
export type RejectionReason = Schemas["RejectionReason"];
export type WithdrawalReason = Schemas["WithdrawalReason"];
export type ApplicationSource = Schemas["ApplicationSource"];
export type Candidate = Schemas["Candidate"];
export type CandidateUpdate = Schemas["CandidateUpdate"];
export type TimelineEntry = Schemas["TimelineEntry"];
export type Interview = Schemas["Interview"];
export type InterviewKind = Schemas["InterviewKind"];
export type InterviewMode = Schemas["InterviewMode"];
export type InterviewStatus = Schemas["InterviewStatus"];
export type InterviewCreate = Schemas["InterviewCreate"];
export type InterviewUpdate = Schemas["InterviewUpdate"];
export type InterviewCancel = Schemas["InterviewCancel"];
export type PanelSeat = Schemas["PanelSeat"];
export type Scorecard = Schemas["Scorecard"];
export type ScorecardCreate = Schemas["ScorecardCreate"];
export type Recommendation = Schemas["Recommendation"];
export type Competency = Schemas["Competency"];
export type CompetencyRatings = Schemas["CompetencyRatings"];
export type ScorecardSummary = Schemas["ScorecardSummary"];
export type ScorecardAggregate = Schemas["ScorecardAggregate"];
export type OfferTemplate = Schemas["OfferTemplate"];
export type Offer = Schemas["Offer"];
export type OfferCreate = Schemas["OfferCreate"];
export type OfferUpdate = Schemas["OfferUpdate"];
export type OfferStatus = Schemas["OfferStatus"];
export type OfferDecline = Schemas["OfferDecline"];
export type OfferWithdraw = Schemas["OfferWithdraw"];
export type DeclineReason = Schemas["DeclineReason"];
export type HirePreview = Schemas["HirePreview"];
export type HireRequest = Schemas["HireRequest"];
export type HireResult = Schemas["HireResult"];
export type RequisitionsPage = Schemas["Page_RequisitionCard_"];
export type InterviewsPage = Schemas["Page_Interview_"];
export type OffersPage = Schemas["Page_Offer_"];
export type ApplicationRef = Schemas["ApplicationRef"];
export type AddApplicationBody = Schemas["Body_add_application"];
export type Resume = Schemas["Resume"];
export type ParseStatus = Schemas["ParseStatus"];
export type UploadResumeBody = Schemas["Body_upload_resume"];
export type CareersPage = Schemas["CareersPage"];
export type CareerJob = Schemas["CareerJob"];
export type CareerJobDetail = Schemas["CareerJobDetail"];
export type ApplicationReceived = Schemas["ApplicationReceived"];
export type ApplyForJobBody = Schemas["Body_apply_for_job"];

export type Checklist = Schemas["Checklist"];
export type ChecklistCard = Schemas["ChecklistCard"];
export type ChecklistKind = Schemas["ChecklistKind"];
export type ChecklistStatus = Schemas["ChecklistStatus"];
export type ChecklistTask = Schemas["ChecklistTask"];
export type TaskStatus = Schemas["TaskStatus"];
export type OwnerRole = Schemas["OwnerRole"];
export type TaskAction = Schemas["TaskAction"];
export type TaskComplete = Schemas["TaskComplete"];
export type TaskSkip = Schemas["TaskSkip"];
export type ChecklistTemplate = Schemas["ChecklistTemplate"];
export type ChecklistTemplateCreate = Schemas["ChecklistTemplateCreate"];
export type ChecklistTemplateUpdate = Schemas["ChecklistTemplateUpdate"];
export type TemplateTask = Schemas["TemplateTask"];
export type TemplateTaskCreate = Schemas["TemplateTaskCreate"];
export type TemplateTaskUpdate = Schemas["TemplateTaskUpdate"];
export type ChecklistsPage = Schemas["Page_ChecklistCard_"];

export type AiInfo = Schemas["AiInfo"];
export type RecordSource = Schemas["RecordSource"];
export type AiUsage = Schemas["AiUsage"];
export type ModelUsage = Schemas["ModelUsage"];
export type MinuteWindow = Schemas["MinuteWindow"];
export type NeuronUsage = Schemas["NeuronUsage"];
export type BreakerState = Schemas["BreakerState"];
// The usage card's history: each model's daily calls, tokens and errors over the last days.
export type AiUsageHistory = Schemas["AiUsageHistory"];
export type ModelHistory = Schemas["ModelHistory"];
export type UsagePoint = Schemas["UsagePoint"];

export type DocumentCategory = Schemas["DocumentCategory"];
export type DocumentOwner = Schemas["DocumentOwner"];
export type DocumentCard = Schemas["DocumentCard"];
export type DocumentsPage = Schemas["Page_DocumentCard_"];
export type KnowledgeDocument = Schemas["Document"];
export type DocumentUpdate = Schemas["DocumentUpdate"];
export type DocumentVersion = Schemas["DocumentVersion"];
export type VersionSummary = Schemas["VersionSummary"];
export type VersionStatus = Schemas["VersionStatus"];
export type IngestStatus = Schemas["IngestStatus"];
export type IngestCounts = Schemas["IngestCounts"];
export type Audience = Schemas["Audience"];
export type AudienceRef = Schemas["AudienceRef"];
export type VersionContent = Schemas["VersionContent"];
export type ContentBlock = Schemas["ContentBlock"];
export type BlockKind = Schemas["BlockKind"];
export type ChunkView = Schemas["ChunkView"];

export type AskRequest = Schemas["AskRequest"];
export type AskTurn = Schemas["AskTurn"];
export type AskEvent = Schemas["AskEvent"];
export type Answer = Schemas["Answer"];
export type AnswerSentence = Schemas["AnswerSentence"];
export type SentenceCitation = Schemas["SentenceCitation"];
export type AnswerSource = Schemas["AnswerSource"];
export type AnswerFeedback = Schemas["AnswerFeedback"];
export type FeedbackReason = Schemas["FeedbackReason"];
export type AbstainReason = Schemas["AbstainReason"];
export type WithheldReason = Schemas["WithheldReason"];
export type Degradation = Schemas["Degradation"];
export type ThresholdSource = Schemas["ThresholdSource"];
export type SearchExplain = Schemas["SearchExplain"];
export type StageHit = Schemas["StageHit"];
export type RetrievalMode = Schemas["RetrievalMode"];
export type Highlight = Schemas["Highlight"];

// Vera, the copilot: threads, runs, their events and the actions they propose. The schema names
// are generic ("Run", "Thread"), so the aliases say whose they are.
export type CopilotThread = Schemas["Thread"];
export type CopilotThreadSummary = Schemas["ThreadSummary"];
export type CopilotThreadStarted = Schemas["ThreadStarted"];
export type CopilotMessage = Schemas["Message"];
export type CopilotRun = Schemas["Run"];
export type CopilotRunSummary = Schemas["CopilotRunSummary"];
export type CopilotRunDetail = Schemas["RunDetail"];
export type CopilotRunCreate = Schemas["RunCreate"];
export type CopilotRunStatus = Schemas["RunStatus"];
export type CopilotRunOutcome = Schemas["RunOutcome"];
export type CopilotRunUsage = Schemas["RunUsage"];
export type CopilotRunEvent = Schemas["RunEvent"];
export type CopilotPageContext = Schemas["PageContext"];
export type CopilotActionCard = Schemas["ActionCard"];
export type CopilotActionPreview = Schemas["ActionPreview"];
export type CopilotActionStatus = Schemas["ActionStatus"];
export type CopilotRisk = Schemas["Risk"];
export type CopilotDecisionBatch = Schemas["DecisionBatch"];
export type CopilotActionDecision = Schemas["ActionDecision"];
export type CopilotStep = Schemas["Step"];
export type CopilotCheckpointView = Schemas["CheckpointView"];
export type CopilotReplayRequest = Schemas["ReplayRequest"];
export type CopilotFeedback = Schemas["RunFeedback"];
export type CopilotFeedbackIn = Schemas["RunFeedbackIn"];
export type CopilotSuggestion = Schemas["Suggestion"];
export type CopilotSuggestions = Schemas["Suggestions"];
export type AgentActionSubject = Schemas["AgentActionSubject"];

// The Quality page: evaluation runs loaded from their committed reports, their results, the red-team
// matrix, the fairness audits, the guardrails' daily counts and the judge's calibration.
export type QualityOverview = Schemas["QualityOverview"];
export type SuiteCard = Schemas["SuiteCard"];
export type MetricView = Schemas["MetricView"];
export type TrendPoint = Schemas["TrendPoint"];
export type RunMode = Schemas["RunMode"];
export type EvalRunsPage = Schemas["Page_EvalRunSummary_"];
export type EvalRunSummary = Schemas["EvalRunSummary"];
export type EvalRunDetail = Schemas["EvalRunDetail"];
export type CategoryView = Schemas["CategoryView"];
export type ProvenanceView = Schemas["ProvenanceView"];
export type JudgeUseView = Schemas["JudgeUseView"];
export type ModelUseView = Schemas["ModelUseView"];
export type EvalResultsPage = Schemas["Page_EvalResult_"];
export type EvalResult = Schemas["EvalResult"];
export type RedteamMatrix = Schemas["RedteamMatrix"];
export type MatrixCell = Schemas["MatrixCell"];
export type RedteamWrites = Schemas["RedteamWrites"];
export type FairnessView = Schemas["FairnessView"];
export type FairnessAuditView = Schemas["FairnessAuditView"];
export type FairnessAuditStatus = Schemas["FairnessAuditStatus"];
export type SwapDelta = Schemas["SwapDelta"];
export type GuardrailSummary = Schemas["GuardrailSummary"];
export type GuardrailDayCount = Schemas["GuardrailDayCount"];
export type JudgeCard = Schemas["JudgeCard"];
