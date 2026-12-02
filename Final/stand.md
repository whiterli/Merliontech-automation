# Доступ к стенду и проверка

[Открыть Merlion Price Monitor](https://merlion-price-monitor.animatedflask4.chatgpt.site/). Логин и пароль не требуются.

1. В каталоге найдите Toshiba Canvio Basics.
2. Откройте карточку и сравните предложения CompDay и М.Видео. Учебная витрина помечена «Демо».
3. Откройте историю и журнал сбора. В журнале видна причина, по которой не приняли карточку TECNO Camon 50.

Веб-стенд использует проверенный снимок от 2 декабря. Для полноценной проверки планировщика, сбора и записи в базу разверните FastAPI по [инструкции репозитория](../README.md#как-запустить). Для прогона пяти учебных источников нужны оригинальные CSV и HTML из материалов команды. Контрольные наблюдения и журнал можно проверить сразу. [Данные контрольного прогона](evidence/)

## Быстрый старт локального стенда с готовым снимком

Требуются Python, Node.js и PowerShell. Команды выполняются из корня репозитория.

```powershell
python -m pip install -r requirements.txt
python frontend/scripts/prepare_snapshot.py review-snapshot.db
$env:DATABASE_URL = "sqlite:///./review-snapshot.db"
$env:SCHEDULER_ENABLED = "false"
$env:SEED_ON_STARTUP = "false"
python -m uvicorn app.main:app --port 8000
```

Во втором терминале:

```powershell
cd frontend
npm ci
npm run dev
```

Адрес панели на компьютере, где запущены обе команды: http://127.0.0.1:5173/. Локальный учебный снимок создаётся из проверенных витрин. Для повторения полного контрольного прогона используйте конфигурацию и файлы исходных источников по README.
