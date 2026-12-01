# Мониторинг цен и промоакций конкурентов

Сервис сам собирает цены конкурентов по каталогу Ситилинка, хранит историю, сопоставляет карточки и показывает всё в аналитической панели MERLION PRICE MONITOR. Ниже — архитектура, контракты и инструкции по запуску. Локально база — SQLite, PostgreSQL ставить не нужно.

## Архитектура V2

```mermaid
flowchart LR
    subgraph FE["React-панель (frontend/)"]
        UI["Страницы: Главная · Каталог · Карточка · Сравнение · История · Акции · Магазины · Сбор данных"]
    end

    subgraph BE["FastAPI (app/)"]
        API["api/routes.py — REST /api/*"]
        SCH["scheduler.py — APScheduler"]
        RUN["services/collection_run.py — полный цикл + блокировка повторного запуска"]
        COLL["services/collection.py — сбор по источникам, обработка ошибок"]
        NORM["services/normalization.py — нормализация цен, имён, артикулов"]
        OFF["services/offers.py — upsert предложения, история цен, match_all"]
        AN["services/analytics.py — аналитика дашборда"]
    end

    subgraph PS["Адаптеры источников (app/parsers/)"]
        ELD["eldorado.py"]
        CMP["compday.py"]
        REG["registry.py — недоступные источники с пояснением причины"]
        URL["services/parsers.py — сбор по URL из COLLECTION_SOURCES"]
    end

    subgraph DB["PostgreSQL / SQLite"]
        T1["products · stores · competitor_offers"]
        T2["price_history — история цен"]
        T3["collection_logs — журнал сбора"]
        T4["product_matches · match_reviews"]
    end

    UI -->|"REST JSON, только чтение"| API
    SCH -->|"каждые COLLECTION_PARSERS_INTERVAL_MINUTES"| RUN
    API -->|"POST /api/collection/run (409, если уже идёт)"| RUN
    RUN --> COLL
    COLL --> ELD & CMP
    REG -.->|"ограничения фиксируются в журнале"| COLL
    SCH -->|"каждые COLLECTION_INTERVAL_MINUTES"| URL
    COLL --> NORM --> OFF
    OFF --> T1 & T2 & T4
    COLL --> T3
    API --> AN --> T1 & T2
    API --> T1 & T2 & T3
```

Все компоненты схемы — фактический код репозитория; внешних сервисов, брокеров и обхода защиты сайтов нет.

Почему выбрана такая архитектура и какие парсеры есть в коде — в [docs/12-parser-i-obosnovanie-arhitektury.md](docs/12-parser-i-obosnovanie-arhitektury.md).

### Ключевой сценарий: полный цикл сбора

```mermaid
sequenceDiagram
    participant S as APScheduler / POST /api/collection/run
    participant R as collection_run (блокировка)
    participant P as Адаптер источника
    participant N as normalization + offers
    participant D as PostgreSQL / SQLite
    participant U as React-панель

    S->>R: run_full_cycle(trigger)
    R->>R: захват блокировки (занято → 409 / пропуск)
    R->>P: список 14 товаров Ситилинка (catalog_queries)
    loop каждый источник независимо
        P->>P: поиск карточек, выбор подходящей (selection.choose_listing)
        alt карточка найдена
            P->>N: Listing
            N->>N: parse_price · canonical_store · нормализация артикула
            N->>D: upsert_offer + точка в price_history
        else источник упал / недоступен
            P->>D: CollectionLog(failed + причина), цикл продолжается
        end
    end
    R->>D: CollectionLog по каждому источнику
    R->>D: match_all → слияния и очередь match_reviews
    U->>D: GET /api/dashboard/{id}, /api/collection/status (через API)
    D-->>U: актуальные цены, история, статус и журнал сбора
```

### Отличия от архитектуры V1

V1 описана в [docs/06-arhitektura-v1.md](docs/06-arhitektura-v1.md): контур «внешний парсер сдаёт карточку через `POST /api/offers`, API хранит и отдаёт». V2 — сервис собирает данные сам, по расписанию и с журналом.

| Контур | V1 | V2 |
| --- | --- | --- |
| Источники данных | Только приём карточек от внешних парсеров | Прямые карточки М.Видео и CompDay, пять HTML-витрин кейса, журнал недоступных источников |
| Запуск сбора | Снаружи, вручную | Планировщик полного цикла + ручной `POST /api/collection/run`, блокировка параллельных запусков (409) |
| Планировщик | Только сопоставление каждые 15 мин | + полный цикл сбора, `max_instances=1`, корректное завершение задач при остановке |
| Журналирование сбора | Нет | `collection_logs`, API `collection/history`, `collection/sources`, `collection/status` |
| Устойчивость | Ошибка источника прерывала проход | Изоляция: источник получает `failed`, остальные продолжают |
| Интерфейс | Дашборд только на чтение | + страница «Сбор данных», статус планировщика, демо-маркировка, ссылки на страницы магазинов |

## Структура проекта и модули

```text
app/
  main.py                  FastAPI, lifespan: миграции, seed, запуск/остановка планировщика
  config.py                настройки из .env (pydantic-settings)
  database.py              engine, сессии, ensure_schema
  bootstrap.py             init_database: миграции + seed
  models.py                11 таблиц SQLAlchemy 2
  schemas.py               Pydantic-модели API
  scheduler.py             APScheduler: полный цикл, сопоставление, сбор по URL
  api/routes.py            все REST-endpoints /api/*
  parsers/
    base.py                Listing, CatalogQuery, SourceError, SourceLimitation
    http.py                PageFetcher: обычный GET, пауза 0,8 с, таймаут 30 с
    htmlutil.py            разбор HTML и Schema.org-разметки
    catalog_retail.py      прямые карточки М.Видео и CompDay
    case_html.py           пять HTML-витрин кейса
    compday.py             адаптер CompDay для прежнего учебного профиля
    registry.py            рабочие адаптеры и недоступные источники с причинами
    selection.py           choose_listing: выбор подходящей карточки из выдачи
  services/
    collection.py          полный проход по источникам, изоляция ошибок, журнал
    collection_run.py      полный цикл «сбор → сопоставление», блокировка запуска
    normalization.py       цены, имена магазинов, артикулы, поисковый текст
    offers.py              upsert_offer, история цен, match_all, confirm/reject
    matching.py            уверенность пар, запрет слияния разных моделей
    analytics.py           агрегаты для дашборда и аналитики
    crud.py                категории, настройки, флаг демонстрационных цен
    reports.py             отчётные выборки
    parsers.py             сбор карточек по URL (Schema.org Product/Offer)
    case_catalog.py        14 эталонных товаров из CSV и правила сопоставления
  data/citilink_products.json  прежний учебный каталог
alembic/                   миграции 001–003
frontend/src/
  main.tsx                 оболочка, hash-маршрутизация, обновление данных
  pages.tsx                Главная, Каталог, Карточка, Сравнение, История, Акции, Магазины
  collection.tsx           страница «Сбор данных»: статусы, журнал, ручной запуск
  charts.tsx               графики (Recharts)
  ui.tsx                   таблицы, статусы, плашки
  api.ts / data.ts         клиент API и загрузка каталога
  demo-data.json           учебные витрины (только при VITE_DEMO_MODE=true)
tests/                     pytest: api, collection, matching, parsers, schema, scheduler
docs/                      документы пилота (включая архитектуру V1)
```

## Как запустить

Нужны Python 3.11+ и Node.js 20+. Откройте два терминала в папке проекта.

Для профиля хакатона положите командный `case_catalog.csv` в `app/data/`, а пять HTML-файлов — в `app/data/storefronts/`. Используйте имена `technomarket.html`, `phone.html`, `byte_harbor.html`, `mouse_store.html` и `klava_shop.html`. На первом запуске профиля укажите отдельный файл SQLite, чтобы не смешать старый тестовый каталог с официальным.

Первый запуск, терминал 1 — API:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m playwright install chromium
$env:DATABASE_URL = "sqlite:///./checkpoint2.db"
uvicorn app.main:app --reload
```

Первый запуск, терминал 2 — панель:

```powershell
cd frontend
copy .env.example .env
npm ci
npm run dev
```

Откройте http://127.0.0.1:5173. API и Swagger: http://127.0.0.1:8000/docs.

В следующий раз зависимости ставить не нужно: `uvicorn app.main:app --reload` и `npm run dev` в папке `frontend`.

Если `case_catalog.csv` не найден, API всё равно стартует и пишет предупреждение в журнал; товары загрузятся после добавления файла и перезапуска. Playwright нужен только для живых карточек М.Видео, без него остальные источники работают.

При старте API загружает 14 эталонных товаров. Предложения и история появляются после запуска сбора. Для локального просмотра без материалов выставьте `LEGACY_DEMO_CATALOG=true` и используйте отдельную базу со старым учебным набором.

### PostgreSQL

Если установлен Docker:

```powershell
docker compose up -d
```

В `.env` оставьте:

```
DATABASE_URL=postgresql+psycopg://price:price@localhost:5432/price_monitor
```

При старте приложение само выполняет `alembic upgrade head`. Та же команда безопасна повторно: на пустой базе создаёт таблицы, на старой схеме переименовывает колонки и добавляет журнал сбора, уже записанные товары и история цен остаются.

Без Docker поставьте PostgreSQL 14+ сами и поправьте пользователя, пароль и имя базы в `DATABASE_URL`. Пароль в репозиторий не кладётся: рабочий файл — `.env`, в git есть только `.env.example`.

## Запуск тестов

```powershell
.\.venv\Scripts\Activate.ps1
python -m pytest
```

Тесты работают на отдельной базе `test_price_monitor.db`. Сеть не используется. Интеграционный тест сопоставления всех 14 товаров использует материалы команды и пропускается без них.

## Автоматический сбор (планировщик)

При `SCHEDULER_ENABLED=true` вместе с приложением запускается APScheduler — фоновый, сбор не привязан к запросам дашборда. Задачи:

- `collect-catalog-full-cycle` — полный цикл: список товаров Ситилинка → сбор по источникам (М.Видео, CompDay, витрины кейса; недоступные источники фиксируются с пояснением) → нормализация, сохранение и история цен (внутри `upsert_offer`) → сопоставление (`match_all`). Дашборд обновляется автоматически, т.к. читает актуальную базу. Интервал — `COLLECTION_PARSERS_INTERVAL_MINUTES` (по умолчанию 60). `COLLECTION_RUN_ON_STARTUP=true` запускает цикл сразу при старте приложения.
- `match-products` — плановое сопоставление, интервал `SCHEDULER_INTERVAL_MINUTES` (по умолчанию 15).
- `collect-product-urls` — сбор по `COLLECTION_SOURCES`, интервал `COLLECTION_INTERVAL_MINUTES`.

Параллельные запуски исключены: у задач `max_instances=1` и `coalesce=True`, а полный цикл дополнительно защищён общей блокировкой — ручной запуск через `POST /api/collection/run` во время планового сбора отклоняется с HTTP 409 (и наоборот). Все запуски пишутся в `collection_logs`. При остановке приложения планировщик корректно завершает выполняющиеся задачи (`shutdown(wait=True)` в lifespan).

Статус: `GET /api/collection/status` — идёт ли сбор сейчас (`running`, `current`), задачи планировщика и время следующего запуска (`jobs`), последняя запись журнала (`last_run`). В панели это страница «Сбор данных»: статусы источников, журнал запусков с ошибками, кнопка ручного запуска.

Разовый запуск из командной строки:

```powershell
python -m app.services.collection                      # рабочие источники и журнал недоступных
python -m app.services.collection --sources mvideo,compday
```

### Сбор по URL карточек

В `.env` можно задать публичные страницы с разметкой Schema.org `Product` и `Offer`. Ключ словаря — имя источника и магазина. `article` нужен, если надо сверить артикул карточки.

```dotenv
COLLECTION_SOURCES={"Магазин":["https://shop.example/products/item",{"url":"https://shop.example/products/another","article":"SKU-123"}]}
COLLECTION_INTERVAL_MINUTES=15
```

## Обработка ошибок

- **Источник недоступен заранее известно** (Wildberries, Ozon, Яндекс Маркет, DNS, М.Видео, ОнлайнТрейд): обход защиты не используется, в журнал пишется `failed` с пояснением причины.
- **Источник упал во время сбора** (сеть, HTTP 4xx/5xx, непредвиденная ошибка парсера): его транзакция откатывается, в `collection_logs` пишется `failed` с текстом ошибки, остальные источники продолжают работу.
- **Часть товаров не найдена**: источник получает статус `partial`, ненайденные артикулы перечисляются в сообщении журнала.
- **Нет цены или цена некорректна**: прежнее предложение и его история не меняются; нулевые и неразобранные цены отклоняются с 422.
- **Товара нет в наличии**: обновляется только наличие, цена не затирается.
- **Сбой записи в БД**: предложение откатывается (savepoint), источник продолжается; при полной недоступности базы журнал приложения фиксирует потерю записи.
- **Повторный запуск во время сбора**: отклоняется с HTTP 409 — данные не портятся гонкой.
- **HTTP-повторы при сборе по URL**: три попытки, таймаут 10 с, пауза от 0,5 с удваивается, `Retry-After` учитывается до 10 с. HTTP 403 останавливает текущий источник, HTTP 404 помечает карточку ненайденной.

## Контракт парсера

`POST /api/offers`

Один и тот же контракт для любого магазина. Неизвестный магазин сохраняется как есть, известные имена приводятся к одному виду (`wb` и `Wildberries` — один магазин).

```json
{
  "product_name": "Название товара",
  "brand": "Производитель",
  "model": "Модель",
  "article": "Артикул",
  "store": "Эльдорадо",
  "current_price": 50000,
  "old_price": 60000,
  "discount": 16.67,
  "availability": true,
  "promotion": "Скидка",
  "product_url": "https://www.eldorado.ru/products/50175521",
  "specifications": {}
}
```

Необязательные поля: `category`, `description`, `image_url`, `stock_quantity`, `promotion_description`.

Цены можно прислать числом или строкой (`"50 000"`, `"50 000,50"`, `"1.299,00"`). Некорректная скидка не сохраняется: если заданы обе цены, скидка пересчитывается из них. При изменении цены добавляется запись в историю. Повторная отправка того же магазина и артикула обновляет предложение.

Ответ:

```json
{
  "offer_id": 1,
  "product_id": 1,
  "store_id": 2,
  "created_product": false,
  "created_offer": true,
  "price_changed": true,
  "match_status": "matched",
  "confidence": 0.97,
  "candidate_product_id": null,
  "reasons": ["совпал артикул"]
}
```

`match_status`:

- `matched` — предложение привязано к уже существующему товару
- `created` — создан новый товар
- `review` — есть похожий товар, автоматически не слит
- `updated` — обновлено уже сохранённое предложение этого магазина

Встроенные адаптеры (`app/parsers/`) отдают тот же набор полей объектом `Listing`; сервис сбора сам превращает его в payload выше.

## Сопоставление

Порядок проверки:

1. Совпадение артикула после нормализации (`SM-S921` и `sms921` — один артикул). Уверенность 0.97, слияние автоматическое.
2. Совпадение бренда и модели. Уверенность 0.93, слияние автоматическое.
3. Похожие названия и характеристики. Если уверенность от 0.60 до 0.85, пара пишется в `match_reviews` со статусом `pending`.
4. Разные модели одного бренда (`Galaxy S24` и `Galaxy S24 Ultra`, разные объёмы памяти как разные SKU) не сливаются. Отличие только цветом уходит на проверку.

Пороги: `AUTO_MATCH_THRESHOLD` и `REVIEW_THRESHOLD`.

`POST /api/matching` заново сравнивает активные товары, сливает уверенные пары и возвращает очередь на проверку. Тот же проход выполняет планировщик и каждый полный цикл сбора.

`GET /api/matching/reviews` — пары, которые ждут решения. Решение: `POST /api/product-matches/{id}/confirm` или `/reject`.

## Контракт API

CORS открыт для `localhost:3000`, `5173`, `8080`, `4173`. Список меняется в `CORS_ORIGINS`.

| Метод | Путь | Зачем |
| --- | --- | --- |
| GET | `/api/products?q=&brand=&category=&store=&limit=&offset=` | список и поиск, флаг `prices_are_demonstrative` |
| GET | `/api/products/{id}` | карточка товара |
| GET | `/api/products/{id}/offers` | цены, скидки, акции, наличие, ссылки на магазины |
| GET | `/api/products/{id}/history` | точки для графика (`store_name`, `price`, `old_price`, `recorded_at`) |
| GET | `/api/products/{id}/analytics?days=` | аналитика цен товара за период |
| GET | `/api/stores` | магазины |
| GET | `/api/dashboard/{id}` | карточка, предложения, история и аналитика одним ответом |
| GET | `/api/analytics/discounts?limit=` | максимальные скидки |
| GET | `/api/analytics/promotions` | акции по магазинам |
| GET | `/api/analytics/availability` | сводка наличия |
| POST | `/api/offers` | приём данных парсера |
| POST | `/api/matching` | запуск сопоставления |
| GET | `/api/matching/reviews` | очередь на ручную проверку |
| GET | `/api/product-matches?product_id=&status=` | сопоставления товаров |
| POST | `/api/product-matches/{id}/confirm` · `/reject` | решение по паре |
| POST | `/api/collection/run?sources=` | ручной полный цикл (409, если уже идёт) |
| GET | `/api/collection/status` | текущий и последний запуск, задачи планировщика |
| GET | `/api/collection/sources` | статус последнего запуска по каждому источнику |
| GET | `/api/collection/history?source=&limit=&offset=` | журнал запусков парсеров и ошибок |
| GET | `/api/collection-logs` | журнал целиком (без пагинации) |
| GET | `/health` | проверка сервиса и базы |

Аналитика в дашборде: число предложений, сколько в наличии, мин/макс/средняя цена, максимальная скидка, магазин с лучшей ценой среди товаров в наличии, изменение цены относительно предыдущей точки.

Пример поиска:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/products?q=iphone
```

## Демонстрационный режим

Демо-режим включается только явно: `VITE_DEMO_MODE=true` в `frontend/.env`. Тогда интерфейс показывает учебные витрины из `frontend/src/demo-data.json` с верхней плашкой «Демонстрационный режим». При любой ошибке API реальные данные демонстрационными не подменяются — показывается сообщение об ошибке с кнопкой повтора.

В основном профиле предложения пяти витрин помечаются `is_demo = true`. Дашборд показывает отметку «Демо» рядом с предложениями и в истории. При наличии розничных наблюдений сравнение выделяет розничное предложение.

## База данных

| Таблица | Назначение |
| --- | --- |
| `products` | Товар каталога. `merged_into_id` заполняется при слиянии; такие записи скрыты из списков. `search_text` и `normalized_article` — служебные поля поиска и сравнения. |
| `categories` | Категории товаров. |
| `stores` | Магазин. Новый добавляется при первом предложении, схему менять не нужно. |
| `competitor_products` | Карточка товара в конкретном магазине (внешний артикул, URL). |
| `competitor_offers` | Актуальное предложение магазина: цена, старая цена, скидка, наличие, акция, `product_url`, `is_demo`. Колонка цены в БД — `price`. |
| `price_history` | Точка истории: цена на момент изменения, старая цена, наличие, `recorded_at`. |
| `product_matches` | Подтверждённые и ожидающие связи «товар ↔ карточка магазина» с оценкой и методом. |
| `match_reviews` | Пары на ручную проверку (`pending`). |
| `collection_logs` | Журнал запусков сбора: источник, статус, найдено, ошибки, длительность, исходы. |
| `users` | Пользователь-аналитик (справочно). |
| `system_settings` | Настройки, включая флаг `prices_are_demonstrative`. |

Миграции — Alembic (`alembic/versions`, 001–003): начальная схема, приведение старой схемы к текущей без потери строк и истории, детали запусков в журнале сбора.
