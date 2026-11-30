"""Создаёт таблицы и загружает демонстрационные данные.

Запуск из корня проекта:

    python scripts/init_db.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.bootstrap import main

if __name__ == "__main__":
    main()
