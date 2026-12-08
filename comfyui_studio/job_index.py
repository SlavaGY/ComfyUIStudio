"""Job ownership shared by the image tools, launcher and Remote."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path

from .app_paths import studio_data_dir

log = logging.getLogger(__name__)
_SCHEMA = """
CREATE TABLE IF NOT EXISTS job_sources (
    server_id TEXT NOT NULL,
    prompt_id TEXT NOT NULL,
    source TEXT NOT NULL,
    PRIMARY KEY (server_id, prompt_id)
) WITHOUT ROWID
"""


def server_id(host: str, port: int) -> str:
    host = host.strip().casefold().strip("[]")
    if host in {"localhost", "::1", "127.0.0.1"}:
        host = "127.0.0.1"
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


class JobIndex:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path if path is not None else Path(studio_data_dir()) / "comfy_job_sources.sqlite3"

    def register(self, server: str, prompt_id: str, source: str) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.path, timeout=1.0)) as con, con:
                con.execute(_SCHEMA)
                con.execute(
                    "INSERT OR IGNORE INTO job_sources (server_id, prompt_id, source) VALUES (?, ?, ?)",
                    (server, prompt_id, source),
                )
        except (OSError, sqlite3.Error):
            # ComfyUI already accepted this job. A navigation index failure
            # must leave the accepted ID available to the submitting client.
            log.warning("Could not register the source for ComfyUI job %s", prompt_id, exc_info=True)

    def sources(self, server: str, ids: Iterable[str]) -> dict[str, str]:
        prompt_ids = tuple(dict.fromkeys(ids))
        if not prompt_ids or not self.path.is_file():
            return {}
        found: dict[str, str] = {}
        try:
            uri = self.path.resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=0.25)) as con:
                for start in range(0, len(prompt_ids), 500):
                    batch = prompt_ids[start:start + 500]
                    placeholders = ", ".join("?" for _ in batch)
                    found.update(con.execute(
                        f"SELECT prompt_id, source FROM job_sources "
                        f"WHERE server_id = ? AND prompt_id IN ({placeholders})",
                        (server, *batch),
                    ))
        except (OSError, sqlite3.Error):
            log.warning("Could not read the ComfyUI job source index", exc_info=True)
        return found

    def source(self, server: str, prompt_id: str) -> str | None:
        return self.sources(server, [prompt_id]).get(prompt_id)
