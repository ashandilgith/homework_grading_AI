"""Overnight (economy) marking queue.

Tutors on an overnight pack upload papers during the day. The app stores them ENCRYPTED in the
database (never in plain form, never public). Each night `nightly_batch.py submit` sends every
queued job to Gemini's Batch API (half price) and `nightly_batch.py collect` saves the reports,
logs usage and DELETES the stored papers. Reports are ready by morning.

Needs: DATABASE_URL (shared Postgres, e.g. Supabase) so the app and the nightly runner see the
same queue, ENCRYPTION_PASSPHRASE (any long phrase, the same in both places) and GEMINI_API_KEY
on a paid key (Batch API is not available on free keys).
"""
import base64
import hashlib
import json
import os
import time
from datetime import datetime, timezone

import sqlalchemy as sa

import db_utils

OVERNIGHT_MODEL = os.environ.get("GEMINI_OVERNIGHT_MODEL", "gemini-3.5-flash-lite")
MAX_INLINE_BYTES = 15 * 1024 * 1024   # Batch API inline requests: keep each batch under ~20 MB
CUTOFF_TEXT = os.environ.get("OVERNIGHT_CUTOFF_TEXT", "9 PM")
READY_TEXT = os.environ.get("OVERNIGHT_READY_TEXT", "9 AM")

meta = sa.MetaData()
jobs = sa.Table(
    "overnight_jobs", meta,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("username", sa.String(50), index=True),
    sa.Column("created_at", sa.DateTime),
    sa.Column("status", sa.String(20), default="queued"),   # queued, submitted, done, failed
    sa.Column("max_override", sa.Integer, default=0),
    sa.Column("settings", sa.Text, nullable=True),            # JSON: teacher's marking rules
    sa.Column("scheme_enc", sa.LargeBinary, nullable=True),
    sa.Column("salt", sa.String(64)),
    sa.Column("batch_names", sa.Text, nullable=True),        # JSON list
    sa.Column("model", sa.String(60)),
    sa.Column("n_papers", sa.Integer, default=0),
    sa.Column("error", sa.Text, nullable=True),
    sa.Column("submitted_at", sa.DateTime, nullable=True),
    sa.Column("done_at", sa.DateTime, nullable=True),
)
papers = sa.Table(
    "overnight_papers", meta,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("job_id", sa.Integer, index=True),
    sa.Column("filename", sa.String(255)),
    sa.Column("paper_enc", sa.LargeBinary, nullable=True),
    sa.Column("status", sa.String(20), default="queued"),    # queued, done, failed
    sa.Column("score", sa.Integer, nullable=True),
    sa.Column("feedback", sa.Text, nullable=True),
    sa.Column("tokens", sa.Integer, default=0),
)

_ready = False


def _engine():
    global _ready
    eng = db_utils.init_connection_pool()
    if not _ready:
        meta.create_all(eng)
        _ready = True
    return eng


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---------- encryption ----------
def _fernet(salt_hex):
    from cryptography.fernet import Fernet
    phrase = os.environ.get("ENCRYPTION_PASSPHRASE", "")
    if len(phrase) < 12:
        raise RuntimeError("ENCRYPTION_PASSPHRASE is missing or shorter than 12 characters.")
    key = hashlib.pbkdf2_hmac("sha256", phrase.encode(), bytes.fromhex(salt_hex), 200_000)
    return Fernet(base64.urlsafe_b64encode(key))


def enabled():
    """Overnight mode needs a shared database and a passphrase."""
    return bool(os.environ.get("DATABASE_URL")) and len(os.environ.get("ENCRYPTION_PASSPHRASE", "")) >= 12


def is_overnight_code(code):
    codes = [c.strip() for c in os.environ.get("OVERNIGHT_CODES", "").split(",") if c.strip()]
    return code in codes


# ---------- app side ----------
def queue_job(username, scheme_bytes, paper_list, max_override=0, settings=None, model=None):
    """paper_list: [(filename, bytes)]. Returns the job id. The overnight batch runs on Gemini only."""
    if not model or not str(model).startswith("gemini"):
        model = OVERNIGHT_MODEL
    eng = _engine()
    salt = os.urandom(16).hex()
    f = _fernet(salt)
    with eng.begin() as c:
        res = c.execute(jobs.insert().values(
            username=username, created_at=_now(), status="queued", max_override=int(max_override or 0),
            settings=json.dumps(settings or {}),
            scheme_enc=f.encrypt(scheme_bytes), salt=salt, model=model, n_papers=len(paper_list)))
        job_id = res.inserted_primary_key[0]
        c.execute(papers.insert(), [
            {"job_id": job_id, "filename": name, "paper_enc": f.encrypt(data), "status": "queued"}
            for name, data in paper_list])
    return job_id


def _job_settings(job):
    try:
        return json.loads(job.settings or "{}")
    except Exception:
        return {}


def queued_paper_count(username):
    eng = _engine()
    with eng.connect() as c:
        q = sa.select(sa.func.coalesce(sa.func.sum(jobs.c.n_papers), 0)).where(
            jobs.c.username == username, jobs.c.status.in_(["queued", "submitted"]))
        return int(c.execute(q).scalar() or 0)


def list_jobs(username, limit=20):
    eng = _engine()
    with eng.connect() as c:
        rows = c.execute(sa.select(jobs.c.id, jobs.c.created_at, jobs.c.status, jobs.c.n_papers,
                                   jobs.c.error, jobs.c.done_at)
                         .where(jobs.c.username == username).order_by(jobs.c.id.desc()).limit(limit))
        return [dict(r._mapping) for r in rows]


def job_results(job_id, username):
    eng = _engine()
    with eng.connect() as c:
        owner = c.execute(sa.select(jobs.c.username).where(jobs.c.id == job_id)).scalar()
        if owner != username:
            return []
        rows = c.execute(sa.select(papers.c.filename, papers.c.status, papers.c.score, papers.c.feedback)
                         .where(papers.c.job_id == job_id).order_by(papers.c.id))
        return [dict(r._mapping) for r in rows]


def cancel_job(job_id, username):
    """Tutor can withdraw a job before it is submitted; papers are deleted."""
    eng = _engine()
    with eng.begin() as c:
        owner = c.execute(sa.select(jobs.c.username, jobs.c.status).where(jobs.c.id == job_id)).first()
        if not owner or owner.username != username or owner.status != "queued":
            return False
        c.execute(papers.delete().where(papers.c.job_id == job_id))
        c.execute(jobs.update().where(jobs.c.id == job_id).values(
            status="failed", error="Cancelled by tutor", scheme_enc=None))
    return True


# ---------- nightly side ----------
def _client():
    import grader_engine
    return grader_engine._ensure_configured()


def submit_queued(log=print):
    """Send every queued job to the Gemini Batch API. Returns number of jobs submitted."""
    import grader_engine
    from google.genai import types
    eng = _engine()
    client = _client()
    with eng.connect() as c:
        queued = c.execute(sa.select(jobs).where(jobs.c.status == "queued").order_by(jobs.c.id)).fetchall()
    n = 0
    for job in queued:
        try:
            f = _fernet(job.salt)
            scheme = f.decrypt(job.scheme_enc)
            with eng.connect() as c:
                prows = c.execute(sa.select(papers.c.id, papers.c.paper_enc)
                                  .where(papers.c.job_id == job.id).order_by(papers.c.id)).fetchall()
            budget = os.environ.get("GEMINI_THINKING_BUDGET", "2048")
            cfg = None
            if budget not in ("", "auto"):
                cfg = types.GenerateContentConfig(thinking_config=types.ThinkingConfig(thinking_budget=int(budget)))
            chunks, cur, cur_size = [], [], 0
            for pr in prows:
                data = f.decrypt(pr.paper_enc)
                size = len(data) + len(scheme)
                if cur and cur_size + size > MAX_INLINE_BYTES:
                    chunks.append(cur)
                    cur, cur_size = [], 0
                cur.append((pr.id, data))
                cur_size += size
            if cur:
                chunks.append(cur)
            names = []
            for chunk in chunks:
                reqs = [types.InlinedRequest(
                    contents=grader_engine.build_contents_from_bytes(data, scheme, None, job.max_override, settings=_job_settings(job)),
                    config=cfg, metadata={"paper_id": str(pid)}) for pid, data in chunk]
                bj = client.batches.create(model=job.model or OVERNIGHT_MODEL, src=reqs,
                                           config={"display_name": f"eskwela-job-{job.id}"})
                names.append({"name": bj.name, "paper_ids": [pid for pid, _ in chunk]})
            with eng.begin() as c:
                c.execute(jobs.update().where(jobs.c.id == job.id).values(
                    status="submitted", batch_names=json.dumps(names), submitted_at=_now()))
            log(f"job {job.id}: submitted {len(prows)} paper(s) in {len(names)} batch(es)")
            n += 1
        except Exception as e:
            log(f"job {job.id}: submit failed: {e}")
            with eng.begin() as c:
                c.execute(jobs.update().where(jobs.c.id == job.id).values(error=str(e)[:500]))
    return n


_DONE_STATES = ("JOB_STATE_SUCCEEDED", "JOB_STATE_FAILED", "JOB_STATE_CANCELLED", "JOB_STATE_EXPIRED")


def collect_submitted(log=print):
    """Save results for finished batches, log usage, delete stored papers. Returns jobs still pending."""
    import grader_engine
    eng = _engine()
    client = _client()
    with eng.connect() as c:
        subs = c.execute(sa.select(jobs).where(jobs.c.status == "submitted").order_by(jobs.c.id)).fetchall()
    pending = 0
    for job in subs:
        entries = json.loads(job.batch_names or "[]")
        states = []
        results = {}
        for e in entries:
            bj = client.batches.get(name=e["name"])
            states.append(bj.state.name)
            if bj.state.name == "JOB_STATE_SUCCEEDED":
                for pid, ir in zip(e["paper_ids"], bj.dest.inlined_responses):
                    results[pid] = ir
        if not all(s in _DONE_STATES for s in states):
            pending += 1
            log(f"job {job.id}: still running ({', '.join(states)})")
            continue
        usage = []
        with eng.begin() as c:
            prow = c.execute(sa.select(papers.c.id, papers.c.filename).where(papers.c.job_id == job.id)).fetchall()
            failed = 0
            for pr in prow:
                ir = results.get(pr.id)
                if ir is None or getattr(ir, "error", None) or not getattr(ir, "response", None):
                    failed += 1
                    c.execute(papers.update().where(papers.c.id == pr.id).values(
                        status="failed", paper_enc=None,
                        feedback=f"Could not be marked overnight ({getattr(ir, 'error', None) or 'no response'})."))
                    continue
                resp = ir.response
                tokens = getattr(getattr(resp, "usage_metadata", None), "total_token_count", 0) or 0
                score, feedback, tokens = grader_engine.parse_model_output(resp.text or "", tokens, job.max_override, settings=_job_settings(job))
                c.execute(papers.update().where(papers.c.id == pr.id).values(
                    status="done", score=score, feedback=feedback, tokens=tokens, paper_enc=None))
                usage.append((pr.filename, score, feedback, tokens))
            c.execute(jobs.update().where(jobs.c.id == job.id).values(
                status="done" if failed < len(prow) else "failed", scheme_enc=None, done_at=_now(),
                error=(f"{failed} paper(s) could not be marked" if failed else None)))
        for fn, score, feedback, tokens in usage:
            try:
                db_utils.save_grade(job.username, fn, score, feedback, None, tokens)
            except Exception as e:
                log(f"usage log failed for {fn}: {e}")
        log(f"job {job.id}: collected, {len(prow) - failed} marked, {failed} failed; stored papers deleted")
    return pending


def run_nightly(max_hours=5.5, poll_seconds=300, log=print):
    """Submit, then poll until everything is collected or time runs out."""
    submit_queued(log)
    deadline = time.time() + max_hours * 3600
    while True:
        pending = collect_submitted(log)
        if pending == 0 or time.time() > deadline:
            return pending
        time.sleep(poll_seconds)
