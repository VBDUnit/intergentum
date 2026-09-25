# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`Message` — базовый носитель коммуникации (концепт 010 «Сообщение»; арх 010 §7–§8; навык `data-units` §6).

Поля: автор (`Identifier` активности | `ServiceAuthor` | `None`), метка времени (ставит ядро при укладке в
ленту), мета (`Meta`), упорядоченный список чанков (`ReadWriteList` слоя 006 — наружу только снимок-кортеж
порядка; чанки по ссылке). Наследует `MutableObjectWithSubscribers`: поколение сообщения — его
`change_counter`, тик поднимается по контейнерному ребру к ленте.

Изменяемо только операциями ядра: методы мутации закрыты (`_append_chunk`, `_insert_chunk`, …) и зовутся
менеджером активностей под `KernelLock` с событиями «перед/после». Сообщение, удалённое из ленты, остаётся
живым у держателей ссылки с флагом `is_deleted`.
"""
import dataclasses
import enum

from kernel.entities.base import MutableObjectWithSubscribers
from kernel.entities.chunks import Chunk
from kernel.entities.identifiers import Identifier, MessageId
from kernel.entities.meta import Meta
from sync.collections_rw import ReadWriteList


class ServiceAuthor(enum.Enum):
    """Служебные авторы — сообщения не от активности (арх 010 §7)."""

    STDIN = 'stdin'


def check_author(author):
    if author is None or isinstance(author, (Identifier, ServiceAuthor)):
        return author
    raise TypeError(f'автор сообщения — Identifier активности, ServiceAuthor или None, получено {type(author).__name__}')


def check_chunk(chunk):
    if not isinstance(chunk, Chunk):
        raise TypeError(f'чанк сообщения — TextChunk или BinaryChunk, получено {type(chunk).__name__}')
    return chunk


class Message(MutableObjectWithSubscribers):
    """Живой объект: поля закрыты, мутации — только операциями ядра."""

    __slots__ = ('_id', '_author', '_time', '_meta', '_chunks', '_deleted', '_frozen')

    def __init__(self, chunks=(), *, author=None, identifier=None):
        MutableObjectWithSubscribers.__init__(self)
        if identifier is not None and not isinstance(identifier, MessageId):
            raise TypeError(f'идентификатор сообщения — MessageId, получено {type(identifier).__name__}')
        object.__setattr__(self, '_id', identifier if identifier is not None else MessageId.generate())
        object.__setattr__(self, '_author', check_author(author))
        object.__setattr__(self, '_time', None)
        meta = Meta(f'message.meta:{self._id.value}')
        object.__setattr__(self, '_meta', meta)
        meta.subscribe(self, container=True)          # мутация меты — мутация сообщения: поколение +1
        chunk_list = ReadWriteList(f'message.chunks:{self._id.value}')
        for chunk in chunks:
            chunk_list.append(check_chunk(chunk))
        object.__setattr__(self, '_chunks', chunk_list)
        object.__setattr__(self, '_deleted', False)
        object.__setattr__(self, '_frozen', True)

    def __setattr__(self, name, value):
        if getattr(self, '_frozen', False) and name not in MutableObjectWithSubscribers.__slots__:
            raise AttributeError(f'поля сообщения закрыты: {name!r} меняется только операциями ядра')
        object.__setattr__(self, name, value)

    # --- чтение ---

    @property
    def id(self):
        return self._id

    @property
    def author(self):
        return self._author

    @property
    def time(self):
        return self._time

    @property
    def meta(self):
        return self._meta

    @property
    def is_deleted(self):
        return self._deleted

    def chunks(self):
        """Снимок-кортеж порядка чанков на момент; сами чанки — по ссылке (неизменяемы)."""
        return self._chunks.snapshot()

    def chunk_count(self):
        return self._chunks.size()

    def __repr__(self):
        return f'Message({self._id.value}, chunks={self._chunks.size()}{", deleted" if self._deleted else ""})'

    # --- мутации: только менеджер активностей под KernelLock ---

    def _set(self, name, value):
        object.__setattr__(self, name, value)

    def _stamp(self, author, time):
        if self._author is None and author is not None:
            self._set('_author', check_author(author))
        self._set('_time', time)

    def _append_chunk(self, chunk):
        self._chunks.append(check_chunk(chunk))
        self.notify_change()

    def _insert_chunk(self, index, chunk):
        self._chunks.insert(index, check_chunk(chunk))
        self.notify_change()

    def _remove_chunk(self, index):
        found, chunk = self._chunks.try_remove_at(index)
        if not found:
            raise IndexError(f'в сообщении {self._id.value} нет чанка с индексом {index}')
        self.notify_change()
        return chunk

    def _replace_chunk_at(self, index, chunk):
        if not self._chunks.try_replace_at(index, check_chunk(chunk)):
            raise IndexError(f'в сообщении {self._id.value} нет чанка с индексом {index}')

    def _replace_chunks(self, chunks):
        self._chunks.clear()
        for chunk in chunks:
            self._chunks.append(check_chunk(chunk))
        self.notify_change()

    def _mark_deleted(self):
        self._set('_deleted', True)


@dataclasses.dataclass(frozen=True, slots=True)
class ChunkStub:
    """Заглушка бинарного чанка в облегчённом снимке: идентификатор, видимая форма, размер (подмена, не ссылка)."""

    id: object
    visible_name: str
    size: int
    type_hint: str | None
    extension: str


@dataclasses.dataclass(frozen=True, slots=True)
class MessageSnapshot:
    """Снимок сообщения по постулату снимков: копия меты, чанки как есть (или заглушки), поколение на момент."""

    id: object
    author: object
    time: object
    meta: tuple                 # ((MetaKey, значение), …) — видимые вызывающему пары
    chunks: tuple
    generation: int
    deleted: bool

    def as_tuple(self):
        """Структура кортежей без живых объектов (сериализация — заход 1.7а)."""
        author = self.author
        if isinstance(author, ServiceAuthor):
            author = author.value
        return (self.id, author, self.time, tuple((key.area, key.name, key.owner, value) for key, value in self.meta),
                tuple(_chunk_tuple(chunk) for chunk in self.chunks), self.generation, self.deleted)


def _chunk_tuple(chunk):
    if isinstance(chunk, ChunkStub):
        return ('stub', chunk.id, chunk.visible_name, chunk.size, chunk.type_hint, chunk.extension)
    text = getattr(chunk, 'text', None)
    if text is not None:
        return ('text', chunk.id, chunk.type_hint, chunk.extension, text)
    return ('binary', chunk.id, chunk.type_hint, chunk.extension, chunk.size)
