APP_STYLE = """
QMainWindow, QWidget { background: #0b1220; color: #e5e7eb; font-family: 'Segoe UI'; font-size: 10pt; }
QFrame#Sidebar { background: #101a2b; border-right: 1px solid #263449; }
QLabel#Brand { color: #f8fafc; font-size: 17pt; font-weight: 700; }
QLabel#Muted { color: #94a3b8; }
QLabel#PageTitle { color: #f8fafc; font-size: 21pt; font-weight: 700; }
QFrame#MetricCard, QFrame#Panel { background: #121e30; border: 1px solid #263449; border-radius: 12px; }
QLabel#MetricValue { color: #f8fafc; font-size: 23pt; font-weight: 700; }
QLabel#MetricCaption { color: #94a3b8; font-size: 9pt; }
QPushButton { background: #263a59; color: #eff6ff; border: 1px solid #365071; border-radius: 8px; padding: 9px 14px; }
QPushButton:hover { background: #314b70; }
QPushButton:disabled { color: #64748b; background: #182538; }
QComboBox { background: #0d1727; color: #dbeafe; border: 1px solid #365071; border-radius: 7px; padding: 7px 10px; min-width: 90px; }
QComboBox:hover { border-color: #818cf8; }
QComboBox QAbstractItemView { background: #132238; color: #e5e7eb; selection-background-color: #334b70; border: 1px solid #365071; }
QPushButton#Primary { background: #4f46e5; border-color: #6366f1; font-weight: 600; }
QPushButton#Primary:hover { background: #5b52ee; }
QPushButton#Nav { text-align: left; background: transparent; border: 0; color: #cbd5e1; padding: 11px 12px; }
QPushButton#Nav:hover, QPushButton#Nav[active="true"] { background: #1d2c43; color: #ffffff; }
QCheckBox { color: #cbd5e1; spacing: 8px; padding: 4px 2px; }
QCheckBox::indicator { width: 18px; height: 18px; border: 1px solid #526783; border-radius: 5px; background: #0d1727; }
QCheckBox::indicator:hover { border-color: #818cf8; }
QCheckBox::indicator:checked { background: #4f46e5; border-color: #6366f1; }
QCheckBox:disabled { color: #64748b; }
QTextBrowser, QTextEdit { background: #0d1727; color: #dbeafe; border: 1px solid #263449; border-radius: 8px; padding: 10px; }
QListWidget { background: #0d1727; color: #dbeafe; border: 1px solid #263449; border-radius: 8px; padding: 8px; }
QListWidget::item { padding: 10px; border-radius: 6px; }
QListWidget::item:selected { background: #263a59; color: #ffffff; }
QListWidget::item:hover { background: #182b43; }
QProgressBar { background: #263449; border: 0; border-radius: 5px; height: 8px; text-align: center; }
QProgressBar::chunk { background: #6366f1; border-radius: 5px; }
QStatusBar { background: #101a2b; color: #94a3b8; }

/* Messenger-style chat transcript */
QScrollArea#TelemetryScroll { background: transparent; border: none; }
QScrollArea#ChatScroll {
    background: #0d1727;
    border: 1px solid #263449;
    border-radius: 10px;
}
QScrollArea#ChatScroll QWidget#ChatMessagesContainer { background: #0d1727; }
QFrame#ChatBubbleUser {
    background: #1b2948;
    border: 1px solid #4b5e9b;
    border-radius: 14px;
}
QFrame#ChatBubbleAssistant {
    background: #13283a;
    border: 1px solid #31536a;
    border-radius: 14px;
}
QLabel#ChatSenderUser { color: #c7d2fe; font-weight: 700; font-size: 10pt; }
QLabel#ChatSenderAssistant { color: #86efac; font-weight: 700; font-size: 10pt; }
QLabel#ChatTimestamp { color: #8193ad; font-size: 8pt; }
QLabel#ChatMeta { color: #93a4bd; font-size: 8pt; padding-top: 3px; }
QTextBrowser#ChatBubbleBody {
    background: transparent;
    color: #dbeafe;
    border: none;
    padding: 0;
}
"""
