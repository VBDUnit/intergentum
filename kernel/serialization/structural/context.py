# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Контексты одной передачи: укладка (`PackContext`) и восстановление с ядром (`KernelUnpackContext`) и без
(`DetachedUnpackContext`) — заход 1.11а, `design_structural_serialization.md` §3.2, §3.4, §3.6.

Контекст укладки держит режимы, реестр дедупликации «знак тела → номер записи тела», накопленные записи тел и
скоупы тел (`BodyHold`, концепт 010) — по одному на каждую выданную ссылку на файл. Порядок строг: скоуп
открывается ДО вопроса к чанку о расположении тела — иначе файл, на который укладка выдаст ссылку, могут снять
между вопросом и записью. Скоупы закрывает вызывающий, когда другая сторона телом пользоваться перестала
(конец аренды воркера, конец задачи, конец захвата снимка) или умерла.

Контекст восстановления хранит записи тел, которыми его накормили (ссылка без тела — ошибка), и даёт видам
фабрики сущностей: с ядром — функции ядра (чанк из байт, чанк-ссылка из чужого файла со сверкой привезённого
отпечатка; собственный файл другого ядра — отказ), без ядра — чанки стороны без ядра.

Всё, что контексты принимают, идёт одним путём — обходом значений (`values`): сущность по одной — частный случай
значения. Обход живёт один внешний вызов (память объектов — повторы и кольца), вложенные вызовы из видов (чанки
сообщения) продолжают тот же обход. Контекст — одной нити: это одна передача, не разделяемое состояние.
"""
import collections

from kernel.action_context import current_identity
from kernel.blocks.errors import BlockFingerprintError, BlockSourceError
from kernel.blocks.model import PLACEMENT_FOREIGN_FILE, PLACEMENT_IN_MEMORY, PLACEMENT_OWN_FILE, PLACEMENT_REMOTE
from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from kernel.entities.message import Message
from kernel.entities.meta import DOOR_DETACHED, Meta
from kernel.serialization.record import Record
from kernel.serialization.structural import kinds, values
from kernel.serialization.structural.detached import AbsentBody, FileBody
from kernel.serialization.structural.kinds import (BODY_PAYLOAD_BYTES, FILE_FOREIGN, FILE_OWN, LABEL_BODY,
                                                   FileReference)
from kernel.serialization.structural.modes import BODY_FILE_REF, PackModes
from kernel.serialization.structural.registry import (DanglingBodyError, ForeignFileChangedError,
                                                      ForeignOwnFileError, PackNeedsAsyncError, StructureError,
                                                      kind_of)

#: Итог укладки: записи тел и открытые скоупы тел (`BodyHold`) — по одному на каждую выданную ссылку на файл;
#: закрывает их вызывающий, когда другая сторона телом пользоваться перестала (`finally` на его стороне).
PackResult = collections.namedtuple('PackResult', 'bodies holds')
#: План тела одного чанка: `reference` — ссылка на файл либо `None` (тело байтами); `deferred` — нагрузка отложенного
#: тела (`DeferredPayload`, заход 1.15б: решает укладчик снимка, наследник контекста) либо `None`.
BodyPlan = collections.namedtuple('BodyPlan', 'reference deferred', defaults=(None,))

_CHUNKS = (TextChunk, BinaryChunk, DetachedBinaryChunk)


def _expect(value, types, what):
    if not isinstance(value, types):
        names = ', '.join(t.__name__ for t in (types if isinstance(types, tuple) else (types,)))
        raise TypeError(f'{what} — {names}, получено {type(value).__name__}')
    return value


class PackContext:
    """Одна передача: режимы, дедупликация тел, скоупы тел. Методы носят класс операции в имени."""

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
        self._holds = []
        self._plans = {}
        self._finished = False
        self._walk = None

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
    def holds(self):
        return tuple(self._holds)

    # --- укладка ---

    def pack_value_non_atomic(self, value):
        """Значение любой формы, вложенности и топологии ссылок (словари, списки, кортежи, множества, записи;
        внутри — чанки, сообщения, мета; повторы и кольца): та же форма, сущности — записями по режимам контекста,
        повторный объект — ссылкой. Чужой тип — `UnsupportedValueError`, тело из файла байтами —
        `PackNeedsAsyncError`."""
        self._check_open()
        walk, outermost = self._value_walk()
        try:
            return walk.pack(value)
        finally:
            if outermost:
                self._walk = None

    async def pack_value_async(self, value):
        self._check_open()
        walk, outermost = self._value_walk()
        try:
            return await walk.pack_async(value)
        finally:
            if outermost:
                self._walk = None

    def pack_meta_non_atomic(self, meta):
        return self.pack_value_non_atomic(_expect(meta, Meta, 'мета'))

    def pack_text_chunk_non_atomic(self, chunk):
        return self.pack_value_non_atomic(_expect(chunk, TextChunk, 'текстовый чанк'))

    def pack_chunk_non_atomic(self, chunk):
        """Текст, тело в памяти или ссылка — синхронно; тело из файла байтами — `PackNeedsAsyncError`."""
        return self.pack_value_non_atomic(_expect(chunk, _CHUNKS, 'чанк'))

    async def pack_chunk_async(self, chunk):
        return await self.pack_value_async(_expect(chunk, _CHUNKS, 'чанк'))

    def pack_message_non_atomic(self, message):
        return self.pack_value_non_atomic(_expect(message, Message, 'сообщение'))

    async def pack_message_async(self, message):
        return await self.pack_value_async(_expect(message, Message, 'сообщение'))

    def _value_walk(self):
        """Текущий обход значений: внешний вызов рождает его, вложенные (из видов) продолжают."""
        if self._walk is None:
            self._walk = values.PackWalk(self)
            return self._walk, True
        return self._walk, False

    def finish_non_atomic(self):
        """Закрыть контекст: записи тел и скоупы тел — вызывающему; скоупы закрывает он сам, когда получатель
        телом пользоваться перестал. Скоупов ровно столько, сколько ссылок на файлы выдано."""
        self._finished = True
        return PackResult(tuple(self._bodies), tuple(self._holds))

    def abort_non_atomic(self):
        """Укладка не состоялась (чужой тип посреди значения, отказ по потолку, закрытый канал): закрыть все
        выданные скоупы тел и контекст. Иначе скоупы жили бы до сборщика мусора, а своп-файлы — закреплёнными
        (ТЗ 1.15ж, пакет 1.3). Повтор — не ошибка: закрывать уже нечего."""
        self._finished = True
        holds, self._holds = self._holds, []
        for hold in holds:
            hold.release()

    def _check_open(self):
        if self._finished:
            raise StructureError('контекст укладки закрыт: finish_non_atomic уже вызван')

    # --- служба для видов ---

    def plan_body(self, chunk):
        """Форма тела чанка по режимам: в памяти — байтами; в файле — ссылкой, если режим разрешает и тело не меньше
        порога, иначе байтами. Расположение тела — у скоупа, одной операцией с закреплением (записка §3.4): иначе
        между ответом «в файле» и скоупом такт мог бы снять файл с блока. Тело уходит байтами — скоуп закрывается
        тут же; ссылкой — остаётся открытым до закрытия вызывающим. Одно тело — один скоуп (повтор чанка при
        дедупликации плана не меняет)."""
        token = chunk.body_token
        if self._modes.dedup_bodies and token in self._plans:
            return self._plans[token]
        hold = chunk.hold_body()
        plan = BodyPlan(None)
        try:
            location = hold.location
            if location.placement == PLACEMENT_OWN_FILE:
                form, kind = self._modes.own_file_body, FILE_OWN
            elif location.placement == PLACEMENT_FOREIGN_FILE:
                form, kind = self._modes.foreign_file_body, FILE_FOREIGN
            elif location.placement == PLACEMENT_REMOTE:
                form = kind = None                      # тело у другого мира: ссылки на файл нет — только байтами
            elif location.placement != PLACEMENT_IN_MEMORY:
                raise StructureError(f'расположение тела {location.placement!r} неизвестно')
            if location.placement != PLACEMENT_IN_MEMORY and form == BODY_FILE_REF and location.size >= self._threshold:
                size, mtime_ns = location.fingerprint
                plan = BodyPlan(FileReference(kind, location.path, size, mtime_ns, location.hashes,
                                              location.hash_chunk_size))
        finally:
            if plan.reference is None:
                hold.release()
        if plan.reference is not None:
            self._holds.append(hold)
        if self._modes.dedup_bodies:
            self._plans[token] = plan
        return plan

    def body_known(self, token):
        return token in self._numbers

    def body_number(self, token, payload_kind, payload):
        """Номер записи тела для знака тела: первое вхождение рождает запись, остальные — тот же номер."""
        number = self._numbers.get(token)
        if number is None:
            number = len(self._bodies) + 1
            self._numbers[token] = number
            self._bodies.append(Record(LABEL_BODY, (kinds.BODY_VERSION, number, kinds.body_token_text(token), payload_kind,
                                                    payload)))
        return number


class _UnpackContext:
    """Общее у получателей с ядром и без: записи тел, выбор вида по записи, восстановление.

    Одна передача (единица транспорта, кадр снимка) — один контекст: записи тел, знаки и обход принадлежат ей.
    Номера тел начинаются с 1 в каждой передаче, поэтому таблица, общая на несколько передач, подменяла бы тело
    единицы, которая собирается не сразу, телом следующей (ТЗ 1.15ж, пакет 1.1). Кто принимает много передач
    (декодер протокола), держит контекст как шаблон конфигурации и на каждую передачу берёт `fresh_non_atomic()`.
    """

    def __init__(self):
        self._bodies = {}
        self._tokens = {}
        self._walk = None

    def configuration_non_atomic(self):
        """Конфигурация получателя (ядро, фабрики, политики) — аргументы конструктора; состояния передачи здесь нет.
        Наследник с собственными аргументами конструктора обязан дополнить словарь."""
        return {}

    def fresh_non_atomic(self):
        """Свежий контекст той же конфигурации без записей тел и обхода — на следующую передачу."""
        return type(self)(**self.configuration_non_atomic())

    def feed_body_non_atomic(self, record):
        """Зарегистрировать запись тела; записи тел обязаны приходить раньше ссылок на них; занятый номер — отказ
        (молчаливая перезапись и есть подмена тела одной передачи телом другой)."""
        if not isinstance(record, Record) or record.label != LABEL_BODY:
            raise StructureError('кормить контекст восстановления можно только записями тел')
        number, token, payload_kind, payload = kind_of(record).unpack(record, self)
        if number in self._bodies:
            raise StructureError(f'запись тела №{number} уже есть в этой передаче: номера тел уникальны внутри одной '
                                 f'передачи, на следующую — свежий контекст')
        self._bodies[number] = (payload_kind, payload)
        self._tokens[number] = token

    def body_token(self, number):
        """Знак тела записи №`number` (версия 2) либо `None` (запись версии 1 или записи не было) — получателю для
        кеша тел между кадрами (1.15г)."""
        return self._tokens.get(number)

    def body(self, number, chunk_name):
        found = self._bodies.get(number)
        if found is None:
            raise DanglingBodyError(f'чанк {chunk_name} ссылается на запись тела №{number}, которой получатель не видел '
                                    f'(записи тел идут раньше ссылок)')
        return found

    def unpack_value_non_atomic(self, value):
        """Значение любой формы с записями зарегистрированных видов внутри → та же форма с живыми сущностями;
        общие объекты и кольца — с той же идентичностью; прочие записи — данные. Чужой тип —
        `UnsupportedValueError`; нужен файл — `PackNeedsAsyncError`."""
        walk, outermost = self._value_walk()
        try:
            return walk.unpack(value, outermost)
        finally:
            if outermost:
                self._walk = None

    async def unpack_value_async(self, value):
        walk, outermost = self._value_walk()
        try:
            return await walk.unpack_async(value, outermost)
        finally:
            if outermost:
                self._walk = None

    def unpack_non_atomic(self, record):
        """Запись сущности → сущность без ввода-вывода; незнакомая метка — `UnknownStructureError` (здесь запись
        обещана быть сущностью, в отличие от записи-данных внутри значения); нужен файл — `PackNeedsAsyncError`."""
        kind_of(_expect(record, Record, 'восстанавливаемая запись'))
        return self.unpack_value_non_atomic(record)

    async def unpack_async(self, record):
        kind_of(_expect(record, Record, 'восстанавливаемая запись'))
        return await self.unpack_value_async(record)

    def _value_walk(self):
        if self._walk is None:
            self._walk = values.UnpackWalk(self)
            return self._walk, True
        return self._walk, False

    # --- фабрики для видов ---

    @staticmethod
    def new_meta():
        return Meta(DOOR_DETACHED)        # словарь-значение разбора: вне сущностей, без события

    @staticmethod
    def make_text_chunk(text, hint, extension, identifier):
        return TextChunk(text, type_hint=hint, extension=extension, identifier=identifier)

    @staticmethod
    def make_message(chunks, author, identifier, time):
        return Message(chunks, author=author, identifier=identifier, time=time)

    def make_binary_deferred(self, deferred, hint, extension, identifier, name):
        """Чанк по отложенному телу (запись тела формы `deferred`, заход 1.15б): по умолчанию — отказ: у получателя
        тела нет и взять его неоткуда (материализация снимка с коллекцией тел — 1.15в)."""
        raise StructureError(f'чанк {name}: тело отложено снимком (знак {deferred.token}, {deferred.size} байт) — '
                             f'получатель {type(self).__name__} отложенных тел не принимает')

    async def make_binary_deferred_async(self, deferred, hint, extension, identifier, name):
        """Асинхронный двойник (1.15в): получатель, у которого тело лежит файлом, читает его здесь; по умолчанию —
        синхронная ветка."""
        return self.make_binary_deferred(deferred, hint, extension, identifier, name)


class KernelUnpackContext(_UnpackContext):
    """Получатель с ядром: чанки рождаются функциями ядра; чужой файл — чанк-ссылка со сверкой привезённого
    отпечатка; собственный файл другого ядра — отказ до любого обращения к файлу, кроме получателя, который
    усыновляет тела (`adopt_own_files`; канал миров на одной машине, 1.15е §2.9): файл под удержанием отправителя
    копируется в свой своп холодным блоком, отпечаток сверяется менеджером блоков; файл изменился или исчез — чанк
    с телом не больше шапки и текстом причины, помеченный ошибочным (`adopt_failed(причина)` — вызывающему), а не
    потерянное сообщение."""

    def __init__(self, kernel, *, adopt_own_files=False, adopt_failed=None):
        super().__init__()
        if kernel is None:
            raise TypeError('получателю с ядром нужно ядро')
        self._kernel = kernel
        self._adopt_own = bool(adopt_own_files)
        self._adopt_failed = adopt_failed

    def configuration_non_atomic(self):
        return dict(kernel=self._kernel, adopt_own_files=self._adopt_own, adopt_failed=self._adopt_failed)

    @property
    def kernel(self):
        return self._kernel

    def make_binary_from_bytes(self, data, hint, extension, identifier):
        return self._kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
            data, type_hint=hint, extension=extension, identifier=identifier)

    def make_binary_from_file(self, reference, hint, extension, identifier, name):
        if not (reference.kind == FILE_OWN and self._adopt_own):
            self._refuse_own(reference, name)
        raise PackNeedsAsyncError(f'чанк {name}: тело в файле — восстановление асинхронно (unpack_async)')

    def make_corrupted_stub(self, reason, hint, extension, identifier):
        """Чанк вместо недоступного тела: тело не больше шапки блока — текст о проблеме, блок помечен ошибочным
        (вердикт В-3 1.15в; получатель видит `is_corrupted` и причину, сообщение не теряется)."""
        activities = self._kernel.activities
        data = reason.encode('utf-8')[:self._kernel.settings.block_header_size]
        chunk = activities.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint=hint, extension=extension,
                                                                         identifier=identifier)
        activities.kernel_mark_chunk_corrupted_atomic(chunk, reason)
        return chunk

    async def _adopt_own_file_async(self, reference, hint, extension, identifier, name):
        """Собственный файл другого ядра под его удержанием → копия в свой своп (ссылкой — никогда); отпечаток из
        записи сверяет менеджер блоков до и после копии."""
        try:
            return await self._kernel.activities.kernel_create_binary_chunk_from_held_file_async(
                reference.path, (reference.size, reference.mtime_ns), type_hint=hint, extension=extension,
                identifier=identifier)
        except (BlockSourceError, FileNotFoundError) as error:
            reason = (f'чанк {name}: тело из файла {reference.path} другого ядра не усыновлено — '
                      f'{type(error).__name__}: {error}')
            if self._adopt_failed is not None:
                self._adopt_failed(reason)
            return self.make_corrupted_stub(reason, hint, extension, identifier)

    async def make_binary_from_file_async(self, reference, hint, extension, identifier, name):
        if reference.kind == FILE_OWN and self._adopt_own:
            return await self._adopt_own_file_async(reference, hint, extension, identifier, name)
        self._refuse_own(reference, name)
        # Отпечаток записи сверяется ДО чтения (ТЗ 1.15ж, пакет 4.4: SER-03): и у ссылки, и у файла, который у
        # получателя меньше порога и читается в память целиком, — подменённое не принимается за настоящее.
        expected = (reference.size, reference.mtime_ns)
        try:
            return await self._kernel.activities.kernel_create_binary_chunk_from_file_async(
                reference.path, type_hint=hint, extension=extension, identifier=identifier, fingerprint=expected)
        except BlockFingerprintError as error:
            raise ForeignFileChangedError(f'чанк {name}: файл {reference.path} изменён между укладкой и приёмом — '
                                          f'{error}; передача не удалась') from error

    @staticmethod
    def _refuse_own(reference, name):
        if reference.kind == FILE_OWN:
            raise ForeignOwnFileError(f'чанк {name}: ссылка на собственный файл системы другого ядра ({reference.path}) — '
                                      f'получателю с ядром такой файл источником не годится (концепт 010); тело '
                                      f'должно было ехать байтами')


class DetachedUnpackContext(_UnpackContext):
    """Получатель без ядра (воркер): чанки стороны без ядра; файл по ссылке читается при обращении.
    `sync_file_reads=True` — у чанков с телом в файле и синхронная попытка читает файл (процесс-воркер пула: нет ни
    замка ядра, ни цикла, который чтение задушило бы); по умолчанию попытка на файле отвечает «нет», как в ядре."""

    def __init__(self, sync_file_reads=False):
        super().__init__()
        self._sync_file_reads = bool(sync_file_reads)

    def configuration_non_atomic(self):
        return dict(sync_file_reads=self._sync_file_reads)

    @staticmethod
    def make_binary_from_bytes(data, hint, extension, identifier):
        return DetachedBinaryChunk(data, type_hint=hint, extension=extension, identifier=identifier)

    def make_binary_from_file(self, reference, hint, extension, identifier, name):
        return DetachedBinaryChunk(FileBody(reference, sync_reads=self._sync_file_reads), type_hint=hint,
                                   extension=extension, identifier=identifier)

    async def make_binary_from_file_async(self, reference, hint, extension, identifier, name):
        return self.make_binary_from_file(reference, hint, extension, identifier, name)

    @staticmethod
    def make_binary_deferred(deferred, hint, extension, identifier, name):
        """Сторона без ядра знает про отложенное тело всё, кроме байтов: чанк с телом-заглушкой `AbsentBody` —
        размер и расположение отвечают, чтение — диагностируемая ошибка."""
        return DetachedBinaryChunk(AbsentBody(deferred), type_hint=hint, extension=extension, identifier=identifier)


__all__ = ['PackContext', 'PackResult', 'KernelUnpackContext', 'DetachedUnpackContext', 'BinaryChunk',
           'current_identity', 'BODY_PAYLOAD_BYTES']
