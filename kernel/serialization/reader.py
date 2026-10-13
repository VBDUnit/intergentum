# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Читатель 078: байты блока → значения. Проверка магий, версии, длины, свёртки и конечной магии — ДО расжатия и
до разбора тела (арх 078 §2, §4); любая незнакомость или несходимость — ошибка с позицией, не тихий скип.

Чтение — по `memoryview` без копий; глубина считается (чужой блоб — потенциальная бомба, камень №9);
незнакомый id — ошибка; поток блоков ресинхронизируется сканом к следующей стартовой магии (канон-тест 7).
"""
import dataclasses
import datetime
import decimal
import fractions
import zlib

from kernel.serialization import format as fmt
from kernel.serialization.errors import (BlockIntegrityError, BlockSizeError, DepthLimitError, FormatVersionError,
                                         SerializationError, UnknownTypeError)
from kernel.serialization.record import Record

_EPOCH_NAIVE = datetime.datetime(1970, 1, 1)
_EPOCH_UTC = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)
#: Заголовок до vint длины: стартовая магия, u32 версия, u16 флаги.
_HEAD = len(fmt.START_MAGIC) + 4 + 2
_TAIL = 8 + len(fmt.END_MAGIC)
_OUTSIDE = 'байты вне блоков'


class _Body:
    """Разбор тела одного блока: таблица строк, глубина, позиция. `base` — смещение тела в исходных байтах
    (для несжатого тела позиции ошибок абсолютны; для сжатого — внутри расжатого тела, `base` = 0)."""

    def __init__(self, data, *, max_depth, base, compressed):
        self.data = data
        self.position = 0
        self.max_depth = max_depth
        self.base = base
        self.compressed = compressed
        self.strings = []
        self.depth = 0

    def _fail(self, detail, position=None):
        where = self.base + (self.position if position is None else position)
        if self.compressed:
            detail = f'{detail} (внутри расжатого тела)'
        return SerializationError(where, detail)

    def _take(self, count):
        start = self.position
        end = start + count
        if end > len(self.data):
            raise self._fail(f'тело обещает {count} байт, а до конца тела осталось {len(self.data) - start}')
        self.position = end
        return self.data[start:end]

    def _vint(self):
        try:
            value, self.position = fmt.read_vint(self.data, self.position)
        except ValueError as error:
            raise self._fail(str(error)) from None
        return value

    def _enter(self):
        if self.depth >= self.max_depth:
            raise DepthLimitError(self.base + self.position, f'вложенность глубже предела {self.max_depth}'
                                  + (' (внутри расжатого тела)' if self.compressed else ''))
        self.depth += 1

    def _string(self, type_id):
        if type_id == fmt.T_STRING:
            length = self._vint()
            raw = self._take(length)
            try:
                text = str(raw, 'utf-8')
            except UnicodeDecodeError as error:
                raise self._fail(f'строка не UTF-8: {error.reason}', self.position - length + error.start) from None
            self.strings.append(text)
            return text
        if type_id == fmt.T_STRING_REF:
            at = self.position
            number = self._vint()
            if number >= len(self.strings):
                raise self._fail(f'ссылка на строку №{number}, а встречено строк {len(self.strings)}', at)
            return self.strings[number]
        raise self._fail(f'ожидалась строка (0x0010/0x0011), встречен id 0x{type_id:04x}', self.position - 2)

    def _big_int_body(self):
        sign = self._take(1)[0]
        if sign > 1:
            raise self._fail(f'байт знака big-int {sign}: допустимы 0 и 1', self.position - 1)
        magnitude = int.from_bytes(self._take(self._vint()), 'little')
        return -magnitude if sign else magnitude

    def read_value(self, *, as_key=False):
        """Одно значение с текущей позиции. `as_key` — значение станет ключом словаря: множество читается
        замороженным, иначе оно не хешируется (кортеж и так неизменяем). Чтение выбирается по таблице `READERS`
        и таблицам числовых укладок; незнакомый идентификатор — ошибка с позицией."""
        at = self.position
        (type_id,) = fmt.unpack_u16_from(self._take(2))
        reader = READERS.get(type_id)
        if reader is not None:
            return reader(self, at, as_key)
        int_format = fmt.INT_FORMATS.get(type_id)
        if int_format is not None:
            return fmt.unpack_little(int_format, self._take(fmt.calcsize(int_format)))[0]
        float_format = fmt.FLOAT_FORMATS.get(type_id)
        if float_format is not None:
            return fmt.unpack_little(float_format, self._take(fmt.calcsize(float_format)))[0]
        raise UnknownTypeError(self.base + at, type_id)

    def _read_none(self, at, as_key):
        return None

    def _read_true(self, at, as_key):
        return True

    def _read_false(self, at, as_key):
        return False

    def _read_string(self, at, as_key):
        return self._string(fmt.T_STRING)

    def _read_string_ref(self, at, as_key):
        return self._string(fmt.T_STRING_REF)

    def _read_bytes(self, at, as_key):
        return bytes(self._take(self._vint()))

    def _read_sequence(self, as_key):
        self._enter()
        count = self._vint()
        items = [self.read_value(as_key=as_key) for _ in range(count)]
        self.depth -= 1
        return items

    def _read_list(self, at, as_key):
        items = self._read_sequence(as_key)
        if as_key:
            raise self._fail('список в роли ключа словаря: не хешируется', at)
        return items

    def _read_tuple(self, at, as_key):
        return tuple(self._read_sequence(as_key))

    def _read_set(self, at, as_key):
        items = self._read_sequence(True)
        return frozenset(items) if as_key else set(items)

    def _read_dict(self, at, as_key):
        if as_key:
            raise self._fail('словарь в роли ключа словаря: не хешируется', at)
        self._enter()
        count = self._vint()
        mapping = {}
        for _ in range(count):
            key = self.read_value(as_key=True)
            mapping[key] = self.read_value()
        self.depth -= 1
        return mapping

    def _read_record(self, at, as_key):
        """Запись: [vint метка][vint число полей][поля…] → `Record`; ключом словаря быть не может."""
        if as_key:
            raise self._fail('запись в роли ключа словаря: не хешируется', at)
        self._enter()
        label = self._vint()
        count = self._vint()
        fields = tuple(self.read_value() for _ in range(count))
        self.depth -= 1
        return Record(label, fields)

    def _read_big_int(self, at, as_key):
        return self._big_int_body()

    def _read_decimal(self, at, as_key):
        text = self._string(fmt.unpack_u16_from(self._take(2))[0])
        try:
            return decimal.Decimal(text)
        except decimal.InvalidOperation:
            raise self._fail(f'строка {text!r} — не десятичное число', at) from None

    def _read_fraction(self, at, as_key):
        numerator = self._big_int_body()
        denominator = self._big_int_body()
        if denominator == 0:
            raise self._fail('знаменатель дроби равен нулю', at)
        return fractions.Fraction(numerator, denominator)

    def _read_datetime(self, at, as_key):
        micros = fmt.unpack_little('<q', self._take(8))[0]
        aware = self._take(1)[0]
        if aware > 1:
            raise self._fail(f'флаг aware {aware}: допустимы 0 и 1', self.position - 1)
        epoch = _EPOCH_UTC if aware else _EPOCH_NAIVE
        try:
            return epoch + datetime.timedelta(microseconds=micros)
        except OverflowError:
            raise self._fail(f'момент {micros} мкс от эпохи вне диапазона datetime', at) from None

    def _read_timespan(self, at, as_key):
        return datetime.timedelta(microseconds=fmt.unpack_little('<q', self._take(8))[0])

    def read_all(self):
        values = []
        while self.position < len(self.data):
            values.append(self.read_value())
        return tuple(values)


#: Таблица чтений базового слоя: идентификатор типа → метод разборщика (числовые укладки — `INT_FORMATS` и
#: `FLOAT_FORMATS` формата). Данные модуля, не API: набор замкнут, регистрации снаружи не существует.
READERS = {
    fmt.T_NONE: _Body._read_none,
    fmt.T_TRUE: _Body._read_true,
    fmt.T_FALSE: _Body._read_false,
    fmt.T_STRING: _Body._read_string,
    fmt.T_STRING_REF: _Body._read_string_ref,
    fmt.T_BYTES: _Body._read_bytes,
    fmt.T_LIST: _Body._read_list,
    fmt.T_TUPLE: _Body._read_tuple,
    fmt.T_SET: _Body._read_set,
    fmt.T_DICT: _Body._read_dict,
    fmt.T_RECORD: _Body._read_record,
    fmt.T_BIG_INT: _Body._read_big_int,
    fmt.T_DECIMAL: _Body._read_decimal,
    fmt.T_FRACTION: _Body._read_fraction,
    fmt.T_DATETIME: _Body._read_datetime,
    fmt.T_TIMESPAN: _Body._read_timespan,
}


def _parse_block(data, offset, *, max_depth, max_block_bytes, first_only=False):
    """Один блок с позиции `offset` → (значения, позиция за блоком). Вырожденный блок → ((), offset + 4).
    `first_only` — разобрать только первое значение тела (конверт, свёртка и магии проверяются как всегда)."""
    view = memoryview(data)
    total = len(view)
    if offset < 0 or offset > total:
        raise SerializationError(offset, f'позиция вне данных длиной {total}')
    if total - offset < 4:
        raise SerializationError(offset, f'обрыв: до конца данных {total - offset} байт, стартовая магия — 4')
    magic = bytes(view[offset:offset + 4])
    if magic == fmt.EMPTY_MAGIC:
        return (), offset + 4
    if magic != fmt.START_MAGIC:
        raise SerializationError(offset, f'на месте стартовой магии {magic.hex(" ")}: чужие байты')
    if total - offset < _HEAD + 1:
        raise SerializationError(offset, 'обрыв заголовка блока')
    (version,) = fmt.unpack_u32_from(view, offset + 4)
    if version != fmt.VERSION:
        raise FormatVersionError(offset + 4, f'версия формата {version}, ожидается {fmt.VERSION}: несовместимо, '
                                             f'конвертер — отдельная утилита')
    (flags,) = fmt.unpack_u16_from(view, offset + 8)
    if flags & fmt.RESERVED_FLAGS:
        raise SerializationError(offset + 8, f'резервные флаги 0x{flags:04x} обязаны быть нулём')
    try:
        length, body_start = fmt.read_vint(view, offset + _HEAD)
    except ValueError as error:
        raise SerializationError(offset + _HEAD, str(error)) from None
    if length > max_block_bytes:
        raise BlockSizeError(offset + _HEAD, f'блок обещает тело {length} байт — больше предела {max_block_bytes}')
    body_end = body_start + length
    if body_end + _TAIL > total:
        raise SerializationError(body_start, f'обрыв: блок обещает тело {length} байт и хвост {_TAIL}, '
                                             f'а до конца данных {total - body_start}')
    body = view[body_start:body_end]
    (declared,) = fmt.unpack_u64_from(view, body_end)
    actual = fmt.fold_checksum(body)
    if declared != actual:
        raise BlockIntegrityError(body_end, f'свёртка тела 0x{actual:016x} не сошлась с записанной 0x{declared:016x}')
    end_at = body_end + 8
    if bytes(view[end_at:end_at + len(fmt.END_MAGIC)]) != fmt.END_MAGIC:
        raise BlockIntegrityError(end_at, 'конечная магия не сошлась')
    compressed = bool(flags & fmt.FLAG_COMPRESSED)
    if compressed:
        inflater = zlib.decompressobj()
        try:
            plain = inflater.decompress(bytes(body), max_block_bytes + 1)
        except zlib.error as error:
            raise BlockIntegrityError(body_start, f'сжатое тело не расжимается: {error}') from None
        if len(plain) > max_block_bytes or inflater.unconsumed_tail:
            raise BlockSizeError(body_start, f'расжатое тело больше предела {max_block_bytes} байт')
        if not inflater.eof:
            raise BlockIntegrityError(body_start, 'сжатое тело оборвано: поток zlib не завершён')
        body = memoryview(plain)
    block_end = end_at + len(fmt.END_MAGIC)
    parser = _Body(body, max_depth=max_depth, base=0 if compressed else body_start, compressed=compressed)
    try:
        if first_only:
            return ((parser.read_value(),) if parser.position < len(parser.data) else ()), block_end
        return parser.read_all(), block_end
    except SerializationError as error:
        error.block_end = block_end     # конверт цел — поток знает, где кончается негодный блок
        raise


def kernel_deserialize_non_atomic(data, offset=0, *, max_depth=fmt.DEFAULT_MAX_DEPTH,
                                  max_block_bytes=fmt.DEFAULT_MAX_BLOCK_BYTES):
    """Один блок 078 с позиции `offset` → (кортеж значений, позиция за блоком). Любая несходимость — исключение."""
    if max_depth < 1:
        raise ValueError(f'предел глубины {max_depth}: не меньше 1')
    return _parse_block(data, offset, max_depth=max_depth, max_block_bytes=max_block_bytes)


def kernel_deserialize_first_non_atomic(data, offset=0, *, max_depth=fmt.DEFAULT_MAX_DEPTH,
                                        max_block_bytes=fmt.DEFAULT_MAX_BLOCK_BYTES):
    """Первое значение блока 078 с позиции `offset` без разбора остальных → `(значение | None, позиция за
    блоком)`; `None` — блок пуст (вырожденный). Конверт блока (магии, длина, свёртка тела) проверяется целиком, как
    у полного чтения: разбор короче, доверия не меньше. Нужен заголовку кадра снимка (хеш паспорта машины без
    полного декода кадра; ТЗ 1.15ж, пакет 6.1)."""
    if max_depth < 1:
        raise ValueError(f'предел глубины {max_depth}: не меньше 1')
    values, end = _parse_block(data, offset, max_depth=max_depth, max_block_bytes=max_block_bytes, first_only=True)
    return (values[0] if values else None), end


def kernel_deserialize_value_non_atomic(data, offset=0, **options):
    """Блок ровно с одним значением → это значение; иное количество (и вырожденный блок) — ошибка."""
    values, _ = kernel_deserialize_non_atomic(data, offset, **options)
    if len(values) != 1:
        raise SerializationError(offset, f'ожидалось ровно одно значение в блоке, прочитано {len(values)}')
    return values[0]


@dataclasses.dataclass(frozen=True)
class SkippedRange:
    """Пропущенный при ресинхронизации отрезок потока: [offset, end) и причина."""
    offset: int
    end: int
    reason: str


@dataclasses.dataclass(frozen=True)
class StreamReport:
    """Итог чтения потока: сколько блоков прочитано (включая вырожденные) и что пропущено."""
    blocks: int
    skipped: tuple


def _next_magic(view, start):
    """Позиция ближайшей стартовой (обычной или вырожденной) магии не раньше `start`; -1 — нет."""
    total = len(view)
    position = start
    while True:
        position = view.obj.find(fmt.MAGIC_PREFIX, position) if isinstance(view.obj, (bytes, bytearray)) \
            else bytes(view).find(fmt.MAGIC_PREFIX, position)
        if position < 0 or position + 4 > total:
            return -1
        if view[position + 3] in (fmt.START_MAGIC[3], fmt.EMPTY_MAGIC[3]):
            return position
        position += 1


def kernel_deserialize_stream_non_atomic(data, *, on_unknown=fmt.ON_ERROR, max_depth=fmt.DEFAULT_MAX_DEPTH,
                                         max_block_bytes=fmt.DEFAULT_MAX_BLOCK_BYTES):
    """Поток блоков → (кортеж кортежей значений по блокам, отчёт). Битый блок теряется, следующий ловится
    сканом к стартовой магии (канон-тест 7). Незнакомый id: `error` — исключение; `warn_skip` — отброшен весь
    блок (гранулярность пропуска — блок, арх 078 §3.6), поток жив, пропуск — в отчёт."""
    if on_unknown not in fmt.INCOMPATIBILITY_MODES:
        raise ValueError(f'режим незнакомого id {on_unknown!r}: допустимы {fmt.INCOMPATIBILITY_MODES}')
    view = memoryview(bytes(data) if not isinstance(data, (bytes, bytearray)) else data)
    total = len(view)
    blocks = []
    skipped = []
    position = 0
    while position < total:
        magic_at = _next_magic(view, position)
        if magic_at < 0:
            skipped.append(SkippedRange(position, total, 'хвост потока без стартовой магии'))
            break
        if magic_at > position:
            skipped.append(SkippedRange(position, magic_at, _OUTSIDE))
            position = magic_at
        try:
            values, position = _parse_block(view, position, max_depth=max_depth, max_block_bytes=max_block_bytes)
        except UnknownTypeError as error:
            if on_unknown == fmt.ON_ERROR:
                raise
            end = error.block_end
            skipped.append(SkippedRange(position, end, str(error)))
            position = end
        except SerializationError as error:
            # Конверт цел (глубина, обрыв внутри тела) — известен конец блока; иначе — скан со следующего байта.
            end = getattr(error, 'block_end', position + 1)
            skipped.append(SkippedRange(position, end, str(error)))
            position = end
        else:
            blocks.append(values)
    return tuple(blocks), StreamReport(len(blocks), _merge(skipped))


def _merge(ranges):
    """Байты вне блоков сразу за пропуском приклеиваются к нему: отрезок битого блока тянется до следующей магии."""
    out = []
    for item in ranges:
        if out and out[-1].end == item.offset and item.reason == _OUTSIDE:
            out[-1] = SkippedRange(out[-1].offset, item.end, out[-1].reason)
        else:
            out.append(item)
    return tuple(out)
