"""SQLite locally, pooled PostgreSQL on Vercel. All SQL templates are static."""
import os
import re
import sqlite3
from contextlib import contextmanager

url = os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL")

class Postgres:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, args=()):
        sql = re.sub(r'\buser\b', '"user"', sql).replace("?", "%s")
        if sql.startswith(("select * from users where id=", "select * from orders where")):
            sql += " FOR UPDATE"
        return self.conn.execute(sql, args)

    def executescript(self, ddl):
        self.conn.execute("SELECT pg_advisory_xact_lock(7139241)")
        ddl = ddl.replace("id INTEGER PRIMARY KEY", "id SERIAL PRIMARY KEY").replace(" REAL", " DOUBLE PRECISION")
        for stmt in ddl.split(";"):
            if stmt.strip():
                self.execute(stmt)

@contextmanager
def db():
    if url:
        import psycopg
        from psycopg.rows import dict_row
        try:
            with psycopg.connect(url, row_factory=dict_row, connect_timeout=8, prepare_threshold=None) as conn:
                yield Postgres(conn)
        except psycopg.errors.UniqueViolation as exc:
            raise sqlite3.IntegrityError from exc
        return
    if os.getenv("VERCEL"):
        raise RuntimeError("Connect a PostgreSQL database and set DATABASE_URL before deploying")
    c = sqlite3.connect(os.getenv("DB", "twiggy.db"), isolation_level=None, timeout=10)
    c.row_factory = sqlite3.Row
    try:
        c.execute("BEGIN IMMEDIATE")
        yield c
        c.commit()
    finally:
        c.close()
