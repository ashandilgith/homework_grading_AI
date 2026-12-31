"""Database helpers for Eskwela.

Picks a backend in this order, so the app can run with zero fixed cost:
1. DATABASE_URL           - any SQLAlchemy URL, e.g. a free Supabase / Neon Postgres:
                            postgresql+pg8000://user:pass@host:5432/dbname
2. INSTANCE_CONNECTION_NAME - Google Cloud SQL (original setup, paid)
3. Local SQLite file       - eskwela.db next to the app (fine for testing; resets
                            on Streamlit Community Cloud reboots)
"""
import os
import sqlalchemy

pool = None
BACKEND = None

_SCHEMA_PG = """CREATE TABLE IF NOT EXISTS grading_logs (
    id SERIAL PRIMARY KEY,
    username VARCHAR(50),
    filename VARCHAR(255),
    score INT,
    feedback TEXT,
    file_url TEXT,
    tokens_used INT DEFAULT 0,
    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);"""

_SCHEMA_SQLITE = """CREATE TABLE IF NOT EXISTS grading_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT,
    filename TEXT,
    score INTEGER,
    feedback TEXT,
    file_url TEXT,
    tokens_used INTEGER DEFAULT 0,
    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);"""


_ADMIN_SCHEMA = """CREATE TABLE IF NOT EXISTS tutor_admin (
    username VARCHAR(50) PRIMARY KEY,
    limit_tokens BIGINT,
    reset_at TIMESTAMP,
    disabled INT DEFAULT 0,
    note TEXT,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);"""

_PROFILE_COLS = [("display_name", "VARCHAR(120)"), ("model", "VARCHAR(80)"), ("keep_days", "INT"),
                 ("mode", "VARCHAR(20)"), ("created_at", "TIMESTAMP"),
                 ("active_until", "TIMESTAMP")]

_SETTINGS_SCHEMA = """CREATE TABLE IF NOT EXISTS tutor_settings (
    username VARCHAR(50) PRIMARY KEY,
    settings TEXT,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);"""


def _cloud_sql_engine():
    from google.cloud.sql.connector import Connector, IPTypes

    connector = Connector()

    def getconn():
        return connector.connect(
            os.environ["INSTANCE_CONNECTION_NAME"],
            "pg8000",
            user=os.environ["DB_USER"],
            password=os.environ["DB_PASS"],
            db=os.environ["DB_NAME"],
            ip_type=IPTypes.PUBLIC,
        )

    return sqlalchemy.create_engine("postgresql+pg8000://", creator=getconn)


def init_connection_pool():
    global pool, BACKEND
    if pool is not None:
        return pool

    if os.environ.get("DATABASE_URL"):
        url = os.environ["DATABASE_URL"].strip()
        # Supabase/Neon give postgres:// or postgresql:// URLs; use the pure-Python pg8000 driver.
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                url = "postgresql+pg8000://" + url[len(prefix):]
        url = url.split("?")[0]  # drop ?sslmode=require (pg8000 takes SSL via connect_args)
        import ssl
        local = any(h in url for h in ("@localhost", "@127.0.0.1"))
        ctx = ssl.create_default_context()
        if "supabase" in url or os.environ.get("DB_SSL_NO_VERIFY") == "1":
            # Supabase's pooler presents its own CA, not in the default trust store.
            # The connection is still encrypted; set DB_SSL_CA to a CA file to verify it.
            ca = os.environ.get("DB_SSL_CA")
            if ca and os.path.exists(ca):
                ctx = ssl.create_default_context(cafile=ca)
            else:
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
        pool = sqlalchemy.create_engine(
            url, pool_pre_ping=True,
            connect_args={} if local else {"ssl_context": ctx})
        BACKEND = "postgres"
    elif os.environ.get("INSTANCE_CONNECTION_NAME"):
        pool = _cloud_sql_engine()
        BACKEND = "cloudsql"
    else:
        path = os.environ.get("SQLITE_PATH", "eskwela.db")
        pool = sqlalchemy.create_engine(f"sqlite:///{path}")
        BACKEND = "sqlite"

    with pool.connect() as c:
        c.execute(sqlalchemy.text(_SCHEMA_SQLITE if BACKEND == "sqlite" else _SCHEMA_PG))
        c.execute(sqlalchemy.text(_SETTINGS_SCHEMA))
        c.execute(sqlalchemy.text(_ADMIN_SCHEMA))
        c.commit()
    # Profile fields added 28 Dec 2026 (each in its own step so an existing column never blocks the rest)
    for col, typ in _PROFILE_COLS:
        try:
            with pool.connect() as c:
                if BACKEND == "sqlite":
                    have = [r[1] for r in c.execute(sqlalchemy.text("PRAGMA table_info(tutor_admin)"))]
                    if col not in have:
                        c.execute(sqlalchemy.text(f"ALTER TABLE tutor_admin ADD COLUMN {col} {typ}"))
                else:
                    c.execute(sqlalchemy.text(f"ALTER TABLE tutor_admin ADD COLUMN IF NOT EXISTS {col} {typ}"))
                c.commit()
        except Exception:
            pass
    return pool


def get_db_connection():
    return init_connection_pool().connect()


def save_grade(tutor_name, filename, score, feedback, file_url, tokens_used=0):
    """Saves the grading result and the token usage."""
    with init_connection_pool().connect() as db_conn:
        db_conn.execute(
            sqlalchemy.text(
                """INSERT INTO grading_logs
                   (username, filename, score, feedback, file_url, tokens_used)
                   VALUES (:u, :f, :s, :fb, :url, :tok)"""
            ),
            {"u": tutor_name, "f": filename, "s": score, "fb": feedback,
             "url": file_url, "tok": tokens_used},
        )
        db_conn.commit()


def get_tutor_usage(username):
    """Returns (tokens used, papers graded) for a tutor since their last admin reset."""
    ov = get_admin_overrides().get(username, {})
    since = ov.get("reset_at")
    q = "SELECT COALESCE(SUM(tokens_used), 0), COUNT(*) FROM grading_logs WHERE username = :u"
    params = {"u": username}
    if since:
        q += " AND timestamp >= :since"
        params["since"] = since
    with init_connection_pool().connect() as db_conn:
        row = db_conn.execute(sqlalchemy.text(q), params).fetchone()
    return int(row[0] or 0), int(row[1] or 0)


def get_admin_overrides():
    """{code: {limit_tokens, reset_at, disabled, note, display_name, model, keep_days, mode}} set from the Admin tab."""
    with init_connection_pool().connect() as c:
        rows = c.execute(sqlalchemy.text(
            "SELECT username, limit_tokens, reset_at, disabled, note, display_name, model, keep_days, mode, updated_at, "
            "active_until FROM tutor_admin")).fetchall()
    return {r[0]: {"limit_tokens": r[1], "reset_at": r[2], "disabled": bool(r[3]), "note": r[4],
                   "display_name": r[5], "model": r[6], "keep_days": r[7], "mode": r[8], "updated_at": r[9],
                   "active_until": r[10]}
            for r in rows}


def admin_save_user(username, limit_tokens, model, keep_days, mode, display_name="", disabled=False,
                    active_until=None):
    """Creates or updates a tutor code's profile from the Admin tab.
    active_until: a UTC datetime after which the code stops working (demo codes), or None for no end date."""
    import datetime
    fields = dict(limit_tokens=int(limit_tokens), model=model, keep_days=int(keep_days), mode=mode,
                  display_name=(display_name or "").strip()[:120], disabled=1 if disabled else 0,
                  active_until=active_until)
    with init_connection_pool().connect() as c:
        exists = c.execute(sqlalchemy.text("SELECT 1 FROM tutor_admin WHERE username = :u"), {"u": username}).fetchone()
    if not exists:
        fields["created_at"] = datetime.datetime.utcnow()
    _upsert_admin(username, **fields)


def get_usage_all():
    """{code: (tokens since its last reset, uploads since reset, last upload time)} for every code."""
    ov = get_admin_overrides()
    out = {}
    with init_connection_pool().connect() as c:
        rows = c.execute(sqlalchemy.text(
            "SELECT username, tokens_used, timestamp FROM grading_logs")).fetchall()
    for u, tok, ts in rows:
        since = (ov.get(u) or {}).get("reset_at")
        if since and ts and ts < since:
            continue
        t, n, last = out.get(u, (0, 0, None))
        out[u] = (t + int(tok or 0), n + 1, max(last, ts) if last and ts else (ts or last))
    return out


def _upsert_admin(username, **fields):
    cols = ", ".join(f"{k} = :{k}" for k in fields)
    with init_connection_pool().connect() as c:
        n = c.execute(sqlalchemy.text(f"UPDATE tutor_admin SET {cols}, updated_at = CURRENT_TIMESTAMP WHERE username = :u"),
                      {"u": username, **fields}).rowcount
        if not n:
            keys = ", ".join(["username", *fields]); vals = ", ".join([":u", *[f":{k}" for k in fields]])
            c.execute(sqlalchemy.text(f"INSERT INTO tutor_admin ({keys}) VALUES ({vals})"), {"u": username, **fields})
        c.commit()


def admin_set_limit(username, limit_tokens, note=None):
    _upsert_admin(username, limit_tokens=int(limit_tokens), disabled=0, note=note)


def admin_reset_usage(username):
    import datetime
    _upsert_admin(username, reset_at=datetime.datetime.utcnow())


def admin_set_disabled(username, disabled=True):
    _upsert_admin(username, disabled=1 if disabled else 0)


def get_tutor_history(username, limit=200):
    """Parameterised history query (the old version built SQL from user input)."""
    import pandas as pd

    with init_connection_pool().connect() as db_conn:
        return pd.read_sql(
            sqlalchemy.text(
                "SELECT filename, score, tokens_used, timestamp FROM grading_logs "
                "WHERE username = :u ORDER BY timestamp DESC LIMIT :n"
            ),
            db_conn,
            params={"u": username, "n": limit},
        )


def get_admin_stats():
    import pandas as pd

    with init_connection_pool().connect() as db_conn:
        totals = db_conn.execute(
            sqlalchemy.text("SELECT COUNT(*), COALESCE(SUM(tokens_used), 0) FROM grading_logs")
        ).fetchone()
        per_user = pd.read_sql(
            sqlalchemy.text(
                "SELECT username, COUNT(*) AS papers, SUM(tokens_used) AS tokens, MAX(timestamp) AS last_used "
                "FROM grading_logs GROUP BY username ORDER BY papers DESC"
            ),
            db_conn,
        )
        recent = pd.read_sql(
            sqlalchemy.text(
                "SELECT id, username, filename, score, tokens_used, timestamp FROM grading_logs "
                "ORDER BY timestamp DESC LIMIT 20"
            ),
            db_conn,
        )
    return int(totals[0]), int(totals[1]), per_user, recent


def get_tutor_settings(username):
    """Saved marking settings for a tutor code (dict), or {}."""
    import json
    with get_db_connection() as c:
        row = c.execute(sqlalchemy.text("SELECT settings FROM tutor_settings WHERE username = :u"),
                        {"u": username}).fetchone()
    try:
        return json.loads(row[0]) if row and row[0] else {}
    except Exception:
        return {}


def save_tutor_settings(username, settings):
    import json
    data = json.dumps(settings)
    with get_db_connection() as c:
        n = c.execute(sqlalchemy.text("UPDATE tutor_settings SET settings = :s, updated_at = CURRENT_TIMESTAMP WHERE username = :u"),
                      {"s": data, "u": username}).rowcount
        if not n:
            c.execute(sqlalchemy.text("INSERT INTO tutor_settings (username, settings) VALUES (:u, :s)"),
                      {"u": username, "s": data})
        c.commit()
