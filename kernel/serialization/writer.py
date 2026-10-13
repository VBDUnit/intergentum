# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Писатель 078: значения замкнутого набора → самодостаточный блок (конверт §2 + тело §3).

Контекст записи (таблица интернирования строк, путь спуска, счётчик глубины) живёт один вызов (арх 078 §4).
Сборка: мелкие значения — в рабочий `bytearray`, крупная байтовая нагрузка (от `LARGE_PAYLOAD_BYTES`) — отдельным
сегментом по ссылке, без копии; блок собирается одним `join` конверта и сегментов — байты источника ложатся в блок
ровно один раз (вердикт архитектора при 1.11а: снимки гоняют тела чанков через этот путь часто). Свёртка — над
телом «как едет», по сегментам; тело сжимается zlib по флагу (сжатие — своя копия, неизбежная).
Никакого ввода-вывода внутри: функции синхронные, класс `_non_atomic`.
"""
import datetime
import decimal
import fractions
import zlib

from kernel.serialization import format as fmt
from kernel.serialization.errors import BlockSizeError, DepthLimitError, IncompatibleValueError
from kernel.serialization.record import Record

_EPOCH_NAIVE = datetime.datetime(1970, 1, 1)
_EPOCH_UTC = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)
_MICROSECOND = datetime.timedelta(microseconds=1)


def _magnitude_bytes(value):
    """Магнитуда big-int (арх 078 §3.1, 0x000D): байты LE минимальной длины; ноль — один байт."""
    magnitude = abs(value)
    return magnitude.to_bytes(max(1, (magnitude.bit_length() + 7) // 8), 'little')


class _Writer:
    """Один вызов сериализации: буфер тела, таблица строк, путь и глубина спуска."""

    def __init__(self, *, max_depth, max_block_bytes, on_incompatible, warnings):
        if on_incompatible not in fmt.INCOMPATIBILITY_MODES:
            raise ValueError(f'режим несовместимости {on_incompatible!r}: допустимы {fmt.INCOMPATIBILITY_MODES}')
        if on_incompatible == fmt.ON_WARN_SKIP and warnings is None:
            raise ValueError('режим warn_skip требует приёмник предупреждений (список `warnings`)')
        if max_depth < 1:
            raise ValueError(f'предел глубины {max_depth}: не меньше 1')
        self.max_depth = max_depth
        self.max_block_bytes = max_block_bytes
        self.on_incompatible = on_incompatible
        self.warnings = warnings
        self.out = bytearray()
        self.segments = []
        self.flushed = 0
        self.strings = {}
        self.path = []
        self.on_path = set()
        self.depth = 0

    # -- служебное ---------------------------------------------------------------------------------------------

    def _path_text(self):
        return 'корень' + ''.join(self.path)

    @property
    def position(self):
        """Смещение в теле блока: уже отложенные сегменты плюс рабочий буфер."""
        return self.flushed + len(self.out)

    def _flush(self):
        """Рабочий буфер — в сегменты; дальше пишется новый буфер."""
        if self.out:
            self.segments.append(bytes(self.out))
            self.flushed += len(self.out)
            self.out = bytearray()

    def _refuse(self, value, reason):
        """Чужое значение: ошибка с путём (режим error) либо none + предупреждение (режим warn_skip)."""
        text = f'{self._path_text()}: {reason} (тип {type(value).__name__}) — вне замкнутого набора типов 078'
        if self.on_incompatible == fmt.ON_ERROR:
            raise IncompatibleValueError(self.position, text)
        self.warnings.append(f'{text}; значение заменено на none')
        self.out += fmt.pack_u16(fmt.T_NONE)

    def _check_size(self):
        if self.position > self.max_block_bytes:
            raise BlockSizeError(self.position, f'тело блока больше предела {self.max_block_bytes} байт')

    def _write_string_body(self, text):
        """Строка с интернированием: первое вхождение — 0x0010 и номер, повтор — 0x0011 [vint номер]."""
        number = self.strings.get(text)
        if number is not None:
            self.out += fmt.pack_u16(fmt.T_STRING_REF)
            fmt.write_vint(number, self.out)
            return
        try:
            encoded = text.encode('utf-8')
        except UnicodeEncodeError as error:
            raise IncompatibleValueError(self.position, f'{self._path_text()}: строка не кодируется в UTF-8 '
                                                        f'({error.reason}, позиция {error.start})') from None
        self.strings[text] = len(self.strings)
        self.out += fmt.pack_u16(fmt.T_STRING)
        fmt.write_vint(len(encoded), self.out)
        self.out += encoded
        self._check_size()

    def _write_int_body(self, value):
        """Минимальная фиксированная укладка; не влезло в 64 бита — big-int (арх 078 §3.0а)."""
        widths = fmt.UNSIGNED_WIDTHS if value >= 0 else fmt.SIGNED_WIDTHS
        for type_id, pack_format, low, high in widths:
            if low <= value <= high:
                self.out += fmt.pack_u16(type_id) + fmt.pack_little(pack_format, value)
                return
        self.out += fmt.pack_u16(fmt.T_BIG_INT)
        self._write_big_int_body(value)

    def _write_big_int_body(self, value):
        """Тело big-int без id: [знак 0/1][vint длина][магнитуда LE]. Используется и полями Fraction."""
        magnitude = _magnitude_bytes(value)
        self.out.append(1 if value < 0 else 0)
        fmt.write_vint(len(magnitude), self.out)
        self.out += magnitude
        self._check_size()

    def _enter(self, container):
        if id(container) in self.on_path:
            self._refuse(container, 'кольцо: коллекция содержит саму себя')
            return False
        if self.depth >= self.max_depth:
            raise DepthLimitError(self.position, f'{self._path_text()}: вложенность глубже предела {self.max_depth}')
        self.depth += 1
        self.on_path.add(id(container))
        return True

    def _leave(self, container):
        self.depth -= 1
        self.on_path.discard(id(container))

    def _write_items(self, type_id, container, items):
        if not self._enter(container):
            return
        self.out += fmt.pack_u16(type_id)
        fmt.write_vint(len(container), self.out)
        for index, item in enumerate(items):
            self.path.append(f'[{index}]')
            self.write_value(item)
            self.path.pop()
        self._leave(container)

    # -- значение ------------------------------------------------------------------------------------------------

    def write_value(self, value):
        """Одно значение: [u16 id][тело]. Укладка выбирается ТОЧНЫМ типом по таблице `WRITERS` — подклассы
        (IntEnum, именованные кортежи, датаклассы, bool-подобные) в таблице отсутствуют и потому чужие: точное
        восстановление типа невозможно. `bool` и `int` — разные ключи таблицы (камень примитивов №1)."""
        writer = WRITERS.get(type(value))
        if writer is None:
            self._refuse(value, 'чужой тип')
        else:
            writer(self, value)

    def _write_none(self, value):
        self.out += fmt.pack_u16(fmt.T_NONE)

    def _write_bool(self, value):
        self.out += fmt.pack_u16(fmt.T_TRUE if value else fmt.T_FALSE)

    def _write_float(self, value):
        self.out += fmt.pack_u16(fmt.T_F64) + fmt.pack_little('<d', value)

    def _write_bytes(self, value):
        """Байты: заголовок — в буфер; крупная нагрузка — сегментом по ссылке (одна копия — при сборке блока).
        Представление памяти не байтового формата, не одномерное или несмежное — его байтами (`cast('B')`, у
        несмежного — копия): длина в заголовке — `nbytes`, не число элементов (ТЗ 1.15ж, пакет 4.5: SER-04)."""
        if type(value) is memoryview and (value.format != 'B' or value.ndim != 1 or not value.c_contiguous):
            value = value.cast('B') if value.c_contiguous else memoryview(value.tobytes())
        out = self.out
        out += fmt.pack_u16(fmt.T_BYTES)
        fmt.write_vint(len(value), out)
        if len(value) >= fmt.LARGE_PAYLOAD_BYTES:
            self._flush()
            view = memoryview(value)
            self.segments.append(view)
            self.flushed += len(view)
        else:
            out += value
        self._check_size()

    def _write_list(self, value):
        self._write_items(fmt.T_LIST, value, value)

    def _write_tuple(self, value):
        self._write_items(fmt.T_TUPLE, value, value)

    def _write_set(self, value):
        self._write_items(fmt.T_SET, value, value)

    def _write_decimal(self, value):
        self.out += fmt.pack_u16(fmt.T_DECIMAL)
        self._write_string_body(str(value))

    def _write_fraction(self, value):
        self.out += fmt.pack_u16(fmt.T_FRACTION)
        self._write_big_int_body(value.numerator)
        self._write_big_int_body(value.denominator)

    def _write_timespan(self, value):
        self.out += fmt.pack_u16(fmt.T_TIMESPAN) + fmt.pack_little('<q', value // _MICROSECOND)

    def _write_record(self, record):
        """Запись: [u16 id][vint метка][vint число полей][поля…]; глубина и кольца — как у коллекции."""
        if not self._enter(record):
            return
        self.out += fmt.pack_u16(fmt.T_RECORD)
        fmt.write_vint(record.label, self.out)
        fmt.write_vint(len(record.fields), self.out)
        for index, item in enumerate(record.fields):
            self.path.append(f'[запись 0x{record.label:04x}][{index}]')
            self.write_value(item)
            self.path.pop()
        self._leave(record)

    def _write_dict(self, mapping):
        if not self._enter(mapping):
            return
        self.out += fmt.pack_u16(fmt.T_DICT)
        fmt.write_vint(len(mapping), self.out)
        for key, item in mapping.items():
            self.path.append(f'[ключ {key!r}]')
            self.write_value(key)
            self.path.pop()
            self.path.append(f'[{key!r}]')
            self.write_value(item)
            self.path.pop()
        self._leave(mapping)

    def _write_datetime(self, moment):
        """datetime: [i64 микросекунд от эпохи Unix UTC][u8 aware]; aware приводится к UTC, naive — как есть."""
        if moment.tzinfo is None or moment.tzinfo.utcoffset(moment) is None:
            micros = (moment - _EPOCH_NAIVE) // _MICROSECOND
            aware = 0
        else:
            micros = (moment.astimezone(datetime.timezone.utc) - _EPOCH_UTC) // _MICROSECOND
            aware = 1
        self.out += fmt.pack_u16(fmt.T_DATETIME) + fmt.pack_little('<q', micros) + bytes((aware,))

    # -- конверт -------------------------------------------------------------------------------------------------

    def envelope(self, compress):
        """Конверт §2 вокруг собранного тела; свёртка — над телом «как едет» (сжатым, если сжато). Блок собирается
        одним `join`: каждый сегмент тела копируется ровно один раз."""
        self._flush()
        pieces = self.segments
        length = self.flushed
        flags = 0
        if compress:
            packer = zlib.compressobj()
            body = b''.join([packer.compress(piece) for piece in pieces] + [packer.flush()])
            pieces, length = [body], len(body)
            flags |= fmt.FLAG_COMPRESSED
        head = bytearray(fmt.START_MAGIC + fmt.pack_u32(fmt.VERSION) + fmt.pack_u16(flags))
        fmt.write_vint(length, head)
        total = len(head) + length + 8 + len(fmt.END_MAGIC)
        if total > self.max_block_bytes:
            raise BlockSizeError(total, f'блок {total} байт больше предела {self.max_block_bytes}')
        tail = fmt.pack_u64(fmt.fold_checksum_segments(pieces)) + fmt.END_MAGIC
        return b''.join([head, *pieces, tail])


#: Таблица укладок базового слоя: ТОЧНЫЙ тип Python → метод писателя. Это данные модуля, не API: набор замкнут
#: (арх 078 §5), новый тип канона — строка здесь и строка в таблице читателя; регистрации снаружи не существует.
WRITERS = {
    type(None): _Writer._write_none,
    bool: _Writer._write_bool,
    int: _Writer._write_int_body,
    float: _Writer._write_float,
    str: _Writer._write_string_body,
    bytes: _Writer._write_bytes,
    bytearray: _Writer._write_bytes,
    memoryview: _Writer._write_bytes,
    list: _Writer._write_list,
    tuple: _Writer._write_tuple,
    dict: _Writer._write_dict,
    set: _Writer._write_set,
    frozenset: _Writer._write_set,
    decimal.Decimal: _Writer._write_decimal,
    fractions.Fraction: _Writer._write_fraction,
    datetime.datetime: _Writer._write_datetime,
    datetime.timedelta: _Writer._write_timespan,
    Record: _Writer._write_record,
}


def kernel_serialize_non_atomic(values, *, compress=False, max_depth=fmt.DEFAULT_MAX_DEPTH,
                                max_block_bytes=fmt.DEFAULT_MAX_BLOCK_BYTES, on_incompatible=fmt.ON_ERROR,
                                warnings=None):
    """Последовательность значений → один блок 078. Пустая последовательность → вырожденный блок (4 байта).

    `values` — итерируемое значений верхнего уровня (каждое — своё значение тела, не элемент списка).
    `on_incompatible`: `error` — исключение с путём; `warn_skip` — none и текст в список `warnings`.
    """
    items = tuple(values)
    if not items:
        return fmt.EMPTY_MAGIC
    writer = _Writer(max_depth=max_depth, max_block_bytes=max_block_bytes, on_incompatible=on_incompatible,
                     warnings=warnings)
    for index, value in enumerate(items):
        writer.path.append(f'[значение {index}]')
        writer.write_value(value)
        writer.path.pop()
    return writer.envelope(compress)


def kernel_serialize_value_non_atomic(value, **options):
    """Одно значение → блок 078 (ровно одно значение в теле; `()` здесь — пустой кортеж, не вырожденный блок)."""
    return kernel_serialize_non_atomic((value,), **options)
