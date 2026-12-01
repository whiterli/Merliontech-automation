# MERLION PRICE MONITOR

Сервис мониторинга цен и промоакций. FastAPI и SQLAlchemy хранят предложения, историю цен и наличия. React показывает сравнение, статусы источников и очередь проверки совпадений. APScheduler запускает автоматический сбор.

## Запуск

Понадобятся Python 3.11+ и Node.js 20+. Для работы с набором хакатона возьмите из командного архива CSV каталога и пять HTML-витрин. Положите CSV в app/data/case_catalog.csv, а HTML — в app/data/storefronts. Сохраните имена файлов как в архиве. Снимок для показа и отчёты находятся в том же архиве.

Терминал API, PowerShell:

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
$env:DATABASE_URL = "sqlite:///./checkpoint2.db"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
~~~

Терминал панели:

~~~powershell
cd frontend
npm ci
npm run dev
~~~

Откройте [дашборд](http://127.0.0.1:5173) или [Swagger](http://127.0.0.1:8000/docs). Для ручного сбора нажмите «Сбор данных» → «Запустить сбор».

Для запуска встроенного демонстрационного каталога задайте LEGACY_DEMO_CATALOG=true и отдельный DATABASE_URL. Для проверки официального набора скопируйте материалы команды и запустите основной профиль. Чтобы использовать готовый снимок, скопируйте его из архива в отдельный файл SQLite и укажите этот файл в DATABASE_URL.

SQLite подходит для локального запуска. Для PostgreSQL задайте DATABASE_URL с драйвером postgresql+psycopg и реквизитами базы. Миграции применяются при старте.

## Архитектура V2

~~~mermaid
flowchart TD
    UI["Дашборд React"] --> API["FastAPI"]
    API --> Cycle["Полный цикл сбора"]
    Scheduler["APScheduler"] --> Cycle
    Cycle --> Sources["Розничные адаптеры и витрины"]
    Sources --> Validation["Сопоставление и нормализация"]
    Validation --> DB["SQLite или PostgreSQL"]
    API --> DB
    Cycle --> DB
~~~

Полный цикл защищён от параллельного запуска на одной БД. SQLite использует файловую блокировку. PostgreSQL использует advisory lock. При сбое источника приложение пишет статус и причину в журнал и продолжает сбор с остальных источников. Спорные комплектации попадают в раздел «Проверка совпадений». После подтверждения предложение публикуется с датой исходного наблюдения.

- Сбор по расписанию задают SCHEDULER_ENABLED и COLLECTION_PARSERS_INTERVAL_MINUTES.
- Список прямых карточек CompDay и М.Видео находится в app/parsers/catalog_retail.py.
- Витрины кейса помечены в панели как демонстрационные.
- [Целевой процесс](docs/09-process-to-be.md).

## Проверки

~~~powershell
.\.venv\Scripts\python.exe -m pytest -q
cd frontend
npm run build
~~~

Тесты чекпоинта используют файлы каталога и витрин из командного архива.
