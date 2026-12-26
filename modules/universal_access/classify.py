# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Классификация источника (арх, справблок §1; ТЗ §3.2) — что решается по форме строки, без внешнего мира.

Полная ссылка адресует объект в доступной ленте. Короткое совпадение даёт подсказки.
Явные пути остаются путями. Отсутствие файла не разрешает искать его в сети или подставлять вложение.
Разрешение источников и порядок действий — в fanout.py."""
import re

from kernel.entities.chunks import attachment_reference_value

KIND_URL = 'url'
KIND_SEARCH = 'web_search'
KIND_FILE = 'file'
KIND_DIRECTORY = 'directory'
KIND_CAMERA = 'camera'
KIND_INLINE = 'inline'
#: Вид, который форма строки ещё не решила: существует ли путь, скажет модуль файлов.
KIND_PATH = 'path'
#: Вид не определён (источник отвергнут до классификации — длиннее потолка): в меты происхождения не идёт.
KIND_UNKNOWN = '?'

CAMERA = 'camera'
SOURCE_SEPARATOR = ';'
HTTPS = 'https://'
PATH_SEPARATORS = ('/', '\\')
#: Схема адреса (RFC 3986 §3.1): буква, затем буквы, цифры, «+», «-», «.»; за ней «://».
_SCHEME = re.compile(r'[A-Za-z][A-Za-z0-9+.\-]*://')
#: «Похоже на домен» (эвристика канона `looks_like_url`: точка и TLD, без пробелов): метки по RFC 1035 (буквы, цифры,
#: дефис внутри, до 63 знаков), TLD — буквы 2–63 (RFC 1034 §3.5), необязательный порт и хвост адреса.
_DOMAIN = re.compile(r'(?:[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}(?::[0-9]{1,5})?'
                     r'(?:[/?#][^\s]*)?')


def split_sources(text):
    """Аргумент `sources` → источники по порядку: через `;`, без пробелов по краям, пустые — мимо."""
    return [piece.strip() for piece in (text or '').split(SOURCE_SEPARATOR) if piece.strip()]


def by_form(source):
    """Вид по одной форме строки: камера, адрес и ссылка на вложение — сразу; остальное — `KIND_PATH` (решат файлы и вложения)."""
    if source.casefold() == CAMERA or source.casefold().startswith(CAMERA + ':'):
        return KIND_CAMERA
    if _SCHEME.match(source):
        return KIND_URL
    if attachment_reference_value(source) is not None:
        return KIND_INLINE
    return KIND_PATH


def has_path_separator(source):
    return any(separator in source for separator in PATH_SEPARATORS)


def basename(source):
    """Последнее имя пути (после последнего `/` или `\\`)."""
    cut = max(source.rfind(separator) for separator in PATH_SEPARATORS)
    return source[cut + 1:]


#: Явный признак пути (решение владельца 03.11): корень `/`, `./`, `../`, домашняя `~`, буква диска `C:\` / `C:/`.
_EXPLICIT_PATH = re.compile(r'(?:/|\./|\.\./|~|[A-Za-z]:[\\/])')


def looks_like_path(source):
    """Строка — путь, а не адрес и не запрос (решение владельца 03.11: локальный путь в поиск не уходит никогда):
    явный признак пути, обратная косая, или косая черта при первом куске без признаков домена (`docs/a.txt`)."""
    if _EXPLICIT_PATH.match(source) or '\\' in source:
        return True
    return '/' in source and not looks_like_domain(source)


def looks_like_domain(source):
    """Строка без пробелов, похожая на адрес без схемы (`example.com`, `docs.python.org/3/`)."""
    return _DOMAIN.fullmatch(source) is not None


def as_url(source):
    return HTTPS + source
