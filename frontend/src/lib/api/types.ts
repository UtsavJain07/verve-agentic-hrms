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
