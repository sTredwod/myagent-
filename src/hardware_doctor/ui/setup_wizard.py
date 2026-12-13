"""First-run setup wizard for Hardware Doctor."""
from __future__ import annotations

import logging
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QProgressBar,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtCore import QUrl

from hardware_doctor.core.first_run import (
    CHAT_MODEL,
    EMBEDDING_MODEL,
    REQUIRED_MODELS,
    model_is_installed,
    probe_ollama,
    pull_required_models,
    verify_ollama_components,
)
from hardware_doctor.core.system_info import collect_system_snapshot
from hardware_doctor.ui.styles import APP_STYLE

logger = logging.getLogger(__name__)


class SetupWorkerSignals(QObject):
    progress = Signal(str, int, str)
    finished = Signal(object)
    failed = Signal(str)


class SetupWorker(QRunnable):
    def __init__(self, function: Callable[..., Any], *, with_progress: bool = False) -> None:
        super().__init__()
        self.function = function
        self.with_progress = with_progress
        self.signals = SetupWorkerSignals()

    @Slot()
    def run(self) -> None:
        try:
            if self.with_progress:
                result = self.function(progress_callback=self.signals.progress.emit)
            else:
                result = self.function()
        except Exception as exc:
            logger.exception("First-run setup task failed")
            self.signals.failed.emit(f"{type(exc).__name__}: {exc}")
        else:
            self.signals.finished.emit(result)


class FirstRunWizard(QDialog):
    """Five-step onboarding. User can skip AI and use hardware diagnostics."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Первоначальная настройка — Hardware Doctor")
        self.setMinimumSize(760, 620)
        self.resize(820, 680)
        self.setModal(True)
        self.setStyleSheet(APP_STYLE)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)

        self.thread_pool = QThreadPool.globalInstance()
        self._workers: dict[int, SetupWorker] = {}
        self._busy = False
        self.ai_enabled = True
        self.ollama_connected = False
        self.models: tuple[str, ...] = ()
        self.models_ready = False
        self.components_verified = False
        self._verify_started = False

        self._build_ui()
        self._show_system_info()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 22)
        root.setSpacing(16)

        top = QHBoxLayout()
        brand = QLabel("◈  Hardware Doctor")
        brand.setStyleSheet("font-size: 15pt; font-weight: 700; color: #f8fafc;")
        self.step_label = QLabel("ШАГ 1 ИЗ 5")
        self.step_label.setObjectName("Muted")
        top.addWidget(brand)
        top.addStretch(1)
        top.addWidget(self.step_label)
        root.addLayout(top)

        self.overall_progress = QProgressBar()
        self.overall_progress.setRange(0, 5)
        self.overall_progress.setValue(1)
        self.overall_progress.setTextVisible(False)
        root.addWidget(self.overall_progress)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_system_page())
        self.stack.addWidget(self._build_ollama_page())
        self.stack.addWidget(self._build_models_page())
        self.stack.addWidget(self._build_verify_page())
        self.stack.addWidget(self._build_ready_page())
        root.addWidget(self.stack, 1)

        footer = QHBoxLayout()
        self.skip_button = QPushButton("Продолжить без ИИ")
        self.skip_button.clicked.connect(self._skip_ai)
        self.back_button = QPushButton("Назад")
        self.back_button.clicked.connect(self._back)
        self.next_button = QPushButton("Далее")
        self.next_button.setObjectName("Primary")
        self.next_button.clicked.connect(self._next)
        footer.addWidget(self.skip_button)
        footer.addStretch(1)
        footer.addWidget(self.back_button)
        footer.addWidget(self.next_button)
        root.addLayout(footer)
        self._update_navigation()

    def _page(self, title: str, description: str) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(14)
        title_label = QLabel(title)
        title_label.setStyleSheet("font-size: 21pt; font-weight: 700; color: #f8fafc;")
        description_label = QLabel(description)
        description_label.setObjectName("Muted")
        description_label.setWordWrap(True)
        layout.addWidget(title_label)
        layout.addWidget(description_label)
        return page, layout

    def _panel(self, title: str) -> tuple[QFrame, QVBoxLayout]:
        frame = QFrame()
        frame.setObjectName("Panel")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        label = QLabel(title)
        label.setStyleSheet("font-size: 11pt; font-weight: 700; color: #f8fafc;")
        layout.addWidget(label)
        return frame, layout

    def _build_system_page(self) -> QWidget:
        page, layout = self._page(
            "Добро пожаловать в Hardware Doctor",
            "Сначала проверим компьютер, затем подготовим локальный ИИ для диагностики и базы знаний.",
        )
        panel, panel_layout = self._panel("Характеристики компьютера")
        self.system_grid = QGridLayout()
        self.system_grid.setHorizontalSpacing(24)
        self.system_grid.setVerticalSpacing(12)
        panel_layout.addLayout(self.system_grid)
        self.system_status = QLabel("Собираем сведения о системе…")
        self.system_status.setObjectName("Muted")
        panel_layout.addWidget(self.system_status)
        layout.addWidget(panel)
        info = QLabel(
            "Для работы AI Assistant используются локальные модели Ollama. "
            "Они загружаются один раз и остаются на этом компьютере."
        )
        info.setObjectName("Muted")
        info.setWordWrap(True)
        layout.addWidget(info)
        layout.addStretch(1)
        return page

    def _build_ollama_page(self) -> QWidget:
        page, layout = self._page(
            "Проверка Ollama",
            "Ollama запускает локальные модели на этом компьютере. Hardware Doctor подключается к ней через локальный интерфейс.",
        )
        panel, panel_layout = self._panel("Состояние локального AI-сервера")
        self.ollama_status_label = QLabel("Проверяем Ollama…")
        self.ollama_status_label.setWordWrap(True)
        panel_layout.addWidget(self.ollama_status_label)
        self.ollama_models_label = QLabel("")
        self.ollama_models_label.setObjectName("Muted")
        self.ollama_models_label.setWordWrap(True)
        panel_layout.addWidget(self.ollama_models_label)
        layout.addWidget(panel)

        actions = QHBoxLayout()
        self.download_ollama_button = QPushButton("Скачать Ollama")
        self.download_ollama_button.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl("https://ollama.com/download/windows"))
        )
        self.recheck_ollama_button = QPushButton("Проверить снова")
        self.recheck_ollama_button.clicked.connect(self._check_ollama)
        actions.addWidget(self.download_ollama_button)
        actions.addWidget(self.recheck_ollama_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        layout.addStretch(1)
        return page

    def _build_models_page(self) -> QWidget:
        page, layout = self._page(
            "Установка моделей",
            "Проверим наличие необходимых моделей. Уже установленные модели повторно скачиваться не будут.",
        )
        self.model_rows: dict[str, tuple[QLabel, QProgressBar]] = {}
        for model, caption in (
            (CHAT_MODEL, "Qwen3 8B — локальный AI-ассистент"),
            (EMBEDDING_MODEL, "Nomic Embeddings — поиск по базе знаний"),
        ):
            panel, panel_layout = self._panel(caption)
            status = QLabel("Ожидание проверки…")
            status.setObjectName("Muted")
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(0)
            panel_layout.addWidget(status)
            panel_layout.addWidget(bar)
            layout.addWidget(panel)
            self.model_rows[model] = (status, bar)

        self.download_models_button = QPushButton("Загрузить недостающие модели")
        self.download_models_button.setObjectName("Primary")
        self.download_models_button.clicked.connect(self._download_models)
        layout.addWidget(self.download_models_button)
        self.models_summary = QLabel("")
        self.models_summary.setObjectName("Muted")
        self.models_summary.setWordWrap(True)
        layout.addWidget(self.models_summary)
        layout.addStretch(1)
        return page

    def _build_verify_page(self) -> QWidget:
        page, layout = self._page(
            "Проверка компонентов",
            "Проверим, что Qwen3 отвечает, Nomic возвращает векторы, а локальная база знаний создаётся.",
        )
        panel, panel_layout = self._panel("Результаты проверки")
        self.verify_status = QLabel("Проверка ещё не запускалась.")
        self.verify_status.setWordWrap(True)
        panel_layout.addWidget(self.verify_status)
        self.verify_progress = QProgressBar()
        self.verify_progress.setRange(0, 0)
        self.verify_progress.hide()
        panel_layout.addWidget(self.verify_progress)
        layout.addWidget(panel)

        self.verify_button = QPushButton("Проверить компоненты")
        self.verify_button.setObjectName("Primary")
        self.verify_button.clicked.connect(self._verify_components)
        layout.addWidget(self.verify_button)
        layout.addStretch(1)
        return page

    def _build_ready_page(self) -> QWidget:
        page, layout = self._page(
            "Всё готово!",
            "Первоначальная настройка завершена. Можно переходить к диагностике компьютера.",
        )
        panel, panel_layout = self._panel("Hardware Doctor готов к работе")
        self.ready_status = QLabel("")
        self.ready_status.setWordWrap(True)
        panel_layout.addWidget(self.ready_status)
        layout.addWidget(panel)
        layout.addStretch(1)
        return page

    def _show_system_info(self) -> None:
        try:
            snapshot = collect_system_snapshot()
            gpu_name = snapshot.gpu.name if snapshot.gpu else "Нет данных через NVIDIA SMI"
            values = [
                ("Windows", f"{snapshot.operating_system} · {snapshot.os_version}"),
                ("Процессор", snapshot.cpu_name),
                ("Ядра / потоки", f"{snapshot.cpu_physical_cores or '—'} / {snapshot.cpu_logical_cores}"),
                ("Видеокарта", gpu_name),
                ("Оперативная память", f"{snapshot.ram_total_gb:.1f} ГБ"),
                ("Системный диск", f"{snapshot.disk_total_gb:.1f} ГБ"),
            ]
            for index, (caption, value) in enumerate(values):
                column = index % 2
                row = index // 2
                cell = QVBoxLayout()
                key = QLabel(caption.upper())
                key.setObjectName("Muted")
                val = QLabel(value)
                val.setWordWrap(True)
                val.setStyleSheet("font-size: 10pt; font-weight: 600; color: #e5e7eb;")
                cell.addWidget(key)
                cell.addWidget(val)
                self.system_grid.addLayout(cell, row, column)
            self.system_status.setText("Проверка системы завершена.")
        except Exception as exc:
            logger.exception("Could not collect first-run system information")
            self.system_status.setText(f"Не удалось получить часть сведений: {exc}")

    def _run_worker(
        self,
        function: Callable[..., Any],
        on_success: Callable[[Any], None],
        *,
        with_progress: bool = False,
        on_progress: Callable[[str, int, str], None] | None = None,
    ) -> None:
        if self._busy:
            return
        self._busy = True
        self._update_navigation()
        worker = SetupWorker(function, with_progress=with_progress)
        worker_id = id(worker)
        self._workers[worker_id] = worker

        def finished(result: Any, wid: int = worker_id) -> None:
            self._workers.pop(wid, None)
            self._busy = False
            on_success(result)
            self._update_navigation()

        def failed(message: str, wid: int = worker_id) -> None:
            self._workers.pop(wid, None)
            self._busy = False
            self._update_navigation()
            self._show_worker_error(message)

        worker.signals.finished.connect(finished)
        worker.signals.failed.connect(failed)
        if on_progress is not None:
            worker.signals.progress.connect(on_progress)
        self.thread_pool.start(worker)

    def _show_worker_error(self, message: str) -> None:
        current = self.stack.currentIndex()
        if current == 1:
            self.ollama_status_label.setText(f"Не удалось подключиться: {message}")
        elif current == 2:
            self.models_summary.setText(f"Ошибка загрузки: {message}")
        elif current == 3:
            self.verify_status.setText(f"Проверка не пройдена: {message}")
            self.verify_progress.hide()
            self.verify_button.setEnabled(True)
        self._update_navigation()

    def _check_ollama(self) -> None:
        if self._busy:
            return
        self.ollama_status_label.setText("Проверяем локальный сервер Ollama…")
        self.ollama_models_label.setText("Если Ollama установлена, попробуем запустить её автоматически.")

        def done(result: dict[str, Any]) -> None:
            self.ollama_connected = bool(result.get("connected"))
            self.models = tuple(result.get("models", ()))
            if self.ollama_connected:
                self.ollama_status_label.setText("Ollama подключена и отвечает.")
                if self.models:
                    self.ollama_models_label.setText("Установленные модели: " + ", ".join(self.models))
                else:
                    self.ollama_models_label.setText("Пока не установлено ни одной модели.")
            elif result.get("installed"):
                self.ollama_status_label.setText(
                    "Ollama найдена, но локальный сервер не ответил. Нажмите «Проверить снова»."
                )
                self.ollama_models_label.setText(str(result.get("executable") or ""))
            else:
                self.ollama_status_label.setText("Ollama не обнаружена на этом компьютере.")
                self.ollama_models_label.setText(
                    "Установите Ollama с официального сайта, затем нажмите «Проверить снова»."
                )
            self._update_navigation()

        self._run_worker(probe_ollama, done)

    def _refresh_model_rows(self) -> None:
        self.models_ready = all(model_is_installed(model, self.models) for model in REQUIRED_MODELS)
        for model, (label, bar) in self.model_rows.items():
            installed = model_is_installed(model, self.models)
            label.setText("Установлена" if installed else "Не установлена")
            bar.setValue(100 if installed else 0)
        if self.models_ready:
            self.models_summary.setText("Все необходимые модели уже установлены.")
            self.download_models_button.setText("Модели уже установлены")
            self.download_models_button.setEnabled(False)
        else:
            missing = [model for model in REQUIRED_MODELS if not model_is_installed(model, self.models)]
            self.models_summary.setText("Будут загружены: " + ", ".join(missing))
            self.download_models_button.setText("Загрузить недостающие модели")
            self.download_models_button.setEnabled(self.ollama_connected)

    def _download_models(self) -> None:
        if not self.ollama_connected:
            self.models_summary.setText("Сначала подключите Ollama на предыдущем шаге.")
            return
        self.download_models_button.setEnabled(False)
        self.models_summary.setText("Загрузка моделей. Не закрывайте Hardware Doctor.")
        for model, (label, bar) in self.model_rows.items():
            if not model_is_installed(model, self.models):
                label.setText("Подготовка загрузки…")
                bar.setValue(0)

        def progress(model: str, percent: int, status: str) -> None:
            if model in self.model_rows:
                label, bar = self.model_rows[model]
                label.setText(f"{status} · {percent}%")
                bar.setValue(percent)

        def done(models: tuple[str, ...]) -> None:
            self.models = tuple(models)
            self._refresh_model_rows()
            self.models_summary.setText("Загрузка завершена. Все необходимые модели установлены.")
            self._update_navigation()

        self._run_worker(
            pull_required_models,
            done,
            with_progress=True,
            on_progress=progress,
        )

    def _verify_components(self) -> None:
        if self.ai_enabled is False:
            self.verify_status.setText("Настройка ИИ пропущена. Аппаратная диагностика доступна.")
            self.components_verified = False
            self._update_navigation()
            return
        if not self.models_ready:
            self.verify_status.setText("Сначала установите обе модели или пропустите настройку ИИ.")
            return
        self.verify_button.setEnabled(False)
        self.verify_progress.show()
        self.verify_status.setText("Проверяем Qwen3, Nomic Embeddings и базу знаний…")

        def done(result: dict[str, Any]) -> None:
            self.components_verified = True
            self.verify_progress.hide()
            self.verify_status.setText(
                "Qwen3: ответ получен.\n"
                "Nomic Embeddings: вектор получен.\n"
                "База знаний: SQLite готова."
            )
            self.ready_status.setText(
                "Локальный ИИ и база знаний настроены. Hardware Doctor готов к работе."
            )
            self.verify_button.setEnabled(True)
            self._update_navigation()

        self._run_worker(verify_ollama_components, done)

    def _skip_ai(self) -> None:
        if self._busy:
            return
        self.ai_enabled = False
        self.components_verified = False
        self.ready_status.setText(
            "Настройка ИИ пропущена. Аппаратная диагностика будет доступна сразу. "
            "Ollama и модели можно установить позже."
        )
        self._go_to(4)

    def _go_to(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        self.step_label.setText(f"ШАГ {index + 1} ИЗ 5")
        self.overall_progress.setValue(index + 1)
        if index == 1 and not self.ollama_connected and not self._busy:
            self._check_ollama()
        elif index == 2 and self.ollama_connected:
            self._refresh_model_rows()
        elif index == 3:
            if self.ai_enabled and self.models_ready and not self.components_verified and not self._verify_started:
                self._verify_started = True
                self._verify_components()
            elif not self.ai_enabled:
                self.verify_status.setText("Настройка ИИ пропущена. Аппаратная диагностика доступна.")
        elif index == 4:
            if self.ai_enabled and self.components_verified:
                self.ready_status.setText(
                    "Qwen3 8B, Nomic Embeddings и локальная база знаний проверены. "
                    "Hardware Doctor полностью готов к работе."
                )
        self._update_navigation()

    def _update_navigation(self) -> None:
        index = self.stack.currentIndex() if hasattr(self, "stack") else 0
        self.back_button.setEnabled(index > 0 and not self._busy)
        self.skip_button.setVisible(index in (1, 2, 3) and self.ai_enabled)
        self.skip_button.setEnabled(not self._busy)
        if index == 0:
            enabled = not self._busy
            next_text = "Далее"
        elif index == 1:
            enabled = self.ollama_connected and not self._busy
            next_text = "Далее"
        elif index == 2:
            enabled = self.models_ready and not self._busy
            next_text = "Далее"
        elif index == 3:
            enabled = (self.components_verified or not self.ai_enabled) and not self._busy
            next_text = "Далее"
        else:
            enabled = not self._busy
            next_text = "Запустить Hardware Doctor"
        self.next_button.setEnabled(enabled)
        self.next_button.setText(next_text)
        if hasattr(self, "download_models_button") and index == 2 and not self._busy:
            self.download_models_button.setEnabled(self.ollama_connected and not self.models_ready)

    def _next(self) -> None:
        index = self.stack.currentIndex()
        if index < 4:
            self._go_to(index + 1)
            return
        self.accept()

    def _back(self) -> None:
        if self._busy:
            return
        index = self.stack.currentIndex()
        if index > 0:
            self._go_to(index - 1)

    def closeEvent(self, event: Any) -> None:
        if self._busy:
            self.ollama_status_label.setText(
                "Сейчас выполняется настройка. Дождитесь завершения текущего шага."
            ) if self.stack.currentIndex() == 1 else None
            event.ignore()
            return
        event.accept()
