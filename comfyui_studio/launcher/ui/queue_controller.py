"""Connect the workspace queue to application navigation and cancellation."""

import uuid

from ..core.background import BackgroundTask
from ..core.launch_mode import IEDITOR, IMAGINE, IMAGINE_PONY
from ..core.remote_net import call_local_api
from ..core.workloads import active_port
from .queue_panel import QueuePanel


class QueueController:
    def __init__(self, window, navigate):
        self.window = window
        self.navigate = navigate
        self.monitor = window.resource_monitor
        self.panel = QueuePanel(window.settings_page._tr, window)
        self.panel.update_snapshot(self.monitor.queue_snapshot)
        self.panel.open_job.connect(self._open_job)
        self.panel.cancel_job.connect(self._cancel_job)
        self.monitor.queue_updated.connect(self.panel.update_snapshot)
        self._request = BackgroundTask(window)

    def show(self):
        self.panel.show()
        self.panel.raise_()
        self.panel.activateWindow()

    def retranslate(self):
        self.panel.retranslate()

    def _open_job(self, source, prompt_id, port):
        if self.navigate(source, prompt_id, port):
            self.panel.hide()
        else:
            self.panel.set_error("Не удалось открыть инструмент для этого задания.")

    def _cancel_job(self, source, prompt_id, port):
        try:
            prompt_id = str(uuid.UUID(prompt_id))
        except ValueError:
            return
        if source not in {IEDITOR, IMAGINE, IMAGINE_PONY} or self._request.is_busy():
            return
        snapshot = self.monitor.queue_snapshot
        item = next((item for item in snapshot.items if item.prompt_id == prompt_id and item.source == source), None)
        if snapshot.port != port or item is None or not snapshot.can_cancel(item):
            self.panel.set_error("Задание уже вышло из очереди.")
            return
        route = f"/api/generate/{prompt_id}/cancel-{item.state}"

        def cancel():
            app_port = active_port(source)
            if app_port is None:
                return None
            return call_local_api(app_port, "POST", route)

        def complete(result, error):
            self.panel.set_busy(False)
            if error is not None or not result or result.get("state") not in {"cancelled", "interrupting"}:
                self.panel.set_error("Не удалось отменить задание. Проверьте его состояние.")
                return
            if result["state"] == "cancelled":
                self.monitor.note_queue_cancellation(port, prompt_id)

        self.panel.set_busy(True)
        self._request.run(cancel, complete)
