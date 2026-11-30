"""Операции справочников, настроек и пользователей."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Category, SystemSetting, User, utcnow
from app.security import hash_password
from app.services.normalization import clean_text

CATEGORY_DESCRIPTIONS = {
    "Смартфоны": "Мобильные телефоны",
    "Ноутбуки": "Портативные компьютеры",
    "Внешние накопители": "Переносные SSD, флешки и внешние диски",
    "Мыши": "Компьютерные мыши",
    "Клавиатуры": "Клавиатуры",
}

DEMO_PRICE_NOTICE = (
    "Цены, старые цены и акции в строках с is_demo = true выдуманы для проверки системы. "
    "Это не рыночные данные Ситилинка и конкурентов."
)
DEMO_USER_EMAIL = "analyst@example.com"
DEMO_USER_PASSWORD = "change-me"


def ensure_category(db: Session, name: str | None) -> Category | None:
    cleaned = clean_text(name, limit=255)
    if cleaned is None:
        return None
    row = db.scalar(select(Category).where(Category.name == cleaned))
    if row is not None:
        if row.description is None:
            row.description = CATEGORY_DESCRIPTIONS.get(cleaned)
        return row
    row = Category(name=cleaned, description=CATEGORY_DESCRIPTIONS.get(cleaned, "Категория каталога"))
    db.add(row)
    db.flush()
    return row


def list_categories(db: Session) -> list[Category]:
    return list(db.scalars(select(Category).order_by(Category.name)).all())


def get_setting(db: Session, key: str):
    row = db.scalar(select(SystemSetting).where(SystemSetting.setting_key == key))
    if row is None:
        return None
    return row.setting_value


def ensure_setting(db: Session, key: str, value) -> SystemSetting:
    row = db.scalar(select(SystemSetting).where(SystemSetting.setting_key == key))
    if row is None:
        row = SystemSetting(setting_key=key, setting_value=value, updated_at=utcnow())
        db.add(row)
        db.flush()
    return row


def prices_are_demonstrative(db: Session) -> bool:
    value = get_setting(db, "prices_are_demonstrative")
    return value is True or value == 1


def seed_reference(db: Session) -> None:
    """Пользователь-аналитик и постоянные настройки. Повторный запуск ничего не затирает."""
    exists = db.scalar(select(User.id).limit(1))
    if exists is None:
        db.add(
            User(
                email=DEMO_USER_EMAIL,
                password_hash=hash_password(DEMO_USER_PASSWORD),
                role="analyst",
                is_active=True,
            )
        )
    settings = get_settings()
    ensure_setting(db, "currency", "RUB")
    ensure_setting(db, "auto_match_threshold", settings.auto_match_threshold)
    ensure_setting(db, "review_threshold", settings.review_threshold)
    ensure_setting(db, "price_notice", DEMO_PRICE_NOTICE)


def mark_prices_demonstrative(db: Session) -> None:
    row = db.scalar(select(SystemSetting).where(SystemSetting.setting_key == "prices_are_demonstrative"))
    if row is None:
        ensure_setting(db, "prices_are_demonstrative", True)
        return
    row.setting_value = True
    row.updated_at = utcnow()
