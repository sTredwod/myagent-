from __future__ import annotations

import logging
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication, QDialog

from hardware_doctor.core.first_run import mark_setup_complete, should_show_setup_wizard, start_ollama_server
from hardware_doctor.core.paths import get_app_root
from hardware_doctor.ui.main_window import MainWindow


def _app_root() -> Path:
    return get_app_root()


def ensure_ollama_server(wait_seconds: float = 8.0) -> bool:
    return start_ollama_server(wait_seconds=wait_seconds)


def configure_logging() -> None:
    log_dir = _app_root() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        logging.FileHandler(log_dir / "hardware_doctor.log", encoding="utf-8")
    ]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler(sys.stderr))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        handlers=handlers,
        force=True,
    )


def _handle_uncaught_exception(exc_type, exc_value, exc_traceback) -> None:
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc_value, exc_traceback)
        return
    logging.getLogger("hardware_doctor").critical(
        "Uncaught application exception",
        exc_info=(exc_type, exc_value, exc_traceback),
    )
    sys.__excepthook__(exc_type, exc_value, exc_traceback)


def main() -> int:
    configure_logging()
    sys.excepthook = _handle_uncaught_exception
    logging.getLogger(__name__).info("Starting Hardware Doctor")
    force_setup = "--setup" in sys.argv[1:]
    qt_args = [sys.argv[0], *(arg for arg in sys.argv[1:] if arg != "--setup")]
    app = QApplication(qt_args)
    app.setApplicationName("Hardware Doctor")
    app.setOrganizationName("HardwareDoctor")

    # Existing users keep their current workflow. Fresh profiles receive the
    # five-step onboarding before the main application is created.
    ensure_ollama_server()
    if should_show_setup_wizard(force=force_setup):
        from hardware_doctor.ui.setup_wizard import FirstRunWizard

        wizard = FirstRunWizard()
        if wizard.exec() != QDialog.DialogCode.Accepted:
            return 0
        mark_setup_complete(ai_enabled=wizard.ai_enabled)

    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
