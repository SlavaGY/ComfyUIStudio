"""Live child-process output for the Studio journal on the host."""

import logging
from logging.handlers import RotatingFileHandler

from ..launcher.core.constants import REMOTE_APPS_LOG_PATH

_log = logging.getLogger(__name__)
_log.setLevel(logging.INFO)
_log.propagate = False
_handler = RotatingFileHandler(
    REMOTE_APPS_LOG_PATH, maxBytes=2 * 1024 * 1024, backupCount=2, encoding="utf-8", delay=True,
)
_handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
_log.addHandler(_handler)


def start_logged(process, *args):
    prefix = f"[Remote · {process.label}]"
    process.on_output_line = lambda line: _log.info("%s %s", prefix, line)
    _log.info("%s Запуск", prefix)
    try:
        process.start(*args)
    except (RuntimeError, OSError) as error:
        _log.error("%s %s", prefix, error)
        raise
