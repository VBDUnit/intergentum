# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Контексты одной передачи: укладка (`PackContext`) и восстановление с ядром (`KernelUnpackContext`) и без
(`DetachedUnpackContext`) — заход 1.11а, `design_structural_serialization.md` §3.2, §3.4, §3.6.

Контекст укладки держит режимы, реестр дедупликации «знак тела → номер записи тела», накопленные записи тел и
удержание файлов тел менеджера блоков. Порядок строг: удержание берётся ДО первого вопроса к чанку о
расположении тела — иначе файл, на который укладка выдаст ссылку, могут снять между вопросом и записью.
Удержание отпускает вызывающий, когда другая сторона отчиталась о чтении или умерла.

Контекст восстановления хранит записи тел, которыми его накормили (ссылка без тела — ошибка), и даёт видам
фабрики сущностей: с ядром — функции ядра (чанк из байт, чанк-ссылка из чужого файла со сверкой привезённого
отпечатка; собственный файл другого ядра — отказ), без ядра — чанки стороны без ядра.
"""
import collections

from kernel.action_context import current_identity
from kernel.blocks.model import PLACEMENT_FOREIGN_FILE, PLACEMENT_IN_MEMORY, PLACEMENT_OWN_FILE
from kernel.entities.chunks import BinaryChunk, DetachedBinaryChunk, TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import Meta
from kernel.serialization.record import Record
from kernel.serialization.structural import kinds, values
from kernel.serialization.structural.detached import FileBody
from kernel.serialization.structural.kinds import (BODY_PAYLOAD_BYTES, FILE_FOREIGN, FILE_OWN, LABEL_BODY,
                                                   FileReference)
from kernel.serialization.structural.modes import BODY_FILE_REF, PackModes
from kernel.serialization.structural.registry import (DanglingBodyError, ForeignFileChangedError,
                                                      ForeignOwnFileError, PackNeedsAsyncError, StructureError,
                                                      kind_of)

#: Итог укладки: записи тел (потребитель кладёт их ДО записей, которые на них ссылаются) и удержание или `None`.
PackResult = collections.namedtuple('PackResult', 'bodies hold_id')
#: План тела одного чанка: `reference` — ссылка на файл либо `None` (тело байтами).
BodyPlan = collections.namedtuple('BodyPlan', 'reference')


class PackContext:
    """Одна передача: режимы, дедупликация тел, удержание. Методы носят класс операции в имени."""

    def __init__(self, modes, kernel=None):
        if not isinstance(modes, PackModes):
            raise TypeError(f'режимы укладки — PackModes, получено {type(modes).__name__}')
        self._modes = modes
        self._kernel = kernel
        if modes.file_ref_threshold is not None:
            self._threshold = modes.file_ref_threshold
        elif kernel is not None:
            self._threshold = kernel.settings.structural_file_ref_threshold
        else:
            self._threshold = 0
        self._bodies = []
        self._numbers = {}
        self._hold_id = None
        self._own_file_refs = 0
        self._finished = False

    @property
    def modes(self):
        return self._modes

    @property
    def kernel(self):
        return self._kernel

    @property
    def file_ref_threshold(self):
        return self._threshold

    @property
    def hold_id(self):
        return self._hold_id

    # --- укладка ---

    def pack_meta_non_atomic(self, meta):
        return kinds.pack_meta(meta, self)

    def pack_text_chunk_non_atomic(self, chunk):
        return kinds.pack_text_chunk(chunk, self)

    def pack_chunk_non_atomic(self, chunk):
        """Текст, тело в памяти или ссылка — синхронно; тело из файла байтами — `PackNeedsAsyncError`."""
        self._check_open()
        return kinds.pack_chunk(chunk, self)

    async def pack_chunk_async(self, chunk):
        self._check_open()
        return await kinds.pack_chunk_async(chunk, self)

    def pack_message_non_atomic(self, message):
        self._check_open()
        return kinds.pack_message(message, self)

    async def pack_message_async(self, message):
        self._check_open()
        return await kinds.pack_message_async(message, self)

    def pack_value_non_atomic(self, value):
        """Значение любой формы и вложенности (словари, списки, кортежи, множества, записи; внутри — чанки,
        сообщения, мета): та же форма, сущности — записями по режимам контекста. Кольцо ссылок —
        `ValueCycleError`, чужой тип — `UnsupportedValueError`, тело из файла байтами — `PackNeedsAsyncError`."""
        self._check_open()
        return values.pack_value(value, self)

    async def pack_value_async(self, value):
        self._check_open()
        return await values.pack_value_async(value, self)

    def finish_non_atomic(self):
        """Закрыть контекст: записи тел и удержание — вызывающему; он отпускает удержание сам. Удержание, под
        которым ни одной ссылки на собственный файл так и не вышло (все тела оказались в памяти или меньше порога),
        отпускается здесь: вызывающему нечего охранять."""
        self._finished = True
        hold_id = self._hold_id
        if hold_id is not None and not self._own_file_refs:
            self._kernel.blocks.kernel_release_swap_files_atomic(hold_id)
            self._hold_id = hold_id = None
        return PackResult(tuple(self._bodies), hold_id)

    def _check_open(self):
        if self._finished:
            raise StructureError('контекст укладки закрыт: finish_non_atomic уже вызван')

    # --- служба для видов ---

    def _ensure_hold(self):
        """Удержание файлов тел — один раз на контекст, ДО первого вопроса о расположении тела."""
        if self._hold_id is None and self._kernel is not None and self._modes.own_file_body == BODY_FILE_REF:
            self._hold_id = self._kernel.blocks.kernel_hold_swap_files_atomic()

    def plan_body(self, chunk):
        """Форма тела чанка по режимам: в памяти — байтами; в файле — ссылкой, если режим разрешает и тело не меньше
        порога, иначе байтами. Удержание берётся до обращения к расположению (порядок — записка §3.4)."""
        self._ensure_hold()
        location = chunk.body_location_atomic()
        if location.placement == PLACEMENT_IN_MEMORY:
            return BodyPlan(None)
        if location.placement == PLACEMENT_OWN_FILE:
            form, kind = self._modes.own_file_body, FILE_OWN
        elif location.placement == PLACEMENT_FOREIGN_FILE:
            form, kind = self._modes.foreign_file_body, FILE_FOREIGN
        else:
            raise StructureError(f'расположение тела {location.placement!r} неизвестно')
        if form != BODY_FILE_REF or location.size < self._threshold:
            return BodyPlan(None)
        if kind == FILE_OWN:
            self._own_file_refs += 1
        size, mtime_ns = location.fingerprint
        return BodyPlan(FileReference(kind, location.path, size, mtime_ns, location.hashes, location.hash_chunk_size))

    def body_known(self, token):
        return token in self._numbers

    def body_number(self, token, payload_kind, payload):
        """Номер записи тела для знака тела: первое вхождение рождает запись, остальные — тот же номер."""
        number = self._numbers.get(token)
        if number is None:
            number = len(self._bodies) + 1
            self._numbers[token] = number
            self._bodies.append(Record(LABEL_BODY, (kinds.VERSION, number, payload_kind, payload)))
        return number


class _UnpackContext:
    """Общее у получателей с ядром и без: записи тел, выбор вида по записи, восстановление."""

    def __init__(self):
        self._bodies = {}

    def feed_body_non_atomic(self, record):
        """Зарегистрировать запись тела; записи тел обязаны приходить раньше ссылок на них."""
        if not isinstance(record, Record) or record.label != LABEL_BODY:
            raise StructureError('кормить контекст восстановления можно только записями тел')
        number, payload_kind, payload = kind_of(record).unpack(record, self)
        self._bodies[number] = (payload_kind, payload)

    def body(self, number, chunk_name):
        found = self._bodies.get(number)
        if found is None:
            raise DanglingBodyError(f'чанк {chunk_name} ссылается на запись тела №{number}, которой получатель не видел '
                                    f'(записи тел идут раньше ссылок)')
        return found

    def unpack_non_atomic(self, record):
        """Запись → сущность без ввода-вывода; нужен файл — `PackNeedsAsyncError`."""
        if not isinstance(record, Record):
            raise TypeError(f'восстанавливается запись (Record), получено {type(record).__name__}')
        return kind_of(record).unpack(record, self)

    async def unpack_async(self, record):
        if not isinstance(record, Record):
            raise TypeError(f'восстанавливается запись (Record), получено {type(record).__name__}')
        kind = kind_of(record)
        if kind.unpack_async is not None:
            return await kind.unpack_async(record, self)
        return kind.unpack(record, self)

    def unpack_value_non_atomic(self, value):
        """Значение любой формы с записями зарегистрированных видов внутри → та же форма с живыми сущностями;
        прочие записи — данные. Кольцо — `ValueCycleError`, чужой тип — `UnsupportedValueError`."""
        return values.unpack_value(value, self)

    async def unpack_value_async(self, value):
        return await values.unpack_value_async(value, self)

    # --- фабрики для видов ---

    @staticmethod
    def new_meta():
        return Meta()

    @staticmethod
    def make_text_chunk(text, hint, extension, identifier):
        return TextChunk(text, type_hint=hint, extension=extension, identifier=identifier)

    @staticmethod
    def make_message(chunks, author, identifier, time):
        return Message(chunks, author=author, identifier=identifier, time=time)


class KernelUnpackContext(_UnpackContext):
    """Получатель с ядром: чанки рождаются функциями ядра; чужой файл — чанк-ссылка со сверкой привезённого
    отпечатка; собственный файл другого ядра — отказ до любого обращения к файлу."""

    def __init__(self, kernel):
        super().__init__()
        if kernel is None:
            raise TypeError('получателю с ядром нужно ядро')
        self._kernel = kernel

    @property
    def kernel(self):
        return self._kernel

    def make_binary_from_bytes(self, data, hint, extension, identifier):
        return self._kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
            data, type_hint=hint, extension=extension, identifier=identifier)

    def make_binary_from_file(self, reference, hint, extension, identifier, name):
        self._refuse_own(reference, name)
        raise PackNeedsAsyncError(f'чанк {name}: тело в чужом файле — восстановление асинхронно (unpack_async)')

    async def make_binary_from_file_async(self, reference, hint, extension, identifier, name):
        self._refuse_own(reference, name)
        chunk = await self._kernel.activities.kernel_create_binary_chunk_from_file_async(
            reference.path, type_hint=hint, extension=extension, identifier=identifier)
        location = chunk.body_location_atomic()
        # Своего отпечатка нет у тела, уместившегося в памяти (файл меньше порога получателя): байты прочитаны
        # целиком и честно; сверять нечего. У чанка-ссылки отпечаток свой — сверяем с привезённым.
        if location.fingerprint is not None and location.fingerprint != (reference.size, reference.mtime_ns):
            raise ForeignFileChangedError(f'чанк {name}: файл {reference.path} изменён между укладкой и приёмом — '
                                          f'отпечаток {location.fingerprint} вместо {(reference.size, reference.mtime_ns)}; '
                                          f'передача не удалась')
        return chunk

    @staticmethod
    def _refuse_own(reference, name):
        if reference.kind == FILE_OWN:
            raise ForeignOwnFileError(f'чанк {name}: ссылка на собственный файл системы другого ядра ({reference.path}) — '
                                      f'получателю с ядром такой файл источником не годится (концепт 010); тело '
                                      f'должно было ехать байтами')


class DetachedUnpackContext(_UnpackContext):
    """Получатель без ядра (воркер): чанки стороны без ядра; файл по ссылке читается при обращении."""

    @staticmethod
    def make_binary_from_bytes(data, hint, extension, identifier):
        return DetachedBinaryChunk(data, type_hint=hint, extension=extension, identifier=identifier)

    @staticmethod
    def make_binary_from_file(reference, hint, extension, identifier, name):
        return DetachedBinaryChunk(FileBody(reference), type_hint=hint, extension=extension, identifier=identifier)

    async def make_binary_from_file_async(self, reference, hint, extension, identifier, name):
        return self.make_binary_from_file(reference, hint, extension, identifier, name)


__all__ = ['PackContext', 'PackResult', 'KernelUnpackContext', 'DetachedUnpackContext', 'BinaryChunk',
           'current_identity', 'BODY_PAYLOAD_BYTES']
