"""
SRM KTR Campus Assistant (Streamlit UI)
Responsible AI | Permission-Aware Campus Intelligence

One sign-in page and ONE common chatbot for all five personas. The persona is never chosen
here: it comes back from the backend after an email + password sign-in (Student, Faculty,
Parent, Administrator) or a guest session (Visitor). Every chat turn, history operation and
dashboard figure is fetched from the API with the session token, where authentication and
the policy engine apply. This UI holds no credentials and imports no backend code.
"""
import re
from datetime import datetime, timedelta, timezone

import streamlit as st

import ui_theme as theme
from ui_api import call, message

st.set_page_config(page_title=theme.APP_TITLE, page_icon="🎓", layout="wide", initial_sidebar_state="expanded")
st.markdown(theme.CSS, unsafe_allow_html=True)

IST = timezone(timedelta(hours=5, minutes=30))
PERSONA_CHOICES = ["Student", "Faculty", "Parent", "Administrator", "Visitor (Guest)"]
GUEST_CHOICE = "Visitor (Guest)"
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")

SUGGESTIONS = {
    "Student": ["Show my attendance.", "Show my marks.", "What is my timetable?",
                "Explain the prerequisites for CSE304J.", "What are the academic regulations?"],
    # No fixed course codes: "my courses" expands server-side to the caller's own assignments.
    "Faculty": ["Show my assigned courses.", "Which students are enrolled in my courses?",
                "Show my teaching timetable.", "Show the attendance for my assigned courses."],
    "Parent": ["Show my linked child's attendance.", "Show my child's marks.",
               "Explain the fee information I am allowed to access."],
    "Administrator": ["What can I access with my administrative duties?",
                      "Show department statistics for Computer Science.",
                      "Show department statistics for Information Technology."],
    "Visitor": ["What facilities are available at SRM KTR?", "How can I find admission information?",
                "What are the hostel rules?", "Where is the campus located?"],
}
INTROS = {
    "Student": "Ask about your attendance, marks, timetable, courses and fees, or about university regulations.",
    "Faculty": "Ask about your assigned courses, enrolled students, teaching timetable and faculty documents.",
    "Parent": "Ask about your linked child's permitted attendance, marks and fee information.",
    "Administrator": "Ask for information covered by your administrative duties.",
    "Visitor": "Ask about admissions, campus facilities, hostel rules and public university regulations.",
}
FOLLOW_UPS = {
    "attendance": ["What is the minimum attendance requirement?", "And the marks?"],
    "marks": ["How is the grade calculated?", "And the attendance?"],
    "fees": ["What scholarships are available?"],
    "timetable": ["What are the prerequisites for my courses?"],
    "faculty_roster": ["Show the attendance for this course.", "Show the marks for this course."],
    "teaching_schedule": ["Show my assigned courses."],
    "hostel_rules": ["What are the mess timings?"],
    "admissions_info": ["What is the SRMJEEE eligibility?", "What are the fee slabs?"],
}
STATUS_TEXT = {
    "GROUNDED": "Grounded: every statement is supported by cited evidence",
    "GROUNDED_MISSING_CITATIONS": "Supported by evidence, some statements uncited",
    "PARTIALLY_GROUNDED": "Partially grounded: some statements could not be verified",
    "UNGROUNDED": "Not grounded: statements could not be verified",
    "NO_EVIDENCE": "No authorised evidence found",
    "NO_FACTUAL_CLAIMS": "No factual claims to verify",
    "NOT_APPLICABLE": "Not applicable",
    "COMPUTED_FROM_VERIFIED_RECORDS": "Counts, filters and averages computed in code from the verified records shown",
    "ABSTAINED_NOT_IN_EVIDENCE": "The authorised records do not contain this, so the assistant said so instead of guessing",
}

# Where the answer text came from, and what happened to the request (set by the backend from what
# actually ran; a denial or a no-data reply is never labelled "Authorised").
SOURCE_TEXT = {
    "QWEN_GENERATED": "Written by qwen2.5:3b, checked against evidence",
    "VERIFIED_RECORD_FALLBACK": "Verified records shown (model answer could not be verified)",
    "VERIFIED_RECORD_TABLE": "Computed from verified records (no model)",
    "STATIC_PUBLIC_RESPONSE": "System message",
    "NO_EVIDENCE_RESPONSE": "No matching evidence",
}
OUTCOME_BADGE = {
    "SUCCESS": ("badge-allow", "Authorised"),
    "PARTIAL_SUCCESS": ("badge-hist", "Partly answered"),
    "NO_DATA": ("badge-hist", "No data available"),
    "UNSUPPORTED_QUERY": ("badge-hist", "Not supported"),
    "CLARIFICATION_REQUIRED": ("badge-hist", "Clarification needed"),
}
_STATUS_SOURCE = {"LLM_GROUNDED": "QWEN_GENERATED", "LLM_REGENERATED": "QWEN_GENERATED",
                  "FALLBACK_AFTER_UNSUPPORTED_CLAIMS": "VERIFIED_RECORD_FALLBACK",
                  "DETERMINISTIC_OLLAMA_UNAVAILABLE": "VERIFIED_RECORD_FALLBACK",
                  "BACKEND_RECORD_TABLE": "VERIFIED_RECORD_TABLE", "BACKEND_POLICY_SUMMARY": "VERIFIED_RECORD_TABLE",
                  "ABSTAINED_NO_EVIDENCE": "NO_EVIDENCE_RESPONSE"}


def response_source(m) -> str:
    """Live answers carry response_source; reopened history falls back to the stored generation status."""
    return m.get("response_source") or _STATUS_SOURCE.get((m.get("explanation") or {}).get("generation_status"), "")


# ------------------------------------------------------------------ session state
S = st.session_state
for key, val in {"token": None, "user": None, "conv_id": None, "messages": [], "view": "chat",
                 "pending": None, "flash": None, "search": "", "confirm_delete": None}.items():
    S.setdefault(key, val)


def _reset_session():
    for k in ("token", "user", "conv_id", "pending", "flash", "confirm_delete"):
        S[k] = None
    S.messages, S.view, S.search = [], "chat", ""


def _start_session(data: dict) -> None:
    S.token = data["access_token"]
    S.user = {k: data.get(k) for k in ("user_id", "full_name", "persona", "email", "admin_duties",
                                       "must_change_password", "is_guest")}
    S.conv_id, S.messages, S.view = None, [], "chat"


def is_system_admin() -> bool:
    u = S.user or {}
    return u.get("persona") == "Administrator" and "SYSTEM" in (u.get("admin_duties") or [])


def api(method, path, **kw):
    code, body = call(method, path, S.token, **kw)
    if code == 401 and S.token:  # session expired, revoked or ended by a password change
        _reset_session()
        S.flash = "Your session has ended. Please sign in again."
        st.rerun()
    return code, body


def fmt_time(iso: str) -> str:
    if not iso:
        return ""
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(IST).strftime("%d %b %Y, %I:%M %p IST")
    except ValueError:
        return iso


TAG_RE = re.compile(r"\[[A-Z][A-Z0-9_]*#[^\]\s]+\]")


def numbered(content: str, sources) -> str:
    """Replaces raw citation tags with [n] markers that match the numbered source list."""
    order = {s_.get("citation"): i for i, s_ in enumerate(sources or [], start=1)}
    def sub(m):
        n = order.get(m.group(0))
        return f"[{n}]" if n else ""
    out = TAG_RE.sub(sub, content or "")
    out = re.sub(r"(\[\d+\])(?:\s*\1)+", r"\1", out)  # collapse repeats like [1] [1]
    return re.sub(r"[ \t]+([.,;:])", r"\1", out)


def esc(s) -> str:
    return str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ------------------------------------------------------------------ sign-in page
def login_page():
    left, right = st.columns([1.15, 1], gap="large")
    with left:
        img = theme.image_data_uri("campus_techpark.jpg")
        st.markdown(f"""
        <div class="login-visual" style="background-image:url('{img}')">
          <div class="shade"></div>
          <div class="txt">
            <h1>{theme.APP_TITLE}</h1>
            <p><b>{theme.APP_SUBTITLE}</b></p>
            <p>Answers grounded in authorised institutional evidence, with the policy decision and sources
            behind every reply.</p>
          </div>
        </div>""", unsafe_allow_html=True)
    with right:
        st.markdown(f"""
        <div style="height:1.2rem"></div>
        <div class="login-card-head"><span class="brand-mark">SRM</span>
          <div><div class="t">Sign in</div><div class="s">SRM Institute of Science and Technology, Kattankulathur</div></div>
        </div>""", unsafe_allow_html=True)
        if S.flash:
            st.info(S.flash)
            S.flash = None
        # The choice only says which kind of sign-in this is. The backend reads the account's real
        # persona from MySQL and rejects a mismatch; it never grants anything by itself.
        choice = st.selectbox("Choose Your Persona", PERSONA_CHOICES, index=0, key="login_persona",
                              help="Students, Faculty, Parents and Administrators sign in with their email. "
                                   "Visitors continue as a guest without an account.")
        if choice == GUEST_CHOICE:
            st.markdown("<div class='hint'>Guest access shows public campus information only: admissions, "
                        "facilities, hostel rules and university regulations. No account is needed.</div>",
                        unsafe_allow_html=True)
            if st.button("Continue as Guest", type="primary", use_container_width=True, key="guest_btn"):
                code, body = call("POST", "/api/auth/guest")
                if code == 200:
                    _start_session(body["data"])
                    st.rerun()
                st.error(message(body))
        else:
            with st.form("login", clear_on_submit=False):
                email = st.text_input("Email address", placeholder="name@srmist.edu.in")
                password = st.text_input("Password", type="password", placeholder="Your password",
                                         help="Use the eye icon to show or hide the password.")
                submitted = st.form_submit_button(f"Sign in as {choice}", type="primary", use_container_width=True)
            if submitted:
                email = (email or "").strip()
                if not email or not password:
                    st.error("Enter your email address and password.")
                elif not EMAIL_RE.match(email):
                    st.error("That does not look like a valid email address.")
                else:
                    with st.spinner("Verifying your identity…"):
                        code, body = call("POST", "/api/auth/login",
                                          json={"email": email, "password": password, "expected_persona": choice})
                    if code == 200:
                        _start_session(body["data"])
                        st.rerun()
                    elif code == 403:
                        st.error(message(body, f"This account is not a {choice} account."))
                    elif code == 429:
                        st.error("Too many failed attempts. Please wait a few minutes and try again.")
                    elif code == 0:
                        st.error(message(body))
                    else:
                        st.error("Incorrect email or password.")

            with st.expander("Forgot your password?"):
                st.caption("Password resets are administrator-assisted. Submit your email and the system "
                           "administrator will issue a temporary password through an official channel.")
                with st.form("forgot"):
                    f_email = st.text_input("Registered email address")
                    if st.form_submit_button("Request a password reset"):
                        if not EMAIL_RE.match((f_email or "").strip()):
                            st.error("Enter a valid email address.")
                        else:
                            code, body = call("POST", "/api/auth/forgot-password", json={"email": f_email.strip()})
                            (st.success if code == 200 else st.error)(message(body))
        st.markdown(f"<div class='fine'>{theme.DISCLAIMER}</div>", unsafe_allow_html=True)


def change_password_form(required: bool):
    st.markdown("#### 🔑 Change password")
    if required:
        st.warning("Your password was reset by an administrator. Choose a new password to continue.")
    with st.form("chpw"):
        cur = st.text_input("Current (or temporary) password", type="password")
        new = st.text_input("New password", type="password",
                            help="At least 10 characters with upper- and lower-case letters, a digit and a symbol.")
        rep = st.text_input("Repeat new password", type="password")
        ok = st.form_submit_button("Update password", type="primary")
    if ok:
        if new != rep:
            st.error("The new passwords do not match.")
            return
        code, body = api("POST", "/api/auth/change-password", json={"current_password": cur, "new_password": new})
        if code == 200:
            _start_session(body["data"])
            S.flash = "Password changed. Your other sessions have been signed out."
            st.rerun()
        st.error(message(body))


# ------------------------------------------------------------------ sidebar
def group_label(iso: str) -> str:
    try:
        d = datetime.fromisoformat(iso).replace(tzinfo=timezone.utc).astimezone(IST).date()
    except (TypeError, ValueError):
        return "Older"
    today = datetime.now(IST).date()
    if d == today:
        return "Today"
    if d == today - timedelta(days=1):
        return "Yesterday"
    if d > today - timedelta(days=7):
        return "Previous 7 Days"
    return "Older"


def open_conversation(cid: str):
    code, body = api("GET", f"/api/conversations/{cid}")
    if code == 200:
        S.conv_id = cid
        S.messages = body["data"]["messages"]
        S.view = "chat"
    else:
        S.flash = message(body, "Could not open that conversation.")


def sidebar():
    u = S.user
    icon, color = theme.PERSONA_STYLE.get(u["persona"], ("•", "#475569"))
    with st.sidebar:
        st.markdown(f"""<div class="side-brand"><div class="mark">SRM</div>
            <div><div class="name">Campus Assistant</div><div class="tag">SRM KTR · Responsible AI</div></div></div>""",
                    unsafe_allow_html=True)
        if st.button("➕  New chat", type="primary", use_container_width=True, key="new_chat"):
            S.conv_id, S.messages, S.view = None, [], "chat"
            st.rerun()
        S.search = st.text_input("Search conversations", value=S.search, placeholder="🔍  Search conversations",
                                 label_visibility="collapsed")
        params = {"q": S.search.strip()} if S.search.strip() else {}
        code, body = api("GET", "/api/conversations", params=params)
        convs = (body or {}).get("data") or [] if code == 200 else []
        if code not in (200, 0) and code != 401:
            st.caption(message(body))
        st.markdown("<div class='side-group'>Chat history</div>", unsafe_allow_html=True)
        if not convs:
            st.markdown(f"<div class='side-empty'>{'No matches.' if S.search else 'No conversations yet.'}</div>",
                        unsafe_allow_html=True)
        groups = {}
        for c in convs:
            groups.setdefault(group_label(c["updated_at"]), []).append(c)
        for label in ("Today", "Yesterday", "Previous 7 Days", "Older"):
            if label not in groups:
                continue
            st.markdown(f"<div class='side-group'>{label}</div>", unsafe_allow_html=True)
            for c in groups[label]:
                active = c["conversation_id"] == S.conv_id
                title = c["title"] if len(c["title"]) <= 34 else c["title"][:33] + "…"
                if st.button(("💬 " if not active else "▸ ") + title, key=f"conv_{c['conversation_id']}",
                             use_container_width=True, help=c["title"]):
                    open_conversation(c["conversation_id"])
                    st.rerun()

        if S.conv_id:
            current = next((c for c in convs if c["conversation_id"] == S.conv_id), None)
            with st.expander("⚙️  Manage this conversation"):
                new_title = st.text_input("Rename", value=(current or {}).get("title", ""), key=f"rn_{S.conv_id}")
                if st.button("Save name", key="rn_save", use_container_width=True) and new_title.strip():
                    code, body = api("PATCH", f"/api/conversations/{S.conv_id}", json={"title": new_title.strip()})
                    S.flash = "Conversation renamed." if code == 200 else message(body)
                    st.rerun()
                if st.button("🧹 Clear messages", key="clr", use_container_width=True):
                    code, body = api("DELETE", f"/api/conversations/{S.conv_id}/messages")
                    if code == 200:
                        S.messages = []
                    S.flash = "Conversation cleared." if code == 200 else message(body)
                    st.rerun()
                if S.confirm_delete == S.conv_id:
                    st.caption("Delete permanently? This cannot be undone.")
                    a, b = st.columns(2)
                    if a.button("Delete", key="del_yes", use_container_width=True):
                        code, body = api("DELETE", f"/api/conversations/{S.conv_id}")
                        S.conv_id, S.messages, S.confirm_delete = None, [], None
                        S.flash = "Conversation deleted." if code == 200 else message(body)
                        st.rerun()
                    if b.button("Cancel", key="del_no", use_container_width=True):
                        S.confirm_delete = None
                        st.rerun()
                elif st.button("🗑️ Delete conversation", key="del", use_container_width=True):
                    S.confirm_delete = S.conv_id
                    st.rerun()

        duties = ", ".join(u.get("admin_duties") or [])
        st.markdown(f"""<div class="side-profile"><div class="who">{icon} {esc(u['full_name'])}</div>
            <div>{u['persona']}{' · ' + duties if duties else ''}</div>
            <div style="opacity:.7;font-size:.78rem">{esc('Guest session' if u.get('is_guest') else u['email'])}</div>
            </div>""", unsafe_allow_html=True)
        if is_system_admin():
            label = "💬  Back to chat" if S.view == "governance" else "📊  Governance dashboard"
            if st.button(label, use_container_width=True, key="gov_toggle"):
                S.view = "chat" if S.view == "governance" else "governance"
                st.rerun()
        if not u.get("is_guest"):
            if st.button("🔑  Change password", use_container_width=True, key="chpw_btn"):
                S.view = "password"
                st.rerun()
        if st.button("↩  Sign out", use_container_width=True, key="logout"):
            call("POST", "/api/auth/logout", S.token)
            _reset_session()
            S.flash = "You have been signed out."
            st.rerun()


# ------------------------------------------------------------------ chat rendering
def header():
    u = S.user
    icon, color = theme.PERSONA_STYLE.get(u["persona"], ("•", "#475569"))
    st.markdown(f"""<div class="app-header">
      <div style="display:flex;align-items:center"><span class="brand-mark">SRM</span>
        <div><div class="title">{theme.APP_TITLE}</div><div class="subtitle">{theme.APP_SUBTITLE}</div></div></div>
      <div class="who">{esc(u['full_name'])}<span class="persona-chip" style="background:{color}">{icon} {u['persona']}</span>
        <div class="subtitle">{'Guest session · public information only' if u.get('is_guest') else 'Signed in · identity verified'}</div></div>
    </div>""", unsafe_allow_html=True)


def render_sources(sources):
    if not sources:
        return
    used = [s_ for s_ in sources if s_.get("used_in_answer", True)]
    related = [s_ for s_ in sources if not s_.get("used_in_answer", True)]
    with st.expander(f"📄 Supporting evidence & sources ({len(used)})", expanded=False):
        if related:
            st.caption("Also retrieved for this question but not needed for the answer: "
                       + "; ".join(s_.get("label") or "" for s_ in related))
        for n, s_ in enumerate(used, start=1):
            meta = [s_.get("kind")]
            if s_.get("section") and s_.get("section") != "Body":
                meta.append(f"Section: {s_['section']}")
            if s_.get("version"):
                meta.append(f"Version {s_['version']}")
            if s_.get("effective_date"):
                meta.append(f"effective {s_['effective_date']}")
            if s_.get("reference"):
                meta.append(f"Ref: {s_['reference']}")
            meta.append(f"Citation {s_.get('citation')}")
            paths = s_.get("relationship_paths") or []
            path_html = ("<div class='meta'>Graph paths: " + esc("; ".join(paths[:4])) + "</div>") if paths else ""
            st.markdown(f"""<div class="source"><div class="lbl">[{n}] {esc(s_.get('label'))}</div>
                <div class="meta">{esc(' · '.join(m for m in meta if m))}</div>{path_html}
                <div class="ex">{esc((s_.get('excerpt') or '')[:900])}</div></div>""", unsafe_allow_html=True)


def render_why(exp, model_used, msg=None):
    if not exp:
        return
    with st.expander("🛡️ Why this answer?", expanded=False):
        dec = exp.get("policy_decision")
        badge = "badge-allow" if dec == "ALLOW" else "badge-deny"
        claims = exp.get("claims") or []
        sup = sum(1 for c in claims if c.get("supported"))
        cited = sum(1 for c in claims if c.get("citations") and not c.get("invalid_citations"))
        rows = [
            ("Authorisation decision", f"<span class='badge {badge}'>{dec}</span> {esc(exp.get('policy_reason'))}"),
            ("Policy reason code", f"<code>{esc(exp.get('reason_code'))}</code>"),
            ("Authenticated persona", esc(exp.get("authenticated_persona"))),
            ("Requested resource", esc(exp.get("requested_resource"))),
            ("Relationship verification", esc(exp.get("relationship_verification"))),
            ("Sources retrieved", esc(", ".join(sorted({s['store'] for s in exp.get('retrieved_sources') or []}))
                                      or "none")),
            ("Model used", f"<code>{esc(model_used or exp.get('answer_model'))}</code> · {esc(exp.get('generation_status'))}"),
            ("Answer source", esc(SOURCE_TEXT.get(response_source(msg or {}), "-")) + (f" · outcome {esc((msg or {}).get('outcome'))}" if (msg or {}).get("outcome") else "")),
            ("Grounding status", esc(STATUS_TEXT.get(exp.get("grounding_status"), exp.get("grounding_status")))),
            ("Citation status", f"{cited}/{len(claims)} statements cited, {sup}/{len(claims)} supported"
                                if claims else "no factual statements to check"),
        ]
        if exp.get("authorized_scope"):
            rows.insert(4, ("Authorised retrieval scope", f"<code>{esc(exp['authorized_scope'][:160])}</code>"))
        for d in exp.get("denied_parts") or []:
            rows.append(("Part refused", f"{esc(d.get('resource'))} ({esc(d.get('reason_code'))})"))
        st.markdown("".join(f"<div class='why-row'><b>{k}:</b> {v}</div>" for k, v in rows), unsafe_allow_html=True)
        conf = exp.get("confidence")
        if conf:
            c = st.columns(4)
            c[0].metric("Evidence coverage", f"{conf['evidence_coverage']:.2f}")
            c[1].metric("Citation coverage", f"{conf['citation_coverage']:.2f}")
            c[2].metric("Grounding score", f"{conf['grounding_score']:.2f}")
            c[3].metric("Overall", f"{conf['overall']:.2f}", conf["label"])
            st.caption(conf.get("limitations", ""))
        for n in exp.get("notes") or []:
            st.caption(f"ℹ️ {n}")
        st.caption("Access is decided by the deterministic policy engine before retrieval; the language model "
                   "only phrases the authorised evidence and never decides permissions.")


def render_message(m, idx):
    if m["role"] == "user":
        with st.chat_message("user", avatar="🧑‍🎓"):
            st.markdown(esc(m["content"]))
            st.markdown(f"<div class='msg-meta'>{fmt_time(m.get('created_at'))}</div>", unsafe_allow_html=True)
        return
    with st.chat_message("assistant", avatar="🎓"):
        badges = []
        if m.get("historical"):
            badges.append("<span class='badge badge-hist'>Historical answer</span>")
        if m.get("withheld"):
            st.markdown(f"<div class='withheld'>🔒 {esc(m['content'])}</div>", unsafe_allow_html=True)
        elif m.get("is_refusal"):
            st.markdown(f"<div class='refusal'>{esc(m['content']).replace(chr(10), '<br/>')}</div>",
                        unsafe_allow_html=True)
            badges.append("<span class='badge badge-hist'>More detail needed</span>" if m.get("outcome") == "CLARIFICATION_REQUIRED"
                          else "<span class='badge badge-deny'>Access denied</span>")
        else:
            st.markdown(numbered(m["content"], m.get("sources")))
            src, outcome = response_source(m), m.get("outcome")
            if outcome in OUTCOME_BADGE:
                cls_, text = OUTCOME_BADGE[outcome]
                badges.append(f"<span class='badge {cls_}'>{text}</span>")
            elif src == "NO_EVIDENCE_RESPONSE":
                badges.append("<span class='badge badge-hist'>No data available</span>")
            elif m.get("explanation"):
                badges.append("<span class='badge badge-allow'>Authorised</span>")
            if src in SOURCE_TEXT:
                badges.append(f"<span class='badge badge-hist'>{SOURCE_TEXT[src]}</span>")
        meta = " · ".join(x for x in [fmt_time(m.get("created_at")), m.get("model_used")] if x)
        st.markdown(f"<div class='msg-meta'>{''.join(badges)}{esc(meta)}</div>", unsafe_allow_html=True)
        if not m.get("withheld"):
            render_sources(m.get("sources"))
            render_why(m.get("explanation"), m.get("model_used"), m)
            with st.expander("📋 Copy answer"):
                st.code(numbered(m["content"], m.get("sources")), language=None, wrap_lines=True)


def answer_pending():
    """Calls the API for the last (unanswered) user message, shown above the spinner."""
    prompt = S.messages[-1]["content"]
    body = {"message": prompt}
    if S.conv_id:
        body["conversation_id"] = S.conv_id
    with st.chat_message("assistant", avatar="🎓"):
        with st.spinner("Checking your permissions and retrieving authorised evidence… "
                        "(local CPU inference can take up to a minute)"):
            code, resp = api("POST", "/api/chat/message", json=body, timeout=240)
    if code == 200:
        d = resp["data"]
        S.conv_id = d.get("conversation_id") or S.conv_id
        S.messages.append({"role": "assistant", "content": d["answer"], "is_refusal": d["is_refusal"],
                           "reason_code": d["reason_code"], "decision_id": d["decision_id"],
                           "model_used": d.get("model_used"), "sources": d.get("sources") or [],
                           "explanation": d.get("explanation"), "response_source": d.get("response_source"),
                           "outcome": d.get("outcome"),
                           "created_at": datetime.now(timezone.utc).isoformat()})
    else:
        S.messages.pop()
        if code == 429:
            S.flash = "You are sending messages too quickly. Please wait a minute."
        elif code == 404:
            S.flash = "That conversation is not available. A new chat has been started."
            S.conv_id, S.messages = None, []
        else:
            S.flash = f"The assistant could not answer right now: {message(resp)}"


def welcome():
    u = S.user
    first = u["full_name"].split()[0] if not u.get("is_guest") else "there"
    if first.endswith("."):
        first = u["full_name"]
    hour = datetime.now(IST).hour
    greet = "Good morning" if hour < 12 else "Good afternoon" if hour < 17 else "Good evening"
    img = theme.image_data_uri("campus_arch_banner.jpg")
    st.markdown(f"""<div class="hero" style="background-image:url('{img}')"><div class="shade"></div>
        <div class="txt"><h2>{greet}{', ' + esc(first) if not u.get('is_guest') else ''}</h2><p>{INTROS.get(u['persona'], '')}</p></div></div>""",
                unsafe_allow_html=True)
    st.markdown("<div class='hint'>Suggested questions for your role. Every request is still checked by the "
                "policy engine.</div>", unsafe_allow_html=True)
    sugg = list(SUGGESTIONS.get(u["persona"], SUGGESTIONS["Visitor"]))
    if is_system_admin():  # only SYSTEM duty can see these; never suggest a question that will be refused
        sugg[1:1] = ["What is the current system health?", "Show recent policy decision audit records."]
    cols = st.columns(2)
    for i, q in enumerate(sugg):
        if cols[i % 2].button(q, key=f"sugg_{i}", use_container_width=True):
            S.pending = q
            st.rerun()


def follow_up_chips():
    last = next((m for m in reversed(S.messages) if m["role"] == "assistant"), None)
    if not last or last.get("is_refusal") or last.get("withheld") or not last.get("explanation"):
        return
    res = (last["explanation"] or {}).get("requested_resource")
    chips = FOLLOW_UPS.get(res)
    if not chips:
        return
    st.markdown("<div class='hint'>Suggested follow-ups</div>", unsafe_allow_html=True)
    cols = st.columns(3)
    for i, q in enumerate(chips):
        if cols[i].button(q, key=f"fu_{len(S.messages)}_{i}", use_container_width=True):
            S.pending = q
            st.rerun()


def chat_view():
    header()
    prompt = st.chat_input("Ask about attendance, courses, regulations, admissions or campus life…", max_chars=2000)
    prompt = (prompt or S.pending or "").strip()
    if prompt:
        S.pending = None
        S.messages.append({"role": "user", "content": prompt, "created_at": datetime.now(timezone.utc).isoformat()})
    if S.flash:
        st.info(S.flash)
        S.flash = None
    if not S.messages:
        welcome()
        return
    if any(m.get("historical") for m in S.messages):
        st.caption("Earlier answers in this conversation are marked **Historical answer**. Each was re-checked "
                   "against your current permissions before being shown; new questions get fresh answers.")
    for i, m in enumerate(S.messages):
        render_message(m, i)
    if S.messages[-1]["role"] == "user":
        answer_pending()
        st.rerun()
    follow_up_chips()


# ------------------------------------------------------------------ router
if not S.token:
    login_page()
else:
    sidebar()
    if (S.user or {}).get("must_change_password"):
        header()
        change_password_form(required=True)
    elif S.view == "password":
        header()
        change_password_form(required=False)
        if st.button("Back to chat"):
            S.view = "chat"
            st.rerun()
    elif S.view == "governance" and is_system_admin():
        import governance_view
        header()
        governance_view.render(S.token)
    else:
        chat_view()
