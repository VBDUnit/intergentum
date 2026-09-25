# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Писатель 078: значения замкнутого набора → самодостаточный блок (конверт §2 + тело §3).

Контекст записи (таблица интернирования строк, путь спуска, счётчик глубины) живёт один вызов (арх 078 §4).
Сборка — в `bytearray`; тело сжимается zlib по флагу; свёртка — над телом «как едет».
Никакого ввода-вывода внутри: функции синхронные, класс `_non_atomic`.
"""
import datetime
import decimal
import fractions
import zlib

from kernel.serialization import format as fmt
from kernel.serialization.errors import BlockSizeError, DepthLimitError, IncompatibleValueError

_EPOCH_NAIVE = datetime.datetime(1970, 1, 1)
_EPOCH_UTC = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)
_MICROSECOND = datetime.timedelta(microseconds=1)
_BYTES_TYPES = (bytes, bytearray, memoryview)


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
        self.strings = {}
        self.path = []
        self.on_path = set()
        self.depth = 0

    # -- служебное ---------------------------------------------------------------------------------------------

    def _path_text(self):
        return 'корень' + ''.join(self.path)

    def _refuse(self, value, reason):
        """Чужое значение: ошибка с путём (режим error) либо none + предупреждение (режим warn_skip)."""
        text = f'{self._path_text()}: {reason} (тип {type(value).__name__}) — вне замкнутого набора типов 078'
        if self.on_incompatible == fmt.ON_ERROR:
            raise IncompatibleValueError(len(self.out), text)
        self.warnings.append(f'{text}; значение заменено на none')
        self.out += fmt.pack_u16(fmt.T_NONE)

    def _check_size(self):
        if len(self.out) > self.max_block_bytes:
            raise BlockSizeError(len(self.out), f'тело блока больше предела {self.max_block_bytes} байт')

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
            raise IncompatibleValueError(len(self.out), f'{self._path_text()}: строка не кодируется в UTF-8 '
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
            raise DepthLimitError(len(self.out), f'{self._path_text()}: вложенность глубже предела {self.max_depth}')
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
        """Одно значение: [u16 id][тело]. Порядок проверок — bool РАНЬШЕ int (камень примитивов №1)."""
        out = self.out
        if value is None:
            out += fmt.pack_u16(fmt.T_NONE)
        elif value is True:
            out += fmt.pack_u16(fmt.T_TRUE)
        elif value is False:
            out += fmt.pack_u16(fmt.T_FALSE)
        elif type(value) is int:
            self._write_int_body(value)
        elif type(value) is float:
            out += fmt.pack_u16(fmt.T_F64) + fmt.pack_little('<d', value)
        elif type(value) is str:
            self._write_string_body(value)
        elif type(value) in _BYTES_TYPES:
            out += fmt.pack_u16(fmt.T_BYTES)
            fmt.write_vint(len(value), out)
            out += value
            self._check_size()
        elif type(value) is list:
            self._write_items(fmt.T_LIST, value, value)
        elif type(value) is tuple:
            self._write_items(fmt.T_TUPLE, value, value)
        elif type(value) is dict:
            self._write_dict(value)
        elif type(value) in (set, frozenset):
            self._write_items(fmt.T_SET, value, value)
        elif type(value) is decimal.Decimal:
            out += fmt.pack_u16(fmt.T_DECIMAL)
            self._write_string_body(str(value))
        elif type(value) is fractions.Fraction:
            out += fmt.pack_u16(fmt.T_FRACTION)
            self._write_big_int_body(value.numerator)
            self._write_big_int_body(value.denominator)
        elif type(value) is datetime.datetime:
            self._write_datetime(value)
        elif type(value) is datetime.timedelta:
            out += fmt.pack_u16(fmt.T_TIMESPAN) + fmt.pack_little('<q', value // _MICROSECOND)
        else:
            # Подклассы (IntEnum, именованные кортежи, датаклассы) — чужие: точное восстановление типа невозможно.
            self._refuse(value, 'чужой тип')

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
        """Конверт §2 вокруг собранного тела; свёртка — над телом «как едет» (сжатым, если сжато)."""
        body = bytes(self.out)
        flags = 0
        if compress:
            body = zlib.compress(body)
            flags |= fmt.FLAG_COMPRESSED
        length = bytearray()
        fmt.write_vint(len(body), length)
        block = fmt.START_MAGIC + fmt.pack_u32(fmt.VERSION) + fmt.pack_u16(flags) + bytes(length) + body \
            + fmt.pack_u64(fmt.fold_checksum(body)) + fmt.END_MAGIC
        if len(block) > self.max_block_bytes:
            raise BlockSizeError(len(block), f'блок {len(block)} байт больше предела {self.max_block_bytes}')
        return block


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
