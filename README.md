# Мониторинг цен и промоакций конкурентов

Backend принимает карточки от парсеров, хранит цены и отдаёт их панели. Ниже — как запустить всё локально. База при этом SQLite, PostgreSQL ставить не нужно.

## Как запустить

Нужны Python 3.11+ и Node.js 20+. Откройте два терминала в папке проекта.

Первый запуск, терминал 1 — API:

```powershell
cd C:\Users\Igor\Dev\Merliontech-automation
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
uvicorn app.main:app --reload
```

Первый запуск, терминал 2 — панель:

```powershell
cd C:\Users\Igor\Dev\Merliontech-automation\frontend
copy .env.example .env
npm ci
npm run dev
```

Откройте http://127.0.0.1:5173. API и Swagger: http://127.0.0.1:8000/docs.

В следующий раз зависимости ставить не нужно. Терминал 1:

```powershell
cd C:\Users\Igor\Dev\Merliontech-automation
.\.venv\Scripts\Activate.ps1
uvicorn app.main:app --reload
```

Терминал 2:

```powershell
cd C:\Users\Igor\Dev\Merliontech-automation\frontend
npm run dev
```

При первом старте API сам создаёт базу `price_monitor.db` и 14 товаров Ситилинка. Повторный запуск их не дублирует. Файл `.env` для этого не нужен.

## Стек

Python 3.11+, FastAPI, PostgreSQL, SQLAlchemy 2, Pydantic 2, Alembic, APScheduler. Локально без PostgreSQL используется SQLite.

### PostgreSQL

Если установлен Docker:

```powershell
docker compose up -d
```

В `.env` оставьте:

```
DATABASE_URL=postgresql+psycopg://price:price@localhost:5432/price_monitor
```

При старте приложение само выполняет `alembic upgrade head`. Та же команда безопасна повторно: на пустой базе она создаёт таблицы, на старой схеме переименовывает колонки и добавляет журнал сбора, уже записанные товары и история цен остаются.

```powershell
alembic upgrade head
```

SQLite используется, если `DATABASE_URL` не задан. PostgreSQL — строка из `.env.example` и база из `docker compose up -d`. Оба варианта проходят одну и ту же миграцию.

## Сбор по URL карточек

В `.env` можно задать публичные страницы с разметкой Schema.org `Product` и `Offer`. Ключ словаря — имя источника и магазина. `article` нужен, если надо сверить артикул карточки.

```dotenv
COLLECTION_SOURCES={"Магазин":["https://shop.example/products/item",{"url":"https://shop.example/products/another","article":"SKU-123"}]}
COLLECTION_INTERVAL_MINUTES=15
```

При `SCHEDULER_ENABLED=true` эти страницы собираются раз в `COLLECTION_INTERVAL_MINUTES`. Разовый запуск:

```powershell
python -m app.services.collection
```

Если `COLLECTION_SOURCES` пуст, та же команда собирает публичные карточки Эльдорадо и CompDay по 14 товарам Ситилинка. Явный список витрин: `python -m app.services.collection --sources eldorado,compday`.

## Планировщик и полный цикл сбора

При `SCHEDULER_ENABLED=true` вместе с приложением запускается APScheduler (фоновый, независимо от запросов дашборда). Задачи:

- `collect-catalog-full-cycle` — полный цикл: список товаров Ситилинка → сбор по источникам (Эльдорадо, CompDay; недоступные источники фиксируются с пояснением ограничения) → нормализация, сохранение и история цен (внутри `upsert_offer`) → сопоставление (`match_all`). Дашборд обновляется автоматически, т.к. читает актуальную базу. Интервал — `COLLECTION_PARSERS_INTERVAL_MINUTES` (по умолчанию 60). `COLLECTION_RUN_ON_STARTUP=true` запускает цикл сразу при старте.
- `match-products` — плановое сопоставление, интервал `SCHEDULER_INTERVAL_MINUTES`.
- `collect-product-urls` — сбор по `COLLECTION_SOURCES`, интервал `COLLECTION_INTERVAL_MINUTES`.

Параллельные запуски исключены: у задач `max_instances=1` и `coalesce=True`, а полный цикл дополнительно защищён общей блокировкой — ручной запуск через `POST /api/collection/run` во время планового сбора отклоняется с HTTP 409 (и наоборот). Падение одного источника не останавливает остальные: источник получает статус `failed` в `CollectionLog`, цикл продолжается. Все запуски пишутся в `CollectionLog`. При остановке приложения планировщик корректно завершает выполняющиеся задачи (`shutdown(wait=True)` в lifespan).

Статус: `GET /api/collection/status` — идёт ли сбор сейчас (`running`, `current`), задачи планировщика и время следующего запуска (`jobs`), последняя запись журнала (`last_run`). В панели это видно на странице «Сбор данных».

На каждый URL даётся три попытки и таймаут 10 секунд. Пауза между повторами начинается с 0,5 секунды и удваивается. `Retry-After` учитывается, пока ожидание не длиннее 10 секунд. HTTP 403 останавливает текущий источник, HTTP 404 помечает карточку как ненайденную. Нет цены или цена некорректна — прежнее предложение и его история не меняются. Если товара нет в наличии, обновляется только наличие. Журнал запуска: `GET /api/collection/history` и `GET /api/collection/sources`. Если база недоступна, итог пишется в журнал приложения.

Без Docker поставьте PostgreSQL 14+ сами и поправьте пользователя, пароль и имя базы в `DATABASE_URL`. Пароль в репозиторий не кладётся: рабочий файл — `.env`, в git есть только `.env.example`.

### Проверка тестами

```powershell
python -m pytest
```

## Контракт парсера

`POST /api/offers`

Один и тот же контракт для Wildberries, Ozon, Ситилинка и любого нового магазина. Неизвестный магазин сохраняется как есть, известные имена приводятся к одному виду (`wb` и `Wildberries` — один магазин).

```json
{
  "product_name": "Название товара",
  "brand": "Производитель",
  "model": "Модель",
  "article": "Артикул",
  "store": "Wildberries",
  "current_price": 50000,
  "old_price": 60000,
  "discount": 16.67,
  "availability": true,
  "promotion": "Скидка",
  "specifications": {}
}
```

Необязательное поле `category` попадёт в карточку товара.

Цены можно прислать числом или строкой (`"50 000"`, `"50 000,50"`, `"1.299,00"`). Нулевые, отрицательные и неразобранные цены не записываются, ответ `422`. Некорректная скидка не сохраняется: если заданы обе цены, скидка пересчитывается из них. При изменении цены добавляется запись в историю. Повторная отправка того же магазина и артикула обновляет предложение.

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

## Сопоставление

Порядок проверки:

1. Совпадение артикула после нормализации (`SM-S921` и `sms921` — один артикул). Уверенность 0.97, слияние автоматическое.
2. Совпадение бренда и модели. Уверенность 0.93, слияние автоматическое.
3. Похожие названия и характеристики. Если уверенность от 0.60 до 0.85, пара пишется в `match_reviews` со статусом `pending`.
4. Разные модели одного бренда (`Galaxy S24` и `Galaxy S24 Ultra`, разные объёмы памяти как разные SKU) не сливаются. Отличие только цветом уходит на проверку.

Пороги: `AUTO_MATCH_THRESHOLD` и `REVIEW_THRESHOLD`.

`POST /api/matching` заново сравнивает активные товары, сливает уверенные пары и возвращает очередь на проверку. Тот же проход выполняет APScheduler каждые 15 минут.

`GET /api/matching/reviews` — пары, которые ждут решения.

## Контракт frontend

CORS открыт для `localhost:3000`, `5173`, `8080`, `4173`. Список меняется в `CORS_ORIGINS`.

| Метод | Путь | Зачем |
| --- | --- | --- |
| GET | `/api/products?q=&brand=&category=&store=&limit=&offset=` | список и поиск |
| GET | `/api/products/{id}` | карточка |
| GET | `/api/products/{id}/offers` | цены, скидки, акции, наличие конкурентов |
| GET | `/api/products/{id}/history` | точки для графика |
| GET | `/api/stores` | магазины |
| GET | `/api/dashboard/{id}` | карточка, офферы, история и аналитика |
| POST | `/api/offers` | приём данных парсера |
| POST | `/api/matching` | запуск сопоставления |
| POST | `/api/collection/run?sources=` | ручной запуск сбора (eldorado, compday) |
| GET | `/api/collection/sources` | статус последнего запуска по каждому источнику |
| GET | `/api/collection/history?limit=&offset=` | журнал запусков парсеров и ошибок |

## Страница «Сбор данных» и демонстрационный режим

В панели есть раздел «Сбор данных»: статусы источников, журнал запусков с ошибками и кнопка ручного запуска (использует `POST /api/collection/run`). На «Главной» показывается сводка последнего сбора.

Демонстрационный режим включается только явно: `VITE_DEMO_MODE=true` в `frontend/.env`. Тогда интерфейс показывает учебные витрины из `frontend/src/demo-data.json` с верхней плашкой «Демонстрационный режим». При любой ошибке API реальные данные демонстрационными не подменяются — показывается сообщение об ошибке с кнопкой повтора.

Стартовый снимок Ситилинка (seed) помечен в базе `is_demo = true`: такие предложения отмечены плашкой «Демо» в таблицах, а список товаров возвращает `prices_are_demonstrative: true`, о чём панель сообщает отдельной плашкой. Реальные цены конкурентов появляются после запуска сбора.

История для графика — плоский список, у каждой точки есть `store_name`, `price`, `old_price`, `recorded_at`.

Аналитика в дашборде: число предложений, сколько в наличии, мин/макс/средняя цена, максимальная скидка, магазин с лучшей ценой среди товаров в наличии, изменение цены относительно предыдущей точки.

Пример поиска:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/products?q=iphone
```

## База

- `products` — товар. `merged_into_id` заполняется, если карточку слили с другой. В списках такие записи скрыты.
- `stores` — магазин. Новый магазин добавляется при первом предложении, схему менять не нужно.
- `competitor_offers` — актуальное предложение магазина по товару.
- `price_history` — цена на момент изменения.
- `match_reviews` — пары на ручную проверку.

`search_text` и `normalized_article` — служебные поля для поиска и сравнения, их не нужно показывать в интерфейсе.
