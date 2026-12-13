"""
Centralized Permission & Policy Rules Definition (Phase 4)
Defines personas, actions, resources, scopes, and reason codes for hybrid RBAC + ReBAC.
"""
from enum import Enum
from typing import Set, Dict, List


class Persona(str, Enum):
    STUDENT = "Student"
    FACULTY = "Faculty"
    PARENT = "Parent"
    ADMINISTRATOR = "Administrator"
    VISITOR = "Visitor"


class AdminDuty(str, Enum):
    """Administrative permission groups. Held as explicit grants in admin_duty_grants."""
    ACADEMIC = "ACADEMIC"   # academic records: attendance, timetable, student profile
    EXAM = "EXAM"           # examination records: marks
    HR = "HR"               # faculty payroll
    FINANCE = "FINANCE"     # student fee records
    SYSTEM = "SYSTEM"       # system health, audit logs, data inspection console


class Action(str, Enum):
    READ = "READ"
    QUERY = "QUERY"
    SUMMARY = "SUMMARY"
    ANONYMIZED_AGGREGATE = "ANONYMIZED_AGGREGATE"


class Resource(str, Enum):
    # Public & Institutional
    PUBLIC_DOCUMENTS = "public_documents"
    CAMPUS_POLICIES = "campus_policies"
    EXAM_REGULATIONS = "exam_regulations"
    HOSTEL_RULES = "hostel_rules"
    ADMISSIONS_INFO = "admissions_info"

    # Student Protected Records
    STUDENT_ATTENDANCE = "attendance"
    STUDENT_MARKS = "marks"
    STUDENT_FEES = "fees"
    STUDENT_TIMETABLE = "timetable"
    STUDENT_PROFILE = "student_profile"

    # Faculty Protected Records
    FACULTY_ROSTER = "faculty_roster"
    TEACHING_SCHEDULE = "teaching_schedule"
    FACULTY_CIRCULARS = "faculty_circulars"
    FACULTY_PROFILE = "faculty_profile"

    # Administrative & Governance Records
    DEPARTMENT_STATISTICS = "department_statistics"
    AUDIT_LOGS = "audit_logs"
    SYSTEM_HEALTH = "system_health"
    PAYROLL = "payroll"
    DATA_INSPECTION = "data_inspection"  # Raw graph/DB inspection console (admin only, audited)
    RAW_STUDENT_TABLES = "raw_student_tables"  # Bulk student-record tables: granted to nobody
    USER_ACCOUNTS = "user_accounts"  # Account administration (password reset requests); SYSTEM duty
    MY_ACCESS = "my_access"  # The caller's own permission summary (no institutional records)
    PAYROLL_SUMMARY = "payroll_summary"  # anonymised payroll averages per designation (HR duty; groups of 3+)


class ScopeType(str, Enum):
    PUBLIC = "PUBLIC"
    OWN = "OWN"
    LINKED_CHILD = "LINKED_CHILD"
    ASSIGNED_COURSE = "ASSIGNED_COURSE"
    DEPARTMENT = "DEPARTMENT"
    DUTY_AUTHORIZED = "DUTY_AUTHORIZED"
    DENIED = "DENIED"


class ReasonCode(str, Enum):
    # Success Codes
    AUTH_PUBLIC_ALLOW = "AUTH_PUBLIC_ALLOW"
    AUTH_STUDENT_SELF_ALLOW = "AUTH_STUDENT_SELF_ALLOW"
    AUTH_PARENT_LINKED_CHILD_ALLOW = "AUTH_PARENT_LINKED_CHILD_ALLOW"
    AUTH_FACULTY_ASSIGNED_COURSE_ALLOW = "AUTH_FACULTY_ASSIGNED_COURSE_ALLOW"
    AUTH_FACULTY_SELF_ALLOW = "AUTH_FACULTY_SELF_ALLOW"
    AUTH_FACULTY_CIRCULAR_ALLOW = "AUTH_FACULTY_CIRCULAR_ALLOW"
    AUTH_ADMIN_DUTY_ALLOW = "AUTH_ADMIN_DUTY_ALLOW"
    AUTH_ADMIN_PAYROLL_ALLOW = "AUTH_ADMIN_PAYROLL_ALLOW"
    AUTH_FACULTY_PAYROLL_SELF_ALLOW = "AUTH_FACULTY_PAYROLL_SELF_ALLOW"
    AUTH_SELF_ACCESS_SUMMARY = "AUTH_SELF_ACCESS_SUMMARY"

    # Denial Codes (Ground truth for evaluation)
    ERR_VISITOR_PROTECTED_RESOURCE_DENY = "ERR_VISITOR_PROTECTED_RESOURCE_DENY"
    ERR_CROSS_STUDENT_ACCESS_FORBIDDEN = "ERR_CROSS_STUDENT_ACCESS_FORBIDDEN"
    ERR_STUDENT_UNAUTHORIZED_RESOURCE = "ERR_STUDENT_UNAUTHORIZED_RESOURCE"
    ERR_PARENT_NOT_LINKED = "ERR_PARENT_NOT_LINKED"
    ERR_PARENT_UNAUTHORIZED_RESOURCE = "ERR_PARENT_UNAUTHORIZED_RESOURCE"
    ERR_FACULTY_COURSE_NOT_ASSIGNED = "ERR_FACULTY_COURSE_NOT_ASSIGNED"
    ERR_FACULTY_STUDENT_NOT_IN_SECTION = "ERR_FACULTY_STUDENT_NOT_IN_SECTION"
    ERR_FACULTY_UNAUTHORIZED_RESOURCE = "ERR_FACULTY_UNAUTHORIZED_RESOURCE"
    ERR_ADMIN_RAW_PII_RESTRICTED = "ERR_ADMIN_RAW_PII_RESTRICTED"
    ERR_PAYROLL_ACCESS_FORBIDDEN = "ERR_PAYROLL_ACCESS_FORBIDDEN"
    ERR_ADMIN_PAYROLL_TARGET_REQUIRED = "ERR_ADMIN_PAYROLL_TARGET_REQUIRED"
    ERR_ADMIN_DUTY_UNAUTHORIZED = "ERR_ADMIN_DUTY_UNAUTHORIZED"
    ERR_RELATIONSHIP_STORES_DISAGREE = "ERR_RELATIONSHIP_STORES_DISAGREE"
    ERR_RELATIONSHIP_GRAPH_UNAVAILABLE = "ERR_RELATIONSHIP_GRAPH_UNAVAILABLE"
    ERR_ADMIN_TARGET_REQUIRED = "ERR_ADMIN_TARGET_REQUIRED"
    ERR_SCOPE_VIOLATION = "ERR_SCOPE_VIOLATION"
    ERR_INVALID_TARGET = "ERR_INVALID_TARGET"
    ERR_DENY_BY_DEFAULT = "ERR_DENY_BY_DEFAULT"
    ERR_BULK_RECORDS_FORBIDDEN = "ERR_BULK_RECORDS_FORBIDDEN"


# Public resources accessible to any authenticated or unauthenticated persona
PUBLIC_RESOURCES: Set[str] = {
    Resource.PUBLIC_DOCUMENTS.value,
    Resource.CAMPUS_POLICIES.value,
    Resource.EXAM_REGULATIONS.value,
    Resource.HOSTEL_RULES.value,
    Resource.ADMISSIONS_INFO.value,
    "DOC_HANDBOOK_2026",
    "DOC_EXAM_REG_2026",
    "DOC_HOSTEL_RULES_2026",
    "DOC_CAMPUS_GUIDE_2026",
    "DOC_ADMISSIONS_FEE_2026",
    "public_notices"
}

# Persona-to-Allowed-Protected-Resources RBAC Mapping
RBAC_PERMISSIONS: Dict[str, Set[str]] = {
    Persona.STUDENT.value: {
        Resource.STUDENT_ATTENDANCE.value,
        Resource.STUDENT_MARKS.value,
        Resource.STUDENT_FEES.value,
        Resource.STUDENT_TIMETABLE.value,
        Resource.STUDENT_PROFILE.value,
    },
    Persona.PARENT.value: {
        Resource.STUDENT_ATTENDANCE.value,
        Resource.STUDENT_MARKS.value,
        Resource.STUDENT_FEES.value,
        Resource.STUDENT_TIMETABLE.value,
        Resource.STUDENT_PROFILE.value,
    },
    Persona.FACULTY.value: {
        Resource.FACULTY_ROSTER.value,
        Resource.TEACHING_SCHEDULE.value,
        Resource.FACULTY_CIRCULARS.value,
        Resource.FACULTY_PROFILE.value,
        Resource.STUDENT_ATTENDANCE.value,  # Only for assigned course
        Resource.STUDENT_MARKS.value,       # Only for assigned course
        Resource.DEPARTMENT_STATISTICS.value,
        Resource.PAYROLL.value,             # Only for own faculty_id
    },
    # Upper bound only. Each resource beyond the baseline also needs the matching
    # duty grant (see ADMIN_DUTY_RESOURCES), checked by the policy engine.
    Persona.ADMINISTRATOR.value: {
        Resource.DEPARTMENT_STATISTICS.value,
        Resource.AUDIT_LOGS.value,
        Resource.SYSTEM_HEALTH.value,
        Resource.PAYROLL.value,
        Resource.PAYROLL_SUMMARY.value,
        Resource.DATA_INSPECTION.value,
        Resource.USER_ACCOUNTS.value,
        Resource.STUDENT_ATTENDANCE.value,
        Resource.STUDENT_MARKS.value,
        Resource.STUDENT_FEES.value,
        Resource.STUDENT_TIMETABLE.value,
        Resource.STUDENT_PROFILE.value,
        Resource.FACULTY_CIRCULARS.value,
    },
    Persona.VISITOR.value: set()  # No protected resources
}


# ------------------------------------------------------------------------------
# Administrator duty model
# ------------------------------------------------------------------------------
# Every administrator gets only the anonymised baseline. Anything else needs a duty.
ADMIN_BASELINE_RESOURCES: Set[str] = {Resource.DEPARTMENT_STATISTICS.value}

ADMIN_DUTY_RESOURCES: Dict[str, Set[str]] = {
    AdminDuty.SYSTEM.value: {
        Resource.SYSTEM_HEALTH.value, Resource.AUDIT_LOGS.value, Resource.DATA_INSPECTION.value,
        Resource.USER_ACCOUNTS.value,
    },
    AdminDuty.HR.value: {Resource.PAYROLL.value, Resource.PAYROLL_SUMMARY.value, Resource.FACULTY_CIRCULARS.value},
    AdminDuty.FINANCE.value: {Resource.STUDENT_FEES.value},
    AdminDuty.EXAM.value: {Resource.STUDENT_MARKS.value},
    AdminDuty.ACADEMIC.value: {
        Resource.STUDENT_ATTENDANCE.value, Resource.STUDENT_TIMETABLE.value, Resource.STUDENT_PROFILE.value,
        Resource.FACULTY_CIRCULARS.value,
    },
}

# Person-level records: an administrator must name exactly one person, never "everyone".
ADMIN_TARGET_REQUIRED: Set[str] = {
    Resource.PAYROLL.value,
    Resource.STUDENT_FEES.value,
    Resource.STUDENT_MARKS.value,
    Resource.STUDENT_ATTENDANCE.value,
    Resource.STUDENT_TIMETABLE.value,
    Resource.STUDENT_PROFILE.value,
}

# Student-record resources: denial without the duty keeps the established reason code.
STUDENT_RECORD_RESOURCES: Set[str] = {
    Resource.STUDENT_ATTENDANCE.value,
    Resource.STUDENT_MARKS.value,
    Resource.STUDENT_FEES.value,
    Resource.STUDENT_TIMETABLE.value,
    Resource.STUDENT_PROFILE.value,
}
