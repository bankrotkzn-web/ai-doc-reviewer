# ИИ-рецензент документов и технических заданий (Выпускной проект)

Сквозная веб-система для автоматической первичной рецензии договоров, технических заданий (ТЗ), брифов и регламентов:  
**Веб-панель (3 экрана + экспорт) → FastAPI (API) → SQLite (3 доменные таблицы + `audit_runs`) → Языковая модель (строгий JSON, `temperature=0.2`) → Контроль качества (`needs_review=true`) → Журнал аудита**.

> Интерфейс реализован строго в виде веб-панели (без мессенджеров и соцсетей).

---

## Архитектура системы

```text
[1. Веб-панель: Витрина / Карточка / Аудит + Экспорт JSON, CSV]
                          │ HTTP / REST
                          ▼
[2. Серверная часть (FastAPI): POST /api/documents · GET /api/documents · POST /api/documents/{id}/review]
                          │
            ┌─────────────┴─────────────┐
            ▼                           ▼
[3. ИИ-слой (LLM, t=0.2)]     [4. База данных SQLite]
  Системный промпт + JSON      • documents (витрина)
            │                  • reviews (рецензии)
            ▼                  • review_issues (риски)
[5. Контроль качества]         • audit_runs (журнал всех запусков)
  Pydantic-валидация +
  needs_review=true + безопасный фолбэк
```

---

## Быстрый запуск за 5–10 минут

### Вариант А — Локальный запуск (Python 3.10+)

1. Создайте виртуальное окружение и установите зависимости:
   ```powershell
   python -m venv venv
   .env\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```
   *(Linux / macOS: `source venv/bin/activate`)*

2. Создайте файл `.env` из шаблона:
   ```powershell
   copy .env.example .env
   ```
   * По умолчанию в `.env.example` включён `MOCK_MODE=true` — сервис сразу готов к работе и тестам без API-ключа.
   * Для реальных вызовов OpenAI / ProxyAPI укажите `OPENAI_API_KEY` и переключите `MOCK_MODE=false`.

3. Запустите сервер:
   ```powershell
   uvicorn app.main:app --reload
   ```
4. Откройте в браузере:
   * **Веб-панель:** `http://127.0.0.1:8000/`
   * **Swagger UI (API):** `http://127.0.0.1:8000/docs`

5. Прогоните 10 тестовых документов:
   * Нажмите кнопку **«Прогнать 10 тестов (tests_data)»** прямо в веб-панели **или** выполните в терминале:
     ```powershell
     python run_tests.py
     ```

### Вариант Б — Запуск через Docker

```powershell
copy .env.example .env
docker compose up --build -d
```
После запуска веб-панель доступна на **`http://localhost:8000/`**. Остановка: `docker compose down`.

---

## Переменные окружения (`.env.example`)

| Переменная | Назначение | Значение по умолчанию |
| :--- | :--- | :--- |
| `OPENAI_API_KEY` | Ключ OpenAI или ProxyAPI (не коммитится в Git) | `sk-your-key-here` |
| `OPENAI_BASE_URL` | Адрес API (ProxyAPI для РФ или прямой OpenAI) | `https://api.proxyapi.ru/openai/v1` |
| `OPENAI_MODEL` | Модель LLM для анализа документов | `gpt-4o-mini` |
| `LLM_TEMPERATURE` | Температура генерации (низкая для строгого JSON) | `0.2` |
| `DB_PATH` | Путь к файлу SQLite | `data/doc_reviewer.db` |
| `MOCK_MODE` | Детерминированный офлайн-движок для тестов без ключа (`true`/`false`) | `true` |

---

## Примеры запросов (`curl`)

### 1. Создать документ (Точка 1)
```bash
curl -X POST "http://127.0.0.1:8000/api/documents"   -H "Content-Type: application/json"   -d "{"title":"Договор разработки ПО","doc_type":"contract","source":"curl","raw_text":"Договор разработки CRM между ООО Вектор и ИП Сидоров. Стоимость 950 000 руб. по 100% предоплате. Срок 45 дней. Исполнитель не несёт ответственности за срыв сроков."}"
```

### 2. Запустить ИИ-рецензию (Точка 3)
```bash
curl -X POST "http://127.0.0.1:8000/api/documents/1/review"   -H "Content-Type: application/json"   -d "{"simulate_invalid_json":false}"
```

### 3. Получить витрину документов с фильтром «Требует проверки» (Точка 2)
```bash
curl "http://127.0.0.1:8000/api/documents?needs_review=true"
```

### 4. Посмотреть журнал аудита `audit_runs` и выгрузить CSV
```bash
curl "http://127.0.0.1:8000/api/audit?limit=20"
curl -o reviews.csv "http://127.0.0.1:8000/api/export/csv"
```

---

## Где лежит база данных и как посмотреть аудит

* Файл SQLite создаётся автоматически по пути **`data/doc_reviewer.db`**.
* **Доменные таблицы (3):** `documents`, `reviews`, `review_issues`.
* **Таблица аудита (1):** `audit_runs` (`id`, `document_id`, `action`, `input`, `output`, `status`, `error`, `duration_ms`, `created_at`).
* Посмотреть данные можно:
  1. На экране **«3. Аудит и ручная проверка»** в веб-панели (`http://127.0.0.1:8000/`).
  2. Через API `GET /api/audit`, `GET /api/documents`, `GET /api/stats`.
  3. Прямым SQL-запросом (через DB Browser for SQLite или Python).

---

## Как воспроизвести «ручную проверку» (`needs_review=true`)

В наборе `tests_data/specs.jsonl` предусмотрены 3 показательных теста:
1. **Тест №8 («Черновик ТЗ с заглушками TBD»):** содержит маркеры «уточнить позже / TBD / ???» → система выставляет `needs_review=true`, `confidence=low` и записывает причину в `review_reason` и `audit_runs` со статусом `NEEDS_REVIEW`.
2. **Тест №9 («Обрывочный текст заявки без условий»):** текст короче 100 символов → срабатывает правило нехватки контекста (`needs_review=true`).
3. **Тест №10 (или кнопка «Тест битого JSON» в карточке документа):** отправляет `POST /api/documents/{id}/review` с `{"simulate_invalid_json": true}` → перехватывается `JSONDecodeError`, в `audit_runs` пишется статус `VALIDATION_ERROR` с текстом ошибки, а пользователю возвращается безопасный результат с `needs_review=true` без падения сервиса.
