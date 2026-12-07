# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Классификация источника (арх, справблок §1; ТЗ §3.2) — что решается по форме строки, без внешнего мира.

Порядок канона: `camera[:id]` → камера; схема `…://` → адрес; полный ID или голое видимое имя чанка беседы → вложение; существующий
путь → файл или папка (это решает модуль файлов дочерними тулами — `fanout.py`); путь не существует, а его последнее
имя — видимое имя вложения → вложение; явный путь (`/`, `./`, `../`, `~`, `C:` с обратной косой, обратная косая, косая при первом куске
без признаков домена) → «файла нет», в поиск НЕ уходит (решение владельца 03.11); строка «похожа на домен» без
пробелов → адрес `https://`; иначе (обычная фраза) → поиск.

Вложение ищется дверями ядра по полному ID или видимому имени чанка — так же, как подмена аргументов-вложений
распознавателем и `open_attachment`: лента вызывающего, затем предки в пределах комнаты; ближайший."""
import re

from kernel.entities.chunks import TextChunk, binary_attachment_reference_value
from kernel.entities.predicates import ID_STARTS_WITH, MessagePredicate, SearchOptions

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
    if binary_attachment_reference_value(source) is not None:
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


def find_inline(ctx, activity, name, *, text_id=None):
    """Чанк беседы с видимым именем `name` в области родословной вызывающего — или `None`. `activity` — своя
    инструментальная активность: вызывающий — её эмиттер. Поиск — восходящий поиск ядра
    (`kernel_find_message_ascending_atomic`: лента вызывающего, затем предки в пределах комнаты; ближайший)."""
    if not name or has_path_separator(name) or activity.emitter_id is None:
        return None
    predicate = MessagePredicate(chunk_name=name, chunk_id_condition=ID_STARTS_WITH, chunk_id_value=text_id)
    found = ctx.kernel_find_message_ascending_atomic(activity.emitter_id, predicate, SearchOptions())
    chunk = predicate.matching_chunk(found[1]) if found is not None else None
    if text_id is None or isinstance(chunk, TextChunk) and chunk.id.value == text_id:
        return chunk
    return None
