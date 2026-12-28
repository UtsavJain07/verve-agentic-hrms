"""The `verve` command line, with servers and databases replaced by recorders."""

import ipaddress
import json
import secrets
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import typer
import typer.rich_utils
from typer.testing import CliRunner

from testkit.cli import plain
from verve import cli
from verve.ai.llm import Gateway
from verve.core import payroll_rules
from verve.core.clock import FrozenClock
from verve.core.ids import IdFactory
from verve.jobs.worker import WorkerStartupError
from verve.ops.preflight import PreflightCheck, PreflightReport
from verve.seed.store import DatabaseNotEmptyError, SeedOutcome, SeedPart, SeedResult

CLIENT_COMPONENTS = {
    "Absence",
    "AbstainReason",
    "AbstentionCheck",
    "AccessToken",
    "AccessTokenCreate",
    "AccrualKind",
    "ActionCard",
    "ActionDecision",
    "ActionExecutedEvent",
    "ActionPreview",
    "ActionResult",
    "ActionStatus",
    "Address",
    "Adjustment",
    "AdminUser",
    "AdminUserUpdate",
    "AgentActionPreview",
    "AgentActionPreviewRow",
    "AgentActionSubject",
    "AiInfo",
    "AiUsage",
    "AiUsageHistory",
    "AllowedMove",
    "AnalyticsAnswer",
    "AnalyticsCatalogue",
    "AnalyticsCatalogueView",
    "AnalyticsDashboards",
    "AnalyticsPin",
    "AnalyticsPinCreate",
    "AnalyticsQueryFlag",
    "AnalyticsQueryStatus",
    "AnalyticsQuestion",
    "AnalyticsQuestionSummary",
    "AnalyticsResult",
    "Announcement",
    "AnnouncementCreate",
    "AnnouncementPriority",
    "AnnouncementStatus",
    "AnnouncementUpdate",
    "AnomalyAccept",
    "AnomalyCounts",
    "AnomalyRule",
    "AnomalySeverity",
    "AnomalyStatus",
    "Answer",
    "AnswerCompletedEvent",
    "AnswerDeltaEvent",
    "AnswerFeedback",
    "AnswerSentence",
    "AnswerSource",
    "AnswerWithheldEvent",
    "AppProfile",
    "Application",
    "ApplicationCard",
    "ApplicationReceived",
    "ApplicationRef",
    "ApplicationSource",
    "ApplicationStage",
    "Approval",
    "ApprovalDetail",
    "ApprovalKind",
    "ApprovalRequiredEvent",
    "ApprovalStatus",
    "ApproverRule",
    "AskEvent",
    "AskRequest",
    "AskTurn",
    "AttendanceDay",
    "AttendanceMonth",
    "AttendanceSource",
    "AttendanceStatus",
    "Audience",
    "AudienceKind",
    "AudienceRef",
    "AuditActor",
    "AuditEvent",
    "AuditVerifyResult",
    "AvailabilityStatus",
    "Balance",
    "Balances",
    "BankChangeCreate",
    "BankChangeRequest",
    "BankChangeStatus",
    "BankChangeSubject",
    "BlockKind",
    "Body_add_application",
    "Body_apply_for_job",
    "Body_create_document",
    "Body_upload_document_version",
    "Body_upload_resume",
    "BreakerState",
    "BulkAnomalyAccept",
    "BulkAnomalyItem",
    "BulkAnomalyItemResult",
    "BulkAnomalyResult",
    "BulkDecisionRequest",
    "BulkDecisionResult",
    "BulkItem",
    "BulkItemResult",
    "CallInfo",
    "Candidate",
    "CandidateUpdate",
    "CareerJob",
    "CareerJobDetail",
    "CareersPage",
    "CatalogueColumn",
    "CategoryView",
    "Channel",
    "ChartSpec",
    "ChartType",
    "ChatRole",
    "CheckResult",
    "CheckStatus",
    "Checklist",
    "ChecklistCard",
    "ChecklistKind",
    "ChecklistStatus",
    "ChecklistTask",
    "ChecklistTemplate",
    "ChecklistTemplateCreate",
    "ChecklistTemplateUpdate",
    "CheckpointView",
    "ChunkView",
    "CitationEvent",
    "ClockAction",
    "ClockInfo",
    "ClockRequest",
    "ClosedReason",
    "ColumnKind",
    "ColumnUnit",
    "Compensation",
    "CompensationCreate",
    "Competency",
    "CompetencyRatings",
    "ComponentTotal",
    "ContentBlock",
    "CopilotRunSummary",
    "CreatedAccessToken",
    "CycleKind",
    "CycleStatus",
    "DashboardName",
    "DashboardSummary",
    "DashboardTile",
    "DayCoverage",
    "Decision",
    "DecisionBatch",
    "DecisionKind",
    "DecisionRequest",
    "DeclineReason",
    "Degradation",
    "DegradedLinkBody",
    "Department",
    "DepartmentCreate",
    "DepartmentHeadcount",
    "DepartmentPay",
    "DepartmentRef",
    "DepartmentUpdate",
    "Document",
    "DocumentCard",
    "DocumentCategory",
    "DocumentOwner",
    "DocumentUpdate",
    "DocumentVersion",
    "Email",
    "EmergencyContact",
    "Employee",
    "EmployeeCard",
    "EmployeeCreate",
    "EmployeePrivate",
    "EmployeeStatus",
    "EmployeeUpdate",
    "EmploymentType",
    "EntryType",
    "EvalResult",
    "EvalRunDetail",
    "EvalRunSummary",
    "EvidenceQuote",
    "ExitRequest",
    "FairnessAudit",
    "FairnessAuditRequest",
    "FairnessAuditStatus",
    "FairnessAuditSummary",
    "FairnessAuditView",
    "FairnessFloor",
    "FairnessKindSummary",
    "FairnessSource",
    "FairnessSummary",
    "FairnessThresholds",
    "FairnessView",
    "FairnessWorstPair",
    "FeedbackRating",
    "FeedbackReason",
    "FeedbackRecordedEvent",
    "FeedbackTag",
    "Goal",
    "GoalCreate",
    "GoalStatus",
    "GoalUpdate",
    "Grade",
    "GuardAction",
    "GuardCheck",
    "GuardFlaggedEvent",
    "GuardrailChannel",
    "GuardrailDayCount",
    "GuardrailEvent",
    "GuardrailSource",
    "GuardrailSummary",
    "Half",
    "Highlight",
    "HirePreview",
    "HireRequest",
    "HireResult",
    "Holiday",
    "ImpactBrief",
    "ImpactFlag",
    "IngestCounts",
    "IngestStatus",
    "InterruptReason",
    "Interview",
    "InterviewCancel",
    "InterviewCreate",
    "InterviewKind",
    "InterviewMode",
    "InterviewStatus",
    "InterviewUpdate",
    "Job",
    "JobStatus",
    "JobsCheckResult",
    "JoiningDay",
    "JsonValue",
    "JudgeCard",
    "JudgeUseView",
    "KeyResult",
    "KeyResultCreate",
    "KeyResultUpdate",
    "LeaveApplication",
    "LeaveRange",
    "LeaveRequest",
    "LeaveSubject",
    "LeaveType",
    "LeaveTypeCreate",
    "LeaveTypeRef",
    "LeaveTypeUpdate",
    "LedgerItem",
    "LineKind",
    "LiveResponse",
    "LlmMode",
    "Location",
    "LocationCreate",
    "LocationHeadcount",
    "LocationRef",
    "LoginRequest",
    "ManagerRef",
    "ManagerReviewSubmit",
    "MatrixCell",
    "McpActionStatus",
    "McpActionSubject",
    "McpCall",
    "McpCallMethod",
    "McpCallStatus",
    "McpConnection",
    "McpLimits",
    "McpScopeInfo",
    "Me",
    "Message",
    "MetaResponse",
    "MetricView",
    "MigrationCheckResult",
    "MinuteWindow",
    "ModelHistory",
    "ModelUsage",
    "ModelUseView",
    "MoveRequest",
    "NeuronUsage",
    "NineBox",
    "NineBoxCandidate",
    "NineBoxPlace",
    "NineBoxPlacement",
    "NodeCompletedEvent",
    "NodeName",
    "NodeStartedEvent",
    "Notice",
    "NoticeKind",
    "NotificationItem",
    "NotificationPage",
    "NotificationPreferences",
    "Offer",
    "OfferCreate",
    "OfferDecline",
    "OfferStatus",
    "OfferTemplate",
    "OfferUpdate",
    "OfferWithdraw",
    "OrgNode",
    "OwnLeave",
    "OwnerRole",
    "PageContext",
    "Page_AccessToken_",
    "Page_AdminUser_",
    "Page_AnalyticsQuestionSummary_",
    "Page_Announcement_",
    "Page_Approval_",
    "Page_AuditEvent_",
    "Page_ChecklistCard_",
    "Page_CopilotRunSummary_",
    "Page_DocumentCard_",
    "Page_Email_",
    "Page_EmployeeCard_",
    "Page_EvalResult_",
    "Page_EvalRunSummary_",
    "Page_Goal_",
    "Page_GuardrailEvent_",
    "Page_Interview_",
    "Page_Job_",
    "Page_LeaveRequest_",
    "Page_LedgerItem_",
    "Page_McpCall_",
    "Page_Offer_",
    "Page_PayrollRun_",
    "Page_PayslipListItem_",
    "Page_RequisitionCard_",
    "Page_Review_",
    "Page_RunPayslipRow_",
    "Page_ThreadSummary_",
    "PanelSeat",
    "ParseStatus",
    "PasswordChange",
    "PayrollAction",
    "PayrollAnomaly",
    "PayrollRuleSource",
    "PayrollRules",
    "PayrollRun",
    "PayrollRunCreate",
    "PayrollRunReopen",
    "PayrollRunStatus",
    "PayrollRunSubject",
    "PayrollRunSubmit",
    "Payslip",
    "PayslipLine",
    "PayslipListItem",
    "PeopleSort",
    "Permission",
    "Persona",
    "PersonaCard",
    "PersonaLoginRequest",
    "Pipeline",
    "PipelineColumn",
    "PreferencesUpdate",
    "Preview",
    "PreviewFlag",
    "PreviewRow",
    "PrivateSelfUpdate",
    "Problem",
    "ProblemFieldError",
    "ProvenanceView",
    "PublishRequest",
    "Purpose",
    "QualityOverview",
    "QuoteMatch",
    "QuoteRejection",
    "ReactionCount",
    "ReactionKind",
    "ReadAllResult",
    "ReadyChecks",
    "ReadyResponse",
    "ReadyStatus",
    "Recommendation",
    "RecordSource",
    "RedteamMatrix",
    "RedteamWrites",
    "RefreshRequest",
    "Regularisation",
    "RegularisationCreate",
    "RegularisationStatus",
    "RegularisationSubject",
    "RejectionReason",
    "ReplayRequest",
    "RequestStatus",
    "Requisition",
    "RequisitionAction",
    "RequisitionCard",
    "RequisitionClose",
    "RequisitionCreate",
    "RequisitionStatus",
    "RequisitionSubject",
    "RequisitionUpdate",
    "ResultCell",
    "ResultColumn",
    "Resume",
    "RetrievalEvent",
    "RetrievalMode",
    "Review",
    "ReviewCycle",
    "ReviewCycleCreate",
    "ReviewCycleUpdate",
    "ReviewStatus",
    "Risk",
    "Role",
    "Route",
    "RouteKind",
    "Rubric",
    "RubricCreate",
    "RubricCriterion",
    "RubricCriterionIn",
    "RubricRevision",
    "RubricStatus",
    "RubricSubject",
    "RubricUpdate",
    "RubricView",
    "Run",
    "RunAnswerDeltaEvent",
    "RunCancelledEvent",
    "RunChartEvent",
    "RunCitationEvent",
    "RunCompletedEvent",
    "RunCreate",
    "RunDegradedEvent",
    "RunDetail",
    "RunEvent",
    "RunFailedEvent",
    "RunFeedback",
    "RunFeedbackIn",
    "RunInterruptedEvent",
    "RunMode",
    "RunOutcome",
    "RunPayslipRow",
    "RunQueuedEvent",
    "RunStartedEvent",
    "RunStatus",
    "RunSummary",
    "RunUsage",
    "SalaryStructure",
    "SalaryStructureCreate",
    "SalaryStructureUpdate",
    "Scope",
    "Scorecard",
    "ScorecardAggregate",
    "ScorecardCreate",
    "ScorecardSummary",
    "Screening",
    "ScreeningBatch",
    "ScreeningBatchStatus",
    "ScreeningCriterion",
    "ScreeningCriterionScore",
    "ScreeningFlag",
    "ScreeningGuard",
    "ScreeningGuardSource",
    "ScreeningList",
    "ScreeningProvenance",
    "ScreeningRequest",
    "ScreeningSettings",
    "ScreeningStatus",
    "ScreeningSummary",
    "SearchExplain",
    "SelfReviewSubmit",
    "SentenceCitation",
    "SourceKind",
    "Specialist",
    "StageCounts",
    "StageHit",
    "Step",
    "StructureRef",
    "SubjectType",
    "Substitution",
    "Suggestion",
    "Suggestions",
    "SuiteCard",
    "SwapDelta",
    "SwapKind",
    "TaskAction",
    "TaskComplete",
    "TaskSkip",
    "TaskStatus",
    "TaxProjection",
    "TeamBoard",
    "TeamCalendar",
    "TeamMemberDay",
    "TemplateTask",
    "TemplateTaskCreate",
    "TemplateTaskUpdate",
    "Thread",
    "ThreadStarted",
    "ThreadSummary",
    "ThresholdSource",
    "TimelineEntry",
    "TokenPair",
    "TokenRevokedReason",
    "TokenState",
    "ToolCalledEvent",
    "ToolInfo",
    "ToolReturnedEvent",
    "Topic",
    "Transfer",
    "TrendPoint",
    "UsagePoint",
    "UserRef",
    "Verdict",
    "VersionContent",
    "VersionStatus",
    "VersionSummary",
    "WithdrawalReason",
    "WithheldReason",
    "WorkMode",
}
# (method, path) -> operation id: the web client's function names.
CLIENT_OPERATIONS = {
    ("get", "/admin/ai-usage"): "get_ai_usage",
    ("get", "/admin/ai-usage/history"): "get_ai_usage_history",
    ("get", "/admin/emails"): "list_admin_emails",
    ("get", "/admin/guardrail-events"): "list_guardrail_events",
    ("get", "/admin/jobs"): "list_admin_jobs",
    ("get", "/admin/quality/fairness"): "get_fairness_view",
    ("get", "/admin/quality/guardrails"): "get_guardrail_summary",
    ("get", "/admin/quality/judge"): "get_judge_agreement",
    ("get", "/admin/quality/overview"): "get_quality_overview",
    ("get", "/admin/quality/redteam"): "get_redteam_matrix",
    ("get", "/admin/quality/runs"): "list_eval_runs",
    ("get", "/admin/quality/runs/{run_id}"): "get_eval_run",
    ("get", "/admin/quality/runs/{run_id}/results"): "list_eval_results",
    ("post", "/admin/jobs/{job_id}/retry"): "retry_admin_job",
    ("get", "/admin/users"): "list_admin_users",
    ("patch", "/admin/users/{user_id}"): "update_admin_user",
    ("post", "/admin/users/{user_id}/revoke-sessions"): "revoke_user_sessions",
    ("get", "/analytics/catalogue"): "get_analytics_catalogue",
    ("get", "/analytics/dashboards"): "get_analytics_dashboards",
    ("get", "/analytics/pins"): "list_analytics_pins",
    ("post", "/analytics/pins"): "create_analytics_pin",
    ("delete", "/analytics/pins/{pin_id}"): "delete_analytics_pin",
    ("get", "/analytics/questions"): "list_analytics_questions",
    ("post", "/analytics/questions"): "ask_analytics_question",
    ("get", "/announcements"): "list_announcements",
    ("post", "/announcements"): "create_announcement",
    ("delete", "/announcements/{announcement_id}"): "delete_announcement",
    ("get", "/announcements/{announcement_id}"): "get_announcement",
    ("patch", "/announcements/{announcement_id}"): "update_announcement",
    ("post", "/announcements/{announcement_id}/archive"): "archive_announcement",
    ("post", "/announcements/{announcement_id}/publish"): "publish_announcement",
    ("delete", "/announcements/{announcement_id}/reactions/{kind}"): "remove_reaction",
    ("put", "/announcements/{announcement_id}/reactions/{kind}"): "add_reaction",
    ("get", "/approvals"): "list_approvals",
    ("post", "/approvals/decide"): "decide_approvals",
    ("get", "/approvals/{approval_id}"): "get_approval",
    ("post", "/approvals/{approval_id}/decide"): "decide_approval",
    ("get", "/attendance"): "get_attendance",
    ("post", "/attendance/clock"): "clock_attendance",
    ("get", "/attendance/regularisations"): "list_regularisations",
    ("post", "/attendance/regularisations"): "create_regularisation",
    ("post", "/attendance/regularisations/{regularisation_id}/cancel"): "cancel_regularisation",
    ("get", "/attendance/team"): "get_team_attendance",
    ("get", "/audit/events"): "list_audit_events",
    ("get", "/audit/verify"): "verify_audit_chain",
    ("post", "/auth/login"): "login",
    ("post", "/auth/logout"): "logout",
    ("get", "/auth/me"): "get_me",
    ("post", "/auth/password"): "change_password",
    ("post", "/auth/persona"): "persona_login",
    ("get", "/auth/personas"): "list_personas",
    ("post", "/auth/refresh"): "refresh_tokens",
    ("get", "/availability"): "list_availability",
    ("post", "/careers/apply"): "apply_for_job",
    ("get", "/careers/jobs"): "list_career_jobs",
    ("get", "/careers/jobs/{job_id}"): "get_career_job",
    ("get", "/copilot/runs"): "list_runs",
    ("get", "/copilot/runs/{run_id}"): "get_run",
    ("post", "/copilot/runs/{run_id}/cancel"): "cancel_run",
    ("post", "/copilot/runs/{run_id}/decisions"): "decide_run_actions",
    ("get", "/copilot/runs/{run_id}/events"): "stream_run_events",
    ("post", "/copilot/runs/{run_id}/feedback"): "give_run_feedback",
    ("post", "/copilot/runs/{run_id}/replay"): "replay_run",
    ("post", "/copilot/runs/{run_id}/resume"): "resume_run",
    ("get", "/copilot/suggestions"): "list_suggestions",
    ("get", "/copilot/threads"): "list_threads",
    ("post", "/copilot/threads"): "start_thread",
    ("delete", "/copilot/threads/{thread_id}"): "delete_thread",
    ("get", "/copilot/threads/{thread_id}"): "get_thread",
    ("post", "/copilot/threads/{thread_id}/runs"): "start_run",
    ("get", "/dashboard/summary"): "get_dashboard_summary",
    ("get", "/departments"): "list_departments",
    ("post", "/departments"): "create_department",
    ("patch", "/departments/{department_id}"): "update_department",
    ("get", "/grades"): "list_grades",
    ("get", "/health/live"): "health_live",
    ("get", "/health/ready"): "health_ready",
    ("get", "/holidays"): "list_holidays",
    ("get", "/knowledge/answers/{answer_id}"): "get_answer",
    ("post", "/knowledge/answers/{answer_id}/feedback"): "give_answer_feedback",
    ("post", "/knowledge/ask"): "ask_policies",
    ("get", "/knowledge/documents"): "list_documents",
    ("post", "/knowledge/documents"): "create_document",
    ("get", "/knowledge/documents/{document_id}"): "get_document",
    ("patch", "/knowledge/documents/{document_id}"): "update_document",
    ("post", "/knowledge/documents/{document_id}/archive"): "archive_document",
    ("post", "/knowledge/documents/{document_id}/versions"): "upload_document_version",
    ("get", "/knowledge/search"): "search_policies",
    ("delete", "/knowledge/versions/{version_id}"): "discard_document_version",
    ("get", "/knowledge/versions/{version_id}"): "get_document_version",
    ("get", "/knowledge/versions/{version_id}/chunks"): "list_version_chunks",
    ("get", "/knowledge/versions/{version_id}/content"): "get_version_content",
    ("get", "/knowledge/versions/{version_id}/file"): "download_version_file",
    ("post", "/knowledge/versions/{version_id}/publish"): "publish_document_version",
    ("post", "/leave/adjustments"): "adjust_leave_balance",
    ("get", "/leave/balances"): "get_leave_balances",
    ("get", "/leave/calendar"): "get_leave_calendar",
    ("get", "/leave/ledger"): "list_leave_ledger",
    ("get", "/leave/requests"): "list_leave_requests",
    ("post", "/leave/requests"): "create_leave_request",
    ("post", "/leave/requests/preview"): "preview_leave_request",
    ("get", "/leave/requests/{request_id}"): "get_leave_request",
    ("post", "/leave/requests/{request_id}/cancel"): "cancel_leave_request",
    ("post", "/leave/requests/{request_id}/withdraw"): "withdraw_leave_request",
    ("get", "/leave/types"): "list_leave_types",
    ("post", "/leave/types"): "create_leave_type",
    ("patch", "/leave/types/{leave_type_id}"): "update_leave_type",
    ("get", "/locations"): "list_locations",
    ("post", "/locations"): "create_location",
    ("get", "/me/bank-account-changes"): "list_my_bank_changes",
    ("post", "/me/bank-account-changes"): "request_bank_change",
    ("post", "/me/bank-account-changes/{change_id}/cancel"): "cancel_bank_change",
    ("get", "/me/mcp"): "get_mcp_connection",
    ("get", "/me/mcp/activity"): "list_mcp_activity",
    ("patch", "/me/private"): "update_my_private",
    ("get", "/me/tokens"): "list_access_tokens",
    ("post", "/me/tokens"): "create_access_token",
    ("delete", "/me/tokens/{token_id}"): "revoke_access_token",
    ("get", "/meta"): "get_meta",
    ("get", "/notifications"): "list_notifications",
    ("get", "/notifications/preferences"): "get_notification_preferences",
    ("put", "/notifications/preferences"): "update_notification_preferences",
    ("post", "/notifications/read-all"): "read_all_notifications",
    ("post", "/notifications/{notification_id}/read"): "read_notification",
    ("get", "/onboarding/checklists"): "list_checklists",
    ("get", "/onboarding/checklists/{checklist_id}"): "get_checklist",
    ("get", "/onboarding/tasks"): "list_my_tasks",
    ("post", "/onboarding/tasks/{task_id}/complete"): "complete_task",
    ("post", "/onboarding/tasks/{task_id}/reopen"): "reopen_task",
    ("post", "/onboarding/tasks/{task_id}/skip"): "skip_task",
    ("delete", "/onboarding/template-tasks/{template_task_id}"): "remove_template_task",
    ("patch", "/onboarding/template-tasks/{template_task_id}"): "update_template_task",
    ("get", "/onboarding/templates"): "list_checklist_templates",
    ("post", "/onboarding/templates"): "create_checklist_template",
    ("patch", "/onboarding/templates/{template_id}"): "update_checklist_template",
    ("post", "/onboarding/templates/{template_id}/tasks"): "add_template_task",
    ("get", "/org/tree"): "get_org_tree",
    ("post", "/payroll/anomalies/accept"): "accept_payroll_anomalies",
    ("post", "/payroll/anomalies/{anomaly_id}/accept"): "accept_payroll_anomaly",
    ("get", "/payroll/rules/{fy}"): "get_payroll_rules",
    ("get", "/payroll/runs"): "list_payroll_runs",
    ("post", "/payroll/runs"): "create_payroll_run",
    ("get", "/payroll/runs/{run_id}"): "get_payroll_run",
    ("get", "/payroll/runs/{run_id}/anomalies"): "list_payroll_anomalies",
    ("post", "/payroll/runs/{run_id}/compute"): "compute_payroll_run",
    ("post", "/payroll/runs/{run_id}/finalize"): "finalize_payroll_run",
    ("post", "/payroll/runs/{run_id}/mark-paid"): "mark_payroll_run_paid",
    ("get", "/payroll/runs/{run_id}/payslips"): "list_run_payslips",
    ("post", "/payroll/runs/{run_id}/reopen"): "reopen_payroll_run",
    ("post", "/payroll/runs/{run_id}/submit-review"): "submit_payroll_run",
    ("get", "/payroll/runs/{run_id}/summary"): "get_payroll_run_summary",
    ("get", "/payroll/structures"): "list_salary_structures",
    ("post", "/payroll/structures"): "create_salary_structure",
    ("patch", "/payroll/structures/{structure_id}"): "update_salary_structure",
    ("get", "/payslips"): "list_payslips",
    ("get", "/payslips/{payslip_id}"): "get_payslip",
    ("get", "/people"): "list_people",
    ("post", "/people"): "create_employee",
    ("get", "/people/{employee_id}"): "get_employee",
    ("patch", "/people/{employee_id}"): "update_employee",
    ("get", "/people/{employee_id}/compensation"): "list_compensation",
    ("post", "/people/{employee_id}/compensation"): "create_compensation",
    ("post", "/people/{employee_id}/exit"): "exit_employee",
    ("get", "/people/{employee_id}/private"): "get_employee_private",
    ("get", "/people/{employee_id}/timeline"): "get_employee_timeline",
    ("post", "/people/{employee_id}/transfer"): "transfer_employee",
    ("get", "/performance/cycles"): "list_review_cycles",
    ("post", "/performance/cycles"): "create_review_cycle",
    ("patch", "/performance/cycles/{cycle_id}"): "update_review_cycle",
    ("post", "/performance/cycles/{cycle_id}/activate"): "activate_review_cycle",
    ("post", "/performance/cycles/{cycle_id}/close"): "close_review_cycle",
    ("get", "/performance/cycles/{cycle_id}/reviews"): "list_reviews",
    ("get", "/performance/goals"): "list_goals",
    ("post", "/performance/goals"): "create_goal",
    ("get", "/performance/goals/{goal_id}"): "get_goal",
    ("patch", "/performance/goals/{goal_id}"): "update_goal",
    ("post", "/performance/goals/{goal_id}/key-results"): "create_key_result",
    ("patch", "/performance/key-results/{key_result_id}"): "update_key_result",
    ("get", "/performance/ninebox"): "get_ninebox",
    ("put", "/performance/ninebox/{cycle_id}/{employee_id}"): "place_on_ninebox",
    ("get", "/performance/reviews/{review_id}"): "get_review",
    ("post", "/performance/reviews/{review_id}/manager"): "submit_manager_review",
    ("post", "/performance/reviews/{review_id}/self"): "submit_self_review",
    ("get", "/recruiting/applications/{application_id}"): "get_application",
    ("post", "/recruiting/applications/{application_id}/hire"): "hire_candidate",
    ("get", "/recruiting/applications/{application_id}/hire-preview"): "preview_hire",
    ("get", "/recruiting/applications/{application_id}/interviews"): "list_application_interviews",
    ("post", "/recruiting/applications/{application_id}/interviews"): "schedule_interview",
    ("post", "/recruiting/applications/{application_id}/move"): "move_application",
    ("get", "/recruiting/applications/{application_id}/resume"): "get_resume",
    ("put", "/recruiting/applications/{application_id}/resume"): "upload_resume",
    ("get", "/recruiting/applications/{application_id}/resume/file"): "download_resume",
    ("get", "/recruiting/applications/{application_id}/scorecards"): "list_scorecards",
    ("get", "/recruiting/applications/{application_id}/screening"): "get_application_screening",
    ("get", "/recruiting/applications/{application_id}/timeline"): "get_application_timeline",
    ("patch", "/recruiting/candidates/{candidate_id}"): "update_candidate",
    ("get", "/recruiting/fairness-audits/{audit_id}"): "get_fairness_audit",
    ("get", "/recruiting/interviews"): "list_interviews",
    ("get", "/recruiting/interviews/{interview_id}"): "get_interview",
    ("patch", "/recruiting/interviews/{interview_id}"): "reschedule_interview",
    ("post", "/recruiting/interviews/{interview_id}/cancel"): "cancel_interview",
    ("post", "/recruiting/interviews/{interview_id}/scorecards"): "submit_scorecard",
    ("get", "/recruiting/offer-templates"): "list_offer_templates",
    ("get", "/recruiting/offers"): "list_offers",
    ("post", "/recruiting/offers"): "create_offer",
    ("get", "/recruiting/offers/{offer_id}"): "get_offer",
    ("patch", "/recruiting/offers/{offer_id}"): "update_offer",
    ("post", "/recruiting/offers/{offer_id}/accept"): "accept_offer",
    ("post", "/recruiting/offers/{offer_id}/decline"): "decline_offer",
    ("post", "/recruiting/offers/{offer_id}/send"): "send_offer",
    ("post", "/recruiting/offers/{offer_id}/withdraw"): "withdraw_offer",
    ("get", "/recruiting/requisitions"): "list_requisitions",
    ("post", "/recruiting/requisitions"): "create_requisition",
    ("delete", "/recruiting/requisitions/{requisition_id}"): "delete_requisition",
    ("get", "/recruiting/requisitions/{requisition_id}"): "get_requisition",
    ("patch", "/recruiting/requisitions/{requisition_id}"): "update_requisition",
    ("post", "/recruiting/requisitions/{requisition_id}/applications"): "add_application",
    ("post", "/recruiting/requisitions/{requisition_id}/close"): "close_requisition",
    ("get", "/recruiting/requisitions/{requisition_id}/fairness-audits"): "list_fairness_audits",
    ("post", "/recruiting/requisitions/{requisition_id}/fairness-audits"): "start_fairness_audit",
    ("post", "/recruiting/requisitions/{requisition_id}/hold"): "hold_requisition",
    ("get", "/recruiting/requisitions/{requisition_id}/pipeline"): "get_pipeline",
    ("post", "/recruiting/requisitions/{requisition_id}/reopen"): "reopen_requisition",
    ("get", "/recruiting/requisitions/{requisition_id}/rubric"): "get_rubric",
    ("post", "/recruiting/requisitions/{requisition_id}/rubric"): "create_rubric",
    ("post", "/recruiting/requisitions/{requisition_id}/rubric/draft"): "draft_rubric",
    ("put", "/recruiting/requisitions/{requisition_id}/screening-settings"): (
        "update_screening_settings"
    ),
    ("get", "/recruiting/requisitions/{requisition_id}/screenings"): "list_screenings",
    ("post", "/recruiting/requisitions/{requisition_id}/screenings"): "start_screening",
    ("post", "/recruiting/requisitions/{requisition_id}/submit"): "submit_requisition",
    ("post", "/recruiting/requisitions/{requisition_id}/withdraw"): "withdraw_requisition",
    ("put", "/recruiting/rubrics/{rubric_id}"): "update_rubric",
    ("post", "/recruiting/rubrics/{rubric_id}/submit"): "submit_rubric",
    ("get", "/recruiting/screening-batches/{batch_id}"): "get_screening_batch",
    ("get", "/recruiting/screenings/{screening_id}"): "get_screening",
    ("get", "/stream"): "stream_events",
}
# Signing in, refreshing and signing out work without an access token.
PUBLIC_OPERATIONS = {
    "apply_for_job",
    "get_career_job",
    "get_meta",
    "health_live",
    "health_ready",
    "list_career_jobs",
    "list_personas",
    "login",
    "logout",
    "persona_login",
    "refresh_tokens",
}


class Recorder:
    """Stands in for a function and remembers how it was called."""

    def __init__(self, result: Any = None) -> None:
        self.calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        self._result = result

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.calls.append((args, kwargs))
        return self._result


class AsyncRecorder(Recorder):
    """Stands in for a coroutine function and remembers how it was called."""

    async def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return super().__call__(*args, **kwargs)


class Failing:
    """Stands in for a coroutine function that raises."""

    def __init__(self, error: Exception) -> None:
        self._error = error

    async def __call__(self, *_args: Any, **_kwargs: Any) -> Any:
        raise self._error


class Terminal:
    """Standard input attached to a terminal."""

    def isatty(self) -> bool:
        return True


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def preflight_forbidden(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail the test, rather than connect anywhere, if the command reaches the preflight."""

    def refuse(_url: str) -> PreflightReport:
        pytest.fail("the preflight must not run in this test")

    monkeypatch.setattr(cli, "run_preflight", refuse)


def postgres_url() -> str:
    return f"postgresql://verve:{secrets.token_hex(8)}@db.example.com:5432/verve"


def test_openapi_writes_the_client_schema(runner: CliRunner, tmp_path: Path) -> None:
    output = tmp_path / "openapi.json"

    result = runner.invoke(cli.app, ["openapi", "--output", str(output)])

    assert result.exit_code == 0, result.output
    assert f"Wrote {output}" in plain(result.output)
    text = output.read_text(encoding="utf-8")
    schema = json.loads(text)
    assert text == json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    assert schema["servers"] == [{"url": "/api/proxy"}]
    assert set(schema["components"]["schemas"]) == CLIENT_COMPONENTS
    operations = {
        (method, path): operation
        for path, item in schema["paths"].items()
        for method, operation in item.items()
    }
    assert {key: op["operationId"] for key, op in operations.items()} == CLIENT_OPERATIONS
    for operation in operations.values():
        signed_in = operation["operationId"] not in PUBLIC_OPERATIONS
        assert ("security" in operation) is signed_in, operation["operationId"]


def test_openapi_output_is_stable(runner: CliRunner, tmp_path: Path) -> None:
    first, second = tmp_path / "first.json", tmp_path / "second.json"

    runner.invoke(cli.app, ["openapi", "--output", str(first)])
    runner.invoke(cli.app, ["openapi", "--output", str(second)])

    assert first.read_bytes() == second.read_bytes()


def test_openapi_defaults_to_the_web_clients_folder(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(cli.app, ["openapi"])

    assert result.exit_code == 0, result.output
    assert (tmp_path / "frontend" / "src" / "lib" / "api" / "openapi.json").is_file()


def test_serve_runs_the_app_factory_with_uvicorn(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = Recorder()
    monkeypatch.setattr(cli.uvicorn, "run", run)

    result = runner.invoke(cli.app, ["serve"], env={"WEB_CONCURRENCY": "3"})

    assert result.exit_code == 0, result.output
    ((args, kwargs),) = run.calls
    assert args == ("verve.main:create_app",)
    assert ipaddress.ip_address(kwargs.pop("host")).is_unspecified
    assert kwargs == {
        "factory": True,
        "port": 8000,
        "reload": False,
        "workers": 3,
        "server_header": False,
        "access_log": False,
        "log_config": None,
    }


def test_serve_takes_host_port_and_reload(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = Recorder()
    monkeypatch.setattr(cli.uvicorn, "run", run)

    result = runner.invoke(cli.app, ["serve", "--host", "127.0.0.1", "--port", "9000", "--reload"])

    assert result.exit_code == 0, result.output
    ((_, kwargs),) = run.calls
    assert (kwargs["host"], kwargs["port"], kwargs["reload"]) == ("127.0.0.1", 9000, True)


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({"APP_PROFILE": "prod"}, "settings: Value error, DATABASE_URL is required"),
        ({"WEB_CONCURRENCY": "0"}, "WEB_CONCURRENCY: Input should be greater than or equal to 1"),
        ({"APP_PROFILE": "test"}, "APP_ANCHOR_DATE is required"),
    ],
)
def test_serve_refuses_invalid_settings(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, env: dict[str, str], message: str
) -> None:
    run = Recorder()
    monkeypatch.setattr(cli.uvicorn, "run", run)

    result = runner.invoke(cli.app, ["serve"], env=env)

    assert result.exit_code == 2
    assert message in plain(result.stderr)
    assert not run.calls


def test_worker_runs_the_jobs_with_the_worker_settings(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_worker = AsyncRecorder()
    monkeypatch.setattr(cli, "run_worker", run_worker)
    url = postgres_url()

    result = runner.invoke(
        cli.app, ["worker"], env={"DATABASE_URL": url, "WORKER_CONCURRENCY": "4"}
    )

    assert result.exit_code == 0, result.output
    (((settings,), _),) = run_worker.calls
    assert settings.worker_concurrency == 4
    assert settings.direct_url == url
    assert url not in plain(result.output)


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({}, "DATABASE_URL: Field required"),
        (
            {
                "DATABASE_URL": "postgresql://verve:x@db.example.com/verve",
                "WORKER_CONCURRENCY": "0",
            },
            "WORKER_CONCURRENCY: Input should be greater than or equal to 1",
        ),
    ],
)
def test_worker_refuses_invalid_settings(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, env: dict[str, str], message: str
) -> None:
    run_worker = AsyncRecorder()
    monkeypatch.setattr(cli, "run_worker", run_worker)

    result = runner.invoke(cli.app, ["worker"], env=env)

    assert result.exit_code == 2
    assert message in plain(result.stderr)
    assert not run_worker.calls


def test_worker_exits_with_an_error_when_it_must_not_start(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    message = "The database of DATABASE_URL cannot be reached."
    monkeypatch.setattr(cli, "run_worker", Failing(WorkerStartupError(message)))
    url = postgres_url()

    result = runner.invoke(cli.app, ["worker"], env={"DATABASE_URL": url})

    assert result.exit_code == 1
    assert message in plain(result.stderr)
    assert url not in plain(result.output)


def test_migrate_upgrades_the_owners_database(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_migrations = Recorder()
    monkeypatch.setattr(cli, "run_migrations", run_migrations)
    url = postgres_url()

    result = runner.invoke(cli.app, ["migrate"], env={"DATABASE_URL_DIRECT": url})

    assert result.exit_code == 0, result.output
    assert run_migrations.calls == [((url,), {})]
    assert "The database is at the latest migration, 0040." in plain(result.stdout)


def test_migrate_needs_the_owner_url(runner: CliRunner) -> None:
    result = runner.invoke(cli.app, ["migrate"])

    assert result.exit_code == 2
    assert "DATABASE_URL_DIRECT: Field required" in plain(result.stderr)


def test_bootstrap_sets_up_roles_with_the_admin_url(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    bootstrap = Recorder()
    monkeypatch.setattr(cli, "bootstrap", bootstrap)
    env = {
        "DATABASE_ADMIN_URL": postgres_url(),
        "VERVE_OWNER_PASSWORD": secrets.token_urlsafe(16),
        "VERVE_APP_PASSWORD": secrets.token_urlsafe(16),
    }

    result = runner.invoke(cli.app, ["db", "bootstrap"], env=env)

    assert result.exit_code == 0, result.output
    expected = (env["DATABASE_ADMIN_URL"], env["VERVE_OWNER_PASSWORD"], env["VERVE_APP_PASSWORD"])
    assert bootstrap.calls == [(expected, {})]
    assert "Roles, extensions and grants are in place." in plain(result.stdout)
    assert env["VERVE_APP_PASSWORD"] not in plain(result.output)


def test_bootstrap_names_every_missing_variable(runner: CliRunner) -> None:
    result = runner.invoke(cli.app, ["db", "bootstrap"])

    assert result.exit_code == 2
    for name in ("DATABASE_ADMIN_URL", "VERVE_OWNER_PASSWORD", "VERVE_APP_PASSWORD"):
        assert f"{name}: Field required" in plain(result.stderr)


@pytest.mark.usefixtures("preflight_forbidden")
@pytest.mark.parametrize(
    ("args", "variable"),
    [
        ([], "NEON_PREFLIGHT_URL"),
        (["--url-env", "VERVE_TEST_PREFLIGHT_URL"], "VERVE_TEST_PREFLIGHT_URL"),
    ],
)
def test_preflight_needs_the_url_variable(
    runner: CliRunner, args: list[str], variable: str
) -> None:
    result = runner.invoke(cli.app, ["db", "preflight", *args])

    assert result.exit_code == 2
    assert f"Set {variable} to the admin URL of the database to check." in plain(result.stderr)


@pytest.mark.parametrize(("ok", "exit_code"), [(True, 0), (False, 1)])
def test_preflight_prints_each_check(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, ok: bool, exit_code: int
) -> None:
    report = PreflightReport(
        (
            PreflightCheck("server version", ok=True, detail="PostgreSQL 18.1"),
            PreflightCheck("pgvector", ok=ok, detail="vector 0.8.1"),
        )
    )
    run_preflight = Recorder(report)
    monkeypatch.setattr(cli, "run_preflight", run_preflight)
    url = postgres_url()

    result = runner.invoke(
        cli.app,
        ["db", "preflight", "--url-env", "VERVE_TEST_PREFLIGHT_URL"],
        env={"VERVE_TEST_PREFLIGHT_URL": url},
    )

    assert result.exit_code == exit_code
    assert run_preflight.calls == [((url,), {})]
    lines = plain(result.stdout).splitlines()
    assert lines[0] == "ok    server version: PostgreSQL 18.1"
    assert lines[1] == f"{'ok  ' if ok else 'FAIL'}  pgvector: vector 0.8.1"
    assert url not in plain(result.output)


def check_rules(runner: CliRunner, *options: str, **env: str) -> tuple[int, str, str]:
    """Run `verve payroll check-rules`; return its exit code, output and errors, uncoloured."""
    result = runner.invoke(cli.app, ["payroll", "check-rules", *options], env=env)
    return result.exit_code, plain(result.stdout), plain(result.stderr)


class FakeBook:
    """A rules book as the command reads it: the years it covers, and each year's version."""

    def __init__(self, versions: dict[str, str]) -> None:
        self.versions = versions

    @property
    def years(self) -> tuple[str, ...]:
        return tuple(sorted(self.versions))

    def get(self, fy: str) -> Any:
        return SimpleNamespace(version=self.versions[fy]) if fy in self.versions else None


def fake_rules(
    monkeypatch: pytest.MonkeyPatch, problems: list[str], versions: dict[str, str]
) -> list[Path]:
    """Have the rules check find `problems` and the load `versions`; return the folders read."""
    read: list[Path] = []

    def check_rules_dir(folder: Path) -> list[str]:
        read.append(folder)
        return problems

    def load_rules_dir(folder: Path) -> FakeBook:
        read.append(folder)
        return FakeBook(versions)

    monkeypatch.setattr(cli, "check_rules_dir", check_rules_dir)
    monkeypatch.setattr(cli, "load_rules_dir", load_rules_dir)
    return read


def test_check_rules_says_when_a_folder_has_no_rules_files(
    runner: CliRunner, tmp_path: Path
) -> None:
    assert check_rules(runner, "--dir", str(tmp_path)) == (
        0,
        f"{tmp_path} has no payroll rules files.\n",
        "",
    )


def test_check_rules_prints_every_problem_and_fails(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    problems = [
        "FY2026-27.yaml, line 12, tax.slabs: the slabs must be contiguous.",
        "FY2027-28.yaml, line 3, fy: 2027-28 does not match the file name.",
    ]
    read = fake_rules(monkeypatch, problems, {})

    code, output, _ = check_rules(runner, "--dir", str(tmp_path))

    assert (code, output.splitlines()) == (1, problems)
    # Nothing is loaded from a folder with problems.
    assert read == [tmp_path]


def test_check_rules_gives_the_rules_version_of_each_year(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    versions = {"2027-28": "FY2027-28+0123456789ab", "2026-27": "FY2026-27+ba9876543210"}
    read = fake_rules(monkeypatch, [], versions)

    code, output, _ = check_rules(runner, "--dir", str(tmp_path))

    assert code == 0
    assert output.splitlines() == [
        "FY 2026-27: OK, rules version FY2026-27+ba9876543210",
        "FY 2027-28: OK, rules version FY2027-28+0123456789ab",
    ]
    assert read == [tmp_path, tmp_path]


def test_check_rules_checks_the_configured_folder_by_default(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    read = fake_rules(monkeypatch, [], {})

    assert check_rules(runner, PAYROLL_RULES_DIR=str(tmp_path)) == (
        0,
        f"{tmp_path} has no payroll rules files.\n",
        "",
    )
    assert read == [tmp_path, tmp_path]


def test_check_rules_checks_the_shipped_rules_when_no_folder_is_configured(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    shipped = tmp_path / "shipped"
    shipped.mkdir()
    monkeypatch.setattr(payroll_rules, "default_rules_dir", lambda: shipped)

    assert check_rules(runner) == (0, f"{shipped} has no payroll rules files.\n", "")


@pytest.mark.parametrize(
    ("options", "env", "message"),
    [
        (("--dir", "missing"), {}, "does not exist"),
        ((), {"PAYROLL_RULES_DIR": "missing"}, "PAYROLL_RULES_DIR: Path does not point to a"),
    ],
)
def test_check_rules_refuses_a_folder_that_does_not_exist(
    runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    options: tuple[str, ...],
    env: dict[str, str],
    message: str,
) -> None:
    monkeypatch.chdir(tmp_path)

    code, output, errors = check_rules(runner, *options, **env)

    assert (code, output) == (2, "")
    assert message in " ".join(errors.split())


def test_no_arguments_shows_help(runner: CliRunner) -> None:
    result = runner.invoke(cli.app, [])

    assert "serve" in plain(result.output)
    assert "openapi" in plain(result.output)
    assert "payroll" in plain(result.output)


SEEDED = SeedResult(SeedOutcome.SEEDED, 150)


@pytest.fixture
def seed_database(monkeypatch: pytest.MonkeyPatch) -> AsyncRecorder:
    recorder = AsyncRecorder(SEEDED)
    monkeypatch.setattr(cli, "seed_database", recorder)
    return recorder


def test_seed_writes_the_company_as_the_schema_owner(
    runner: CliRunner, seed_database: AsyncRecorder
) -> None:
    url = postgres_url()
    env = {"DATABASE_URL_DIRECT": url, "VERVE_SEED_ANCHOR_DATE": "2026-06-01"}

    result = runner.invoke(cli.app, ["seed"], env=env)

    assert result.exit_code == 0, result.output
    expected = {
        "seed": 42,
        "size": 150,
        "anchor": date(2026, 6, 1),
        "if_empty": False,
        "reset": False,
    }
    ((args, kwargs),) = seed_database.calls
    assert args == (url,)
    assert isinstance(kwargs.pop("gateway"), Gateway)
    assert kwargs == expected
    assert "Seeded 150 people (seed 42, anchor date 2026-06-01)." in plain(result.stdout)
    assert url not in plain(result.output)


def test_seed_takes_its_options(runner: CliRunner, seed_database: AsyncRecorder) -> None:
    args = ["seed", "--seed", "7", "--size", "20", "--anchor-date", "2025-01-31", "--reset"]

    result = runner.invoke(cli.app, args, env={"DATABASE_URL_DIRECT": postgres_url()})

    assert result.exit_code == 0, result.output
    ((_, kwargs),) = seed_database.calls
    assert isinstance(kwargs.pop("gateway"), Gateway)
    assert kwargs == {
        "seed": 7,
        "size": 20,
        "anchor": date(2025, 1, 31),
        "if_empty": False,
        "reset": True,
    }


def test_seed_anchors_a_frozen_clock_at_its_anchor_date(
    runner: CliRunner, seed_database: AsyncRecorder
) -> None:
    env = {
        "DATABASE_URL_DIRECT": postgres_url(),
        "APP_PROFILE": "test",
        "APP_ANCHOR_DATE": "2026-03-15",
    }

    result = runner.invoke(cli.app, ["seed"], env=env)

    assert result.exit_code == 0, result.output
    ((_, kwargs),) = seed_database.calls
    assert kwargs["anchor"] == date(2026, 3, 15)


def test_seed_if_empty_reports_a_skipped_database(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_database = AsyncRecorder(SeedResult(SeedOutcome.SKIPPED, 0))
    monkeypatch.setattr(cli, "seed_database", seed_database)

    result = runner.invoke(
        cli.app, ["seed", "--if-empty"], env={"DATABASE_URL_DIRECT": postgres_url()}
    )

    assert result.exit_code == 0, result.output
    assert seed_database.calls[0][1]["if_empty"] is True
    assert "The database already has data; nothing was seeded." in plain(result.stdout)


def test_seed_if_empty_reports_the_parts_it_added(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    added = SeedResult(SeedOutcome.SEEDED, 150, (SeedPart.TIME_AND_LEAVE,))
    monkeypatch.setattr(cli, "seed_database", AsyncRecorder(added))
    env = {"DATABASE_URL_DIRECT": postgres_url(), "VERVE_SEED_ANCHOR_DATE": "2026-10-26"}

    result = runner.invoke(cli.app, ["seed", "--if-empty"], env=env)

    assert result.exit_code == 0, result.output
    assert "Added time-and-leave for 150 people (seed 42, anchor date 2026-10-26)." in plain(
        result.stdout
    )


def test_seed_refuses_a_database_with_data(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "seed_database", Failing(DatabaseNotEmptyError("has data")))

    result = runner.invoke(cli.app, ["seed"], env={"DATABASE_URL_DIRECT": postgres_url()})

    assert result.exit_code == 1
    assert "has data" in plain(result.stderr)


def test_seed_refuses_to_reset_a_production_database(
    runner: CliRunner, seed_database: AsyncRecorder
) -> None:
    env = {"DATABASE_URL_DIRECT": postgres_url(), "APP_PROFILE": "prod"}

    result = runner.invoke(cli.app, ["seed", "--reset"], env=env)

    assert result.exit_code == 2
    assert "refused when APP_PROFILE is prod" in plain(result.stderr)
    assert not seed_database.calls


def test_seed_still_fills_an_empty_production_database(
    runner: CliRunner, seed_database: AsyncRecorder
) -> None:
    env = {"DATABASE_URL_DIRECT": postgres_url(), "APP_PROFILE": "prod"}

    result = runner.invoke(cli.app, ["seed", "--if-empty"], env=env)

    assert result.exit_code == 0, result.output
    ((_, kwargs),) = seed_database.calls
    assert (kwargs["if_empty"], kwargs["reset"]) == (True, False)


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--if-empty", "--reset"], "Pass either --if-empty or --reset, not both."),
        (["--size", "5"], "--size"),
        (["--anchor-date", "01/06/2026"], "--anchor-date"),
    ],
)
def test_seed_refuses_invalid_options(
    runner: CliRunner, seed_database: AsyncRecorder, args: list[str], message: str
) -> None:
    result = runner.invoke(cli.app, ["seed", *args], env={"DATABASE_URL_DIRECT": postgres_url()})

    assert result.exit_code == 2
    assert message in plain(result.stderr)
    assert not seed_database.calls


def test_option_errors_read_the_same_when_the_terminal_is_coloured(
    runner: CliRunner, seed_database: AsyncRecorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    # GitHub's runners set GITHUB_ACTIONS, which makes Typer colour its messages: the same switch.
    monkeypatch.setattr(typer.rich_utils, "FORCE_TERMINAL", True)
    # A terminal with colours, as on a runner, whatever the shell running the tests says.
    terminal = {"TERM": "xterm-256color", "NO_COLOR": None}

    result = runner.invoke(
        cli.app, ["seed", "--size", "5"], env={"DATABASE_URL_DIRECT": postgres_url(), **terminal}
    )

    assert result.exit_code == 2
    assert "\x1b[" in result.stderr
    assert "--size" in plain(result.stderr)
    assert not seed_database.calls


def test_seed_needs_the_direct_url(runner: CliRunner, seed_database: AsyncRecorder) -> None:
    result = runner.invoke(cli.app, ["seed"])

    assert result.exit_code == 2
    assert "DATABASE_URL_DIRECT: Field required" in plain(result.stderr)
    assert not seed_database.calls


@pytest.fixture
def set_user_password(monkeypatch: pytest.MonkeyPatch) -> AsyncRecorder:
    recorder = AsyncRecorder(True)
    monkeypatch.setattr(cli, "set_user_password", recorder)
    return recorder


def test_set_password_reads_the_password_from_standard_input(
    runner: CliRunner, set_user_password: AsyncRecorder
) -> None:
    url = postgres_url()
    password = secrets.token_urlsafe(24)

    result = runner.invoke(
        cli.app,
        ["users", "set-password", "priya.nair@example.com"],
        input=f"{password}\n",
        env={"DATABASE_URL_DIRECT": url},
    )

    assert result.exit_code == 0, result.output
    ((args, kwargs),) = set_user_password.calls
    assert args == (url, "priya.nair@example.com", password)
    assert isinstance(kwargs["ids"], IdFactory)
    assert "Password set for priya.nair@example.com; their sessions were ended." in plain(
        result.stdout
    )
    assert password not in plain(result.output)


def test_set_password_uses_the_frozen_clock_when_time_is_frozen(
    runner: CliRunner, set_user_password: AsyncRecorder
) -> None:
    env = {
        "DATABASE_URL_DIRECT": postgres_url(),
        "APP_PROFILE": "test",
        "APP_ANCHOR_DATE": "2026-03-15",
    }

    result = runner.invoke(
        cli.app,
        ["users", "set-password", "priya.nair@example.com"],
        input=secrets.token_urlsafe(24),
        env=env,
    )

    assert result.exit_code == 0, result.output
    ((_, kwargs),) = set_user_password.calls
    assert isinstance(kwargs["clock"], FrozenClock)
    assert kwargs["clock"].today() == date(2026, 3, 15)


@pytest.mark.parametrize("length", [0, 14, 129])
def test_set_password_refuses_a_password_of_the_wrong_length(
    runner: CliRunner, set_user_password: AsyncRecorder, length: int
) -> None:
    result = runner.invoke(
        cli.app,
        ["users", "set-password", "priya.nair@example.com"],
        input="x" * length,
        env={"DATABASE_URL_DIRECT": postgres_url()},
    )

    assert result.exit_code == 2
    assert "The password must be 15 to 128 characters long." in plain(result.stderr)
    assert not set_user_password.calls


def test_set_password_fails_for_an_unknown_email(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "set_user_password", AsyncRecorder(False))

    result = runner.invoke(
        cli.app,
        ["users", "set-password", "nobody@example.com"],
        input=secrets.token_urlsafe(24),
        env={"DATABASE_URL_DIRECT": postgres_url()},
    )

    assert result.exit_code == 1
    assert "No user has the email nobody@example.com." in plain(result.stderr)


def test_set_password_needs_the_direct_url(
    runner: CliRunner, set_user_password: AsyncRecorder
) -> None:
    result = runner.invoke(
        cli.app, ["users", "set-password", "priya.nair@example.com"], input="x" * 20
    )

    assert result.exit_code == 2
    assert "DATABASE_URL_DIRECT: Field required" in plain(result.stderr)
    assert not set_user_password.calls


def prompts(monkeypatch: pytest.MonkeyPatch, *answers: str) -> list[str]:
    """Answer the hidden prompts with `answers`, and return the prompts shown."""
    shown: list[str] = []
    replies = iter(answers)

    def getpass(prompt: str) -> str:
        shown.append(prompt)
        return next(replies)

    monkeypatch.setattr(cli.sys, "stdin", Terminal())
    monkeypatch.setattr(cli.getpass, "getpass", getpass)
    return shown


def test_a_terminal_is_asked_for_the_password_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    password = secrets.token_urlsafe(24)
    shown = prompts(monkeypatch, password, password)

    assert cli.read_password() == password
    assert shown == ["New password: ", "Repeat the password: "]


def test_passwords_that_differ_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    prompts(monkeypatch, secrets.token_urlsafe(24), secrets.token_urlsafe(24))

    with pytest.raises(typer.Exit) as raised:
        cli.read_password()

    assert raised.value.exit_code == 2


def test_piped_input_keeps_inner_spaces_and_drops_the_line_end(
    runner: CliRunner, set_user_password: AsyncRecorder
) -> None:
    password = " correct horse battery staple "

    runner.invoke(
        cli.app,
        ["users", "set-password", "priya.nair@example.com"],
        input=f"{password}\r\nignored\n",
        env={"DATABASE_URL_DIRECT": postgres_url()},
    )

    ((args, _),) = set_user_password.calls
    assert args[2] == password


def test_evals_load_names_a_refused_report_and_writes_nothing(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    refused = tmp_path / "2026-12-25-rag-dev-replay-0123abcd" / "summary.json"

    async def refuse(*_args: object, **_kwargs: object) -> object:
        raise cli.ReportRefused(refused, "items is too large")

    monkeypatch.setattr(cli, "_load_reports", refuse)

    result = runner.invoke(
        cli.app, ["evals", "load", str(tmp_path)], env={"DATABASE_URL_DIRECT": postgres_url()}
    )

    assert result.exit_code == 1
    assert plain(result.stderr).strip() == f"Refused {refused}: items is too large"
    assert "Traceback" not in result.output
    assert "Loaded" not in result.output
