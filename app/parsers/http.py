"""Обычный HTTP GET публичной страницы. Без обхода проверки и без подмены сессии."""

import time

import httpx

from app.parsers.base import SourceError

USER_AGENT = "MerlionHackathonPriceMonitor/1.0"


class PageFetcher:
    def __init__(self, delay_seconds: float = 0.8, timeout: float = 30.0) -> None:
        self.delay_seconds = delay_seconds
        self._last_request = 0.0
        self.robots = {}
        self._timeout = timeout
        self._client = None

    def _open(self):
        if self._client is None:
            self._client = httpx.Client(
                timeout=self._timeout,
                headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml",
                         "Accept-Language": "ru-RU,ru;q=0.9"},
            )
        return self._client

    def get_text(self, url: str, *, follow_redirects: bool = True) -> str:
        elapsed = time.monotonic() - self._last_request
        if self._last_request and elapsed < self.delay_seconds:
            time.sleep(self.delay_seconds - elapsed)
        try:
            response = self._open().get(url, follow_redirects=follow_redirects)
        except httpx.HTTPError as exc:
            raise SourceError(f"нет ответа от {url}: {exc.__class__.__name__}") from exc
        finally:
            self._last_request = time.monotonic()
        if response.status_code >= 300:
            raise SourceError(f"{url} ответил {response.status_code}")
        return response.text

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
