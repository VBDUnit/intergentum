# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Классификация источника (арх, справблок §1; ТЗ §3.2) — что решается по форме строки, без внешнего мира.

Порядок канона: `camera[:id]` → камера; схема `…://` → адрес; голое видимое имя чанка беседы → вложение; существующий
путь → файл или папка (это решает модуль файлов дочерними тулами — `fanout.py`); путь не существует, а его последнее
имя — видимое имя вложения → вложение; явный путь (`/`, `./`, `../`, `~`, `C:` с обратной косой, обратная косая, косая при первом куске
без признаков домена) → «файла нет», в поиск НЕ уходит (решение владельца 03.11); строка «похожа на домен» без
пробелов → адрес `https://`; иначе (обычная фраза) → поиск.

Вложение ищется по канону области родословной вызывающего (тот же канон, что у подмены аргументов-вложений
распознавателем и у `open_attachment`): лента вызывающего, затем его эмиттер и выше, в пределах комнаты; ближайший —
свежие сообщения раньше старых, нижняя лента раньше верхней; имя сравнивается целиком, побайтно."""
import re

from kernel.entities.activity import RoomActivity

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
    """Вид по одной форме строки: камера, адрес — сразу; остальное — `KIND_PATH` (решат файлы и вложения)."""
    if source.casefold() == CAMERA or source.casefold().startswith(CAMERA + ':'):
        return KIND_CAMERA
    if _SCHEME.match(source):
        return KIND_URL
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


# CANON-QUESTION: ТЗ §3.2 велит читать вложение через лентовую точку `/mnt/feed/<имя>` тулом `read_binary_file`, но
# `/mnt/feed` ребёнка — лента его эмиттера (этого тула), не беседы агента; здесь — канон области родословной
# (справблок §1), как у распознавателя и `open_attachment`. Отчёт захода, «Вопросы архитектору».
def find_inline(ctx, activity, name):
    """Чанк беседы с видимым именем `name` в области родословной вызывающего — или `None`. `activity` — своя
    инструментальная активность: вызывающий — её эмиттер."""
    if not name or has_path_separator(name):
        return None
    room = activity.room_id
    current = ctx.kernel_find_activity_atomic(activity.emitter_id) if activity.emitter_id is not None else None
    while current is not None and not isinstance(current, RoomActivity) and current.room_id == room:
        for message in reversed(ctx.kernel_get_feed_snapshot_non_atomic(current.id).messages):
            for chunk in message.chunks:
                if chunk.visible_name == name:
                    return chunk
        if current.is_root or current.emitter_id is None:
            break
        current = ctx.kernel_find_activity_atomic(current.emitter_id)
    return None
