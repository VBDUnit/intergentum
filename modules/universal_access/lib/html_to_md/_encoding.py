# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""_encoding — детект кодировки и декодирование (doc 03 Часть A, слой L3).

Реализовано дерево решений A1.1–A1.4, plausibility-гейт для кириллицы A2, ремонт
double-encoded mojibake A3 и финальная нормализация A4. Публичная функция
`detect_and_decode()` НЕ бросает на кодировки — всегда возвращает текст + warnings.

Отклонения/уточнения к доку (зафиксировано здесь же):
- «Окошко» для плаусибилити-эвристик — первые _ANALYSIS_WINDOW символов (перф, doc 08 §6).
- Сравнение объявления и результата ведётся по CANONICAL имени кодека (codecs.lookup),
  иначе cp1251 vs windows-1251 давали бы ложный CHARSET_MISMATCH_SWAPPED.
"""
from __future__ import annotations

import codecs
import re
from encodings import aliases as _enc_aliases
from encodings import normalize_encoding as _normalize_encoding
from dataclasses import dataclass, field
from typing import Optional

from ._contract import Warning
from ._patterns import (CHARSET_PARAM_RE, CYR_LETTER_RE, JUNK_COUNTER_RE,
                        META_CHARSET_RE, MOJIBAKE_RE, RU_FUNCTION_RE, XML_ENC_RE)

# размеры окон (doc 03 A1.2: meta-сниффинг по первым 4096 байт; позиция <2048 = HTML5)
_HEAD_SNIFF_BYTES = 4096
_META_HTML5_POS = 2048
_ANALYSIS_WINDOW = 30_000

# пороги gate (doc 03 A2)
_CYR_FRAC_STRICT = 0.15   # выше — кириллический документ, требует ru_score >= _RU_MIN
_RU_MIN = 3
_CYR_FRAC_SWAP = 0.10     # правило «latin объявлен, но utf-8 выглядит живее»
_JUNK_RATIO_SUSPECT = 0.003   # EN soft-gate: >0.3% мусора → подозрение на mojibake
_MOJIBAKE_HIT_RATIO = 1e-4    # порог запуска ремонта A3


@dataclass
class DecodedText:
    text: str
    encoding: str                 # canonical имя использованного кодека ('utf-8', 'cp1251', ...)
    confidence: float             # 0..1 по ветке дерева решений
    repaired_double: bool = False
    warnings: list[Warning] = field(default_factory=list)


# ---------------------------------------------------------------- alias/canonical (doc A1.2)

_LATIN_PSEUDONYMS = {
    "iso-8859-1", "iso8859-1", "iso8859", "latin", "latin1", "latin-1", "l1",
    "us-ascii", "ascii", "cp819", "x-cp1252", "cp1252", "windows-1252",
}

_ALIAS_FIX = {
    "utf8": "utf-8", "u8": "utf-8", "x-utf-8": "utf-8", "utf-8": "utf-8",
    "unicode-1-1-utf-8": "utf-8",
    "koi8": "koi8-r", "koi-8": "koi8-r", "koi8r": "koi8-r", "koi-8-r": "koi8-r",
    "utf16": "utf-16", "u16": "utf-16",
    "x-mac-cyrillic": "mac-cyrillic", "x-mac-ukrainian": "mac-cyrillic",
    "x-mac-roman": "mac-roman", "macintosh": "mac-roman",
    "win-1251": "cp1251", "win1251": "cp1251", "x-cp1251": "cp1251", "cp-1251": "cp1251",
}

_WIN_RE = re.compile(r"^x?-?(?:windows|win)[-_]?cp?(\d+)$")


# Белый список: кодировки WHATWG Encoding, которые есть в stdlib (по canonical-имени codecs).
# Всё остальное (utf-7, unicode_escape, raw_unicode_escape, punycode, rot13, base64, idna…)
# из объявления страницы НЕ принимаем: такой «charset» превращает текст `\x3cb\x3e` или
# `+ADw-b+AD4-` в разметку в обход фильтров, работающих по байтам.
_ALLOWED_CODECS = frozenset({
    "utf-8", "utf-16", "utf-16-le", "utf-16-be",
    "cp1250", "cp1251", "cp1252", "cp1253", "cp1254", "cp1255", "cp1256", "cp1257", "cp1258",
    "cp874", "cp866", "koi8-r", "koi8-u", "mac-cyrillic", "mac-roman",
    "iso8859-2", "iso8859-3", "iso8859-4", "iso8859-5", "iso8859-6", "iso8859-7", "iso8859-8",
    "iso8859-10", "iso8859-13", "iso8859-14", "iso8859-15", "iso8859-16", "latin-1",
    "gb18030", "gbk", "gb2312", "big5", "big5hkscs", "euc_jp", "iso2022_jp", "shift_jis",
    "cp932", "euc_kr", "cp949",
})
_UTF16 = frozenset({"utf-16", "utf-16-le", "utf-16-be"})
# те же кодировки в форме ключей encodings.aliases (подчёркивания)
_ALLOWED_KEYS = frozenset(c.replace("-", "_") for c in _ALLOWED_CODECS) | {
    "latin_1", "iso8859_2", "iso8859_3", "iso8859_4", "iso8859_5", "iso8859_6", "iso8859_7",
    "iso8859_8", "iso8859_10", "iso8859_13", "iso8859_14", "iso8859_15", "iso8859_16",
    "mac_cyrillic", "mac_roman", "koi8_r", "koi8_u", "utf_8", "utf_16", "utf_16_le",
    "utf_16_be", "euc_jp", "euc_kr", "shift_jis", "iso2022_jp"}


def canonical_charset(name: Optional[str]) -> Optional[str]:
    """Нормализация объявления (doc 03 A1.2). Неизвестное/запрещённое имя -> None."""
    if not name or not isinstance(name, str):
        return None
    n = name.strip().lower().replace(" ", "")
    if not n:
        return None
    n = _ALIAS_FIX.get(n, n)
    m = _WIN_RE.match(n)          # windows-1251 / win-1251 / x-windows-cp1251 -> cp1251
    if m:
        n = "cp" + m.group(1)
    if n in _LATIN_PSEUDONYMS:    # «латинские псевдонимы → windows-1252» (doc 03 A1.2)
        n = "windows-1252"
    # Сначала — белый список по статической таблице псевдонимов (encodings.aliases уже
    # загружен), и только потом codecs.lookup: иначе страница своим <meta charset="hz">
    # заставляла бы импортировать (читать с диска) произвольные модули кодеков.
    key = _enc_aliases.aliases.get(_normalize_encoding(n).lower(), _normalize_encoding(n).lower())
    if key not in _ALLOWED_KEYS:
        return None
    try:
        canon = codecs.lookup(key).name
    except LookupError:
        return None
    return canon if canon in _ALLOWED_CODECS else None


def charset_from_header(value: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """(canonical_charset, raw_name) из значения заголовка.

    value может быть голое имя ('cp1251') или полный Content-Type
    ('text/html; charset=windows-1251'). Возвращает raw даже при неизвестности —
    чтобы вызыватель выдал UNKNOWN_CHARSET_DECLARED."""
    if not value or not isinstance(value, str):
        return None, None
    m = CHARSET_PARAM_RE.search(value)
    raw = (m.group(1) if m else value).strip().strip("'\"; ")
    if not raw:
        return None, None
    return canonical_charset(raw), raw


# ---------------------------------------------------------------- plausibility (doc 03 A2)

def ru_score(text: str) -> int:
    """Число вхождений частотных RU-служебных слов как отдельных слов."""
    if not text:
        return 0
    return len(RU_FUNCTION_RE.findall(text[:_ANALYSIS_WINDOW]))


def cyr_frac(text: str) -> float:
    """Доля кириллических символов среди букв ('' → 0)."""
    if not text:
        return 0.0
    w = text[:_ANALYSIS_WINDOW]
    alpha = sum(1 for ch in w if ch.isalpha())
    if alpha == 0:
        return 0.0
    return len(CYR_LETTER_RE.findall(w)) / alpha


def junk_ratio(text: str) -> float:
    """Доля «mojibake-мусорных» символов от длины окна."""
    if not text:
        return 0.0
    w = text[:_ANALYSIS_WINDOW]
    if not w:
        return 0.0
    return len(JUNK_COUNTER_RE.findall(w)) / len(w)


def gate_ok(text: str) -> bool:
    """Plausibility-гейт doc 03 A2: кириллица требует слов; мусор — подозрение."""
    if not any(ch.isalpha() for ch in text[:_ANALYSIS_WINDOW]):
        return True                       # нечего гейтить (service-страницы и т.п.)
    if cyr_frac(text) > _CYR_FRAC_STRICT and ru_score(text) < _RU_MIN:
        return False                      # «буквы есть, слов нет» — классика cp1251(utf8())
    return junk_ratio(text) <= _JUNK_RATIO_SUSPECT


def _plausibility(text: str) -> float:
    """Скаляр для сравнения «что лучше починилось/декодировалось»."""
    score = ru_score(text) * 3.0 - junk_ratio(text) * 2000.0
    if cyr_frac(text) > _CYR_FRAC_SWAP:
        score += 10.0
    return score


# ---------------------------------------------------------------- BOM (doc 03 A1.1)

def _try_bom(data: bytes) -> Optional[DecodedText]:
    if data.startswith(b"\xef\xbb\xbf"):
        try:
            return DecodedText(data.decode("utf-8-sig"), "utf-8", 0.99)
        except UnicodeDecodeError:
            pass                          # битый контент после BOM — в общий путь
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        try:
            return DecodedText(data.decode("utf-16"), "utf-16", 0.99)
        except UnicodeDecodeError:
            pass
    # эвристика «чередование нулей» для utf-16 без BOM (doc 03 A1.1, доп.)
    sample = data[:64]
    if len(sample) >= 16 and sample.count(0) >= max(2, len(sample) // 4):
        alternating = sum(1 for i in range(0, len(sample) - 1, 2)
                          if (sample[i] == 0) != (sample[i + 1] == 0))
        if alternating >= len(range(0, len(sample) - 1, 2)) * 0.5 or sample[1] == 0:
            try:
                text = data.decode("utf-16")   # без BOM CPython декодирует little-endian
            except UnicodeDecodeError:
                return None
            if junk_ratio(text) <= _JUNK_RATIO_SUSPECT and any(ch.isalpha() for ch in text[:200]):
                return DecodedText(text, "utf-16", 0.9)
    return None


# ---------------------------------------------------------------- meta-sniff (doc 03 A1.2)

def _sniff_meta(raw_head: str) -> list[tuple[int, str]]:
    """[(position, raw_charset_name)] из latin-1-раскодированного хедера, по позиции."""
    found: list[tuple[int, str]] = []
    for rx in (META_CHARSET_RE, XML_ENC_RE):
        for m in rx.finditer(raw_head):
            if m.group(1):
                found.append((m.start(), m.group(1)))
    found.sort(key=lambda t: t[0])
    return found


# ---------------------------------------------------------------- ремонт A3

def _try_repair_double(text: str) -> Optional[str]:
    """doc 03 A3: text.encode('cp1252','strict').decode('utf-8') → при ошибке
    encode('latin-1','ignore') и повтор. Принимаем только если plausibility выросла."""
    base = _plausibility(text)
    for enc, errs in (("cp1252", "strict"), ("latin-1", "ignore")):
        try:
            candidate = text.encode(enc, errs).decode("utf-8", "strict")
        except (UnicodeError, LookupError):
            continue
        if _plausibility(candidate) > base and junk_ratio(candidate) <= junk_ratio(text):
            return candidate
    return None


# ---------------------------------------------------------------- финальная нормализация A4

def _normalize_final(text: str, warnings: list[Warning]) -> str:
    text = re.sub(r"\r\n?", "\n", text)
    if "\ufeff" in text or "\x00" in text:
        text = text.replace("\ufeff", "").replace("\x00", "")
    if text.count("\ufffd") > 5:
        warnings.append(Warning("FFFD_PRESENT", "много U+FFFD в декодированном тексте"))
    return text


_CYR_IN_LATIN_RE = re.compile(r"(?<=[A-Za-z])[\u0400-\u04FF]|[\u0400-\u04FF](?=[A-Za-z])")


def _latin_mojibake(text: str) -> bool:
    w = text[:_ANALYSIS_WINDOW]
    cyr = len(CYR_LETTER_RE.findall(w))
    if cyr == 0:
        return False
    glued = len(_CYR_IN_LATIN_RE.findall(w))
    return glued * 2 > cyr


def _near_utf8(data: bytes) -> Optional[str]:
    """utf-8 с единичными битыми байтами → текст с U+FFFD; иначе None.

    «Единичные» — не больше 1 ошибки на 1000 символов (минимум 3) и при этом в документе
    есть настоящие многобайтовые последовательности (иначе это просто однобайтовый текст)."""
    text = data.decode("utf-8", errors="replace")
    bad = text.count("\ufffd")
    if bad == 0:
        return text
    multibyte = sum(1 for ch in text if ord(ch) > 0x7F and ch != "\ufffd")
    if bad <= max(3, len(text) // 1000) and multibyte >= 10 * bad:
        return text
    return None


# ---------------------------------------------------------------- main (doc 03 A1)

def detect_and_decode(data: bytes, http_charset: Optional[str] = None, *,
                      repair_double_encoded: bool = True,
                      default_encodings: tuple[str, ...] = ("utf-8", "windows-1251"),
                      ) -> DecodedText:
    """Байты HTML -> текст с автодетектом. Никогда не бросает на кодировки."""
    warnings: list[Warning] = []
    if data is None or len(data) == 0:
        return DecodedText("", "utf-8", 0.0, False, warnings)

    # A1.1 — BOM (раньше любых объявлений)
    bom_res = _try_bom(data)
    if bom_res is not None:
        bom_res.text = _normalize_final(bom_res.text, bom_res.warnings)
        return bom_res

    # A1.2 — объявления: meta/xml (early <2048 / late), http
    head_text = data[:_HEAD_SNIFF_BYTES].decode("latin-1", "replace")
    unknown_names: set[str] = set()

    meta_early = meta_late = None
    for pos, raw in _sniff_meta(head_text):
        canon = canonical_charset(raw)
        if canon in _UTF16:                  # WHATWG: utf-16 в <meta> без BOM означает utf-8
            canon = "utf-8"
        if canon is None:
            unknown_names.add(raw.lower())
            continue
        if pos < _META_HTML5_POS and meta_early is None:
            meta_early = canon
        elif meta_late is None:
            meta_late = canon

    http_canon, http_raw = charset_from_header(http_charset)
    if http_canon is None and http_raw:
        unknown_names.add(http_raw.lower())

    for raw_name in sorted(unknown_names):
        warnings.append(Warning("UNKNOWN_CHARSET_DECLARED", f"charset={raw_name}"))

    declared_canon = [c for c in (meta_early, http_canon, meta_late) if c]
    primary_declared = declared_canon[0] if declared_canon else None

    # A1.3/A1.4 — очередь кандидатов (unique, порядок сохраняется)
    defaults: list[str] = []
    for d in default_encodings:
        cd = canonical_charset(d) or "utf-8"
        if cd not in defaults:
            defaults.append(cd)
    cands: list[str] = []
    for c in declared_canon + defaults:
        if c not in cands:
            cands.append(c)
    undeclared = primary_declared is None
    if undeclared and "koi8-r" not in cands:
        cands.append("koi8-r")                        # A1.4: KOI8-R — только в без-declared цепочке

    # R1: кандидаты декодируются лениво, по одному (раньше — все сразу, ×N памяти).
    # Порядок и правила выбора прежние; добавлено одно: utf-8 «почти валиден» (единичные
    # битые байты) — берём его с U+FFFD, а не однобайтовую кодировку, которая strict
    # проглотит что угодно и даст кракозябры на всём документе.
    decoded: dict[str, Optional[str]] = {}

    def strict(enc: str) -> Optional[str]:
        if enc not in decoded:
            try:
                decoded[enc] = data.decode(enc)          # errors='strict'
            except (UnicodeError, LookupError):
                decoded[enc] = _near_utf8(data) if enc == "utf-8" else None
        return decoded[enc]

    ok_order = [enc for enc in cands]                    # просмотр в порядке очереди
    chosen = None
    first_ok = None
    for i, enc in enumerate(ok_order):
        t = strict(enc)
        if t is None:
            continue
        if first_ok is None:
            first_ok = (enc, t)
        if gate_ok(t.replace("\ufffd", "") if enc == "utf-8" else t):
            chosen = (i, enc, t)
            break

    if first_ok is None:                              # A1.4 last resort — всегда успешный
        text = data.decode("cp1251", errors="replace")
        encoding_used, confidence = "cp1251", 0.3
        warnings.append(Warning("LOW_CONFIDENCE_ENCODING",
                                "ни один кандидат не декодировался strict; cp1251+replace"))
    elif chosen is None:
        encoding_used, text = first_ok
        confidence = 0.4
        warnings.append(Warning("LOW_CONFIDENCE_ENCODING",
                                "strict-декоды не прошли plausibility-gate; взят первый"))
    else:
        idx, encoding_used, text = chosen
        # доп. правило A2: latin/cp победил по очереди, но utf-8 тоже strict и ru_score выше
        if encoding_used != "utf-8" and cyr_frac(text) > _CYR_FRAC_SWAP \
                and "utf-8" in ok_order[idx + 1:]:
            text_u = strict("utf-8")
            if text_u is not None and ru_score(text_u) > ru_score(text):
                encoding_used, text = "utf-8", text_u
        if primary_declared is not None and encoding_used != primary_declared:
            warnings.append(Warning("CHARSET_MISMATCH_SWAPPED",
                                    f"объявлено {primary_declared}, использовано {encoding_used}"))
            confidence = 0.85
        elif undeclared:
            confidence = 0.9 if encoding_used == "utf-8" else 0.75
        else:
            confidence = 0.95
    # Латиница, прочитанная однобайтовой кириллицей («GrцЯe», «crцme»): кириллические
    # буквы торчат ВНУТРИ латинских слов, а настоящий русский текст идёт целыми словами.
    # Только для необъявленной кодировки — объявленной верим.
    if undeclared and encoding_used in ("cp1251", "koi8-r") and _latin_mojibake(text):
        t1252 = strict("windows-1252")
        if t1252 is not None:
            encoding_used, text = "cp1252", t1252
            warnings[:] = [w for w in warnings if w.code != "LOW_CONFIDENCE_ENCODING"]
            confidence = 0.6
    decoded.clear()
    if encoding_used == "utf-8" and "\ufffd" in text and not any(
            w.code == "FFFD_PRESENT" for w in warnings):
        try:
            data.decode("utf-8")
        except UnicodeError:
            warnings.append(Warning("FFFD_PRESENT", "битые байты utf-8 заменены на U+FFFD"))

    # A3 — ремонт двойной кодировки
    repaired = False
    if repair_double_encoded and text:
        window_len = max(1, min(len(text), _ANALYSIS_WINDOW))
        hits = len(MOJIBAKE_RE.findall(text[:_ANALYSIS_WINDOW]))
        if hits / window_len > _MOJIBAKE_HIT_RATIO:
            fixed = _try_repair_double(text)
            if fixed is not None:
                text = fixed
                repaired = True
                warnings.append(Warning("REPAIRED_DOUBLE_ENCODING",
                                        "починен double-encoded mojibake (utf8→latin1→utf8)"))

    # A4 — финальная нормализация
    text = _normalize_final(text, warnings)
    return DecodedText(text, encoding_used, confidence, repaired, warnings)


__all__ = ["DecodedText", "detect_and_decode", "canonical_charset", "charset_from_header",
           "ru_score", "cyr_frac", "junk_ratio", "gate_ok"]
