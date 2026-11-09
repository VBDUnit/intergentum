# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""html_to_md — FROZEN PUBLIC CONTRACT.

Версия контракта: 0.5.0 (см. CHANGELOG.md, docs/rfc/004.md, docs/rfc/005.md). Менять имена/семантику/дефолты — только через
RFC-заметку в /docs/rfc/ + bump версии. Реализация обязана реализовывать ровно эти сигнатуры;
внутренние модули свободны в деталях (см. docs/01_architecture.md).

Заглушки raise NotImplementedError — это M0; они не должны доживать до релиза.

ПРИМЕЧАНИЕ РЕАЛИЗАЦИИ: этот файл — verbatim-копия contract/html_to_md_contract.py
(артефакт владельца). Правится только вместе с оригиналом через RFC.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Callable, Literal, Optional, Sequence, Iterable, Protocol

__version__ = "0.5.0"

# ---------------------------------------------------------------- type aliases

LinkRewriter = Callable[[str], str]   # abs-url -> url для вставки в markdown (abs или local path)
ImageValidator = Callable[[bytes], bool]  # опц. проверка «это настоящая картинка» вашей кодековой либой

ImagesMode = Literal["keep", "drop", "local"]


# ---------------------------------------------------------------- warnings

WARN_CODES: tuple[str, ...] = (
    # encoding (docs/03)
    "UNKNOWN_CHARSET_DECLARED", "CHARSET_MISMATCH_SWAPPED", "REPAIRED_DOUBLE_ENCODING",
    "LOW_CONFIDENCE_ENCODING", "FFFD_PRESENT",
    # dom (docs/02)
    "MISMATCHED_END_TAG", "DEPTH_LIMIT",
    # extract (docs/04)
    "NO_MAIN_CANDIDATE", "EMPTY_CONTENT", "PAGINATION_SUSPECTED",
    # render (docs/05)
    "RENDER_NODE_FAILED",
    # meta (docs/07)
    "META_JSONLD_BROKEN", "BAD_DATE",
    # fetch / images (docs/03, 06)
    "BODY_TOO_LARGE", "BROKEN_COMPRESSION",
    # входные потолки (0.4.0, RFC 004)
    "INPUT_LIMIT",
)


@dataclass(frozen=True)
class Warning:
    code: str      # из WARN_CODES; неизвестный код = баг реализации
    msg: str = ""


# ---------------------------------------------------------------- options

@dataclass
class ExtractOptions:
    """Единая точка расширения. Новые поля — только в конец и только с дефолтом (minor bump)."""

    # --- extraction (docs/04)
    extract_main: bool = True            # False = конвертировать весь <body>
    use_semantic_hints: bool = True      # main/[role=main]/itemprop fast-path + boost'ы
    min_words: int = 40                  # участник скоринга / semantic-доверие
    min_content_chars: int = 400         # порог осмысленного контента

    # --- encoding (docs/03)
    repair_double_encoded: bool = True
    default_encodings: tuple[str, ...] = ("utf-8", "windows-1251")

    # --- render links/images (docs/05, 06)
    absolute_links: bool = True          # urljoin(base_url, href) для href/src
    link_style: Literal["inline", "ref"] = "inline"
    images_mode: ImagesMode = "keep"     # 'local' — СЕТЕВАЯ операция, включать явно
    image_dest_dir: str = "assets"       # каталог скачивания для mode='local'
    max_images: int = 50
    srcset_pick: Literal["largest", "first"] = "largest"
    keep_media_links: bool = True        # video/audio/iframe -> [video: name](url)

    # --- render style (docs/05)
    include_title: bool = True           # инъекция '# <meta title>', если в контенте нет hn
    heading_offset: int = 0
    em_marker: Literal["_", "*"] = "_"
    break_style: Literal["two_space", "backslash", "newline"] = "two_space"
    list_indent: Literal[2, 4] = 4
    table_style: Literal["gfm", "html"] = "gfm"   # 'html' и для таблиц с merged-ячейками
    front_matter: bool = False

    # --- images download (docs/06) — используются только когда images_mode='local'
    image_max_bytes: int = 8 * 1024 * 1024
    image_total_budget: int = 64 * 1024 * 1024
    image_workers: int = 4
    image_validator: Optional[ImageValidator] = None

    # --- входные потолки (0.4.0, RFC 004). 0 — без потолка (кроме max_dom_depth).
    max_input_bytes: int = 32 * 1024 * 1024  # больше — Result(markdown='', BODY_TOO_LARGE)
    max_dom_depth: int = 120             # глубже — содержимое флаттенится (DEPTH_LIMIT); ≤ 200
    max_dom_nodes: int = 1_000_000       # больше — хвост документа не разбирается (INPUT_LIMIT)
    max_attr_chars: int = 64 * 1024      # длиннее — значение атрибута обрезается (INPUT_LIMIT)
    max_jsonld_chars: int = 2 * 1024 * 1024   # длиннее — скрипт JSON-LD пропускается


# ---------------------------------------------------------------- results

@dataclass
class Metadata:
    title: str = ""
    byline: str = ""          # автор: "имя" или "A, B"
    date: str = ""            # ISO 'YYYY-MM-DD' (+опционально время), '' если не парсится
    sitename: str = ""
    description: str = ""
    lang: str = ""            # нормализованный: 'ru', 'en'
    lead_image_url: str = ""  # abs url или ''
    extras: dict[str, str] = field(default_factory=dict)   # og:*/keywords whitelist (обрезанные)


@dataclass
class ImageRef:
    index: int                              # порядок появления в контенте (decorative — хвостом)
    url: str                                # abs resolved, после srcset/lazy-разрешения
    alt: str = ""
    kind: Literal["src", "lazy", "srcset", "picture-source", "bg-image", "lead"] = "src"
    width_hint: int = 0                     # 0 = неизвестно (attr width, srcset w, -WxH- в имени)
    height_hint: int = 0
    decorative: bool = False                # эвристика doc 06 A3; дроп — решение потребителя


@dataclass
class Stats:
    extraction_method: Literal["semantic", "scored", "density_fallback", "noscript_fallback",
                               "body_fallback"] = "body_fallback"
    confidence: float = 0.0                 # формула docs/04 §8
    encoding_used: str = ""
    content_words: int = 0
    images_found: int = 0
    html_bytes: int = 0


@dataclass
class Result:
    markdown: str
    metadata: Metadata
    images: list[ImageRef]
    stats: Stats
    warnings: list[Warning]
    # 0.5.0 (RFC 005): куда страница переадресует (абсолютный http/https) или '' — нет.
    # Источники: <meta http-equiv=refresh> (всегда); если основного текста нет — <link
    # rel=canonical> / og:url на другой сайт или путь, затем простая JS-переадресация литералом.
    redirect_url: str = ""


# ---------------------------------------------------------------- images API (docs/06)

@dataclass
class ImageDownload:
    url: str
    status: Literal["ok", "error", "skipped", "size_limit"] = "error"
    local_path: Optional[str] = None        # абсолютный путь файла (disk-путь); None для bytes-only
    rel_path: str = ""                      # что подставлено в markdown ('assets/003_x.png')
    md5: str = ""
    content_type: str = ""                  # sniffed, не заголовок сервера
    bytes_downloaded: int = 0
    error: str = ""
    data: Optional[bytes] = None            # RFC 002: содержимое (только fetch_bytes); disk-путь — None


class DownloadReport:
    """items: abs_url -> ImageDownload. Реализация в _images.py; здесь — контракт метода."""

    items: dict[str, ImageDownload]

    def ok(self) -> "dict[str, ImageDownload]": ...        # status=='ok'
    def as_rewriter(self) -> LinkRewriter: ...             # unknown url -> passthrough


# ---------------------------------------------------------------- exceptions

class HtmlToMdError(Exception): pass

class FetchError(HtmlToMdError):
    def __init__(self, msg: str = "", *, url: str = "", status: int = 0, code: str = ""):
        super().__init__(msg)
        self.url, self.status, self.code = url, status, code

class DomBuildError(HtmlToMdError):        # только «документ пуст/не HTML»; битый HTML — НЕ исключение
    pass


# ---------------------------------------------------------------- public API

def extract(source: "str | bytes", *, base_url: str = "",
            options: Optional[ExtractOptions] = None,
            encoding_hint: Optional[str] = None) -> Result:
    """HTML(строка/байты с автодетектом кодировки) -> markdown+метаданные+картинки.

    Не бросает на «плохой контент»: пустой content => Result(markdown='', confidence~0,
    warning EMPTY_CONTENT). base_url обязателен для абсолютлизации href/src (и Referer при
    images_mode='local'). encoding_hint (0.4.0) — charset из HTTP Content-Type: голое имя
    («windows-1251») или всё значение заголовка; учитывается для bytes.

    Внешний мир (сеть/диск/часы/потоки) — только через дверь хоста `html_to_md.host`
    (0.4.0): extract() без images_mode='local' к ней не обращается вовсе."""
    raise NotImplementedError("M1-M5")


def extract_from_url(url: str, *, options: Optional[ExtractOptions] = None,
                     fetcher: "Optional[_FetcherProto]" = None) -> Result:
    """Скачать через Fetcher (или переданный совместимый объект с .get(url)->RawDoc) и extract().
    Сетевые ошибки — FetchError."""
    raise NotImplementedError("M5")


class MarkdownConverter:
    """Объектная обёртка для агентов, держащих один набор настроек долго."""

    def __init__(self, options: Optional[ExtractOptions] = None):
        self.options = options or ExtractOptions()

    def convert(self, source: "str | bytes", *, base_url: str = "") -> Result:
        return extract(source, base_url=base_url, options=self.options)


# --- контрактные протоколы (совместимость реализаций Fetcher/RawDoc) -------

class RawDocProto(Protocol):
    url: str
    final_url: str
    status: int
    body: bytes
    encoding_hint: Optional[str]

class _FetcherProto(Protocol):
    def get(self, url: str) -> RawDocProto: ...


__all__ = [
    "extract", "extract_from_url", "MarkdownConverter", "ExtractOptions", "Result", "Metadata",
    "ImageRef", "Stats", "Warning", "WARN_CODES", "LinkRewriter", "ImageValidator", "ImagesMode",
    "ImageDownload", "DownloadReport", "HtmlToMdError", "FetchError", "DomBuildError", "__version__",
]
