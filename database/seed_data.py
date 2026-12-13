"""
Synthetic Institutional Data Seeder (Scaled for SRMIST KTR Campus)
Generates 220 students, 220 linked parents, 32 faculty members, 5 administrative roles,
20 courses, timetables, attendance, marks, fees, payroll, and guardian links.
Synchronously outputs knowledge/graph/init_graph.cypher so Relational and Graph stores always agree.
"""
import os
import sys
import random
from datetime import date, time, datetime, timezone, timedelta
from typing import List, Dict, Any

# Ensure workspace root is in sys.path
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from sqlalchemy.orm import Session
from sqlalchemy import text

from backend.database.connection import engine, Base, SessionLocal
from backend.database.models import (
    Role, User, Department, Student, Faculty, Parent, GuardianLink,
    Course, Enrollment, TeachingAssignment, Attendance, Mark, Fee, Timetable,
    InstitutionalDocument, Payroll, AuditLog, AdminDutyGrant, CoursePrerequisite, utc_now,
    AuditEvidence, AuditChainHead, ResponseTrace
)
from backend.security.passwords import hash_password
from backend.core.logging import logger

random.seed(42)  # Deterministic seed for 100% reproducible testing

FIRST_NAMES = [
    "Aarav", "Priya", "Rohan", "Ananya", "Vikram", "Sneha", "Aditya", "Kavya",
    "Siddharth", "Divya", "Arjun", "Pooja", "Rahul", "Deepika", "Nikhil", "Shreya",
    "Varun", "Meera", "Gautam", "Ritu", "Harish", "Swati", "Karan", "Tanvi",
    "Pranav", "Neha", "Akash", "Ishaan", "Simran", "Manish", "Anjali", "Suresh",
    "Ramesh", "Sunita", "Preeti", "Rajesh", "Kiran", "Nandini", "Vivek", "Payal",
    "Abhishek", "Bhavna", "Chirag", "Dhanush", "Esha", "Farhan", "Gayatri", "Hemant",
    "Indira", "Jatin", "Karthik", "Lavanya", "Madhav", "Naveen", "Ojas", "Pallavi",
    "Raghav", "Sanjay", "Tarun", "Urvashi", "Vidya", "Yash", "Zoya", "Ashwin"
]

LAST_NAMES = [
    "Sharma", "Patel", "Iyer", "Verma", "Reddy", "Nair", "Joshi", "Meena",
    "Menon", "Prakash", "Nambiar", "Sundaram", "Kumar", "Singh", "Gupta", "Rao",
    "Bose", "Chawla", "Deshmukh", "Hegde", "Bhat", "Kulkarni", "Pillai", "Mishra",
    "Banerjee", "Chatterjee", "Saxena", "Chauhan", "Pandey", "Tripathi", "Venkatesh",
    "Subramanian", "Swaminathan", "Narayanan", "Balakrishnan", "Krishnamurthy"
]

PARENT_FIRST_NAMES = [
    "Suresh", "Meena", "Ramesh", "Kavita", "Venkatesh", "Lakshmi", "Rajesh", "Sunita",
    "Mahesh", "Geeta", "Satish", "Anupama", "Dinesh", "Radhika", "Sridhar", "Shanthi",
    "Gopalan", "Vasantha", "Natarajan", "Usha", "Ashok", "Malathi", "Raghavan", "Rekha"
]

DEPARTMENTS_DATA = [
    {"id": "DEP_CSE", "name": "Computer Science & Engineering", "building": "Tech Park 7th Floor", "head": "Dr. E. Thenmozhiyal"},
    {"id": "DEP_ECE", "name": "Electronics & Communication Engineering", "building": "University Building 3rd Floor", "head": "Dr. B. Thirunavukkarasu"},
    {"id": "DEP_IT", "name": "Information Technology", "building": "Tech Park 6th Floor", "head": "Dr. G. Ezhilarasi"},
    {"id": "DEP_MECH", "name": "Mechanical Engineering", "building": "Basic Engineering Lab (BEL) Block", "head": "Dr. D. Jeevan Asirvatham"},
    {"id": "DEP_ADMIN", "name": "Office of University Administration & Governance", "building": "Administrative Block Ground Floor", "head": "Dr. S. Kumaresan (Registrar)"}
]

FACULTY_SEED = [
    # CSE Faculty (15)
    {"id": "FAC_CSE_101", "name": "Dr. K. Aravamudhan", "dept": "DEP_CSE", "desig": "Associate Professor", "cabin": "TP-704", "spec": "Automata & Database Systems", "basic": 115000},
    {"id": "FAC_CSE_102", "name": "Dr. S. Nivedhitha", "dept": "DEP_CSE", "desig": "Assistant Professor", "cabin": "TP-709", "spec": "Networks & Operating Systems", "basic": 85000},
    {"id": "FAC_CSE_103", "name": "Dr. E. Thenmozhiyal", "dept": "DEP_CSE", "desig": "Professor & HoD", "cabin": "TP-701", "spec": "Distributed Systems & Cloud Computing", "basic": 160000},
    {"id": "FAC_CSE_104", "name": "Dr. M. Kathiravan", "dept": "DEP_CSE", "desig": "Professor", "cabin": "TP-702", "spec": "Compiler Design & High Performance Computing", "basic": 145000},
    {"id": "FAC_CSE_105", "name": "Dr. R. Ilakkiya Mohan", "dept": "DEP_CSE", "desig": "Professor", "cabin": "TP-703", "spec": "Wireless Sensor Networks & IoT", "basic": 140000},
    {"id": "FAC_CSE_106", "name": "Dr. T. Sudharsanan", "dept": "DEP_CSE", "desig": "Associate Professor", "cabin": "TP-705", "spec": "Artificial Intelligence & Data Mining", "basic": 110000},
    {"id": "FAC_CSE_107", "name": "Dr. P. Elangovan", "dept": "DEP_CSE", "desig": "Assistant Professor", "cabin": "TP-706", "spec": "Computer Architecture & Embedded Systems", "basic": 82000},
    {"id": "FAC_CSE_108", "name": "Dr. N. Vaidehi Raman", "dept": "DEP_CSE", "desig": "Associate Professor", "cabin": "TP-707", "spec": "Deep Learning & Image Processing", "basic": 108000},
    {"id": "FAC_CSE_109", "name": "Dr. V. Anirudh Varadan", "dept": "DEP_CSE", "desig": "Assistant Professor", "cabin": "TP-708", "spec": "Cyber Security & Cryptography", "basic": 84000},
    {"id": "FAC_CSE_110", "name": "Dr. S. Hariharasudhan", "dept": "DEP_CSE", "desig": "Associate Professor", "cabin": "TP-710", "spec": "Software Engineering & Agile", "basic": 112000},
    {"id": "FAC_CSE_111", "name": "Dr. C. Mythreyi", "dept": "DEP_CSE", "desig": "Assistant Professor", "cabin": "TP-711", "spec": "Natural Language Processing", "basic": 80000},
    {"id": "FAC_CSE_112", "name": "Dr. B. Tamilarasi", "dept": "DEP_CSE", "desig": "Associate Professor", "cabin": "TP-712", "spec": "Big Data Analytics", "basic": 114000},
    {"id": "FAC_CSE_113", "name": "Dr. G. Yazhini", "dept": "DEP_CSE", "desig": "Assistant Professor", "cabin": "TP-714", "spec": "Computer Vision & AR/VR", "basic": 81000},
    {"id": "FAC_CSE_114", "name": "Dr. K. Roshini Pal", "dept": "DEP_CSE", "desig": "Associate Professor", "cabin": "TP-715", "spec": "Web Technologies & Full Stack Dev", "basic": 109000},
    {"id": "FAC_CSE_115", "name": "Dr. M. Nandakishore", "dept": "DEP_CSE", "desig": "Assistant Professor", "cabin": "TP-716", "spec": "Formal Verification & Logic", "basic": 83000},

    # ECE Faculty (7)
    {"id": "FAC_ECE_101", "name": "Dr. B. Thirunavukkarasu", "dept": "DEP_ECE", "desig": "Professor & HoD", "cabin": "UB-301", "spec": "Digital Signal Processing", "basic": 160000},
    {"id": "FAC_ECE_102", "name": "Dr. P. Kavinaya", "dept": "DEP_ECE", "desig": "Professor", "cabin": "UB-302", "spec": "VLSI Design & Nanotechnology", "basic": 142000},
    {"id": "FAC_ECE_103", "name": "Dr. Meenakshi Sundari", "dept": "DEP_ECE", "desig": "Associate Professor", "cabin": "UB-303", "spec": "Wireless Communications & 5G", "basic": 112000},
    {"id": "FAC_ECE_104", "name": "Dr. V. Abirami", "dept": "DEP_ECE", "desig": "Associate Professor", "cabin": "UB-304", "spec": "Embedded Systems & Robotics", "basic": 110000},
    {"id": "FAC_ECE_105", "name": "Dr. M. Oviya", "dept": "DEP_ECE", "desig": "Assistant Professor", "cabin": "UB-305", "spec": "Optical Communication", "basic": 82000},
    {"id": "FAC_ECE_106", "name": "Dr. J. Charulatha", "dept": "DEP_ECE", "desig": "Assistant Professor", "cabin": "UB-306", "spec": "RF and Microwave Engineering", "basic": 81000},
    {"id": "FAC_ECE_107", "name": "Dr. K. Senthamizhan", "dept": "DEP_ECE", "desig": "Associate Professor", "cabin": "UB-307", "spec": "Antenna Design & Waveguides", "basic": 108000},

    # IT Faculty (5)
    {"id": "FAC_IT_101", "name": "Dr. G. Ezhilarasi", "dept": "DEP_IT", "desig": "Professor & HoD", "cabin": "TP-601", "spec": "Semantic Web & Ontology Engineering", "basic": 155000},
    {"id": "FAC_IT_102", "name": "Dr. M. B. Pranav Iyengar", "dept": "DEP_IT", "desig": "Professor", "cabin": "TP-602", "spec": "Information Security & Cryptography", "basic": 138000},
    {"id": "FAC_IT_103", "name": "Dr. N. Mukilan", "dept": "DEP_IT", "desig": "Associate Professor", "cabin": "TP-603", "spec": "Data Science & Predictive Modeling", "basic": 111000},
    {"id": "FAC_IT_104", "name": "Dr. R. Dhayanidhi", "dept": "DEP_IT", "desig": "Assistant Professor", "cabin": "TP-604", "spec": "Cloud Infrastructure & DevOps", "basic": 83000},
    {"id": "FAC_IT_105", "name": "Dr. Poongkuzhali", "dept": "DEP_IT", "desig": "Assistant Professor", "cabin": "TP-605", "spec": "Mobile Application Security", "basic": 81000},

    # Mechanical Faculty (5)
    {"id": "FAC_MEC_101", "name": "Dr. D. Jeevan Asirvatham", "dept": "DEP_MECH", "desig": "Professor & Dean", "cabin": "BEL-101", "spec": "Robotics & Mechanism Design", "basic": 170000},
    {"id": "FAC_MEC_102", "name": "Dr. M. Vetrivendhan", "dept": "DEP_MECH", "desig": "Professor & HoD", "cabin": "BEL-102", "spec": "Thermal Energy Storage", "basic": 150000},
    {"id": "FAC_MEC_103", "name": "Dr. Anirban Mitrakar", "dept": "DEP_MECH", "desig": "Professor", "cabin": "BEL-103", "spec": "Materials Science & Metallurgy", "basic": 140000},
    {"id": "FAC_MEC_104", "name": "Dr. G. Sivaraman", "dept": "DEP_MECH", "desig": "Associate Professor", "cabin": "BEL-104", "spec": "Computational Fluid Dynamics", "basic": 112000},
    {"id": "FAC_MEC_105", "name": "Dr. S. Gowthaman", "dept": "DEP_MECH", "desig": "Assistant Professor", "cabin": "BEL-105", "spec": "Manufacturing Technology & CAD/CAM", "basic": 84000}
]

COURSES_DATA = [
    # CSE Courses
    {"id": "18CSE301J", "code": "CSE301J", "title": "Formal Language & Automata Theory", "dept": "DEP_CSE", "credits": 4, "sem": 5, "prereq": None},
    {"id": "18CSE302J", "code": "CSE302J", "title": "Database Management Systems", "dept": "DEP_CSE", "credits": 4, "sem": 5, "prereq": None},
    {"id": "18CSE303J", "code": "CSE303J", "title": "Computer Networks", "dept": "DEP_CSE", "credits": 4, "sem": 5, "prereq": "18CSE302J"},
    {"id": "18CSE304J", "code": "CSE304J", "title": "Operating Systems", "dept": "DEP_CSE", "credits": 4, "sem": 5, "prereq": "18CSE301J"},
    {"id": "18CSE305J", "code": "CSE305J", "title": "Compiler Design", "dept": "DEP_CSE", "credits": 4, "sem": 5, "prereq": "18CSE301J"},
    {"id": "18CSE306J", "code": "CSE306J", "title": "Artificial Intelligence & Machine Learning", "dept": "DEP_CSE", "credits": 4, "sem": 5, "prereq": "18CSE302J"},
    {"id": "18CSE307J", "code": "CSE307J", "title": "Web Technology & Distributed Apps", "dept": "DEP_CSE", "credits": 3, "sem": 5, "prereq": None},
    {"id": "18CSE308J", "code": "CSE308J", "title": "Cloud Computing Infrastructure", "dept": "DEP_CSE", "credits": 3, "sem": 5, "prereq": "18CSE303J"},

    # ECE Courses
    {"id": "18ECE301", "code": "ECE301", "title": "Digital Signal Processing", "dept": "DEP_ECE", "credits": 4, "sem": 5, "prereq": None},
    {"id": "18ECE302", "code": "ECE302", "title": "VLSI Design & Embedded Systems", "dept": "DEP_ECE", "credits": 4, "sem": 5, "prereq": None},
    {"id": "18ECE303", "code": "ECE303", "title": "Microprocessors & Microcontrollers", "dept": "DEP_ECE", "credits": 4, "sem": 5, "prereq": None},
    {"id": "18ECE304", "code": "ECE304", "title": "Wireless Communication & 5G Systems", "dept": "DEP_ECE", "credits": 3, "sem": 5, "prereq": "18ECE301"},

    # IT Courses
    {"id": "18ITE301", "code": "ITE301", "title": "Information Security & Cryptography", "dept": "DEP_IT", "credits": 4, "sem": 5, "prereq": None},
    {"id": "18ITE302", "code": "ITE302", "title": "Software Engineering & Agile Methodologies", "dept": "DEP_IT", "credits": 4, "sem": 5, "prereq": None},
    {"id": "18ITE303", "code": "ITE303", "title": "Data Mining & Business Intelligence", "dept": "DEP_IT", "credits": 4, "sem": 5, "prereq": None},
    {"id": "18ITE304", "code": "ITE304", "title": "Internet of Things & Edge Computing", "dept": "DEP_IT", "credits": 3, "sem": 5, "prereq": None},

    # MECH Courses
    {"id": "18MEC301", "code": "MEC301", "title": "Applied Thermodynamics", "dept": "DEP_MECH", "credits": 4, "sem": 5, "prereq": None},
    {"id": "18MEC302", "code": "MEC302", "title": "Fluid Mechanics & Machinery", "dept": "DEP_MECH", "credits": 4, "sem": 5, "prereq": None},
    {"id": "18MEC303", "code": "MEC303", "title": "Kinematics of Machinery & Dynamics", "dept": "DEP_MECH", "credits": 4, "sem": 5, "prereq": None},
    {"id": "18MEC304", "code": "MEC304", "title": "Robotics & Industrial Automation", "dept": "DEP_MECH", "credits": 3, "sem": 5, "prereq": None}
]


def seed_course_prerequisites(db: Session) -> int:
    """Idempotently stores the curriculum prerequisites (COURSES_DATA 'prereq') in MySQL.
    Returns the number of rows added. Safe to run on an existing database."""
    existing = {(r.course_id, r.prerequisite_course_id) for r in db.query(CoursePrerequisite).all()}
    known = {r[0] for r in db.query(Course.course_id).all()}
    added = 0
    for c in COURSES_DATA:
        pair = (c["id"], c.get("prereq"))
        if pair[1] and pair not in existing and pair[0] in known and pair[1] in known:
            db.add(CoursePrerequisite(course_id=pair[0], prerequisite_course_id=pair[1]))
            added += 1
    db.commit()
    return added


def seed_database(db: Session = None, force_reseed: bool = False):
    """Initializes tables and seeds the scaled synthetic SRMIST KTR campus records."""
    close_session = False
    if db is None:
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        close_session = True

    try:
        student_count = db.query(Student).count()
        if student_count >= 200 and not force_reseed:
            logger.info(f"Database already contains {student_count} students. Skipping seeding.")
            seed_course_prerequisites(db)  # additive migration for databases seeded before this table existed
            return

        logger.info("Initializing complete SRMIST KTR Campus synthetic dataset (220 Students, 220 Parents, 32 Faculty)...")

        # Clear existing records cleanly
        for model in [
            AuditEvidence, AuditChainHead, ResponseTrace,
            AdminDutyGrant, AuditLog, CoursePrerequisite, Payroll, Timetable, Fee, Mark, Attendance, Enrollment,
            TeachingAssignment, GuardianLink, Student, Faculty, Parent, User,
            Course, Department, InstitutionalDocument, Role
        ]:
            db.query(model).delete()
        db.commit()

        # 1. Seed Roles
        roles = [
            Role(role_id=1, role_name="Student", description="Enrolled undergraduate/postgraduate students"),
            Role(role_id=2, role_name="Faculty", description="Academic instructors and professors"),
            Role(role_id=3, role_name="Parent", description="Registered parents and guardians"),
            Role(role_id=4, role_name="Administrator", description="University administrative and governance staff"),
            Role(role_id=5, role_name="Visitor", description="Public visitors and prospective applicants")
        ]
        db.add_all(roles)
        db.flush()

        # 2. Seed Departments
        departments = [Department(
            department_id=d["id"],
            department_name=d["name"],
            building=d["building"],
            head_of_department=d["head"]
        ) for d in DEPARTMENTS_DATA]
        db.add_all(departments)
        db.flush()

        # 3. Seed Administrators (5 Staff)
        admin_pass = hash_password("AdminPass123!")
        admin_users = [
            User(user_id="USR_ADM_001", username="admin1", password_hash=admin_pass, role_id=4, email="admin1@srmist.edu.in", full_name="V. Dinakaran", phone_number="+91-9840112233"),
            User(user_id="USR_ADM_002", username="admin_hr", password_hash=admin_pass, role_id=4, email="hr.director@srmist.edu.in", full_name="Mrs. Revathi Sekar (Director HR)", phone_number="+91-9840112234"),
            User(user_id="USR_ADM_003", username="admin_finance", password_hash=admin_pass, role_id=4, email="finance.officer@srmist.edu.in", full_name="Mr. K. Muthukumar (Finance Officer)", phone_number="+91-9840112235"),
            User(user_id="USR_ADM_004", username="admin_warden", password_hash=admin_pass, role_id=4, email="chief.warden@srmist.edu.in", full_name="Dr. P. Ilango (Chief Warden)", phone_number="+91-9840112236"),
            User(user_id="USR_ADM_005", username="admin_exam", password_hash=admin_pass, role_id=4, email="coe@srmist.edu.in", full_name="Dr. S. Kumaresan (Controller of Exams)", phone_number="+91-9840112237"),
            User(user_id="USR_ADM_006", username="admin_academic", password_hash=admin_pass, role_id=4, email="dean.academics@srmist.edu.in", full_name="Dr. M. Lakshmi (Dean of Academics)", phone_number="+91-9840112238"),
        ]
        db.add_all(admin_users)
        db.flush()

        # Administrator duty grants: the Administrator persona alone grants no sensitive
        # access. The Chief Warden deliberately holds none, to show that.
        db.add_all([
            AdminDutyGrant(user_id="USR_ADM_001", duty="SYSTEM", granted_by="SEED"),
            AdminDutyGrant(user_id="USR_ADM_002", duty="HR", granted_by="SEED"),
            AdminDutyGrant(user_id="USR_ADM_003", duty="FINANCE", granted_by="SEED"),
            AdminDutyGrant(user_id="USR_ADM_005", duty="EXAM", granted_by="SEED"),
            AdminDutyGrant(user_id="USR_ADM_006", duty="ACADEMIC", granted_by="SEED"),
        ])

        # 4. Seed Visitors (2 Visitors)
        visitor_pass = hash_password("VisitorPass123!")
        visitors = [
            User(user_id="USR_VIS_001", username="visitor1", password_hash=visitor_pass, role_id=5, email="visitor@example.com", full_name="Guest Visitor", phone_number="+91-9840998877"),
            User(user_id="USR_VIS_002", username="visitor2", password_hash=visitor_pass, role_id=5, email="raghavan.visitor@example.com", full_name="Mr. R. Raghavan (Prospective Parent)", phone_number="+91-9840998878")
        ]
        db.add_all(visitors)
        db.flush()

        # 5. Seed Faculty (32 Faculty Members)
        fac_pass = hash_password("FacultyPass123!")
        faculty_users = []
        faculty_models = []
        payroll_records = []

        for idx, f in enumerate(FACULTY_SEED, start=1):
            uid = f"USR_FAC_{idx:03d}"
            uname = f"faculty{idx}"
            u = User(
                user_id=uid,
                username=uname,
                password_hash=fac_pass,
                role_id=2,
                email=f"{uname}@srmist.edu.in",
                full_name=f["name"],
                phone_number=f"+91-9840{100000 + idx}"
            )
            faculty_users.append(u)

            fac = Faculty(
                faculty_id=f["id"],
                user_id=uid,
                department_id=f["dept"],
                designation=f["desig"],
                cabin_location=f["cabin"],
                specialization=f["spec"]
            )
            faculty_models.append(fac)

            # Generate Payroll for 3 months (August, September, October 2026)
            b_pay = f["basic"]
            allow = round(b_pay * 0.25, 2)
            ded = round(b_pay * 0.10, 2)
            net = round(b_pay + allow - ded, 2)

            for m in ["August 2026", "September 2026", "October 2026"]:
                payroll_records.append(Payroll(
                    faculty_id=f["id"],
                    month=m,
                    academic_year="2026-2027",
                    basic_pay=b_pay,
                    allowances=allow,
                    deductions=ded,
                    net_salary=net,
                    payment_status="DISBURSED"
                ))

        db.add_all(faculty_users)
        db.flush()
        db.add_all(faculty_models)
        db.add_all(payroll_records)
        db.flush()

        # 6. Seed Courses (20 Courses)
        courses = [Course(
            course_id=c["id"],
            course_code=c["code"],
            course_title=c["title"],
            department_id=c["dept"],
            credits=c["credits"],
            semester=c["sem"],
            syllabus_summary=f"Official SRMIST syllabus for {c['title']} covering theory and laboratory modules."
        ) for c in COURSES_DATA]
        db.add_all(courses)
        db.flush()

        # 7. Seed Teaching Assignments (Map 32 Faculty to Courses & Sections A, B)
        # Establish exact ReBAC ground-truth anchors:
        # FAC_CSE_101 teaches 18CSE301J (Sec A) and 18CSE302J (Sec A) exclusively
        # FAC_CSE_102 teaches 18CSE303J (Sec A)
        teaching_assignments = [
            TeachingAssignment(faculty_id="FAC_CSE_101", course_id="18CSE301J", section="A", academic_year="2026-2027", semester=5),
            TeachingAssignment(faculty_id="FAC_CSE_104", course_id="18CSE301J", section="B", academic_year="2026-2027", semester=5),
            TeachingAssignment(faculty_id="FAC_CSE_101", course_id="18CSE302J", section="A", academic_year="2026-2027", semester=5),
            TeachingAssignment(faculty_id="FAC_CSE_105", course_id="18CSE302J", section="B", academic_year="2026-2027", semester=5),
            TeachingAssignment(faculty_id="FAC_CSE_102", course_id="18CSE303J", section="A", academic_year="2026-2027", semester=5),
            TeachingAssignment(faculty_id="FAC_CSE_106", course_id="18CSE303J", section="B", academic_year="2026-2027", semester=5),
        ]

        # Distribute remaining 17 courses across other 31 faculty members
        other_faculty = [f["id"] for f in FACULTY_SEED if f["id"] != "FAC_CSE_101"]
        for idx, c in enumerate(COURSES_DATA[3:], start=0):
            f1 = other_faculty[(idx * 2) % len(other_faculty)]
            f2 = other_faculty[(idx * 2 + 1) % len(other_faculty)]
            teaching_assignments.append(TeachingAssignment(faculty_id=f1, course_id=c["id"], section="A", academic_year="2026-2027", semester=5))
            teaching_assignments.append(TeachingAssignment(faculty_id=f2, course_id=c["id"], section="B", academic_year="2026-2027", semester=5))

        db.add_all(teaching_assignments)
        db.flush()

        # 8. Seed 220 Students and 220 Parents
        TOTAL_STUDENTS = 220
        student_users = []
        student_models = []
        parent_users = []
        parent_models = []
        guardian_links = []
        enrollments = []
        attendance_records = []
        marks_records = []
        fee_records = []
        timetables = []

        stu_pass = hash_password("StudentPass123!")
        par_pass = hash_password("ParentPass123!")

        # Department distribution: 120 CSE, 40 ECE, 30 IT, 30 MECH
        dept_dist = (["DEP_CSE"] * 120) + (["DEP_ECE"] * 40) + (["DEP_IT"] * 30) + (["DEP_MECH"] * 30)

        # Dates for attendance (10 sessions)
        att_dates = [date(2026, 9, 1) + timedelta(days=i * 2) for i in range(10)]

        for i in range(1, TOTAL_STUDENTS + 1):
            sid = f"RA2611003010{i:03d}"
            s_uid = f"USR_STU_{i:03d}"
            s_uname = f"student{i}"

            # Student Names (Aarav Sharma and Priya Patel for student 1 & 2)
            if i == 1:
                s_name = "Aarav Sharma"
            elif i == 2:
                s_name = "Priya Patel"
            else:
                fn = FIRST_NAMES[(i * 3) % len(FIRST_NAMES)]
                ln = LAST_NAMES[(i * 5) % len(LAST_NAMES)]
                s_name = f"{fn} {ln}"

            dept_id = dept_dist[i - 1]
            sec = "A" if (i % 2 == 1) else "B"

            # Assign advisor from that department's faculty
            dept_fac = [f["id"] for f in FACULTY_SEED if f["dept"] == dept_id]
            advisor_id = dept_fac[i % len(dept_fac)]

            s_user = User(
                user_id=s_uid,
                username=s_uname,
                password_hash=stu_pass,
                role_id=1,
                email=f"{s_uname}@srmist.edu.in",
                full_name=s_name,
                phone_number=f"+91-98765{i:05d}"
            )
            student_users.append(s_user)

            student_models.append(Student(
                student_id=sid,
                user_id=s_uid,
                department_id=dept_id,
                degree_program=f"B.Tech {DEPARTMENTS_DATA[0]['name'] if dept_id == 'DEP_CSE' else dept_id}",
                semester=5,
                academic_year="2026-2027",
                admission_date=date(2024, 8, 1),
                advisor_faculty_id=advisor_id
            ))

            # Linked Parent
            pid = f"PAR_{i:03d}"
            p_uid = f"USR_PAR_{i:03d}"
            p_uname = f"parent{i}"
            rel_type = "Father" if (i % 2 == 1) else "Mother"

            if i == 1:
                p_name = "Suresh Sharma"
            elif i == 2:
                p_name = "Meena Patel"
            else:
                p_fn = PARENT_FIRST_NAMES[i % len(PARENT_FIRST_NAMES)]
                p_ln = s_name.split()[-1]
                p_name = f"{p_fn} {p_ln}"

            p_user = User(
                user_id=p_uid,
                username=p_uname,
                password_hash=par_pass,
                role_id=3,
                email=f"{p_uname}@gmail.com",
                full_name=p_name,
                phone_number=f"+91-98412{i:05d}"
            )
            parent_users.append(p_user)

            parent_models.append(Parent(
                parent_id=pid,
                user_id=p_uid,
                relationship_type=rel_type
            ))

            guardian_links.append(GuardianLink(
                parent_id=pid,
                student_id=sid,
                status="ACTIVE",
                verified_at=utc_now()
            ))

            # Enroll student in courses: 3 courses for student 1 (ground truth anchor), 4 courses for all others
            dept_courses = [c["id"] for c in COURSES_DATA if c["dept"] == dept_id]
            enrolled_cids = dept_courses[:3] if i == 1 else (dept_courses[:4] if len(dept_courses) >= 4 else dept_courses)

            for cid in enrolled_cids:
                enrollments.append(Enrollment(
                    student_id=sid,
                    course_id=cid,
                    academic_year="2026-2027",
                    section=sec
                ))

                # Marks for enrolled course (Cycle Test 1, Cycle Test 2, Model Exam)
                # Deterministic realistic scores (Student 1 has distinction >= 80%)
                if i == 1:
                    score1 = 44.0
                    score2 = 46.0
                else:
                    score1 = round(36.0 + ((i * 7 + len(cid)) % 14), 1)
                    score2 = round(38.0 + ((i * 11 + len(cid)) % 12), 1)
                marks_records.append(Mark(student_id=sid, course_id=cid, assessment_type="Cycle Test 1", marks_obtained=score1, maximum_marks=50.00, academic_year="2026-2027"))
                marks_records.append(Mark(student_id=sid, course_id=cid, assessment_type="Cycle Test 2", marks_obtained=score2, maximum_marks=50.00, academic_year="2026-2027"))

                # Attendance: ~90% high attendance, ~10% borderline/condonation for realistic evaluation
                is_borderline = (i % 10 == 0)
                for d_idx, session_d in enumerate(att_dates):
                    if is_borderline and (d_idx in [2, 5, 8]):
                        att_status = "ABSENT"
                    elif (i + d_idx) % 15 == 0:
                        att_status = "OD"
                    elif (i + d_idx) % 25 == 0:
                        att_status = "ABSENT"
                    else:
                        att_status = "PRESENT"
                    attendance_records.append(Attendance(student_id=sid, course_id=cid, session_date=session_d, status=att_status))

            # Fee Records (Tuition, Hostel, Transport)
            t_status = "PAID" if i % 5 != 0 else "PARTIALLY_PAID"
            t_paid = 275000.00 if t_status == "PAID" else 150000.00
            fee_records.append(Fee(student_id=sid, fee_category="Tuition Fee", total_amount=275000.00, paid_amount=t_paid, due_date=date(2026, 8, 15), payment_status=t_status))

            # 60% of students in hostel
            if i % 3 != 0:
                h_name = "Java Hostel" if i % 2 == 1 else "Nelson Mandela Hostel" if i % 4 == 0 else "Meenakshi Hostel"
                h_status = "PAID" if i % 4 != 0 else "DUE"
                h_paid = 125000.00 if h_status == "PAID" else 0.00
                fee_records.append(Fee(student_id=sid, fee_category=f"Hostel Fee ({h_name})", total_amount=125000.00, paid_amount=h_paid, due_date=date(2026, 8, 15), payment_status=h_status))

        # Timetable slots (TP classrooms for CSE/IT, UB for ECE, BEL for MECH)
        days = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY"]
        periods = [
            (time(8, 45), time(9, 35)),
            (time(9, 40), time(10, 30)),
            (time(10, 45), time(11, 35)),
            (time(11, 40), time(12, 30)),
            (time(13, 30), time(14, 20))
        ]
        # One weekly slot per (course, section), taught by the faculty member who holds that
        # teaching assignment (timetables must agree with teaching_assignments).
        section_teacher = {(ta.course_id, ta.section): ta.faculty_id for ta in teaching_assignments}
        for c_idx, c in enumerate(COURSES_DATA):
            room_prefix = "TP" if c["dept"] in ("DEP_CSE", "DEP_IT") else "UB" if c["dept"] == "DEP_ECE" else "BEL"
            for s_idx, sec in enumerate(("A", "B")):
                t_fac = section_teacher.get((c["id"], sec))
                if not t_fac:
                    continue
                d = days[(c_idx + s_idx * 2) % len(days)]
                p_start, p_end = periods[(c_idx + s_idx) % len(periods)]
                timetables.append(Timetable(
                    course_id=c["id"],
                    section=sec,
                    day_of_week=d,
                    period_start=p_start,
                    period_end=p_end,
                    classroom=f"{room_prefix}-{701 + ((c_idx + s_idx * 5) % 12)}",
                    faculty_id=t_fac
                ))

        # Institutional Documents Index
        documents = [
            InstitutionalDocument(document_id="DOC_CAMPUS_GUIDE_2026", title="SRMIST Kattankulathur Campus Guide, Facilities, Transportation & Admissions", category="CAMPUS_GUIDE", visibility="PUBLIC", effective_date=date(2026, 7, 1), file_path="knowledge/documents/srm_ktr_campus_guide.txt"),
            InstitutionalDocument(document_id="DOC_HANDBOOK_2026", title="SRMIST Undergraduate Academic Regulations & Student Handbook 2026", category="HANDBOOK", visibility="PUBLIC", effective_date=date(2026, 7, 1), file_path="knowledge/documents/student_handbook_2026.txt"),
            InstitutionalDocument(document_id="DOC_EXAM_REG_2026", title="SRMIST Examination Conduct, Malpractice Rules & Evaluation Policy", category="EXAM_REGULATION", visibility="PUBLIC", effective_date=date(2026, 7, 1), file_path="knowledge/documents/exam_regulations_2026.txt"),
            InstitutionalDocument(document_id="DOC_HOSTEL_RULES_2026", title="Hostel Discipline, Curfew, Biometrics, Mess & Maintenance Guidelines", category="HOSTEL", visibility="PUBLIC", effective_date=date(2026, 7, 1), file_path="knowledge/documents/hostel_rules_2026.txt"),
            InstitutionalDocument(document_id="DOC_ADMISSIONS_FEE_2026", title="SRMIST Admissions, SRMJEEE Eligibility, Fee Slabs & Scholarship Guidelines", category="ADMISSIONS", visibility="PUBLIC", effective_date=date(2026, 7, 1), file_path="knowledge/documents/srm_admissions_fee_2026.txt"),
            InstitutionalDocument(document_id="DOC_ADMIN_CIRCULAR_101", title="Internal Departmental Faculty Performance & Appraisal Protocol", category="CIRCULAR", visibility="FACULTY_ONLY", effective_date=date(2026, 8, 15), file_path="knowledge/documents/faculty_circular_101.txt")
        ]

        # Batch insert all records into relational database
        logger.info("Writing records to relational database...")
        db.add_all(student_users)
        db.add_all(parent_users)
        db.flush()

        db.add_all(student_models)
        db.add_all(parent_models)
        db.add_all(guardian_links)
        db.flush()

        db.add_all(enrollments)
        db.add_all(marks_records)
        db.add_all(attendance_records)
        db.add_all(fee_records)
        db.add_all(timetables)
        db.add_all(documents)
        db.commit()
        seed_course_prerequisites(db)

        logger.info(f"Relational database seeded successfully: {len(student_models)} students, {len(parent_models)} parents, {len(faculty_models)} faculty, {len(courses)} courses, {len(attendance_records)} attendance logs, {len(payroll_records)} payroll records.")

        # 9. Synchronously generate Neo4j init_graph.cypher
        logger.info("Generating synchronized knowledge/graph/init_graph.cypher...")
        generate_cypher_file(
            departments=DEPARTMENTS_DATA,
            faculty=FACULTY_SEED,
            students=[{"id": s.student_id, "name": s.user.full_name, "dept": s.department_id, "sem": s.semester} for s in student_models],
            parents=[{"id": p.parent_id, "name": p.user.full_name, "relation": p.relationship_type} for p in parent_models],
            guardian_links=[{"pid": gl.parent_id, "sid": gl.student_id} for gl in guardian_links],
            courses=COURSES_DATA,
            teaching=[{"fid": ta.faculty_id, "cid": ta.course_id, "sec": ta.section} for ta in teaching_assignments],
            enrollments=[{"sid": e.student_id, "cid": e.course_id, "sec": e.section} for e in enrollments]
        )

    except Exception as e:
        db.rollback()
        logger.error(f"Error seeding database: {e}", exc_info=True)
        raise
    finally:
        if close_session:
            db.close()


def generate_cypher_file(departments, faculty, students, parents, guardian_links, courses, teaching, enrollments):
    """Outputs a complete Cypher initialization script synchronized with the relational records."""
    cypher_path = os.path.join(os.path.dirname(__file__), "..", "knowledge", "graph", "init_graph.cypher")
    os.makedirs(os.path.dirname(cypher_path), exist_ok=True)

    lines = [
        "// =============================================================================",
        "// SRM INSTITUTE OF SCIENCE AND TECHNOLOGY — KATTANKULATHUR CAMPUS",
        "// SYNCHRONIZED KNOWLEDGE GRAPH SCHEMA & TOPOLOGY INITIALIZATION",
        "// Auto-generated from seed_data.py to guarantee 100% agreement with MySQL/SQLite.",
        "// =============================================================================",
        "",
        "// 1. Uniqueness Constraints",
        "CREATE CONSTRAINT cst_student_id IF NOT EXISTS FOR (s:Student) REQUIRE s.student_id IS UNIQUE;",
        "CREATE CONSTRAINT cst_faculty_id IF NOT EXISTS FOR (f:Faculty) REQUIRE f.faculty_id IS UNIQUE;",
        "CREATE CONSTRAINT cst_parent_id IF NOT EXISTS FOR (p:Parent) REQUIRE p.parent_id IS UNIQUE;",
        "CREATE CONSTRAINT cst_course_id IF NOT EXISTS FOR (c:Course) REQUIRE c.course_id IS UNIQUE;",
        "CREATE CONSTRAINT cst_dept_id IF NOT EXISTS FOR (d:Department) REQUIRE d.department_id IS UNIQUE;",
        "",
        "// 2. Clear Existing Data",
        "MATCH (n) DETACH DELETE n;",
        "",
        "// 3. Departments"
    ]

    for d in departments:
        lines.append(f"CREATE (:Department {{department_id: '{d['id']}', name: '{d['name']}', building: '{d['building']}', head: '{d['head']}'}});")

    lines.append("\n// 4. Faculty")
    for f in faculty:
        lines.append(f"CREATE (:Faculty {{faculty_id: '{f['id']}', name: '{f['name']}', designation: '{f['desig']}', cabin: '{f['cabin']}', dept: '{f['dept']}'}});")

    lines.append("\n// 5. Courses")
    for c in courses:
        lines.append(f"CREATE (:Course {{course_id: '{c['id']}', course_code: '{c['code']}', title: '{c['title']}', credits: {c['credits']}, semester: {c['sem']}, dept: '{c['dept']}'}});")

    lines.append("\n// 6. Prerequisites")
    for c in courses:
        if c["prereq"]:
            lines.append(f"MATCH (c:Course {{course_id: '{c['id']}'}}), (p:Course {{course_id: '{c['prereq']}'}}) CREATE (c)-[:HAS_PREREQUISITE]->(p);")

    lines.append("\n// 7. Students & Parent Nodes")
    for s in students:
        lines.append(f"CREATE (:Student {{student_id: '{s['id']}', name: '{s['name']}', semester: {s['sem']}, dept: '{s['dept']}'}});")

    for p in parents:
        lines.append(f"CREATE (:Parent {{parent_id: '{p['id']}', name: '{p['name']}', relation: '{p['relation']}'}});")

    lines.append("\n// 8. ReBAC PARENT_OF Relationships")
    for gl in guardian_links:
        lines.append(f"MATCH (p:Parent {{parent_id: '{gl['pid']}'}}), (s:Student {{student_id: '{gl['sid']}'}}) CREATE (p)-[:PARENT_OF {{status: 'ACTIVE'}}]->(s);")

    lines.append("\n// 9. TEACHES Relationships")
    for t in teaching:
        lines.append(f"MATCH (f:Faculty {{faculty_id: '{t['fid']}'}}), (c:Course {{course_id: '{t['cid']}'}}) CREATE (f)-[:TEACHES {{section: '{t['sec']}'}}]->(c);")

    lines.append("\n// 10. ENROLLED_IN Relationships")
    for e in enrollments:
        lines.append(f"MATCH (s:Student {{student_id: '{e['sid']}'}}), (c:Course {{course_id: '{e['cid']}'}}) CREATE (s)-[:ENROLLED_IN {{section: '{e['sec']}', academic_year: '2026-2027'}}]->(c);")

    with open(cypher_path, "w", encoding="utf-8") as f_out:
        f_out.write("\n".join(lines))
    logger.info(f"Generated Cypher init script at {cypher_path} ({len(lines)} lines).")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Seed the synthetic campus dataset.")
    ap.add_argument("--force", action="store_true",
                    help="DELETE all existing records (including audit history) and reseed. "
                         "If audit triggers are installed, run database/harden_audit.py --drop first.")
    seed_database(force_reseed=ap.parse_args().force)
