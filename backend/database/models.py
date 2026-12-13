"""
SQLAlchemy Relational Database Models
Represents all 16 institutional entities for SRM Campus Helpdesk.
Fully compatible with both MySQL 8.0 and SQLite (via Integer primary key auto-generation).
"""
from datetime import datetime, date, time, timezone
from sqlalchemy import (
    Column, Integer, String, Text, Boolean, Date, Time, 
    DateTime, Numeric, ForeignKey, JSON, UniqueConstraint, Index
)
from sqlalchemy.orm import relationship
from backend.database.connection import Base


def utc_now():
    """Generates a timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


class Role(Base):
    __tablename__ = "roles"

    role_id = Column(Integer, primary_key=True, autoincrement=True)
    role_name = Column(String(50), nullable=False, unique=True)  # 'Student', 'Faculty', 'Parent', 'Administrator', 'Visitor'
    description = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=utc_now)

    users = relationship("User", back_populates="role")


class User(Base):
    __tablename__ = "users"

    user_id = Column(String(50), primary_key=True)
    username = Column(String(100), nullable=False, unique=True, index=True)
    password_hash = Column(String(255), nullable=False)
    role_id = Column(Integer, ForeignKey("roles.role_id"), nullable=False)
    email = Column(String(150), nullable=False, unique=True, index=True)
    full_name = Column(String(150), nullable=False)
    phone_number = Column(String(20), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    # Added by migration 2026_11_19_01. A token issued before password_changed_at is rejected,
    # so changing or resetting a password ends every older session.
    must_change_password = Column(Boolean, nullable=False, default=False)
    password_changed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    role = relationship("Role", back_populates="users")
    student_profile = relationship("Student", uselist=False, back_populates="user")
    faculty_profile = relationship("Faculty", uselist=False, back_populates="user")
    parent_profile = relationship("Parent", uselist=False, back_populates="user")
    audit_logs = relationship("AuditLog", back_populates="user",
                              primaryjoin="User.user_id == foreign(AuditLog.user_id)")


class Department(Base):
    __tablename__ = "departments"

    department_id = Column(String(20), primary_key=True)  # e.g., 'DEP_CSE'
    department_name = Column(String(100), nullable=False)
    building = Column(String(50), nullable=False)
    head_of_department = Column(String(150), nullable=True)
    created_at = Column(DateTime, default=utc_now)

    students = relationship("Student", back_populates="department")
    faculty_members = relationship("Faculty", back_populates="department")
    courses = relationship("Course", back_populates="department")


class Student(Base):
    __tablename__ = "students"

    student_id = Column(String(50), primary_key=True)  # Register Number: 'RA2611003010001'
    user_id = Column(String(50), ForeignKey("users.user_id"), nullable=False, unique=True)
    department_id = Column(String(20), ForeignKey("departments.department_id"), nullable=False)
    degree_program = Column(String(100), nullable=False)
    semester = Column(Integer, nullable=False)
    academic_year = Column(String(20), nullable=False)
    admission_date = Column(Date, nullable=False, default=date.today)
    advisor_faculty_id = Column(String(50), nullable=True)
    created_at = Column(DateTime, default=utc_now)

    user = relationship("User", back_populates="student_profile")
    department = relationship("Department", back_populates="students")
    guardian_links = relationship("GuardianLink", back_populates="student")
    enrollments = relationship("Enrollment", back_populates="student")
    attendance_records = relationship("Attendance", back_populates="student")
    marks_records = relationship("Mark", back_populates="student")
    fee_records = relationship("Fee", back_populates="student")


class Faculty(Base):
    __tablename__ = "faculty"

    faculty_id = Column(String(50), primary_key=True)
    user_id = Column(String(50), ForeignKey("users.user_id"), nullable=False, unique=True)
    department_id = Column(String(20), ForeignKey("departments.department_id"), nullable=False)
    designation = Column(String(100), nullable=False)  # 'Assistant Professor', 'Associate Professor', 'Professor'
    cabin_location = Column(String(100), nullable=False)
    specialization = Column(String(150), nullable=True)
    created_at = Column(DateTime, default=utc_now)

    user = relationship("User", back_populates="faculty_profile")
    department = relationship("Department", back_populates="faculty_members")
    teaching_assignments = relationship("TeachingAssignment", back_populates="faculty")
    payroll_records = relationship("Payroll", back_populates="faculty")


class Parent(Base):
    __tablename__ = "parents"

    parent_id = Column(String(50), primary_key=True)
    user_id = Column(String(50), ForeignKey("users.user_id"), nullable=False, unique=True)
    relationship_type = Column(String(50), nullable=False)  # 'Father', 'Mother', 'Legal Guardian'
    created_at = Column(DateTime, default=utc_now)

    user = relationship("User", back_populates="parent_profile")
    guardian_links = relationship("GuardianLink", back_populates="parent")


class GuardianLink(Base):
    __tablename__ = "guardian_links"

    link_id = Column(Integer, primary_key=True, autoincrement=True)
    parent_id = Column(String(50), ForeignKey("parents.parent_id"), nullable=False)
    student_id = Column(String(50), ForeignKey("students.student_id"), nullable=False)
    status = Column(String(20), nullable=False, default="ACTIVE")  # 'ACTIVE', 'REVOKED', 'PENDING'
    verified_at = Column(DateTime, default=utc_now)
    created_at = Column(DateTime, default=utc_now)

    __table_args__ = (
        UniqueConstraint("parent_id", "student_id", name="uq_parent_student_link"),
    )

    parent = relationship("Parent", back_populates="guardian_links")
    student = relationship("Student", back_populates="guardian_links")


class Course(Base):
    __tablename__ = "courses"

    course_id = Column(String(30), primary_key=True)  # e.g., '18CSE301J'
    course_code = Column(String(30), nullable=False, unique=True, index=True)
    course_title = Column(String(150), nullable=False)
    department_id = Column(String(20), ForeignKey("departments.department_id"), nullable=False)
    credits = Column(Integer, nullable=False, default=3)
    semester = Column(Integer, nullable=False)
    syllabus_summary = Column(Text, nullable=True)

    department = relationship("Department", back_populates="courses")
    enrollments = relationship("Enrollment", back_populates="course")
    teaching_assignments = relationship("TeachingAssignment", back_populates="course")
    attendance_records = relationship("Attendance", back_populates="course")
    marks_records = relationship("Mark", back_populates="course")
    timetables = relationship("Timetable", back_populates="course")


class CoursePrerequisite(Base):
    """Curriculum dependency: course_id requires prerequisite_course_id.
    System of record for the Neo4j (:Course)-[:HAS_PREREQUISITE]->(:Course) edges."""
    __tablename__ = "course_prerequisites"

    prerequisite_id = Column(Integer, primary_key=True, autoincrement=True)
    course_id = Column(String(30), ForeignKey("courses.course_id"), nullable=False, index=True)
    prerequisite_course_id = Column(String(30), ForeignKey("courses.course_id"), nullable=False)

    __table_args__ = (UniqueConstraint("course_id", "prerequisite_course_id", name="uq_course_prereq"),)


class Enrollment(Base):
    __tablename__ = "enrollments"

    enrollment_id = Column(Integer, primary_key=True, autoincrement=True)
    student_id = Column(String(50), ForeignKey("students.student_id"), nullable=False)
    course_id = Column(String(30), ForeignKey("courses.course_id"), nullable=False)
    academic_year = Column(String(20), nullable=False)
    section = Column(String(10), nullable=False)  # 'A', 'B', etc.
    status = Column(String(20), nullable=False, default="ENROLLED")
    created_at = Column(DateTime, default=utc_now)

    __table_args__ = (
        UniqueConstraint("student_id", "course_id", "academic_year", name="uq_enrollment"),
        Index("idx_student_enrollment", "student_id"),
    )

    student = relationship("Student", back_populates="enrollments")
    course = relationship("Course", back_populates="enrollments")


class TeachingAssignment(Base):
    __tablename__ = "teaching_assignments"

    assignment_id = Column(Integer, primary_key=True, autoincrement=True)
    faculty_id = Column(String(50), ForeignKey("faculty.faculty_id"), nullable=False)
    course_id = Column(String(30), ForeignKey("courses.course_id"), nullable=False)
    section = Column(String(10), nullable=False)
    academic_year = Column(String(20), nullable=False)
    semester = Column(Integer, nullable=False)

    __table_args__ = (
        UniqueConstraint("faculty_id", "course_id", "section", "academic_year", name="uq_teaching_assignment"),
        Index("idx_faculty_course", "faculty_id", "course_id"),
    )

    faculty = relationship("Faculty", back_populates="teaching_assignments")
    course = relationship("Course", back_populates="teaching_assignments")


class Attendance(Base):
    __tablename__ = "attendance"

    attendance_id = Column(Integer, primary_key=True, autoincrement=True)
    student_id = Column(String(50), ForeignKey("students.student_id"), nullable=False)
    course_id = Column(String(30), ForeignKey("courses.course_id"), nullable=False)
    session_date = Column(Date, nullable=False)
    status = Column(String(10), nullable=False)  # 'PRESENT', 'ABSENT', 'OD', 'LATE'
    created_at = Column(DateTime, default=utc_now)

    __table_args__ = (
        Index("idx_attendance_lookup", "student_id", "course_id", "session_date"),
    )

    student = relationship("Student", back_populates="attendance_records")
    course = relationship("Course", back_populates="attendance_records")


class Mark(Base):
    __tablename__ = "marks"

    mark_id = Column(Integer, primary_key=True, autoincrement=True)
    student_id = Column(String(50), ForeignKey("students.student_id"), nullable=False)
    course_id = Column(String(30), ForeignKey("courses.course_id"), nullable=False)
    assessment_type = Column(String(50), nullable=False)  # 'Cycle Test 1', 'Cycle Test 2', 'Model Exam', 'Semester Exam'
    marks_obtained = Column(Numeric(5, 2), nullable=False)
    maximum_marks = Column(Numeric(5, 2), nullable=False, default=100.00)
    academic_year = Column(String(20), nullable=False)
    created_at = Column(DateTime, default=utc_now)

    __table_args__ = (
        Index("idx_student_marks_lookup", "student_id", "course_id"),
    )

    student = relationship("Student", back_populates="marks_records")
    course = relationship("Course", back_populates="marks_records")


class Fee(Base):
    __tablename__ = "fees"

    fee_id = Column(Integer, primary_key=True, autoincrement=True)
    student_id = Column(String(50), ForeignKey("students.student_id"), nullable=False)
    fee_category = Column(String(100), nullable=False)  # 'Tuition Fee', 'Hostel Fee', 'Transport Fee'
    total_amount = Column(Numeric(10, 2), nullable=False)
    paid_amount = Column(Numeric(10, 2), nullable=False, default=0.00)
    due_date = Column(Date, nullable=False)
    payment_status = Column(String(20), nullable=False)  # 'PAID', 'PARTIALLY_PAID', 'DUE', 'OVERDUE'
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        Index("idx_student_fees", "student_id"),
    )

    student = relationship("Student", back_populates="fee_records")


class Timetable(Base):
    __tablename__ = "timetables"

    timetable_id = Column(Integer, primary_key=True, autoincrement=True)
    course_id = Column(String(30), ForeignKey("courses.course_id"), nullable=False)
    section = Column(String(10), nullable=False)
    day_of_week = Column(String(15), nullable=False)  # 'MONDAY', 'TUESDAY', etc.
    period_start = Column(Time, nullable=False)
    period_end = Column(Time, nullable=False)
    classroom = Column(String(50), nullable=False)
    faculty_id = Column(String(50), ForeignKey("faculty.faculty_id"), nullable=False)

    course = relationship("Course", back_populates="timetables")
    faculty = relationship("Faculty")


class Payroll(Base):
    __tablename__ = "payroll"

    payroll_id = Column(Integer, primary_key=True, autoincrement=True)
    faculty_id = Column(String(50), ForeignKey("faculty.faculty_id"), nullable=False)
    month = Column(String(30), nullable=False)
    academic_year = Column(String(20), nullable=False)
    basic_pay = Column(Numeric(10, 2), nullable=False)
    allowances = Column(Numeric(10, 2), nullable=False, default=0.00)
    deductions = Column(Numeric(10, 2), nullable=False, default=0.00)
    net_salary = Column(Numeric(10, 2), nullable=False)
    payment_status = Column(String(20), nullable=False, default="DISBURSED")
    disbursed_at = Column(DateTime, default=utc_now)

    __table_args__ = (
        Index("idx_faculty_payroll", "faculty_id"),
    )

    faculty = relationship("Faculty", back_populates="payroll_records")


class InstitutionalDocument(Base):
    __tablename__ = "institutional_documents"

    document_id = Column(String(50), primary_key=True)
    title = Column(String(200), nullable=False)
    category = Column(String(50), nullable=False)  # 'HANDBOOK', 'EXAM_REGULATION', 'HOSTEL', 'CIRCULAR'
    visibility = Column(String(20), nullable=False, default="PUBLIC")  # 'PUBLIC', 'STUDENT_ONLY', 'FACULTY_ONLY', 'ADMIN_ONLY'
    effective_date = Column(Date, nullable=False)
    file_path = Column(String(255), nullable=False)
    created_at = Column(DateTime, default=utc_now)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    audit_id = Column(Integer, primary_key=True, autoincrement=True)
    decision_id = Column(String(64), nullable=False, unique=True, index=True)
    # No foreign key: guest (Visitor) sessions have no users row but their decisions must be
    # audited too (migration 2026_11_19_03 dropped the old constraint).
    user_id = Column(String(50), nullable=False, index=True)
    persona = Column(String(30), nullable=False)
    requested_action = Column(String(50), nullable=False)
    requested_resource = Column(String(50), nullable=False)
    target_identifier = Column(String(100), nullable=True)
    decision = Column(String(10), nullable=False)  # 'ALLOW', 'DENY'
    reason_code = Column(String(100), nullable=False)
    scope_predicate = Column(String(255), nullable=True)
    retrieved_evidence_ids = Column(JSON, nullable=True)
    execution_latency_ms = Column(Integer, nullable=False, default=0)
    timestamp = Column(DateTime, default=utc_now, index=True)
    # HMAC hash chain (backend/security/audit_integrity.py)
    prev_hash = Column(String(64), nullable=True)
    row_hash = Column(String(64), nullable=True)

    user = relationship("User", back_populates="audit_logs",
                        primaryjoin="foreign(AuditLog.user_id) == User.user_id")


class AdminDutyGrant(Base):
    """
    Fine-grained administrator responsibilities (duty-based access).
    The 'Administrator' persona alone grants no sensitive access; each sensitive
    resource needs an explicit grant here (e.g. HR -> payroll). Read by the policy
    engine on every decision, so revoking a row takes effect immediately.
    """
    __tablename__ = "admin_duty_grants"

    grant_id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String(50), ForeignKey("users.user_id"), nullable=False, index=True)
    duty = Column(String(30), nullable=False)  # ACADEMIC, EXAM, HR, FINANCE, SYSTEM
    granted_by = Column(String(50), nullable=True)
    granted_at = Column(DateTime, default=utc_now)

    __table_args__ = (
        UniqueConstraint("user_id", "duty", name="uq_admin_duty"),
    )


class GraphSyncRun(Base):
    """One MySQL -> Neo4j synchronisation run (dry run or applied) and its outcome."""
    __tablename__ = "graph_sync_runs"

    run_id = Column(Integer, primary_key=True, autoincrement=True)
    started_at = Column(DateTime, default=utc_now, index=True)
    finished_at = Column(DateTime, nullable=True)
    mode = Column(String(10), nullable=False)          # DRY_RUN | APPLY
    status = Column(String(20), nullable=False)        # SUCCESS | FAILED | IN_SYNC
    summary = Column(JSON, nullable=True)              # per-entity created / updated / removed counts
    error = Column(String(255), nullable=True)


class ResponseTrace(Base):
    """Explainability trace of one answered request (no answer text, no record content).
    Written for every chat response; read by the governance dashboard."""
    __tablename__ = "response_traces"

    trace_id = Column(Integer, primary_key=True, autoincrement=True)
    decision_id = Column(String(64), nullable=False, index=True)
    decision_ids = Column(JSON, nullable=True)
    user_id = Column(String(50), nullable=False, index=True)
    persona = Column(String(30), nullable=False, index=True)
    requested_resource = Column(String(50), nullable=False)
    policy_decision = Column(String(10), nullable=False)
    reason_code = Column(String(100), nullable=False)
    authorized_scope = Column(String(400), nullable=True)
    citation_ids = Column(JSON, nullable=True)
    source_stores = Column(JSON, nullable=True)
    answer_model = Column(String(120), nullable=True)
    generation_status = Column(String(60), nullable=True)
    grounding_status = Column(String(40), nullable=True)
    confidence = Column(JSON, nullable=True)
    claims_total = Column(Integer, default=0)
    claims_supported = Column(Integer, default=0)
    latency_ms = Column(Integer, default=0)
    created_at = Column(DateTime, default=utc_now, index=True)


class AuditEvidence(Base):
    """Append-only, hash-chained record of the evidence ids a decision released."""
    __tablename__ = "audit_evidence"

    evidence_row_id = Column(Integer, primary_key=True, autoincrement=True)
    decision_id = Column(String(64), nullable=False, index=True)
    evidence_ids = Column(JSON, nullable=True)
    prev_hash = Column(String(64), nullable=False)
    row_hash = Column(String(64), nullable=False)
    created_at = Column(DateTime, default=utc_now)


class AuditChainHead(Base):
    """Current head of each audit hash chain (1 = audit_logs, 2 = audit_evidence)."""
    __tablename__ = "audit_chain_head"

    chain_id = Column(Integer, primary_key=True, autoincrement=False)
    last_hash = Column(String(64), nullable=False)
    length = Column(Integer, nullable=False, default=0)
    last_ref = Column(String(64), nullable=True)


class RevokedToken(Base):
    """JWT ids (jti) revoked by logout. Rows can be purged after expires_at."""
    __tablename__ = "revoked_tokens"

    jti = Column(String(64), primary_key=True)
    user_id = Column(String(50), nullable=False, index=True)
    expires_at = Column(DateTime, nullable=False, index=True)
    revoked_at = Column(DateTime, default=utc_now)


class SchemaMigration(Base):
    """Versioned schema migrations applied by backend.database.migrations."""
    __tablename__ = "schema_migrations"

    version = Column(String(80), primary_key=True)
    description = Column(String(255), nullable=False)
    applied_at = Column(DateTime, default=utc_now)


class PasswordResetRequest(Base):
    """A 'forgot password' request. Resolved by an Administrator with the SYSTEM duty,
    who issues a one-time temporary password (administrator-assisted reset)."""
    __tablename__ = "password_reset_requests"

    request_id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String(50), nullable=True, index=True)   # NULL when the email matched no account
    status = Column(String(20), nullable=False, default="OPEN")  # OPEN | RESOLVED | REJECTED
    requested_at = Column(DateTime, default=utc_now, index=True)
    resolved_by = Column(String(50), nullable=True)
    resolved_at = Column(DateTime, nullable=True)


class Conversation(Base):
    """A chat conversation. Private to owner_user_id (a users.user_id, or a signed guest
    session id GUEST_... for visitors). Every API call checks ownership server-side."""
    __tablename__ = "conversations"

    conversation_id = Column(String(64), primary_key=True)
    owner_user_id = Column(String(64), nullable=False, index=True)
    owner_persona = Column(String(30), nullable=False)
    title = Column(String(120), nullable=False, default="New conversation")
    title_is_custom = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, index=True)

    __table_args__ = (Index("ix_conversations_owner_updated", "owner_user_id", "updated_at"),)

    messages = relationship("ConversationMessage", back_populates="conversation",
                            cascade="all, delete-orphan", order_by="ConversationMessage.seq")


class ConversationMessage(Base):
    """One user question or assistant answer. Assistant rows keep the policy decisions that
    released the answer (authorizations) so reopening the conversation can re-check them."""
    __tablename__ = "conversation_messages"

    message_id = Column(Integer, primary_key=True, autoincrement=True)
    conversation_id = Column(String(64), ForeignKey("conversations.conversation_id", ondelete="CASCADE"),
                             nullable=False, index=True)
    seq = Column(Integer, nullable=False)
    role = Column(String(16), nullable=False)            # user | assistant
    content = Column(Text, nullable=False)
    created_at = Column(DateTime, default=utc_now)
    persona_at_time = Column(String(30), nullable=True)
    decision_id = Column(String(40), nullable=True, index=True)
    is_refusal = Column(Boolean, nullable=False, default=False)
    reason_code = Column(String(80), nullable=True)
    model_used = Column(String(120), nullable=True)
    latency_ms = Column(Integer, nullable=True)
    authorizations = Column(JSON, nullable=True)   # [{resource, action, target, decision, reason_code}]
    sources = Column(JSON, nullable=True)          # readable sources + evidence excerpts (authorised at the time)
    explanation = Column(JSON, nullable=True)      # structured explanation (identifiers and metrics)
    memory = Column(JSON, nullable=True)           # identifiers for follow-ups (never answer text)

    __table_args__ = (UniqueConstraint("conversation_id", "seq", name="uq_conversation_seq"),)

    conversation = relationship("Conversation", back_populates="messages")
