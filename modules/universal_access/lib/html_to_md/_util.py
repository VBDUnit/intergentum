# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""_util — мелкие утилиты слоя L4 (doc 01 §2; doc 06 §3 использует их же).

absolutize() сознательно возвращает '' для всего, что не http(s) и не '#':
property-тест из doc 08 §5 требует «для любого извлечённого href/src — схема http/https
или якорь». data:/mailto:/javascript: фильтруются на уровне экстрактора картинок
(doc 06 A1/B1), поэтому здесь им путь закрыт.
"""
from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

from ._patterns import WS_RE


def collapse_ws(text: str) -> str:
    """Схлопнуть произвольные whitespace в один пробел и обрезать края (doc 02 §4)."""
    return WS_RE.sub(" ", text).strip() if text else ""


def absolutize(url: str, base_url: str) -> str:
    """href/src -> абсолютный http(s)-url; '' если не http(s). Голый '#якорь' сохраняется.

    Относительные ссылки разрешаются относительно base_url (который сам может быть ''):
      absolutize('/a/b', 'https://x.ru/p') == 'https://x.ru/a/b'
      absolutize('https://y.z/i.png', ...) == 'https://y.z/i.png'
      absolutize('#sec', ...)              == '#sec'
      absolutize('mailto:a@b.c', ...)      == ''
    """
    if not url or not isinstance(url, str):
        return ""
    s = url.strip()
    if not s:
        return ""
    if base_url:
        try:
            joined = urljoin(base_url, s)
        except ValueError:
            return ""
    else:
        joined = s
    try:
        scheme = urlparse(joined).scheme.lower()
    except ValueError:
        return ""
    if scheme in ("http", "https"):
        return joined
    if scheme == "" and (s.startswith("#") or ":" not in s.split("/")[0]):
        # якорь или путь без базы: абсолютить не от чего; '#...' сохраняем как есть,
        # path-без-базы нарушает property-test => ''.
        return s if s.startswith("#") else ""
    return ""


# Windows-небезопасные символы дополнительно вырезаются (имена файлов для doc 06 B3).
_FILENAME_BAD_RE = re.compile(r"""[^\w.\-]+""", re.UNICODE)


def sanitize_filename(name: str, cap: int = 64) -> str:
    """slug из doc 06 B3: [^\\w.-] → '_', unicode-буквы сохраняются (кириллица ок для
    Windows), ведущие точки режутся, длина до `cap` символов до расширения."""
    if not name:
        return "unnamed"
    s = _FILENAME_BAD_RE.sub("_", name).strip("._")
    if len(s) > cap:
        root, dot, ext = s.rpartition(".")
        if dot and 0 < len(ext) <= 8:
            keep = cap - len(ext) - 1
            s = (root[:keep].rstrip("._") or "x") + "." + ext
        else:
            s = s[:cap].rstrip("._") or "x"
    return s or "unnamed"


def clip(text: str, limit: int, mark: str = "\u2026") -> str:
    """Обрезать по длине с маркером (meta-extras doc 07, dump doc 02)."""
    if text is None:
        return ""
    if len(text) <= limit:
        return text
    keep = max(0, limit - len(mark))
    return text[:keep].rstrip() + mark


__all__ = ["collapse_ws", "absolutize", "sanitize_filename", "clip"]


def dim(value) -> int:
    """Размер из атрибута/строки: только ASCII-цифры, не длиннее 6 знаков; иначе 0.
    (`"²".isdigit()` истинно, а `int("9"*5000)` бросает — оба случая со страниц.)"""
    s = (value or "").strip() if isinstance(value, str) else ""
    if s.endswith("px"):
        s = s[:-2]
    if not s or len(s) > 6 or not s.isascii() or not s.isdigit():
        return 0
    return int(s)
