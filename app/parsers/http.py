"""Обычный HTTP GET публичной страницы. Без обхода проверки и без подмены сессии."""

import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

from app.parsers.base import SourceError

USER_AGENT = "MerlionHackathonPriceMonitor/1.0"


def retry_after_seconds(value: str | None) -> float:
    if not value:
        return 0.0
    value = value.strip()
    if value.isascii() and value.isdigit():
        return float(value)
    try:
        at = parsedate_to_datetime(value)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return max(0.0, (at - datetime.now(timezone.utc)).total_seconds())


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
        attempts = 3
        for attempt in range(1, attempts + 1):
            elapsed = time.monotonic() - self._last_request
            if self._last_request and elapsed < self.delay_seconds:
                time.sleep(self.delay_seconds - elapsed)
            wait = 0.0
            try:
                response = self._open().get(url, follow_redirects=follow_redirects)
            except (httpx.TimeoutException, httpx.NetworkError, httpx.ProxyError, httpx.RemoteProtocolError) as exc:
                error = f"нет ответа от {url}: {exc.__class__.__name__}"
            except httpx.HTTPError as exc:
                raise SourceError(f"сбой запроса {url}: {exc.__class__.__name__}", abort_source=False) from exc
            else:
                status = response.status_code
                if 200 <= status < 300:
                    if status == 206 or not response.text.strip():
                        raise SourceError(f"{url}: пустой или неполный ответ (HTTP {status})",
                                          abort_source=False, outcome="parse_error")
                    return response.text
                error = f"{url}: HTTP {status}"
                if status in {404, 410}:
                    raise SourceError(error, abort_source=False, outcome="not_found")
                if status not in {408, 429, 500, 502, 503, 504}:
                    raise SourceError(error, abort_source=status in {401, 403})
                wait = retry_after_seconds(response.headers.get("Retry-After"))
                if wait > 10:
                    raise SourceError(f"{error}. Retry-After больше 10 с")
            finally:
                self._last_request = time.monotonic()
            if attempt == attempts:
                raise SourceError(f"{error}. Попыток: {attempt}")
            time.sleep(max(wait, 0.5 * 2 ** (attempt - 1)))

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
