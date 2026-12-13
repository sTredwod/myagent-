HARDWARE DOCTOR 1.3.0 — WINDOWS INSTALLER

Это классический установщик, не portable-сборка.

Сборка:
1. Установите Inno Setup 6 (ISCC.exe).
2. Закройте Hardware Doctor.
3. Откройте PowerShell в папке проекта.
4. Выполните:
   Set-ExecutionPolicy -Scope Process Bypass -Force
   .\build_installer.ps1

Результат:
release\HardwareDoctor_Setup_1.3.0.exe

При первой установке пользователь проходит мастер настройки:
- проверка CPU, GPU, RAM и Windows;
- обнаружение Ollama;
- загрузка отсутствующих Qwen3 8B и Nomic Embeddings;
- проверка генерации, эмбеддингов и базы знаний;
- переход к главному окну.

Можно пропустить настройку ИИ и пользоваться аппаратной диагностикой.
Ollama и веса моделей не входят в установщик.

Повторный запуск мастера на уже настроенном ПК: HardwareDoctor.exe --setup
