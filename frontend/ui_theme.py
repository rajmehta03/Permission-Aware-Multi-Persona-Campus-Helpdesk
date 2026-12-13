"""
SRM KTR Campus Assistant: visual identity.

Text-based identity only. No official SRMIST logo is shipped with the project, so none is
drawn or imitated here. The two campus photographs in frontend/assets were supplied by the
project owner for this application.
"""
import base64
from functools import lru_cache
from pathlib import Path

ASSETS = Path(__file__).resolve().parent / "assets"
APP_TITLE = "SRM KTR Campus Assistant"
APP_SUBTITLE = "Responsible AI | Permission-Aware Campus Intelligence"
DISCLAIMER = ("Academic project, Department of Computer Science & Engineering. Not an official SRMIST service. "
              "All personal records shown are synthetic demonstration data.")

PERSONA_STYLE = {
    "Student": ("🎓", "#1d4ed8"),
    "Faculty": ("📘", "#047857"),
    "Parent": ("👪", "#7c3aed"),
    "Administrator": ("🛡️", "#b45309"),
    "Visitor": ("🧭", "#475569"),
}


@lru_cache(maxsize=8)
def image_data_uri(name: str) -> str:
    p = ASSETS / name
    if not p.exists():
        return ""
    return "data:image/jpeg;base64," + base64.b64encode(p.read_bytes()).decode("ascii")


CSS = """
<style>
:root {
  --srm-navy: #0b2a5b;
  --srm-navy-2: #12408a;
  --srm-blue: #1e5bb8;
  --srm-gold: #f2b705;
  --srm-gold-soft: #fff5d6;
  --ink: #0f172a;
  --muted: #5b6577;
  --line: #e3e8f0;
  --surface: #ffffff;
  --page: #f5f7fb;
  --ok: #0f7b4a;
  --deny: #b42318;
}
html, body, [class*="css"], .stApp { font-family: "Segoe UI", "Inter", system-ui, -apple-system, sans-serif; }
.stApp { background: var(--page); }
#MainMenu, footer, [data-testid="stDecoration"] { visibility: hidden; height: 0; }
header[data-testid="stHeader"] { background: transparent; }
.block-container { padding-top: 1.2rem; padding-bottom: 6rem; max-width: 1100px; }

/* Sidebar */
section[data-testid="stSidebar"] { background: linear-gradient(180deg, var(--srm-navy) 0%, #0d3270 100%); }
section[data-testid="stSidebar"] * { color: #e8eefb; }
section[data-testid="stSidebar"] .stButton button {
  width: 100%; justify-content: flex-start; text-align: left; border-radius: 10px;
  background: transparent; border: 1px solid transparent; color: #e8eefb; padding: .38rem .7rem;
  font-size: .9rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
section[data-testid="stSidebar"] .stButton button:hover { background: rgba(255,255,255,.08); border-color: rgba(255,255,255,.12); }
section[data-testid="stSidebar"] .stButton button:focus,
section[data-testid="stSidebar"] .stButton button:active,
section[data-testid="stSidebar"] .stButton button:focus-visible { background: rgba(255,255,255,.14) !important;
  color:#fff !important; border-color: rgba(255,255,255,.25) !important; box-shadow:none !important; }
section[data-testid="stSidebar"] .stButton button[kind="primary"] {
  background: var(--srm-gold); color: var(--srm-navy) !important; font-weight: 600; border: none;
}
section[data-testid="stSidebar"] .stButton button[kind="primary"] * { color: var(--srm-navy) !important; }
section[data-testid="stSidebar"] input { background: rgba(255,255,255,.1) !important; color: #fff !important;
  border-radius: 10px !important; }
section[data-testid="stSidebar"] [data-testid="stExpander"] { background: rgba(255,255,255,.05); border-radius: 10px;
  border: 1px solid rgba(255,255,255,.12); }
section[data-testid="stSidebar"] [data-testid="stExpander"] input { color: #fff !important; }
.side-brand { display:flex; align-items:center; gap:.6rem; margin:.2rem 0 1rem 0; }
.side-brand .mark { width:38px; height:38px; border-radius:10px; background: var(--srm-gold); color: var(--srm-navy) !important;
  font-weight:800; display:flex; align-items:center; justify-content:center; font-size:.8rem; letter-spacing:.5px; }
.side-brand .name { font-weight:700; font-size:1rem; line-height:1.1; }
.side-brand .tag { font-size:.72rem; opacity:.75; }
.side-group { font-size:.72rem; text-transform:uppercase; letter-spacing:.08em; opacity:.6; margin:.9rem 0 .25rem .2rem; }
.side-profile { background: rgba(255,255,255,.07); border:1px solid rgba(255,255,255,.12); border-radius:12px;
  padding:.7rem .8rem; margin-top:.6rem; font-size:.85rem; }
.side-profile .who { font-weight:600; font-size:.92rem; }
.side-empty { opacity:.65; font-size:.82rem; padding:.3rem .2rem; }

/* Header */
.app-header { display:flex; justify-content:space-between; align-items:center; background: var(--surface);
  border:1px solid var(--line); border-radius:14px; padding:.75rem 1.1rem; margin-bottom:1rem;
  box-shadow: 0 1px 2px rgba(15,23,42,.04); }
.app-header .title { font-size:1.15rem; font-weight:700; color: var(--srm-navy); }
.app-header .subtitle { font-size:.8rem; color: var(--muted); }
.app-header .who { text-align:right; font-size:.85rem; color: var(--ink); }
.persona-chip { display:inline-block; padding:.12rem .6rem; border-radius:999px; font-size:.75rem; font-weight:600;
  color:#fff; margin-left:.35rem; }
.brand-mark { display:inline-flex; width:40px; height:40px; border-radius:11px; background: var(--srm-navy);
  color: var(--srm-gold); font-weight:800; align-items:center; justify-content:center; font-size:.78rem;
  margin-right:.7rem; letter-spacing:.5px; }

/* Welcome */
.hero { position:relative; border-radius:16px; overflow:hidden; min-height:150px; margin-bottom:1rem;
  background-size:cover; background-position:center 38%; }
.hero .shade { position:absolute; inset:0; background: linear-gradient(90deg, rgba(11,42,91,.92) 0%, rgba(11,42,91,.70) 55%, rgba(11,42,91,.25) 100%); }
.hero .txt { position:relative; padding:1.4rem 1.6rem; color:#fff; }
.hero h2 { color:#fff; margin:0 0 .25rem 0; font-size:1.55rem; }
.hero p { margin:0; opacity:.92; max-width:640px; }
.hint { color: var(--muted); font-size:.85rem; margin:.3rem 0 .5rem 0; }
.main .stButton button { border-radius: 12px; border:1px solid var(--line); background: var(--surface);
  color: var(--ink); text-align:left; justify-content:flex-start; }
.main .stButton button:hover { border-color: var(--srm-blue); color: var(--srm-blue); }

/* Messages */
[data-testid="stChatMessage"] { background: var(--surface); border:1px solid var(--line); border-radius:14px;
  padding: .8rem 1rem; margin-bottom:.6rem; }
.msg-meta { font-size:.75rem; color: var(--muted); margin-top:.2rem; }
.badge { display:inline-block; padding:.05rem .5rem; border-radius:999px; font-size:.7rem; font-weight:600; margin-right:.3rem; }
.badge-allow { background:#e7f6ee; color: var(--ok); }
.badge-deny { background:#fdecea; color: var(--deny); }
.badge-hist { background:#eef2ff; color:#3730a3; }
.badge-info { background: var(--srm-gold-soft); color:#7a5a00; }
.refusal, .withheld, .source, .why-row, [data-testid="stChatMessage"] { overflow-wrap:anywhere; }
.refusal { border-left:4px solid var(--deny); background:#fff7f6; padding:.7rem .9rem; border-radius:8px; }
.withheld { border-left:4px solid #6366f1; background:#f5f6ff; padding:.7rem .9rem; border-radius:8px; }
.source { border:1px solid var(--line); border-radius:10px; padding:.55rem .75rem; margin-bottom:.5rem; background:#fbfcfe; }
.source .lbl { font-weight:600; color: var(--srm-navy); }
.source .meta { font-size:.75rem; color: var(--muted); }
.source pre, .source .ex { white-space:pre-wrap; font-size:.82rem; color:#1f2937; margin:.35rem 0 0 0;
  background:#fff; border-left:3px solid var(--srm-gold); padding:.35rem .6rem; border-radius:4px; }
.why-row { font-size:.86rem; margin:.15rem 0; }
.why-row b { color: var(--srm-navy); }

/* Login */
.login-visual { border-radius:18px; min-height:560px; background-size:cover; background-position:center;
  position:relative; overflow:hidden; }
.login-visual .shade { position:absolute; inset:0; background: linear-gradient(180deg, rgba(11,42,91,.15) 0%, rgba(11,42,91,.88) 78%); }
.login-visual .txt { position:absolute; left:0; right:0; bottom:0; padding:1.6rem; color:#fff; }
.login-visual h1 { color:#fff; font-size:1.9rem; margin:0 0 .3rem 0; line-height:1.15; }
.login-visual p { margin:.2rem 0; opacity:.92; }
.login-card-head { display:flex; align-items:center; margin-bottom:.3rem; }
.login-card-head .t { font-weight:700; color: var(--srm-navy); font-size:1.25rem; line-height:1.1; }
.login-card-head .s { color: var(--muted); font-size:.8rem; }
.persona-row { display:flex; flex-wrap:wrap; gap:.35rem; margin:.4rem 0 .8rem 0; }
.persona-pill { font-size:.74rem; padding:.15rem .55rem; border-radius:999px; background:#eef3fb; color: var(--srm-navy); }
.fine { font-size:.74rem; color: var(--muted); margin-top:1rem; }
.stage { display:flex; gap:.6rem; align-items:flex-start; padding:.45rem .2rem; border-bottom:1px dashed var(--line); }
.stage .n { width:26px; height:26px; border-radius:50%; background: var(--srm-navy); color:#fff; font-size:.75rem;
  display:flex; align-items:center; justify-content:center; flex-shrink:0; }
.stage .st { font-weight:600; color: var(--srm-navy); }
.stage .d { font-size:.82rem; color: var(--muted); }
</style>
"""


def brand_mark() -> str:
    return '<span class="brand-mark">SRM<br/></span>'
