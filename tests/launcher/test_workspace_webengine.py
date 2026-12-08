"""Exercise the shared profile, retained tabs and draft save in real Qt WebEngine."""

import os
import subprocess
import sys

PROBE = r'''
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import MagicMock

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid

QCoreApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
app = QApplication(['workspace-test'])

from comfyui_studio.launcher.ui.browser_page import BrowserPage, SharedBrowserProfile
from comfyui_studio.launcher.ui.workspace import Workspace

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        data = b"""<body style='height: 3000px'><input>
            <script>window.openStudioJob = id => window.selectedJob = id;
            window.flushIEditorDraft = () => new Promise(resolve => setTimeout(() => resolve(true), 200));
            </script></body>"""
        self.send_response(200)
        self.send_header('Content-Type', 'text/html')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

def wait(predicate):
    deadline = time.monotonic() + 15
    while not predicate():
        assert time.monotonic() < deadline, 'Workspace probe timed out'
        app.processEvents()
        time.sleep(0.01)

def js(page, script):
    results = []
    page.runJavaScript(script, results.append)
    wait(lambda: bool(results))
    return results[0]

server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
port = server.server_port
profile = SharedBrowserProfile('workspace-test', str(Path(sys.argv[1]) / 'profile'), app)
workspace = Workspace(QWidget(), lambda _mode: BrowserPage(shared_profile=profile))
workspace.resize(1000, 620)
workspace.show()
try:
    imagine = workspace.open('imagine', port, 1)
    wait(lambda: imagine._page_ready)
    js(imagine._page, "document.querySelector('input').value = 'imagine'; window.scrollTo(0, 500);")
    ieditor = workspace.open('ieditor', port, 2)
    ieditor.open_job('expected-job')
    wait(lambda: ieditor._page_ready)
    assert js(ieditor._page, 'window.selectedJob') == 'expected-job'
    js(ieditor._page, "document.querySelector('input').value = 'ieditor';")
    comfy = workspace.open('comfyui', port, 3)
    wait(lambda: comfy._page_ready)
    engines = [page._page for page in (imagine, ieditor, comfy)]

    for _ in range(20):
        for mode, instance_id in [('imagine', 1), ('ieditor', 2), ('comfyui', 3), ('imagine', 1)]:
            workspace.open(mode, port, instance_id)
    assert workspace.stack.count() == 4
    assert len(profile._views) == 3
    assert engines == [page._page for page in (imagine, ieditor, comfy)]
    assert workspace.stack.currentWidget() is imagine
    assert workspace._tabs['imagine'].button.isChecked()
    assert js(imagine._page, "document.querySelector('input').value") == 'imagine'
    assert js(imagine._page, 'window.scrollY') == 500
    assert js(ieditor._page, 'document.hidden')
    assert not js(imagine._page, 'document.hidden')
    assert js(ieditor._page, "document.querySelector('input').value") == 'ieditor'
    assert js(ieditor._page, 'window.selectedJob') == 'expected-job'

    # One handler dispatches by the engine page, regardless of the visible tab.
    request = MagicMock()
    request.page.return_value = ieditor._page
    ieditor._on_download_requested = MagicMock()
    imagine._on_download_requested = MagicMock()
    profile._download(request)
    ieditor._on_download_requested.assert_called_once_with(request)
    imagine._on_download_requested.assert_not_called()

    workspace.refresh('ieditor', port, 22)
    wait(lambda: ieditor._page_ready)
    assert ieditor._page is not engines[1]
    assert [imagine._page, comfy._page] == [engines[0], engines[2]]
    assert workspace.stack.currentWidget() is imagine
    assert js(ieditor._page, 'document.hidden')

    status = QWebEnginePage.RenderProcessTerminationStatus.CrashedTerminationStatus
    comfy.view.renderProcessTerminated.emit(status, 1)
    assert comfy.needs_reload()
    workspace.activate('comfyui')
    wait(lambda: comfy._page_ready)
    assert comfy._page is not engines[2]
    assert imagine._page is engines[0]

    workspace.activate('ieditor')
    released = ieditor._page
    workspace.close_view('ieditor')
    assert workspace.page('ieditor') is ieditor  # The draft Promise is still pending.
    wait(lambda: workspace.page('ieditor') is None)
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert not isValid(released)
    assert not isValid(ieditor)
    assert workspace.stack.count() == 3
    assert len(profile._views) == 2
finally:
    workspace.close_all()
    workspace.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    app.processEvents()
    server.shutdown()
    server.server_close()
'''


def test_real_workspace_retains_tabs_and_releases_closed_views(tmp_path):
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu")
    result = subprocess.run(
        [sys.executable, "-c", PROBE, str(tmp_path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, env=env,
    )
    assert result.returncode == 0, result.stdout + result.stderr
