# Hardware Doctor 1.1.3 — PyInstaller resource path fix

- Исправлен путь к папке resources при сборке PyInstaller.
- Пути к src, resources и main.py теперь формируются от корня проекта.
- Добавлена предварительная проверка наличия ресурсов и точки входа.
- Это устраняет ошибку поиска `.portable_build\\spec\\resources`.
