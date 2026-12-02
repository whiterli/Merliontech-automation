"""Настройки приложения. Секреты только из окружения или .env."""

from functools import lru_cache
from typing import Annotated

from pydantic import AnyHttpUrl, BaseModel, Field, PositiveInt, StringConstraints
from pydantic_settings import BaseSettings, SettingsConfigDict


class CollectionProductSettings(BaseModel):
    url: AnyHttpUrl
    article: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)] | None = None


SourceName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
CollectionProducts = Annotated[list[AnyHttpUrl | CollectionProductSettings], Field(min_length=1)]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./price_monitor.db"
    cors_origins: str = (
        "http://localhost:3000,"
        "http://localhost:5173,"
        "http://127.0.0.1:3000,"
        "http://127.0.0.1:5173,"
        "http://localhost:8080,"
        "http://127.0.0.1:8080,"
        "http://localhost:4173,"
        "http://127.0.0.1:4173,"
        "http://localhost:7100,"
        "http://127.0.0.1:7100"
    )
    auto_match_threshold: float = 0.85
    review_threshold: float = 0.60
    scheduler_enabled: bool = True
    scheduler_interval_minutes: int = 15
    collection_sources: dict[SourceName, CollectionProducts] = Field(default_factory=dict)
    collection_interval_minutes: PositiveInt = 15
    # Полный цикл сбора каталога (Ситилинк → конкуренты → сопоставление).
    collection_parsers_interval_minutes: PositiveInt = 60
    collection_run_on_startup: bool = False
    seed_on_startup: bool = True
    legacy_demo_catalog: bool = False
    collection_chromium: str | None = None
    log_level: str = "INFO"

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
