"""Inventory and reversible maintenance of files managed by IEditor and Studio."""

from __future__ import annotations

import os
import re
import stat
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from comfyui_studio.ieditor.backend import config_store as editor
from comfyui_studio.ieditor.backend.workflow import UPLOAD_REF
from comfyui_studio.jsonfile import OK, load_json
from comfyui_studio.launcher.core.launch_mode import IEDITOR
from comfyui_studio.launcher.core.workloads import active_port
from comfyui_studio.promptvault import config as vault

_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_THUMBNAIL = re.compile(r"[0-9a-f]{32,64}\.webp\Z")
_HISTORY_NAMES = {
    "jobs.json", "jobs.json.bak", "jobs.sqlite3", "jobs.sqlite3.bak", "jobs.sqlite3.migrated",
    "jobs.sqlite3-journal", "jobs.sqlite3-wal", "jobs.sqlite3-shm",
}


@dataclass(frozen=True)
class StorageRoots:
    history: Path
    sources: Path
    outputs: Path | None
    cache: Path

    def path(self, category: str) -> Path | None:
        return {
            "history": self.history, "sources": self.sources, "outputs": self.outputs, "cache": self.cache,
        }.get(category)


def storage_roots(config: dict[str, Any]) -> StorageRoots:
    options = config.get("ieditor", {})
    options = options if isinstance(options, dict) else {}
    source = options.get("sources_dir")
    outputs = options.get("storage_output_dir")
    portable = config.get("root_path")
    output_root = None
    if outputs:
        output_root = Path(outputs).expanduser().resolve()
    elif portable:
        output_root = Path(portable).expanduser().resolve() / "ComfyUI" / "output"
    return StorageRoots(
        editor.DATA_DIR.resolve(),
        Path(source).expanduser().resolve() if source else (editor.DATA_DIR / "sources").resolve(),
        output_root,
        vault.THUMBNAIL_CACHE_DIR.absolute(),
    )


@dataclass(frozen=True)
class StorageFile:
    category: str
    path: Path
    size: int
    fingerprint: tuple[int, int, int, int]
    blocker: str = ""


@dataclass(frozen=True)
class StorageInventory:
    roots: StorageRoots
    files: tuple[StorageFile, ...]
    jobs: list[dict[str, Any]]
    history_status: str
    unreadable: tuple[Path, ...]

    def size(self, category: str) -> int:
        seen = set()
        total = 0
        for item in self.files:
            if item.category != category:
                continue
            key = identity(item.path, item.fingerprint)
            if key not in seen:
                seen.add(key)
                total += item.size
        return total


def _linked(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & _REPARSE)


def _safe_stat(root: Path, path: Path) -> os.stat_result | None:
    try:
        relative = path.relative_to(root)
        if not relative.parts or any(part in (".", "..") for part in relative.parts):
            return None
        if any(_linked(parent.lstat()) for parent in (*reversed(root.parents), root)):
            return None
        current = root
        for part in relative.parts:
            current /= part
            info = current.lstat()
            if _linked(info):
                return None
        return info if stat.S_ISREG(info.st_mode) else None
    except (OSError, ValueError):
        return None


def _walk(root: Path, unreadable: set[Path]):
    try:
        if not stat.S_ISDIR(root.lstat().st_mode) or _linked(root.lstat()):
            return
        if any(_linked(parent.lstat()) for parent in root.parents):
            return
    except FileNotFoundError:
        return
    except OSError:
        unreadable.add(root)
        return
    pending = [root]
    while pending:
        directory = pending.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    path = Path(entry.path)
                    try:
                        # Windows DirEntry.stat omits inode and device numbers.
                        info = path.lstat()
                    except OSError:
                        unreadable.add(path)
                        continue
                    if _linked(info):
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        pending.append(path)
                    elif stat.S_ISREG(info.st_mode):
                        yield path, info
        except OSError:
            unreadable.add(directory)


def fingerprint(info: os.stat_result) -> tuple[int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size


def identity(path: Path, signature: tuple[int, int, int, int]):
    device, inode = signature[:2]
    return (device, inode) if inode else os.path.normcase(os.fspath(path))


def _candidate_output(root: Path | None, image: dict[str, Any]) -> Path | None:
    name = image.get("filename")
    subfolder = image.get("subfolder") or ""
    if root is None or image.get("type") != "output" or not isinstance(name, str) or not isinstance(subfolder, str):
        return None
    if not name or any(char in name for char in "/\\:") or name in (".", ".."):
        return None
    if ":" in subfolder:
        return None
    folder = PurePosixPath(subfolder.replace("\\", "/"))
    if folder.is_absolute() or ".." in folder.parts:
        return None
    return root.joinpath(*folder.parts, name)


def _archive_references(roots: StorageRoots) -> tuple[dict[str, list[Path]], bool]:
    index = load_json(roots.history / "sources.json")
    if index.status != OK:
        return {}, index.status == "missing"
    return {
        ref: [Path(path)] for ref, path in index.data.items()
        if isinstance(ref, str) and UPLOAD_REF.fullmatch(ref) and isinstance(path, str)
        and Path(path).is_absolute()
    }, True


def _related_files(job: dict[str, Any], roots: StorageRoots, refs: dict[str, list[Path]]):
    images = job.get("input_images", ())
    if isinstance(images, list):
        for ref in images:
            if isinstance(ref, str) and UPLOAD_REF.fullmatch(ref):
                yield from refs.get(ref, [roots.sources / ref.split("/", 1)[1]])
    result = job.get("result")
    if isinstance(result, dict) and isinstance(result.get("images"), list):
        for image in result["images"]:
            if isinstance(image, dict) and (path := _candidate_output(roots.outputs, image)) is not None:
                yield path


def scan_storage(roots: StorageRoots) -> StorageInventory:
    data = editor.storage_history()
    jobs = data["jobs"]
    unreadable: set[Path] = set()
    refs, index_ok = _archive_references(roots)
    if not index_ok:
        unreadable.add(roots.history / "sources.json")
    try:
        draft = editor.load_state()
    except OSError:
        draft = {}
        unreadable.add(roots.history / "state.json")
    owners: dict[object, dict[str, bool]] = defaultdict(dict)
    categories = {
        "history": roots.history,
        "sources": roots.sources,
        "outputs": roots.outputs / "IEditor" if roots.outputs else None,
        "cache": roots.cache,
    }

    def record_owner(path: Path, job: str, active: bool):
        for root in (roots.sources, roots.outputs):
            if root is not None and (info := _safe_stat(root, path)) is not None:
                owners[identity(path, fingerprint(info))][job] = active
                return

    tracked_outputs = set()
    for job in [*jobs, {"prompt_id": "draft", "input_images": draft.get("images", [])}]:
        for path in _related_files(job, roots, refs):
            record_owner(path, job["prompt_id"], not job.get("result"))
            if roots.outputs and path.is_relative_to(roots.outputs):
                tracked_outputs.add(path)

    files = []
    job_status = data["history"]["status"]
    for category, directory in categories.items():
        if directory is None:
            continue
        if category == "history":
            try:
                paths = {
                    path for path in directory.iterdir()
                    if path.name in _HISTORY_NAMES or path.name.startswith(("jobs.json.corrupt-", "jobs.sqlite3.corrupt-"))
                }
            except FileNotFoundError:
                paths = set()
            except OSError:
                unreadable.add(directory)
                paths = set()
            inventory = ((path, _safe_stat(directory, path)) for path in paths)
        else:
            entries = _walk(directory, unreadable)
            if category == "outputs" and roots.outputs is not None:
                other = ((path, _safe_stat(roots.outputs, path)) for path in tracked_outputs
                         if not path.is_relative_to(directory))
                inventory = _join_entries(entries, other)
            else:
                inventory = entries
        for path, info in inventory:
            if info is None:
                continue
            signature = fingerprint(info)
            uses = owners.get(identity(path, signature), {})
            if category == "history":
                blocker = "history"
            elif category == "cache":
                blocker = "" if _THUMBNAIL.fullmatch(path.name) else "unmanaged"
            elif job_status != OK or unreadable and category == "sources":
                blocker = "unavailable"
            elif any(uses.values()):
                blocker = "active"
            elif len(uses) > 1:
                blocker = "shared"
            elif category == "sources" and not UPLOAD_REF.fullmatch(f"ieditor/{path.name}"):
                blocker = "unmanaged"
            elif category == "outputs" and (path not in tracked_outputs or not path.is_relative_to(directory)):
                blocker = "unmanaged"
            else:
                blocker = ""
            files.append(StorageFile(category, path, info.st_size, signature, blocker))
    return StorageInventory(roots, tuple(sorted(files, key=lambda item: str(item.path).casefold())),
                            jobs, job_status, tuple(sorted(unreadable)))


def _join_entries(first, second):
    yield from first
    yield from second


@dataclass(frozen=True)
class StorageFailure:
    item: StorageFile
    reason: str


def move_files_to_trash(
    roots: StorageRoots, selection: list[StorageFile], trash: Callable[[Path], None],
) -> list[StorageFailure]:
    current = {(item.category, item.path): item for item in scan_storage(roots).files}
    failures = []
    for item in selection:
        root = roots.path(item.category)
        observed = current.get((item.category, item.path))
        if observed is None or root is None:
            if item.path.exists():
                failures.append(StorageFailure(item, "changed"))
            continue
        if observed.blocker:
            failures.append(StorageFailure(item, observed.blocker))
            continue
        info = _safe_stat(root, item.path)
        if info is None or fingerprint(info) != item.fingerprint:
            failures.append(StorageFailure(item, "changed"))
            continue
        try:
            trash(item.path)
        except OSError as exc:
            failures.append(StorageFailure(item, str(exc)))
    return failures


def _editor_call(port: int, path: str, *, timeout: float = 3.0, **kwargs):
    import httpx

    with httpx.Client(timeout=timeout, trust_env=False) as client:
        return client.request(url=f"http://127.0.0.1:{port}/api/{path}", **kwargs)


def update_metadata(prompt_id: str, restore: bool) -> str:
    """Serialize with the live IEditor writer when Studio owns the process."""
    port = active_port(IEDITOR)
    if port is None:
        return editor.set_job_deleted(prompt_id, None if restore else time.time())

    import httpx

    try:
        response = _editor_call(
            port, f"local-storage/tombstone/{prompt_id}", method="POST", json={"restore": restore},
        )
        response.raise_for_status()
        return str(response.json()["outcome"])
    except (httpx.HTTPError, ValueError, KeyError):
        return "unavailable"


def recycle_file(path: Path) -> None:
    from PySide6.QtCore import QFile

    file = QFile(os.fspath(path))
    if not file.moveToTrash():
        raise OSError(file.errorString())


def recycle_selection(config: dict[str, Any], selection: list[StorageFile]) -> list[StorageFailure]:
    roots = storage_roots(config)
    if all(item.category == "cache" for item in selection) or (port := active_port(IEDITOR)) is None:
        return move_files_to_trash(roots, selection, recycle_file)

    import httpx

    changed = []
    files = []
    pending = []
    for item in selection:
        root = roots.path(item.category)
        if root is None or not item.path.is_relative_to(root):
            changed.append(StorageFailure(item, "changed"))
            continue
        files.append({
            "category": item.category, "root": str(root), "relative": str(item.path.relative_to(root)),
            "fingerprint": item.fingerprint,
        })
        pending.append(item)
    if not pending:
        return changed
    try:
        response = _editor_call(port, "local-storage/files", timeout=30.0, method="POST", json={"files": files})
        response.raise_for_status()
        failures = response.json()["failures"]
    except (httpx.HTTPError, ValueError, KeyError):
        return changed + [StorageFailure(item, "unavailable") for item in pending]
    return changed + [StorageFailure(item, failures[str(item.path)]) for item in pending if str(item.path) in failures]
