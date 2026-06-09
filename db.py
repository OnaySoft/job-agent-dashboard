import sqlite3
import logging
import secrets
import string
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class Job:
    title: str
    company: str
    location: str
    url: str
    description: str
    source: str  # "linkedin" | "indeed"
    match_score: int = 0
    missing_skills: list = field(default_factory=list)
    cover_letter: str = ""
    status: str = "new"  # new | applied | rejected | ignored
    found_at: str = field(default_factory=lambda: datetime.now().isoformat())
    applied_at: Optional[str] = None
    id: Optional[int] = None


CREATE_JOBS_SQL = """
CREATE TABLE IF NOT EXISTS jobs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL,
    company     TEXT NOT NULL,
    location    TEXT,
    url         TEXT UNIQUE NOT NULL,
    description TEXT,
    source      TEXT,
    match_score INTEGER DEFAULT 0,
    missing_skills TEXT DEFAULT '[]',
    cover_letter TEXT DEFAULT '',
    status      TEXT DEFAULT 'new',
    found_at    TEXT,
    applied_at  TEXT
)
"""

CREATE_CREDENTIALS_SQL = """
CREATE TABLE IF NOT EXISTS platform_credentials (
    domain      TEXT PRIMARY KEY,
    email       TEXT NOT NULL,
    password    TEXT NOT NULL,
    created_at  TEXT
)
"""


class JobDB:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self._init_db()

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self):
        with self._conn() as conn:
            conn.execute(CREATE_JOBS_SQL)
            conn.execute(CREATE_CREDENTIALS_SQL)

    def insert(self, job: Job) -> Optional[int]:
        """İlanı ekler. URL zaten varsa None döner (duplicate)."""
        sql = """
        INSERT OR IGNORE INTO jobs
            (title, company, location, url, description, source,
             match_score, missing_skills, cover_letter, status, found_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        import json
        with self._conn() as conn:
            cur = conn.execute(sql, (
                job.title, job.company, job.location, job.url,
                job.description, job.source, job.match_score,
                json.dumps(job.missing_skills, ensure_ascii=False),
                job.cover_letter, job.status, job.found_at,
            ))
            if cur.lastrowid:
                job.id = cur.lastrowid
                return cur.lastrowid
        return None

    def update_status(self, job_id: int, status: str, applied_at: Optional[str] = None):
        with self._conn() as conn:
            conn.execute(
                "UPDATE jobs SET status = ?, applied_at = ? WHERE id = ?",
                (status, applied_at, job_id),
            )

    def exists(self, url: str) -> bool:
        with self._conn() as conn:
            row = conn.execute("SELECT 1 FROM jobs WHERE url = ?", (url,)).fetchone()
            return row is not None

    def get_pending(self) -> list[Job]:
        """Başvurulacak (new) ilanları döner."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs WHERE status = 'new' ORDER BY match_score DESC"
            ).fetchall()
            return [self._row_to_job(r) for r in rows]

    def all(self) -> list[Job]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM jobs ORDER BY found_at DESC").fetchall()
            return [self._row_to_job(r) for r in rows]

    def save_credential(self, domain: str, email: str, password: str):
        with self._conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO platform_credentials (domain, email, password, created_at) VALUES (?,?,?,?)",
                (domain, email, password, datetime.now().isoformat()),
            )
        logger.info(f"Credential kaydedildi: {domain}")

    def get_credential(self, domain: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT email, password FROM platform_credentials WHERE domain = ?", (domain,)
            ).fetchone()
            return dict(row) if row else None

    @staticmethod
    def _row_to_job(row: sqlite3.Row) -> Job:
        import json
        d = dict(row)
        d["missing_skills"] = json.loads(d.get("missing_skills") or "[]")
        return Job(**d)
