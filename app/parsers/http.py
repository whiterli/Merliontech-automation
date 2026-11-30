"""Обычный HTTP GET публичной страницы. Без обхода проверки и без подмены сессии."""

import time

import httpx

from app.parsers.base import SourceError

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class PageFetcher:
    def __init__(self, delay_seconds: float = 0.8, timeout: float = 30.0) -> None:
        self.delay_seconds = delay_seconds
        self._last_request = 0.0
        self._client = httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml",
                "Accept-Language": "ru-RU,ru;q=0.9",
            },
        )

    def get_text(self, url: str) -> str:
        elapsed = time.monotonic() - self._last_request
        if self._last_request and elapsed < self.delay_seconds:
            time.sleep(self.delay_seconds - elapsed)
        try:
            response = self._client.get(url)
        except httpx.HTTPError as exc:
            raise SourceError(f"нет ответа от {url}: {exc.__class__.__name__}") from exc
        finally:
            self._last_request = time.monotonic()
        if response.status_code >= 400:
            raise SourceError(f"{url} ответил {response.status_code}")
        return response.text

    def close(self) -> None:
        self._client.close()
