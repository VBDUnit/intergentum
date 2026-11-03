# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""_patterns — все regex-литералы библиотеки (слой L4, doc 01 §1; doc 03 §A).

Только stdlib. Всё прекомпилировано здесь; модули верхних слоёв не держат своих
«магических» регуляркок. Регулярки для codegen-пути doc 06 (srcset) и скоринга
doc 04 добавятся на своих milestones — файл растёт только константами.
"""
from __future__ import annotations

import re

# ---------------------------------------------------------------- encoding (docs/03 §A1.2)

# <meta ... charset=...>; ленивый квантиifier в пределах 80 символов, как в доке.
META_CHARSET_RE = re.compile(
    r"""(?i)<\s*meta[^>]{0,80}?charset\s*=\s*["']?\s*([a-z0-9_:.\-]+)""")

# XML declaration (XHTML): <?xml ... encoding="..." ?>
XML_ENC_RE = re.compile(
    r"""<\?xml[^>]*encoding\s*=\s*["']([a-zA-Z0-9_:\-]+)""")

# charset из HTTP-заголовка («charset=...» внутри Content-Type или голое имя).
CHARSET_PARAM_RE = re.compile(r"""(?i)charset\s*=\s*["']?([a-zA-Z0-9_:.\-]+)""")

# ---------------------------------------------------------------- plausibility (docs/03 §A2)

CYR_LETTER_RE = re.compile(r"[\u0400-\u04FF]")

# Частотные RU-служебные слова (~40, doc 03 A2). Совпадения считаются как отдельные слова.
_RU_FUNCTION_WORDS = (
    "и", "в", "во", "не", "что", "он", "на", "я", "с", "со", "того", "как", "но",
    "бы", "все", "всё", "его", "её", "мы", "при", "это", "вы", "из", "их", "был",
    "для", "много", "может", "тогда", "еще", "ещё", "уже", "когда", "где", "если",
    "чем", "всего", "также", "чтобы", "тебя", "меня", "него", "нам", "вас", "них",
    "неё", "нас", "этом", "этой", "или", "а", "же", "ну", "да",
)
RU_FUNCTION_RE = re.compile(
    r"(?iu)\b(?:" + "|".join(sorted(_RU_FUNCTION_WORDS, key=len, reverse=True)) + r")\b")

# Мусорные символы классического mojibake (EN-gate doc 03 A2 и общий подозрительный шум).
# ВАЖНО: обычных пробелов/букв тут быть не должно — только «подозрительные» кодовые точки.
JUNK_MOJIBAKE_CHARS = "\ufffdÂÃÄÅÐÑâãðñ½¾€¬¦‡‹›‚„˜™"
JUNK_COUNTER_RE = re.compile("[" + re.escape(JUNK_MOJIBAKE_CHARS) + "]")

# ---------------------------------------------------------------- repair double-encoded (docs/03 §A3)

MOJIBAKE_RE = re.compile(
    "[Ðð][\u0080-\u00BF\u20AC]|Ã[\u0080-\u00BF©]|Â[\u0080-\u00A0]â|ï»¿")

# ---------------------------------------------------------------- extraction (docs/04 §1, §4)

# RU/EN слова (doc 04 §1): дословно из спеки.
EXTRACT_WORD_RE = re.compile(r"[0-9A-Za-z\u0400-\u04FF]+(?:['\u2019\-][A-Za-z\u0400-\u04FF]+)*")

# Токенизация строки сигнала id+classes (doc 04 §4): разделители whitespace и -_/\\:..
SIGNAL_TOKEN_SPLIT_RE = re.compile(r"[\s\-_/\\:.]+")

# Класс/ID сигналы (doc 04 §4) — regex-литералы дословно из спеки. Строка сигнала S
# предварительно lowercased, поэтому флаги не нужны; RU-\w* работает по unicode.
POSITIVE_CLASS_PATTERNS = [re.compile(p) for p in (
    r"^art(icle|ikel|ikl)?$", r"^body$", r"^content$", r"^entry(-?text)?$", r"^main$",
    r"^post(s|-body)?$", r"^story$", r"^(page-)?text$", r"^inner$", r"^copy$",
    r"^(article|post|entry)-(content|body|text)$", r"^материал(ы?)?$", r"^стать(я|и|е)$",
    r"^текст$|^контент$", r"^публикац\w*$", r"^запис(ь|и)\w*$",
)]

# NEG-сигналы сравниваются с ТОКЕНАМИ id/class (разделители - _ / \\ : . и пробел), целиком:
# подстрочный поиск давал ложные срабатывания — «ad» в lead/thread/download, «search» в
# research, «share» в shared, «header» в entry-header (заголовок статьи в WordPress).
# Длинные характерные корни допускают хвост (\w*): commentlist, sidebarwidget, adverts.
NEG_STRONG_PATTERNS = [re.compile(p) for p in (
    r"comment\w*", r"disqus\w*", r"ads?", r"adv", r"adsbygoogle", r"advert\w*", r"adfox\w*",
    r"banners?", r"popups?", r"modal", r"related\w*", r"outbrain\w*", r"taboola\w*",
    r"share|shares|sharing|sharebar|sharethis|shareaholic", r"social\w*",
    r"subscri(be|ption)\w*", r"newsletter\w*", r"sidebar\w*", r"menu|menus|megamenu",
    r"nav|navbar|navigation|navi", r"footer", r"header", r"breadcrumbs?", r"pagination|pager",
    r"search|searchbar|searchform|searchbox", r"cookies?|cookiebar|consent", r"promo\w*",
    r"partners?", r"партн[её]р\w*", r"реклам\w*", r"бан+ер\w*", r"коммент\w*", r"подписк\w*",
    r"рассылк\w*", r"похож\w*", r"читай\w*", r"голосов\w*", r"опрос\w*", r"соцсет\w*",
    r"меню", r"навиг\w*", r"подвал", r"шапка",
)]
# Исключения по контексту токенов (сейчас нет). Шапка статьи с заголовком внутри
# (entry-header WordPress, presenter__header Хабра) выбрасывается БЕЗ своего h1/h2 —
# см. _extract._drop_keeping_heading.
NEG_CONTEXT_EXEMPT: dict[str, set] = {}

NEG_MILD_PATTERNS = [re.compile(p) for p in (
    r"labels?", r"toggle\w*", r"collapse\w*", r"preview", r"readmore", r"tags?|tagcloud",
    r"meta", r"col", r"widgets?", r"мелк\w*", r"сноск\w*",
)]

# Ширина картинки для ALWAYS_KEEP_IF_CONTENT (doc 04 §6.3 / doc 06 §2): srcset "…Nw".
SRCSET_WIDTH_RE = re.compile(r"(\d+)\s*w")
# Подсказка размера в имени файла: "-WxH-" / "_WxH." (doc 06 §2).
IMG_FILENAME_SIZE_RE = re.compile(r"(?:^|[-_./])(\d{3,5})x(\d{1,5})(?=[.\-_]|$)")

# Пагинация рядом с root (doc 04 §10): ссылки ?page=2 / ?p=N / /N/ — дословно из спеки.
PAGINATION_LINK_RE = re.compile(r"\?page=2|\?p=[0-9]|/2/")

# ---------------------------------------------------------------- meta (docs/07)

# Разделители <title> RU-практика (doc 07 §3): «Заголовок — Хабр», «Текст | Новости сайта».
TITLE_SEPARATORS_RE = re.compile(r"[-–—|•·»>]")

# Даты (doc 07 §4). ISO: YYYY-MM-DD (+опц. время T/пробел HH:MM[:SS]).
DATE_ISO_RE = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{1,2}):(\d{1,2})(?::(\d{1,2}))?)?")

# DD.MM.YYYY (RU домен) — разделители . / -.
DATE_DMY_RE = re.compile(r"(\d{1,2})[./](\d{1,2})[./](\d{4})")

# Таблица месяцев RU с падежами (родительный: «31 августа») → номер месяца.
RU_MONTHS: dict[str, int] = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6,
    "июля": 7, "августа": 8, "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
}

# «18 апреля 2025» (RU-месяц с падежом + год).
DATE_RU_MONTH_RE = re.compile(
    r"(\d{1,2})\s+(" + "|".join(RU_MONTHS) + r")\s+(\d{4})", re.IGNORECASE)

# URL-паттерн даты (doc 07 §4 п.3): /2025/07/24/ или ?2025-07 — низкий приоритет (§1 п.5).
DATE_URL_RE = re.compile(r"(?:^|/)(20\d{2})[/-](\d{1,2})(?:[/-](\d{1,2}))?(?:$|[/.])")

# ---------------------------------------------------------------- general / util

WS_RE = re.compile(r"\s+")
TRUNC_MARK = "\u2026"  # «…» для dump() (doc 02 §1) и обрезки meta-extras.

__all__ = [
    "META_CHARSET_RE", "XML_ENC_RE", "CHARSET_PARAM_RE",
    "CYR_LETTER_RE", "RU_FUNCTION_RE", "JUNK_MOJIBAKE_CHARS", "JUNK_COUNTER_RE",
    "MOJIBAKE_RE", "WS_RE", "TRUNC_MARK",
    # extraction (docs/04)
    "EXTRACT_WORD_RE", "SIGNAL_TOKEN_SPLIT_RE",
    "POSITIVE_CLASS_PATTERNS", "NEG_STRONG_PATTERNS", "NEG_MILD_PATTERNS",
    "SRCSET_WIDTH_RE", "IMG_FILENAME_SIZE_RE", "PAGINATION_LINK_RE",
    # meta (docs/07)
    "TITLE_SEPARATORS_RE", "DATE_ISO_RE", "DATE_DMY_RE", "RU_MONTHS",
    "DATE_RU_MONTH_RE", "DATE_URL_RE",
]
