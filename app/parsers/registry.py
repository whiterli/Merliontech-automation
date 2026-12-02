"""Рабочие адаптеры и источники, которые публично каталог не отдают."""

from pathlib import Path

from app.config import get_settings
from app.parsers.catalog_retail import CompdayCards, MvideoCards
from app.parsers.case_html import CaseStorefront, SOURCES
from app.parsers.base import SourceLimitation
from app.parsers.compday import CompdayParser
from app.parsers.eldorado import EldoradoParser

# Проверено прямым GET без обхода проверки. Пока ответ такой, предложения не создаются.
UNAVAILABLE_SOURCES: tuple[SourceLimitation, ...] = (
    SourceLimitation(
        key="wildberries",
        store_name="Wildberries",
        website="https://www.wildberries.ru",
        reason=(
            "Публичный поиск search.wb.ru отвечает 403, карточка сайта — 498 "
            "со страницей проверки. Обход не используется, предложения не создаются."
        ),
    ),
    SourceLimitation(
        key="ozon",
        store_name="Ozon",
        website="https://www.ozon.ru",
        reason=(
            "Поиск ozon.ru отвечает 403 и ссылкой на challenge. "
            "Обход не используется, предложения не создаются."
        ),
    ),
    SourceLimitation(
        key="yandex_market",
        store_name="Яндекс Маркет",
        website="https://market.yandex.ru",
        reason=(
            "Страница поиска — SmartCaptcha, карточек товаров в ней нет. "
            "Обход не используется, предложения не создаются."
        ),
    ),
    SourceLimitation(
        key="dns",
        store_name="DNS",
        website="https://www.dns-shop.ru",
        reason=(
            "Главная и поиск dns-shop.ru отвечают 401 страницей проверки, "
            "restapi.dns-shop.ru — 403. Обход не используется, предложения не создаются."
        ),
    ),
    SourceLimitation(
        key="mvideo",
        store_name="М.Видео",
        website="https://www.mvideo.ru",
        reason=(
            "HTML поиска не содержит карточек. BFF /bff/products/search отвечает 400 "
            "и не отдаёт каталог без сессии, которую сервер на первый запрос не выдаёт. "
            "Сессия не подделывается, предложения не создаются."
        ),
    ),
    SourceLimitation(
        key="onlinetrade",
        store_name="ОнлайнТрейд",
        website="https://www.onlinetrade.ru",
        reason=(
            "Поиск onlinetrade.ru — страница servicepipe с js-challenge. "
            "Обход не используется, предложения не создаются."
        ),
    ),
)


def working_parsers(fetcher) -> list:
    if get_settings().legacy_demo_catalog:
        return [EldoradoParser(fetcher), CompdayParser(fetcher)]
    directory = Path(__file__).resolve().parents[1] / "data" / "storefronts"
    return [*[CaseStorefront(directory, key) for key in SOURCES], CompdayCards(fetcher), MvideoCards(fetcher)]


def parser_by_key(fetcher, key: str):
    for parser in working_parsers(fetcher):
        if parser.key == key:
            return parser
    return None


def unavailable_sources():
    if get_settings().legacy_demo_catalog:
        return UNAVAILABLE_SOURCES
    return tuple(src for src in UNAVAILABLE_SOURCES if src.key != "mvideo") + (
        SourceLimitation("eldorado", "Эльдорадо", "https://www.eldorado.ru",
                         "Поиск исключён в robots.txt. Розничная цена по проверенным прямым карточкам не подтверждена."),
    )


def limitation_by_key(key: str) -> SourceLimitation | None:
    for item in unavailable_sources():
        if item.key == key:
            return item
    return None
