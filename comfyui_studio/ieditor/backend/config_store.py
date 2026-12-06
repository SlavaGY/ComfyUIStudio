"""Persistent form and job history, separate from the other Studio apps."""

import logging
import os
import shutil
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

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

DATA_DIR = Path(os.environ.get("IEDITOR_DATA_DIR") or Path(app_paths.studio_data_dir()) / "ieditor")
_lock = threading.Lock()
_state_lock = threading.Lock()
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


Job = dict[str, Any]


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
        self.snapshot: _JobsSnapshot | None = None
        self.pending: dict[str, Job] = {}
        self.read_failed = False
        self.write_failed = False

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
        archive = self.archive(refresh=True)
        if archive.status != OK:
            raise HistoryUnavailable(self.health(archive))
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
        pending = self.pending.get(prompt_id)
        if pending is not None:
            return {**pending, "persistence_pending": True}
        archive = self.archive()
        return archive.snapshot.index.get(prompt_id) if archive.snapshot else None

    def view(self, archive: _Archive) -> list[Job]:
        jobs = archive.snapshot.jobs if archive.snapshot else []
        if not self.pending:
            return jobs
        pending = {key: {**job, "persistence_pending": True} for key, job in self.pending.items()}
        return _merge_jobs(jobs, pending)

    def flush(self) -> None:
        if not self.pending:
            return
        archive = self.archive(refresh=True)
        if archive.status != OK:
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
        return history.health(history.archive())


def recover_history() -> None:
    with _lock:
        _current_history().recover()


def retry_pending_jobs() -> None:
    with _lock:
        _current_history().flush()


def get_job(prompt_id: str) -> Job | None:
    with _lock:
        return _current_history().get(prompt_id)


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
    with _lock:
        history = _current_history()
        job = history.get(prompt_id)
        if job is None:
            return result
        result = job.get("result") or result
        history.pending[prompt_id] = {**job, "result": result}
        history.pending[prompt_id].pop("persistence_pending", None)
        history.flush()
        return {**result, "persistence_pending": True} if prompt_id in history.pending else result
