"""Живой сбор по прямым публичным карточкам из проверенного списка URL."""

import re
import time
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import getproxies, proxy_bypass

from playwright.sync_api import Error as BrowserError, sync_playwright
from protego import Protego

from app.config import get_settings
from app.parsers.base import Listing, SourceError
from app.parsers.htmlutil import page_is_challenge, visible_text

AGENT = "MerlionHackathonPriceMonitor/1.0"
DOM = Path(__file__).with_name("retail_dom.js")
MVIDEO = "https://www.mvideo.ru"
COMPDAY = "https://www.compday.ru"


def permitted(fetcher, url):
    parts = urlsplit(url)
    origin = f"{parts.scheme}://{parts.netloc}"
    if origin not in fetcher.robots:
        body = fetcher.get_text(origin + "/robots.txt", follow_redirects=False)
        if not re.search(r"^\s*user-agent\s*:", body, re.I | re.M):
            raise SourceError(f"{origin}: правила robots.txt недоступны")
        fetcher.robots[origin] = Protego.parse(body)
    rules = fetcher.robots[origin]
    if not rules.can_fetch(url, AGENT):
        raise SourceError(f"{url}: путь исключён в robots.txt", abort_source=False)
    delay = rules.crawl_delay(AGENT)
    if delay:
        fetcher.delay_seconds = max(fetcher.delay_seconds, delay.total_seconds())


class CompdayCards:
    key = "compday"
    store_name = "CompDay"
    targets = {
        "CASE-7": ("komplektuyuszie/vneshnie-zhestkie-diski", "367157"),
        "CASE-8": ("komplektuyuszie/vneshnie-zhestkie-diski", "340453"),
        "CASE-14": ("periferiya-dlya-pk/klaviatury", "450739"),
    }

    def __init__(self, fetcher):
        self.fetcher = fetcher

    def search(self, query):
        category, sku = self.targets[query.article]
        url = f"{COMPDAY}/{category}/{sku}.htm"
        permitted(self.fetcher, url)
        page = self.fetcher.get_text(url, follow_redirects=False)
        if page_is_challenge(page):
            raise SourceError("CompDay вернул страницу проверки")
        title = re.search(r"<h1\b[^>]*>(.*?)</h1>", page, re.S | re.I)
        price = re.search(r'<b\b[^>]*class="card price"[^>]*>(.*?)</b>', page, re.S)
        if title is None or price is None:
            raise SourceError(f"{sku}: в карточке не найден заголовок или основная цена", abort_source=False)
        cash = re.search(r'<b\b[^>]*class="actual cash price"[^>]*>(.*?)</b>', page, re.S)
        available = bool(re.search(rf'class="add2cart"[^>]*data-id="{sku}"', page))
        return [Listing(
            product_name=visible_text(title[1]), article=sku, current_price=visible_text(price[1]),
            store=self.store_name, product_url=url, availability=True if available else None,
            promotion="Цена при оплате наличными" if cash else None,
            promotion_description=f"{visible_text(cash[1])} ₽ при оплате наличными" if cash else None,
        )]


class MvideoCards:
    key = "mvideo"
    store_name = "М.Видео"
    targets = {
        "CASE-5": "400777931", "CASE-7": "50174819", "CASE-6": "400742493",
        "CASE-3": "404683302", "CASE-9": "404609722", "CASE-14": "400168290",
        "CASE-4": "404593152", "CASE-2": "30086332", "CASE-10": "401730552",
    }

    def __init__(self, fetcher):
        self.fetcher = fetcher
        self.last_request = 0.0
        self.resources = ExitStack()
        self.context = None

    def close(self):
        self.resources.close()

    def _open_page(self):
        if self.context is None:
            proxy = getproxies().get("https") if not proxy_bypass("www.mvideo.ru") else None
            options = {"proxy": {"server": proxy}} if proxy else {}
            playwright = self.resources.enter_context(sync_playwright())
            browser = playwright.chromium.launch(executable_path=get_settings().collection_chromium, **options)
            self.resources.callback(browser.close)
            self.context = browser.new_context(locale="ru-RU", user_agent=AGENT)
        return self.context.new_page()

    def search(self, query):
        sku = self.targets[query.article]
        url = f"{MVIDEO}/products/{sku}"
        permitted(self.fetcher, url)
        elapsed = time.monotonic() - self.last_request
        delay = max(3.0, self.fetcher.delay_seconds)
        if elapsed < delay:
            time.sleep(delay - elapsed)
        try:
            page = self._open_page()
        except BrowserError as exc:
            raise SourceError(f"Chromium: {str(exc).splitlines()[0]}") from exc
        try:
            page.route("**/*", lambda route: route.abort() if (
                route.request.resource_type in {"image", "media", "font"} or
                (route.request.is_navigation_request() and route.request.url != url)
            ) else route.continue_())
            response = page.goto(url, wait_until="domcontentloaded", timeout=25000)
            if response is None or response.status >= 400:
                status = response.status if response else None
                raise SourceError(f"{sku}: HTTP {status or 'нет ответа'}", abort_source=status in {401, 403, 429, 503})
            page.wait_for_function("""() => {
              const find = (selector) => [...document.querySelectorAll(selector)].find(el => el.getClientRects().length);
              const offer = find('.purchase-actions') || find('.offer');
              return document.querySelector('h1.product-name') && offer &&
                (offer.querySelector('.prices-base') || /нет в наличии|товар закончился/i.test(offer.innerText));
            }""", timeout=14000)
            row = page.evaluate(DOM.read_text(encoding="utf-8"))
        except BrowserError as exc:
            raise SourceError(f"{sku}: {str(exc).splitlines()[0]}", abort_source=False) from exc
        finally:
            page.close()
            self.last_request = time.monotonic()
        if row["url"] != url or row["specs"].get("Артикул", sku) != sku:
            raise SourceError(f"{sku}: артикул открытой карточки не совпадает", abort_source=False)
        if row.get("region"):
            row["specs"]["Регион витрины"] = row["region"]
        availability = {"orderable": True, "out_of_stock": False}.get(row["availability"])
        return [Listing(
            product_name=row["name"], article=sku, current_price=row["current"],
            old_price=row["old"], availability=availability, store=self.store_name, product_url=url,
            promotion=row["promo"], specifications=row["specs"], description=row["description"],
            observed_at=datetime.fromisoformat(row["observed_at"]),
        )]
