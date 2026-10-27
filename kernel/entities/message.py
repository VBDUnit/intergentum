# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`Message` — базовый носитель коммуникации (концепт 010 «Сообщение»; арх 010 §7–§8; навык `data-units` §6).

Поля: автор (`Identifier` активности | `ServiceAuthor` | `None`), метка времени (ставит ядро при укладке в
ленту), мета (`Meta`), упорядоченный список чанков (`ReadWriteList` слоя 006 — наружу только снимок-кортеж
порядка; чанки по ссылке). Наследует `MutableObjectWithSubscribers`: поколение сообщения — его
`change_counter`, тик поднимается по контейнерному ребру к ленте.

Изменяемо только операциями ядра. Модулю сообщение отдаётся живым объектом с методами-операциями
(`append_chunk_atomic`, `replace_content_atomic`, …): каждый — делегат в операцию менеджера активностей
через приватную привязку (`_binding`), которую ядро ставит при укладке в ленту и снимает при удалении;
реализация операции одна — в менеджере, под `KernelLock`, с событиями «перед/после». Сообщение вне ленты
мутировать нельзя (`MessageNotInFeedError`); удалённое из ленты остаётся живым у держателей с флагом
`is_deleted`. Имена методов носят класс операции постфиксом, как функции ядра (вердикт 1.7); чтения
неизменяемых полей — свойства без постфикса.
"""
import dataclasses
import datetime
import enum

from kernel.entities.base import MutableObjectWithSubscribers
from kernel.entities.chunks import Chunk
from kernel.entities.identifiers import Identifier, MessageId
from kernel.entities.lazy_id import lazy_identifier
from kernel.entities.meta import DOOR_MESSAGE, Meta
from sync.collections_rw import ReadWriteList


class MessageNotInFeedError(RuntimeError):
    """Операция над сообщением, которое не лежит в ленте: мутации — только операциями ядра над лентой."""


class ServiceAuthor(enum.Enum):
    """Служебные авторы — сообщения не от активности (арх 010 §7)."""

    STDIN = 'stdin'
    #: Автор выше любой активности и любого мира (канон v26.97): ставит только ядро дверью
    #: `kernel_add_universe_message_atomic`; модуль своим кодом его не подставляет.
    UNIVERSE = 'universe'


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

    __slots__ = ('_id', '_author', '_time', '_meta', '_chunks', '_deleted', '_binding', '_frozen')

    def __init__(self, chunks=(), *, author=None, identifier=None, time=None):
        MutableObjectWithSubscribers.__init__(self)
        if identifier is not None and not isinstance(identifier, MessageId):
            raise TypeError(f'идентификатор сообщения — MessageId, получено {type(identifier).__name__}')
        if time is not None and not isinstance(time, datetime.datetime):
            raise TypeError(f'время сообщения — datetime или None, получено {type(time).__name__}')
        # Идентификатор ленивый (как у чанка): сторона без ядра его не рождает (арх 078 §3.4; ТЗ 1.15ж, пакет 4.3),
        # у ядра он рождается при первом вопросе — самое позднее при входе в ленту.
        object.__setattr__(self, '_id', identifier)
        object.__setattr__(self, '_author', check_author(author))
        # Время ставит ядро при укладке в ленту; восстановленное сообщение (снимок, структурная запись — 1.11а)
        # приходит с прежним временем и при укладке в ленту получает новое, как любое другое.
        object.__setattr__(self, '_time', time)
        label = identifier.value if identifier is not None else f'@{id(self):x}'     # имя замков — для диагностики
        meta = Meta(DOOR_MESSAGE, f'message.meta:{label}')
        object.__setattr__(self, '_meta', meta)
        meta.subscribe(self, container=True)          # мутация меты — мутация сообщения: поколение +1
        chunk_list = ReadWriteList(f'message.chunks:{label}')
        for chunk in chunks:
            chunk_list.append(check_chunk(chunk))
        object.__setattr__(self, '_chunks', chunk_list)
        object.__setattr__(self, '_deleted', False)
        object.__setattr__(self, '_binding', None)
        object.__setattr__(self, '_frozen', True)

    def __setattr__(self, name, value):
        if getattr(self, '_frozen', False) and name not in MutableObjectWithSubscribers.__slots__:
            raise AttributeError(f'поля сообщения закрыты: {name!r} меняется только операциями ядра')
        object.__setattr__(self, name, value)

    # --- чтение ---

    @property
    def id(self):
        return lazy_identifier(self, MessageId.generate)

    @property
    def identifier_generated(self):
        return self._id is not None

    @property
    def _diagnostic_id(self):
        """Идентификатор для текста ошибок и `repr` — без рождения (сторона без ядра)."""
        return self._id.value if self._id is not None else '<без id>'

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

    def chunks_non_atomic(self):
        """Снимок-кортеж порядка чанков на момент (read-замок списка, без замка ядра); чанки — по ссылке."""
        return self._chunks.snapshot()

    def chunk_count_non_atomic(self):
        return self._chunks.size()

    @property
    def activity_id(self):
        """Лента, в которой лежит сообщение, или `None` вне ленты."""
        binding = self._binding
        return binding.activity_id if binding is not None else None

    # --- операции (делегаты в менеджер активностей; реализация одна, там же события и замок ядра) ---

    def _bound(self):
        binding = self._binding
        if binding is None:
            raise MessageNotInFeedError(f'сообщение {self._diagnostic_id} не лежит в ленте: мутации — только через ленту')
        return binding

    def append_chunk_atomic(self, chunk, *, concatenate=False):
        """Добавить чанк в конец; `concatenate=True` — текстовый чанк вливается в последний текстовый (вердикт 1.15б)."""
        binding = self._bound()
        return binding.manager.kernel_append_chunk_atomic(binding.activity_id, self.id, chunk, concatenate=concatenate)

    def concatenate_text_chunks_atomic(self):
        """Склеить соседние текстовые чанки сообщения (`concatenate_text_chunks`); вернуть число ушедших чанков."""
        binding = self._bound()
        return binding.manager.kernel_concatenate_text_chunks_atomic(binding.activity_id, self.id)

    def insert_chunk_at_atomic(self, index, chunk):
        binding = self._bound()
        return binding.manager.kernel_insert_chunk_at_atomic(binding.activity_id, self.id, index, chunk)

    def remove_chunk_atomic(self, index):
        binding = self._bound()
        return binding.manager.kernel_remove_chunk_atomic(binding.activity_id, self.id, index)

    def attach_chunk_by_id_atomic(self, chunk_id, position=None):
        binding = self._bound()
        return binding.manager.kernel_attach_chunk_by_id_atomic(binding.activity_id, self.id, chunk_id, position)

    def replace_content_atomic(self, source_message, meta_mode):
        binding = self._bound()
        return binding.manager.kernel_replace_message_content_atomic(binding.activity_id, self.id, source_message,
                                                                     meta_mode)

    # --- «сравнить поколение и изменить» (ТЗ `TZ_kernel_cas`): первым — ожидаемое поколение этого сообщения;
    # исход — `CasOutcome` (отказ — ничего не тронуто, событий нет) ---

    def cas_append_chunk_atomic(self, expected_generation, chunk, *, concatenate=False):
        binding = self._bound()
        return binding.manager.kernel_cas_append_chunk_atomic(expected_generation, binding.activity_id, self.id, chunk,
                                                              concatenate=concatenate)

    def cas_concatenate_text_chunks_atomic(self, expected_generation):
        binding = self._bound()
        return binding.manager.kernel_cas_concatenate_text_chunks_atomic(expected_generation, binding.activity_id,
                                                                         self.id)

    def cas_insert_chunk_at_atomic(self, expected_generation, index, chunk):
        binding = self._bound()
        return binding.manager.kernel_cas_insert_chunk_at_atomic(expected_generation, binding.activity_id, self.id,
                                                                 index, chunk)

    def cas_remove_chunk_atomic(self, expected_generation, index):
        binding = self._bound()
        return binding.manager.kernel_cas_remove_chunk_atomic(expected_generation, binding.activity_id, self.id, index)

    def cas_attach_chunk_by_id_atomic(self, expected_generation, chunk_id, position=None):
        binding = self._bound()
        return binding.manager.kernel_cas_attach_chunk_by_id_atomic(expected_generation, binding.activity_id, self.id,
                                                                    chunk_id, position)

    def cas_replace_content_atomic(self, expected_generation, source_message, meta_mode):
        binding = self._bound()
        return binding.manager.kernel_cas_replace_message_content_atomic(expected_generation, binding.activity_id,
                                                                         self.id, source_message, meta_mode)

    def cas_remove_atomic(self, expected_generation):
        """Убрать себя из ленты, если поколение сообщения не менялось (вердикт В3: «если лента не менялась» —
        у ленты, `feed.cas_remove_message_atomic`)."""
        binding = self._bound()
        return binding.manager.kernel_cas_remove_unchanged_message_atomic(expected_generation, binding.activity_id,
                                                                          self.id)

    def compare_exchange_content_atomic(self, new_chunks, comparand_chunks, *, comparison=None):
        """«Сравнить и заменить» чанки; `comparison=None` — сравнение по умолчанию (всё, кроме тождества)."""
        binding = self._bound()
        return binding.manager.kernel_compare_exchange_message_content_atomic(binding.activity_id, self.id, new_chunks,
                                                                              comparand_chunks, comparison=comparison)

    def compare_exchange_content_and_meta_atomic(self, new_chunks, comparand_chunks, new_meta, comparand_meta, *,
                                                 comparison=None):
        binding = self._bound()
        return binding.manager.kernel_compare_exchange_message_content_and_meta_atomic(
            binding.activity_id, self.id, new_chunks, comparand_chunks, new_meta, comparand_meta, comparison=comparison)

    def exchange_content_atomic(self, new_chunks):
        binding = self._bound()
        return binding.manager.kernel_exchange_message_content_atomic(binding.activity_id, self.id, new_chunks)

    def exchange_content_and_meta_atomic(self, new_chunks, new_meta):
        binding = self._bound()
        return binding.manager.kernel_exchange_message_content_and_meta_atomic(binding.activity_id, self.id,
                                                                               new_chunks, new_meta)

    def remove_atomic(self):
        """Убрать себя из ленты; объект остаётся живым у держателей с флагом `is_deleted`."""
        binding = self._bound()
        return binding.manager.kernel_remove_message_atomic(binding.activity_id, self.id)

    def generation_atomic(self):
        """Поколение сообщения — ожидание для его CAS-методов."""
        binding = self._bound()
        return binding.manager.kernel_get_message_generation_atomic(binding.activity_id, self.id)

    def __repr__(self):
        return f'Message({self._diagnostic_id}, chunks={self._chunks.size()}{", deleted" if self._deleted else ""})'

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
            raise IndexError(f'в сообщении {self._diagnostic_id} нет чанка с индексом {index}')
        self.notify_change()
        return chunk

    def _replace_chunk_at(self, index, chunk):
        if not self._chunks.try_replace_at(index, check_chunk(chunk)):
            raise IndexError(f'в сообщении {self._diagnostic_id} нет чанка с индексом {index}')

    def _replace_chunks(self, chunks):
        self._chunks.clear()
        for chunk in chunks:
            self._chunks.append(check_chunk(chunk))
        self.notify_change()

    def _mark_deleted(self):
        self._set('_deleted', True)

    def _bind(self, binding):
        self._set('_binding', binding)
        self._meta._bind(binding)

    def _unbind(self):
        self._set('_binding', None)
        self._meta._unbind()


@dataclasses.dataclass(frozen=True, slots=True)
class ChunkStub:
    """Заглушка бинарного чанка в облегчённом снимке: идентификатор, видимая форма, размер (подмена, не ссылка)."""

    id: Identifier
    visible_name: str
    size: int
    type_hint: str | None
    extension: str


@dataclasses.dataclass(frozen=True, slots=True)
class MessageSnapshot:
    """Снимок сообщения по постулату снимков: копия меты, чанки как есть (или заглушки), поколение на момент."""

    id: Identifier
    author: Identifier | ServiceAuthor | None
    time: datetime.datetime | None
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
