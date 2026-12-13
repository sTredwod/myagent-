from __future__ import annotations

from pathlib import Path
import html
import logging
import os
import platform
import subprocess
import time
from datetime import datetime
from typing import Any

from PySide6.QtCore import Qt, QThreadPool, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut, QTextDocument, QTextDocumentFragment
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFrame, QGridLayout, QHBoxLayout, QHeaderView,
    QLabel, QMainWindow, QMessageBox, QPushButton, QStackedWidget, QStatusBar,
    QAbstractItemView, QComboBox, QFileDialog, QListWidget, QListWidgetItem, QPlainTextEdit,
    QTableWidget, QTableWidgetItem, QTextBrowser, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from hardware_doctor.core.diagnostics import Finding, analyze_snapshot, analyze_hardware_health, assess_hardware_health, overall_status
from hardware_doctor.core.hardware_health import collect_hardware_health_report, collect_temperature_sensors
from hardware_doctor.core.reporting import (
    build_report, build_hardware_health_export, save_json_report,
    save_markdown_report, save_hardware_health_markdown, save_ai_report_analysis,
)
from hardware_doctor.core.system_info import SystemSnapshot, collect_system_snapshot
from hardware_doctor.core.windows_events import WindowsEvent, get_recent_windows_errors
from hardware_doctor.core.history import ChatHistoryStore
from hardware_doctor.core.paths import create_report_directory, get_app_root
from hardware_doctor.core.telemetry import (
    CPU_SENSOR_REFRESH_SECONDS, SUPPORTED_TELEMETRY_INTERVALS, TelemetryStore,
    collect_live_telemetry, format_telemetry_interval, interval_to_milliseconds,
)
from hardware_doctor.core.auto_doctor import (
    analyze_telemetry, build_auto_doctor_report, save_auto_doctor_report,
)
from hardware_doctor.core.session_history import (
    SESSION_METRICS, build_session_trend_samples, compare_auto_doctor_reports,
    discover_auto_doctor_sessions, load_auto_doctor_report,
)
from hardware_doctor.agent.service import AgentReply, AgentService, OllamaStatus
from hardware_doctor.rag.store import RAGStore
from hardware_doctor.ui.styles import APP_STYLE
from hardware_doctor.ui.workers import Worker
from hardware_doctor.ui.telemetry_chart import TelemetryChart


logger = logging.getLogger(__name__)


class MetricCard(QFrame):
    def __init__(self, title: str, initial: str = "—", suffix: str = "") -> None:
        super().__init__()
        self.setObjectName("MetricCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        title_label = QLabel(title)
        title_label.setObjectName("MetricCaption")
        self.value_label = QLabel(initial)
        self.value_label.setObjectName("MetricValue")
        self.detail_label = QLabel(suffix)
        self.detail_label.setObjectName("Muted")
        layout.addWidget(title_label)
        layout.addWidget(self.value_label)
        layout.addWidget(self.detail_label)

    def set_value(self, value: str, detail: str = "") -> None:
        self.value_label.setText(value)
        self.detail_label.setText(detail)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Hardware Doctor")
        self.resize(1180, 760)
        self.setMinimumSize(980, 650)
        self.setStyleSheet(APP_STYLE)
        self.thread_pool = QThreadPool.globalInstance()
        # QThreadPool owns the C++ QRunnable while it runs, but we also keep
        # Python references until a completion/failure signal arrives.
        self._active_workers: dict[int, Worker] = {}
        self.snapshot: SystemSnapshot | None = None
        self.findings: list[Finding] = []
        self.events: list[WindowsEvent] = []
        self.last_report: dict[str, Any] | None = None
        self.last_hardware_health: dict[str, Any] | None = None
        self.last_hardware_findings: list[Finding] = []
        self.rag_store = RAGStore()
        self.history_store = ChatHistoryStore()
        self.telemetry_store = TelemetryStore()
        self.telemetry_timer = QTimer(self)
        self.telemetry_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.telemetry_timer.timeout.connect(self._request_telemetry_sample)
        self.cpu_sensor_timer = QTimer(self)
        self.cpu_sensor_timer.setInterval(interval_to_milliseconds(CPU_SENSOR_REFRESH_SECONDS))
        self.cpu_sensor_timer.timeout.connect(self._request_cpu_sensor_refresh)
        self._telemetry_worker: Worker | None = None
        self._telemetry_sampling = False
        self._telemetry_monitoring = False
        self._cpu_sensor_worker: Worker | None = None
        self._cpu_sensor_sampling = False
        self._cpu_sensor_report: dict[str, Any] = {"available": False, "sensors": []}
        self._last_telemetry_view_refresh = 0.0
        self._last_sample_received_monotonic: float | None = None
        self._actual_telemetry_interval: float | None = None
        self._telemetry_alert_streaks: dict[str, int] = {}
        self._telemetry_active_alerts: set[str] = set()
        self._auto_session_active = False
        self._auto_session_started_at: float | None = None
        self._auto_session_interval: float | None = None
        self._auto_session_samples: list[dict[str, Any]] = []
        self._auto_seen_findings: set[str] = set()
        self._auto_session_owned_monitoring = False
        self._auto_last_analysis_monotonic = 0.0
        self._auto_last_report: dict[str, Any] | None = None
        self._auto_report_worker: Worker | None = None
        self._auto_report_dir: Path | None = None
        self._auto_ai_worker: Worker | None = None
        self._auto_ai_request_id = 0
        self._auto_ai_pending: tuple[dict[str, Any], Path, bool] | None = None
        self._loaded_chat_messages = self.history_store.load(limit=40)
        self.agent_service = AgentService(rag_store=self.rag_store)
        self.chat_history: list[dict[str, str]] = [
            {"role": item["role"], "content": item["content"]}
            for item in self._loaded_chat_messages[-20:]
        ]
        self.ollama_status: OllamaStatus | None = None
        self._ollama_checked = False
        self._busy = False
        self._build_ui()
        self.setStatusBar(QStatusBar())
        self.statusBar().showMessage("Готов к сбору системной информации")
        self.refresh_auto_doctor_history()
        self.refresh_snapshot()

    def _build_ui(self) -> None:
        root = QWidget()
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(220)
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(16, 22, 16, 16)
        side_layout.setSpacing(8)
        brand = QLabel("◈ Hardware\n   Doctor")
        brand.setObjectName("Brand")
        side_layout.addWidget(brand)
        subtitle = QLabel("PC DIAGNOSTICS")
        subtitle.setObjectName("Muted")
        side_layout.addWidget(subtitle)
        side_layout.addSpacing(22)

        self.pages = QStackedWidget()
        self.nav_buttons: list[QPushButton] = []
        for index, (caption, page_factory) in enumerate([
            ("▦  Обзор системы", self._dashboard_page),
            ("⌕  Диагностика", self._diagnostics_page),
            ("◈  Аппаратное здоровье", self._hardware_health_page),
            ("▥  Мониторинг", self._telemetry_page),
            ("✦  Auto Doctor", self._auto_doctor_page),
            ("✧  AI Assistant", self._assistant_page),
            ("▧  База знаний", self._knowledge_page),
            ("▤  Отчёты", self._reports_page),
        ]):
            button = QPushButton(caption)
            button.setObjectName("Nav")
            button.setProperty("active", index == 0)
            button.clicked.connect(lambda checked=False, i=index: self._navigate(i))
            side_layout.addWidget(button)
            self.nav_buttons.append(button)
            self.pages.addWidget(page_factory())

        side_layout.addStretch(1)
        foot = QLabel("Версия 1.3.0\nFirst Run Setup")
        foot.setObjectName("Muted")
        side_layout.addWidget(foot)
        root_layout.addWidget(sidebar)
        root_layout.addWidget(self.pages, 1)
        self.setCentralWidget(root)

    def _page_shell(self, title: str, description: str) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 26, 28, 26)
        layout.setSpacing(16)
        title_label = QLabel(title)
        title_label.setObjectName("PageTitle")
        description_label = QLabel(description)
        description_label.setObjectName("Muted")
        description_label.setWordWrap(True)
        layout.addWidget(title_label)
        layout.addWidget(description_label)
        return page, layout

    def _dashboard_page(self) -> QWidget:
        page, layout = self._page_shell(
            "Обзор системы",
            "Сводка основных показателей компьютера.",
        )
        actions = QHBoxLayout()
        actions.addStretch(1)
        self.refresh_button = QPushButton("↻  Обновить показатели")
        self.refresh_button.setObjectName("Primary")
        self.refresh_button.clicked.connect(self.refresh_snapshot)
        actions.addWidget(self.refresh_button)
        layout.addLayout(actions)

        grid = QGridLayout()
        grid.setSpacing(12)
        self.cpu_card = MetricCard("ПРОЦЕССОР", "—", "Загрузка")
        self.ram_card = MetricCard("ОПЕРАТИВНАЯ ПАМЯТЬ", "—", "Использование")
        self.gpu_card = MetricCard("ВИДЕОКАРТА", "—", "Температура / загрузка")
        self.disk_card = MetricCard("СИСТЕМНЫЙ ДИСК", "—", "Занято")
        for pos, card in enumerate([self.cpu_card, self.ram_card, self.gpu_card, self.disk_card]):
            grid.addWidget(card, pos // 2, pos % 2)
        layout.addLayout(grid)

        panel = QFrame()
        panel.setObjectName("Panel")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(18, 16, 18, 16)
        panel_title = QLabel("Информация об устройстве")
        panel_title.setStyleSheet("font-size: 12pt; font-weight: 600; color: #f8fafc;")
        self.device_info = QLabel("Собираем информацию о компьютере…")
        self.device_info.setObjectName("Muted")
        self.device_info.setWordWrap(True)
        panel_layout.addWidget(panel_title)
        panel_layout.addWidget(self.device_info)
        layout.addWidget(panel)

        health_panel = QFrame()
        health_panel.setObjectName("Panel")
        health_layout = QVBoxLayout(health_panel)
        health_layout.setContentsMargins(18, 16, 18, 16)
        health_title = QLabel("Состояние системы")
        health_title.setStyleSheet("font-size: 12pt; font-weight: 600; color: #f8fafc;")
        self.health_label = QLabel("Запустите проверку, чтобы получить результат.")
        self.health_label.setWordWrap(True)
        health_layout.addWidget(health_title)
        health_layout.addWidget(self.health_label)
        layout.addWidget(health_panel)
        layout.addStretch(1)
        return page

    def _diagnostics_page(self) -> QWidget:
        page, layout = self._page_shell(
            "Диагностика",
            "Правила анализируют текущие показатели и последние ошибки журнала Windows за 7 дней.",
        )
        row = QHBoxLayout()
        row.addStretch(1)
        self.diagnostic_button = QPushButton("Запустить диагностику")
        self.diagnostic_button.setObjectName("Primary")
        self.diagnostic_button.clicked.connect(self.run_diagnostics)
        row.addWidget(self.diagnostic_button)
        layout.addLayout(row)
        self.diagnostics_output = QTextBrowser()
        self.diagnostics_output.setOpenExternalLinks(False)
        self.diagnostics_output.setHtml(
            "<h3>Готов к проверке</h3><p>Нажмите «Запустить диагностику». "
            "Приложение соберёт показатели и прочитает журнал System.</p>"
        )
        layout.addWidget(self.diagnostics_output, 1)
        return page

    def _hardware_health_page(self) -> QWidget:
        page, layout = self._page_shell(
            "Аппаратное здоровье",
            "Датчики температуры, телеметрия NVIDIA, SMART накопителей, история BSOD/WHEA и состояние памяти.",
        )
        actions = QHBoxLayout()
        self.hardware_health_button = QPushButton("Собрать аппаратные данные")
        self.hardware_health_button.setObjectName("Primary")
        self.hardware_health_button.clicked.connect(self.collect_hardware_health)
        actions.addWidget(self.hardware_health_button)
        self.memory_test_button = QPushButton("Средство проверки RAM Windows")
        self.memory_test_button.setToolTip(
            "Откроет штатное средство Windows. Для выполнения теста может потребоваться перезагрузка компьютера."
        )
        self.memory_test_button.clicked.connect(self.open_windows_memory_diagnostic)
        actions.addWidget(self.memory_test_button)
        self.save_hardware_health_button = QPushButton("Сохранить отчёт")
        self.save_hardware_health_button.setEnabled(False)
        self.save_hardware_health_button.clicked.connect(self.save_hardware_health_report)
        actions.addWidget(self.save_hardware_health_button)
        actions.addStretch(1)
        layout.addLayout(actions)

        self.hardware_health_output = QTextBrowser()
        self.hardware_health_output.setOpenExternalLinks(False)
        self.hardware_health_output.setHtml(
            "<h3>Готов к расширенной проверке</h3>"
            "<p>Нажмите «Собрать аппаратные данные». Hardware Doctor запросит доступные датчики, "
            "состояние физических дисков и события Windows.</p>"
        )
        layout.addWidget(self.hardware_health_output, 1)
        return page

    def _telemetry_page(self) -> QWidget:
        page, layout = self._page_shell(
            "Мониторинг в реальном времени",
            "Автоматически записывает показатели CPU, RAM и NVIDIA GPU с интервалом от 0,5 секунды. История хранится локально.",
        )

        controls = QHBoxLayout()
        self.telemetry_start_button = QPushButton("▶  Запустить мониторинг")
        self.telemetry_start_button.setObjectName("Primary")
        self.telemetry_start_button.clicked.connect(self.start_telemetry_monitoring)
        controls.addWidget(self.telemetry_start_button)

        self.telemetry_stop_button = QPushButton("■  Остановить")
        self.telemetry_stop_button.setEnabled(False)
        self.telemetry_stop_button.clicked.connect(self.stop_telemetry_monitoring)
        controls.addWidget(self.telemetry_stop_button)

        controls.addWidget(QLabel("Интервал:"))
        self.telemetry_interval_combo = QComboBox()
        interval_labels = {
            0.5: "0,5 секунды · до 2 Гц",
            1.0: "1 секунда · до 1 Гц",
            2.0: "2 секунды",
            5.0: "5 секунд",
            10.0: "10 секунд",
            30.0: "30 секунд",
            60.0: "1 минута",
        }
        for seconds in SUPPORTED_TELEMETRY_INTERVALS:
            self.telemetry_interval_combo.addItem(interval_labels[seconds], seconds)
        self.telemetry_interval_combo.setCurrentIndex(1)  # 1 second is a sensible default; 0.5 s is opt-in.
        self.telemetry_interval_combo.setToolTip(
            "Частота опроса быстрых показателей CPU/RAM/GPU. При высокой нагрузке фактический интервал "
            "может быть больше выбранного. Датчики температуры CPU обновляются отдельно, примерно раз в 5 секунд."
        )
        self.telemetry_interval_combo.currentIndexChanged.connect(self._telemetry_interval_changed)
        controls.addWidget(self.telemetry_interval_combo)

        controls.addWidget(QLabel("Период графиков:"))
        self.telemetry_range_combo = QComboBox()
        for seconds, label in ((900, "15 минут"), (3600, "1 час"), (21600, "6 часов"), (86400, "24 часа")):
            self.telemetry_range_combo.addItem(label, seconds)
        self.telemetry_range_combo.setCurrentIndex(1)
        self.telemetry_range_combo.currentIndexChanged.connect(self.refresh_telemetry_view)
        controls.addWidget(self.telemetry_range_combo)

        self.telemetry_export_button = QPushButton("Экспорт CSV")
        self.telemetry_export_button.clicked.connect(self.export_telemetry_csv)
        controls.addWidget(self.telemetry_export_button)
        controls.addStretch(1)
        layout.addLayout(controls)

        summary_grid = QGridLayout()
        summary_grid.setSpacing(10)
        self.telemetry_cpu_load_card = MetricCard("ЗАГРУЗКА CPU", "—", "Ожидание данных")
        self.telemetry_cpu_temp_card = MetricCard("ТЕМПЕРАТУРА CPU", "н/д", "Нужен источник датчиков")
        self.telemetry_gpu_temp_card = MetricCard("ТЕМПЕРАТУРА GPU", "н/д", "NVIDIA SMI")
        self.telemetry_ram_card = MetricCard("ОПЕРАТИВНАЯ ПАМЯТЬ", "—", "Использование")
        for index, card in enumerate((
            self.telemetry_cpu_load_card, self.telemetry_cpu_temp_card,
            self.telemetry_gpu_temp_card, self.telemetry_ram_card,
        )):
            summary_grid.addWidget(card, 0, index)
        layout.addLayout(summary_grid)

        self.telemetry_alert_label = QLabel(
            "Сигналы внимания появятся, если повышенная температура или нагрузка сохраняются несколько измерений."
        )
        self.telemetry_alert_label.setObjectName("Muted")
        self.telemetry_alert_label.setWordWrap(True)
        layout.addWidget(self.telemetry_alert_label)

        self.telemetry_status_label = QLabel("Автомониторинг остановлен. Сохранённая история будет показана на графиках.")
        self.telemetry_status_label.setObjectName("Muted")
        layout.addWidget(self.telemetry_status_label)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setObjectName("TelemetryScroll")
        content = QWidget()
        grid = QGridLayout(content)
        grid.setContentsMargins(2, 2, 2, 2)
        grid.setSpacing(12)
        chart_specs = (
            ("Загрузка процессора", "cpu_usage_percent", "%", "#60a5fa", (0.0, 100.0)),
            ("Температура процессора", "cpu_temperature_c", "°C", "#f59e0b", (20.0, 105.0)),
            ("Загрузка видеокарты", "gpu_utilization_percent", "%", "#34d399", (0.0, 100.0)),
            ("Температура видеокарты", "gpu_temperature_c", "°C", "#fb7185", (20.0, 100.0)),
            ("Использование RAM", "ram_usage_percent", "%", "#a78bfa", (0.0, 100.0)),
            ("Использование VRAM", "gpu_memory_percent", "%", "#22d3ee", (0.0, 100.0)),
        )
        self.telemetry_charts: list[TelemetryChart] = []
        for index, (title, field, unit, color, fixed_range) in enumerate(chart_specs):
            panel = QFrame()
            panel.setObjectName("Panel")
            panel_layout = QVBoxLayout(panel)
            panel_layout.setContentsMargins(8, 8, 8, 8)
            chart = TelemetryChart(title, field, unit, color, fixed_range)
            panel_layout.addWidget(chart)
            grid.addWidget(panel, index // 2, index % 2)
            self.telemetry_charts.append(chart)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        self.refresh_telemetry_view()
        return page

    def _auto_doctor_page(self) -> QWidget:
        page, page_layout = self._page_shell(
            "Auto Doctor",
            "Автоматически анализирует телеметрию во время сессии, ищет устойчивые аномалии и формирует отчёт.",
        )
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        controls = QHBoxLayout()
        self.auto_session_start_button = QPushButton("▶  Начать сессию")
        self.auto_session_start_button.setObjectName("Primary")
        self.auto_session_start_button.clicked.connect(self.start_auto_doctor_session)
        controls.addWidget(self.auto_session_start_button)

        self.auto_session_stop_button = QPushButton("■  Завершить сессию")
        self.auto_session_stop_button.setEnabled(False)
        self.auto_session_stop_button.clicked.connect(self.finish_auto_doctor_session)
        controls.addWidget(self.auto_session_stop_button)

        self.auto_analyze_button = QPushButton("Анализировать сейчас")
        self.auto_analyze_button.clicked.connect(self.analyze_auto_doctor_now)
        controls.addWidget(self.auto_analyze_button)

        self.auto_save_button = QPushButton("Сохранить отчёт")
        self.auto_save_button.clicked.connect(self.save_auto_doctor_session_report)
        controls.addWidget(self.auto_save_button)
        controls.addStretch(1)
        layout.addLayout(controls)

        metrics = QGridLayout()
        metrics.setSpacing(10)
        self.auto_cpu_frequency_card = MetricCard("ЧАСТОТА CPU", "н/д", "Источник: psutil")
        self.auto_gpu_clock_card = MetricCard("ЧАСТОТА GPU", "н/д", "NVIDIA SMI")
        self.auto_gpu_fan_card = MetricCard("ВЕНТИЛЯТОР GPU", "н/д", "NVIDIA SMI")
        self.auto_session_samples_card = MetricCard("ИЗМЕРЕНИЯ В ОКНЕ", "0", "Скользящее окно")
        for index, card in enumerate((
            self.auto_cpu_frequency_card, self.auto_gpu_clock_card,
            self.auto_gpu_fan_card, self.auto_session_samples_card,
        )):
            metrics.addWidget(card, 0, index)
        layout.addLayout(metrics)

        self.auto_doctor_status_label = QLabel(
            "Сессия не запущена. Начните сессию, чтобы Auto Doctor наблюдал за показателями."
        )
        self.auto_doctor_status_label.setObjectName("Muted")
        self.auto_doctor_status_label.setWordWrap(True)
        layout.addWidget(self.auto_doctor_status_label)

        self.auto_doctor_findings = QListWidget()
        self.auto_doctor_findings.setMinimumHeight(190)
        self.auto_doctor_findings.setAlternatingRowColors(True)
        self.auto_doctor_findings.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        layout.addWidget(self.auto_doctor_findings, 1)

        self.auto_doctor_output = QTextBrowser()
        self.auto_doctor_output.setOpenExternalLinks(False)
        self.auto_doctor_output.setMaximumHeight(210)
        self.auto_doctor_output.setHtml(
            "<h3>Ожидание анализа</h3>"
            "<p>Auto Doctor будет искать устойчивые температурные отклонения, высокую занятость RAM/VRAM "
            "и возможное ограничение частот при одновременной высокой температуре и нагрузке.</p>"
        )
        layout.addWidget(self.auto_doctor_output)

        ai_header = QLabel("Анализ Qwen3")
        ai_header.setObjectName("SectionTitle")
        layout.addWidget(ai_header)
        self.auto_ai_status_label = QLabel("Qwen3 запустит анализ после нажатия «Анализировать сейчас» или завершения сессии.")
        self.auto_ai_status_label.setObjectName("Muted")
        self.auto_ai_status_label.setWordWrap(True)
        layout.addWidget(self.auto_ai_status_label)
        self.auto_ai_output = QTextBrowser()
        self.auto_ai_output.setOpenExternalLinks(False)
        self.auto_ai_output.setMinimumHeight(190)
        self.auto_ai_output.setMaximumHeight(330)
        self.auto_ai_output.setHtml("<p>Здесь появится интерпретация отчёта локальной моделью Qwen3 8B.</p>")
        layout.addWidget(self.auto_ai_output)

        history_header = QLabel("История диагностических сессий")
        history_header.setObjectName("SectionTitle")
        layout.addWidget(history_header)
        self.auto_history_status_label = QLabel("Сохранённые сессии Auto Doctor")
        self.auto_history_status_label.setObjectName("Muted")
        self.auto_history_status_label.setWordWrap(True)
        layout.addWidget(self.auto_history_status_label)

        self.auto_history_list = QListWidget()
        self.auto_history_list.setMinimumHeight(170)
        self.auto_history_list.setMaximumHeight(240)
        self.auto_history_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.auto_history_list.itemDoubleClicked.connect(lambda _item: self.open_selected_auto_session())
        layout.addWidget(self.auto_history_list)

        history_controls = QHBoxLayout()
        self.auto_history_refresh_button = QPushButton("Обновить список")
        self.auto_history_refresh_button.clicked.connect(self.refresh_auto_doctor_history)
        history_controls.addWidget(self.auto_history_refresh_button)
        self.auto_history_open_button = QPushButton("Открыть отчёт")
        self.auto_history_open_button.clicked.connect(self.open_selected_auto_session)
        history_controls.addWidget(self.auto_history_open_button)
        self.auto_history_compare_button = QPushButton("Сравнить 2 сессии")
        self.auto_history_compare_button.clicked.connect(self.compare_selected_auto_sessions)
        history_controls.addWidget(self.auto_history_compare_button)
        self.auto_history_reanalyze_button = QPushButton("Повторить анализ Qwen")
        self.auto_history_reanalyze_button.clicked.connect(self.reanalyze_selected_auto_session)
        history_controls.addWidget(self.auto_history_reanalyze_button)
        self.auto_history_folder_button = QPushButton("Открыть папку")
        self.auto_history_folder_button.clicked.connect(self.open_selected_auto_session_folder)
        history_controls.addWidget(self.auto_history_folder_button)
        history_controls.addStretch(1)
        layout.addLayout(history_controls)

        trend_controls = QHBoxLayout()
        trend_label = QLabel("Динамика между сессиями:")
        trend_label.setObjectName("Muted")
        trend_controls.addWidget(trend_label)
        self.auto_history_trend_combo = QComboBox()
        for label, field, statistic, unit in SESSION_METRICS:
            self.auto_history_trend_combo.addItem(label, (field, statistic, unit))
        self.auto_history_trend_combo.currentIndexChanged.connect(self.refresh_auto_history_trend)
        trend_controls.addWidget(self.auto_history_trend_combo)
        trend_controls.addStretch(1)
        layout.addLayout(trend_controls)
        self.auto_history_trend_chart = TelemetryChart(
            "Динамика между сессиями", "value", "", "#60a5fa"
        )
        self.auto_history_trend_chart.setMinimumHeight(220)
        layout.addWidget(self.auto_history_trend_chart)

        scroll.setWidget(content)
        page_layout.addWidget(scroll, 1)
        return page

    def _assistant_page(self) -> QWidget:
        page, layout = self._page_shell(
            "AI Assistant",
            "Локальный ReAct-агент на Qwen3. Он может вызывать инструменты диагностики, читать журнал Windows и загружать встроенные диагностические инструкции.",
        )

        status_row = QHBoxLayout()
        self.agent_status_label = QLabel("Ollama ещё не проверен. Нажмите «Проверить подключение».")
        self.agent_status_label.setObjectName("Muted")
        self.agent_status_label.setWordWrap(True)
        status_row.addWidget(self.agent_status_label, 1)
        self.check_ollama_button = QPushButton("Проверить подключение")
        self.check_ollama_button.clicked.connect(self.check_ollama)
        status_row.addWidget(self.check_ollama_button)
        layout.addLayout(status_row)

        model_hint = QLabel("Модель: qwen3:8b · локальный адрес: http://127.0.0.1:11434")
        model_hint.setObjectName("Muted")
        layout.addWidget(model_hint)

        # Messenger-style transcript: every message is an independent bubble.
        self._chat_bubbles: list[tuple[QFrame, QTextBrowser, str]] = []
        self.chat_scroll = QScrollArea()
        self.chat_scroll.setObjectName("ChatScroll")
        self.chat_scroll.setWidgetResizable(True)
        self.chat_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.chat_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chat_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        self.chat_messages_container = QWidget()
        self.chat_messages_container.setObjectName("ChatMessagesContainer")
        self.chat_messages_layout = QVBoxLayout(self.chat_messages_container)
        self.chat_messages_layout.setContentsMargins(12, 12, 12, 12)
        self.chat_messages_layout.setSpacing(12)
        self.chat_messages_layout.addStretch(1)
        self.chat_scroll.setWidget(self.chat_messages_container)
        layout.addWidget(self.chat_scroll, 1)

        markdown_style = (
            "p { margin: 2px 0 8px 0; } h1,h2,h3,h4 { color: #f8fafc; margin: 9px 0 5px 0; } "
            "ul,ol { margin-left: 18px; } li { margin: 2px 0; } "
            "pre { background: #0b1220; border: 1px solid #334155; padding: 9px; "
            "white-space: pre-wrap; } code { background: #0b1220; color: #bfdbfe; } "
            "table { border-collapse: collapse; } th,td { border: 1px solid #475569; padding: 5px 8px; } "
            "blockquote { border-left: 3px solid #6366f1; margin-left: 4px; padding-left: 10px; color: #cbd5e1; }"
        )
        self._chat_markdown_style = markdown_style
        if self._loaded_chat_messages:
            for item in self._loaded_chat_messages:
                self._append_chat_message(
                    item["role"], item["content"], item.get("tools_used", ()),
                    item.get("mode_label", ""), item.get("created_at", "")
                )
        else:
            self._append_chat_message(
                "assistant",
                "Привет! Я Hardware Doctor.\n\n"
                "Могу проверить компьютер, изучить ошибки Windows и помочь разобраться с BSOD, "
                "температурами, нестабильностью и производительностью.\n\n"
                "**Попробуйте:** «Проведи полную диагностику моего ПК»."
            )

        think_row = QHBoxLayout()
        self.think_mode_checkbox = QCheckBox("Think — глубокое рассуждение")
        self.think_mode_checkbox.setToolTip(
            "Включает встроенный reasoning-режим Qwen3. Сложные запросы могут обрабатываться дольше. "
            "Внутренние рассуждения не показываются — отображается только итоговый ответ."
        )
        self.think_mode_checkbox.setChecked(False)
        self.think_mode_checkbox.toggled.connect(self._think_mode_changed)
        think_row.addWidget(self.think_mode_checkbox)
        self.think_mode_hint = QLabel("Быстрый режим: меньше задержка для простых вопросов.")
        self.think_mode_hint.setObjectName("Muted")
        think_row.addWidget(self.think_mode_hint, 1)
        layout.addLayout(think_row)

        composer = QHBoxLayout()
        self.chat_input = QPlainTextEdit()
        self.chat_input.setPlaceholderText("Напишите, что проверить…")
        self.chat_input.setFixedHeight(82)
        self.chat_input.setTabChangesFocus(True)
        self.send_shortcut = QShortcut(QKeySequence("Ctrl+Return"), self.chat_input)
        self.send_shortcut.activated.connect(self.send_chat_message)
        composer.addWidget(self.chat_input, 1)

        actions = QVBoxLayout()
        self.send_chat_button = QPushButton("Отправить")
        self.send_chat_button.setObjectName("Primary")
        self.send_chat_button.clicked.connect(self.send_chat_message)
        self.send_chat_button.setEnabled(False)
        actions.addWidget(self.send_chat_button)
        self.clear_chat_button = QPushButton("Очистить чат")
        self.clear_chat_button.clicked.connect(self.clear_chat)
        actions.addWidget(self.clear_chat_button)
        actions.addStretch(1)
        composer.addLayout(actions)
        layout.addLayout(composer)
        return page

    def check_ollama(self) -> None:
        if self._busy:
            return
        self.check_ollama_button.setEnabled(False)
        self.agent_status_label.setText("Проверяем локальный сервер Ollama…")
        started = self._start_worker(
            self.agent_service.check_status,
            self._ollama_status_ready,
            "Проверяем подключение к Ollama…",
        )
        if not started:
            self.check_ollama_button.setEnabled(True)

    def _ollama_status_ready(self, status: OllamaStatus) -> None:
        self.ollama_status = status
        self._ollama_checked = True
        self.check_ollama_button.setEnabled(True)
        if status.connected and status.model_available:
            self.agent_status_label.setText("● " + status.message)
            self.agent_status_label.setStyleSheet("color: #86efac;")
            self.send_chat_button.setEnabled(True)
        elif status.connected:
            self.agent_status_label.setText("● " + status.message)
            self.agent_status_label.setStyleSheet("color: #fbbf24;")
            self.send_chat_button.setEnabled(False)
        else:
            self.agent_status_label.setText(
                "● Ollama не отвечает. Установите Ollama для Windows, запустите приложение и повторите проверку. "
                "Скачать: ollama.com/download/windows"
            )
            self.agent_status_label.setStyleSheet("color: #fbbf24;")
            self.send_chat_button.setEnabled(False)

    def _chat_bubble_width(self, role: str) -> int:
        viewport_width = self.chat_scroll.viewport().width() if hasattr(self, "chat_scroll") else 0
        if viewport_width < 320:
            viewport_width = max(620, self.width() - 260)
        available = max(340, viewport_width - 32)
        ratio = 0.78 if role == "user" else 0.93
        return max(320, min(940, int(available * ratio)))

    def _resize_chat_bubbles(self) -> None:
        if not hasattr(self, "chat_scroll"):
            return
        for card, body, role in self._chat_bubbles:
            width = self._chat_bubble_width(role)
            card.setFixedWidth(width)
            body_width = max(260, width - 32)
            body.document().setTextWidth(body_width)
            document_height = body.document().documentLayout().documentSize().height()
            body.setFixedHeight(max(28, int(document_height + 8)))

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt event name
        super().resizeEvent(event)
        if hasattr(self, "_chat_bubbles"):
            QTimer.singleShot(0, self._resize_chat_bubbles)

    def _append_chat_message(
        self,
        role: str,
        message: str,
        tools_used: tuple[str, ...] = (),
        mode_label: str = "",
        created_at: str = "",
    ) -> None:
        is_user = role == "user"
        sender_text = "Вы:" if is_user else "HD:"
        bubble_name = "ChatBubbleUser" if is_user else "ChatBubbleAssistant"

        timestamp = created_at
        if timestamp:
            try:
                parsed = datetime.fromisoformat(timestamp)
                if parsed.tzinfo is not None:
                    parsed = parsed.astimezone()
                timestamp = parsed.strftime("%H:%M")
            except (TypeError, ValueError):
                timestamp = ""
        if not timestamp:
            timestamp = datetime.now().astimezone().strftime("%H:%M")

        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(0)

        if is_user:
            row_layout.addStretch(1)

        bubble = QFrame()
        bubble.setObjectName(bubble_name)
        bubble.setFixedWidth(self._chat_bubble_width(role))
        bubble_layout = QVBoxLayout(bubble)
        bubble_layout.setContentsMargins(14, 10, 14, 11)
        bubble_layout.setSpacing(7)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        sender = QLabel(sender_text)
        sender.setObjectName("ChatSenderUser" if is_user else "ChatSenderAssistant")
        stamp = QLabel(timestamp)
        stamp.setObjectName("ChatTimestamp")
        header.addWidget(sender)
        header.addStretch(1)
        header.addWidget(stamp)
        bubble_layout.addLayout(header)

        markdown_features = (
            QTextDocument.MarkdownFeature.MarkdownDialectGitHub
            | QTextDocument.MarkdownFeature.MarkdownNoHTML
        )
        fragment = QTextDocumentFragment.fromMarkdown(message, markdown_features)
        body = QTextBrowser()
        body.setObjectName("ChatBubbleBody")
        body.setFrameShape(QFrame.Shape.NoFrame)
        body.setReadOnly(True)
        body.setOpenExternalLinks(False)
        body.setOpenLinks(False)
        body.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        body.document().setDocumentMargin(0)
        body.document().setDefaultStyleSheet(self._chat_markdown_style)
        body.textCursor().insertFragment(fragment)
        bubble_layout.addWidget(body)

        metadata: list[str] = []
        if tools_used:
            metadata.append("Инструменты: " + ", ".join(tools_used))
        if mode_label:
            metadata.append("Режим: " + mode_label)
        if metadata:
            meta_label = QLabel("  ·  ".join(metadata))
            meta_label.setObjectName("ChatMeta")
            meta_label.setWordWrap(True)
            meta_label.setTextFormat(Qt.TextFormat.PlainText)
            bubble_layout.addWidget(meta_label)

        if is_user:
            row_layout.addWidget(bubble, 0, Qt.AlignmentFlag.AlignRight)
        else:
            row_layout.addWidget(bubble, 0, Qt.AlignmentFlag.AlignLeft)
            row_layout.addStretch(1)

        insert_at = max(0, self.chat_messages_layout.count() - 1)
        self.chat_messages_layout.insertWidget(insert_at, row)
        self._chat_bubbles.append((bubble, body, role))
        self._resize_chat_bubbles()
        QTimer.singleShot(
            0,
            lambda: self.chat_scroll.verticalScrollBar().setValue(
                self.chat_scroll.verticalScrollBar().maximum()
            ),
        )

    def _reset_chat_view(self) -> None:
        while self.chat_messages_layout.count():
            item = self.chat_messages_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._chat_bubbles.clear()
        self.chat_messages_layout.addStretch(1)

    def send_chat_message(self) -> None:
        message = self.chat_input.toPlainText().strip()
        if not message or self._busy:
            return
        if not self.ollama_status or not self.ollama_status.connected or not self.ollama_status.model_available:
            QMessageBox.information(
                self,
                "ИИ не готов",
                "Сначала установите Ollama, загрузите модель qwen3:8b и нажмите «Проверить подключение».",
            )
            return

        self.chat_history.append({"role": "user", "content": message})
        created_at = self.history_store.append("user", message)
        self._append_chat_message("user", message, created_at=created_at)
        self.chat_input.clear()
        self.send_chat_button.setEnabled(False)
        think_mode = self.think_mode_checkbox.isChecked()
        self.think_mode_checkbox.setEnabled(False)
        busy_text = (
            "Hardware Doctor глубоко анализирует запрос (Think)…"
            if think_mode
            else "Hardware Doctor отвечает в быстром режиме…"
        )
        started = self._start_worker(
            self.agent_service.ask,
            self._assistant_reply_ready,
            busy_text,
            list(self.chat_history),
            think_mode=think_mode,
        )
        if not started:
            self.send_chat_button.setEnabled(True)
            self.think_mode_checkbox.setEnabled(True)

    def _assistant_reply_ready(self, reply: AgentReply) -> None:
        self.chat_history.append({"role": "assistant", "content": reply.text})
        # Keep the active conversation bounded so local inference stays responsive.
        self.chat_history = self.chat_history[-20:]
        mode_label = "Think" if reply.think_mode else "Быстрый режим"
        created_at = self.history_store.append("assistant", reply.text, reply.tools_used, mode_label)
        self._append_chat_message("assistant", reply.text, reply.tools_used, mode_label, created_at)
        self.send_chat_button.setEnabled(True)
        self.think_mode_checkbox.setEnabled(True)

    def _think_mode_changed(self, enabled: bool) -> None:
        if enabled:
            self.think_mode_hint.setText(
                "Think включён: больше времени на сложный анализ и планирование инструментов."
            )
        else:
            self.think_mode_hint.setText("Быстрый режим: меньше задержка для простых вопросов.")

    def clear_chat(self) -> None:
        self.chat_history.clear()
        self.history_store.clear()
        self._reset_chat_view()
        self._append_chat_message(
            "assistant",
            "Диалог очищен. Задайте новый вопрос или попросите провести диагностику компьютера."
        )

    def _knowledge_page(self) -> QWidget:
        page, layout = self._page_shell(
            "База знаний",
            "Добавляйте руководства, datasheet и инструкции. Hardware Doctor будет искать в них релевантные фрагменты через локальный RAG.",
        )

        info = QFrame()
        info.setObjectName("Panel")
        info_layout = QVBoxLayout(info)
        info_layout.setContentsMargins(16, 12, 16, 12)
        title = QLabel("Локальная база документов")
        title.setStyleSheet("font-size: 12pt; font-weight: 600; color: #f8fafc;")
        description = QLabel(
            "Поддерживаются PDF, DOCX, TXT, Markdown, LOG, CSV и JSON. "
            "Текст и векторные представления хранятся локально в data/hardware_doctor.sqlite3."
        )
        description.setObjectName("Muted")
        description.setWordWrap(True)
        self.knowledge_status_label = QLabel("Для индексации нужен Ollama и модель nomic-embed-text.")
        self.knowledge_status_label.setObjectName("Muted")
        self.knowledge_status_label.setWordWrap(True)
        info_layout.addWidget(title)
        info_layout.addWidget(description)
        info_layout.addWidget(self.knowledge_status_label)
        layout.addWidget(info)

        actions = QHBoxLayout()
        self.add_documents_button = QPushButton("＋  Добавить документы")
        self.add_documents_button.setObjectName("Primary")
        self.add_documents_button.clicked.connect(self._choose_knowledge_files)
        actions.addWidget(self.add_documents_button)
        self.delete_document_button = QPushButton("Удалить выбранный")
        self.delete_document_button.clicked.connect(self._delete_selected_document)
        actions.addWidget(self.delete_document_button)
        self.refresh_documents_button = QPushButton("Обновить список")
        self.refresh_documents_button.clicked.connect(self.refresh_knowledge_documents)
        actions.addWidget(self.refresh_documents_button)
        actions.addStretch(1)
        layout.addLayout(actions)

        self.knowledge_list = QListWidget()
        self.knowledge_list.setObjectName("DocumentList")
        self.knowledge_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        layout.addWidget(self.knowledge_list, 1)
        self.refresh_knowledge_documents()
        return page

    def _choose_knowledge_files(self) -> None:
        if self._busy:
            return
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Добавить документы в базу знаний",
            str(Path.home()),
            "Документы (*.pdf *.docx *.txt *.md *.log *.csv *.json)",
        )
        if not paths:
            return
        self.add_documents_button.setEnabled(False)
        self.delete_document_button.setEnabled(False)
        self.refresh_documents_button.setEnabled(False)
        self.knowledge_status_label.setText(
            f"Индексируем {len(paths)} файл(ов). Для каждого фрагмента создаются локальные embeddings…"
        )
        started = self._start_worker(
            self.rag_store.ingest_files,
            self._knowledge_ingest_ready,
            "Добавляем документы в локальную базу знаний…",
            paths,
        )
        if not started:
            self._restore_action_buttons()

    def _knowledge_ingest_ready(self, results: list[dict[str, Any]]) -> None:
        successful = [item for item in results if item.get("ok")]
        failed = [item for item in results if not item.get("ok")]
        added_chunks = sum(int(item.get("chunks", 0)) for item in successful)
        added_count = sum(1 for item in successful if not item.get("skipped"))
        skipped_count = sum(1 for item in successful if item.get("skipped"))
        summary = [f"Добавлено документов: {added_count}; фрагментов: {added_chunks}."]
        if skipped_count:
            summary.append(f"Уже были в базе: {skipped_count}.")
        if failed:
            summary.append("Ошибки: " + " | ".join(f"{item['name']}: {item['message']}" for item in failed))
        self.refresh_knowledge_documents()
        self.knowledge_status_label.setText(" ".join(summary))
        self._restore_action_buttons()

    def refresh_knowledge_documents(self) -> None:
        if not hasattr(self, "knowledge_list"):
            return
        self.knowledge_list.clear()
        documents = self.rag_store.list_documents()
        for document in documents:
            item = QListWidgetItem(
                f"{document['source_name']}  ·  {document['chunks']} фрагм.  ·  {document['added_at']}"
            )
            item.setData(Qt.ItemDataRole.UserRole, int(document["id"]))
            item.setToolTip(document["source_path"])
            self.knowledge_list.addItem(item)
        if not documents:
            self.knowledge_status_label.setText(
                "База знаний пока пуста. Добавьте PDF/DOCX/TXT/MD и другие поддерживаемые документы."
            )
        elif not self._busy:
            self.knowledge_status_label.setText(
                f"В базе знаний: {len(documents)} документ(ов), "
                f"{sum(int(item['chunks']) for item in documents)} фрагментов."
            )

    def _delete_selected_document(self) -> None:
        if self._busy:
            return
        item = self.knowledge_list.currentItem()
        if item is None:
            QMessageBox.information(self, "База знаний", "Сначала выберите документ.")
            return
        document_id = int(item.data(Qt.ItemDataRole.UserRole))
        answer = QMessageBox.question(
            self,
            "Удалить документ",
            f"Удалить «{item.text()}» из локальной базы знаний?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.delete_document_button.setEnabled(False)
        self.add_documents_button.setEnabled(False)
        self.refresh_documents_button.setEnabled(False)
        started = self._start_worker(
            self.rag_store.delete_document,
            self._knowledge_delete_ready,
            "Удаляем документ из базы знаний…",
            document_id,
        )
        if not started:
            self._restore_action_buttons()

    def _knowledge_delete_ready(self, deleted: bool) -> None:
        self.knowledge_status_label.setText(
            "Документ удалён." if deleted else "Документ уже отсутствует в базе знаний."
        )
        self.refresh_knowledge_documents()
        self._restore_action_buttons()

    def _reports_page(self) -> QWidget:
        page, layout = self._page_shell(
            "Отчёты",
            "Отчёты разложены по типам и отдельным папкам запусков.",
        )
        row = QHBoxLayout()
        row.addStretch(1)
        self.open_reports_folder_button = QPushButton("Открыть папку отчётов")
        self.open_reports_folder_button.clicked.connect(self.open_reports_folder)
        row.addWidget(self.open_reports_folder_button)
        self.save_report_button = QPushButton("Сохранить отчёт")
        self.save_report_button.setObjectName("Primary")
        self.save_report_button.clicked.connect(self.save_report)
        self.save_report_button.setEnabled(False)
        row.addWidget(self.save_report_button)
        layout.addLayout(row)
        self.reports_output = QTextBrowser()
        self.reports_output.setHtml(
            "<h3>Структура хранения</h3>"
            "<ul>"
            "<li><b>AutoDoctor</b> — сессии телеметрии и анализ Qwen3</li>"
            "<li><b>Diagnostics</b> — базовые проверки Windows и компонентов</li>"
            "<li><b>HardwareHealth</b> — температуры, SMART, RAM, BSOD и WHEA</li>"
            "<li><b>Telemetry</b> — выгрузки CSV</li>"
            "</ul>"
            "<p>Каждый запуск сохраняется в отдельную папку с датой и временем.</p>"
        )
        layout.addWidget(self.reports_output, 1)
        return page

    def open_reports_folder(self) -> None:
        reports_dir = get_app_root() / "reports"
        reports_dir.mkdir(parents=True, exist_ok=True)
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(reports_dir.resolve()))):
            QMessageBox.warning(self, "Папка отчётов", f"Не удалось открыть папку:\n{reports_dir}")

    def start_telemetry_monitoring(self) -> None:
        if self._telemetry_monitoring:
            return
        interval = float(self.telemetry_interval_combo.currentData() or 5.0)
        self._telemetry_monitoring = True
        self._last_sample_received_monotonic = None
        self._actual_telemetry_interval = None
        self.telemetry_start_button.setEnabled(False)
        self.telemetry_stop_button.setEnabled(True)
        self.telemetry_status_label.setText(
            f"Автомониторинг включён · выбранный интервал: {format_telemetry_interval(interval)} · "
            "CPU-датчики обновляются отдельно раз в 5 секунд · хранение: до 7 дней или 250 000 измерений."
        )
        self.telemetry_timer.start(interval_to_milliseconds(interval))
        self.cpu_sensor_timer.start()
        self._request_cpu_sensor_refresh()
        self._request_telemetry_sample()

    def stop_telemetry_monitoring(self) -> None:
        self.telemetry_timer.stop()
        self.cpu_sensor_timer.stop()
        self._telemetry_monitoring = False
        self.telemetry_start_button.setEnabled(True)
        self.telemetry_stop_button.setEnabled(False)
        self.telemetry_status_label.setText("Автомониторинг остановлен. Уже собранные измерения сохранены.")
        if self._auto_session_active:
            self._auto_session_active = False
            self._auto_session_owned_monitoring = False
            self.auto_session_start_button.setEnabled(True)
            self.auto_session_stop_button.setEnabled(False)
            self.auto_doctor_status_label.setText(
                "Мониторинг остановлен вручную. Сессия Auto Doctor завершена; можно сохранить отчёт."
            )

    def _telemetry_interval_changed(self, _index: int) -> None:
        if self._telemetry_monitoring:
            interval = float(self.telemetry_interval_combo.currentData() or 5.0)
            self.telemetry_timer.start(interval_to_milliseconds(interval))
            self.telemetry_status_label.setText(
                f"Автомониторинг включён · новый интервал: {format_telemetry_interval(interval)}. "
                "Фактическая частота зависит от времени ответа драйвера и датчиков."
            )

    def _request_telemetry_sample(self) -> None:
        if self._telemetry_sampling:
            return
        worker = Worker(
            collect_live_telemetry,
            sensor_report=dict(self._cpu_sensor_report),
            include_cpu_sensors=False,
            gpu_timeout=1.0,
        )
        self._telemetry_worker = worker
        self._telemetry_sampling = True
        worker.signals.finished.connect(self._telemetry_sample_ready)
        worker.signals.failed.connect(self._telemetry_sample_failed)
        try:
            self.thread_pool.start(worker)
        except Exception:
            self._telemetry_worker = None
            self._telemetry_sampling = False
            logger.exception("Could not start telemetry sampler")
            self.telemetry_status_label.setText("Не удалось запустить сбор телеметрии. Подробности — в журнале приложения.")

    def _request_cpu_sensor_refresh(self) -> None:
        if not self._telemetry_monitoring or self._cpu_sensor_sampling:
            return
        worker = Worker(collect_temperature_sensors, timeout=2.5)
        self._cpu_sensor_worker = worker
        self._cpu_sensor_sampling = True
        worker.signals.finished.connect(self._cpu_sensor_report_ready)
        worker.signals.failed.connect(self._cpu_sensor_report_failed)
        try:
            self.thread_pool.start(worker)
        except Exception:
            self._cpu_sensor_worker = None
            self._cpu_sensor_sampling = False
            logger.exception("Could not start CPU sensor refresh")

    def _cpu_sensor_report_ready(self, report: dict[str, Any]) -> None:
        self._cpu_sensor_worker = None
        self._cpu_sensor_sampling = False
        if isinstance(report, dict):
            self._cpu_sensor_report = report
            logger.debug("CPU sensor cache refreshed: %s sensors", len(report.get("sensors", [])))

    def _cpu_sensor_report_failed(self, message: str) -> None:
        self._cpu_sensor_worker = None
        self._cpu_sensor_sampling = False
        logger.warning("CPU sensor refresh failed: %s", message)

    def _telemetry_sample_ready(self, sample: dict[str, Any]) -> None:
        self._telemetry_worker = None
        self._telemetry_sampling = False
        received_at = time.monotonic()
        if self._last_sample_received_monotonic is not None:
            elapsed = received_at - self._last_sample_received_monotonic
            if elapsed > 0:
                self._actual_telemetry_interval = elapsed
        self._last_sample_received_monotonic = received_at
        try:
            self.telemetry_store.append(sample)
        except Exception:
            logger.exception("Could not persist telemetry sample")
            self.telemetry_status_label.setText("Не удалось сохранить измерение в локальную базу данных.")
            return
        self._update_telemetry_alerts(sample)
        self._process_auto_doctor_sample(sample)
        # High-rate sampling should not trigger six chart redraws and a large SQLite read twice per second.
        now = time.monotonic()
        if now - self._last_telemetry_view_refresh >= 1.0:
            self.refresh_telemetry_view()

    def _telemetry_sample_failed(self, message: str) -> None:
        self._telemetry_worker = None
        self._telemetry_sampling = False
        logger.error("Telemetry sampling failed: %s", message)
        self.telemetry_status_label.setText(f"Ошибка сбора телеметрии: {message}")

    def _update_telemetry_alerts(self, sample: dict[str, Any]) -> None:
        checks = (
            ("CPU temperature", sample.get("cpu_temperature_c"), 90.0, "Температура CPU держится на уровне 90 °C или выше"),
            ("GPU temperature", sample.get("gpu_temperature_c"), 85.0, "Температура GPU держится на уровне 85 °C или выше"),
            ("RAM pressure", sample.get("ram_usage_percent"), 95.0, "Использование RAM держится на уровне 95% или выше"),
        )
        new_alerts: list[str] = []
        for key, raw_value, threshold, description in checks:
            try:
                value = float(raw_value) if raw_value is not None else None
            except (TypeError, ValueError):
                value = None
            if value is not None and value >= threshold:
                self._telemetry_alert_streaks[key] = self._telemetry_alert_streaks.get(key, 0) + 1
            else:
                self._telemetry_alert_streaks[key] = 0
                self._telemetry_active_alerts.discard(key)
            if self._telemetry_alert_streaks[key] >= 3 and key not in self._telemetry_active_alerts:
                self._telemetry_active_alerts.add(key)
                new_alerts.append(description)
        if self._telemetry_active_alerts:
            active_names = sorted(self._telemetry_active_alerts)
            self.telemetry_alert_label.setText(
                "⚠ Сигналы внимания: " + "; ".join(
                    description for key, _, _, description in checks if key in active_names
                )
            )
            self.telemetry_alert_label.setStyleSheet("color: #fbbf24; font-weight: 600;")
        else:
            self.telemetry_alert_label.setText(
                "Устойчивых превышений заданных порогов нет."
            )
            self.telemetry_alert_label.setStyleSheet("color: #94a3b8;")
        if new_alerts:
            self.statusBar().showMessage("Аппаратный мониторинг: " + "; ".join(new_alerts), 10000)

    def refresh_telemetry_view(self, *_args: Any) -> None:
        if not hasattr(self, "telemetry_charts"):
            return
        self._last_telemetry_view_refresh = time.monotonic()
        seconds = int(self.telemetry_range_combo.currentData() or 3600)
        try:
            samples = self.telemetry_store.load_since(seconds=seconds, limit=50000)
        except Exception:
            logger.exception("Could not load telemetry history")
            self.telemetry_status_label.setText("Не удалось прочитать историю телеметрии из SQLite.")
            return
        for chart in self.telemetry_charts:
            chart.set_samples(samples)
        latest = samples[-1] if samples else None
        if latest:
            cpu_load = latest.get("cpu_usage_percent")
            cpu_temp = latest.get("cpu_temperature_c")
            gpu_temp = latest.get("gpu_temperature_c")
            ram = latest.get("ram_usage_percent")
            self.telemetry_cpu_load_card.set_value(
                f"{cpu_load:.1f}%" if cpu_load is not None else "н/д", "Текущая загрузка"
            )
            self.telemetry_cpu_temp_card.set_value(
                f"{cpu_temp:.1f} °C" if cpu_temp is not None else "н/д",
                "LibreHardwareMonitor / OpenHardwareMonitor" if cpu_temp is not None else "Датчик CPU не предоставлен",
            )
            self.telemetry_gpu_temp_card.set_value(
                f"{gpu_temp:.1f} °C" if gpu_temp is not None else "н/д", "NVIDIA SMI"
            )
            self.telemetry_ram_card.set_value(
                f"{ram:.1f}%" if ram is not None else "н/д", "Использование физической RAM"
            )
            last_time = str(latest.get("collected_at", ""))
            status = f"Измерений за выбранный период: {len(samples)} · последнее: {last_time}"
            if self._telemetry_monitoring:
                selected = float(self.telemetry_interval_combo.currentData() or 5.0)
                status += f" · выбрано: {format_telemetry_interval(selected)}"
                if self._actual_telemetry_interval is not None:
                    status += f" · фактически: {format_telemetry_interval(self._actual_telemetry_interval)}"
                status += " · CPU-датчики: обновление раз в 5 с"
            status += " · хранение: до 7 дней или 250 000 измерений."
            self.telemetry_status_label.setText(status)
        else:
            self.telemetry_status_label.setText(
                "За выбранный период измерений пока нет. Нажмите «Запустить мониторинг», чтобы начать запись."
            )

    def start_auto_doctor_session(self) -> None:
        if self._auto_session_active:
            return
        if self._auto_ai_worker is not None:
            QMessageBox.information(self, "Auto Doctor", "Дождитесь завершения анализа предыдущего отчёта.")
            return
        self._auto_session_started_at = time.time()
        self._auto_session_interval = float(self.telemetry_interval_combo.currentData() or 1.0)
        self._auto_session_samples = []
        self._auto_seen_findings = set()
        self._auto_last_report = None
        self._auto_report_dir = None
        self._auto_last_analysis_monotonic = 0.0
        self._auto_session_active = True
        self._auto_session_owned_monitoring = not self._telemetry_monitoring
        self.auto_session_start_button.setEnabled(False)
        self.auto_session_stop_button.setEnabled(True)
        self.auto_doctor_findings.clear()
        self.auto_doctor_output.setHtml(
            "<h3>Сессия запущена</h3><p>Собираем измерения. Первичный анализ появится после накопления данных.</p>"
        )
        self.auto_ai_status_label.setText("Отчёт будет передан Qwen3 после анализа сессии.")
        self.auto_ai_output.setHtml("<p>Ожидание завершения сессии.</p>")
        if self._auto_session_owned_monitoring:
            self.start_telemetry_monitoring()
        self.auto_doctor_status_label.setText(
            f"Auto Doctor активен · интервал телеметрии: {format_telemetry_interval(self._auto_session_interval)} · "
            "анализ выполняется по мере поступления измерений."
        )
        self.statusBar().showMessage("Auto Doctor: сессия наблюдения запущена", 5000)

    def finish_auto_doctor_session(self) -> None:
        if not self._auto_session_active:
            return
        self._auto_session_active = False
        self.auto_session_start_button.setEnabled(True)
        self.auto_session_stop_button.setEnabled(False)
        if self._auto_session_owned_monitoring and self._telemetry_monitoring:
            self.stop_telemetry_monitoring()
        self._auto_session_owned_monitoring = False
        self.auto_doctor_status_label.setText(
            f"Сессия завершена · собрано измерений: {len(self._auto_session_samples)}. "
            "Можно проанализировать результат или сохранить отчёт."
        )
        self.analyze_auto_doctor_now()
        self.statusBar().showMessage("Auto Doctor: сессия завершена", 5000)

    def _process_auto_doctor_sample(self, sample: dict[str, Any]) -> None:
        if not self._auto_session_active:
            return
        self._auto_session_samples.append(dict(sample))
        # Keep a rolling in-memory window for responsive live analysis; full session remains in SQLite.
        if len(self._auto_session_samples) > 2400:
            del self._auto_session_samples[:-2400]

        self.auto_cpu_frequency_card.set_value(
            f"{sample['cpu_frequency_mhz']:.0f} МГц"
            if sample.get("cpu_frequency_mhz") is not None else "н/д",
            (
                f"{sample['cpu_frequency_percent']:.0f}% от максимума ОС"
                if sample.get("cpu_frequency_percent") is not None else "Источник: psutil"
            ),
        )
        self.auto_gpu_clock_card.set_value(
            f"{sample['gpu_core_clock_mhz']:.0f} МГц"
            if sample.get("gpu_core_clock_mhz") is not None else "н/д",
            str(sample.get("gpu_performance_state") or "NVIDIA SMI"),
        )
        self.auto_gpu_fan_card.set_value(
            f"{sample['gpu_fan_percent']:.0f}%"
            if sample.get("gpu_fan_percent") is not None else "н/д",
            "0% может быть штатным Zero RPM при низкой температуре",
        )
        self.auto_session_samples_card.set_value(
            str(len(self._auto_session_samples)), "В скользящем окне до 2400 измерений"
        )

        now = time.monotonic()
        if now - self._auto_last_analysis_monotonic < 2.0 and len(self._auto_session_samples) < 3:
            return
        if now - self._auto_last_analysis_monotonic < 2.0:
            return
        self._auto_last_analysis_monotonic = now
        analysis = analyze_telemetry(self._auto_session_samples)
        self._render_auto_doctor_analysis(analysis, live=True)
        for finding in analysis.get("findings", []):
            code = str(finding.get("code") or "")
            if code and code not in self._auto_seen_findings:
                self._auto_seen_findings.add(code)
                self.statusBar().showMessage(
                    f"Auto Doctor: {finding.get('title', code)}",
                    12000,
                )

    def _render_auto_doctor_analysis(self, analysis: dict[str, Any], *, live: bool = False) -> None:
        labels = {
            "attention": "Обнаружены признаки, требующие внимания",
            "watch": "Есть признаки для наблюдения",
            "ok": "По доступным данным предупреждений нет",
            "insufficient_data": "Недостаточно данных для анализа",
        }
        status = str(analysis.get("status", "insufficient_data"))
        samples = int(analysis.get("samples", 0))
        duration = float(analysis.get("duration_seconds", 0.0))
        prefix = "Мониторинг" if live else "Анализ"
        self.auto_doctor_status_label.setText(
            f"{prefix}: {labels.get(status, status)} · измерений: {samples} · длительность: {duration:.1f} с"
        )

        findings = list(analysis.get("findings") or [])
        self.auto_doctor_findings.clear()
        if not findings:
            self.auto_doctor_findings.addItem(
                "✓ Устойчивых аномалий не обнаружено."
            )
        else:
            for finding in findings:
                severity = str(finding.get("severity", "info")).upper()
                icon = "⚠" if severity == "WARNING" else "ℹ"
                self.auto_doctor_findings.addItem(
                    f"{icon} [{severity}] {finding.get('title', finding.get('code', 'Признак'))}"
                )

        import json as _json
        import html as _html
        summary = {
            "Статус": labels.get(status, status),
            "Измерений": samples,
            "Длительность, с": round(duration, 1),
            "Метрики (min/max/avg/latest)": analysis.get("metrics", {}),
            "Корреляции": analysis.get("correlations", {}),
            "Недоступные показатели": analysis.get("missing_data", []),
            "Обнаруженные признаки": findings,
        }
        rendered = _html.escape(_json.dumps(summary, ensure_ascii=False, indent=2))
        self.auto_doctor_output.setHtml(
            "<h3>Сводка Auto Doctor</h3><pre style='white-space:pre-wrap; color:#dbeafe;'>"
            + rendered + "</pre>"
        )

    def _get_auto_session_samples(self) -> list[dict[str, Any]]:
        if self._auto_session_started_at is not None:
            seconds = max(1, int(time.time() - self._auto_session_started_at + 2))
            rows = self.telemetry_store.load_since(seconds=seconds, limit=50000)
            return [
                row for row in rows
                if float(row.get("timestamp") or 0) >= self._auto_session_started_at
            ]
        return self.telemetry_store.load_since(seconds=3600, limit=50000)

    def analyze_auto_doctor_now(self) -> None:
        try:
            samples = self._get_auto_session_samples()
            if not samples:
                QMessageBox.information(
                    self, "Auto Doctor", "Пока нет измерений. Запустите мониторинг или начните сессию Auto Doctor."
                )
                return
            analysis = analyze_telemetry(samples)
            self._render_auto_doctor_analysis(analysis, live=self._auto_session_active)
            self._auto_last_report = build_auto_doctor_report(
                samples,
                selected_interval_seconds=self._auto_session_interval,
            )
            report_dir = self._get_auto_report_directory()
            json_path, markdown_path = save_auto_doctor_report(self._auto_last_report, report_dir)
            self.auto_doctor_status_label.setText(
                f"Отчёт сформирован · измерений: {len(samples)} · сохранён в {report_dir}"
            )
            self.refresh_auto_doctor_history()
            self.statusBar().showMessage(f"Auto Doctor: отчёт сохранён · {json_path.name}", 6000)
            self._start_auto_ai_analysis(self._auto_last_report, report_dir)
        except Exception as exc:
            logger.exception("Auto Doctor analysis failed")
            QMessageBox.warning(self, "Auto Doctor", f"Не удалось выполнить анализ: {exc}")

    def save_auto_doctor_session_report(self) -> None:
        try:
            samples = self._get_auto_session_samples()
            if not samples:
                QMessageBox.information(
                    self, "Auto Doctor", "Нет измерений для отчёта. Запустите мониторинг или сессию Auto Doctor."
                )
                return
            report = build_auto_doctor_report(
                samples,
                selected_interval_seconds=self._auto_session_interval,
            )
            self._auto_last_report = report
            directory = self._get_auto_report_directory()
            json_path, markdown_path = save_auto_doctor_report(report, directory)
            self.refresh_auto_doctor_history()
        except Exception as exc:
            logger.exception("Auto Doctor report export failed")
            QMessageBox.warning(self, "Ошибка экспорта", f"Не удалось сохранить отчёт: {exc}")
            return
        QMessageBox.information(
            self, "Отчёт сохранён",
            f"Созданы файлы:\n{json_path}\n{markdown_path}\n\nПапка сессии:\n{directory}",
        )
        if self._auto_ai_worker is None:
            self._start_auto_ai_analysis(report, directory)

    def _get_auto_report_directory(self) -> Path:
        if self._auto_report_dir is None:
            timestamp = self._auto_session_started_at or None
            self._auto_report_dir = create_report_directory("auto_doctor", timestamp)
        return self._auto_report_dir

    def _start_auto_ai_analysis(
        self,
        report: dict[str, Any],
        report_dir: Path,
        *,
        history_reanalysis: bool = False,
    ) -> None:
        if self._auto_ai_worker is not None:
            self._auto_ai_pending = (report, report_dir, history_reanalysis)
            self.auto_ai_status_label.setText(
                "Qwen завершает предыдущий анализ; затем обработает выбранный отчёт."
            )
            return
        self._auto_ai_request_id += 1
        request_id = self._auto_ai_request_id
        self.auto_analyze_button.setEnabled(False)
        self.auto_save_button.setEnabled(False)
        self.auto_history_reanalyze_button.setEnabled(False)
        if history_reanalysis:
            self.auto_ai_status_label.setText("Qwen3 повторно анализирует сохранённую сессию…")
        else:
            self.auto_ai_status_label.setText("Qwen3 8B анализирует отчёт. Это может занять некоторое время.")
        self.auto_ai_output.setHtml("<p>Выполняется анализ отчёта локальной моделью Qwen3 8B…</p>")

        worker = Worker(self.agent_service.analyze_auto_doctor_report, report, think_mode=True)
        self._auto_ai_worker = worker
        worker_id = id(worker)
        self._active_workers[worker_id] = worker
        worker.signals.finished.connect(
            lambda reply, wid=worker_id, rid=request_id, directory=report_dir, old=history_reanalysis:
                self._auto_ai_analysis_ready(wid, rid, directory, reply, old)
        )
        worker.signals.failed.connect(
            lambda message, wid=worker_id, rid=request_id, old=history_reanalysis:
                self._auto_ai_analysis_failed(wid, rid, message, old)
        )
        try:
            self.thread_pool.start(worker)
        except Exception as exc:
            self._active_workers.pop(worker_id, None)
            self._auto_ai_worker = None
            self.auto_analyze_button.setEnabled(True)
            self.auto_save_button.setEnabled(True)
            self.auto_history_reanalyze_button.setEnabled(True)
            logger.exception("Could not start Qwen report analysis")
            self.auto_ai_status_label.setText(f"Не удалось запустить Qwen: {exc}")

    def _auto_ai_analysis_ready(
        self,
        worker_id: int,
        request_id: int,
        report_dir: Path,
        reply: AgentReply,
        history_reanalysis: bool = False,
    ) -> None:
        self._active_workers.pop(worker_id, None)
        if self._auto_ai_worker is not None and id(self._auto_ai_worker) == worker_id:
            self._auto_ai_worker = None
        self.auto_analyze_button.setEnabled(True)
        self.auto_save_button.setEnabled(True)
        self.auto_history_reanalyze_button.setEnabled(True)
        try:
            json_path, markdown_path = save_ai_report_analysis(
                reply.text,
                reply.model,
                report_dir,
            )
        except Exception as exc:
            logger.exception("Could not save Qwen report analysis")
            if request_id == self._auto_ai_request_id:
                self.auto_ai_status_label.setText(f"Qwen завершил анализ, но не удалось сохранить результат: {exc}")
                self.auto_ai_output.setMarkdown(reply.text)
            self._start_pending_auto_ai_analysis()
            return

        if request_id == self._auto_ai_request_id:
            action = "Повторный анализ завершён" if history_reanalysis else "Анализ завершён"
            self.auto_ai_status_label.setText(
                f"{action} · {reply.model} · сохранён в {markdown_path.parent}"
            )
            self.auto_ai_output.setMarkdown(reply.text)
        self.refresh_auto_doctor_history()
        self.statusBar().showMessage(f"Qwen3: анализ сохранён · {json_path.name}", 8000)
        self._start_pending_auto_ai_analysis()

    def _auto_ai_analysis_failed(
        self,
        worker_id: int,
        request_id: int,
        message: str,
        history_reanalysis: bool = False,
    ) -> None:
        self._active_workers.pop(worker_id, None)
        if self._auto_ai_worker is not None and id(self._auto_ai_worker) == worker_id:
            self._auto_ai_worker = None
        self.auto_analyze_button.setEnabled(True)
        self.auto_save_button.setEnabled(True)
        self.auto_history_reanalyze_button.setEnabled(True)
        logger.error("Qwen Auto Doctor analysis failed: %s", message)
        if request_id == self._auto_ai_request_id:
            prefix = "Повторный анализ" if history_reanalysis else "Анализ"
            self.auto_ai_status_label.setText(f"{prefix}: Qwen не смог обработать отчёт: {message}")
            self.auto_ai_output.setHtml("<p>Проверьте, запущен ли Ollama и установлена ли модель qwen3:8b.</p>")
        self.statusBar().showMessage("Qwen3: не удалось выполнить анализ отчёта", 8000)
        self._start_pending_auto_ai_analysis()

    def _start_pending_auto_ai_analysis(self) -> None:
        pending = self._auto_ai_pending
        self._auto_ai_pending = None
        if pending is not None:
            report, report_dir, history_reanalysis = pending
            self._start_auto_ai_analysis(
                report, report_dir, history_reanalysis=history_reanalysis
            )

    def _auto_history_root(self) -> Path:
        return get_app_root() / "reports" / "AutoDoctor"

    def refresh_auto_doctor_history(self) -> None:
        """Refresh the saved-session list and cross-session trend chart."""
        if not hasattr(self, "auto_history_list"):
            return
        sessions = discover_auto_doctor_sessions(self._auto_history_root())
        self._auto_history_sessions = sessions
        self.auto_history_list.clear()
        for session in sessions:
            created = session.get("created_at") or session["directory"].name
            try:
                created_label = datetime.fromisoformat(str(created)).astimezone().strftime("%d.%m.%Y %H:%M:%S")
            except ValueError:
                created_label = str(created)
            duration = float(session.get("duration_seconds") or 0.0)
            minutes, seconds = divmod(int(duration), 60)
            qwen_mark = " · Qwen ✓" if session["qwen_markdown_path"].exists() else ""
            status_labels = {
                "ok": "Норма", "watch": "Наблюдение", "attention": "Внимание",
                "insufficient_data": "Мало данных", "unknown": "Неизвестно",
            }
            status_label = status_labels.get(session.get("status", "unknown"), session.get("status", "unknown"))
            item = QListWidgetItem(
                f"{created_label}  |  {minutes:02d}:{seconds:02d}  |  "
                f"{session.get('sample_count', 0)} изм.  |  {status_label}{qwen_mark}"
            )
            item.setData(Qt.ItemDataRole.UserRole, str(session["report_path"]))
            self.auto_history_list.addItem(item)
        self.auto_history_status_label.setText(
            f"Сохранённых сессий: {len(sessions)} · двойной щелчок открывает отчёт · для сравнения выбери две сессии."
        )
        self.refresh_auto_history_trend()

    def _selected_auto_history_paths(self) -> list[Path]:
        return [
            Path(str(item.data(Qt.ItemDataRole.UserRole)))
            for item in self.auto_history_list.selectedItems()
            if item.data(Qt.ItemDataRole.UserRole)
        ]

    def _load_selected_auto_history(self, expected_count: int) -> list[tuple[Path, dict[str, Any]]]:
        paths = self._selected_auto_history_paths()
        if len(paths) != expected_count:
            noun = "одну сессию" if expected_count == 1 else f"ровно {expected_count} сессии"
            QMessageBox.information(self, "История Auto Doctor", f"Выбери {noun} в списке истории.")
            return []
        loaded: list[tuple[Path, dict[str, Any]]] = []
        try:
            for path in paths:
                loaded.append((path.parent, load_auto_doctor_report(path)))
        except Exception as exc:
            QMessageBox.warning(self, "История Auto Doctor", f"Не удалось открыть отчёт: {exc}")
            return []
        return loaded

    def open_selected_auto_session(self) -> None:
        selected = self._load_selected_auto_history(1)
        if not selected:
            return
        directory, report = selected[0]
        markdown_path = directory / "auto_doctor.md"
        qwen_path = directory / "qwen_analysis.md"
        self._auto_last_report = report
        self._auto_report_dir = directory
        self._render_auto_doctor_analysis(report.get("analysis") or {}, live=False)
        if markdown_path.exists():
            self.auto_doctor_output.setMarkdown(markdown_path.read_text(encoding="utf-8"))
        if qwen_path.exists():
            self.auto_ai_output.setMarkdown(qwen_path.read_text(encoding="utf-8"))
            self.auto_ai_status_label.setText(f"Сохранённый анализ Qwen3 · {directory}")
        else:
            self.auto_ai_output.setHtml("<p>Для этой сессии ещё нет анализа Qwen3. Нажми «Повторить анализ Qwen».</p>")
            self.auto_ai_status_label.setText("Для выбранной сессии анализ Qwen3 ещё не сохранён.")
        self.auto_doctor_status_label.setText(f"Открыта сохранённая сессия · {directory}")
        self.statusBar().showMessage(f"Открыт отчёт Auto Doctor · {directory.name}", 5000)

    def open_selected_auto_session_folder(self) -> None:
        selected = self._load_selected_auto_history(1)
        if not selected:
            return
        directory, _report = selected[0]
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory.resolve()))):
            QMessageBox.warning(self, "Папка сессии", f"Не удалось открыть папку:\n{directory}")

    def compare_selected_auto_sessions(self) -> None:
        selected = self._load_selected_auto_history(2)
        if not selected:
            return
        selected.sort(key=lambda item: (str(item[1].get("report_created_at") or ""), item[0].name))
        older_dir, older_report = selected[0]
        newer_dir, newer_report = selected[1]
        rows = compare_auto_doctor_reports(older_report, newer_report)

        dialog = QDialog(self)
        dialog.setWindowTitle("Сравнение сессий Auto Doctor")
        dialog.resize(920, 620)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(
            f"Старая: {older_dir.name}    →    Новая: {newer_dir.name}"
        ))
        table = QTableWidget(len(rows), 4, dialog)
        table.setHorizontalHeaderLabels(["Показатель", "Старая сессия", "Новая сессия", "Изменение"])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, 4):
            table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        for row_index, row in enumerate(rows):
            table.setItem(row_index, 0, QTableWidgetItem(str(row["label"])))
            for column, key in enumerate(("older", "newer", "delta"), start=1):
                value = row.get(key)
                if value is None:
                    text = "н/д"
                else:
                    text = f"{value:+.1f} {row['unit']}" if key == "delta" else f"{value:.1f} {row['unit']}"
                table.setItem(row_index, column, QTableWidgetItem(text))
        table.resizeRowsToContents()
        layout.addWidget(table, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        buttons.accepted.connect(dialog.accept)
        layout.addWidget(buttons)
        dialog.exec()

    def reanalyze_selected_auto_session(self) -> None:
        selected = self._load_selected_auto_history(1)
        if not selected:
            return
        directory, report = selected[0]
        self._auto_last_report = report
        self._auto_report_dir = directory
        self._start_auto_ai_analysis(report, directory, history_reanalysis=True)

    def refresh_auto_history_trend(self) -> None:
        if not hasattr(self, "auto_history_trend_chart"):
            return
        sessions = getattr(self, "_auto_history_sessions", [])
        selected = self.auto_history_trend_combo.currentData()
        if not selected:
            self.auto_history_trend_chart.set_samples([])
            return
        field, statistic, unit = selected
        points = build_session_trend_samples(sessions, field, statistic)
        label = self.auto_history_trend_combo.currentText()
        self.auto_history_trend_chart.title = f"{label} по сохранённым сессиям"
        self.auto_history_trend_chart.unit = unit
        self.auto_history_trend_chart.set_samples(points)

    def export_telemetry_csv(self) -> None:
        seconds = int(self.telemetry_range_combo.currentData() or 86400)
        report_dir = create_report_directory("telemetry")
        path, _ = QFileDialog.getSaveFileName(
            self, "Экспорт истории телеметрии", str(report_dir / "telemetry_history.csv"),
            "CSV (*.csv)",
        )
        if not path:
            return
        try:
            saved = self.telemetry_store.export_csv(path, seconds=seconds)
        except Exception as exc:
            logger.exception("Telemetry CSV export failed")
            QMessageBox.warning(self, "Экспорт не выполнен", f"Не удалось сохранить CSV: {exc}")
            return
        QMessageBox.information(self, "Экспорт завершён", f"История телеметрии сохранена:\n{saved}")

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt event name
        self.telemetry_timer.stop()
        self.cpu_sensor_timer.stop()
        self._telemetry_monitoring = False
        self._auto_session_active = False
        super().closeEvent(event)

    def _navigate(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
        for i, button in enumerate(self.nav_buttons):
            button.setProperty("active", i == index)
            button.style().unpolish(button)
            button.style().polish(button)
        if index == 3:
            self.refresh_telemetry_view()
        if index == 5 and not self._ollama_checked:
            self.check_ollama()
        if index == 6:
            self.refresh_knowledge_documents()

    def _start_worker(
        self,
        function: Any,
        on_success: Any,
        busy_text: str,
        *args: Any,
        **kwargs: Any,
    ) -> bool:
        if self._busy:
            return False
        self._busy = True
        self.statusBar().showMessage(busy_text)
        worker = Worker(function, *args, **kwargs)
        worker_id = id(worker)
        self._active_workers[worker_id] = worker
        worker.signals.finished.connect(
            lambda result, wid=worker_id, callback=on_success:
                self._worker_finished(wid, result, callback)
        )
        worker.signals.failed.connect(
            lambda message, wid=worker_id: self._worker_failed(wid, message)
        )
        try:
            self.thread_pool.start(worker)
        except Exception:
            self._active_workers.pop(worker_id, None)
            self._busy = False
            logger.exception("Could not start background task")
            raise
        return True

    def _restore_action_buttons(self) -> None:
        self.refresh_button.setEnabled(True)
        self.diagnostic_button.setEnabled(True)
        if hasattr(self, "send_chat_button"):
            ready = bool(
                self.ollama_status
                and self.ollama_status.connected
                and self.ollama_status.model_available
            )
            self.send_chat_button.setEnabled(ready)
        if hasattr(self, "think_mode_checkbox"):
            self.think_mode_checkbox.setEnabled(True)
        if hasattr(self, "check_ollama_button"):
            self.check_ollama_button.setEnabled(True)
        for name in (
            "add_documents_button", "delete_document_button", "refresh_documents_button",
            "hardware_health_button",
        ):
            if hasattr(self, name):
                getattr(self, name).setEnabled(True)

    def _worker_finished(self, worker_id: int, result: Any, callback: Any) -> None:
        self._active_workers.pop(worker_id, None)
        self._busy = False
        try:
            callback(result)
        except Exception as exc:
            logger.exception("UI callback failed after background task")
            self._restore_action_buttons()
            self.statusBar().showMessage("Ошибка обработки результата", 5000)
            QMessageBox.critical(
                self,
                "Ошибка интерфейса",
                f"Не удалось показать результат операции: {type(exc).__name__}: {exc}\n\n"
                "Подробности записаны в logs\\hardware_doctor.log.",
            )
            return
        self.statusBar().showMessage("Готово", 5000)

    def _worker_failed(self, worker_id: int, message: str) -> None:
        self._active_workers.pop(worker_id, None)
        self._busy = False
        self._restore_action_buttons()
        self.statusBar().showMessage("Не удалось выполнить операцию", 5000)
        QMessageBox.warning(
            self,
            "Ошибка",
            f"{message}\n\nПодробности записаны в logs\\hardware_doctor.log.",
        )

    def refresh_snapshot(self) -> None:
        if self._busy:
            return
        self.refresh_button.setEnabled(False)
        started = self._start_worker(collect_system_snapshot, self._snapshot_ready, "Собираем показатели системы…")
        if not started:
            self.refresh_button.setEnabled(True)

    def _snapshot_ready(self, snapshot: SystemSnapshot) -> None:
        self.snapshot = snapshot
        self.refresh_button.setEnabled(True)
        self.cpu_card.set_value(f"{snapshot.cpu_usage_percent:.0f}%", snapshot.cpu_name)
        self.ram_card.set_value(
            f"{snapshot.ram_usage_percent:.0f}%",
            f"{snapshot.ram_used_gb:.1f} / {snapshot.ram_total_gb:.1f} ГБ",
        )
        if snapshot.gpu:
            temp = f"{snapshot.gpu.temperature_c:.0f} °C" if snapshot.gpu.temperature_c is not None else "температура н/д"
            load = f"{snapshot.gpu.utilization_percent:.0f}%" if snapshot.gpu.utilization_percent is not None else "загрузка н/д"
            self.gpu_card.set_value(temp, f"{snapshot.gpu.name} · {load}")
        else:
            self.gpu_card.set_value("Не найдена", "NVIDIA SMI недоступна")
        self.disk_card.set_value(f"{snapshot.disk_usage_percent:.0f}%", f"{snapshot.disk_used_gb:.1f} / {snapshot.disk_total_gb:.1f} ГБ")
        self.device_info.setText(
            f"Компьютер: {snapshot.computer_name}\n"
            f"ОС: {snapshot.operating_system} · {snapshot.os_version}\n"
            f"Процессор: {snapshot.cpu_name}\n"
            f"Ядра: {snapshot.cpu_physical_cores or 'н/д'} физических / {snapshot.cpu_logical_cores} логических\n"
            f"Время с последнего запуска: {snapshot.uptime_hours:.1f} ч\n"
            "Температуры CPU и датчики материнской платы появятся после подключения отдельного источника датчиков."
        )
        if not self.findings:
            self.health_label.setText("Показатели обновлены. Запустите диагностику для анализа.")

    def run_diagnostics(self) -> None:
        if self._busy:
            return
        self.diagnostic_button.setEnabled(False)
        started = self._start_worker(self._collect_diagnostics, self._diagnostics_ready, "Проверяем показатели и журнал Windows…")
        if not started:
            self.diagnostic_button.setEnabled(True)

    @staticmethod
    def _collect_diagnostics() -> tuple[SystemSnapshot, list[WindowsEvent], list[Finding]]:
        snapshot = collect_system_snapshot()
        events = get_recent_windows_errors()
        findings = analyze_snapshot(snapshot, events)
        return snapshot, events, findings

    def _diagnostics_ready(self, result: tuple[SystemSnapshot, list[WindowsEvent], list[Finding]]) -> None:
        snapshot, events, findings = result
        self.snapshot, self.events, self.findings = snapshot, events, findings
        status, _ = overall_status(findings)
        self.health_label.setText(f"{status}. Найдено замечаний: {len(findings)}; событий Windows: {len(events)}.")
        self.diagnostic_button.setEnabled(True)
        if findings:
            chunks = [f"<h2>{status}</h2><p>Найдено признаков: {len(findings)} · Событий Windows: {len(events)}</p>"]
            for index, item in enumerate(findings, start=1):
                color = "#f87171" if item.severity == "critical" else "#fbbf24"
                chunks.append(
                    f"<h3 style='color:{color}'>{index}. {item.title}</h3>"
                    f"<p><b>Наблюдение:</b> {item.evidence}</p>"
                    f"<p><b>Рекомендация:</b> {item.recommendation}</p><hr>"
                )
            self.diagnostics_output.setHtml("".join(chunks))
        else:
            self.diagnostics_output.setHtml(
                f"<h2 style='color:#86efac'>{status}</h2>"
                f"<p>Проверено событий Windows: {len(events)}.</p>"
                "<p>По результатам проверки замечаний не обнаружено.</p>"
            )
        self.last_report = build_report(snapshot, findings, events)
        self.save_report_button.setEnabled(True)
        self.reports_output.setHtml(
            f"<h3>Последняя диагностика готова</h3><p>{status}</p>"
            f"<p>Найдено замечаний: {len(findings)} · Событий Windows: {len(events)}</p>"
            "<p>Нажмите «Сохранить отчёт», чтобы создать файлы JSON и Markdown.</p>"
        )

    def collect_hardware_health(self) -> None:
        if self._busy:
            return
        self.hardware_health_button.setEnabled(False)
        started = self._start_worker(
            collect_hardware_health_report,
            self._hardware_health_ready,
            "Собираем расширенные аппаратные данные…",
        )
        if not started:
            self.hardware_health_button.setEnabled(True)

    def _hardware_health_ready(self, report: dict[str, Any]) -> None:
        self.last_hardware_health = report
        findings = analyze_hardware_health(report)
        self.last_hardware_findings = findings
        self.hardware_health_button.setEnabled(True)
        self.save_hardware_health_button.setEnabled(True)

        esc = html.escape
        chunks = [
            "<h2>Результаты расширенного сбора</h2>",
            f"<p><span style='color:#94a3b8'>Время:</span> {esc(str(report.get('collected_at', 'н/д')))}</p>",
        ]

        sensors = (report.get("temperature_sensors") or {}).get("sensors", [])
        chunks.append("<h3>Температурные датчики CPU / материнской платы</h3>")
        if sensors:
            chunks.append("<table><tr><th>Датчик</th><th>Температура</th></tr>")
            for sensor in sensors:
                chunks.append(
                    f"<tr><td>{esc(str(sensor.get('name', 'Датчик')))}</td>"
                    f"<td>{esc(str(sensor.get('temperature_c', 'н/д')))} °C</td></tr>"
                )
            chunks.append("</table>")
            chunks.append(f"<p>{esc(str((report.get('temperature_sensors') or {}).get('note', '')))}</p>")
        else:
            chunks.append(
                "<p>Датчики не обнаружены. Для получения температур CPU можно запустить "
                "LibreHardwareMonitor и убедиться, что его датчики доступны через WMI. "
                "Без источника показаний программа не подставляет приблизительные значения.</p>"
            )

        gpu = report.get("gpu") or {}
        chunks.append("<h3>Телеметрия NVIDIA</h3>")
        if gpu:
            gpu_fields = (
                ("name", "Видеокарта", ""), ("temperature_c", "Температура GPU", " °C"),
                ("memory_temperature_c", "Температура видеопамяти", " °C"),
                ("utilization_percent", "Загрузка GPU", "%"),
                ("memory_used_mb", "Использовано VRAM", " МБ"),
                ("memory_total_mb", "Всего VRAM", " МБ"),
                ("power_w", "Потребление", " Вт"), ("power_limit_w", "Лимит мощности", " Вт"),
                ("fan_percent", "Вентилятор", "%"), ("core_clock_mhz", "Частота ядра", " МГц"),
                ("memory_clock_mhz", "Частота памяти", " МГц"), ("performance_state", "P-State", ""),
            )
            chunks.append("<table><tr><th>Показатель</th><th>Значение</th></tr>")
            for key, label, suffix in gpu_fields:
                value = gpu.get(key)
                if value is not None:
                    chunks.append(f"<tr><td>{esc(label)}</td><td>{esc(str(value))}{esc(suffix)}</td></tr>")
            chunks.append("</table>")
        else:
            chunks.append("<p>NVIDIA SMI не предоставила данные о видеокарте.</p>")

        storage = report.get("storage") or {}
        chunks.append("<h3>Накопители и SMART</h3>")
        disks = storage.get("disks", [])
        if disks:
            for disk in disks:
                chunks.append(f"<h4>{esc(str(disk.get('name', 'Накопитель')))}</h4>")
                chunks.append("<table><tr><th>Показатель</th><th>Значение</th></tr>")
                values = (
                    ("Модель", disk.get("model")), ("Тип", disk.get("media_type")),
                    ("Интерфейс", disk.get("bus_type")), ("Состояние Windows", disk.get("health_status")),
                    ("Рабочее состояние", disk.get("operational_status")), ("Объём", f"{disk.get('size_gb')} ГБ" if disk.get("size_gb") is not None else None),
                    ("Температура", f"{disk.get('temperature_c')} °C" if disk.get("temperature_c") is not None else None),
                    ("Износ (Wear)", f"{disk.get('wear_percent')}%" if disk.get("wear_percent") is not None else None),
                    ("Часы работы", disk.get("power_on_hours")),
                    ("Неисправленные ошибки чтения", disk.get("read_errors_uncorrected")),
                    ("Неисправленные ошибки записи", disk.get("write_errors_uncorrected")),
                )
                for label, value in values:
                    if value not in (None, ""):
                        chunks.append(f"<tr><td>{esc(label)}</td><td>{esc(str(value))}</td></tr>")
                chunks.append("</table>")
                if not disk.get("reliability_counters_available"):
                    chunks.append("<p>Контроллер не предоставил SMART/reliability counters.</p>")
            chunks.append(f"<p>{esc(str(storage.get('note', '')))}</p>")
        else:
            chunks.append(f"<p>{esc(str(storage.get('note', 'Физические диски не обнаружены.')))}</p>")

        memory = report.get("memory") or {}
        chunks.append("<h3>Оперативная память и файл подкачки</h3>")
        chunks.append("<table><tr><th>Показатель</th><th>Значение</th></tr>")
        for key, label, suffix in (
            ("physical_total_gb", "Физическая память", " ГБ"),
            ("physical_available_gb", "Доступно", " ГБ"),
            ("physical_used_percent", "Использование RAM", "%"),
            ("pagefile_total_gb", "Файл подкачки", " ГБ"),
            ("pagefile_used_gb", "Занято в файле подкачки", " ГБ"),
            ("pagefile_used_percent", "Использование файла подкачки", "%"),
        ):
            if memory.get(key) is not None:
                chunks.append(f"<tr><td>{esc(label)}</td><td>{esc(str(memory[key]))}{esc(suffix)}</td></tr>")
        chunks.append("</table>")
        chunks.append(f"<p>{esc(str(memory.get('note', '')))}</p>")

        crash = report.get("crash_diagnostics") or {}
        chunks.append("<h3>BSOD, WHEA и дампы памяти</h3>")
        bugchecks = crash.get("bugchecks", [])
        whea = crash.get("whea_events", [])
        dumps = crash.get("dump_files", [])
        chunks.append(f"<p>BugCheck за 30 дней: <b>{len(bugchecks)}</b> · WHEA: <b>{len(whea)}</b> · файлов дампов: <b>{len(dumps)}</b></p>")
        for item in bugchecks:
            chunks.append(
                f"<p><b>BSOD:</b> {esc(str(item.get('time_created', '')))} · "
                f"код {esc(str(item.get('bugcheck_code') or 'не извлечён'))}</p>"
            )
        for item in whea[:12]:
            chunks.append(
                f"<p><b>WHEA {esc(str(item.get('event_id')))}:</b> "
                f"{esc(str(item.get('time_created', '')))} · {esc(str(item.get('message', ''))[:350])}</p>"
            )
        if dumps:
            chunks.append("<ul>")
            for item in dumps:
                chunks.append(
                    f"<li>{esc(str(item.get('path', '')))} · {esc(str(item.get('size_mb', 'н/д')))} МБ · "
                    f"{esc(str(item.get('modified_at', '')))}</li>"
                )
            chunks.append("</ul>")
        else:
            chunks.append("<p>Файлы дампов не найдены в стандартных папках Windows либо нет доступа к ним.</p>")
        for item in crash.get("memory_test_results", []):
            chunks.append(
                f"<p><b>Результат Windows Memory Diagnostic:</b> "
                f"{esc(str(item.get('time_created', '')))} · {esc(str(item.get('message', ''))[:500])}</p>"
            )
        chunks.append(f"<p>{esc(str(crash.get('note', '')))}</p>")

        assessment = assess_hardware_health(report, findings)
        status_color = "#f87171" if assessment["severity"] == "critical" else "#86efac" if assessment["severity"] == "good" else "#fbbf24"
        chunks.append(
            f"<h3>Итог: <span style='color:{status_color}'>{esc(assessment['status'])}</span></h3>"
        )
        if assessment["missing_data"]:
            chunks.append(
                "<p>Недоступные источники: "
                + esc(", ".join(assessment["missing_data"]))
                + ".</p>"
            )
        chunks.append("<h3>Автоматические признаки</h3>")
        if findings:
            for index, finding in enumerate(findings, start=1):
                color = "#f87171" if finding.severity == "critical" else "#fbbf24"
                chunks.append(
                    f"<p><b style='color:{color}'>{index}. {esc(finding.title)}</b><br>"
                    f"Наблюдение: {esc(finding.evidence)}<br>"
                    f"Рекомендация: {esc(finding.recommendation)}</p>"
                )
        else:
            chunks.append("<p style='color:#86efac'>Автоматические правила не выявили признаков, требующих внимания.</p>")
        self.hardware_health_output.setHtml("".join(chunks))

    def open_windows_memory_diagnostic(self) -> None:
        if platform.system() != "Windows":
            QMessageBox.information(self, "Проверка RAM", "Средство Windows Memory Diagnostic доступно только в Windows.")
            return
        answer = QMessageBox.warning(
            self,
            "Проверка оперативной памяти",
            "Будет открыто штатное средство Windows Memory Diagnostic. Для выполнения теста Windows может предложить перезагрузить компьютер. Сохраните все открытые документы.",
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Ok:
            return
        try:
            executable = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "mdsched.exe"
            subprocess.Popen([str(executable)], close_fds=True)
            self.statusBar().showMessage("Открыто средство проверки памяти Windows", 5000)
        except OSError as exc:
            QMessageBox.warning(self, "Не удалось открыть", f"Не удалось запустить mdsched.exe: {exc}")

    def save_hardware_health_report(self) -> None:
        if not self.last_hardware_health:
            QMessageBox.information(self, "Нет данных", "Сначала соберите аппаратные данные.")
            return
        report = build_hardware_health_export(self.last_hardware_health, self.last_hardware_findings)
        report_dir = create_report_directory("hardware_health", report.get("report_created_at"))
        json_path = save_json_report(report, report_dir)
        md_path = save_hardware_health_markdown(report, report_dir)
        QMessageBox.information(
            self,
            "Отчёт сохранён",
            f"JSON: {json_path}\nMarkdown: {md_path}\n\nПапка отчёта: {report_dir}",
        )

    def save_report(self) -> None:
        if not self.last_report:
            QMessageBox.information(self, "Нет данных", "Сначала запустите диагностику.")
            return
        report_dir = create_report_directory("diagnostics", self.last_report.get("report_created_at"))
        json_path = save_json_report(self.last_report, report_dir)
        md_path = save_markdown_report(self.last_report, report_dir)
        self.reports_output.setHtml(
            f"<h3 style='color:#86efac'>Отчёты сохранены</h3>"
            f"<p>JSON: {json_path}</p><p>Markdown: {md_path}</p>"
            f"<p>Папка: {report_dir}</p>"
        )
        self.statusBar().showMessage(f"Отчёты сохранены: {report_dir}", 6000)
