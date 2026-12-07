"""UI strings in Japanese and Simplified Chinese, and content field selection."""
from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources

from flask import g

LANGS = ("ja", "zh-CN")
DEFAULT = "ja"


@lru_cache(maxsize=None)
def _catalog(lang: str) -> dict:
    text = (resources.files("app") / "translations" / f"{lang}.json").read_text(encoding="utf-8")
    return json.loads(text)


def pick_lang(cookie: str | None, accept=None) -> str:
    if cookie in LANGS:
        return cookie
    if accept is not None and accept.best_match(["ja", "zh-CN", "zh"], default="ja").startswith("zh"):
        return "zh-CN"
    return DEFAULT


def current() -> str:
    return getattr(g, "lang", DEFAULT)


def t(key: str, **kwargs) -> str:
    lang = current()
    text = _catalog(lang).get(key) or _catalog(DEFAULT).get(key) or key
    return text.format(**kwargs) if kwargs else text


def loc(row, field: str):
    """Content in the UI language: `<field>_zh` when Chinese is chosen and present, else `<field>_ja`."""
    if current() == "zh-CN":
        try:
            value = row[f"{field}_zh"]
        except (KeyError, IndexError):
            value = None
        if value and value not in ("[]", ""):
            return value
    return row[f"{field}_ja"]
