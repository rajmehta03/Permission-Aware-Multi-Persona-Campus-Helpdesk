# SRM KTR Campus Assistant: implementation handover (2026-11-19)

Branch `faculty-ready-completion`. This round turned the existing helpdesk into one SRM KTR-branded,
login-based chatbot shared by all five personas, without replacing the architecture (FastAPI, Streamlit,
MySQL, Neo4j, ChromaDB, Ollama with qwen2.5:3b, Python policy engine).

## 1. UI redesign and branding
- Sign-in page: "Choose Your Persona" dropdown (Student, Faculty, Parent, Administrator, Visitor (Guest)). Visitor shows only "Continue as Guest"; the other four show email, password and Forgot password. The choice is sent as `expected_persona`; the backend still reads the real persona from MySQL and rejects a mismatch with 403 and no token.
- `frontend/app.py` rewritten as a single chatbot: header (name, persona chip, verified status), sidebar
  (New chat, search, history grouped Today / Yesterday / Previous 7 Days / Older, manage conversation,
  profile, change password, sign out), welcome banner, persona-specific suggestions, context-aware
  follow-up chips, message timestamps (IST), numbered citations, "Supporting evidence & sources",
  "Why this answer?", copy answer, loading and error states.
- `frontend/ui_theme.py`: navy and gold institutional palette, text-based "SRM" mark (no official logo is
  drawn or imitated), disclaimer that this is an academic project with synthetic data.
- `frontend/assets/`: the campus photographs supplied by the project owner (Tech Park on the sign-in
  page, the main arch on the welcome banner; never behind chat messages).
- `.streamlit/config.toml`: theme colours, minimal toolbar, error details hidden.
- Removed: the 14-entry demo identity dropdown and every password that was stored in the frontend.

## 2. Sign-in and guest access
- `POST /api/auth/login` takes `{email, password}` (legacy `{username, password}` still works for scripts and
  tests). The persona is read from MySQL (`users -> roles` plus profile rows). The request schema forbids
  extra fields, so no persona can be claimed. Wrong password and unknown email return the same message, with
  equalised bcrypt timing.
- The hard-coded `SYNTHETIC_USERS` table (with plaintext passwords) was removed from
  `backend/security/authentication.py`; identities come only from the database.
- `POST /api/auth/guest`: signed Visitor token with a random `GUEST_...` subject; public scope only.
- `POST /api/auth/change-password` (policy: 10+ chars, upper, lower, digit, symbol, not the email name);
  ends every older session via `users.password_changed_at` and returns a fresh token.
- `POST /api/auth/forgot-password` (generic reply, records a request) and, for SYSTEM administrators,
  `GET /api/auth/admin/reset-requests` and `POST /api/auth/admin/reset-password` (one-time temporary
  password, must be changed at next sign-in; administrator accounts are excluded to prevent duty takeover).
  New policy resource `user_accounts` under the SYSTEM duty.
- Logout revokes the token (existing deny-list). Tokens expire after `SESSION_EXPIRE_MINUTES`.

## 3. Demo credentials
Run `.venv\Scripts\python.exe scripts\dev_accounts.py`. It writes `.dev_credentials.local.md` (git-ignored)
listing the demo accounts by persona and email, checking each password against the stored bcrypt hash.
`--reset EMAIL` gives one account a new random password. Visitors use **Continue as Guest**.

## 4. Exactly five personas, one interface
Student, Faculty, Parent, Administrator (duties SYSTEM, HR, FINANCE, EXAM, ACADEMIC) and Visitor. Every
persona sees the same chat; only suggestions, available answers and (for SYSTEM administrators) the
dashboard button differ. Every request is still authorised by the backend.

## 5. Private conversation history
- Tables `conversations` and `conversation_messages` (migration `2026_11_19_02`). Each conversation has
  `owner_user_id` from the verified token (guest sessions use their `GUEST_...` id).
- `/api/conversations`: list + search (titles and the user's own questions), create, open, rename, delete,
  clear. Someone else's id gets the same 404 as a missing id, and the attempt is written to the audit log
  (`conversation_history`, `ERR_CONVERSATION_NOT_OWNED`).
- Each assistant message stores the answer, readable sources with evidence excerpts, the explanation and the
  policy decisions that released it. Reopening re-runs those decisions for the current user; answers that
  are no longer allowed are withheld with a notice. Stored history is never sent to the LLM; follow-ups reuse
  identifiers only and are re-authorised every turn. Titles are generated from the first question and
  editable.
- Persists across refresh, logout and restart (MySQL). A browser refresh signs the user out (Streamlit
  session), and the history is there again after signing in. Guest history lives only as long as the guest
  session.

## 6. Schema changes (versioned, `backend/database/migrations.py`, applied at API start or with
`python -m backend.database.migrations`)
| Version | Change |
|---|---|
| 2026_11_19_01 | `users.must_change_password`, `users.password_changed_at` |
| 2026_11_19_02 | new tables `conversations`, `conversation_messages`, `password_reset_requests` (+ `schema_migrations`) |
| 2026_11_19_03 | drop the `audit_logs.user_id -> users` foreign key so guest-session decisions are audited (they were silently not written before; found during this work) |

## 7. Answers
`AgentResponse.sources`: label (e.g. "SRMIST Undergraduate Academic Regulations & Student Handbook 2026 —
Attendance"), kind, section, version, effective date, record reference, evidence excerpt and graph paths.
Citation tags in the answer are shown as [n] matching the numbered source list.

## 8. Governance & Trace Dashboard (SYSTEM duty only, enforced by the API)
Tabs: System health (FastAPI, MySQL, Neo4j, ChromaDB, Ollama, active model, audit chain), Authorization
analytics, Query traces (filterable; open one to see the 9 lifecycle stages reconstructed from the trace,
audit rows and hash-chained evidence), Responsible AI (live denial and evidence-on-deny counts,
persona-wise performance with benchmark traces excluded, latest evaluation, red-team and adversarial
results), Accounts (password resets), Developer tools (graph, table and vector explorers moved here).
New endpoints: `/api/governance/traces`, `/api/governance/traces/{id}`, `/api/governance/responsible-ai`.

## 9. Follow-up routing fix
"Now show the same for RA..." used to fall through to public documents. The named student is now kept on
the intent, and a follow-up takes the previous record type; the new target is then authorised from scratch
(a parent asking for an unlinked student gets `ERR_PARENT_NOT_LINKED`).

## 10. Deliverables
1. Five-persona assistant: the app.
2. Permission matrix: `docs/permission_matrix.md` (rules) and `docs/permission_matrix_verified.md` (41 live
   decisions, `python -m evaluation.permission_matrix`).
3. Adversarial tests: `docs/ADVERSARIAL_TEST_REPORT.md` (`python -m evaluation.adversarial_suite`;
   pytest `tests/adversarial`).
4. Trace dashboard: in the app (SYSTEM administrator).
5. Evaluation report: `docs/EVALUATION_REPORT.md` (`python -m evaluation.build_final_report`).

## 11. Start commands
```powershell
.venv\Scripts\python.exe -m backend.database.migrations
.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
.venv\Scripts\python.exe -m streamlit run frontend\app.py --server.port 8501
```

## 12. Known limitations
- Streamlit keeps the session in memory, so a browser refresh needs a new sign-in (history is kept).
- The intent router is rule-based; odd phrasings can route to public documents (safe, but less useful).
- qwen2.5:3b on CPU takes tens of seconds per answer, and its wording often fails the strict grounding
  checks, in which case the verified evidence is shown instead of prose.
- Password reset is administrator-assisted; no email is sent (local-first, no mail server).
- Rate limits and the token deny-list are per process.
- The governance summary runs a MySQL/Neo4j consistency check and can take a few seconds.

## 13. Audit of 2026-11-20 (branch `audit-fixes-2026-11-20`)
- Routing: 14 of 47 persona questions reached the wrong source; all fixed (`intent_router.py`). Faculty "my
  course" without a code expands to each assigned course (`orchestrator._expand_faculty_courses`); no default course.
- Faculty may read one named student's attendance/marks only for sections they teach
  (`ERR_FACULTY_STUDENT_NOT_IN_SECTION` otherwise; MySQL + Neo4j). New resource `my_access` answers "what can I access".
- Retrieval: no document search for pure record look-ups; cross-encoder floor `RERANK_MIN_SCORE` (-8.0);
  routed-category boost and floor exemption.
- Generation: verified citation attribution, meta-absence handling, row-level claim checks (course code,
  register number, titled names), false "not in the records" rejected when numeric records were released,
  15 rows per source in the prompt, `OLLAMA_NUM_CTX` 8192, `OLLAMA_REQUEST_TIMEOUT` 180.
- Config: `CHROMA_PERSIST_DIR` is read; `FRONTEND_PORT`, `ENABLE_OPENTELEMETRY`, `OLLAMA_MAX_TOKENS` removed.
- Results: 613 tests pass; 500-case evaluation 100% compliance, 0 leaks; live answers 41/44 correct.
  See [implementation_status.md](implementation_status.md).
