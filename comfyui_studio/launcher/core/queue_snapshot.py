"""Lightweight queue details for the desktop workspace."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class QueueItem:
    prompt_id: str
    source: str | None
    state: str
    position: int | None = None
    progress: tuple[int, int] | None = None
    eta_seconds: float | None = None


@dataclass(frozen=True)
class QueueSnapshot:
    port: int | None = None
    last_updated: datetime | None = None
    connected: bool = False
    items: tuple[QueueItem, ...] = ()
    addressed_cancel: bool | None = None

    def can_cancel(self, item: QueueItem) -> bool:
        return self.connected and item.source is not None and (
            item.state == "pending" or (item.state == "running" and self.addressed_cancel is True)
        )
