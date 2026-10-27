# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""Формат 078 системы: значения ↔ байты. Своё зеркало TyphonHeavy.

Зачем своё. Через границу процесса система возит данные только форматом 078, а библиотека
самодостаточна и ставится без системы. Синхронизация — по ФОРМАТУ, а не по коду: блок читается
в вакууме, и правильность доказывает golden-набор системы (`tests/golden_078/`), который это
зеркало пишет и читает байт в байт. Канал хозяин ↔ исполнитель у библиотеки свой
(`DANGER_serialize`), и этот файл его не трогает: 078 нужен там, где байты приходят от системы,
— сейчас это настройки модулей-поставщиков (`provider_settings.py`).

Файл чистый: ни окружения, ни диска, ни часов — только `struct`, `zlib` и типы значений.

## Блок

    обычный
        стартовая магия   4    09 F8 2F 01
        версия формата    4    u32 LE, сейчас 1
        флаги             2    u16 LE: бит 0 — тело сжато zlib; прочие обязаны быть нулями
        длина тела        vint
        тело                   значения подряд, как едет (сжатое — сжатым)
        свёртка           8    XOR 8-байтовых слов тела как едет, u64 LE; хвост — нулями
        конечная магия    16   05 09 19 92 + 92 19 09 05 09 E1 CC B7 CB 13 07 00

    вырожденный («ничего не произошло») — целиком
        магия             4    09 F8 2F 02

Значение — `[u16 id][тело]`, little-endian. Длины, счётчики и номера строк — служебный varint
(7 бит на байт, младшие группы первыми, не длиннее 10 байт и не шире 64 бит). Числа-значения —
минимальным фиксированным типом, шире 64 бит — большое целое. Строки интернируются: первое
вхождение — текст и следующий номер, повтор — номер.

⚠ У значения нет своей длины: незнакомый id — отказ всего блока, пропустить нечем (строгий
режим 078). Записи структурного слоя (0x0022) читаются как `Record(метка, поля)`, без толкования
метки; мета-блок и чанки (0x0030, 0x004x) этому зеркалу не нужны и дают отказ «незнакомый id».
"""

import datetime as _dt
import struct
import zlib
from decimal import Decimal
from fractions import Fraction

# ───────────────────────── конверт ─────────────────────────

СТАРТ = b"\x09\xf8\x2f\x01"
ВЫРОЖДЕННЫЙ = b"\x09\xf8\x2f\x02"
КОНЕЦ = bytes.fromhex("05091992" "9219090509e1ccb7cb130700")
ВЕРСИЯ = 1
СЖАТО = 0x0001

_U16 = struct.Struct("<H")
_U32 = struct.Struct("<I")
_U64 = struct.Struct("<Q")
_I64 = struct.Struct("<q")
_F32 = struct.Struct("<f")
_F64 = struct.Struct("<d")

_ГОЛОВА = len(СТАРТ) + _U32.size + _U16.size        # до длины тела
_ХВОСТ = _U64.size + len(КОНЕЦ)                     # за телом
_VINT_БАЙТ = 10

# Предел блока по умолчанию — по РЕАЛЬНОМУ размеру тела (и расжатого тоже). У потребителя свой,
# обычно много меньше: настройки поставщиков передают свой предел.
ПРЕДЕЛ_ПО_УМОЛЧАНИЮ = 4 * 1024 * 1024 * 1024

# Предел вложенности — при укладке и при разборе. При разборе это дверь для мусора: чужой блок
# объявит вложенность в десять тысяч и положит процесс. Значение — как у зеркала SafeShell.
ПРЕДЕЛ_ГЛУБИНЫ = 100

# id типов. Числа зафиксированы форматом системы: своих номеров здесь не заводится.
NONE, FALSE, TRUE = 0x0000, 0x0001, 0x0002
I8, I16, I32, I64 = 0x0003, 0x0004, 0x0005, 0x0006
U8, U16, U32, U64 = 0x0007, 0x0008, 0x0009, 0x000A
BIG_INT, F32, F64 = 0x000D, 0x000E, 0x000F
TEXT, TEXT_REF, BYTES = 0x0010, 0x0011, 0x0012
DATETIME, TIMESPAN, DECIMAL, FRACTION = 0x0013, 0x0014, 0x0015, 0x0016
TUPLE, SET, LIST, DICT, RECORD = 0x0017, 0x0018, 0x0020, 0x0021, 0x0022

# Целые фиксированной ширины: id → (упаковка, наименьшее, наибольшее). Порядок подбора — от узких.
_ЦЕЛЫЕ = {
    I8: (struct.Struct("<b"), -2 ** 7, 2 ** 7 - 1),
    I16: (struct.Struct("<h"), -2 ** 15, 2 ** 15 - 1),
    I32: (struct.Struct("<i"), -2 ** 31, 2 ** 31 - 1),
    I64: (struct.Struct("<q"), -2 ** 63, 2 ** 63 - 1),
    U8: (struct.Struct("<B"), 0, 2 ** 8 - 1),
    U16: (struct.Struct("<H"), 0, 2 ** 16 - 1),
    U32: (struct.Struct("<I"), 0, 2 ** 32 - 1),
    U64: (struct.Struct("<Q"), 0, 2 ** 64 - 1),
}
_БЕЗЗНАКОВЫЕ = (U8, U16, U32, U64)
_ЗНАКОВЫЕ = (I8, I16, I32, I64)

_ЭПОХА_UTC = _dt.datetime(1970, 1, 1, tzinfo=_dt.timezone.utc)
_ЭПОХА = _dt.datetime(1970, 1, 1)


class Record:
    """Запись 078 (0x0022): помеченный кортеж. Метку базовый слой не толкует."""

    __slots__ = ("label", "fields")

    def __init__(self, label, fields):
        object.__setattr__(self, "label", label)
        object.__setattr__(self, "fields", tuple(fields))

    def __setattr__(self, имя, значение):
        raise AttributeError("Record неизменяема")

    def __eq__(self, другой):
        return (isinstance(другой, Record) and self.label == другой.label
                and self.fields == другой.fields)

    def __hash__(self):
        return hash((Record, self.label, self.fields))

    def __repr__(self):
        return "Record(%r, %r)" % (self.label, self.fields)


class SerialError(ValueError):
    """Не уложилось или не разобралось. Текст называет место: путь в значении или сдвиг."""


class BlockVersionError(SerialError):
    """Блок чужой версии формата: байты целы, но язык другой. Отдельно от порчи."""


class BlockCorruptError(SerialError):
    """Блок испорчен: магия, длина, свёртка, обрыв, незнакомый id."""


# ───────────────────────── служебные поля ─────────────────────────

def _vint(n):
    if n < 0:
        raise SerialError("служебное поле не бывает отрицательным: %d" % n)
    if n >= 2 ** 64:
        raise SerialError("служебное поле шире 64 бит: %d" % n)
    байты = bytearray()
    while n > 0x7F:
        байты.append((n & 0x7F) | 0x80)
        n >>= 7
    байты.append(n)
    return bytes(байты)


def _читать_vint(данные, место):
    """(число, сдвиг за ним). Не длиннее 10 байт и не шире 64 бит."""
    число = 0
    for номер in range(_VINT_БАЙТ):
        if место + номер >= len(данные):
            raise BlockCorruptError("сдвиг %d: обрыв внутри служебного числа" % место)
        байт = данные[место + номер]
        число |= (байт & 0x7F) << (7 * номер)
        if not байт & 0x80:
            if число >= 2 ** 64:
                raise BlockCorruptError("сдвиг %d: служебное число шире 64 бит" % место)
            return число, место + номер + 1
    raise BlockCorruptError("сдвиг %d: служебное число длиннее %d байт" % (место, _VINT_БАЙТ))


def свёртка(тело):
    """XOR 8-байтовых слов тела, little-endian; неполное последнее слово добивается нулями.

    Пустое тело — ноль. Считается через `struct.iter_unpack` по добитому буферу: просто и
    без цикла по байтам в Python."""
    тело = bytes(тело)
    if not тело:
        return 0
    остаток = len(тело) % 8
    if остаток:
        тело += b"\x00" * (8 - остаток)
    x = 0
    for (слово,) in _U64.iter_unpack(тело):
        x ^= слово
    return x


def _микросекунды(промежуток):
    return (промежуток.days * 86400000000 + промежуток.seconds * 1000000
            + промежуток.microseconds)


# ───────────────────────── укладка ─────────────────────────

def dump_block(значения, compress=False, max_block_bytes=ПРЕДЕЛ_ПО_УМОЛЧАНИЮ):
    """Значения верхнего уровня — в один блок. Пустая последовательность — вырожденный блок."""
    значения = tuple(значения)
    if not значения:
        return ВЫРОЖДЕННЫЙ
    писатель = _Писатель()
    for номер, значение in enumerate(значения):
        писатель.значение(значение, "значение[%d]" % номер, 0)
    тело = bytes(писатель.выход)
    флаги = 0
    if compress:
        тело = zlib.compress(тело)
        флаги |= СЖАТО
    if len(тело) > max_block_bytes:
        raise SerialError("блок длиннее допустимого: тело %d байт при пределе %d"
                          % (len(тело), max_block_bytes))
    return b"".join((СТАРТ, _U32.pack(ВЕРСИЯ), _U16.pack(флаги), _vint(len(тело)), тело,
                     _U64.pack(свёртка(тело)), КОНЕЦ))


def dumps(значение, **настройки):
    """Ровно одно значение — в самодостаточный блок."""
    return dump_block((значение,), **настройки)


class _Писатель:
    """Контекст укладки одного блока: тело и таблица интернирования строк."""

    def __init__(self):
        self.выход = bytearray()
        self._строки = {}
        # Составные значения, внутри которых мы сейчас, — для отказа на кольце. Хранится сам
        # объект, а сравнение — тождеством: `id()` здесь не нужен.
        self._путь = []

    def _id(self, код):
        self.выход += _U16.pack(код)

    def значение(self, з, где, глубина):
        if глубина > ПРЕДЕЛ_ГЛУБИНЫ:
            raise SerialError("%s: вложенность глубже %d — либо структура такая, либо в ней "
                              "кольцо" % (где, ПРЕДЕЛ_ГЛУБИНЫ))
        if з is None:
            return self._id(NONE)
        # ⚠ Булево ДО целого: `True` в Python — подвид целого.
        if з is True:
            return self._id(TRUE)
        if з is False:
            return self._id(FALSE)
        if isinstance(з, int):
            return self._целое(з)
        if isinstance(з, float):
            self._id(F64)
            self.выход += _F64.pack(з)
            return None
        if isinstance(з, str):
            return self._текст(з, где)
        if isinstance(з, (bytes, bytearray, memoryview)):
            данные = bytes(з)
            self._id(BYTES)
            self.выход += _vint(len(данные)) + данные
            return None
        # ⚠ datetime раньше даты: он её подвид. Голой даты и голого времени в 078 нет.
        if isinstance(з, _dt.datetime):
            return self._дата_время(з)
        if isinstance(з, _dt.timedelta):
            self._id(TIMESPAN)
            self.выход += _I64.pack(_микросекунды(з))
            return None
        if isinstance(з, Decimal):
            self._id(DECIMAL)
            return self._текст(str(з), где)
        if isinstance(з, Fraction):
            self._id(FRACTION)
            self._большое_тело(з.numerator)
            self._большое_тело(з.denominator)
            return None
        if isinstance(з, Record):
            with self._внутрь(з, где):
                self._id(RECORD)
                self.выход += _vint(з.label) + _vint(len(з.fields))
                for номер, поле in enumerate(з.fields):
                    self.значение(поле, "%s.поле[%d]" % (где, номер), глубина + 1)
            return None
        if isinstance(з, (list, tuple, set, frozenset)):
            код = LIST if isinstance(з, list) else TUPLE if isinstance(з, tuple) else SET
            with self._внутрь(з, где):
                self._id(код)
                self.выход += _vint(len(з))
                for номер, элемент in enumerate(з):
                    self.значение(элемент, "%s[%d]" % (где, номер), глубина + 1)
            return None
        if isinstance(з, dict):
            with self._внутрь(з, где):
                self._id(DICT)
                self.выход += _vint(len(з))
                for ключ, элемент in з.items():
                    self.значение(ключ, "%s.ключ" % где, глубина + 1)
                    self.значение(элемент, "%s[%r]" % (где, ключ), глубина + 1)
            return None
        raise SerialError("%s: значение вида %s в 078 не укладывается. Допустимы: None, bool, "
                          "int, float, str, bytes, datetime, timedelta, Decimal, Fraction, "
                          "list, tuple, set, frozenset, dict, Record" % (где, type(з).__name__))

    def _внутрь(self, з, где):
        писатель = self

        class _Вход:
            def __enter__(self_):
                if any(з is тот for тот in писатель._путь):
                    raise SerialError("%s: значение содержит само себя — кольцо в 078 не "
                                      "укладывается" % где)
                писатель._путь.append(з)

            def __exit__(self_, *_):
                писатель._путь.pop()
                return False

        return _Вход()

    def _целое(self, з):
        for код in (_БЕЗЗНАКОВЫЕ if з >= 0 else _ЗНАКОВЫЕ):
            упаковка, наименьшее, наибольшее = _ЦЕЛЫЕ[код]
            if наименьшее <= з <= наибольшее:
                self._id(код)
                self.выход += упаковка.pack(з)
                return None
        self._id(BIG_INT)
        self._большое_тело(з)
        return None

    def _большое_тело(self, з):
        """[байт знака 0/1][vint длина][магнитуда LE]; ноль — один нулевой байт магнитуды."""
        магнитуда = -з if з < 0 else з
        длина = max(1, (магнитуда.bit_length() + 7) // 8)
        self.выход.append(1 if з < 0 else 0)
        self.выход += _vint(длина) + магнитуда.to_bytes(длина, "little")

    def _текст(self, з, где):
        номер = self._строки.get(з)
        if номер is not None:
            self._id(TEXT_REF)
            self.выход += _vint(номер)
            return None
        try:
            данные = з.encode("utf-8")
        except UnicodeEncodeError as e:
            raise SerialError("%s: текст не укладывается в UTF-8 (%s)" % (где, e))
        self._строки[з] = len(self._строки)
        self._id(TEXT)
        self.выход += _vint(len(данные)) + данные
        return None

    def _дата_время(self, з):
        """[i64 микросекунды от эпохи][u8: 1 — с поясом (переведено в UTC), 0 — без]."""
        if з.tzinfo is not None and з.utcoffset() is not None:
            сдвиг, пояс = з - _ЭПОХА_UTC, 1
        else:
            сдвиг, пояс = з - _ЭПОХА, 0
        self._id(DATETIME)
        self.выход += _I64.pack(_микросекунды(сдвиг))
        self.выход.append(пояс)


# ───────────────────────── разбор ─────────────────────────

def load_block(данные, offset=0, max_block_bytes=ПРЕДЕЛ_ПО_УМОЛЧАНИЮ):
    """Один блок с места `offset` → (значения верхнего уровня, сдвиг за блоком).

    Вырожденный блок — пустой кортеж. Целостность (длина, свёртка, конечная магия)
    проверяется ДО расжатия и разбора: иначе порча дала бы правдоподобный мусор."""
    данные = memoryview(bytes(данные) if isinstance(данные, bytearray) else данные)
    магия = bytes(данные[offset:offset + len(СТАРТ)])
    if магия == ВЫРОЖДЕННЫЙ:
        return (), offset + len(ВЫРОЖДЕННЫЙ)
    if len(магия) < len(СТАРТ):
        raise BlockCorruptError("сдвиг %d: обрыв на стартовой магии" % offset)
    if магия != СТАРТ:
        raise BlockCorruptError("сдвиг %d: чужие байты на месте стартовой магии — не блок 078"
                                % offset)
    if offset + _ГОЛОВА > len(данные):
        raise BlockCorruptError("сдвиг %d: обрыв на голове блока" % offset)
    (версия,) = _U32.unpack_from(данные, offset + len(СТАРТ))
    if версия != ВЕРСИЯ:
        raise BlockVersionError("сдвиг %d: версия формата %d, а читатель знает %d"
                                % (offset, версия, ВЕРСИЯ))
    (флаги,) = _U16.unpack_from(данные, offset + len(СТАРТ) + _U32.size)
    if флаги & ~СЖАТО:
        raise BlockCorruptError("сдвиг %d: в флагах заняты резервные биты: %#06x"
                                % (offset, флаги))
    длина, начало = _читать_vint(данные, offset + _ГОЛОВА)
    if длина > max_block_bytes:
        raise BlockCorruptError("сдвиг %d: объявлено тело %d байт при пределе %d"
                                % (offset, длина, max_block_bytes))
    конец_тела = начало + длина
    if конец_тела + _ХВОСТ > len(данные):
        raise BlockCorruptError("сдвиг %d: блок обещает %d байт тела, а данных меньше"
                                % (offset, длина))
    тело = данные[начало:конец_тела]
    (ожидаемая,) = _U64.unpack_from(данные, конец_тела)
    if bytes(данные[конец_тела + _U64.size:конец_тела + _ХВОСТ]) != КОНЕЦ:
        raise BlockCorruptError("сдвиг %d: конечная магия не сошлась" % offset)
    if свёртка(тело) != ожидаемая:
        raise BlockCorruptError("сдвиг %d: свёртка не сошлась" % offset)
    if флаги & СЖАТО:
        тело = memoryview(_расжать(тело, max_block_bytes))
    читатель = _Читатель(тело)
    значения = []
    while читатель.место < len(тело):
        значения.append(читатель.значение(0, False))
    return tuple(значения), конец_тела + _ХВОСТ


def loads(данные, max_block_bytes=ПРЕДЕЛ_ПО_УМОЛЧАНИЮ):
    """Ровно одно значение из ровно одного блока. Лишние байты и иное число значений — отказ."""
    значения, конец = load_block(данные, 0, max_block_bytes)
    if конец != len(данные):
        raise SerialError("после блока осталось %d лишних байт" % (len(данные) - конец))
    if len(значения) != 1:
        raise SerialError("в блоке %d значений, а ждали одно" % len(значения))
    return значения[0]


def load_stream(данные, max_block_bytes=ПРЕДЕЛ_ПО_УМОЛЧАНИЮ):
    """Поток блоков → (значения по блокам, потери: [(сдвиг, причина)]).

    Гранулярность потерь — блок: испорченный теряется целиком, следующий ищется сканом по
    стартовой четвёрке (обычной или вырожденной). Ложная магия внутри мусора обрабатывается тем
    же сканом. Чужая версия при скане — тоже потеря с причиной, а не отказ всего потока:
    ложная стартовая магия посреди мусора от неё неотличима. Вырожденные блоки значений не
    несут и в итог не попадают."""
    сырое = bytes(данные)
    блоки, потери, место = [], [], 0
    while место < len(сырое):
        try:
            значения, место_за = load_block(сырое, место, max_block_bytes)
        except SerialError as e:
            потери.append((место, str(e)))
            место = _следующая_магия(сырое, место + 1)
            continue
        if значения:
            блоки.append(значения)
        место = место_за
    return блоки, потери


def _следующая_магия(сырое, откуда):
    while True:
        место = сырое.find(СТАРТ[:3], откуда)
        if место < 0 or место + 4 > len(сырое):
            return len(сырое)
        if сырое[место + 3] in (СТАРТ[3], ВЫРОЖДЕННЫЙ[3]):
            return место
        откуда = место + 1


def _расжать(тело, предел):
    """Расжать, не выходя за предел: сжатое тело — тоже дверь для мусора."""
    распаковщик = zlib.decompressobj()
    try:
        вышло = распаковщик.decompress(bytes(тело), предел)
    except zlib.error as e:
        raise BlockCorruptError("сжатое тело не расжимается: %s" % e)
    if распаковщик.unconsumed_tail:
        raise BlockCorruptError("расжатое тело длиннее допустимого (%d байт)" % предел)
    if not распаковщик.eof:
        raise BlockCorruptError("сжатое тело оборвано")
    return вышло


class _Читатель:
    """Разбор тела одного блока; таблица строк — своя, сквозная на блок."""

    def __init__(self, тело):
        self.данные = тело
        self.место = 0
        self._строки = []

    def _взять(self, сколько, что):
        # ⚠ Дверь для мусора: битый вход объявит длину в эксабайт.
        if self.место + сколько > len(self.данные):
            raise BlockCorruptError("сдвиг тела %d: обещано %d байт под %s, осталось %d"
                                    % (self.место, сколько, что,
                                       max(0, len(self.данные) - self.место)))
        кусок = self.данные[self.место:self.место + сколько]
        self.место += сколько
        return кусок

    def _vint(self):
        число, self.место = _читать_vint(self.данные, self.место)
        return число

    def значение(self, глубина, хешируемое):
        """Одно значение. `хешируемое` — станет ключом или элементом множества: тогда
        множество восстанавливается как frozenset (формат set от frozenset не отличает)."""
        if глубина > ПРЕДЕЛ_ГЛУБИНЫ:
            raise BlockCorruptError("сдвиг тела %d: вложенность глубже %d"
                                    % (self.место, ПРЕДЕЛ_ГЛУБИНЫ))
        место = self.место
        (код,) = _U16.unpack(self._взять(_U16.size, "id типа"))
        if код == NONE:
            return None
        if код == FALSE:
            return False
        if код == TRUE:
            return True
        целое = _ЦЕЛЫЕ.get(код)
        if целое is not None:
            return целое[0].unpack(self._взять(целое[0].size, "целое"))[0]
        if код == BIG_INT:
            return self._большое_тело()
        if код == F64:
            return _F64.unpack(self._взять(8, "дробное"))[0]
        if код == F32:
            return _F32.unpack(self._взять(4, "дробное"))[0]
        if код == TEXT:
            сырое = self._взять(self._vint(), "текст")
            try:
                текст = str(сырое, "utf-8")
            except UnicodeDecodeError as e:
                raise BlockCorruptError("сдвиг тела %d: текст не UTF-8 (%s)" % (место, e))
            self._строки.append(текст)
            return текст
        if код == TEXT_REF:
            номер = self._vint()
            if номер >= len(self._строки):
                raise BlockCorruptError("сдвиг тела %d: ссылка на строку %d, встречено %d"
                                        % (место, номер, len(self._строки)))
            return self._строки[номер]
        if код == BYTES:
            return bytes(self._взять(self._vint(), "байты"))
        if код == DATETIME:
            (микро,) = _I64.unpack(self._взять(8, "дату-время"))
            пояс = self._взять(1, "признак пояса")[0]
            if пояс not in (0, 1):
                raise BlockCorruptError("сдвиг тела %d: признак пояса %d, бывает 0 или 1"
                                        % (место, пояс))
            try:
                return (_ЭПОХА_UTC if пояс else _ЭПОХА) + _dt.timedelta(microseconds=микро)
            except OverflowError:
                raise BlockCorruptError("сдвиг тела %d: дата-время вне лет 1–9999" % место)
        if код == TIMESPAN:
            (микро,) = _I64.unpack(self._взять(8, "интервал"))
            try:
                return _dt.timedelta(microseconds=микро)
            except OverflowError:
                raise BlockCorruptError("сдвиг тела %d: интервал вне диапазона" % место)
        if код == DECIMAL:
            текст = self.значение(глубина + 1, False)
            if not isinstance(текст, str):
                raise BlockCorruptError("сдвиг тела %d: у Decimal тело не строка" % место)
            try:
                return Decimal(текст)
            except ArithmeticError:
                raise BlockCorruptError("сдвиг тела %d: Decimal не разбирается: %r"
                                        % (место, текст))
        if код == FRACTION:
            числитель, знаменатель = self._большое_тело(), self._большое_тело()
            if знаменатель == 0:
                raise BlockCorruptError("сдвиг тела %d: дробь с нулём внизу" % место)
            return Fraction(числитель, знаменатель)
        if код in (LIST, TUPLE, SET):
            сколько = self._vint()
            # Каждый элемент — минимум два байта id: больше объявить нечем.
            if self.место + 2 * сколько > len(self.данные):
                raise BlockCorruptError("сдвиг тела %d: объявлено %d элементов, байт меньше"
                                        % (место, сколько))
            элементы = [self.значение(глубина + 1, хешируемое or код == SET)
                        for _ in range(сколько)]
            if код == LIST:
                return элементы
            if код == TUPLE:
                return tuple(элементы)
            try:
                return frozenset(элементы) if хешируемое else set(элементы)
            except TypeError:
                raise BlockCorruptError("сдвиг тела %d: в множестве нехешируемый элемент"
                                        % место)
        if код == DICT:
            сколько = self._vint()
            if self.место + 4 * сколько > len(self.данные):
                raise BlockCorruptError("сдвиг тела %d: объявлено %d пар, байт меньше"
                                        % (место, сколько))
            словарь = {}
            for _ in range(сколько):
                ключ = self.значение(глубина + 1, True)
                try:
                    словарь[ключ] = self.значение(глубина + 1, False)
                except TypeError:
                    raise BlockCorruptError("сдвиг тела %d: ключ словаря нехешируемый" % место)
            return словарь
        if код == RECORD:
            метка, сколько = self._vint(), self._vint()
            if self.место + 2 * сколько > len(self.данные):
                raise BlockCorruptError("сдвиг тела %d: объявлено %d полей, байт меньше"
                                        % (место, сколько))
            return Record(метка, [self.значение(глубина + 1, хешируемое)
                                  for _ in range(сколько)])
        raise BlockCorruptError("сдвиг тела %d: незнакомый id типа %#06x" % (место, код))

    def _большое_тело(self):
        знак = self._взять(1, "знак большого целого")[0]
        if знак not in (0, 1):
            raise BlockCorruptError("сдвиг тела %d: байт знака %d, бывает 0 или 1"
                                    % (self.место - 1, знак))
        магнитуда = int.from_bytes(self._взять(self._vint(), "большое целое"), "little")
        return -магнитуда if знак else магнитуда
