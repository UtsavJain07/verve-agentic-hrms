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
