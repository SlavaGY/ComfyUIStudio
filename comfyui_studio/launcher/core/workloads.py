"""Coordinate Studio-owned workloads across the desktop and Remote processes."""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from pathlib import Path
from threading import RLock

import psutil

from ...errors import ProcessStartError
from .constants import APP_DIR
from .launch_mode import COMFYUI, LM_STUDIO, LM_STUDIO_APP, is_comfy_family, mode_label

_lock = RLock()
WorkloadIdentity = tuple[int, float, int | None]


class WorkloadConflict(ProcessStartError):
    def __init__(self, mode, port, duplicate=False):
        self.mode = mode
        self.port = port
        if duplicate:
            super().__init__(f"{mode_label(mode)} уже запущен или запускается.")
        else:
            super().__init__(f"Сначала остановите {mode_label(mode)}.")


def _group(mode):
    if is_comfy_family(mode):
        return COMFYUI
    return LM_STUDIO if mode == LM_STUDIO_APP else mode


@contextmanager
def _registry():
    root = Path(APP_DIR)
    root.mkdir(parents=True, exist_ok=True)
    state_path = root / "workloads.json"
    with _lock, (root / "workloads.lock").open("a+b") as lock_file:
        lock_file.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock_file, fcntl.LOCK_EX)
        try:
            entries = json.loads(state_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            entries = {}
        live = {}
        for mode, (pid, created, port) in entries.items():
            try:
                process = psutil.Process(pid)
                if process.create_time() == created and process.status() != psutil.STATUS_ZOMBIE:
                    live[mode] = [pid, created, port]
            except psutil.NoSuchProcess:
                pass
            except psutil.AccessDenied:
                live[mode] = [pid, created, port]
        yield live
        if live != entries:
            tmp = state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(live), encoding="utf-8")
            tmp.replace(state_path)


def active_ports():
    return {mode: port for mode, (_, _, port) in active_workloads().items() if port is not None}


def active_workloads() -> dict[str, WorkloadIdentity]:
    with _registry() as live:
        return {mode: (pid, created, port) for mode, (pid, created, port) in live.items()}


def active_port(mode):
    return active_ports().get(mode)


def owned_workloads(
    owner_pid: int | None, previous: dict[str, WorkloadIdentity] | None = None,
) -> dict[str, WorkloadIdentity]:
    """Find registered Remote children, including survivors of an earlier stop attempt."""
    descendants = set()
    if owner_pid is not None:
        try:
            descendants = {child.pid for child in psutil.Process(owner_pid).children(recursive=True)}
        except psutil.NoSuchProcess:
            pass
    previous = previous or {}
    with _registry() as live:
        return {
            mode: (entry[0], entry[1], entry[2]) for mode, entry in live.items()
            if entry[0] in descendants or previous.get(mode) == tuple(entry)
        }


def _check(live, mode):
    for other, (_, _, port) in live.items():
        if other == mode:
            raise WorkloadConflict(other, port, duplicate=True)
        if _group(other) != _group(mode) or _group(mode) != COMFYUI:
            raise WorkloadConflict(other, port)


def start_workload(mode, port, start):
    """Check and spawn under the same lock, including the cold-start window."""
    with _registry() as live:
        _check(live, mode)
        process = start()
        pid = getattr(process, "pid", None)
        if isinstance(pid, int):
            try:
                live[mode] = [pid, psutil.Process(pid).create_time(), port]
            except psutil.NoSuchProcess:
                pass
        return process


def stop_workload(mode, stop, *, expected=None):
    """Stop the registered child using its validated process identity."""
    with _registry() as live:
        entry = live.get(mode)
    if entry is None or (expected is not None and tuple(entry) != expected):
        return True
    try:
        process = psutil.Process(entry[0])
        if process.create_time() != entry[1]:
            return True
    except psutil.NoSuchProcess:
        return True
    except psutil.AccessDenied:
        return False
    if not stop(process, mode_label(mode)):
        return False
    # Process waits must not hold the registry lock used by GUI monitors.
    with _registry() as live:
        if live.get(mode) == entry:
            live.pop(mode)
    return True


def track_native_window(previous_pid, process):
    """Update LM Studio ownership after the desktop executable opens its window."""
    with _registry() as live:
        previous = live.get(LM_STUDIO)
        if previous is not None and previous[0] != previous_pid:
            return
        _check({mode: entry for mode, entry in live.items() if mode != LM_STUDIO}, LM_STUDIO)
        live[LM_STUDIO] = [process.pid, process.create_time(), None]
