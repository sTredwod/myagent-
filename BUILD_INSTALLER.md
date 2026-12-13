# Hardware Doctor 1.3.0 — Windows installer

## Требования для сборки

- Windows 10/11 x64
- Рабочая `.venv` проекта
- Inno Setup 6 (компилятор `ISCC.exe`)

## Сборка установщика

Закройте Hardware Doctor и выполните в PowerShell из папки проекта:

```powershell
Set-ExecutionPolicy -Scope Process Bypass -Force
.\build_installer.ps1
```

Скрипт проверит Python-код и тесты, соберёт приложение через PyInstaller,
перенесёт старые `data`, `reports` и `logs` в `%LOCALAPPDATA%\\HardwareDoctor`
(не перезаписывая уже существующие файлы), а затем создаст:

`release\\HardwareDoctor_Setup_1.3.0.exe`

Если Inno Setup 6 не установлен, установите его с https://jrsoftware.org/isdl.php
и повторите команду. Уже собранные Python-зависимости повторно скачивать не нужно.

## Установка

Запустите `HardwareDoctor_Setup_1.3.0.exe`. Установщик:
- устанавливает программу в `%LOCALAPPDATA%\\Programs\\Hardware Doctor`;
- создаёт ярлык в меню «Пуск»;
- по выбору создаёт ярлык на рабочем столе;
- не требует прав администратора;
- не удаляет пользовательские данные при деинсталляции.

## Данные пользователя

База данных, RAG, история чата, отчёты и журналы хранятся отдельно:

`%LOCALAPPDATA%\\HardwareDoctor`

Удаление программы не удаляет эту папку. Для полного удаления пользовательских данных её можно удалить вручную после деинсталляции.

## Ollama

Ollama и веса моделей не встраиваются в установщик. Если Ollama установлена, приложение проверяет локальный API и при необходимости запускает `ollama serve` в скрытом режиме. Для AI/RAG нужны локальные модели `qwen3:8b` и `nomic-embed-text`.
