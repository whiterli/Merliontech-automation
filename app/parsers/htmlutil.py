"""Разбор фрагментов публичной HTML-страницы."""

import html
import re

_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")


def visible_text(fragment: str) -> str:
    text = _COMMENT_RE.sub(" ", fragment)
    text = _TAG_RE.sub(" ", text)
    return _SPACE_RE.sub(" ", html.unescape(text)).strip()


def page_is_challenge(page: str) -> bool:
    sample = page.lower()
    markers = ("smartcaptcha", "showcaptcha", "servicepipe", "js-challenge", "challengeurl")
    return any(marker in sample for marker in markers)
