# Hardware Doctor 1.1.1 — Portable Windows Build

- Добавлен однокнопочный Windows build script на базе PyInstaller.
- Создаётся portable-папка `dist/HardwareDoctor` с `HardwareDoctor.exe`.
- Существующие `data`, `reports` и `logs` переносятся в portable-папку и сохраняются при повторной сборке.
- Автоматически создаются ярлыки на рабочем столе и в меню Пуск.
- Ярлык запускает скрытый launcher, который проверяет локальный Ollama API и при необходимости запускает `ollama serve`.
- Python, PySide6 и Python-зависимости упаковываются в portable-сборку; Ollama и веса моделей остаются внешними локальными компонентами.
