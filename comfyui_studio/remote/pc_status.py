"""Short-lived snapshots from the launcher's resource monitor."""

import time

from pydantic import BaseModel, ConfigDict

SNAPSHOT_LIFETIME = 8


class PcStatus(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    cpu_percent: float | None = None
    ram_percent: float | None = None
    ram_used_gb: float | None = None
    ram_total_gb: float | None = None
    gpu_available: bool | None = None
    gpu_name: str | None = None
    gpu_util: int | None = None
    gpu_temp: int | None = None
    gpu_mem_used_gb: float | None = None
    gpu_mem_total_gb: float | None = None
    queue_running: int | None = None
    queue_pending: int | None = None
    queue_history_available: bool | None = None
    queue_completed_session: int | None = None
    queue_eta_seconds: float | None = None
    queue_step: int | None = None
    queue_total_steps: int | None = None


_latest: tuple[float, PcStatus] | None = None


def publish_pc_status(snapshot: PcStatus) -> None:
    global _latest
    _latest = (time.monotonic(), snapshot)


def current_pc_status() -> PcStatus | None:
    latest = _latest
    if latest is not None and time.monotonic() - latest[0] <= SNAPSHOT_LIFETIME:
        return latest[1]
    return None
