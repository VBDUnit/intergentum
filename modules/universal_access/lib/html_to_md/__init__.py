# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""html_to_md — pure-stdlib HTML → Markdown экстрактор (аналог trafilatura).

Публичный API реэкспортируется из `_contract` (фронзеного контракта, см. README).
Статус milestones: M1 — encoding + DOM builder (_encoding, _dom) + fetcher (_fetch);
экстракция/рендер/images — docs 04–07, M2–M5; там публичные extract()/extract_from_url()
пока поднимают NotImplementedError (заглушки контракта).

Для нижележащих слоёв и тестов доступны напрямую модули:
    from html_to_md._encoding import detect_and_decode
    from html_to_md._dom import DOMBuilder, dump
"""
from __future__ import annotations

from ._contract import (
    DownloadReport, DomBuildError, ExtractOptions, FetchError, HtmlToMdError, ImageDownload,
    ImageRef, ImageValidator, ImagesMode, LinkRewriter, MarkdownConverter, Metadata, Result,
    Stats, Warning, WARN_CODES, extract_from_url,
)
from ._contract import __version__ as CONTRACT_VERSION

# Версия библиотеки — явным присваиванием (её ищут синхронизаторы копий). Должна совпадать с
# _version.LIB_VERSION и LIB.toml (тест TestVersion).
__version__ = "0.5.0"

# M1-артефакты (не публичный контракт, но полезны агентам «под капотом» и тестам)
from ._encoding import DecodedText, detect_and_decode
from ._dom import DOMBuilder, DomBuildResult, Node, dump, mark_dropped
from ._fetch import Fetcher, RawDoc
from . import host

# M2: подключение реального extract() (именной импорт из _contract затеняется локальным)
from ._pipeline import run_extract as _run_extract


def extract(source, *, base_url="", options=None, encoding_hint=None):  # noqa: F811
    """HTML(строка/байты с автодетектом кодировки) -> markdown+метаданные+картинки.

    encoding_hint — charset из HTTP-заголовка Content-Type (имя кодировки или всё значение
    заголовка); учитывается только для bytes. Не бросает на «плохой контент»: пустой
    content => Result(markdown='', warning EMPTY_CONTENT)."""
    return _run_extract(source, base_url, options or ExtractOptions(),
                        _normalize_hint(encoding_hint))


def _normalize_hint(hint):
    """Строка или None. Разбор ('text/html; charset=…' или голое имя) — в _encoding."""
    return hint if isinstance(hint, str) and hint.strip() else None


def extract_from_url(url, *, options=None, fetcher=None):  # noqa: F811 — затеняет контрактную заглушку (M5)
    """Скачать через Fetcher (или переданный совместимый объект с .get(url)->RawDoc) и extract().

    Сетевые ошибки — FetchError. fetcher=None → создаётся новый Fetcher() по умолчанию."""
    if fetcher is None:
        fetcher = Fetcher()
    raw = fetcher.get(url)
    return _run_extract(raw.body, raw.final_url or url, options or ExtractOptions(),
                        _normalize_hint(getattr(raw, "encoding_hint", None)))


class MarkdownConverter:  # noqa: F811 — затеняет контрактную заглушку (convert -> реальный extract)
    """Объектная обёртка для агентов, держащих один набор настроек долго."""

    def __init__(self, options=None):
        self.options = options or ExtractOptions()

    def convert(self, source, *, base_url=""):
        return _run_extract(source, base_url, self.options)

__all__ = [
    # contract surface
    "extract", "extract_from_url", "MarkdownConverter", "ExtractOptions", "Result", "Metadata",
    "ImageRef", "Stats", "Warning", "WARN_CODES", "LinkRewriter", "ImageValidator", "ImagesMode",
    "ImageDownload", "DownloadReport", "HtmlToMdError", "FetchError", "DomBuildError",
    "__version__", "CONTRACT_VERSION",
    # M1 internals (стабильны с M1)
    "DecodedText", "detect_and_decode", "DOMBuilder", "DomBuildResult", "Node", "dump",
    "mark_dropped", "Fetcher", "RawDoc",
    # дверь хоста
    "host",
]
