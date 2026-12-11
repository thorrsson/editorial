"""Database layer: SQLite locally, PostgreSQL for deployment.

The store uses `?` placeholders; the Postgres adapter rewrites them to `%s`.
Upserts consistently target the `id` primary key. Payloads are JSON text, with
the queryable keys in real columns and indexes.
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlparse

POOLS: dict[str, Any] = {}
POOL_LOCK = threading.Lock()
SQLITE_INIT: set[str] = set()


def is_postgres(dsn: str) -> bool:
    return dsn.startswith(("postgres://", "postgresql://"))


def _pool(dsn: str):
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    with POOL_LOCK:
        if dsn not in POOLS:
            # psycopg wants postgres:// or postgresql://; sslmode is passed through.
            POOLS[dsn] = ConnectionPool(
                conninfo=dsn,
                min_size=1,
                max_size=6,
                kwargs={"row_factory": dict_row},
                open=True,
            )
        return POOLS[dsn]


class _Tx:
    def __init__(self, conn, db: "Database"):
        self.conn = conn
        self.db = db

    def execute(self, sql: str, params: Iterable = ()):
        return self.conn.execute(self.db.sql(sql), tuple(params))

    def executemany(self, sql: str, rows: Iterable[Iterable]):
        if self.db.postgres:
            with self.conn.cursor() as cursor:
                cursor.executemany(self.db.sql(sql), rows)
                return cursor
        return self.conn.executemany(self.db.sql(sql), rows)


class Database:
    def __init__(self, dsn: str):
        self.dsn = str(dsn)
        self.postgres = is_postgres(self.dsn)
        self.path = None if self.postgres else str(Path(self.dsn).expanduser())
        if self.postgres:
            self.pool = _pool(self.dsn)
        else:
            assert self.path is not None
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)

    def sql(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.postgres else sql

    @contextmanager
    def transaction(self):
        if self.postgres:
            with self.pool.connection() as conn:
                yield _Tx(conn, self)
            return
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        try:
            yield _Tx(conn, self)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def execute(self, sql: str, params: Iterable = ()) -> None:
        with self.transaction() as c:
            c.execute(sql, params)

    def executemany(self, sql: str, rows: Iterable[Iterable]) -> None:
        with self.transaction() as c:
            c.executemany(sql, rows)

    def query(self, sql: str, params: Iterable = ()) -> list[Any]:
        with self.transaction() as c:
            return c.execute(sql, params).fetchall()

    def one(self, sql: str, params: Iterable = ()) -> Any | None:
        with self.transaction() as c:
            return c.execute(sql, params).fetchone()

    def script(self, sql: str) -> None:
        for statement in sql.split(";"):
            statement = statement.strip()
            if statement:
                self.execute(statement)

    def init_sqlite(self) -> None:
        if self.postgres:
            return
        with POOL_LOCK:
            if self.path in SQLITE_INIT:
                return
            SQLITE_INIT.add(self.path)
        conn = sqlite3.connect(self.path)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
        finally:
            conn.close()

    def describe(self) -> tuple[str, str]:
        if not self.postgres:
            path = Path(self.path).resolve()
            return path.name, str(path)
        parsed = urlparse(self.dsn)
        host = parsed.hostname or "postgres"
        db = (parsed.path or "/").lstrip("/") or "postgres"
        port = f":{parsed.port}" if parsed.port else ""
        return db, f"postgresql://{host}{port}/{db}"
