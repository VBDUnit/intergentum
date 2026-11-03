# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""_safe — защита markdown-вывода от вставок (F4) и Unicode-гигиена (F5). Чистые функции.

Задача: текст страницы не может изменить СТРУКТУРУ markdown. Всё, что пришло со страницы,
попадает в вывод только через функции этого модуля:

* `escape_text`      — текстовый узел вне кода: экранирует всё, что markdown понял бы как
                       разметку (эмфазы, ссылки/картинки, html, сущности, ~~, бэктики);
* `escape_line_start`— то же для текста, оказавшегося В НАЧАЛЕ СТРОКИ (начало блока, после
                       <br>): заголовки, списки, цитаты, setext-подчёркивания, таблицы, fence;
* `escape_label`     — текст в квадратных скобках (подпись ссылки, alt картинки);
* `escape_title`     — title ссылки в двойных кавычках;
* `code_span`        — inline-код с ограждением длиннее любого ряда бэктиков внутри;
* `safe_url`         — адрес ссылки/картинки: разрешённая схема, без управляющих и невидимых
                       символов, с процент-кодированием всего, что ломает разметку; хост из
                       смеси алфавитов (гомоглифы) — в punycode.
* `clean_text`       — входной текст: убрать управляющие символы C0/C1 (кроме \\t \\n \\r),
                       смену направления (bidi) и невидимые символы нулевой ширины.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

# ---------------------------------------------------------------- F5: невидимое и управляющее

# C0 (кроме \t \n \r), DEL, C1. \x00-\x02 к тому же — внутренние маркеры рендера.
_CONTROL_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
# bidi: LRM/RLM/ALM, встраивания/переопределения U+202A–202E, изоляторы U+2066–2069;
# нулевая ширина: ZWSP, ZWNJ, ZWJ, WJ, невидимые операторы U+2061–2064, BOM/ZWNBSP;
# прочие «пустые» форматирующие: U+180E (монгольский разделитель), U+034F (CGJ)
_INVISIBLE_RE = re.compile(
    "[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\u061c\u180e"
    "\u034f\u115f\u1160\u3164\uffa0\ufff9-\ufffb"
    "\U000e0000-\U000e007f"          # «теги» Unicode: невидимый ASCII (контрабанда промптов)
    "\U000e0100-\U000e01ef"          # селекторы вариантов 17–256
    "\ud800-\udfff]")                 # одиночные суррогаты (невалидный UTF-8)
_LINESEP_RE = re.compile("[\u2028\u2029]")
# ZWJ/ZWNJ нужны внутри эмодзи-последовательностей и индийских письменностей, но в тексте
# для языковой модели их пользы меньше, чем вреда (скрытые вставки) — вычищаем все.


def clean_text(text: str) -> str:
    """Убрать управляющие, bidi и невидимые символы. Переводы строк и табы сохраняются."""
    if not text:
        return text
    text = _CONTROL_RE.sub("", text)
    text = _INVISIBLE_RE.sub("", text)
    return _LINESEP_RE.sub(" ", text)


def has_invisible(text: str) -> bool:
    return bool(_CONTROL_RE.search(text) or _INVISIBLE_RE.search(text))


# ---------------------------------------------------------------- F4: экранирование текста

# эмфаза `_`: экранируем, если хоть с одной стороны нет буквы/цифры (snake_case выживает)
_US_EDGE_RE = re.compile(r"(?<![^\W_])_|_(?![^\W_])")
# `<` перед тегом/комментарием/автоссылкой
_LT_TAG_RE = re.compile(r"<(?=[A-Za-z!/?%])")
# `&` перед чем-то, похожим на сущность (&amp; &#38; &#x26;) — иначе markdown её раскроет
_AMP_ENTITY_RE = re.compile(r"&(?=#?[A-Za-z0-9]+;)")
# `~~` (зачёркивание) и `~~~` (fence) — экранируем тильды, идущие подряд
_TILDE_RUN_RE = re.compile(r"~(?=~)|(?<=~)~")

# начало строки: то, что markdown примет за блочную разметку
_LS_DIGIT_RE = re.compile(r"^([ \t]*\d{1,9})([.)])")
_LS_CHAR_RE = re.compile(r"^([ \t]*)([#>|=+\-~:])")


def escape_text(text: str) -> str:
    """Текстовый узел вне `pre`/`code` → markdown, который отображается ровно этим текстом.

    Начало строки отдельно — `escape_line_start`."""
    if not text:
        return ""
    text = text.replace("\\", "\\\\")
    text = text.replace("`", "\\`").replace("[", "\\[").replace("]", "\\]")
    text = text.replace("*", "\\*")
    text = _US_EDGE_RE.sub(r"\\_", text)
    text = _TILDE_RUN_RE.sub(r"\\~", text)
    text = _LT_TAG_RE.sub(r"\\<", text)
    text = _AMP_ENTITY_RE.sub(r"\\&", text)
    return text


def escape_line_start(text: str) -> str:
    """Уже экранированный `escape_text` текст, стоящий в начале строки: экранировать
    первый символ блочной разметки (#, >, |, списки, setext =/-, нумерация «1.»/«1)»)."""
    if not text:
        return text
    m = _LS_DIGIT_RE.match(text)
    if m:
        return m.group(1) + "\\" + m.group(2) + text[m.end():]
    m = _LS_CHAR_RE.match(text)
    if m:
        return m.group(1) + "\\" + m.group(2) + text[m.end():]
    return text


def escape_label(text: str) -> str:
    """Текст внутри [...] (подпись ссылки, alt): как escape_text, переводы строк → пробел."""
    return escape_text(re.sub(r"\s+", " ", text or "").strip())


def escape_title(title: str) -> str:
    """title ссылки внутри "...": экранировать \\ и \", схлопнуть пробелы."""
    t = re.sub(r"\s+", " ", clean_text(title or "")).strip()
    t = t.replace("\\", "\\\\").replace('"', '\\"')
    return _AMP_ENTITY_RE.sub(r"\\&", t)


def code_span(raw: str) -> str:
    """Inline-код. Ограждение — на один бэктик длиннее самого длинного ряда внутри;
    пробел-подкладка, если код начинается или кончается бэктиком (CommonMark §6.1)."""
    code = re.sub(r"\s+", " ", raw or "").strip()
    if not code:
        return ""
    longest = max((len(r) for r in re.findall(r"`+", code)), default=0)
    fence = "`" * (longest + 1)
    pad = " " if (code.startswith("`") or code.endswith("`")) else ""
    return f"{fence}{pad}{code}{pad}{fence}"


def max_backtick_run(text: str) -> int:
    return max((len(r) for r in re.findall(r"`+", text or "")), default=0)


# ---------------------------------------------------------------- F4/F5: адреса

SAFE_LINK_SCHEMES = frozenset({"http", "https", "mailto", "tel"})
# то, что ломает синтаксис ссылки или выглядит как разметка, — процент-кодируем
_URL_ENCODE = {c: "%{:02X}".format(ord(c)) for c in ' <>()[]\\"\'`{}|^'}


def _encode_part(part: str) -> str:
    out = []
    for c in part:
        if c in _URL_ENCODE:
            out.append(_URL_ENCODE[c])
        elif c.isspace() or unicodedata.category(c)[0] in ("Z", "C"):
            out.append("".join("%{:02X}".format(b) for b in c.encode("utf-8", "replace")))
        else:
            out.append(c)
    return "".join(out)


def _script_of(ch: str) -> str:
    try:
        name = unicodedata.name(ch)
    except ValueError:
        return ""
    for script in ("LATIN", "CYRILLIC", "GREEK", "ARMENIAN", "CHEROKEE", "COPTIC"):
        if name.startswith(script):
            return script
    return "OTHER" if ch.isalpha() else ""


def _mixed_script(label: str) -> bool:
    scripts = {s for s in (_script_of(c) for c in label) if s}
    return len(scripts) > 1


def _safe_host(netloc: str) -> Optional[str]:
    """Хост: NFKC; метки из смеси алфавитов (гомоглифы: «аpple» с кириллической а) → punycode.
    Однородные нелатинские метки (кремль.рф) оставляем читаемыми."""
    # userinfo (`https://good.com@evil.com`) выбрасываем: в ссылке для модели он только
    # маскирует настоящий хост
    _userinfo, _at, hostport = netloc.rpartition("@")
    userinfo = at = ""
    host, colon, port = hostport, "", ""
    if hostport.startswith("["):                       # IPv6-литерал
        if not re.fullmatch(r"\[[0-9A-Fa-f:.]+\](:\d+)?", hostport):
            return None
        return userinfo + at + hostport
    if ":" in hostport:
        host, colon, port = hostport.rpartition(":")
        if not port.isdigit():
            host, colon, port = hostport, "", ""
    host = unicodedata.normalize("NFKC", host).lower()
    if not host.isascii():
        # Гомоглифы: при ASCII-TLD любая не-ASCII метка («аррӏе.com» целиком кириллицей,
        # «ɑpple.com» с латинской альфой) → punycode, подмена видна. При национальном TLD
        # (кремль.рф) — только метки из смеси алфавитов.
        labels = host.split(".")
        tld_ascii = labels[-1].isascii() if labels else True
        out = []
        for label in labels:
            if label.isascii() or (not tld_ascii and not _mixed_script(label)):
                out.append(label)
                continue
            try:
                out.append(label.encode("idna").decode("ascii"))
            except UnicodeError:
                return None
        host = ".".join(out)
    if any(c in host for c in " <>()[]\\\"'`{}|^%"):
        return None
    return userinfo + at + host + colon + port


def safe_url(url: str, *, allow_relative: bool = True,
             schemes: frozenset = SAFE_LINK_SCHEMES) -> Optional[str]:
    """Адрес для вставки в markdown или None («ссылкой не показывать»).

    * управляющие/невидимые символы вырезаются, края обрезаются;
    * схема — только из `schemes` (по умолчанию http, https, mailto, tel); без схемы —
      относительный адрес или #якорь, если allow_relative;
    * пробелы, скобки, кавычки, бэктики и прочее опасное — процент-кодируются;
    * хост из смеси алфавитов → punycode (видно подмену)."""
    if not url or not isinstance(url, str):
        return None
    u = clean_text(url).strip()
    u = re.sub(r"[\t\r\n]", "", u)
    if not u:
        return None
    # WHATWG: в http(s) и относительных адресах «\» — это «/» (браузер так и пойдёт)
    head = u.split(":", 1)[0].lower() if ":" in u else ""
    if head in ("http", "https") or not re.match(r"^[A-Za-z][A-Za-z0-9+.\-]*:", u):
        u = u.replace("\\", "/")
    try:
        parts = urlsplit(u)
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme:
        if scheme not in schemes:
            return None
    elif not allow_relative:
        return None
    netloc = parts.netloc
    if netloc:
        netloc = _safe_host(netloc)
        if netloc is None:
            return None
    enc = _encode_part
    try:
        return urlunsplit((parts.scheme, netloc, enc(parts.path), enc(parts.query),
                           enc(parts.fragment)))
    except ValueError:
        return None


__all__ = ["clean_text", "has_invisible", "escape_text", "escape_line_start", "escape_label",
           "escape_title", "code_span", "max_backtick_run", "safe_url", "SAFE_LINK_SCHEMES"]
