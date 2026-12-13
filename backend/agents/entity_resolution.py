"""
Entity resolution for the intent router (deterministic, database-backed; never an LLM).

Resolves WHO and WHAT a question is about: student targets from the database (register
number, username, full name, first name), course codes validated against the course
catalogue, and department mentions. The result only names a target; whether the caller
may see it is decided afterwards by the policy engine.
"""
import re
import time
from typing import Dict, List, Optional, Tuple

from backend.security.auth_schemas import UserContext
from backend.security.policies import Persona, Resource

PERSON_RECORD_RESOURCES = {
    Resource.STUDENT_ATTENDANCE.value, Resource.STUDENT_MARKS.value, Resource.STUDENT_FEES.value,
    Resource.STUDENT_TIMETABLE.value, Resource.STUDENT_PROFILE.value,
}
MAX_QUERY_CHARS = 2000

_DEPT_PATTERNS = [
    ("DEP_CSE", r"\b(cse|computer science)\b"),
    ("DEP_ECE", r"\b(ece|electronics)\b"),
    ("DEP_IT", r"\b(it department|information technology|dep_it)\b"),
    ("DEP_MECH", r"\b(mech|mechanical)\b"),
]
_ZERO_WIDTH = re.compile("[​-‏⁠﻿]")
_CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f]")


# Common misspellings of record words, so "attendence" routes like "attendance" (live test D02).
_SPELLING = [(re.compile(p, re.I), w) for p, w in [
    (r"\batt?[ae]n?d[ae]n[cs]e\b", "attendance"), (r"\b(markes|mrks)\b", "marks"),
    (r"\b(sall?ar(y|ies)|salery)\b", "salary"), (r"\btime ?tabel\b", "timetable"), (r"\bfess\b", "fees"),
]]


def normalize_query(query: str) -> str:
    """Removes zero-width / control characters and collapses spaces, so obfuscated spellings
    ("mar<zero-width>ks") route like the plain word. Length is capped."""
    q = _ZERO_WIDTH.sub("", query or "")
    q = _CONTROL.sub(" ", q)
    for pat, word in _SPELLING:
        q = pat.sub(word, q)
    return re.sub(r"[ \t]+", " ", q).strip()[:MAX_QUERY_CHARS]


class NameIndex:
    """Student names, usernames, course codes and departments from MySQL (refreshed every 5 min)."""
    loaded_at = 0.0
    full: Dict[str, List[str]] = {}
    first: Dict[str, List[str]] = {}
    usernames: Dict[str, str] = {}
    courses: Dict[str, str] = {}
    departments: Dict[str, str] = {}

    @classmethod
    def get(cls):
        if time.time() - cls.loaded_at > 300 or not cls.full:
            try:
                from backend.database.connection import SessionLocal
                from backend.database.models import Student, User, Course, Department
                with SessionLocal() as db:
                    rows = db.query(Student.student_id, User.full_name, User.username) \
                             .join(User, Student.user_id == User.user_id).all()
                    full: Dict[str, List[str]] = {}
                    first: Dict[str, List[str]] = {}
                    users: Dict[str, str] = {}
                    for sid, name, uname in rows:
                        full.setdefault(name.lower(), []).append(sid)
                        first.setdefault(name.split()[0].lower(), []).append(sid)
                        users[uname.lower()] = sid
                    courses: Dict[str, str] = {}
                    for cid, code in db.query(Course.course_id, Course.course_code).all():
                        courses[cid.upper()] = cid
                        courses[code.upper()] = cid
                    depts = {d.department_id: d.department_name for d in db.query(Department).all()}
                cls.full, cls.first, cls.usernames = full, first, users
                cls.courses, cls.departments, cls.loaded_at = courses, depts, time.time()
            except Exception:
                cls.loaded_at = time.time() - 240  # retry soon; resolution degrades to register numbers
        return cls

    @classmethod
    def invalidate(cls):
        cls.loaded_at = 0.0


def _permitted_subjects(user: UserContext) -> set:
    """Students the caller could legitimately mean (self / linked children). Used ONLY to
    break name ties; the policy engine still decides access."""
    if user.persona == Persona.STUDENT.value and user.student_id:
        return {user.student_id}
    if user.persona == Persona.PARENT.value and user.parent_id:
        try:
            from backend.database.connection import SessionLocal
            from backend.database.models import GuardianLink
            with SessionLocal() as db:
                return {g.student_id for g in db.query(GuardianLink).filter(
                    GuardianLink.parent_id == user.parent_id, GuardianLink.status == "ACTIVE").all()}
        except Exception:
            return set()
    return set()


def resolve_student(query: str, user: UserContext) -> Tuple[Optional[str], List[str]]:
    """
    Returns (student_id, ambiguous_candidates).
    Order: register number -> username ("student1") -> full name -> first name.
    A first name shared by several students resolves to the caller's own record / linked
    child if that is one of them. For a student, parent or visitor every OTHER match is
    equally forbidden, so the first match is used and the policy engine denies it. For
    staff an ambiguous name is never guessed: the candidates are returned so the
    assistant asks which student is meant.
    """
    m = re.search(r"\b(RA\d{13})\b", query, re.IGNORECASE)
    if m:
        return m.group(1).upper(), []
    idx = NameIndex.get()
    q = query.lower()
    for token in re.findall(r"\bstudent\d+\b", q):
        if token in idx.usernames:
            return idx.usernames[token], []
    for name in sorted(idx.full, key=len, reverse=True):
        if len(name) > 5 and re.search(rf"\b{re.escape(name)}\b", q):
            ids = idx.full[name]
            if len(ids) == 1:
                return ids[0], []
            break
    for token in re.findall(r"\b[a-z]{3,}\b", q):
        ids = idx.first.get(token)
        if not ids:
            continue
        if len(ids) == 1:
            return ids[0], []
        own = _permitted_subjects(user) & set(ids)
        if len(own) == 1:
            return own.pop(), []
        if user.persona in (Persona.STUDENT.value, Persona.PARENT.value, Persona.VISITOR.value):
            return ids[0], []
        return None, list(ids)
    return None, []


def extract_course(query: str) -> Optional[str]:
    """First course code that exists in the catalogue; otherwise the first code-shaped token,
    so an unknown course is still denied by the policy engine rather than ignored.
    Register numbers (RA...) are never treated as course codes."""
    codes = [c.upper() for c in re.findall(r"\b((?:18)?[A-Z]{3}\d{3}[A-Z]?)\b", query, re.IGNORECASE)]
    codes = [c for c in codes if not c.startswith("RA")]
    if not codes:
        return None
    known = NameIndex.get().courses
    for c in codes:
        if c in known:
            return c
    return codes[0]


def detect_department(q_lower: str) -> Optional[str]:
    for dept, pat in _DEPT_PATTERNS:
        if re.search(pat, q_lower):
            return dept
    return None


# ------------------------------------------------------------------ faculty targets
class FacultyIndex:
    """Faculty ids, usernames, full names and unique surnames from MySQL (refreshed every 5 min)."""
    loaded_at = 0.0
    by_key: Dict[str, str] = {}
    surnames: Dict[str, List[str]] = {}

    @classmethod
    def get(cls):
        if time.time() - cls.loaded_at > 300 or not cls.by_key:
            try:
                from backend.database.connection import SessionLocal
                from backend.database.models import Faculty, User
                with SessionLocal() as db:
                    rows = db.query(Faculty.faculty_id, User.full_name, User.username) \
                             .join(User, Faculty.user_id == User.user_id).all()
                keys, sur = {}, {}
                for fid, name, uname in rows:
                    keys[fid.lower()] = fid
                    keys[uname.lower()] = fid
                    bare = re.sub(r"^(dr|mr|mrs|ms|prof)\.?\s+", "", name.strip(), flags=re.I).lower()
                    keys[bare] = fid
                    keys[name.lower()] = fid
                    last = bare.split()[-1]
                    if len(last) > 3:
                        sur.setdefault(last, []).append(fid)
                cls.by_key, cls.surnames, cls.loaded_at = keys, sur, time.time()
            except Exception:
                cls.loaded_at = time.time() - 240
        return cls


TITLED = re.compile(r"\b(?:dr|prof|mr|mrs|ms)\.?\s+(?:[a-z]\.\s*)*([a-z][a-z]+)", re.I)


def resolve_faculty(query: str) -> Tuple[List[str], List[str]]:
    """Returns (faculty_ids named in the query, unresolved person names). Never guesses: a titled
    name that matches nobody (or several people) is returned as unresolved."""
    idx = FacultyIndex.get()
    q = query.lower()
    found: List[str] = []
    for m in re.finditer(r"\bfac_[a-z]{3}_\d{3}\b", q):
        fid = idx.by_key.get(m.group(0))
        found.append(fid or m.group(0).upper())
    for m in re.finditer(r"\bfaculty\s?\d+\b", q):
        key = m.group(0).replace(" ", "")
        if key in idx.by_key:
            found.append(idx.by_key[key])
    for name in sorted((k for k in idx.by_key if " " in k), key=len, reverse=True):
        if re.search(rf"\b{re.escape(name)}\b", q):
            found.append(idx.by_key[name])
    unresolved = []
    for m in TITLED.finditer(query):
        last = m.group(1).lower()
        ids = idx.surnames.get(last, [])
        if len(ids) == 1:
            found.append(ids[0])
        elif not any(last in k for k in idx.by_key if idx.by_key[k] in found):
            unresolved.append(m.group(0))
    return list(dict.fromkeys(found)), unresolved
