from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, Signal, Slot


logger = logging.getLogger(__name__)


class WorkerSignals(QObject):
    finished = Signal(object)
    failed = Signal(str)


class Worker(QRunnable):
    def __init__(self, function: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        super().__init__()
        self.function = function
        self.args = args
        self.kwargs = kwargs
        self.signals = WorkerSignals()

    @Slot()
    def run(self) -> None:
        task_name = getattr(self.function, "__name__", repr(self.function))
        logger.info("Background task started: %s", task_name)
        try:
            result = self.function(*self.args, **self.kwargs)
        except Exception as exc:
            logger.exception("Background task failed: %s", task_name)
            self.signals.failed.emit(f"{type(exc).__name__}: {exc}")
        else:
            logger.info("Background task finished: %s", task_name)
            self.signals.finished.emit(result)
