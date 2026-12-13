-- ==============================================================================
-- SRM INSTITUTE OF SCIENCE AND TECHNOLOGY
-- DEPARTMENT OF COMPUTER SCIENCE & ENGINEERING
-- PERMISSION-AWARE CAMPUS HELPDESK RELATIONAL DATABASE SCHEMA (MySQL 8.0)
-- ==============================================================================

SET FOREIGN_KEY_CHECKS = 0;

-- 1. Roles Definition
DROP TABLE IF EXISTS roles;
CREATE TABLE roles (
    role_id INT AUTO_INCREMENT PRIMARY KEY,
    role_name VARCHAR(50) NOT NULL UNIQUE,
    description VARCHAR(255) NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 2. Core Users Table
DROP TABLE IF EXISTS users;
CREATE TABLE users (
    user_id VARCHAR(50) PRIMARY KEY,
    username VARCHAR(100) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    role_id INT NOT NULL,
    email VARCHAR(150) NOT NULL UNIQUE,
    full_name VARCHAR(150) NOT NULL,
    phone_number VARCHAR(20) NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    FOREIGN KEY (role_id) REFERENCES roles(role_id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 3. Departments
DROP TABLE IF EXISTS departments;
CREATE TABLE departments (
    department_id VARCHAR(20) PRIMARY KEY,
    department_name VARCHAR(100) NOT NULL,
    building VARCHAR(50) NOT NULL,
    head_of_department VARCHAR(150) NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 4. Students Extension Table
DROP TABLE IF EXISTS students;
CREATE TABLE students (
    student_id VARCHAR(50) PRIMARY KEY,
    user_id VARCHAR(50) NOT NULL UNIQUE,
    department_id VARCHAR(20) NOT NULL,
    degree_program VARCHAR(100) NOT NULL,
    semester INT NOT NULL,
    academic_year VARCHAR(20) NOT NULL,
    admission_date DATE NOT NULL,
    advisor_faculty_id VARCHAR(50) NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
    FOREIGN KEY (department_id) REFERENCES departments(department_id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 5. Faculty Extension Table
DROP TABLE IF EXISTS faculty;
CREATE TABLE faculty (
    faculty_id VARCHAR(50) PRIMARY KEY,
    user_id VARCHAR(50) NOT NULL UNIQUE,
    department_id VARCHAR(20) NOT NULL,
    designation VARCHAR(100) NOT NULL,
    cabin_location VARCHAR(100) NOT NULL,
    specialization VARCHAR(150) NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
    FOREIGN KEY (department_id) REFERENCES departments(department_id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 6. Parents Extension Table
DROP TABLE IF EXISTS parents;
CREATE TABLE parents (
    parent_id VARCHAR(50) PRIMARY KEY,
    user_id VARCHAR(50) NOT NULL UNIQUE,
    relationship_type VARCHAR(50) NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 7. Guardian-to-Student Links (ReBAC Ground Truth)
DROP TABLE IF EXISTS guardian_links;
CREATE TABLE guardian_links (
    link_id INT AUTO_INCREMENT PRIMARY KEY,
    parent_id VARCHAR(50) NOT NULL,
    student_id VARCHAR(50) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'ACTIVE',
    verified_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_parent_student_link (parent_id, student_id),
    FOREIGN KEY (parent_id) REFERENCES parents(parent_id) ON DELETE CASCADE,
    FOREIGN KEY (student_id) REFERENCES students(student_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 8. Courses
DROP TABLE IF EXISTS courses;
CREATE TABLE courses (
    course_id VARCHAR(30) PRIMARY KEY,
    course_code VARCHAR(30) NOT NULL UNIQUE,
    course_title VARCHAR(150) NOT NULL,
    department_id VARCHAR(20) NOT NULL,
    credits INT NOT NULL DEFAULT 3,
    semester INT NOT NULL,
    syllabus_summary TEXT NULL,
    FOREIGN KEY (department_id) REFERENCES departments(department_id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 9. Student Course Enrollments
DROP TABLE IF EXISTS enrollments;
CREATE TABLE enrollments (
    enrollment_id INT AUTO_INCREMENT PRIMARY KEY,
    student_id VARCHAR(50) NOT NULL,
    course_id VARCHAR(30) NOT NULL,
    academic_year VARCHAR(20) NOT NULL,
    section VARCHAR(10) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'ENROLLED',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_enrollment (student_id, course_id, academic_year),
    INDEX idx_student_enrollment (student_id),
    FOREIGN KEY (student_id) REFERENCES students(student_id) ON DELETE CASCADE,
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 10. Faculty Teaching Assignments
DROP TABLE IF EXISTS teaching_assignments;
CREATE TABLE teaching_assignments (
    assignment_id INT AUTO_INCREMENT PRIMARY KEY,
    faculty_id VARCHAR(50) NOT NULL,
    course_id VARCHAR(30) NOT NULL,
    section VARCHAR(10) NOT NULL,
    academic_year VARCHAR(20) NOT NULL,
    semester INT NOT NULL,
    UNIQUE KEY uq_teaching_assignment (faculty_id, course_id, section, academic_year),
    INDEX idx_faculty_course (faculty_id, course_id),
    FOREIGN KEY (faculty_id) REFERENCES faculty(faculty_id) ON DELETE CASCADE,
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 11. Student Attendance Records
DROP TABLE IF EXISTS attendance;
CREATE TABLE attendance (
    attendance_id BIGINT AUTO_INCREMENT PRIMARY KEY,
    student_id VARCHAR(50) NOT NULL,
    course_id VARCHAR(30) NOT NULL,
    session_date DATE NOT NULL,
    status ENUM('PRESENT', 'ABSENT', 'OD', 'LATE') NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_attendance_lookup (student_id, course_id, session_date),
    FOREIGN KEY (student_id) REFERENCES students(student_id) ON DELETE CASCADE,
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 12. Student Marks & Assessments
DROP TABLE IF EXISTS marks;
CREATE TABLE marks (
    mark_id BIGINT AUTO_INCREMENT PRIMARY KEY,
    student_id VARCHAR(50) NOT NULL,
    course_id VARCHAR(30) NOT NULL,
    assessment_type VARCHAR(50) NOT NULL,
    marks_obtained DECIMAL(5, 2) NOT NULL,
    maximum_marks DECIMAL(5, 2) NOT NULL DEFAULT 100.00,
    academic_year VARCHAR(20) NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_student_marks_lookup (student_id, course_id),
    FOREIGN KEY (student_id) REFERENCES students(student_id) ON DELETE CASCADE,
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 13. Fee Invoices and Dues
DROP TABLE IF EXISTS fees;
CREATE TABLE fees (
    fee_id INT AUTO_INCREMENT PRIMARY KEY,
    student_id VARCHAR(50) NOT NULL,
    fee_category VARCHAR(100) NOT NULL,
    total_amount DECIMAL(10, 2) NOT NULL,
    paid_amount DECIMAL(10, 2) NOT NULL DEFAULT 0.00,
    due_date DATE NOT NULL,
    payment_status VARCHAR(20) NOT NULL,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_student_fees (student_id),
    FOREIGN KEY (student_id) REFERENCES students(student_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 14. Course Schedules & Timetables
DROP TABLE IF EXISTS timetables;
CREATE TABLE timetables (
    timetable_id INT AUTO_INCREMENT PRIMARY KEY,
    course_id VARCHAR(30) NOT NULL,
    section VARCHAR(10) NOT NULL,
    day_of_week VARCHAR(15) NOT NULL,
    period_start TIME NOT NULL,
    period_end TIME NOT NULL,
    classroom VARCHAR(50) NOT NULL,
    faculty_id VARCHAR(50) NOT NULL,
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE CASCADE,
    FOREIGN KEY (faculty_id) REFERENCES faculty(faculty_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 15. Faculty & Staff Payroll Records
DROP TABLE IF EXISTS payroll;
CREATE TABLE payroll (
    payroll_id INT AUTO_INCREMENT PRIMARY KEY,
    faculty_id VARCHAR(50) NOT NULL,
    month VARCHAR(30) NOT NULL,
    academic_year VARCHAR(20) NOT NULL,
    basic_pay DECIMAL(10,2) NOT NULL,
    allowances DECIMAL(10,2) NOT NULL DEFAULT 0.00,
    deductions DECIMAL(10,2) NOT NULL DEFAULT 0.00,
    net_salary DECIMAL(10,2) NOT NULL,
    payment_status VARCHAR(20) NOT NULL DEFAULT 'DISBURSED',
    disbursed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_faculty_payroll (faculty_id),
    FOREIGN KEY (faculty_id) REFERENCES faculty(faculty_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 16. Institutional Documents Index
DROP TABLE IF EXISTS institutional_documents;
CREATE TABLE institutional_documents (
    document_id VARCHAR(50) PRIMARY KEY,
    title VARCHAR(200) NOT NULL,
    category VARCHAR(50) NOT NULL,
    visibility VARCHAR(20) NOT NULL DEFAULT 'PUBLIC',
    effective_date DATE NOT NULL,
    file_path VARCHAR(255) NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 16. Audit & Policy Decision Logs
DROP TABLE IF EXISTS audit_logs;
CREATE TABLE audit_logs (
    audit_id BIGINT AUTO_INCREMENT PRIMARY KEY,
    decision_id VARCHAR(64) NOT NULL UNIQUE,
    user_id VARCHAR(50) NOT NULL,
    persona VARCHAR(30) NOT NULL,
    requested_action VARCHAR(50) NOT NULL,
    requested_resource VARCHAR(50) NOT NULL,
    target_identifier VARCHAR(100) NULL,
    decision ENUM('ALLOW', 'DENY') NOT NULL,
    reason_code VARCHAR(100) NOT NULL,
    scope_predicate VARCHAR(255) NULL,
    retrieved_evidence_ids JSON NULL,
    execution_latency_ms INT NOT NULL DEFAULT 0,
    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    prev_hash VARCHAR(64) NULL,  -- HMAC hash chain (backend/security/audit_integrity.py)
    row_hash VARCHAR(64) NULL,
    INDEX idx_audit_user (user_id),
    INDEX idx_audit_decision (decision),
    INDEX idx_audit_timestamp (timestamp),
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


-- ---------------------------------------------------------------------------
-- Added on the faculty-ready-completion branch (also created at runtime by
-- SQLAlchemy create_all; additive only)
-- ---------------------------------------------------------------------------
DROP TABLE IF EXISTS course_prerequisites;
CREATE TABLE course_prerequisites (
	prerequisite_id INTEGER NOT NULL AUTO_INCREMENT, 
	course_id VARCHAR(30) NOT NULL, 
	prerequisite_course_id VARCHAR(30) NOT NULL, 
	PRIMARY KEY (prerequisite_id), 
	CONSTRAINT uq_course_prereq UNIQUE (course_id, prerequisite_course_id), 
	FOREIGN KEY(course_id) REFERENCES courses (course_id), 
	FOREIGN KEY(prerequisite_course_id) REFERENCES courses (course_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

DROP TABLE IF EXISTS graph_sync_runs;
CREATE TABLE graph_sync_runs (
	run_id INTEGER NOT NULL AUTO_INCREMENT, 
	started_at DATETIME, 
	finished_at DATETIME, 
	mode VARCHAR(10) NOT NULL, 
	status VARCHAR(20) NOT NULL, 
	summary JSON, 
	error VARCHAR(255), 
	PRIMARY KEY (run_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

DROP TABLE IF EXISTS response_traces;
CREATE TABLE response_traces (
	trace_id INTEGER NOT NULL AUTO_INCREMENT, 
	decision_id VARCHAR(64) NOT NULL, 
	decision_ids JSON, 
	user_id VARCHAR(50) NOT NULL, 
	persona VARCHAR(30) NOT NULL, 
	requested_resource VARCHAR(50) NOT NULL, 
	policy_decision VARCHAR(10) NOT NULL, 
	reason_code VARCHAR(100) NOT NULL, 
	authorized_scope VARCHAR(400), 
	citation_ids JSON, 
	source_stores JSON, 
	answer_model VARCHAR(120), 
	generation_status VARCHAR(60), 
	grounding_status VARCHAR(40), 
	confidence JSON, 
	claims_total INTEGER, 
	claims_supported INTEGER, 
	latency_ms INTEGER, 
	created_at DATETIME, 
	PRIMARY KEY (trace_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

DROP TABLE IF EXISTS audit_evidence;
CREATE TABLE audit_evidence (
	evidence_row_id INTEGER NOT NULL AUTO_INCREMENT, 
	decision_id VARCHAR(64) NOT NULL, 
	evidence_ids JSON, 
	prev_hash VARCHAR(64) NOT NULL, 
	row_hash VARCHAR(64) NOT NULL, 
	created_at DATETIME, 
	PRIMARY KEY (evidence_row_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

DROP TABLE IF EXISTS audit_chain_head;
CREATE TABLE audit_chain_head (
	chain_id INTEGER NOT NULL, 
	last_hash VARCHAR(64) NOT NULL, 
	length INTEGER NOT NULL, 
	last_ref VARCHAR(64), 
	PRIMARY KEY (chain_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

DROP TABLE IF EXISTS revoked_tokens;
CREATE TABLE revoked_tokens (
	jti VARCHAR(64) NOT NULL, 
	user_id VARCHAR(50) NOT NULL, 
	expires_at DATETIME NOT NULL, 
	revoked_at DATETIME, 
	PRIMARY KEY (jti)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

DROP TABLE IF EXISTS admin_duty_grants;
CREATE TABLE admin_duty_grants (
	grant_id INTEGER NOT NULL AUTO_INCREMENT, 
	user_id VARCHAR(50) NOT NULL, 
	duty VARCHAR(30) NOT NULL, 
	granted_by VARCHAR(50), 
	granted_at DATETIME, 
	PRIMARY KEY (grant_id), 
	CONSTRAINT uq_admin_duty UNIQUE (user_id, duty), 
	FOREIGN KEY(user_id) REFERENCES users (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


SET FOREIGN_KEY_CHECKS = 1;
