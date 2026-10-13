# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Нативный протокол (ТЗ 1.11б §2.5): единица — ровно один блок 078, значения верхнего уровня по порядку —
род единицы (`UNIT_MESSAGE` / `UNIT_OBJECT`), записи тел структурного слоя (раньше ссылок на них), нагрузка
(запись сообщения либо уложенное значение). Укладка — `PackContext` 11а по режимам создателя протокола; на
каждую единицу свой контекст (дедупликация тел и память объектов — внутри единицы); скоупы тел —
вызывающему. Восстановление — контекст 11а (с ядром или без): протокол держит его как шаблон конфигурации, а на
каждую единицу берёт свежий (`fresh_non_atomic`) — записи тел и обход принадлежат единице (ТЗ 1.15ж, пакет 1.1:
номера тел начинаются с 1 в каждой единице, и общая таблица подменяла бы тело отложенной единицы телом следующей).

Декодер режет поток по конверту 078 своими руками (константы `format.py`): стартовая магия → версия → флаги →
vint длины → тело → свёртка и конечная магия; длина сверх потолка — ошибка до выделения памяти; чужие байты на
месте магии, вырожденный блок, усечение — ошибка протокола, после неё декодер непригоден. Ресинхронизации нет
(решение архитектора: канал стерилен по построению). Единица, которую нельзя восстановить (незнакомая метка),
отдаётся исходом `KIND_ERROR`: поток синхронен, приёмопередатчик жив.

Модуль ядра не импортирует: им пользуется воркер без ядра.
"""
import collections

from kernel.entities.message import Message
from kernel.serialization import format as fmt
from kernel.serialization import kernel_deserialize_non_atomic, kernel_serialize_non_atomic
from kernel.serialization.errors import BlockSizeError, SerializationError
from kernel.serialization.record import Record
from kernel.serialization.structural import LABEL_BODY, PackContext, PackModes, PackNeedsAsyncError, StructureError
from kernel.transport.errors import TransportProtocolError
from kernel.transport.protocol import (KIND_ERROR, KIND_MESSAGE, KIND_OBJECT, UNIT_MESSAGE, UNIT_OBJECT, DecodedUnit,
                                       TransportCapabilities, TransportDecoder, TransportProtocol)

CAPABILITIES = TransportCapabilities(encode_text_chunks=True, encode_binary_chunks=True, encode_meta_and_ids=True,
                                     encode_objects=True, decode_text_chunks=True, decode_binary_chunks=True,
                                     decode_meta_and_ids=True, decode_objects=True, lossy=False)
#: Заголовок блока до vint длины: магия, версия u32, флаги u16.
HEAD = len(fmt.START_MAGIC) + 4 + 2
#: Хвост блока после тела: свёртка u64 и конечная магия.
TAIL = 8 + len(fmt.END_MAGIC)
#: Сколько байт хвоста потока класть в ошибку протокола.
ERROR_TAIL = 64


class NativeTransportProtocol(TransportProtocol):
    def __init__(self, *, pack_modes, unpack_context, kernel=None, max_unit_bytes=fmt.DEFAULT_MAX_BLOCK_BYTES,
                 compress=False):
        if not isinstance(pack_modes, PackModes):
            raise TypeError(f'pack_modes — PackModes структурного слоя, получено {type(pack_modes).__name__}')
        if unpack_context is None:
            raise TypeError('NativeTransportProtocol: нужен контекст восстановления 11а (с ядром или без)')
        if not isinstance(max_unit_bytes, int) or isinstance(max_unit_bytes, bool) or max_unit_bytes < 1:
            raise ValueError(f'max_unit_bytes — целое ≥ 1, получено {max_unit_bytes!r}')
        self._modes = pack_modes
        self._context = unpack_context
        self._kernel = kernel
        self._max = min(max_unit_bytes, fmt.DEFAULT_MAX_BLOCK_BYTES)
        self._compress = bool(compress)

    @property
    def capabilities(self):
        return CAPABILITIES

    @property
    def max_unit_bytes(self):
        return self._max

    @property
    def pack_modes(self):
        return self._modes

    @property
    def unpack_context(self):
        return self._context

    def _pack_context(self, modes=None):
        return PackContext(modes if modes is not None else self._modes, kernel=self._kernel)

    def _block(self, unit_kind, context, payload):
        """Собрать блок единицы. Потолок — по ходу записи (писатель отказывает на первом же байте сверх предела,
        блок больше потолка в памяти не собирается; ТЗ 1.15ж, пакет 1.3); при сжатии писатель меряет несжатую
        позицию, поэтому потолок ему не передаётся — сжатую единицу сверяет проверка после сборки."""
        result = context.finish_non_atomic()
        limit = fmt.DEFAULT_MAX_BLOCK_BYTES if self._compress else self._max
        try:
            data = kernel_serialize_non_atomic((unit_kind, *result.bodies, payload), compress=self._compress,
                                               max_block_bytes=limit)
        except BlockSizeError as error:
            raise TransportProtocolError(f'единица превышает потолок {self._max} байт — собеседник её не примет: '
                                         f'{error}') from error
        if len(data) > self._max:
            raise TransportProtocolError(f'единица {len(data)} байт превышает потолок {self._max} — собеседник её не примет')
        return data, result.holds

    def _encode(self, unit_kind, context, pack):
        """Укладка и сборка под одним стражем: любое исключение — скоупы тел контекста закрыты (`abort_non_atomic`),
        исключение наружу. Иначе отказ посреди значения оставлял бы своп-файлы закреплёнными до сборщика мусора."""
        try:
            return self._block(unit_kind, context, pack())
        except BaseException:
            context.abort_non_atomic()
            raise

    async def _encode_async(self, unit_kind, context, pack):
        try:
            return self._block(unit_kind, context, await pack())
        except BaseException:
            context.abort_non_atomic()
            raise

    def encode_message(self, message, modes=None):
        if not isinstance(message, Message):
            raise TypeError(f'сообщение — Message, получено {type(message).__name__}')
        context = self._pack_context(modes)
        return self._encode(UNIT_MESSAGE, context, lambda: context.pack_message_non_atomic(message))

    async def encode_message_async(self, message, modes=None):
        if not isinstance(message, Message):
            raise TypeError(f'сообщение — Message, получено {type(message).__name__}')
        context = self._pack_context(modes)
        return await self._encode_async(UNIT_MESSAGE, context, lambda: context.pack_message_async(message))

    def encode_object(self, value):
        context = self._pack_context()
        return self._encode(UNIT_OBJECT, context, lambda: context.pack_value_non_atomic(value))

    async def encode_object_async(self, value):
        context = self._pack_context()
        return await self._encode_async(UNIT_OBJECT, context, lambda: context.pack_value_async(value))

    def decoder(self):
        return _NativeDecoder(self._context, self._max)


class _NativeDecoder(TransportDecoder):
    """Накопитель — список порций без склейки до момента, когда единица собрана целиком: тогда одна склейка
    (`b''.join`) даёт неизменяемые байты, по которым базовый слой читает без копии (его байтовые значения —
    представления этих байт, потому буфер обязан быть неизменяемым). Копий на приёме две: граница актов и склейка."""

    #: Сколько байт начала нужно, чтобы прочитать заголовок с самым длинным vint длины.
    HEAD_MAX = HEAD + fmt.MAX_VINT_BYTES

    def __init__(self, context, max_unit_bytes):
        self._context = context
        self._max = max_unit_bytes
        # Порции — представления памяти над неизменяемыми байтами; единица, целиком лежащая в первой порции, — её
        # срез без копии; через границу порций — одна склейка ровно её байт; остаток не копируется никогда
        # (ТЗ 1.15ж, пакет 4.6: TRN-05 — прежняя склейка с хвостом копировала остаток на каждую единицу).
        self._pieces = collections.deque()
        self._size = 0
        self._position = 0            # байт потока, уже отданных или отброшенных
        self._dead = None

    def _head(self):
        """Первые байты накопителя (не больше `HEAD_MAX`) — для разбора заголовка."""
        if not self._pieces:
            return b''
        if len(self._pieces[0]) >= self.HEAD_MAX or len(self._pieces) == 1:
            return bytes(self._pieces[0][:self.HEAD_MAX])
        out = bytearray()
        for piece in self._pieces:
            out += piece[:self.HEAD_MAX - len(out)]
            if len(out) >= self.HEAD_MAX:
                break
        return bytes(out)

    def _tail_bytes(self, offset):
        head = self._head()
        return head[offset:offset + ERROR_TAIL]

    def _fail(self, text, *, at=None):
        offset = 0 if at is None else at
        error = TransportProtocolError(f'{text} (позиция {self._position + offset})', position=self._position + offset,
                                       tail=self._tail_bytes(offset))
        self._dead = error
        self._pieces = collections.deque()
        self._size = 0
        raise error

    def _header(self):
        """Длина полного блока или `None`, если заголовка ещё мало; ошибки протокола — исключением."""
        head = self._head()
        size = len(head)
        if size < len(fmt.START_MAGIC):
            if fmt.START_MAGIC.startswith(head):
                return None
            self._fail(f'на месте стартовой магии блока чужие байты {head.hex(" ")}')
        magic = head[:4]
        if magic != fmt.START_MAGIC:
            what = 'вырожденный блок «ничего не изменилось» единицей транспорта не бывает' if magic == fmt.EMPTY_MAGIC \
                else f'на месте стартовой магии блока чужие байты {magic.hex(" ")}'
            self._fail(what)
        if size < HEAD + 1:
            return None
        (version,) = fmt.unpack_u32_from(head, 4)
        if version != fmt.VERSION:
            self._fail(f'версия формата блока {version}, ожидается {fmt.VERSION}', at=4)
        try:
            length, body_start = fmt.read_vint(head, HEAD)
        except ValueError as error:
            if size < self.HEAD_MAX:
                return None
            self._fail(f'длина блока нечитаема: {error}', at=HEAD)
        if length > self._max:
            self._fail(f'блок обещает тело {length} байт — превышает потолок единицы {self._max}', at=HEAD)
        return body_start + length + TAIL

    def _unit(self, block):
        try:
            values, _ = kernel_deserialize_non_atomic(block, max_block_bytes=self._max)
        except SerializationError as error:
            self._fail(f'блок не читается базовым слоем: {error}')
        if len(values) < 2 or values[0] not in (UNIT_MESSAGE, UNIT_OBJECT):
            self._fail('блок не является единицей транспорта: первым значением ожидается род единицы')
        unit_kind, bodies, payload = values[0], values[1:-1], values[-1]
        context = self._context.fresh_non_atomic()      # состояние единицы — у единицы; резолвер замыкает её контекст
        try:
            for body in bodies:
                if not isinstance(body, Record) or body.label != LABEL_BODY:
                    raise StructureError('между родом единицы и нагрузкой — только записи тел')
                context.feed_body_non_atomic(body)
            if unit_kind == UNIT_MESSAGE:
                try:
                    return DecodedUnit(KIND_MESSAGE, context.unpack_non_atomic(payload))
                except PackNeedsAsyncError:
                    return DecodedUnit(KIND_MESSAGE, None, resolver=lambda: context.unpack_async(payload))
            try:
                return DecodedUnit(KIND_OBJECT, context.unpack_value_non_atomic(payload))
            except PackNeedsAsyncError:
                return DecodedUnit(KIND_OBJECT, None, resolver=lambda: context.unpack_value_async(payload))
        except (StructureError, TypeError, ValueError) as error:
            return DecodedUnit(KIND_ERROR, error)

    def feed(self, data):
        if self._dead is not None:
            raise self._dead
        if data:
            piece = memoryview(data if isinstance(data, bytes) else bytes(data))
            self._pieces.append(piece)
            self._size += len(piece)
        units = []
        while self._pieces:
            total = self._header()
            if total is None or self._size < total:
                break
            unit = self._unit(self._take(total))
            self._position += total
            units.append(unit)
        return tuple(units)

    def _take(self, count):
        """Первые `count` байт накопителя одним представлением: срез первой порции либо одна склейка через границу."""
        pieces = self._pieces
        first = pieces[0]
        if len(first) >= count:
            block = first[:count]
            if len(first) > count:
                pieces[0] = first[count:]
            else:
                pieces.popleft()
        else:
            parts = []
            need = count
            while need:
                piece = pieces[0]
                if len(piece) <= need:
                    parts.append(piece)
                    pieces.popleft()
                    need -= len(piece)
                else:
                    parts.append(piece[:need])
                    pieces[0] = piece[need:]
                    need = 0
            block = memoryview(b''.join(parts))
        self._size -= count
        return block

    def finish(self):
        if self._dead is not None:
            raise self._dead
        if self._pieces:
            self._fail(f'усечённый блок: конец потока после {self._size} байт неполной единицы')
        return ()
