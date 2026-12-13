# Hardware Doctor 1.1.2 — Windows text normalization fix

- Нормализованы окончания строк при извлечении TXT/MD/LOG/CSV/JSON: CRLF и CR приводятся к LF.
- Добавлен кроссплатформенный тест для Windows CRLF и legacy CR.
- Исправлена нестабильность теста RAG на Windows.
