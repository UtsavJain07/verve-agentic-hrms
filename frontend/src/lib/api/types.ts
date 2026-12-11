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
