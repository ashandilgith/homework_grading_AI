import io
import json
import os
import re
import tempfile
import zipfile
from datetime import datetime
import datetime as _dt

import pandas as pd
import streamlit as st
from dotenv import load_dotenv
from fpdf import FPDF

load_dotenv()

# Streamlit Cloud keeps settings in st.secrets; copy top-level values into the environment
# so every module (db_utils, grader_engine) sees them, even after a secrets edit.
try:
    for _k, _v in st.secrets.items():
        if isinstance(_v, (str, int, float, bool)):
            os.environ[_k] = str(_v)
        elif hasattr(_v, "items"):
            # a value pasted under a [section] header still counts (e.g. DATABASE_URL)
            for _k2, _v2 in _v.items():
                if _k2 in ("DATABASE_URL",) and isinstance(_v2, str) and not os.environ.get(_k2):
                    os.environ[_k2] = _v2
except Exception:
    pass

# Optional services: the app keeps working (stateless) if any of these fail.
DB_STATUS = "not configured (DATABASE_URL not set) - using a temporary local file"
try:
    import db_utils
    db_utils.init_connection_pool()
    DB_STATUS = f"{db_utils.BACKEND} - connected"
    if db_utils.BACKEND == "sqlite" and os.environ.get("DATABASE_URL"):
        DB_STATUS = "sqlite - DATABASE_URL is set but was not used"
except Exception as _db_err:
    _msg = re.sub(r"://[^@\s]+@", "://***@", str(_db_err))[:300]
    DB_STATUS = f"FAILED to connect: {type(_db_err).__name__}: {_msg}"
    db_utils = None

try:
    import storage_utils
except Exception:
    storage_utils = None

try:
    import overnight
except Exception:
    overnight = None

try:
    import class_uploads
except Exception:
    class_uploads = None

try:
    import grader_engine
    GRADER_ERROR = None if (getattr(grader_engine, "api_key", None) or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")) else "no Gemini API key is set"
except Exception as _e:
    grader_engine = None
    GRADER_ERROR = str(_e)

APP_NAME = "Eskwela"
CONTACT_WHATSAPP = os.environ.get("CONTACT_WHATSAPP", "")  # e.g. 94771234567
CONTACT_EMAIL = os.environ.get("CONTACT_EMAIL", "")
AVG_TOKENS_PER_PAPER = int(os.environ.get("AVG_TOKENS_PER_PAPER", "55000"))

st.set_page_config(page_title=f"{APP_NAME} | AI marking for teachers", page_icon="✅", layout="wide")

# ---------------------------------------------------------------------------
# STYLE
# ---------------------------------------------------------------------------
st.markdown(
    """
<style>
@import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap');

:root {
  --ink: #1B1F3B;
  --ink-soft: #4A4F6A;
  --paper: #F7F5F0;
  --card: #FFFFFF;
  --line: #E6E2D8;
  --accent: #F2A93B;
  --accent-deep: #D98A12;
  --ok: #1F9D55;
  --part: #D97706;
  --bad: #C2410C;
}

html, body, [class*="css"], .stApp, .stMarkdown, button, input, textarea {
  font-family: 'Plus Jakarta Sans', system-ui, sans-serif !important;
}
.stApp { background: var(--paper); color: var(--ink); }
.block-container { padding-top: 1.6rem; max-width: 1180px; }
h1, h2, h3, h4 { color: var(--ink) !important; letter-spacing: -0.01em; }
p, label, li, span { color: var(--ink); }

/* Sidebar */
section[data-testid="stSidebar"] { background: var(--ink); }
section[data-testid="stSidebar"] * { color: #EDEBF5 !important; }
section[data-testid="stSidebar"] input { color: var(--ink) !important; -webkit-text-fill-color: var(--ink) !important; background: #fff !important; }
section[data-testid="stSidebar"] .stProgress > div > div > div > div { background: var(--accent); }

/* Hero */
.hero { display:flex; justify-content:space-between; align-items:flex-end; gap:24px;
        border-bottom: 1px solid var(--line); padding-bottom: 18px; margin-bottom: 22px; }
.hero .brand { font-size: 14px; font-weight: 700; letter-spacing: .14em; text-transform: uppercase; color: var(--accent-deep); }
.hero h1 { font-size: 40px; line-height: 1.1; margin: 6px 0 8px 0; font-weight: 800; }
.hero p { color: var(--ink-soft); font-size: 16px; margin: 0; max-width: 640px; }
.hero .pill { background: var(--card); border: 1px solid var(--line); border-radius: 999px;
              padding: 8px 14px; font-size: 13px; color: var(--ink-soft); white-space: nowrap; }

/* Step cards */
.step { background: var(--card); border: 1px solid var(--line); border-radius: 14px; padding: 16px 18px; height: 100%; }
.step .n { display:inline-flex; width:26px; height:26px; border-radius:50%; background: var(--ink); color:#fff;
           align-items:center; justify-content:center; font-size:13px; font-weight:700; margin-right:8px; }
.step b { font-size: 15px; }
.step p { color: var(--ink-soft); font-size: 13.5px; margin: 8px 0 0 0; }

/* Uploaders & inputs */
[data-testid="stFileUploaderDropzone"], [data-testid="stFileUploadDropzone"] {
  background: var(--card) !important; border: 1.5px dashed #CFC8B8 !important; border-radius: 12px !important; }
[data-testid="stFileUploaderDropzone"] button, [data-testid="stFileUploadDropzone"] button {
  background: var(--ink) !important; color: #fff !important; border: none !important; border-radius: 8px !important; }
[data-testid="stFileUploaderDropzone"] button *, [data-testid="stFileUploadDropzone"] button * { color: #fff !important; }
div[data-baseweb="input"], div[data-baseweb="base-input"] { background: var(--card) !important; border-radius: 8px !important; }

/* Primary button */
.stButton > button[kind="primary"], .stDownloadButton > button[kind="primary"] {
  background: var(--accent) !important; color: var(--ink) !important; border: none !important;
  font-weight: 700 !important; border-radius: 10px !important; padding: .6rem 1.2rem !important; }
.stButton > button[kind="primary"]:hover { background: var(--accent-deep) !important; color: #fff !important; }
.stButton > button[kind="primary"]:disabled { background: #E9E4D8 !important; color: #9A968C !important; }

/* Tabs */
.stTabs [data-baseweb="tab-list"] { gap: 28px; border-bottom: 1px solid var(--line); }
.stTabs [data-baseweb="tab"] { background: transparent !important; color: var(--ink-soft); font-weight: 600; padding: 10px 0; }
.stTabs [aria-selected="true"] { color: var(--ink) !important; }
.stTabs [data-baseweb="tab-highlight"] { background: var(--accent) !important; height: 3px; }

/* Result cards */
.stProgress div[role="progressbar"] > div > div { background: var(--accent) !important; }
.score-chip { display:inline-block; padding: 4px 10px; border-radius: 999px; font-weight: 700; font-size: 13px; }
.chip-high { background: #E3F4EA; color: var(--ok); }
.chip-mid { background: #FDF0DC; color: var(--part); }
.chip-low { background: #FBE6DC; color: var(--bad); }
.note { background: #FFF8EA; border: 1px solid #F5DDAE; border-radius: 12px; padding: 12px 14px; font-size: 14px; color: var(--ink); }
.small { font-size: 12.5px; color: var(--ink-soft); }
footer { visibility: hidden; }
header[data-testid="stHeader"] { background: transparent; }
[data-testid="stToolbar"] { display: none; }

/* Brand mark */
.logo { display:flex; align-items:center; gap:10px; font-weight:800; font-size:18px; color: var(--ink); letter-spacing:-.01em; }
.logo .mark { width:32px; height:32px; border-radius:9px; background: var(--ink); display:flex; align-items:center; justify-content:center; }
.logo .tag { font-size:11px; font-weight:700; color: var(--accent-deep); background:#FDF0DC; padding:3px 8px; border-radius:999px; letter-spacing:.04em; }

/* Hero v2 */
.hero2 { display:grid; grid-template-columns: 1.25fr 1fr; gap: 36px; align-items:center; margin: 18px 0 26px 0; }
.hero2 h1 { font-size: 44px; line-height: 1.06; font-weight: 800; margin: 0 0 14px 0; letter-spacing:-.025em; }
.hero2 h1 em { font-style: normal; background: linear-gradient(transparent 62%, #F8D9A0 62%); }
.hero2 p.lead { color: var(--ink-soft); font-size: 16.5px; line-height: 1.55; margin: 0 0 16px 0; }
.ticks { display:flex; flex-wrap:wrap; gap: 8px 18px; font-size: 13.5px; color: var(--ink-soft); }
.ticks span::before { content: "✓"; color: var(--ok); font-weight: 800; margin-right: 6px; }
.preview { background: var(--card); border:1px solid var(--line); border-radius: 18px; padding: 18px 20px;
           box-shadow: 0 1px 2px rgba(27,31,59,.04), 0 18px 40px -18px rgba(27,31,59,.25); transform: rotate(.6deg); }
.preview .top { display:flex; justify-content:space-between; align-items:center; margin-bottom: 12px; }
.preview .who { font-weight: 700; font-size: 15px; }
.preview .sub { font-size: 12px; color: var(--ink-soft); }
.preview .big { font-size: 26px; font-weight: 800; }
.qrow { display:grid; grid-template-columns: 42px 1fr 46px; gap: 10px; align-items:center; font-size: 13px; padding: 5px 0; border-top: 1px solid #F1EEE6; }
.bar { height: 7px; background: #F1EEE6; border-radius: 99px; overflow:hidden; }
.bar > i { display:block; height:100%; border-radius: 99px; }
.preview .label { margin-top: 10px; font-size: 11px; color: #9A968C; text-align:right; }
@media (max-width: 760px) { .hero2 { grid-template-columns: 1fr; } .hero2 h1 { font-size: 30px; } .preview { transform:none; } }

/* Card containers (st.container(border=True)) */
div[data-testid="stVerticalBlockBorderWrapper"],
div[data-testid="stColumn"] div[data-testid="stVerticalBlock"]:has(> div .card-h) {
  background: var(--card); border-color: var(--line) !important; border-radius: 16px !important;
  box-shadow: 0 1px 2px rgba(27,31,59,.04); }
div[data-testid="stColumn"] div[data-testid="stVerticalBlock"]:has(> div .card-h) [data-testid="stFileUploaderDropzone"] { background: #FBFAF6 !important; }
.stTabs [role="tab"][aria-selected="true"] { box-shadow: inset 0 -3px 0 var(--accent); }
.stTabs [role="tab"] p { font-weight: 600; }
.card-h { display:flex; align-items:center; gap:10px; margin-bottom: 2px; }
.card-h .n { display:inline-flex; width:26px; height:26px; border-radius:50%; background: var(--ink); color:#fff; align-items:center; justify-content:center; font-size:13px; font-weight:700; }
.card-h b { font-size: 15.5px; }
.card-p { color: var(--ink-soft); font-size: 13px; margin: 4px 0 6px 36px; }

/* Results */
.kpis { display:grid; grid-template-columns: repeat(3, 1fr); gap: 14px; margin: 6px 0 14px 0; }
.kpi { background: var(--card); border:1px solid var(--line); border-radius: 14px; padding: 14px 16px; }
.kpi .k { font-size: 12.5px; color: var(--ink-soft); font-weight: 600; }
.kpi .v { font-size: 30px; font-weight: 800; letter-spacing: -.02em; margin-top: 2px; }
.roster { background: var(--card); border:1px solid var(--line); border-radius: 16px; overflow:hidden; margin: 12px 0 14px 0; }
.rrow { display:grid; grid-template-columns: 1.4fr 1fr 2fr 70px; gap: 14px; align-items:center; padding: 11px 16px; border-top: 1px solid #F1EEE6; font-size: 14px; }
.rrow.head { border-top: none; background: #FBFAF6; font-size: 12px; font-weight: 700; color: var(--ink-soft); text-transform: uppercase; letter-spacing: .05em; }
.rrow .nm { font-weight: 700; }
.rrow .fl { color: var(--ink-soft); font-size: 12.5px; overflow:hidden; text-overflow: ellipsis; white-space: nowrap; }
.rrow .sc { font-weight: 700; text-align: right; }
.qtable { border:1px solid var(--line); border-radius: 12px; overflow:hidden; margin: 8px 0 12px 0; background: var(--card); }
.qt { display:grid; grid-template-columns: 56px 92px 120px 1fr; gap: 12px; align-items:center; padding: 9px 14px; border-top:1px solid #F1EEE6; font-size: 13.5px; }
.qt.head { border-top:none; background:#FBFAF6; font-size:11.5px; font-weight:700; color: var(--ink-soft); text-transform: uppercase; letter-spacing:.05em; }
.qt .q { font-weight: 800; }
.qt .m { font-weight: 700; }
.pill2 { display:inline-block; padding: 3px 9px; border-radius: 999px; font-size: 11.5px; font-weight: 700; }
.p-CORRECT { background:#E3F4EA; color: var(--ok); }
.p-PARTIAL { background:#FDF0DC; color: var(--part); }
.p-INCORRECT { background:#FBE6DC; color: var(--bad); }
.p-UNATTEMPTED { background:#EEF0F1; color:#6B7680; }
.p-NOT { background:#F1F2F6; color:#8A8FA3; }
.summ { display:grid; grid-template-columns: repeat(3,1fr); gap: 12px; margin-top: 4px; }
.summ div { background:#FBFAF6; border:1px solid #F1EEE6; border-radius: 12px; padding: 12px 14px; font-size: 13.5px; color: var(--ink); }
.summ b { display:block; font-size: 12px; text-transform: uppercase; letter-spacing:.05em; color: var(--ink-soft); margin-bottom: 4px; }
@media (max-width: 760px) { .rrow { grid-template-columns: 1fr 70px; } .rrow .fl, .rrow .br { display:none; } .qt { grid-template-columns: 48px 70px 1fr; } .qt .why { grid-column: 1 / -1; } .summ, .kpis { grid-template-columns: 1fr; } }
@media (max-width: 760px) {
  .hero { flex-direction: column; align-items: flex-start; }
  .hero h1 { font-size: 28px; }
  .hero .pill { white-space: normal; }
}
</style>
""",
    unsafe_allow_html=True,
)


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------
def get_secret_quotas():
    """Parses TUTOR_QUOTAS='user:token_limit,user2:token_limit' into a dict."""
    users = {}
    for entry in os.environ.get("TUTOR_QUOTAS", "").split(","):
        if ":" in entry:
            name, limit = entry.split(":", 1)
            try:
                users[name.strip()] = int(limit.strip())
            except ValueError:
                pass
    return users


def get_overrides():
    if not db_utils:
        return {}
    try:
        return db_utils.get_admin_overrides()
    except Exception:
        return {}


SL_OFFSET = _dt.timedelta(hours=5, minutes=30)   # Sri Lanka time, for demo end dates


def _as_utc_naive(t):
    if isinstance(t, str):
        t = _dt.datetime.fromisoformat(t)
    if getattr(t, "tzinfo", None):
        t = t.replace(tzinfo=None) - (t.utcoffset() or _dt.timedelta(0))
    return t


def sl_day(t):
    """The Sri Lanka calendar day of a stored UTC time."""
    return (_as_utc_naive(t) + SL_OFFSET).date()


def sl_date(t):
    try:
        return f"{sl_day(t):%d %b %Y}"
    except Exception:
        return str(t)


def code_expired(ov):
    """True when a code's 'Active until' date (stored in UTC) has passed."""
    until = (ov or {}).get("active_until")
    if not until:
        return False
    if isinstance(until, str):
        try:
            until = _dt.datetime.fromisoformat(until)
        except ValueError:
            return False
    if getattr(until, "tzinfo", None):
        until = until.replace(tzinfo=None) - (until.utcoffset() or _dt.timedelta(0))
    return _dt.datetime.utcnow() > until


def get_authorized_users():
    """Codes from Secrets, plus codes and limits set in the Admin tab (Admin wins)."""
    users = get_secret_quotas()
    for code, ov in get_overrides().items():
        if ov.get("disabled") or code_expired(ov):
            users.pop(code, None)
        elif ov.get("limit_tokens"):
            users[code] = int(ov["limit_tokens"])
    return users


# Models the Admin tab can give a tutor code. Recommended: economy = gemini-3.5-flash-lite, premium = gemini-3.1-pro-preview.
MODEL_CHOICES = {
    "gemini-3.5-flash-lite": "Gemini 3.5 Flash-Lite (economy, recommended)",
    "gemini-3.1-flash-lite": "Gemini 3.1 Flash-Lite (economy, older)",
    "gemini-3.8-flash": "Gemini 3.8 Flash (middle)",
    "gemini-3.1-pro-preview": "Gemini 3.1 Pro (premium / accurate, recommended)",
    "gpt-6-luna": "OpenAI GPT-6 Luna (low cost, untested)",
    "gpt-6-sol": "OpenAI GPT-6 Sol (high cost, untested)",
}
RECOMMENDED_MODELS = {"economy": "gemini-3.5-flash-lite", "premium": "gemini-3.1-pro-preview"}
DEFAULT_KEEP_DAYS = 1
UNIT_TOKENS = AVG_TOKENS_PER_PAPER   # 1 unit = 55,000 tokens, about one typical paper


def get_profile(code):
    """Everything the Admin tab sets for a tutor code, with defaults for codes that only exist in Secrets."""
    ov = get_overrides().get(code, {}) if code else {}
    lim = ov.get("limit_tokens") or get_secret_quotas().get(code, 0)
    env_overnight = bool(overnight and code and overnight.is_overnight_code(code))
    return {
        "code": code,
        "display_name": ov.get("display_name") or "",
        "limit_tokens": int(lim or 0),
        "units": round((lim or 0) / UNIT_TOKENS, 2),
        "model": ov.get("model") or os.environ.get("GEMINI_MODEL", RECOMMENDED_MODELS["economy"]),
        "keep_days": int(ov.get("keep_days") or DEFAULT_KEEP_DAYS),
        "mode": ov.get("mode") or ("overnight" if env_overnight else "instant"),
        "disabled": bool(ov.get("disabled")),
        "active_until": ov.get("active_until"),
        "expired": code_expired(ov),
        "in_admin": bool(ov),
    }


def get_usage(username):
    if not db_utils:
        return 0, 0
    try:
        return db_utils.get_tutor_usage(username)
    except Exception:
        return 0, 0


def contact_line():
    bits = []
    if CONTACT_WHATSAPP:
        bits.append(f"[WhatsApp us](https://wa.me/{CONTACT_WHATSAPP})")
    if CONTACT_EMAIL:
        bits.append(f"[{CONTACT_EMAIL}](mailto:{CONTACT_EMAIL})")
    return " · ".join(bits) if bits else "Message the Eskwela Facebook page"


def chip(score, total):
    pct = (score / total * 100) if total else 0
    cls = "chip-high" if pct >= 75 else "chip-mid" if pct >= 50 else "chip-low"
    return f'<span class="score-chip {cls}">{score:g} / {total:g} · {pct:.0f}%</span>'


def esc(x):
    import html
    return html.escape(str(x))


def bar_color(pct):
    return "#1F9D55" if pct >= 75 else "#D97706" if pct >= 50 else "#C2410C"


def bar(pct):
    pct = max(0, min(100, pct))
    return f'<div class="bar"><i style="width:{pct:.0f}%;background:{bar_color(pct)}"></i></div>'


def parse_report_header(feedback):
    """Pulls student name and max marks out of the engine's report text."""
    name = re.search(r"\*\*Student Name:\*\*\s*(.+)", feedback)
    total = re.search(r"VERIFIED SCORE:\*\*\s*([\d.]+)\s*/\s*([\d.]+)", feedback)
    return (
        name.group(1).strip() if name else "Unknown Student",
        float(total.group(2)) if total else 0.0,
    )


# ---------------------------------------------------------------------------
# PDF REPORT
# ---------------------------------------------------------------------------
INK = (27, 31, 59)
ACCENT = (242, 169, 59)


class AestheticReport(FPDF):
    def header(self):
        self.set_fill_color(*INK)
        self.rect(0, 0, 210, 22, "F")
        self.set_fill_color(*ACCENT)
        self.rect(0, 22, 210, 1.5, "F")
        self.set_xy(12, 7)
        self.set_font("Arial", "B", 14)
        self.set_text_color(255, 255, 255)
        self.cell(0, 8, "Eskwela  |  Marking Report", 0, 0, "L")
        self.set_font("Arial", "", 9)
        self.set_xy(-70, 7)
        self.cell(58, 8, datetime.now().strftime("%d %b %Y"), 0, 0, "R")
        self.ln(22)

    def footer(self):
        self.set_y(-14)
        self.set_font("Arial", "I", 8)
        self.set_text_color(130, 130, 130)
        self.cell(0, 10, f"Marked with AI against your marking scheme. Please review before sharing.  Page {self.page_no()}", 0, 0, "C")


STATUS_COLORS = {
    "CORRECT": (31, 157, 85),
    "PARTIAL": (217, 119, 6),
    "INCORRECT": (194, 65, 12),
    "UNATTEMPTED": (127, 140, 141),
    "NOT MARKED": (150, 155, 170),
}


def parse_questions(feedback):
    """Returns [{q, status, score, max, reason}] from the engine's report text."""
    rows = []
    pattern = re.compile(
        r"\*\*(Q[^*]+)\*\*\s*\nStatus:\s*(.+?)\s*\nScore:\s*([\d.]+)\s*/\s*([\d.]+)\s*\nFeedback:\s*(.*)"
    )
    for m in pattern.finditer(feedback):
        rows.append({"q": m.group(1).strip(), "status": m.group(2).strip().upper(),
                     "score": m.group(3), "max": m.group(4), "reason": m.group(5).strip()})
    return rows


def _status_color(status):
    for key in ("NOT MARKED", "UNATTEMPTED", "INCORRECT", "PARTIAL", "CORRECT"):
        if key in status:
            return STATUS_COLORS[key]
    return (0, 0, 0)


def create_pdf_report(feedback_text, student_filename, out_dir):
    pdf = AestheticReport()
    pdf.add_page()
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.set_left_margin(14)
    pdf.set_right_margin(14)
    W = 182  # usable width

    safe = feedback_text.encode("latin-1", "replace").decode("latin-1")
    name, _ = parse_report_header(safe)
    total = re.search(r"VERIFIED SCORE:\*\*\s*([\d.]+)\s*/\s*([\d.]+)", safe)
    questions = parse_questions(safe)

    # Score banner
    pdf.set_fill_color(253, 240, 220)
    pdf.set_text_color(*INK)
    pdf.set_font("Arial", "B", 13)
    pdf.cell(W * 0.6, 14, "  " + name, 0, 0, "L", True)
    pdf.set_font("Arial", "B", 18)
    if total:
        got, out = float(total.group(1)), float(total.group(2))
        pct = f"  ({got / out * 100:.0f}%)" if out else ""
        pdf.cell(W * 0.4, 14, f"{total.group(1)} / {total.group(2)}{pct}  ", 0, 1, "R", True)
    else:
        pdf.cell(W * 0.4, 14, "", 0, 1, "R", True)
    pdf.ln(4)

    if not questions:
        # Fallback (e.g. a formatting error): print the text as-is
        pdf.set_font("Arial", "", 10)
        pdf.set_text_color(50, 50, 50)
        pdf.multi_cell(0, 5.5, safe.replace("*", ""))
    else:
        # Marks summary table
        pdf.set_font("Arial", "B", 12)
        pdf.cell(0, 8, "MARKS BY QUESTION", 0, 1, "L")
        pdf.set_fill_color(*INK)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Arial", "B", 9.5)
        cols = [(40, "Question", "L"), (40, "Marks", "C"), (W - 80, "Result", "L")]
        for w, h, al in cols:
            pdf.cell(w, 7, "  " + h if al == "L" else h, 0, 0, al, True)
        pdf.ln()
        pdf.set_font("Arial", "", 9.5)
        for i, q in enumerate(questions):
            fill = i % 2 == 0
            pdf.set_fill_color(247, 245, 240)
            pdf.set_text_color(*INK)
            pdf.cell(40, 6.5, "  " + q["q"], 0, 0, "L", fill)
            pdf.set_font("Arial", "B", 9.5)
            pdf.cell(40, 6.5, f"{q['score']} / {q['max']}", 0, 0, "C", fill)
            pdf.set_font("Arial", "B", 9.5)
            pdf.set_text_color(*_status_color(q["status"]))
            pdf.cell(W - 80, 6.5, "  " + q["status"].title(), 0, 1, "L", fill)
            pdf.set_font("Arial", "", 9.5)
        pdf.set_draw_color(*ACCENT)
        pdf.set_line_width(0.6)
        pdf.line(14, pdf.get_y(), 196, pdf.get_y())
        pdf.ln(6)

        # Detailed breakdown: marks on every question header
        pdf.set_text_color(*INK)
        pdf.set_font("Arial", "B", 12)
        pdf.cell(0, 8, "FEEDBACK BY QUESTION", 0, 1, "L")
        for q in questions:
            if pdf.get_y() > 260:
                pdf.add_page()
            pdf.ln(2)
            pdf.set_font("Arial", "B", 11)
            pdf.set_text_color(*INK)
            pdf.cell(W - 60, 7, q["q"], 0, 0, "L")
            pdf.cell(60, 7, f"{q['score']} / {q['max']} marks", 0, 1, "R")
            pdf.set_font("Arial", "B", 9)
            pdf.set_text_color(*_status_color(q["status"]))
            pdf.cell(0, 5, q["status"].title(), 0, 1, "L")
            pdf.set_font("Arial", "", 10)
            pdf.set_text_color(50, 50, 50)
            pdf.multi_cell(0, 5.5, q["reason"].replace("*", ""))
            pdf.set_draw_color(230, 226, 216)
            pdf.set_line_width(0.2)
            pdf.line(14, pdf.get_y() + 1.5, 196, pdf.get_y() + 1.5)
            pdf.ln(3)

        # Summary
        summary = safe.split("### Overall Performance Summary", 1)
        if len(summary) == 2:
            pdf.ln(4)
            pdf.set_font("Arial", "B", 12)
            pdf.set_text_color(*INK)
            pdf.cell(0, 8, "OVERALL", 0, 1, "L")
            pdf.set_draw_color(*ACCENT)
            pdf.set_line_width(0.6)
            pdf.line(14, pdf.get_y(), 196, pdf.get_y())
            pdf.ln(2)
            for raw in summary[1].split("\n"):
                line = raw.strip()
                if not line:
                    continue
                if line.startswith("**") and line.endswith(":**"):
                    pdf.ln(2)
                    pdf.set_font("Arial", "B", 10.5)
                    pdf.set_text_color(*INK)
                    pdf.cell(0, 6, line.replace("*", ""), 0, 1, "L")
                else:
                    pdf.set_font("Arial", "", 10)
                    pdf.set_text_color(50, 50, 50)
                    pdf.multi_cell(0, 5.5, line.replace("*", ""))

    base = os.path.splitext(os.path.basename(student_filename))[0]
    path = os.path.join(out_dir, f"Report_{base}.pdf")
    pdf.output(path)
    return path


# ---------------------------------------------------------------------------
# SESSION STATE
# ---------------------------------------------------------------------------
st.session_state.setdefault("results", [])  # list of dicts, survives download clicks
st.session_state.setdefault("tutor", "")

authorized_users = get_authorized_users()



# ---------------------------------------------------------------------------
# MARKING SETTINGS PER CODE
# Defaults can be set by us in Secrets (TUTOR_SETTINGS = '{"LEARNOVA": {"spelling": "ignore"}}');
# a teacher's own saved settings (database) take priority.
SPELLING_OPTIONS = {"scheme": "Follow the marking scheme", "ignore": "Ignore spelling mistakes",
                    "deduct": "Deduct marks for spelling mistakes"}


def load_settings(code):
    out = {}
    try:
        out.update(json.loads(os.environ.get("TUTOR_SETTINGS", "") or "{}").get(code, {}))
    except Exception:
        pass
    if db_utils and code:
        try:
            out.update(db_utils.get_tutor_settings(code))
        except Exception:
            pass
    return out


IMG_TYPES = ("jpg", "jpeg", "png")


def images_to_pdf(blobs):
    """Phone photos (JPG/PNG bytes) -> one PDF, one page per photo, EXIF rotation applied."""
    from PIL import Image, ImageOps
    pages = []
    for b in blobs:
        im = ImageOps.exif_transpose(Image.open(io.BytesIO(b))).convert("RGB")
        if max(im.size) > 2400:  # keep requests small; still very readable
            im.thumbnail((2400, 2400))
        pages.append(im)
    out = io.BytesIO()
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:], resolution=200)
    return out.getvalue()


def to_pdf_bytes(files):
    """Uploaded files (PDFs and/or photos) -> one PDF's bytes."""
    files = list(files)
    pdfs = [f for f in files if not f.name.lower().endswith(IMG_TYPES)]
    imgs = [bytes(f.getbuffer()) for f in files if f.name.lower().endswith(IMG_TYPES)]
    if len(files) == 1 and pdfs:
        return bytes(pdfs[0].getbuffer())
    if not pdfs:
        return images_to_pdf(imgs)
    from pypdf import PdfReader, PdfWriter
    w = PdfWriter()
    for f in files:
        data = bytes(f.getbuffer())
        if f.name.lower().endswith(IMG_TYPES):
            data = images_to_pdf([data])
        for pg in PdfReader(io.BytesIO(data)).pages:
            w.add_page(pg)
    out = io.BytesIO(); w.write(out)
    return out.getvalue()


MAX_PAGES = 8   # one paper = up to 8 pages (package rule)


def make_thumbs(files, h=160):
    """Small JPEG previews of the photo pages (PDF pages are not previewed)."""
    from PIL import Image, ImageOps
    out = []
    for f in files:
        if not f.name.lower().endswith(IMG_TYPES):
            continue
        try:
            im = ImageOps.exif_transpose(Image.open(io.BytesIO(bytes(f.getbuffer())))).convert("RGB")
            im.thumbnail((h, h))
            b = io.BytesIO(); im.save(b, "JPEG", quality=70); out.append(b.getvalue())
        except Exception:
            pass
    return out


APP_SETTINGS_KEY = "__app__"   # app-wide switches, stored in tutor_settings under this reserved name


def app_settings():
    """App-wide switches set in Admin. Defaults: page check on."""
    out = {"page_check": str(os.environ.get("PAGE_CHECK", "1")).strip() not in ("0", "false", "off")}
    if db_utils:
        try:
            out.update(db_utils.get_tutor_settings(APP_SETTINGS_KEY) or {})
        except Exception:
            pass
    return out


def page_check_on():
    return bool(app_settings().get("page_check", True))


def student_uploads_on():
    """Student QR uploads are OFF by default (Google's Gemini terms: the app must not be used by people under 18).
    Admin can switch them back on."""
    return bool(app_settings().get("student_uploads", False))


def current_settings():
    ss = st.session_state
    return {"spelling": ss.get("set_spelling", "scheme"), "spelling_penalty": ss.get("set_penalty", 1),
            "spelling_cap": ss.get("set_cap", 2), "rules": (ss.get("set_rules") or "").strip(),
            "skip": (ss.get("set_skip") or "").strip()}


# ---------------------------------------------------------------------------
# STUDENT UPLOAD PAGE (class QR link: ?class=<token>) - no teacher UI at all
# ---------------------------------------------------------------------------
_SVG_TICK = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none"><path d="M5 12.5l4.2 4.2L19 7" stroke="#F2A93B" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></svg>'


def pdf_page_count(b):
    try:
        from pypdf import PdfReader
        return len(PdfReader(io.BytesIO(b)).pages)
    except Exception:
        return 1


def render_student_upload(token):
    st.markdown("<style>[data-testid=stSidebar],[data-testid=stSidebarCollapsedControl]{display:none}</style>",
                unsafe_allow_html=True)
    st.markdown(f'<div class="logo"><div class="mark">{_SVG_TICK}</div>Eskwela <span class="tag">CLASS UPLOAD</span></div>',
                unsafe_allow_html=True)
    if not (class_uploads and db_utils and (getattr(db_utils, "BACKEND", "") != "sqlite" or os.environ.get("CLASS_UPLOADS_SQLITE") == "1")):
        st.error("Class uploads aren't available right now. Please send your paper to your teacher.")
        return
    if not student_uploads_on():
        st.info("Class uploads are closed. Please hand your paper to your teacher.")
        return
    try:
        cls = class_uploads.get_class(token)
    except Exception:
        cls = None
    if not cls:
        st.error("This class link isn't valid. Please check the QR code with your teacher.")
        return
    st.markdown(f"## {esc(cls['name'])}")
    if not cls["open"]:
        st.warning("Your teacher has closed uploads for this class.")
        return
    if st.session_state.get("sent_ok") == token:
        st.success(st.session_state.get("sent_msg", "Received."))
        if st.button("Send another paper"):
            st.session_state.sent_ok = None
            st.rerun()
        return
    people = class_uploads.roster(token)
    labels = {p["id"]: p["name"] + (f"  ({p['index_no']})" if p["index_no"] else "") for p in people}
    sid = st.selectbox("Your name", [None] + list(labels),
                       format_func=lambda k: "Choose your name" if k is None else labels[k])
    pin = st.text_input("Your PIN (from your teacher)", max_chars=8)
    files = st.file_uploader("Photos or PDF of your answer pages", type=["pdf", *IMG_TYPES],
                             accept_multiple_files=True,
                             help="Write your name and a page number on every page. Take photos flat, in good light.")
    order = []
    if files:
        st.markdown("**Check the page order.** Change the numbers if a page is in the wrong place.")
        cols = st.columns(min(4, len(files)))
        for i, f in enumerate(files):
            with cols[i % len(cols)]:
                if f.name.lower().endswith(IMG_TYPES):
                    st.image(f, use_container_width=True)
                else:
                    st.markdown(f"PDF: {esc(f.name)}")
                pos = st.number_input("Page", min_value=1, max_value=len(files), value=i + 1, key=f"pos_{i}_{f.name}")
                order.append((pos, i, f))
    own = st.checkbox("These are my own answers.")
    if st.button("Send my paper", type="primary"):
        if not sid:
            st.error("Choose your name first.")
            return
        if not pin:
            st.error("Enter the PIN your teacher gave you.")
            return
        if not files:
            st.error("Add the photos or PDF of your pages.")
            return
        if not own:
            st.error("Tick the box to confirm these are your own answers.")
            return
        ok, msg = class_uploads.check_pin(token, sid, pin)
        if not ok:
            st.error(msg)
            return
        positions = [p for p, _, _ in order]
        if len(set(positions)) != len(positions):
            st.error("Two pages have the same number. Give each page its own number.")
            return
        ordered = [f for _, _, f in sorted(order, key=lambda t: (t[0], t[1]))]
        try:
            pdf = to_pdf_bytes(ordered)
        except Exception as e:
            st.error(f"Couldn't read one of the files: {e}")
            return
        n = pdf_page_count(pdf)
        class_uploads.add_submission(token, sid, pdf, n)
        st.session_state.sent_ok = token
        st.session_state.sent_msg = (f"Thanks, {labels[sid].split('  (')[0]}. Your {n} page{'s' if n != 1 else ''} "
                                     "reached your teacher. You can close this page.")
        st.rerun()
    st.caption("Your paper goes only to your teacher, is stored encrypted, and is deleted once it's marked (or after a few days if it isn't).")


_class_token = st.query_params.get("class")
if _class_token:
    render_student_upload(_class_token)
    st.stop()


# SIDEBAR: SIGN IN + CREDITS
# ---------------------------------------------------------------------------
with st.sidebar:
    st.markdown(f"### {APP_NAME}")
    st.caption("AI marking for tutors and schools")
    tutor_input = st.text_input("Your tutor code", value=st.session_state.tutor, placeholder="e.g. nimali").strip()
    st.session_state.tutor = tutor_input

    is_authorized = False
    profile = get_profile(tutor_input)
    if tutor_input:
        if tutor_input in authorized_users:
            limit = authorized_users[tutor_input]
            used_tokens, papers_done = get_usage(tutor_input)
            # Counted in full-paper units (AVG_TOKENS_PER_PAPER each), the same unit the Admin limits use,
            # so a 10-paper limit shows 10. Short uploads (one question) use part of a unit.
            papers_left = max(int((limit - used_tokens) // max(UNIT_TOKENS, 1)), 0)   # whole units, used for checks
            if overnight and profile["mode"] == "overnight" and overnight.enabled():
                try:
                    papers_left = max(papers_left - overnight.queued_paper_count(tutor_input), 0)
                except Exception:
                    pass
            st.session_state.papers_left = papers_left
            # Units and usage are shown once, in the My account tab
            if used_tokens >= limit:
                st.error("Your units have run out. Top up to keep marking.")
            else:
                is_authorized = True
                left_units = (limit - used_tokens) / UNIT_TOKENS
                if left_units < 3 or used_tokens > 0.8 * limit:
                    st.warning(f"Running low: {left_units:,.1f} units left.")
                else:
                    st.caption("Code accepted. Units and usage are in the My account tab.")
        else:
            st.markdown(
                "<div style='background:#b42318;color:#fff;font-weight:700;font-size:1.05rem;line-height:1.35;"
                "padding:12px 14px;border-radius:8px;margin:4px 0 8px'>Tutor code not active<br>"
                "<span style='font-weight:500;font-size:0.95rem'>(contact admin to create or renew)</span></div>",
                unsafe_allow_html=True)

    st.markdown("---")
    st.markdown("**Need a code or more units?**")
    st.markdown(contact_line())
    st.markdown("---")
    st.caption("Papers are sent to Google Gemini for marking and are not kept by Eskwela after your reports are made.")

# ---------------------------------------------------------------------------
# HERO
# ---------------------------------------------------------------------------
CHECK_SVG = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none"><path d="M5 12.5l4.2 4.2L19 7" stroke="#F2A93B" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></svg>'
_demo_rows = [("Q1a", 4, 4), ("Q1b", 4, 6), ("Q2b", 5, 8), ("Q3b", 3, 5)]
_rows_html = "".join(
    f'<div class="qrow"><b>{q}</b>{bar(m / mx * 100)}<span style="text-align:right;font-weight:700">{m} / {mx}</span></div>'
    for q, m, mx in _demo_rows
)
st.markdown(
    f"""
<div class="logo"><div class="mark">{CHECK_SVG}</div>Eskwela <span class="tag">AI MARKING</span></div>
<div class="hero2">
  <div>
    <h1>Mark 100 papers tonight, <em>against your own marking scheme.</em></h1>
    <p class="lead">Upload your marking scheme and your students' answer papers. Eskwela marks every question,
       gives a reason for every mark, and writes a one-page report for each student. You review before sharing.</p>
    <div class="ticks"><span>Your scheme, your marks</span><span>Handwritten or typed answers</span><span>A report per student</span><span>Class scores as a spreadsheet</span></div>
  </div>
  <div class="preview">
    <div class="top"><div><div class="who">Sample Student A</div><div class="sub">Accounting · Unit 1 mock</div></div>
      <div style="text-align:right"><div class="big">31 / 40</div><span class="score-chip chip-high">78%</span></div></div>
    {_rows_html}
    <div class="label">Sample report · invented student</div>
  </div>
</div>
""",
    unsafe_allow_html=True,
)

query = st.query_params
show_admin = query.get("admin") == "1"
tab_names = ["Mark papers", "My history", "How it works", "Class uploads", "My account"] + (["Admin"] if show_admin else [])
tabs = st.tabs(tab_names)

# ===========================================================================
# TAB: MARK PAPERS
# ===========================================================================
with tabs[0]:
    if GRADER_ERROR:
        st.markdown(f'<div class="note">Marking is offline right now ({GRADER_ERROR}). {contact_line()}</div>', unsafe_allow_html=True)

    c1, c2, c3 = st.columns(3)
    with c1:
        with st.container(border=True):
            st.markdown('<div class="card-h"><span class="n">1</span><b>Marking scheme</b></div><div class="card-p">The PDF or photos you mark from, with marks per question.</div>', unsafe_allow_html=True)
            scheme_files = st.file_uploader("Marking scheme (PDF or photos)", type=["pdf", *IMG_TYPES],
                                            accept_multiple_files=True, label_visibility="collapsed")
    with c2:
        with st.container(border=True):
            st.markdown('<div class="card-h"><span class="n">2</span><b>Student papers</b></div><div class="card-p">One PDF or photo per student. Several photos per student? Use "Papers with several photos" below.</div>', unsafe_allow_html=True)
            raw_files = st.file_uploader("Student papers (PDF or photos)", type=["pdf", *IMG_TYPES], accept_multiple_files=True, label_visibility="collapsed")
    with c3:
        with st.container(border=True):
            st.markdown('<div class="card-h"><span class="n">3</span><b>Options</b></div><div class="card-p">Leave at 0 to read total marks from the scheme.</div>', unsafe_allow_html=True)
            max_score_input = st.number_input("Total marks", min_value=0, value=0)
            uploaded_template = None
            if st.checkbox("Match the tone of a sample report"):
                uploaded_template = st.file_uploader("Sample report (PDF)", type=["pdf"])

    # Papers photographed as several pages: build them one student at a time
    ss = st.session_state
    ss.setdefault("batch", []); ss.setdefault("bk", 0)
    with st.expander(f"Papers with several photos ({len(ss.batch)} student{'s' if len(ss.batch) != 1 else ''} added)",
                     expanded=bool(ss.batch)):
        st.markdown('<div class="card-p">Add one student\'s pages, tap <b>Done, next student</b>, then do the next student. '
                    + ("The AI puts each student's pages in the right order and reads upside-down pages. "
                          "It works best when the pages are numbered (handwritten is fine)." if page_check_on()
                       else "Pages are read in the order you add them.") + '</div>', unsafe_allow_html=True)
        bc1, bc2 = st.columns([3, 2])
        with bc1:
            bfiles = st.file_uploader(f"Pages for student {len(ss.batch) + 1} (photos or PDF)", type=["pdf", *IMG_TYPES],
                                      accept_multiple_files=True, key=f"bpages_{ss.bk}")
        with bc2:
            bname = st.text_input("Student name (optional)", key=f"bname_{ss.bk}",
                                  placeholder="Leave empty to read it from the paper")
            done = st.button("Done, next student", type="primary", disabled=not bfiles, use_container_width=True)
        if bfiles:
            thumbs_now = [f for f in bfiles if f.name.lower().endswith(IMG_TYPES)]
            if thumbs_now:
                st.image([bytes(f.getbuffer()) for f in thumbs_now[:MAX_PAGES]], width=90)
        if done and bfiles:
            try:
                pdf = to_pdf_bytes(bfiles)
                pages = pdf_page_count(pdf)
                if pages > MAX_PAGES:
                    st.error(f"That's {pages} pages. One paper can have up to {MAX_PAGES} pages.")
                else:
                    ss.batch.append({"name": bname.strip(), "pdf": pdf, "pages": pages,
                                     "thumbs": make_thumbs(bfiles)})
                    ss.bk += 1
                    st.rerun()
            except Exception as e:
                st.error(f"Could not read those pages: {e}")
        for i, b in enumerate(ss.batch):
            r1, r2, r3 = st.columns([2, 5, 1])
            r1.markdown(f"**{i + 1}. {esc(b['name']) or 'Name from paper'}**  \n{b['pages']} page{'s' if b['pages'] != 1 else ''}")
            if b["thumbs"]:
                r2.image(b["thumbs"], width=48)
            if r3.button("Remove", key=f"brm_{i}_{ss.bk}"):
                ss.batch.pop(i); st.rerun()
        if ss.batch and st.button("Clear all students", key="bclear"):
            ss.batch = []; ss.bk += 1; st.rerun()

    # Teacher's marking rules, remembered per tutor code
    if is_authorized and st.session_state.get("settings_for") != tutor_input:
        saved = load_settings(tutor_input)
        st.session_state.settings_for = tutor_input
        st.session_state.set_spelling = saved.get("spelling", "scheme")
        st.session_state.set_penalty = float(saved.get("spelling_penalty", 1))
        st.session_state.set_cap = float(saved.get("spelling_cap", 2))
        st.session_state.set_rules = saved.get("rules", "")
        st.session_state.set_skip = saved.get("skip", "")
    with st.expander("Marking rules (optional): spelling, questions to leave out, your own rules"):
        r1, r2 = st.columns(2)
        with r1:
            st.selectbox("Spelling and grammar", list(SPELLING_OPTIONS), format_func=SPELLING_OPTIONS.get,
                         key="set_spelling")
            if st.session_state.get("set_spelling") == "deduct":
                p1, p2 = st.columns(2)
                p1.number_input("Marks off per mistake", min_value=0.5, max_value=5.0, step=0.5, key="set_penalty")
                p2.number_input("Most off per question", min_value=0.5, max_value=20.0, step=0.5, key="set_cap")
            st.text_input("Questions to leave out", key="set_skip", placeholder="e.g. Q3, Q5b",
                          help="These questions are not marked and not counted in the total. "
                               "Q3 also leaves out 3a, 3b and so on. If you set Total marks, give the total without them.")
        with r2:
            st.text_area("Your own marking rules", key="set_rules", height=120, max_chars=1500,
                         placeholder="e.g. Accept answers in Sinhala or English. Give method marks even if the final answer is wrong.")
        save_col, info_col = st.columns([1, 3])
        if save_col.button("Save as my defaults", disabled=not (is_authorized and db_utils)):
            try:
                db_utils.save_tutor_settings(tutor_input, current_settings())
                info_col.success("Saved. These rules will load each time you use your code.")
            except Exception as e:
                info_col.error(f"Could not save: {e}")
        else:
            info_col.caption("Applies to every paper in this batch.")

    # Turn photos into PDFs; keep (name, bytes) pairs for marking
    uploaded_scheme = None
    if scheme_files:
        try:
            uploaded_scheme = to_pdf_bytes(scheme_files)
        except Exception as e:
            st.error(f"Could not read the marking scheme: {e}")
    uploaded_files = []
    if raw_files:
        try:
            uploaded_files = [(f.name, to_pdf_bytes([f]), False, "") for f in raw_files]
        except Exception as e:
            st.error(f"Could not read one of the papers: {e}")
    for i, b in enumerate(ss.batch):
        uploaded_files.append((b["name"] or f"Student {i + 1} ({b['pages']} pages)", b["pdf"], b["pages"] > 1, b["name"]))

    st.write("")
    n = len(uploaded_files or [])
    ready = is_authorized and uploaded_scheme is not None and n > 0 and grader_engine is not None
    hint = (
        "Enter your tutor code in the side panel to start (on a phone, tap » at the top left)." if not is_authorized
        else "Add the marking scheme." if uploaded_scheme is None
        else "Add at least one student paper." if n == 0
        else f"Ready to mark {n} paper{'s' if n != 1 else ''}."
    )
    overnight_mode = bool(overnight and is_authorized and profile["mode"] == "overnight")
    if overnight_mode and ready:
        hint = (f"Economy pack: papers are marked overnight. Queue them by {overnight.CUTOFF_TEXT}; "
                f"reports are ready by {overnight.READY_TEXT} under \"Your overnight batches\" below.")
    b1, b2 = st.columns([1, 3])
    with b1:
        if overnight_mode:
            label = f"Queue {n} paper{'s' if n != 1 else ''} for tonight" if n else "Queue for tonight"
        else:
            label = f"Mark {n} paper{'s' if n != 1 else ''}" if n else "Mark papers"
        run = st.button(label, type="primary", disabled=not ready, use_container_width=True)
    with b2:
        st.markdown(f'<p class="small" style="padding-top:10px">{hint}</p>', unsafe_allow_html=True)

    if run and ready and overnight_mode:
        run = False
        if not overnight.enabled():
            st.error("Overnight marking isn't switched on yet. " + contact_line())
        elif n > st.session_state.get("papers_left", 0):
            st.error(f"That's more papers than you have units left ({st.session_state.get('papers_left', 0)}). " + contact_line())
        else:
            try:
                job_id = overnight.queue_job(
                    tutor_input, uploaded_scheme,
                    [(lab, data) for lab, data, _m, _n in uploaded_files], max_score_input,
                    settings={**current_settings(), "check_pages": any(m for _l, _d, m, _n in uploaded_files) and page_check_on(),
                              "model": profile["model"]},
                    model=profile["model"])
                st.success(f"Queued {n} paper{'s' if n != 1 else ''} (batch #{job_id}). "
                           f"Reports will be ready by {overnight.READY_TEXT}. Papers are stored encrypted "
                           "and deleted once they are marked.")
            except Exception as e:
                st.error(f"Could not queue the papers: {e}")

    if overnight_mode and overnight.enabled():
        st.markdown("#### Your overnight batches")
        try:
            jobs_list = overnight.list_jobs(tutor_input)
        except Exception as e:
            jobs_list = []
            st.caption(f"Could not load batches: {e}")
        if not jobs_list:
            st.caption("Nothing queued yet.")
        labels = {"queued": "Waiting for tonight", "submitted": "Marking overnight",
                  "done": "Ready", "failed": "Not marked"}
        for j in jobs_list:
            when = j["created_at"].strftime("%d %b, %I:%M %p") if j.get("created_at") else ""
            with st.expander(f"Batch #{j['id']} · {j['n_papers']} paper(s) · {labels.get(j['status'], j['status'])} · {when}"):
                if j.get("error"):
                    st.caption(j["error"])
                if j["status"] == "queued":
                    if st.button("Cancel this batch", key=f"cancel_{j['id']}"):
                        overnight.cancel_job(j["id"], tutor_input)
                        st.rerun()
                if j["status"] in ("done", "failed"):
                    rows = overnight.job_results(j["id"], tutor_input)
                    zbuf = io.BytesIO()
                    csv_rows = []
                    tmpd = tempfile.mkdtemp(prefix="eskwela_on_")
                    with zipfile.ZipFile(zbuf, "w") as zf:
                        for r in rows:
                            if r["status"] != "done":
                                csv_rows.append({"file": r["filename"], "score": "", "note": r.get("feedback") or ""})
                                continue
                            pdfp = create_pdf_report(r["feedback"], r["filename"], tmpd)
                            zf.write(pdfp, os.path.basename(pdfp))
                            nm, tot = parse_report_header(r["feedback"])
                            csv_rows.append({"file": r["filename"], "student": nm, "score": r["score"], "total": tot})
                    st.download_button("Download reports (ZIP)", zbuf.getvalue(),
                                       file_name=f"eskwela_batch_{j['id']}.zip", key=f"zip_{j['id']}")
                    st.download_button("Scores (CSV)", pd.DataFrame(csv_rows).to_csv(index=False),
                                       file_name=f"eskwela_batch_{j['id']}.csv", key=f"csv_{j['id']}")

    if run and ready:
        st.session_state.results = []
        workdir = tempfile.mkdtemp(prefix="eskwela_")
        scheme_path = os.path.join(workdir, "scheme.pdf")
        with open(scheme_path, "wb") as f:
            f.write(uploaded_scheme)
        template_path = None
        if uploaded_template:
            template_path = os.path.join(workdir, "template.pdf")
            with open(template_path, "wb") as f:
                f.write(uploaded_template.getbuffer())

        progress = st.progress(0.0, text="Starting…")
        pc_on = page_check_on()
        for i, (student_name, student_bytes, multi, typed_name) in enumerate(uploaded_files):
            progress.progress(i / n, text=f"Marking {student_name} ({i + 1} of {n})…")
            student_path = os.path.join(workdir, f"student_{i}.pdf")
            with open(student_path, "wb") as f:
                f.write(student_bytes)
            row = {"file": student_name, "ok": False}
            try:
                score, feedback, tokens = grader_engine.grade_submission(
                    student_path, scheme_path, template_path, max_score_override=max_score_input,
                    settings={**current_settings(), "check_pages": bool(multi) and pc_on, "model": profile["model"]}
                )
                name, total = parse_report_header(feedback)
                note = ""
                if typed_name:
                    feedback = feedback.replace(f"**Student Name:** {name}", f"**Student Name:** {typed_name}", 1)
                    if class_uploads and class_uploads.name_matches(typed_name, name) is False:
                        note = f"The name on the paper looks like '{name}', not {typed_name}. Please check."
                    name = typed_name
                pdf_path = create_pdf_report(feedback, student_name, workdir)
                with open(pdf_path, "rb") as fh:
                    pdf_bytes = fh.read()
                url = ""
                if storage_utils:
                    try:
                        url = storage_utils.upload_file(io.BytesIO(student_bytes), student_name)
                    except Exception:
                        url = ""
                if db_utils:
                    try:
                        db_utils.save_grade(tutor_input, student_name, score, feedback, url, tokens)
                    except Exception:
                        pass
                row.update(ok=True, name=name, note=note, score=float(score), total=total, feedback=feedback,
                           pdf=pdf_bytes, pdf_name=os.path.basename(pdf_path), tokens=tokens,
                           format_error=feedback.startswith("**Formatting Error"))
            except Exception as e:
                row["error"] = str(e)
            finally:
                try:
                    os.remove(student_path)
                except OSError:
                    pass
            st.session_state.results.append(row)
        progress.progress(1.0, text="Done")
        for p in (scheme_path, template_path):
            if p and os.path.exists(p):
                os.remove(p)

    results = st.session_state.results
    if results:
        st.markdown("### Results")
        good = [r for r in results if r["ok"] and not r.get("format_error")]
        if good:
            pcts = [(r["score"] / r["total"] * 100) if r["total"] else 0 for r in good]
            best = max(good, key=lambda r: r["score"])
            st.markdown(
                f"""<div class="kpis">
                <div class="kpi"><div class="k">Papers marked</div><div class="v">{len(good)} / {len(results)}</div></div>
                <div class="kpi"><div class="k">Class average</div><div class="v">{sum(pcts) / len(pcts):.0f}%</div></div>
                <div class="kpi"><div class="k">Highest</div><div class="v">{best['score']:g} <span style="font-size:15px;color:#4A4F6A;font-weight:600">/ {best['total']:g}</span></div></div>
                </div>""",
                unsafe_allow_html=True,
            )
            df = pd.DataFrame(
                [{"Student": r["name"], "File": r["file"], "Score": r["score"], "Out of": r["total"],
                  "%": round(p)} for r, p in zip(good, pcts)]
            )
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                for r in good:
                    z.writestr(r["pdf_name"], r["pdf"])
                z.writestr("class_scores.csv", df.to_csv(index=False))
            d1, d2, _ = st.columns([1.1, 1, 1.6])
            d1.download_button("Download all reports (ZIP)", buf.getvalue(), "eskwela_reports.zip", "application/zip", type="primary", use_container_width=True)
            d2.download_button("Scores spreadsheet (CSV)", df.to_csv(index=False).encode(), "class_scores.csv", "text/csv", use_container_width=True)
            rows = "".join(
                f'<div class="rrow"><div class="nm">{esc(r["name"])}</div><div class="fl">{esc(r["file"])}</div>'
                f'<div class="br">{bar(p)}</div><div class="sc">{r["score"]:g} / {r["total"]:g}</div></div>'
                for r, p in sorted(zip(good, pcts), key=lambda x: -x[1])
            )
            st.markdown(f'<div class="roster"><div class="rrow head"><div>Student</div><div>File</div><div>Score</div><div style="text-align:right">Marks</div></div>{rows}</div>', unsafe_allow_html=True)

        for r in results:
            if not r["ok"]:
                st.error(f"{r['file']}: could not be marked. {r.get('error', '')}")
                continue
            pct = (r["score"] / r["total"] * 100) if r.get("total") else 0
            with st.expander(f"{r['name']}  ·  {r['score']:g} / {r['total']:g}  ·  {r['file']}"):
                if r.get("format_error"):
                    st.warning("The AI's answer came back in an unexpected format. Try this paper again.")
                if r.get("note"):
                    st.warning(r["note"])
                po = re.search(r"\*\*Page order:\*\*\s*(.+)", r["feedback"])
                if po:
                    st.info("Page order: " + po.group(1).strip())
                pc = re.search(r"\*\*Page check:\*\*\s*(.+)", r["feedback"])
                if pc:
                    st.warning("Page check: " + pc.group(1).strip())
                if (po or pc):
                    st.caption("Only you see this note. It is not in the student's PDF report.")
                qs = parse_questions(r["feedback"])
                if qs:
                    qrows = "".join(
                        f'<div class="qt"><div class="q">{esc(q["q"])}</div><div class="m">{esc(q["score"])} / {esc(q["max"])}</div>'
                        f'<div><span class="pill2 p-{esc(q["status"].split()[0])}">{esc(q["status"].title())}</span></div>'
                        f'<div class="why">{esc(q["reason"])}</div></div>'
                        for q in qs
                    )
                    st.markdown(f'<div class="qtable"><div class="qt head"><div>Q</div><div>Marks</div><div>Result</div><div>Why</div></div>{qrows}</div>', unsafe_allow_html=True)
                    tail = r["feedback"].split("### Overall Performance Summary", 1)
                    if len(tail) == 2:
                        def grab(label):
                            m = re.search(r"\*\*" + label + r":\*\*\s*(.*?)(?=\n\*\*|\Z)", tail[1], re.S)
                            return esc(m.group(1).strip()) if m else ""
                        st.markdown(
                            f'<div class="summ"><div><b>Strengths</b>{grab("Strengths")}</div>'
                            f'<div><b>Needs work</b>{grab("Weaknesses")}</div>'
                            f'<div><b>Next steps</b>{grab("Areas for Improvement")}</div></div>',
                            unsafe_allow_html=True,
                        )
                else:
                    st.markdown(r["feedback"].replace("\n", "  \n"))
                st.download_button("Download this report (PDF)", r["pdf"], r["pdf_name"], "application/pdf", key=f"dl_{r['file']}")

# ===========================================================================
# TAB: HISTORY
# ===========================================================================
with tabs[1]:
    st.markdown("### Papers you've marked")
    if not is_authorized and not (tutor_input and tutor_input in authorized_users):
        st.info("Enter your tutor code in the side panel to see your history.")
    elif not db_utils:
        st.info("History isn't switched on for this installation.")
    else:
        try:
            hist = db_utils.get_tutor_history(tutor_input)
            if hist.empty:
                st.info("Nothing yet. Your marked papers will show here.")
            else:
                st.dataframe(hist.drop(columns=["tokens_used"], errors="ignore"), use_container_width=True, hide_index=True)
        except Exception:
            st.warning("History is unavailable right now.")

# ===========================================================================
# TAB: HOW IT WORKS
# ===========================================================================
with tabs[2]:
    a, b = st.columns(2)
    with a:
        st.markdown(
            """
#### What Eskwela does
- Reads each answer paper, handwritten or typed, including diagrams. A clear scan or phone photo saved as PDF works well.
- Breaks the paper into every question and sub-question.
- Marks each one strictly against **your** marking scheme and says why marks were given or lost.
- Follows your rules: ignore or deduct marks for spelling, leave out questions, add your own instructions (saved to your code).
- Adds up the marks in code (not by the AI), so totals are always consistent.
- Writes strengths, weak areas and next steps for each student.

#### Good to know
- Clear scans work best: one PDF per student, pages the right way up.
- AI can misread messy handwriting. Treat each report as a first draft and check it before you share it.
"""
        )
    with b:
        st.markdown(
            f"""
#### Privacy
Papers are sent to Google's Gemini service to be marked. Eskwela does not keep copies once your reports are made.
Only the file name, score and credit use are logged so you can see your history.

#### Pricing
Credits are sold in packs of papers. {contact_line()} for current prices or a school plan.
"""
        )

# ===========================================================================
# TAB: CLASS UPLOADS (class QR code + student PINs)
# ===========================================================================
def local_time(d):
    """UTC from the database -> the teacher's local time (APP_TZ, default Sri Lanka)."""
    if d is None or (isinstance(d, float) and d != d) or d == "":
        return ""
    if isinstance(d, str):
        try:
            d = pd.to_datetime(d).to_pydatetime()
        except Exception:
            return d
    try:
        from zoneinfo import ZoneInfo
        d = d.replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo(os.environ.get("APP_TZ", "Asia/Colombo")))
    except Exception:
        pass
    return d.strftime("%d %b %I:%M %p")


def pin_slips_pdf(class_name, link, rows):
    pdf = FPDF()
    pdf.set_auto_page_break(True, 12)
    pdf.add_page()
    safe = lambda t: str(t).encode("latin-1", "replace").decode("latin-1")
    for i, r in enumerate(rows):
        if i and i % 8 == 0:
            pdf.add_page()
        pdf.set_font("Arial", "B", 12)
        pdf.cell(0, 7, safe(f"{class_name}  -  {r['name']}"), ln=1)
        pdf.set_font("Arial", "", 11)
        pdf.cell(0, 6, safe(f"Your PIN: {r.get('pin', '')}      Upload link: {link}"), ln=1)
        pdf.cell(0, 6, "Scan the class QR code or open the link, choose your name, enter your PIN, upload your pages.", ln=1)
        pdf.cell(0, 4, "-" * 110, ln=1)
    out = pdf.output(dest="S")
    return out.encode("latin-1") if isinstance(out, str) else bytes(out)


with tabs[3]:
    st.markdown("### Class uploads")
    st.markdown('<p class="small">Students scan one QR code for the class, choose their name, enter their PIN and '
                'upload photos of their pages. Their pages arrive grouped and in order. Papers are stored encrypted '
                'and deleted once they are marked, or after the number of days shown below if they are not.</p>', unsafe_allow_html=True)
    db_ok = bool(class_uploads and db_utils and (getattr(db_utils, "BACKEND", "") != "sqlite" or os.environ.get("CLASS_UPLOADS_SQLITE") == "1"))
    if not student_uploads_on():
        st.info("Class uploads by QR code are paused for now. Please photograph your students' papers yourself "
                "and upload them in Mark papers (use \"Papers with several photos\" for multi-page papers).")
    elif not is_authorized:
        st.info("Enter your tutor code in the side panel to set up a class.")
    elif not db_ok:
        st.warning("Class uploads need the online database, which isn't connected right now. " + contact_line())
    else:
        app_url = os.environ.get("APP_URL", "https://eskwela.streamlit.app").rstrip("/")
        try:
            class_uploads.purge_old(hours=profile["keep_days"] * 24, owner=tutor_input)
        except Exception:
            pass
        with st.expander("Set up a new class", expanded=not class_uploads.list_classes(tutor_input)):
            cname = st.text_input("Class name", placeholder="e.g. Grade 11 Accounting - Saturday")
            roster_text = st.text_area("Students, one per line (name, then index number if you use one)",
                                       placeholder="Nimal Perera, 1021\nSara Fernando, 1022", height=150)
            if st.button("Create class and PINs"):
                people = class_uploads.parse_roster(roster_text)
            else:
                people = None
            if people is not None and not (cname.strip() and people):
                st.warning("Add a class name and at least one student.")
            elif people:
                tok, pins = class_uploads.create_class(tutor_input, cname.strip(), people)
                st.session_state.cls_pick = tok
                st.success(f"Class created with {len(pins)} students. Print or share the PINs below.")
        mine = class_uploads.list_classes(tutor_input)
        if mine:
            ids = [c["token"] for c in mine]
            pick = st.selectbox("Class", ids, index=ids.index(st.session_state.get("cls_pick")) if st.session_state.get("cls_pick") in ids else 0,
                                format_func=lambda t: next(c["name"] for c in mine if c["token"] == t))
            cls = next(c for c in mine if c["token"] == pick)
            link = f"{app_url}/?class={pick}"
            q1, q2 = st.columns([1, 2])
            with q1:
                try:
                    qr = class_uploads.qr_png(link)
                    st.image(qr, width=220)
                    st.download_button("Download QR code", qr, file_name=f"eskwela_class_qr.png", mime="image/png")
                except Exception as e:
                    st.caption(f"QR code unavailable: {e}")
            with q2:
                st.markdown(f"**Upload link:** {link}")
                is_open = st.toggle("Taking uploads", value=bool(cls["open"]), key=f"open_{pick}")
                if is_open != bool(cls["open"]):
                    class_uploads.set_open(pick, tutor_input, is_open)
                    st.rerun()
                people = class_uploads.roster(pick, with_pins=True)
                with st.expander(f"Students and PINs ({len(people)})"):
                    st.dataframe(pd.DataFrame([{"name": p["name"], "index": p["index_no"], "PIN": p.get("pin", "")} for p in people]),
                                 use_container_width=True, hide_index=True)
                    c1, c2 = st.columns(2)
                    c1.download_button("PINs (CSV)", pd.DataFrame([{"name": p["name"], "index": p["index_no"], "PIN": p.get("pin", ""), "link": link} for p in people]).to_csv(index=False),
                                       file_name="class_pins.csv")
                    try:
                        c2.download_button("PIN slips to print (PDF)", pin_slips_pdf(cls["name"], link, people),
                                           file_name="class_pin_slips.pdf", mime="application/pdf")
                    except Exception as e:
                        c2.caption(f"Slips unavailable: {e}")

            subs = class_uploads.list_submissions(pick)
            sent_ids = {r["student_id"] for r in subs if r["status"] != "expired"}
            expired_ids = {r["student_id"] for r in subs if r["status"] == "expired"} - sent_ids
            missing = [p["name"] + (" (paper expired, ask to resend)" if p["id"] in expired_ids else "")
                       for p in people if p["id"] not in sent_ids]
            st.markdown(f"#### Papers received: {len(sent_ids)} of {len(people)} students")
            if missing:
                st.caption("Not received yet: " + ", ".join(missing))
            kd = profile["keep_days"]
            st.caption(f"Mark papers within {kd} day{'s' if kd != 1 else ''} of receiving them. "
                       "Unmarked papers are deleted after that, to keep students' work private.")
            if subs:
                st.dataframe(pd.DataFrame([{
                    "student": r["name"], "pages": r["n_pages"],
                    "received": local_time(r["created_at"]),
                    "status": r["status"], "score": f"{r['score']:g} / {r['total']:g}" if r["score"] is not None and r["total"] else "",
                    "checks": "; ".join(r["flags"])} for r in subs]), use_container_width=True, hide_index=True)

            waiting = [r for r in subs if r["status"] in ("waiting", "failed")]
            # if a student sent twice, mark only their latest paper
            latest = {}
            for r in waiting:
                if r["student_id"] not in latest or r["created_at"] > latest[r["student_id"]]["created_at"]:
                    latest[r["student_id"]] = r
            to_mark = list(latest.values())
            st.markdown("#### Mark the papers")
            cscheme = st.file_uploader("Marking scheme (PDF or photos)", type=["pdf", *IMG_TYPES],
                                       accept_multiple_files=True, key=f"cls_scheme_{pick}")
            st.caption("Your marking rules from the Mark papers tab (spelling, questions to leave out, your own rules) apply here too.")
            left = st.session_state.get("papers_left", 0)
            go = st.button(f"Mark {len(to_mark)} paper{'s' if len(to_mark) != 1 else ''}", type="primary",
                           disabled=not (to_mark and cscheme and grader_engine is not None))
            if go and len(to_mark) > left:
                st.error(f"That's more papers than you have units left ({left}). " + contact_line())
            elif go:
                workdir = tempfile.mkdtemp(prefix="eskwela_cls_")
                sch = os.path.join(workdir, "scheme.pdf")
                with open(sch, "wb") as fh:
                    fh.write(to_pdf_bytes(cscheme))
                prog = st.progress(0.0, text="Starting…")
                sett = {**current_settings(), "check_pages": page_check_on(), "model": profile["model"]}
                for i, r in enumerate(to_mark):
                    prog.progress(i / len(to_mark), text=f"Marking {r['name']} ({i + 1} of {len(to_mark)})…")
                    for other in waiting:
                        if other["student_id"] == r["student_id"] and other["id"] != r["id"]:
                            class_uploads.set_replaced(pick, other["id"])
                    sp = os.path.join(workdir, f"student_{i}.pdf")
                    flags = [f for f in r["flags"] if not f.startswith("Sent more than once")]
                    try:
                        with open(sp, "wb") as fh:
                            fh.write(class_uploads.paper_bytes(pick, r["id"]) or b"")
                        score, feedback, tokens = grader_engine.grade_submission(sp, sch, None, max_score_override=max_score_input, settings=sett)
                        found, total = parse_report_header(feedback)
                        feedback = feedback.replace(f"**Student Name:** {found}", f"**Student Name:** {r['name']}", 1)
                        m = class_uploads.name_matches(r["name"], found)
                        if m is False:
                            flags.append(f"Name on paper looks like '{found}', not {r['name']} - please check")
                        elif m is None:
                            flags.append("No readable name on the paper")
                        pc = re.search(r"\*\*Page check:\*\*\s*(.+)", feedback)
                        if pc:
                            flags.append("Pages: " + pc.group(1).strip())
                        po = re.search(r"\*\*Page order:\*\*\s*(.+)", feedback)
                        if po:
                            flags.append("AI reordered the pages: " + po.group(1).strip())
                        if any(f.startswith("Sent more than once") for f in r["flags"]):
                            flags.append("Sent more than once - marked the latest")
                        class_uploads.save_result(pick, r["id"], float(score), total, feedback, flags, ok=True)
                        if db_utils:
                            try:
                                db_utils.save_grade(tutor_input, f"{cls['name']} / {r['name']}", score, feedback, "", tokens)
                            except Exception:
                                pass
                    except Exception as e:
                        class_uploads.save_result(pick, r["id"], None, None, None, flags + [f"Could not mark: {e}"], ok=False)
                    finally:
                        try:
                            os.remove(sp)
                        except OSError:
                            pass
                prog.progress(1.0, text="Done")
                try:
                    os.remove(sch)
                except OSError:
                    pass
                st.rerun()

            marked = [r for r in subs if r["status"] == "marked" and r["feedback"]]
            if marked:
                st.markdown("#### Reports")
                tmpd = tempfile.mkdtemp(prefix="eskwela_clsr_")
                zbuf = io.BytesIO()
                with zipfile.ZipFile(zbuf, "w") as zf:
                    for r in marked:
                        pth = create_pdf_report(r["feedback"], r["name"] + ".pdf", tmpd)
                        zf.write(pth, os.path.basename(pth))
                d1, d2 = st.columns(2)
                d1.download_button("Download all reports (ZIP)", zbuf.getvalue(), file_name="class_reports.zip", use_container_width=True)
                d2.download_button("Scores (CSV)", pd.DataFrame([{"student": r["name"], "index": r["index_no"], "score": r["score"],
                                                                 "total": r["total"], "checks": "; ".join(r["flags"])} for r in marked]).to_csv(index=False),
                                   file_name="class_scores.csv", use_container_width=True)
                for r in marked:
                    with st.expander(f"{r['name']} · {r['score']:g} / {r['total']:g}" + ("  ⚠" if r["flags"] else "")):
                        for f in r["flags"]:
                            st.warning(f)
                        for q in parse_questions(r["feedback"]):
                            st.markdown(f"**{esc(q['q'])}** · {q['score']} / {q['max']} · {q['status'].title()} — {esc(q['reason'])}")


# ===========================================================================
# TAB: MY ACCOUNT (what the Admin tab set for this code; the model is not shown)
# ===========================================================================
with tabs[4]:
    if not (tutor_input and tutor_input in authorized_users):
        st.info("Enter your tutor code in the side panel to see your account.")
    else:
        used_t, uploads_n = get_usage(tutor_input)
        lim_t = authorized_users[tutor_input]
        st.markdown(f"### {esc(profile['display_name'] or tutor_input)}")
        k1, k2, k3 = st.columns(3)
        k1.metric("Units in your pack", f"{lim_t / UNIT_TOKENS:,.1f}")
        k2.metric("Units used", f"{used_t / UNIT_TOKENS:,.1f}")
        k3.metric("Units left", f"{max(lim_t - used_t, 0) / UNIT_TOKENS:,.1f}")
        st.progress(min(used_t / lim_t, 1.0) if lim_t else 1.0)
        st.caption("1 unit is about one typical paper: reading your scheme, marking and writing the report. "
                   "A single question uses part of a unit.")
        kd = profile["keep_days"]
        st.markdown(
            f"- **Marking:** " + ("Overnight. Upload by 9 PM; reports are ready by 9 AM." if profile["mode"] == "overnight"
                                  else "Instant. Papers are marked as soon as you click Mark.") + "\n"
            f"- **Students' uploaded files (QR class uploads):** kept for {kd} day{'s' if kd != 1 else ''}, "
            "then deleted if not marked. Marked papers are deleted straight away.\n"
            f"- **Uploads so far:** {uploads_n:,}")
        st.markdown("#### Your usage")
        try:
            hist = db_utils.get_tutor_history(tutor_input) if db_utils else None
        except Exception:
            hist = None
        if hist is None or hist.empty:
            st.caption("Nothing marked yet.")
        else:
            st.dataframe(pd.DataFrame({
                "date": [local_time(t) for t in hist["timestamp"]],
                "paper": hist["filename"],
                "units used": (hist["tokens_used"].fillna(0) / UNIT_TOKENS).round(2),
                "score": hist["score"]}), use_container_width=True, hide_index=True)
        st.caption("Need more units or a different plan? " + contact_line())

# ===========================================================================
# TAB: ADMIN (only with ?admin=1)
# ===========================================================================
if show_admin:
    with tabs[5]:
        pw = st.text_input("Admin password", type="password")
        if pw and pw == os.environ.get("ADMIN_PASS"):
            st.info(f"Database: {DB_STATUS}")
            if not db_utils:
                st.warning("No database connected.")
            else:
                try:
                    total_papers, total_tokens, per_user, recent = db_utils.get_admin_stats()
                    cost_per_m = float(os.environ.get("COST_PER_M_TOKENS_USD", "0.50"))
                    m1, m2, m3, m4 = st.columns(4)
                    m1.metric("Papers marked", f"{total_papers:,}")
                    m2.metric("Tokens", f"{total_tokens:,}")
                    m3.metric("Est. AI cost", f"${total_tokens / 1e6 * cost_per_m:.2f}")
                    m4.metric("DB backend", getattr(db_utils, "BACKEND", "?"))
                    st.markdown("#### By tutor")
                    st.dataframe(per_user, use_container_width=True, hide_index=True)
                    st.markdown("#### Recent")
                    st.dataframe(recent, use_container_width=True, hide_index=True)
                    st.markdown("#### App settings")
                    cur_app = app_settings()
                    pc_new = st.checkbox("AI page check for photographed papers",
                                         value=bool(cur_app.get("page_check", True)),
                                         help="When a teacher uploads several photos as one student's pages, or a "
                                              "student sends pages through a class QR link, the AI works out the right "
                                              "page order, reads upside-down pages and notes missing or unreadable pages. "
                                              "Turn off to mark pages exactly in the order uploaded.")
                    su_new = st.checkbox("Student uploads by QR code (Class uploads tab)",
                                         value=bool(cur_app.get("student_uploads", False)),
                                         help="Off by default: Google's Gemini terms say the app must not be used by "
                                              "people under 18, and students uploading from their phones would be. "
                                              "When off, teachers upload papers themselves.")
                    if st.button("Save app settings"):
                        db_utils.save_tutor_settings(APP_SETTINGS_KEY, {**cur_app, "page_check": bool(pc_new),
                                                                        "student_uploads": bool(su_new)})
                        st.success("Saved. Page check is " + ("on" if pc_new else "off") + "; student QR uploads are "
                                   + ("on." if su_new else "off."))
                    st.markdown("#### Users")
                    st.caption(f"1 unit = {UNIT_TOKENS:,} AI tokens, about one typical paper. A single-question upload "
                               "uses part of a unit. Users set here override Secrets.")
                    secret_q, ovs = get_secret_quotas(), get_overrides()
                    try:
                        usage_all = db_utils.get_usage_all()
                    except Exception:
                        usage_all = {}
                    codes = sorted(set(secret_q) | set(ovs))
                    urows = []
                    for code in codes:
                        pr = get_profile(code)
                        used, ups, last = usage_all.get(code, (0, 0, None))
                        urows.append({"code": code, "name": pr["display_name"], "units allowed": pr["units"],
                                      "units used": round(used / UNIT_TOKENS, 2),
                                      "units left": round(max(pr["limit_tokens"] - used, 0) / UNIT_TOKENS, 2),
                                      "uploads": ups, "last upload": local_time(last) if last else "",
                                      "model": pr["model"], "marking": pr["mode"], "files kept (days)": pr["keep_days"],
                                      "active until": sl_date(pr["active_until"]) if pr["active_until"] else "",
                                      "status": "disabled" if pr["disabled"] else ("expired" if pr["expired"] else "active")})
                    if urows:
                        st.dataframe(pd.DataFrame(urows), use_container_width=True, hide_index=True)
                    if st.session_state.get("adm_pending"):
                        st.session_state.adm_pick = st.session_state.pop("adm_pending")
                    if st.session_state.get("adm_msg"):
                        st.success(st.session_state.pop("adm_msg"))
                    if st.session_state.get("adm_err"):
                        st.error(st.session_state.pop("adm_err"))
                    NEW = "+ Add a new user"
                    if st.session_state.get("adm_pick") not in [NEW, *codes]:
                        st.session_state.adm_pick = NEW
                    pick = st.selectbox("Add or edit a user", [NEW, *codes], key="adm_pick")
                    is_new = pick == NEW
                    pr = get_profile("" if is_new else pick)
                    if is_new:
                        pr.update(units=10.0, model=RECOMMENDED_MODELS["economy"], keep_days=DEFAULT_KEEP_DAYS,
                                  mode="instant", display_name="", disabled=False)
                    model_ids = list(MODEL_CHOICES)
                    if not is_new:
                        ov_now = ovs.get(pick) or {}
                        st.caption(f"Saved now: {pr['units']:g} units, {pr['keep_days']} day(s), {pr['mode']}, "
                                   f"{MODEL_CHOICES.get(pr['model'], pr['model'])}"
                                   + (f" (last changed {local_time(ov_now.get('updated_at'))})" if ov_now.get('updated_at') else "")
                                   + ". Change the fields below, then press Save user.")
                    with st.form(f"user_form_{pick}", enter_to_submit=True):
                        f1, f2 = st.columns(2)
                        with f1:
                            new_code = st.text_input("Code", value="" if is_new else pick, disabled=not is_new,
                                                     placeholder="e.g. LEARNOVA")
                            new_name = st.text_input("Name shown to the user", value=pr["display_name"],
                                                     placeholder="e.g. Learnova Academy")
                            new_units = st.number_input("Units allowed", min_value=0.0, step=1.0, value=float(pr["units"]),
                                                        key=f"adm_units_{pick}_{pr['units']}")
                            new_days = st.number_input("Days to keep students' uploaded files", min_value=1, max_value=14,
                                                       step=1, value=int(pr["keep_days"]),
                                                       help="For QR class uploads. Unmarked papers are deleted after this.")
                        with f2:
                            new_model = st.selectbox("Model", model_ids, format_func=MODEL_CHOICES.get,
                                                     index=model_ids.index(pr["model"]) if pr["model"] in model_ids else 0)
                            st.caption("Recommended: economy = Gemini 3.5 Flash-Lite; premium (accurate) = Gemini 3.1 Pro. "
                                       "Gemini 3.1 Pro needs billing on the Gemini key. OpenAI models need OPENAI_API_KEY "
                                       + ("(set)." if os.environ.get("OPENAI_API_KEY") else "(not set yet; Gemini is used instead)."))
                            new_mode = st.radio("Marking", ["instant", "overnight"], horizontal=True,
                                                index=1 if pr["mode"] == "overnight" else 0,
                                                format_func={"instant": "Instant", "overnight": "Overnight batch"}.get)
                            new_active = st.checkbox("Active", value=not pr["disabled"])
                            cur_until = pr.get("active_until")
                            new_limited = st.checkbox("Demo: active for a limited time", value=bool(cur_until),
                                                      help="The code stops working at the end of the chosen day "
                                                           "(Sri Lanka time). Untick for no end date.")
                            default_day = (sl_day(cur_until) if cur_until
                                           else (_dt.datetime.utcnow() + SL_OFFSET).date() + _dt.timedelta(days=3))
                            new_until_day = st.date_input("Active until (end of day, Sri Lanka time)", value=default_day)
                        s1, s2, _ = st.columns([1, 1, 2])
                        do_save = s1.form_submit_button("Save user", type="primary")
                        do_reset = s2.form_submit_button("Reset usage to 0", disabled=is_new)
                    code = (new_code if is_new else pick).strip()
                    if do_save or do_reset:
                        if not re.fullmatch(r"[A-Za-z0-9_-]{2,50}", code or ""):
                            st.error("Codes are 2 to 50 letters, numbers, - or _.")
                        elif is_new and code in codes:
                            st.error(f"{code} already exists. Choose it from the list to edit it.")
                        else:
                            try:
                                if do_save:
                                    want = round(new_units * UNIT_TOKENS)
                                    print(f"[admin] save {code}: units={new_units} model={new_model} days={new_days} "
                                          f"mode={new_mode} active={new_active}", flush=True)
                                    until_utc = (_dt.datetime.combine(new_until_day, _dt.time(23, 59, 59)) - SL_OFFSET
                                                 if new_limited else None)
                                    db_utils.admin_save_user(code, want, new_model, new_days,
                                                             new_mode, new_name, disabled=not new_active,
                                                             active_until=until_utc)
                                    got = (db_utils.get_admin_overrides().get(code) or {})
                                    if int(got.get("limit_tokens") or -1) != want or got.get("model") != new_model \
                                            or int(got.get("keep_days") or 0) != int(new_days) or got.get("mode") != new_mode:
                                        print(f"[admin] save {code} NOT confirmed: {got}", flush=True)
                                        st.session_state.adm_err = (f"{code} was not saved: the database still shows "
                                                                    f"{(got.get('limit_tokens') or 0) / UNIT_TOKENS:g} units. "
                                                                    "Please try again.")
                                    else:
                                        print(f"[admin] save {code} confirmed", flush=True)
                                        st.session_state.adm_msg = (f"Saved {code}: {new_units:g} units, {new_days} day(s), "
                                                                    f"{new_mode}"
                                                                    + (f", active until {new_until_day:%d %b %Y} (end of day, SL)"
                                                                       if new_limited else "")
                                                                    + ". The user sees this on their next page load.")
                                else:
                                    db_utils.admin_reset_usage(code)
                                    st.session_state.adm_msg = f"{code}: usage reset to 0."
                                st.session_state.adm_pending = code
                                st.rerun()
                            except Exception as e:
                                print(f"[admin] save {code} failed: {e!r}", flush=True)
                                st.error(f"Could not save: {e}")
                    if new_mode == "overnight" and not (overnight and overnight.enabled()):
                        st.warning("Overnight marking isn't running yet: its scheduled job and secrets are not set up on GitHub.")
                except Exception as e:
                    st.error(f"Database error: {e}")
        elif pw:
            st.error("Incorrect password")
