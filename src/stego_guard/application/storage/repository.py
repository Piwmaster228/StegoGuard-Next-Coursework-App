"""SQLite persistence and bounded history queries."""

from contextlib import contextmanager, closing
from dataclasses import dataclass
from datetime import datetime, timezone
from importlib.resources import files
import json
import sqlite3

from .. import APP_VERSION, CORE_VERSION


SCHEMA_VERSION = 1
PAGE_SIZE = 25
ACTIVE = "('waiting', 'running')"


class ActiveJobError(ValueError):
    """The selected deletion would affect an active job."""


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


@dataclass(frozen=True)
class Filters:
    name: str = ""
    start: str | None = None
    end: str | None = None
    kind: str = ""
    mode: str = ""
    format: str = ""
    model: str = ""
    status: str = ""
    sort: str = "newest"
    ordinal: int | None = None

    @property
    def item_filter(self):
        return bool(self.name or self.format or self.model or self.status or self.ordinal is not None)

    def items(self):
        conditions, values = [], []
        for column, value in (("i.format", self.format), ("r.model", self.model)):
            if value:
                conditions.append(f"{column} = ?")
                values.append(value)
        if self.status:
            conditions.append("coalesce(r.status, i.state) = ?")
            values.append(self.status)
        if self.ordinal is not None:
            conditions.append("i.ordinal = ?")
            values.append(self.ordinal)
        if self.name:
            conditions.append("(instr(casefold(j.name), ?) OR instr(casefold(i.name), ?))")
            values.extend((self.name.casefold(),) * 2)
        return " AND ".join(conditions) or "1", values

    def jobs(self, ids=()):
        conditions, values = [], []
        for clause, value in (
            ("j.created_at >= ?", self.start), ("j.created_at < ?", self.end),
            ("j.kind = ?", self.kind), ("j.mode = ?", self.mode),
        ):
            if value:
                conditions.append(clause)
                values.append(value)
        if ids:
            conditions.append(f"j.id IN ({','.join('?' for _ in ids)})")
            values.extend(ids)
        if self.item_filter:
            clause, parameters = self.items()
            predicate = f"EXISTS (SELECT 1 FROM {ITEMS} WHERE i.job_id = j.id AND {clause})"
            if self.name and not (self.format or self.model or self.status or self.ordinal is not None):
                predicate = f"(instr(casefold(j.name), ?) OR {predicate})"
                parameters.insert(0, self.name.casefold())
            conditions.append(predicate)
            values.extend(parameters)
        return " AND ".join(conditions) or "1", values


ITEMS = "analysis_items i LEFT JOIN analysis_results r USING (job_id, ordinal)"
ORDER = {
    "newest": "j.created_at DESC, j.id DESC",
    "oldest": "j.created_at, j.id",
    "name": "casefold(j.name), j.created_at DESC, j.id",
}


class HistoryRepository:
    def __init__(self, path, *, timeout=0.4):
        self.path = path
        self.timeout = timeout

    @contextmanager
    def connection(self, *, write=False, create=False):
        uri = self.path.resolve().as_uri() + ("?mode=rwc" if create else "?mode=rw")
        with closing(sqlite3.connect(uri, uri=True, timeout=self.timeout)) as db:
            db.row_factory = sqlite3.Row
            db.create_function("casefold", 1, str.casefold, deterministic=True)
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                if not create:
                    db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection(create=True) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                if db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' LIMIT 1").fetchone():
                    raise sqlite3.DatabaseError("Unversioned history")
                db.executescript(files(__package__).joinpath("schema.sql").read_text(encoding="ascii"))
            elif version != SCHEMA_VERSION:
                raise sqlite3.DatabaseError("Unsupported history schema")
            db.execute("PRAGMA journal_mode = WAL").fetchone()
            db.execute(f"""UPDATE analysis_jobs SET state='interrupted', completed_at=?,
                          reason='application_interrupted' WHERE state IN {ACTIVE}""", (utc_now(),))

    def start(self, job, items):
        with self.connection(write=True) as db:
            inserted = db.execute("""
                INSERT INTO analysis_jobs
                (id,kind,phase,name,mode,created_at,state,selected_count,application_version,core_version,capture_json)
                VALUES (?,?,?,?,?,?,'waiting',?,?,?,?) ON CONFLICT(id) DO NOTHING
                """, (*job[:7], APP_VERSION, CORE_VERSION, job[7]))
            if inserted.rowcount:
                self._insert_items(db, job[0], items)

    @staticmethod
    def _insert_items(db, id, items):
        db.executemany("""
            INSERT INTO analysis_items
            (job_id,ordinal,name,format,size,width,height,state,network_json)
            VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(job_id,ordinal) DO NOTHING
            """, ((id, *item) for item in items))

    def running(self, id, at):
        with self.connection(write=True) as db:
            db.execute("UPDATE analysis_jobs SET state='running', started_at=? WHERE id=? AND state='waiting'",
                       (at, id))

    def record(self, id, ordinal, at, result):
        with self.connection(write=True) as db:
            self._record(db, id, ordinal, at, result)

    @staticmethod
    def _record(db, id, ordinal, at, result):
        inserted = db.execute(f"""
            INSERT INTO analysis_results
            (job_id,ordinal,status,model,elapsed_ms,decision,ranking_score,completed_at,result_json)
            SELECT i.job_id, i.ordinal, ?,?,?,?,?,?,? FROM analysis_items i
            JOIN analysis_jobs j ON j.id=i.job_id
            WHERE i.job_id=? AND i.ordinal=? AND i.state='unchecked' AND j.state IN {ACTIVE}
            ON CONFLICT(job_id,ordinal) DO NOTHING
            """, (result["status"], result["model_id"], result["elapsed_ms"], result["decision"],
                  result["ranking_score"], at, encode(result), id, ordinal))
        if inserted.rowcount:
            db.execute("""
                UPDATE analysis_items SET state='checked', format=coalesce(?,format),
                width=coalesce(?,width), height=coalesce(?,height), image_mode=?
                WHERE job_id=? AND ordinal=?
                """, (result["file_format"], result["image_width"], result["image_height"],
                      result["image_mode"], id, ordinal))

    def finish(self, id, state, at, elapsed=None, reason=None, *, capture=None, items=(), results=()):
        with self.connection(write=True) as db:
            if not db.execute(f"SELECT 1 FROM analysis_jobs WHERE id=? AND state IN {ACTIVE}", (id,)).fetchone():
                return
            self._insert_items(db, id, items)
            for ordinal, completed, result in results:
                self._record(db, id, ordinal, completed, result)
            db.execute("""
                UPDATE analysis_jobs SET state=?, completed_at=?, elapsed_ms=?, reason=?,
                capture_json=coalesce(?,capture_json)
                WHERE id=?
                """, (state, at, elapsed, reason, capture, id))

    def list_jobs(self, filters=Filters(), page=0):
        where, values = filters.jobs()
        with self.connection() as db:
            jobs = db.execute(f"""
                SELECT j.* FROM analysis_jobs j WHERE {where}
                ORDER BY {ORDER[filters.sort]} LIMIT ? OFFSET ?
                """, (*values, PAGE_SIZE + 1, max(page, 0) * PAGE_SIZE)).fetchall()
            return [self.job_totals(db, row) for row in jobs[:PAGE_SIZE]], len(jobs) > PAGE_SIZE

    @staticmethod
    def job_totals(db, job):
        totals = db.execute(f"""
            SELECT count(r.status) AS completed,
                   count(CASE WHEN r.status='suspicious' THEN 1 END) AS suspicious,
                   count(CASE WHEN r.status='analysis_error' THEN 1 END) AS errors,
                   count(CASE WHEN i.state='extraction_error' THEN 1 END) AS extraction_errors
            FROM {ITEMS} WHERE i.job_id=?
            """, (job["id"],)).fetchone()
        return dict(job) | dict(totals)

    def details(self, id, page=None):
        with self.connection() as db:
            job = db.execute("SELECT * FROM analysis_jobs WHERE id=?", (id,)).fetchone()
            if not job:
                return None, [], False
            items = self.read_items(db, id, page=page)
            more = page is not None and len(items) > PAGE_SIZE
            return dict(job), items[:PAGE_SIZE] if more else items, more

    @staticmethod
    def read_items(db, id, filters=None, *, page=None):
        where, values = filters.items() if filters else ("1", [])
        limit = "" if page is None else " LIMIT ? OFFSET ?"
        paging = () if page is None else (PAGE_SIZE + 1, max(page, 0) * PAGE_SIZE)
        return [dict(row) for row in db.execute(f"""
            SELECT i.*, r.result_json, r.status, r.model, r.completed_at
            FROM {ITEMS} JOIN analysis_jobs j ON j.id=i.job_id
            WHERE i.job_id=? AND {where} ORDER BY i.ordinal {limit}
            """, (id, *values, *paging))]

    def delete(self, ids=()):
        where, values = Filters().jobs(ids)
        with self.connection(write=True) as db:
            if db.execute(f"SELECT 1 FROM analysis_jobs j WHERE {where} AND state IN {ACTIVE}",
                          values).fetchone():
                raise ActiveJobError("Active history")
            return db.execute(f"DELETE FROM analysis_jobs AS j WHERE {where}", values).rowcount
