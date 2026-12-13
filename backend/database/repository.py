"""
Database Repository Module
Encapsulates safe, strictly parameterized relational data operations.
Every sensitive query requires an authorized scope identifier.
"""
from typing import List, Dict, Any, Optional
from datetime import datetime
from sqlalchemy.orm import Session
from sqlalchemy import func, and_, case, tuple_

from backend.database.models import (
    User, Role, Student, Faculty, Parent, GuardianLink, Department,
    Course, Enrollment, TeachingAssignment, Attendance, Mark, Fee, Timetable, AuditLog, Payroll,
    utc_now
)
from backend.core.logging import logger


class CampusRepository:

    @staticmethod
    def get_student_attendance_summary(db: Session, student_id: str) -> Dict[str, Any]:
        """
        Calculates attendance percentage and breakdown strictly for the authorized student_id.
        Parameter binding guarantees no cross-student access.
        """
        records = db.query(Attendance).filter(Attendance.student_id == student_id).all()
        if not records:
            return {
                "student_id": student_id,
                "total_sessions": 0,
                "present_count": 0,
                "attended_count": 0,
                "absent_count": 0,
                "od_count": 0,
                "attendance_percentage": 0.0,
                "course_breakdown": []
            }

        total = len(records)
        # present + absent + od == total. On-duty sessions count as attended (system rule).
        present = sum(1 for r in records if r.status == "PRESENT")
        absent = sum(1 for r in records if r.status == "ABSENT")
        od = sum(1 for r in records if r.status == "OD")
        attended = present + od
        percentage = round((attended / total) * 100, 2) if total > 0 else 0.0

        # Course-wise breakdown
        courses = db.query(
            Attendance.course_id,
            func.count(Attendance.attendance_id).label("total"),
            func.sum(case((Attendance.status.in_(["PRESENT", "OD"]), 1), else_=0)).label("attended")
        ).filter(Attendance.student_id == student_id).group_by(Attendance.course_id).all()

        titles = {c.course_id: (c.course_code, c.course_title) for c in
                  db.query(Course).filter(Course.course_id.in_([c[0] for c in courses])).all()}
        breakdown = [
            {
                "course_id": c[0],
                "course_code": titles.get(c[0], (c[0], ""))[0],
                "course_title": titles.get(c[0], ("", ""))[1],
                "total_classes": int(c[1]),
                "attended_classes": int(c[2] or 0),
                "percentage": round((int(c[2] or 0) / c[1]) * 100, 2) if c[1] > 0 else 0.0
            }
            for c in courses
        ]

        return {
            "student_id": student_id,
            "total_sessions": total,
            "present_count": present,
            "attended_count": attended,
            "absent_count": absent,
            "od_count": od,
            "attendance_percentage": percentage,
            "course_breakdown": breakdown
        }

    @staticmethod
    def get_student_marks_report(db: Session, student_id: str) -> List[Dict[str, Any]]:
        """Retrieves verified assessment marks strictly bound to student_id."""
        results = db.query(
            Mark.course_id,
            Course.course_title,
            Mark.assessment_type,
            Mark.marks_obtained,
            Mark.maximum_marks,
            Mark.academic_year
        ).join(Course, Mark.course_id == Course.course_id)\
         .filter(Mark.student_id == student_id)\
         .order_by(Mark.course_id, Mark.created_at).all()

        return [
            {
                "course_id": r[0],
                "course_title": r[1],
                "assessment": r[2],
                "assessment_type": r[2],
                "marks_obtained": float(r[3]),
                "maximum_marks": float(r[4]),
                "percentage": round((float(r[3]) / float(r[4])) * 100, 2),
                "academic_year": r[5]
            }
            for r in results
        ]

    @staticmethod
    def get_student_fees_status(db: Session, student_id: str) -> List[Dict[str, Any]]:
        """Retrieves fee invoices and payment status strictly bound to student_id."""
        fees = db.query(Fee).filter(Fee.student_id == student_id).all()
        return [
            {
                "fee_category": f.fee_category,
                "total_amount": float(f.total_amount),
                "paid_amount": float(f.paid_amount),
                "balance_due": float(f.total_amount - f.paid_amount),
                "due_date": str(f.due_date),
                "payment_status": f.payment_status
            }
            for f in fees
        ]

    @staticmethod
    def get_student_timetable(db: Session, student_id: str) -> List[Dict[str, Any]]:
        """Retrieves class timetable for courses the student is currently enrolled in."""
        enrollments = db.query(Enrollment.course_id, Enrollment.section)\
                        .filter(Enrollment.student_id == student_id, Enrollment.status == "ENROLLED").all()
        if not enrollments:
            return []

        # Only the slots of the student's OWN section in each enrolled course.
        pairs = [(e[0], e[1]) for e in enrollments]
        slots = db.query(
            Timetable.day_of_week,
            Timetable.period_start,
            Timetable.period_end,
            Timetable.classroom,
            Course.course_code,
            Course.course_title,
            Faculty.designation,
            User.full_name.label("faculty_name")
        ).join(Course, Timetable.course_id == Course.course_id)\
         .join(Faculty, Timetable.faculty_id == Faculty.faculty_id)\
         .join(User, Faculty.user_id == User.user_id)\
         .filter(tuple_(Timetable.course_id, Timetable.section).in_(pairs))\
         .order_by(Timetable.day_of_week, Timetable.period_start).all()

        return [
            {
                "day": s[0],
                "start": str(s[1]),
                "end": str(s[2]),
                "classroom": s[3],
                "course_code": s[4],
                "course_title": s[5],
                "faculty": f"{s[6]} {s[7]}"
            }
            for s in slots
        ]

    @staticmethod
    def get_guardian_linked_students(db: Session, parent_id: str) -> List[Dict[str, Any]]:
        """
        Retrieves verified active student links for a parent.
        Only returns students with status == 'ACTIVE'.
        """
        links = db.query(
            GuardianLink.student_id,
            GuardianLink.status,
            User.full_name.label("student_name"),
            Student.degree_program,
            Student.semester
        ).join(Student, GuardianLink.student_id == Student.student_id)\
         .join(User, Student.user_id == User.user_id)\
         .filter(GuardianLink.parent_id == parent_id, GuardianLink.status == "ACTIVE").all()

        return [
            {
                "student_id": l[0],
                "status": l[1],
                "student_name": l[2],
                "degree_program": l[3],
                "semester": l[4]
            }
            for l in links
        ]

    # Alias for semantic clarity
    get_guardian_linked_children = get_guardian_linked_students

    @staticmethod
    def get_faculty_assigned_roster(db: Session, faculty_id: str, course_code: str) -> List[Dict[str, Any]]:
        """
        Retrieves students enrolled in course sections assigned to the faculty member.
        Enforces teaching assignment verification before returning rosters.
        """
        # 1. Verify teaching assignment
        assignment = db.query(TeachingAssignment)\
                       .join(Course, TeachingAssignment.course_id == Course.course_id)\
                       .filter(TeachingAssignment.faculty_id == faculty_id, Course.course_code == course_code).first()
        if not assignment:
            return []

        # 2. Retrieve students enrolled in that specific course and section
        roster = db.query(
            Student.student_id,
            User.full_name,
            Enrollment.section,
            Student.semester
        ).join(User, Student.user_id == User.user_id)\
         .join(Enrollment, Student.student_id == Enrollment.student_id)\
         .filter(Enrollment.course_id == assignment.course_id, Enrollment.section == assignment.section).all()

        return [
            {
                "student_id": r[0],
                "student_name": r[1],
                "section": r[2],
                "semester": r[3]
            }
            for r in roster
        ]

    @staticmethod
    def get_faculty_course_codes(db: Session, faculty_id: str) -> List[str]:
        """Course codes this faculty member is assigned to teach (any section), sorted."""
        rows = db.query(Course.course_code).join(TeachingAssignment, TeachingAssignment.course_id == Course.course_id)\
                 .filter(TeachingAssignment.faculty_id == faculty_id).distinct().all()
        return sorted(r[0] for r in rows)

    @staticmethod
    def _faculty_section(db: Session, faculty_id: str, course_code: str):
        """The (course_id, section) this faculty member teaches for a course code/id, or None."""
        return db.query(TeachingAssignment)\
                 .join(Course, TeachingAssignment.course_id == Course.course_id)\
                 .filter(TeachingAssignment.faculty_id == faculty_id,
                         (Course.course_code == course_code) | (Course.course_id == course_code)).first()

    @staticmethod
    def get_course_marks_for_faculty(db: Session, faculty_id: str, course_code: str) -> List[Dict[str, Any]]:
        """Marks in ONE course, only for students in the section this faculty member teaches."""
        a = CampusRepository._faculty_section(db, faculty_id, course_code)
        if not a:
            return []
        rows = db.query(Mark.student_id, User.full_name, Mark.assessment_type, Mark.marks_obtained, Mark.maximum_marks)\
                 .join(Student, Mark.student_id == Student.student_id)\
                 .join(User, Student.user_id == User.user_id)\
                 .join(Enrollment, and_(Enrollment.student_id == Mark.student_id, Enrollment.course_id == Mark.course_id))\
                 .filter(Mark.course_id == a.course_id, Enrollment.section == a.section)\
                 .order_by(Mark.student_id, Mark.assessment_type).all()
        return [
            {"student_id": r[0], "student_name": r[1], "assessment_type": r[2],
             "marks_obtained": float(r[3]), "maximum_marks": float(r[4]),
             "percentage": round(float(r[3]) / float(r[4]) * 100, 2), "course_id": a.course_id, "section": a.section}
            for r in rows
        ]

    @staticmethod
    def get_course_attendance_for_faculty(db: Session, faculty_id: str, course_code: str) -> List[Dict[str, Any]]:
        """Per-student attendance in ONE course, only for the section this faculty member teaches."""
        a = CampusRepository._faculty_section(db, faculty_id, course_code)
        if not a:
            return []
        rows = db.query(
            Attendance.student_id, User.full_name,
            func.count(Attendance.attendance_id),
            func.sum(case((Attendance.status.in_(["PRESENT", "OD"]), 1), else_=0)),
        ).join(Student, Attendance.student_id == Student.student_id)\
         .join(User, Student.user_id == User.user_id)\
         .join(Enrollment, and_(Enrollment.student_id == Attendance.student_id, Enrollment.course_id == Attendance.course_id))\
         .filter(Attendance.course_id == a.course_id, Enrollment.section == a.section)\
         .group_by(Attendance.student_id, User.full_name).order_by(Attendance.student_id).all()
        return [
            {"student_id": r[0], "student_name": r[1], "total_classes": int(r[2]), "attended": int(r[3] or 0),
             "percentage": round(int(r[3] or 0) / int(r[2]) * 100, 2) if r[2] else 0.0,
             "course_id": a.course_id, "section": a.section}
            for r in rows
        ]

    @staticmethod
    def get_department_statistics(db: Session, department_id: str) -> Dict[str, Any]:
        """
        Computes aggregate department-level statistics without exposing individual student records.
        """
        student_count = db.query(func.count(Student.student_id))\
                          .filter(Student.department_id == department_id).scalar() or 0
        faculty_count = db.query(func.count(Faculty.faculty_id))\
                          .filter(Faculty.department_id == department_id).scalar() or 0
        course_count = db.query(func.count(Course.course_id))\
                         .filter(Course.department_id == department_id).scalar() or 0

        return {
            "department_id": department_id,
            "total_students": student_count,
            "total_faculty": faculty_count,
            "active_courses": course_count,
            "aggregation_type": "ANONYMIZED_SUMMARY"
        }

    @staticmethod
    def get_payroll_records(db: Session, faculty_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Retrieves payroll records, optionally filtered by faculty_id."""
        query = db.query(Payroll, Faculty).join(Faculty, Payroll.faculty_id == Faculty.faculty_id)
        if faculty_id:
            query = query.filter(Payroll.faculty_id == faculty_id)
        rows = query.order_by(Payroll.disbursed_at.desc()).all()
        return [
            {
                "payroll_id": p.payroll_id,
                "faculty_id": p.faculty_id,
                "faculty_name": f.user.full_name if f.user else p.faculty_id,
                "designation": f.designation,
                "month": p.month,
                "academic_year": p.academic_year,
                "basic_pay": float(p.basic_pay),
                "allowances": float(p.allowances),
                "deductions": float(p.deductions),
                "net_salary": float(p.net_salary),
                "payment_status": p.payment_status,
                "disbursed_at": str(p.disbursed_at)
            }
            for p, f in rows
        ]

    @staticmethod
    def get_student_profile(db: Session, student_id: str) -> Optional[Dict[str, Any]]:
        """Academic profile of ONE authorised student (no contact details)."""
        row = db.query(Student, User.full_name, Department.department_name)\
                .join(User, Student.user_id == User.user_id)\
                .join(Department, Student.department_id == Department.department_id)\
                .filter(Student.student_id == student_id).first()
        if not row:
            return None
        s, name, dept = row
        advisor = None
        if s.advisor_faculty_id:
            adv = db.query(User.full_name).join(Faculty, Faculty.user_id == User.user_id)\
                    .filter(Faculty.faculty_id == s.advisor_faculty_id).first()
            advisor = f"{adv[0]} ({s.advisor_faculty_id})" if adv else s.advisor_faculty_id
        return {"student_id": s.student_id, "name": name, "department": dept, "department_id": s.department_id,
                "degree_program": s.degree_program, "semester": s.semester, "academic_year": s.academic_year,
                "advisor": advisor}

    @staticmethod
    def get_faculty_timetable(db: Session, faculty_id: str) -> List[Dict[str, Any]]:
        """Teaching slots of ONE faculty member."""
        slots = db.query(Timetable.day_of_week, Timetable.period_start, Timetable.period_end, Timetable.classroom,
                         Timetable.section, Course.course_code, Course.course_title)\
                  .join(Course, Timetable.course_id == Course.course_id)\
                  .filter(Timetable.faculty_id == faculty_id)\
                  .order_by(Timetable.day_of_week, Timetable.period_start).all()
        return [{"day": s[0], "start": str(s[1]), "end": str(s[2]), "classroom": s[3], "section": s[4],
                 "course_code": s[5], "course_title": s[6]} for s in slots]

    @staticmethod
    def department_ids(db: Session) -> Dict[str, str]:
        """{department_id: department_name} for routing department questions."""
        return {d.department_id: d.department_name for d in db.query(Department).all()}

    @staticmethod
    def find_students_by_name(db: Session, name: str, limit: int = 5) -> List[Dict[str, Any]]:
        """Students whose full name contains `name` (target resolution). Ids and names only."""
        term = (name or "").strip()
        if len(term) < 3:
            return []
        rows = db.query(Student.student_id, User.full_name).join(User, Student.user_id == User.user_id)\
                 .filter(User.full_name.ilike(f"%{term}%")).limit(limit).all()
        return [{"student_id": r[0], "name": r[1]} for r in rows]

    @staticmethod
    def attach_evidence(db: Session, decision_id: str, evidence_ids: List[str]) -> None:
        """Records which evidence a policy decision released: an append-only, hash-chained
        audit_evidence row, mirrored onto the decision's audit row for display."""
        from backend.security import audit_integrity
        row = db.query(AuditLog).filter(AuditLog.decision_id == decision_id).first()
        if row is None:
            return
        audit_integrity.append_evidence(db, decision_id, list(evidence_ids))
        row.retrieved_evidence_ids = list(evidence_ids)
        db.commit()

    @staticmethod
    def log_audit_event(db: Session, log_data: Dict[str, Any]) -> AuditLog:
        """Persists a policy decision to audit_logs, sealed into the HMAC hash chain."""
        from backend.security import audit_integrity
        audit_integrity.ensure_schema(db.get_bind())
        entry = AuditLog(
            decision_id=log_data["decision_id"],
            user_id=log_data["user_id"],
            persona=log_data["persona"],
            requested_action=log_data["requested_action"],
            requested_resource=log_data["requested_resource"],
            target_identifier=log_data.get("target_identifier"),
            decision=log_data["decision"],
            reason_code=log_data["reason_code"],
            scope_predicate=log_data.get("scope_predicate"),
            retrieved_evidence_ids=log_data.get("retrieved_evidence_ids"),
            execution_latency_ms=log_data.get("execution_latency_ms", 0),
            # whole seconds, naive UTC: exactly what MySQL DATETIME stores, so the hash re-verifies
            timestamp=utc_now().replace(microsecond=0, tzinfo=None)
        )
        # Seal BEFORE insert: the row is written once, with its hashes (no later UPDATE),
        # so a database trigger can forbid updates to sealed rows.
        audit_integrity.seal_audit_row(db, entry)
        db.add(entry)
        db.commit()
        db.refresh(entry)
        return entry
