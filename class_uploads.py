"""Class uploads: one QR code per class, a PIN per student.

Students open the class link (eskwela.streamlit.app/?class=<token>), pick their name,
enter their PIN and upload photos/PDFs of their pages in order. The teacher then marks
all submissions in one go. Papers are stored encrypted and deleted once marked.

Encryption key: ENCRYPTION_PASSPHRASE (Secrets). If it is not set, a key is derived from
GEMINI_API_KEY so papers are never stored in plain text; set a passphrase for production.
"""
import base64
import datetime as dt
import hashlib
import json
import os
import secrets as _secrets
import difflib

import sqlalchemy as sa

import db_utils

MAX_PIN_FAILS = 5          # per student, then locked for LOCK_MINUTES
LOCK_MINUTES = 15
KEEP_HOURS = int(os.environ.get("CLASS_KEEP_HOURS", "24"))   # unmarked papers are deleted after this many hours
EXPIRED_NOTE = "Deleted unmarked after the time limit - ask the student to send it again"

_md = sa.MetaData()
classes = sa.Table(
    "class_groups", _md,
    sa.Column("token", sa.String(32), primary_key=True),
    sa.Column("owner", sa.String(50), index=True),
    sa.Column("name", sa.String(120)),
    sa.Column("salt", sa.String(64)),
    sa.Column("created_at", sa.DateTime),
    sa.Column("open", sa.Integer, default=1),
)
students = sa.Table(
    "class_students", _md,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("class_token", sa.String(32), index=True),
    sa.Column("name", sa.String(120)),
    sa.Column("index_no", sa.String(40)),
    sa.Column("pin_hash", sa.String(64)),
    sa.Column("pin_enc", sa.Text),
    sa.Column("fails", sa.Integer, default=0),
    sa.Column("locked_until", sa.DateTime, nullable=True),
)
submissions = sa.Table(
    "class_submissions", _md,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("class_token", sa.String(32), index=True),
    sa.Column("student_id", sa.Integer, index=True),
    sa.Column("created_at", sa.DateTime),
    sa.Column("n_pages", sa.Integer, default=0),
    sa.Column("paper_enc", sa.LargeBinary, nullable=True),
    sa.Column("status", sa.String(20), default="waiting"),   # waiting, marked, failed, replaced, expired
    sa.Column("score", sa.Float, nullable=True),
    sa.Column("total", sa.Float, nullable=True),
    sa.Column("feedback", sa.Text, nullable=True),
    sa.Column("flags", sa.Text, nullable=True),               # JSON list of strings
    sa.Column("marked_at", sa.DateTime, nullable=True),
)

_ready = False


def _engine():
    global _ready
    eng = db_utils.init_connection_pool()
    if not _ready:
        _md.create_all(eng)
        _ready = True
    return eng


def _now():
    return dt.datetime.utcnow()


def _fernet(salt_hex):
    from cryptography.fernet import Fernet
    secret = os.environ.get("ENCRYPTION_PASSPHRASE") or ("eskwela-class:" + os.environ.get("GEMINI_API_KEY", ""))
    key = hashlib.pbkdf2_hmac("sha256", secret.encode(), bytes.fromhex(salt_hex), 200_000)
    return Fernet(base64.urlsafe_b64encode(key))


def _pin_hash(salt, pin):
    return hashlib.sha256(f"{salt}:{pin}".encode()).hexdigest()


def parse_roster(text):
    """'Nimal Perera, 1234' per line (index optional) -> [(name, index)]"""
    out, seen = [], set()
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.replace("\t", ",").split(",")]
        name = parts[0]
        idx = parts[1] if len(parts) > 1 else ""
        key = name.lower()
        if name and key not in seen:
            seen.add(key)
            out.append((name[:120], idx[:40]))
    return out


def create_class(owner, name, roster):
    """Returns (token, [(student name, index, pin)])."""
    eng = _engine()
    token = _secrets.token_urlsafe(9)
    salt = os.urandom(16).hex()
    f = _fernet(salt)
    rows, out = [], []
    for sname, idx in roster:
        pin = f"{_secrets.randbelow(10000):04d}"
        rows.append({"class_token": token, "name": sname, "index_no": idx, "pin_hash": _pin_hash(salt, pin),
                     "pin_enc": f.encrypt(pin.encode()).decode(), "fails": 0})
        out.append((sname, idx, pin))
    with eng.begin() as c:
        c.execute(classes.insert().values(token=token, owner=owner, name=name[:120], salt=salt,
                                          created_at=_now(), open=1))
        if rows:
            c.execute(students.insert(), rows)
    return token, out


def list_classes(owner):
    eng = _engine()
    with eng.connect() as c:
        return [dict(r._mapping) for r in c.execute(
            sa.select(classes).where(classes.c.owner == owner).order_by(classes.c.created_at.desc()))]


def get_class(token):
    eng = _engine()
    with eng.connect() as c:
        r = c.execute(sa.select(classes).where(classes.c.token == token)).fetchone()
    return dict(r._mapping) if r else None


def set_open(token, owner, is_open):
    with _engine().begin() as c:
        c.execute(classes.update().where((classes.c.token == token) & (classes.c.owner == owner)).values(open=1 if is_open else 0))


def roster(token, with_pins=False):
    cls = get_class(token)
    with _engine().connect() as c:
        rows = [dict(r._mapping) for r in c.execute(
            sa.select(students).where(students.c.class_token == token).order_by(students.c.name))]
    if with_pins and cls:
        f = _fernet(cls["salt"])
        for r in rows:
            try:
                r["pin"] = f.decrypt(r["pin_enc"].encode()).decode()
            except Exception:
                r["pin"] = "?"
    return rows


def check_pin(token, student_id, pin):
    """Returns (ok, message). Locks a student after repeated wrong PINs."""
    cls = get_class(token)
    if not cls or not cls["open"]:
        return False, "This class is not taking uploads right now."
    with _engine().begin() as c:
        s = c.execute(sa.select(students).where((students.c.id == student_id) & (students.c.class_token == token))).fetchone()
        if not s:
            return False, "Please choose your name from the list."
        s = dict(s._mapping)
        if s["locked_until"] and s["locked_until"] > _now():
            return False, f"Too many wrong PINs. Try again in {LOCK_MINUTES} minutes, or ask your teacher."
        if _pin_hash(cls["salt"], str(pin).strip()) == s["pin_hash"]:
            c.execute(students.update().where(students.c.id == student_id).values(fails=0, locked_until=None))
            return True, ""
        fails = (s["fails"] or 0) + 1
        vals = {"fails": fails}
        if fails >= MAX_PIN_FAILS:
            vals.update(fails=0, locked_until=_now() + dt.timedelta(minutes=LOCK_MINUTES))
        c.execute(students.update().where(students.c.id == student_id).values(**vals))
    return False, "That PIN doesn't match. Check the PIN your teacher gave you."


def add_submission(token, student_id, pdf_bytes, n_pages):
    cls = get_class(token)
    f = _fernet(cls["salt"])
    with _engine().begin() as c:
        earlier = c.execute(sa.select(submissions.c.id).where(
            (submissions.c.class_token == token) & (submissions.c.student_id == student_id)
            & (submissions.c.status == "waiting"))).fetchall()
        res = c.execute(submissions.insert().values(
            class_token=token, student_id=student_id, created_at=_now(), n_pages=n_pages,
            paper_enc=f.encrypt(pdf_bytes), status="waiting",
            flags=json.dumps(["Sent more than once - check which to mark"] if earlier else [])))
        if earlier:
            c.execute(submissions.update().where(submissions.c.id.in_([e[0] for e in earlier])).values(
                flags=json.dumps(["Sent more than once - check which to mark"])))
        return res.inserted_primary_key[0]


def list_submissions(token):
    with _engine().connect() as c:
        q = (sa.select(submissions.c.id, submissions.c.student_id, submissions.c.created_at, submissions.c.n_pages,
                       submissions.c.status, submissions.c.score, submissions.c.total, submissions.c.feedback,
                       submissions.c.flags, students.c.name, students.c.index_no)
             .select_from(submissions.join(students, submissions.c.student_id == students.c.id))
             .where((submissions.c.class_token == token) & (submissions.c.status != "replaced"))
             .order_by(students.c.name, submissions.c.created_at))
        rows = [dict(r._mapping) for r in c.execute(q)]
    for r in rows:
        try:
            r["flags"] = json.loads(r["flags"] or "[]")
        except Exception:
            r["flags"] = []
    return rows


def paper_bytes(token, submission_id):
    cls = get_class(token)
    with _engine().connect() as c:
        r = c.execute(sa.select(submissions.c.paper_enc).where(
            (submissions.c.id == submission_id) & (submissions.c.class_token == token))).fetchone()
    if not r or not r[0]:
        return None
    return _fernet(cls["salt"]).decrypt(r[0])


def set_replaced(token, submission_id):
    with _engine().begin() as c:
        c.execute(submissions.update().where((submissions.c.id == submission_id) & (submissions.c.class_token == token))
                  .values(status="replaced", paper_enc=None))


def save_result(token, submission_id, score, total, feedback, flags, ok=True):
    """Stores the result and deletes the paper."""
    with _engine().begin() as c:
        c.execute(submissions.update().where((submissions.c.id == submission_id) & (submissions.c.class_token == token))
                  .values(status="marked" if ok else "failed", score=score, total=total, feedback=feedback,
                          flags=json.dumps(flags), marked_at=_now(), paper_enc=None if ok else submissions.c.paper_enc))


def purge_old(hours=None, owner=None):
    """Deletes the paper of any submission not marked within `hours` (default KEEP_HOURS); status -> expired.
    With `owner`, only that tutor code's classes. The same rule runs daily from GitHub Actions
    (.github/workflows/cleanup.yml), using each code's keep_days from the Admin tab."""
    cutoff = _now() - dt.timedelta(hours=hours or KEEP_HOURS)
    cond = (submissions.c.created_at < cutoff) & (submissions.c.paper_enc.isnot(None))
    if owner:
        cond = cond & submissions.c.class_token.in_(sa.select(classes.c.token).where(classes.c.owner == owner))
    with _engine().begin() as c:
        c.execute(submissions.update().where(cond).values(paper_enc=None, status="expired", flags=json.dumps([EXPIRED_NOTE])))


def name_matches(expected, found):
    """Loose match between the roster name and the name the AI read on the paper."""
    a, b = (expected or "").lower().strip(), (found or "").lower().strip()
    if not b or b in ("unknown student", "unknown"):
        return None   # nothing readable
    if a == b or a in b or b in a:
        return True
    a_parts, b_parts = set(a.split()), set(b.split())
    if a_parts & b_parts:
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() > 0.75


def qr_png(url):
    import io
    import qrcode
    img = qrcode.make(url, box_size=10, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
