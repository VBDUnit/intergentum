# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Протокол транспорта — контракт (ТЗ 1.11б §2.3): единица обмена (сообщение или объект) ↔ байты; чистый, без
ввода-вывода; границы единиц в потоке — его забота и только его. Паспорт способностей честен; потоковый декодер
синхронен: скормили байты любой нарезки — получили ноль или больше готовых единиц.

Модуль — лист: ядра не импортирует (им пользуется сторона без ядра).
"""
import collections
import dataclasses

from kernel.transport.errors import TransportCapabilityError

#: Род единицы на проводе и в исходах декодера.
UNIT_MESSAGE = 1
UNIT_OBJECT = 2
KIND_MESSAGE = 'message'
KIND_OBJECT = 'object'
#: Исход «единица прочитана целиком, но восстановить её нельзя» (незнакомая метка записи и подобное): поток
#: синхронен, приёмопередатчик жив, единица выброшена с оповещением.
KIND_ERROR = 'error'
KINDS = (KIND_MESSAGE, KIND_OBJECT, KIND_ERROR)

#: Диагностика декодера, не ломающая поток: код, текст, позиция в потоке (байт).
Diagnostic = collections.namedtuple('Diagnostic', 'code text position')


@dataclasses.dataclass(frozen=True, slots=True)
class TransportCapabilities:
    """Паспорт протокола: что умеет кодировать и декодировать и теряет ли данные."""

    encode_text_chunks: bool
    encode_binary_chunks: bool
    encode_meta_and_ids: bool
    encode_objects: bool
    decode_text_chunks: bool
    decode_binary_chunks: bool
    decode_meta_and_ids: bool
    decode_objects: bool
    lossy: bool


class DecodedUnit:
    """Готовая единица из потока: `kind`, `value`, `diagnostics`. Значение, требующее асинхронного довосстановления
    (тело чанка в чужом файле), дорешивается `resolve_async()`; у остальных он возвращает `value` сразу.

    Достройка исполняется один раз (ТЗ 1.15и §2.1 п.2): резолвер снимается до первого `await`, исход запоминается —
    повторный вызов после ошибки не повторяет ввод-вывод, а поднимает тот же исход. Взятое резолвером (недостроенный
    блок, окна чтения и записи) отпускает менеджер блоков в своём `finally`; своего удержания у единицы нет."""

    __slots__ = ('kind', 'value', 'diagnostics', '_resolver', '_failure')

    def __init__(self, kind, value, diagnostics=(), resolver=None):
        if kind not in KINDS:
            raise ValueError(f'род единицы — один из {KINDS}, получено {kind!r}')
        self.kind = kind
        self.value = value
        self.diagnostics = tuple(diagnostics)
        self._resolver = resolver
        self._failure = None

    @property
    def is_pending(self):
        return self._resolver is not None

    async def resolve_async(self):
        resolver, self._resolver = self._resolver, None
        if resolver is None:
            if self._failure is not None:
                raise self._failure
            return self.value
        try:
            self.value = await resolver()
        except BaseException as error:
            self._failure = error
            raise
        return self.value

    def __repr__(self):
        return f'DecodedUnit({self.kind}, pending={self.is_pending}, diagnostics={len(self.diagnostics)})'


def screen_units(units, *, dropped, diagnosed):
    """Общий разбор готовых единиц двух стеков канала — приёмопередатчика и канала мира (ТЗ 1.15ж, пакет 4.11: X-02;
    вердикт 2.3): ошибочная единица (`KIND_ERROR`) — `dropped(текст)` и мимо; у годной — `diagnosed(текст)` по
    каждой диагностике декодера, затем сама единица дальше, в порядке прихода. Этажа функция не знает: доклады —
    вызываемые стека (приёмопередатчик оповещает сразу, канал мира — задачей без замка), а что делать с годной
    единицей — достраивать ли тело, в какую очередь класть — решает вызывающий."""
    for unit in units:
        if unit.kind == KIND_ERROR:
            dropped(str(unit.value))
            continue
        for diagnostic in unit.diagnostics:
            diagnosed(diagnostic.text)
        yield unit


class TransportDecoder:
    """Потоковый декодер: `feed(bytes) -> tuple[DecodedUnit, ...]`, `finish() -> tuple[DecodedUnit, ...]`;
    ошибка протокола — `TransportProtocolError`, после неё декодер непригоден."""

    def feed(self, data):
        raise NotImplementedError

    def finish(self):
        raise NotImplementedError


class TransportProtocol:
    """Базовый класс протокола; реализации переопределяют всё, что ниже."""

    @property
    def capabilities(self):
        raise NotImplementedError

    @property
    def max_unit_bytes(self):
        raise NotImplementedError

    def encode_message(self, message, modes=None):
        """Сообщение → `(байты, скоупы тел)`; тело холодного чанка — `PackNeedsAsyncError`. `modes` — режимы укладки
        на эту передачу вместо режимов протокола (канал миров: ссылки на файлы соседу на той же машине, 1.15е §2.9);
        протокол без структурного слоя их не знает."""
        raise NotImplementedError

    async def encode_message_async(self, message, modes=None):
        raise NotImplementedError

    def encode_object(self, value):
        raise NotImplementedError

    async def encode_object_async(self, value):
        raise NotImplementedError

    def decoder(self):
        raise NotImplementedError

    def _refuse_objects(self):
        raise TransportCapabilityError(f'протокол {type(self).__name__} объектов не умеет — только сообщения')


def describe_losses(message, capabilities):
    """Что протокол с потерями уронит из сообщения (075 §3.2): текст для оповещения `transport.lossy_encoding` или
    `None` — потерь нет. Одна правда для всех, кто отправляет протоколом с потерями (приёмопередатчик, канал мира)."""
    if not capabilities.lossy:
        return None
    from kernel.entities.chunks import BinaryChunk
    from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
    lost = [chunk.visible_name for chunk in message.chunks_non_atomic()
            if isinstance(chunk, (BinaryChunk, DetachedBinaryChunk))]
    has_meta = bool(tuple(message.meta.all_pairs_raw()))
    if not lost and not has_meta:
        return None
    what = []
    if lost:
        what.append('бинарные чанки заглушками: ' + ', '.join(lost))
    if has_meta:
        what.append('мета отброшена')
    return 'протокол с потерями — ' + '; '.join(what)
