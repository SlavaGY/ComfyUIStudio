"""Queries for the IEditor job history and SQLite storage for large archives."""

from __future__ import annotations

import base64
import binascii
import json
import math
import os
import shutil
import sqlite3
import tempfile
import uuid
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

Job = dict[str, Any]
SQLITE_THRESHOLD = 1000
UNDATED = -62135596801.0
LAST_DATE = 253402214399.0


def job_time(job: Job) -> float:
    value = job.get("created_at")
    if isinstance(value, int | float) and not isinstance(value, bool) and UNDATED < value <= LAST_DATE:
        return float(value)
    return UNDATED


def job_key(job: Job) -> tuple[float, str]:
    return job_time(job), job["prompt_id"]


def job_prompt(job: Job) -> str:
    value = job.get("prompt")
    return value if isinstance(value, str) else ""


def archive_timezone(value: str) -> tzinfo:
    return UTC if value in ("UTC", "Etc/UTC", "GMT") else ZoneInfo(value)


def archive_day(stamp: float, zone: tzinfo) -> str:
    if stamp == UNDATED:
        return "undated"
    try:
        return datetime.fromtimestamp(stamp, zone).date().isoformat()
    except (OSError, OverflowError, ValueError):
        return "undated"


def archive_day_bounds(day: str, zone: tzinfo) -> tuple[float, float]:
    if day == "undated":
        return UNDATED, math.nextafter(UNDATED, math.inf)
    current = date.fromisoformat(day)
    if current.isoformat() != day:
        raise ValueError("Invalid history date")
    after = current + timedelta(days=1)
    return datetime.combine(current, time.min, zone).timestamp(), datetime.combine(after, time.min, zone).timestamp()


def encode_cursor(key: tuple[float, str]) -> str:
    return base64.urlsafe_b64encode(json.dumps(key, separators=(",", ":")).encode()).decode().rstrip("=")


def decode_cursor(value: str | None) -> tuple[float, str] | None:
    if value is None:
        return None
    try:
        stamp, prompt_id = json.loads(base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True))
        if (
            type(stamp) not in (int, float)
            or not UNDATED <= stamp <= LAST_DATE
            or not isinstance(prompt_id, str)
        ):
            raise ValueError
    except (binascii.Error, ValueError, UnicodeError, TypeError) as exc:
        raise ValueError("Invalid history cursor") from exc
    return float(stamp), prompt_id


def summary_job(job: Job) -> Job:
    stamp = job_time(job)
    summary = {
        "prompt_id": job["prompt_id"],
        "created_at": stamp if stamp != UNDATED else None,
        "prompt": job_prompt(job)[:120],
        "image_count": job.get("image_count", 0),
    }
    if job.get("persistence_pending"):
        summary["persistence_pending"] = True
    result = job.get("result")
    if isinstance(result, dict) and result:
        images = result.get("images")
        summary["result"] = {
            "state": result.get("state"),
            "images": images[:1] if isinstance(images, list) else [],
            "completed_at": result.get("completed_at"),
        }
    return summary


@dataclass(frozen=True)
class HistoryQuery:
    limit: int
    before: tuple[float, str] | None
    bounds: tuple[float, float] | None
    search: str

    def matches(self, job: Job) -> bool:
        return (
            (self.before is None or job_key(job) < self.before)
            and (self.bounds is None or self.bounds[0] <= job_time(job) < self.bounds[1])
            and (not self.search or self.search in job_prompt(job).casefold())
        )


def make_page(jobs: list[Job], query: HistoryQuery) -> dict[str, Any]:
    matching = sorted(filter(query.matches, jobs), key=job_key, reverse=True)
    items = matching[:query.limit]
    return {
        "jobs": [summary_job(job) for job in items],
        "next_cursor": encode_cursor(job_key(items[-1])) if len(matching) > query.limit else None,
    }


def make_calendar(stamps: list[float], zone: tzinfo) -> dict[str, Any]:
    counts = Counter(archive_day(stamp, zone) for stamp in stamps)
    return {
        "days": [
            {"date": day, "count": counts[day]}
            for day in sorted(counts, key=lambda day: (day != "undated", day), reverse=True)
        ],
        "total": len(stamps),
    }


def serialize(job: Job) -> str:
    return json.dumps(job, ensure_ascii=False, separators=(",", ":"))


def is_deleted(job: Job) -> bool:
    return job.get("deleted_at") is not None


def _database_row(job: Job) -> tuple[str, float, str, int, int, str, str]:
    return (
        job["prompt_id"],
        job_time(job),
        job_prompt(job).casefold(),
        int(not job.get("result")),
        int(not is_deleted(job)),
        serialize(job),
        serialize(summary_job(job)),
    )


_INSERT = """
INSERT INTO jobs(prompt_id, sort_time, prompt_search, active, visible, payload, summary)
VALUES (?, ?, ?, ?, ?, ?, ?)
"""

_UPSERT = _INSERT + """
ON CONFLICT(prompt_id) DO UPDATE SET sort_time=excluded.sort_time,
    prompt_search=excluded.prompt_search, active=excluded.active, visible=excluded.visible,
    payload=excluded.payload, summary=excluded.summary
"""


class InvalidHistoryDatabase(sqlite3.DatabaseError):
    pass


class HistoryDatabase:
    def __init__(self, path: Path):
        self.path = path
        self.backup = path.with_suffix(".sqlite3.bak")
        self.marker = path.with_suffix(".sqlite3.migrated")

    def _open(self, *, write: bool = False) -> sqlite3.Connection:
        mode = "rw" if write else "ro"
        return sqlite3.connect(f"{self.path.resolve().as_uri()}?mode={mode}", uri=True, timeout=1.5)

    def established(self) -> bool:
        return self.path.exists() or self.marker.exists()

    def initialize(self, jobs: list[Job]) -> None:
        if self.path.is_file():
            self.check()
            return
        if self.marker.exists():
            raise InvalidHistoryDatabase("Existing IEditor history database is missing")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(suffix=".sqlite3", dir=self.path.parent)
        os.close(fd)
        temporary = Path(name)
        try:
            rows: dict[str, Job] = {}
            for job in jobs:
                rows.setdefault(job["prompt_id"], job)
            with closing(sqlite3.connect(temporary)) as con, con:
                con.executescript(
                    """
                    CREATE TABLE jobs (
                        prompt_id TEXT PRIMARY KEY, sort_time REAL NOT NULL, prompt_search TEXT NOT NULL,
                        active INTEGER NOT NULL, visible INTEGER NOT NULL, payload TEXT NOT NULL, summary TEXT NOT NULL
                    );
                    CREATE INDEX jobs_date ON jobs(sort_time DESC, prompt_id DESC) WHERE visible = 1;
                    CREATE INDEX jobs_active ON jobs(sort_time DESC, prompt_id DESC) WHERE active = 1 AND visible = 1;
                    PRAGMA user_version=1;
                    """
                )
                con.executemany(_INSERT, map(_database_row, rows.values()))
                count, = con.execute("SELECT COUNT(*) FROM jobs").fetchone()
                if count != len(rows):
                    raise sqlite3.DatabaseError("Job history import count differs")
                if rows:
                    for prompt_id in {next(iter(rows)), next(reversed(rows))}:
                        raw, = con.execute("SELECT payload FROM jobs WHERE prompt_id=?", (prompt_id,)).fetchone()
                        if json.loads(raw) != rows[prompt_id]:
                            raise sqlite3.DatabaseError("Job history import sample differs")
            try:
                if os.name == "nt":
                    temporary.rename(self.path)
                else:
                    os.link(temporary, self.path)
            except FileExistsError:
                self.check()
            self.create_backup()
            self.marker.touch(exist_ok=True)
        finally:
            temporary.unlink(missing_ok=True)

    def check(self) -> None:
        with closing(self._open()) as con:
            self._validate(con)

    @staticmethod
    def _validate(con: sqlite3.Connection) -> None:
        if con.execute("PRAGMA user_version").fetchone() != (1,):
            raise InvalidHistoryDatabase("Unrecognized IEditor history schema")
        con.execute("SELECT payload, summary FROM jobs WHERE visible=1 LIMIT 1").fetchone()

    def check_writable(self) -> None:
        with tempfile.TemporaryFile(dir=self.path.parent):
            pass
        with closing(self._open(write=True)) as con:
            self._validate(con)
            con.execute("BEGIN IMMEDIATE")
            con.rollback()

    def _verified_copy(self, destination: Path) -> None:
        fd, name = tempfile.mkstemp(suffix=".sqlite3", dir=self.path.parent)
        os.close(fd)
        temporary = Path(name)
        try:
            with closing(self._open()) as source, closing(sqlite3.connect(temporary)) as target:
                source.backup(target)
                if target.execute("PRAGMA quick_check").fetchone() != ("ok",):
                    raise sqlite3.DatabaseError("Invalid SQLite job history backup")
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)

    def create_backup(self) -> None:
        self._verified_copy(self.backup)

    def checked_backup(self) -> HistoryDatabase:
        backup = HistoryDatabase(self.backup)
        backup.check()
        return backup

    def restore_backup(self) -> None:
        backup = self.checked_backup()
        if self.path.is_file():
            saved = self.path.with_name(f"{self.path.name}.corrupt-{uuid.uuid4().hex}")
            shutil.copyfile(self.path, saved)
        backup._verified_copy(self.path)
        self.marker.touch(exist_ok=True)

    def get(self, prompt_id: str) -> Job | None:
        return self.get_many([prompt_id]).get(prompt_id)

    def get_many(self, prompt_ids: list[str]) -> dict[str, Job]:
        if not prompt_ids:
            return {}
        placeholders = ",".join("?" for _ in prompt_ids)
        with closing(self._open()) as con:
            return {
                prompt_id: json.loads(raw) for prompt_id, raw in con.execute(
                    f"SELECT prompt_id,payload FROM jobs WHERE visible=1 AND prompt_id IN ({placeholders})",
                    prompt_ids,
                )
            }

    def upsert(self, updates: dict[str, Job]) -> None:
        with closing(self._open(write=True)) as con, con:
            con.execute("BEGIN IMMEDIATE")
            for prompt_id, update in updates.items():
                row = con.execute("SELECT payload FROM jobs WHERE prompt_id=?", (prompt_id,)).fetchone()
                if row:
                    existing = json.loads(row[0])
                    update = {**existing, **update}
                    if existing.get("result"):
                        update["result"] = existing["result"]
                con.execute(_UPSERT, _database_row(update))

    def set_deleted(self, prompt_id: str, deleted_at: float | None) -> str:
        with closing(self._open(write=True)) as con, con:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute("SELECT payload FROM jobs WHERE prompt_id=?", (prompt_id,)).fetchone()
            if row is None:
                return "not_found"
            job = json.loads(row[0])
            if not job.get("result"):
                return "active"
            previous = job.get("deleted_at")
            if deleted_at is None:
                job.pop("deleted_at", None)
            elif not is_deleted(job):
                job["deleted_at"] = deleted_at
            if previous != job.get("deleted_at"):
                con.execute(_UPSERT, _database_row(job))
            return "ok"

    def lists(self, *, active: bool = False, include_deleted: bool = False) -> list[Job]:
        fields = "payload FROM jobs"
        if active:
            fields = "summary FROM jobs WHERE active = 1 AND visible = 1"
        elif not include_deleted:
            fields += " WHERE visible = 1"
        with closing(self._open()) as con:
            return [
                json.loads(raw) for raw, in
                con.execute(f"SELECT {fields} ORDER BY sort_time DESC, prompt_id DESC")
            ]

    def calendar(self, search: str, zone: tzinfo) -> dict[str, Any]:
        with closing(self._open()) as con:
            if search:
                stamps = [stamp for stamp, in con.execute(
                    "SELECT sort_time FROM jobs WHERE visible = 1 AND instr(prompt_search, ?) > 0", (search,),
                )]
            else:
                stamps = [stamp for stamp, in con.execute("SELECT sort_time FROM jobs WHERE visible = 1")]
        return make_calendar(stamps, zone)

    def page(self, query: HistoryQuery) -> dict[str, Any]:
        conditions = ["visible = 1"]
        params: list[str | float | int] = []
        if query.before is not None:
            conditions.append("(sort_time, prompt_id) < (?, ?)")
            params.extend(query.before)
        if query.bounds is not None:
            conditions.append("sort_time >= ? AND sort_time < ?")
            params.extend(query.bounds)
        if query.search:
            conditions.append("instr(prompt_search, ?) > 0")
            params.append(query.search)
        clause = " WHERE " + " AND ".join(conditions) if conditions else ""
        params.append(query.limit + 1)
        with closing(self._open()) as con:
            rows = con.execute(
                f"SELECT sort_time, prompt_id, summary FROM jobs{clause} "
                "ORDER BY sort_time DESC, prompt_id DESC LIMIT ?",
                params,
            ).fetchall()
        items = rows[:query.limit]
        return {
            "jobs": [json.loads(summary) for _, _, summary in items],
            "next_cursor": encode_cursor(items[-1][:2]) if len(rows) > query.limit else None,
        }
