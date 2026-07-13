"""Database abstraction — one API over SQLite (dev) and PostgreSQL (prod).

The whole app talks to `db.get_conn()` and writes SQLite-style SQL with `?`
placeholders. When DATABASE_URL points at Postgres, a thin wrapper:
  • rents a pooled psycopg connection,
  • rewrites `?` placeholders to `%s`,
  • returns dict-style rows (like sqlite3.Row),
so the ~40 existing call sites keep working unchanged. Dialect-specific SQL
(FTS5, ON CONFLICT, date math) is handled by the small helpers at the bottom
and by `db.BACKEND` branches in database.py.

Switch backends with one env var:
    DATABASE_URL=sqlite:///users.db                 (default, dev)
    DATABASE_URL=postgresql://user:pw@host:5432/db  (prod)
"""
import os
import re
import sqlite3
from contextlib import contextmanager
from urllib.parse import urlparse, unquote

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///users.db")

_parsed = urlparse(DATABASE_URL)
if _parsed.scheme in ("postgresql", "postgres"):
    BACKEND = "postgres"
elif _parsed.scheme in ("sqlite", ""):
    BACKEND = "sqlite"
else:
    raise ValueError(f"Unsupported DATABASE_URL scheme: {_parsed.scheme!r}")

# SQLite file path: sqlite:///relative.db or sqlite:////absolute.db
SQLITE_PATH = (_parsed.path.lstrip("/") or "users.db") if BACKEND == "sqlite" else None

_pool = None


def _init_pool():
    global _pool
    if _pool is None:
        from psycopg_pool import ConnectionPool
        from psycopg.rows import dict_row
        _pool = ConnectionPool(
            DATABASE_URL,
            min_size=int(os.getenv("DB_POOL_MIN", "1")),
            max_size=int(os.getenv("DB_POOL_MAX", "10")),
            kwargs={"row_factory": dict_row},
            open=True,
        )
    return _pool


# --- Placeholder translation (SQLite `?` → Postgres `%s`) -------------------
# Skip `?` inside string literals so JSON/text values are untouched.
def _to_pg_placeholders(sql: str) -> str:
    out, in_str = [], False
    for ch in sql:
        if ch == "'":
            in_str = not in_str
            out.append(ch)
        elif ch == "?" and not in_str:
            out.append("%s")
        else:
            out.append(ch)
    return "".join(out)


class _Cursor:
    """Uniform cursor: .fetchone()/.fetchall() yield dict-style rows,
    .rowcount and .lastrowid available on both backends."""
    def __init__(self, raw, backend):
        self._raw = raw
        self._backend = backend

    def fetchone(self):
        return self._raw.fetchone()

    def fetchall(self):
        return self._raw.fetchall()

    @property
    def rowcount(self):
        return self._raw.rowcount

    @property
    def lastrowid(self):
        return getattr(self._raw, "lastrowid", None)


class _Conn:
    """Uniform connection wrapper. Mirrors the sqlite3 API the app already uses:
    execute / executemany / commit / close, plus cursor()."""
    def __init__(self, raw, backend, on_close=None):
        self._raw = raw
        self._backend = backend
        self._on_close = on_close

    def _prep(self, sql):
        return _to_pg_placeholders(sql) if self._backend == "postgres" else sql

    def execute(self, sql, params=()):
        cur = self._raw.cursor()
        cur.execute(self._prep(sql), params)
        return _Cursor(cur, self._backend)

    def executemany(self, sql, seq):
        cur = self._raw.cursor()
        cur.executemany(self._prep(sql), list(seq))
        return _Cursor(cur, self._backend)

    def cursor(self):
        return _RawishCursor(self._raw.cursor(), self._backend)

    def commit(self):
        self._raw.commit()

    def rollback(self):
        self._raw.rollback()

    def close(self):
        if self._on_close:
            self._on_close(self._raw)   # return to pool
        else:
            self._raw.close()


class _RawishCursor:
    """For call sites that do conn.cursor() then cursor.execute(...)."""
    def __init__(self, raw, backend):
        self._raw = raw
        self._backend = backend

    def execute(self, sql, params=()):
        self._raw.execute(_to_pg_placeholders(sql) if self._backend == "postgres" else sql, params)
        return self

    def fetchone(self):
        return self._raw.fetchone()

    def fetchall(self):
        return self._raw.fetchall()

    @property
    def rowcount(self):
        return self._raw.rowcount

    @property
    def lastrowid(self):
        return getattr(self._raw, "lastrowid", None)


def get_conn():
    """Return a uniform connection. Caller must .close() it (returns PG conns
    to the pool). Rows behave like dicts on both backends."""
    if BACKEND == "sqlite":
        raw = sqlite3.connect(SQLITE_PATH)
        raw.row_factory = sqlite3.Row
        return _Conn(raw, "sqlite")
    pool = _init_pool()
    raw = pool.getconn()
    return _Conn(raw, "postgres", on_close=lambda c: pool.putconn(c))


@contextmanager
def conn_ctx():
    c = get_conn()
    try:
        yield c
    finally:
        c.close()


# --- Dialect helpers --------------------------------------------------------
# Autoincrement PK type differs between engines.
def autoincrement_pk() -> str:
    return "INTEGER PRIMARY KEY AUTOINCREMENT" if BACKEND == "sqlite" else "BIGSERIAL PRIMARY KEY"


def json_array_len(col: str) -> str:
    """Length of a JSON array stored in a TEXT column."""
    return f"json_array_length({col})" if BACKEND == "sqlite" else f"json_array_length({col}::json)"


def since_days_clause(column: str, days: int) -> tuple:
    """Return (sql_fragment, params) selecting rows where `column` >= today-days."""
    if BACKEND == "sqlite":
        return (f"{column} >= date('now', ?)", (f"-{days} day",))
    return (f"{column} >= (CURRENT_DATE - %s::int)::text", (days,))


# Duplicate-key exception classes, per backend — for `except db.INTEGRITY_ERRORS`.
if BACKEND == "sqlite":
    INTEGRITY_ERRORS = (sqlite3.IntegrityError,)
else:
    import psycopg
    INTEGRITY_ERRORS = (psycopg.errors.IntegrityError,)
