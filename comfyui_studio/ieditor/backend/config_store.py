"""Persistent form and job history, separate from the other Studio apps."""

import logging
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import tzinfo
from functools import wraps
from pathlib import Path
from typing import Any, ParamSpec, TypeVar

from comfyui_studio import app_paths
from comfyui_studio.jsonfile import (
    CORRUPT,
    MISSING,
    OK,
    UNREADABLE,
    JsonLoad,
    atomic_write_json,
    load_json,
)

from . import history_archive

DATA_DIR = Path(os.environ.get("IEDITOR_DATA_DIR") or Path(app_paths.studio_data_dir()) / "ieditor")
_lock = threading.Lock()
_state_lock = threading.Lock()
storage_use_lock = threading.RLock()
log = logging.getLogger(__name__)


def connection():
    return {
        "host": os.environ.get("IEDITOR_COMFY_HOST", "127.0.0.1"),
        "port": int(os.environ.get("IEDITOR_COMFY_PORT", "8188")),
    }


def sources_dir():
    # Read on demand so a folder selected in Studio applies without restarting
    # IEditor, including an instance started by Remote.
    from comfyui_studio.launcher.core.constants import CONFIG_PATH

    data = load_json(CONFIG_PATH).data
    settings = data.get("ieditor", {}) if isinstance(data, dict) else {}
    chosen = settings.get("sources_dir", "") if isinstance(settings, dict) else ""
    return Path(chosen).expanduser().resolve() if chosen else (DATA_DIR / "sources").resolve()


class DraftConflict(Exception):
    def __init__(self, draft: dict[str, Any]):
        super().__init__("Draft revision has changed")
        self.draft = draft


def _read_state() -> dict[str, Any]:
    result = load_json(DATA_DIR / "state.json")
    if result.status == MISSING:
        return {"revision": 0}
    if result.status != OK:
        raise OSError("IEditor draft is unavailable")
    revision = result.data.get("revision", 0)
    if type(revision) is not int or revision < 0:
        raise OSError("Invalid IEditor draft revision")
    return {**result.data, "revision": revision}


def load_state() -> dict[str, Any]:
    with _state_lock:
        return _read_state()


def save_state(state: dict[str, Any], revision: int) -> int:
    with _state_lock:
        current = _read_state()
        current_revision = current.pop("revision")
        if current == state:
            return current_revision
        if revision != current_revision:
            raise DraftConflict({**current, "revision": current_revision})
        next_revision = current_revision + 1
        atomic_write_json(DATA_DIR / "state.json", {**state, "revision": next_revision})
        return next_revision


Job = history_archive.Job
T = TypeVar("T")
P = ParamSpec("P")
_DATABASE_ERRORS = (OSError, sqlite3.Error)
_SNAPSHOT_SECONDS = 60


def using_storage(action: Callable[P, T]) -> Callable[P, T]:
    """Keep admission and draft/source changes atomic with file maintenance."""
    @wraps(action)
    def run(*args: P.args, **kwargs: P.kwargs) -> T:
        with storage_use_lock:
            return action(*args, **kwargs)
    return run


@dataclass(frozen=True)
class _JobsSnapshot:
    signature: tuple[int, int, int, int] | None
    modified_at: float | None
    jobs: list[Job]
    index: dict[str, Job]


@dataclass(frozen=True)
class _Archive:
    status: str
    snapshot: _JobsSnapshot | None
    backup: _JobsSnapshot | None = None


class HistoryUnavailable(Exception):
    def __init__(self, history: dict[str, Any]):
        super().__init__(history["status"])
        self.history = history


def _file_stat(path: Path) -> os.stat_result | None:
    try:
        return path.stat()
    except OSError:
        return None


def _signature(stat: os.stat_result | None) -> tuple[int, int, int, int] | None:
    if stat is None:
        return None
    return stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _snapshot(jobs: list[Job], stat: os.stat_result | None) -> _JobsSnapshot:
    index: dict[str, Job] = {}
    for job in jobs:
        index.setdefault(job["prompt_id"], job)
    return _JobsSnapshot(_signature(stat), stat.st_mtime if stat else None, jobs, index)


def _read_jobs(path: Path) -> JsonLoad:
    for attempt in range(3):
        if attempt:
            time.sleep(0.025 * attempt)
        loaded = load_json(path, expected_type=list)
        if loaded.status != UNREADABLE:
            break
    if loaded.status == OK and any(
        not isinstance(job, dict) or not isinstance(job.get("prompt_id"), str) for job in loaded.data
    ):
        return JsonLoad(None, CORRUPT, "Invalid IEditor job record")
    return loaded


def _merge_jobs(jobs: list[Job], updates: dict[str, Job]) -> list[Job]:
    remaining = updates.copy()
    merged = []
    seen = set()
    for job in jobs:
        prompt_id = job["prompt_id"]
        if prompt_id in seen:
            continue
        seen.add(prompt_id)
        update = remaining.pop(prompt_id, None)
        if update is not None:
            updated = {**job, **update}
            if job.get("result"):
                updated["result"] = job["result"]
            job = updated
        merged.append(job)
    return [*reversed(remaining.values()), *merged]


class _JobHistory:
    """Keep the last valid archive and accepted writes while the disk is unavailable."""

    def __init__(self, path: Path):
        self.path = path
        self.backup_path = path.with_suffix(".json.bak")
        self.database = history_archive.HistoryDatabase(path.with_suffix(".sqlite3"))
        self.database_active = False
        self.database_dirty = False
        self.next_backup = time.monotonic() + _SNAPSHOT_SECONDS
        self.snapshot: _JobsSnapshot | None = None
        self.pending: dict[str, Job] = {}
        self.read_failed = False
        self.write_failed = False

    def uses_database(self) -> bool:
        if not self.database_active:
            self.database_active = self.database.established()
        return self.database_active

    def promote(self, archive: _Archive) -> None:
        if (
            self.uses_database() or archive.status != OK or archive.snapshot is None
            or len(archive.snapshot.jobs) < history_archive.SQLITE_THRESHOLD
        ):
            return
        try:
            self.database.initialize(archive.snapshot.jobs)
        except _DATABASE_ERRORS:
            log.exception("Could not migrate IEditor history; keeping existing storage")
        if self.uses_database():
            self.snapshot = None

    def sqlite_status(self, exc: BaseException) -> str:
        try:
            self.database.path.stat()
        except FileNotFoundError:
            return MISSING
        except OSError:
            return UNREADABLE
        code = getattr(exc, "sqlite_errorcode", 0) & 255
        if isinstance(exc, history_archive.InvalidHistoryDatabase) or code in (
            sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB,
        ):
            return CORRUPT
        return UNREADABLE

    def sqlite_health(self, status: str, snapshot: os.stat_result | None) -> dict[str, Any]:
        backup = _file_stat(self.database.backup)
        return {
            "status": UNREADABLE if status == OK and self.write_failed else status,
            "stale": status != OK and snapshot is not None,
            "snapshot_at": snapshot.st_mtime if snapshot else None,
            "backup_available": backup is not None and status in (MISSING, CORRUPT),
            "persistence_pending": bool(self.pending),
        }

    def sqlite_read(
        self, read: Callable[[history_archive.HistoryDatabase], T], legacy: Callable[[_Archive], T],
    ) -> tuple[T, dict[str, Any]]:
        try:
            data = read(self.database)
        except _DATABASE_ERRORS as exc:
            status = self.sqlite_status(exc)
            try:
                data = read(self.database.checked_backup())
            except _DATABASE_ERRORS:
                archive = self.archive()
                data = legacy(archive)
                snapshot = _file_stat(self.path) if archive.snapshot else None
            else:
                snapshot = _file_stat(self.database.backup)
        else:
            status = OK
            snapshot = _file_stat(self.database.path)
        return data, self.sqlite_health(status, snapshot)

    def sqlite_probe(self) -> None:
        try:
            self.database.check_writable()
        except _DATABASE_ERRORS as exc:
            self.write_failed = True
            _, health = self.sqlite_read(lambda db: db.check(), lambda _archive: None)
            health["status"] = self.sqlite_status(exc)
            raise HistoryUnavailable(health) from exc
        self.write_failed = False

    def sqlite_retry_backup(self) -> None:
        if time.monotonic() < self.next_backup:
            return
        self.next_backup = time.monotonic() + _SNAPSHOT_SECONDS
        current = _file_stat(self.database.path)
        backup = _file_stat(self.database.backup)
        if not self.database_dirty and (current is None or backup and backup.st_mtime >= current.st_mtime):
            return
        try:
            self.database.create_backup()
        except _DATABASE_ERRORS:
            log.exception("Could not refresh IEditor history backup")
        else:
            self.database_dirty = False

    def archive(self, *, refresh: bool = False) -> _Archive:
        stat = _file_stat(self.path)
        signature = _signature(stat)
        if (
            not refresh and not self.read_failed and self.snapshot
            and signature is not None and self.snapshot.signature == signature
        ):
            return _Archive(OK, self.snapshot)
        loaded = _read_jobs(self.path)
        if loaded.status == OK:
            self.read_failed = False
            self.snapshot = _snapshot(loaded.data, stat)
            return _Archive(OK, self.snapshot)
        self.read_failed = True
        backup_read = _read_jobs(self.backup_path)
        backup = (
            _snapshot(backup_read.data, _file_stat(self.backup_path))
            if backup_read.status == OK else None
        )
        if loaded.status == MISSING and backup_read.status == MISSING and self.snapshot is None:
            return _Archive(OK, None)
        return _Archive(loaded.status, self.snapshot or backup, backup)

    def health(self, archive: _Archive) -> dict[str, Any]:
        status = UNREADABLE if archive.status == OK and self.write_failed else archive.status
        return {
            "status": status,
            "stale": archive.status != OK and archive.snapshot is not None,
            "snapshot_at": archive.snapshot.modified_at if archive.snapshot else None,
            "backup_available": archive.backup is not None,
            "persistence_pending": bool(self.pending),
        }

    def check_writable(self) -> None:
        if self.uses_database():
            self.sqlite_probe()
            return
        archive = self.archive(refresh=True)
        if archive.status != OK:
            raise HistoryUnavailable(self.health(archive))
        self.promote(archive)
        if self.uses_database():
            self.sqlite_probe()
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryFile(dir=self.path.parent):
                pass
            for path in (self.path, self.backup_path):
                try:
                    with path.open("r+b"):
                        pass
                except FileNotFoundError:
                    continue
        except OSError as exc:
            self.write_failed = True
            raise HistoryUnavailable(self.health(archive)) from exc
        self.write_failed = False

    def get(self, prompt_id: str) -> Job | None:
        return self.get_many([prompt_id]).get(prompt_id)

    def get_many(self, prompt_ids: list[str]) -> dict[str, Job]:
        found = {
            key: {**self.pending[key], "persistence_pending": True}
            for key in prompt_ids if key in self.pending
        }
        untracked = [key for key in prompt_ids if key not in found]
        if not untracked:
            return found

        def find(archive: _Archive) -> dict[str, Job]:
            if archive.snapshot is None:
                return {}
            return {
                key: job for key in untracked if (job := archive.snapshot.index.get(key))
                and not history_archive.is_deleted(job)
            }

        if self.uses_database():
            saved, _health = self.sqlite_read(lambda db: db.get_many(untracked), find)
        else:
            saved = find(self.archive())
        return {**found, **saved}

    def view(self, archive: _Archive, *, include_deleted: bool = False) -> list[Job]:
        jobs = archive.snapshot.jobs if archive.snapshot else []
        if self.pending:
            jobs = _merge_jobs(jobs, self.pending_view())
        return jobs if include_deleted else [job for job in jobs if not history_archive.is_deleted(job)]

    def pending_view(self) -> dict[str, Job]:
        return {key: {**job, "persistence_pending": True} for key, job in self.pending.items()}

    def sqlite_jobs(self, db: history_archive.HistoryDatabase, *, include_deleted: bool = False) -> list[Job]:
        jobs = db.lists(include_deleted=include_deleted)
        return _merge_jobs(jobs, self.pending_view()) if self.pending else jobs

    def sqlite_flush(self) -> None:
        try:
            self.database.upsert(self.pending)
        except _DATABASE_ERRORS:
            if not self.write_failed:
                log.exception("Could not persist IEditor jobs in SQLite; retry scheduled")
            self.write_failed = True
            return
        self.pending.clear()
        self.write_failed = False
        self.database_dirty = True

    def flush(self) -> None:
        if not self.pending:
            return
        if self.uses_database():
            self.sqlite_flush()
            return
        archive = self.archive(refresh=True)
        if archive.status != OK:
            return
        self.promote(archive)
        if self.uses_database():
            self.sqlite_flush()
            return
        jobs = _merge_jobs(archive.snapshot.jobs if archive.snapshot else [], self.pending)
        try:
            if archive.snapshot is not None:
                atomic_write_json(self.backup_path, archive.snapshot.jobs)
            atomic_write_json(self.path, jobs)
        except OSError:
            if not self.write_failed:
                log.exception("Could not save IEditor jobs; their writes will be retried")
            self.write_failed = True
            return
        self.snapshot = _snapshot(jobs, _file_stat(self.path))
        self.pending.clear()
        self.write_failed = False

    def recover(self) -> None:
        if self.uses_database():
            _, health = self.sqlite_read(lambda db: db.check(), lambda _archive: None)
            if health["status"] not in (MISSING, CORRUPT) or not health["backup_available"]:
                raise HistoryUnavailable(health)
            try:
                self.database.restore_backup()
            except _DATABASE_ERRORS as exc:
                raise HistoryUnavailable(health) from exc
            self.write_failed = False
            self.flush()
            return
        archive = self.archive(refresh=True)
        if archive.status not in (CORRUPT, MISSING) or archive.backup is None:
            raise HistoryUnavailable(self.health(archive))
        jobs = archive.backup.jobs
        if self.snapshot is not None:
            jobs = self.snapshot.jobs + [job for job in jobs if job["prompt_id"] not in self.snapshot.index]
        jobs = _merge_jobs(jobs, self.pending)
        try:
            if archive.status == CORRUPT:
                preserved = self.path.with_name(f"{self.path.name}.corrupt-{uuid.uuid4().hex}")
                shutil.copyfile(self.path, preserved)
            atomic_write_json(self.path, jobs)
        except OSError as exc:
            self.write_failed = True
            raise HistoryUnavailable(self.health(archive)) from exc
        self.snapshot = _snapshot(jobs, _file_stat(self.path))
        self.pending.clear()
        self.read_failed = False
        self.write_failed = False

    def set_deleted(self, prompt_id: str, deleted_at: float | None) -> str:
        if self.uses_database():
            try:
                outcome = self.database.set_deleted(prompt_id, deleted_at)
            except _DATABASE_ERRORS:
                return "unavailable"
            self.database_dirty |= outcome == "ok"
            return outcome
        archive = self.archive(refresh=True)
        if archive.status != OK:
            return "unavailable"
        if archive.snapshot is None or (job := archive.snapshot.index.get(prompt_id)) is None:
            return "not_found"
        if not job.get("result"):
            return "active"
        updated = dict(job)
        if deleted_at is None:
            updated.pop("deleted_at", None)
        elif not history_archive.is_deleted(updated):
            updated["deleted_at"] = deleted_at
        if updated == job:
            return "ok"
        jobs = [updated if item["prompt_id"] == prompt_id else item for item in archive.snapshot.jobs]
        try:
            atomic_write_json(self.backup_path, archive.snapshot.jobs)
            atomic_write_json(self.path, jobs)
        except OSError:
            return "unavailable"
        self.snapshot = _snapshot(jobs, _file_stat(self.path))
        return "ok"


_history: _JobHistory | None = None


def _current_history() -> _JobHistory:
    global _history
    path = DATA_DIR / "jobs.json"
    if _history is None or _history.path != path:
        _history = _JobHistory(path)
    return _history


def check_history_writable() -> None:
    with _lock:
        _current_history().check_writable()


def job_history() -> dict[str, Any]:
    with _lock:
        history = _current_history()
        if history.uses_database():
            jobs, health = history.sqlite_read(history.sqlite_jobs, history.view)
            return {"jobs": jobs, "history": health}
        archive = history.archive()
        return {"jobs": history.view(archive), "history": history.health(archive)}


def job_history_health() -> dict[str, Any]:
    with _lock:
        history = _current_history()
        if history.write_failed and not history.pending:
            try:
                history.check_writable()
            except HistoryUnavailable as exc:
                return exc.history
        if history.uses_database():
            return history.sqlite_read(lambda db: db.check(), lambda _archive: None)[1]
        return history.health(history.archive())


def recover_history() -> None:
    with _lock:
        _current_history().recover()


def retry_pending_jobs() -> None:
    with _lock:
        history = _current_history()
        history.flush()
        if history.uses_database():
            history.sqlite_retry_backup()
        elif history.snapshot and len(history.snapshot.jobs) >= history_archive.SQLITE_THRESHOLD:
            history.promote(history.archive())


def job_history_page(query: history_archive.HistoryQuery) -> dict[str, Any]:
    with _lock:
        history = _current_history()
        if history.uses_database():
            def sqlite_page(db: history_archive.HistoryDatabase) -> dict[str, Any]:
                if history.pending:
                    return history_archive.make_page(history.sqlite_jobs(db), query)
                return db.page(query)
            page, health = history.sqlite_read(
                sqlite_page,
                lambda archive: history_archive.make_page(history.view(archive), query),
            )
        else:
            archive = history.archive()
            page = history_archive.make_page(history.view(archive), query)
            health = history.health(archive)
        return {**page, "history": health}


def job_history_calendar(search: str, zone: tzinfo) -> dict[str, Any]:
    def summarize(jobs: list[Job]) -> dict[str, Any]:
        return history_archive.make_calendar([
            history_archive.job_time(job) for job in jobs
            if not search or search in history_archive.job_prompt(job).casefold()
        ], zone)

    with _lock:
        history = _current_history()
        if history.uses_database():
            def sqlite_calendar(db: history_archive.HistoryDatabase) -> dict[str, Any]:
                if history.pending:
                    return summarize(history.sqlite_jobs(db))
                return db.calendar(search, zone)
            return history.sqlite_read(sqlite_calendar, lambda archive: summarize(history.view(archive)))[0]
        return summarize(history.view(history.archive()))


def active_jobs() -> list[Job]:
    def unresolved(jobs: list[Job]) -> list[Job]:
        return [history_archive.summary_job(job) for job in jobs if not job.get("result")]

    with _lock:
        history = _current_history()
        if history.uses_database():
            def sqlite_active(db: history_archive.HistoryDatabase) -> list[Job]:
                if history.pending:
                    return unresolved(history.sqlite_jobs(db))
                return db.lists(active=True)
            return history.sqlite_read(sqlite_active, lambda archive: unresolved(history.view(archive)))[0]
        return unresolved(history.view(history.archive()))


def storage_history() -> dict[str, Any]:
    """Include tombstones and storage health for the maintenance UI."""
    with _lock:
        history = _current_history()
        if history.uses_database():
            jobs, health = history.sqlite_read(
                lambda db: history.sqlite_jobs(db, include_deleted=True),
                lambda archive: history.view(archive, include_deleted=True),
            )
            return {"jobs": jobs, "history": health}
        archive = history.archive()
        return {"jobs": history.view(archive, include_deleted=True), "history": history.health(archive)}


def set_job_deleted(prompt_id: str, deleted_at: float | None) -> str:
    """Return 'ok', 'active', 'not_found' or 'unavailable'."""
    with _lock:
        return _current_history().set_deleted(prompt_id, deleted_at)


def get_job(prompt_id: str) -> Job | None:
    with _lock:
        return _current_history().get(prompt_id)


def get_jobs(prompt_ids: list[str]) -> dict[str, Job]:
    with _lock:
        return _current_history().get_many(prompt_ids)


def remember_job(job: Job) -> Job:
    with _lock:
        history = _current_history()
        prompt_id = job["prompt_id"]
        existing = history.get(prompt_id)
        if existing and existing.get("result"):
            job = {**job, "result": existing["result"]}
        history.pending[prompt_id] = job
        history.flush()
        return {**job, "persistence_pending": True} if prompt_id in history.pending else job


def save_result(prompt_id: str, result: Job) -> Job:
    return save_results({prompt_id: result})[prompt_id]


def save_results(updates: dict[str, Job]) -> dict[str, Job]:
    with _lock:
        history = _current_history()
        jobs = history.get_many(list(updates))
        results = dict(updates)
        for prompt_id, job in jobs.items():
            result = job.get("result") or updates[prompt_id]
            results[prompt_id] = result
            history.pending[prompt_id] = {**job, "result": result}
            history.pending[prompt_id].pop("persistence_pending", None)
        history.flush()
        return {
            key: {**result, "persistence_pending": True} if key in history.pending else result
            for key, result in results.items()
        }
