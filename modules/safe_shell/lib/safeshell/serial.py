# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Укладка значений в байты и обратно — формат 078 системы.

⚠ ЭТОТ СЛОЙ ОТВЕЧАЕТ РОВНО НА ОДИН ВОПРОС: «значения ↔ байты».

Чего он НЕ знает и знать не должен:

    про трубу         кто и как эти байты читает
    про память        влезет ли результат куда-нибудь

## Почему своя копия, а не общий код

Формат 078 — общий формат системы, и у либы своя его реализация НАМЕРЕННО: либа
самодостаточна и ставится куда угодно без системы. Синхронизация — по ФОРМАТУ, а
не по коду: блок читается в вакууме, и правильность доказывает golden-набор
системы (`tests/golden_078/`), который эта реализация пишет и читает байт в байт.

Точки подмены сериализатора нет и не будет: формат один.

## Блок

Единица укладки — БЛОК: последовательность значений верхнего уровня в конверте.

    обычный блок
        стартовая магия     4    09 F8 2F 01   (19920905 как u32 LE)
        версия формата      4    u32 LE
        флаги               2    u16 LE; бит 0 — тело сжато zlib, прочие — нули
        длина тела          vint
        тело                     значения подряд, сжатое или нет по флагу
        свёртка             8    XOR 8-байтовых слов тела КАК ЕДЕТ, u64 LE
        конечная магия      16   05 09 19 92 + константа B (12 байт)

    вырожденный блок («ничего не изменилось») — целиком
        магия               4    09 F8 2F 02

⚠ Стартовая магия взята ИЗ ЭТАЛОННЫХ БАЙТОВ, а не из текста документа 078. В §2
документа она записана как `89 04 30 01`, а golden-набор, которым проверяется
каждое зеркало, начинается с `09 F8 2F 01` — это и есть «19920905 как u32 LE»,
как документ сам её и описывает. Константа B документом не зафиксирована
(«фиксируется при реализации») и тоже взята из эталона. Где документ и эталон
расходятся, верен эталон: он и есть проверка каждого зеркала.

## Значение

    [u16 id типа][тело]

Порядок байт — little-endian везде. Длины, счётчики и номера интернирования —
служебный varint (7 бит на байт, младшие группы первыми, не больше 10 байт).
Числа-значения — минимальным фиксированным типом, не влезло в 64 бита — big-int.
Строки интернируются: первое вхождение в блоке пишет текст и получает номер,
повторное — только номер.

⚠ У значения НЕТ своей длины. Пропустить незнакомое значение внутри блока нечем,
поэтому незнакомый id — отказ всего блока, а не пропуск.
"""

from __future__ import annotations

import datetime as _dt
import struct
import zlib
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Any

# --- конверт ----------------------------------------------------------------

START = b"\x09\xf8\x2f\x01"
DEGENERATE = b"\x09\xf8\x2f\x02"
#: Конечная магия: дата байтами «05.09.19-92» и константа B.
END = bytes.fromhex("05091992" "9219090509e1ccb7cb130700")
VERSION = 1

#: Бит 0 флагов — тело сжато. Остальные биты обязаны быть нулями.
FLAG_COMPRESSED = 0x0001

_U16 = struct.Struct("<H")
_U32 = struct.Struct("<I")
_U64 = struct.Struct("<Q")

#: Голова обычного блока до длины тела: магия, версия, флаги.
FIXED_HEAD = len(START) + _U32.size + _U16.size
#: Хвост блока за телом: свёртка и конечная магия.
TAIL = _U64.size + len(END)
#: Varint длиннее этого — ошибка формата (контракт «не больше 64 бит»).
MAX_VARINT_BYTES = 10

#: Потолок блока по умолчанию — 4 ГиБ, как у транспорта системы.
#:
#: ⚠ По РЕАЛЬНОМУ размеру тела. Прежний канал держал потолок «с запасом на
#: base64», и после двоичного кадра этот запас стал просто неверным числом.
DEFAULT_MAX_BLOCK = 4 * 1024 * 1024 * 1024

# --- типы ---------------------------------------------------------------------


class Type:
    """Идентификаторы типов 078.

    ⚠ Числа зафиксированы форматом системы: они едут по проводу и читаются
    другими зеркалами (ядро, браузер). Своих номеров здесь не заводится.
    """

    NONE = 0x0000
    FALSE = 0x0001
    TRUE = 0x0002
    I8 = 0x0003
    I16 = 0x0004
    I32 = 0x0005
    I64 = 0x0006
    U8 = 0x0007
    U16 = 0x0008
    U32 = 0x0009
    U64 = 0x000A
    BIG_INT = 0x000D
    F32 = 0x000E
    F64 = 0x000F
    TEXT = 0x0010
    TEXT_REF = 0x0011
    BYTES = 0x0012
    DATETIME = 0x0013
    TIMESPAN = 0x0014
    DECIMAL = 0x0015
    FRACTION = 0x0016
    TUPLE = 0x0017
    SET = 0x0018
    LIST = 0x0020
    DICT = 0x0021
    RECORD = 0x0022


#: Фиксированные целые: id -> (структура, наименьшее, наибольшее).
_FIXED_INT = {
    Type.I8: (struct.Struct("<b"), -(2 ** 7), 2 ** 7 - 1),
    Type.I16: (struct.Struct("<h"), -(2 ** 15), 2 ** 15 - 1),
    Type.I32: (struct.Struct("<i"), -(2 ** 31), 2 ** 31 - 1),
    Type.I64: (struct.Struct("<q"), -(2 ** 63), 2 ** 63 - 1),
    Type.U8: (struct.Struct("<B"), 0, 2 ** 8 - 1),
    Type.U16: (struct.Struct("<H"), 0, 2 ** 16 - 1),
    Type.U32: (struct.Struct("<I"), 0, 2 ** 32 - 1),
    Type.U64: (struct.Struct("<Q"), 0, 2 ** 64 - 1),
}
#: Порядок подбора минимальной укладки — сначала узкие.
_UNSIGNED_ORDER = (Type.U8, Type.U16, Type.U32, Type.U64)
_SIGNED_ORDER = (Type.I8, Type.I16, Type.I32, Type.I64)

_F32 = struct.Struct("<f")
_F64 = struct.Struct("<d")
_I64 = struct.Struct("<q")

_EPOCH_AWARE = _dt.datetime(1970, 1, 1, tzinfo=_dt.timezone.utc)
_EPOCH_NAIVE = _dt.datetime(1970, 1, 1)

#: Предел вложенности — и при укладке, и при разборе.
#:
#: ⚠ При РАЗБОРЕ это дверь для мусора: чужой блок объявит вложенность в десять
#: тысяч и положит процесс одним лишь заголовком. При укладке он ловит слишком
#: глубокое дерево до того, как Python бросит RecursionError на случайной
#: глубине и без объяснения.
MAX_DEPTH = 100


@dataclass(frozen=True)
class Record:
    """Запись 078 (0x0022): помеченный кортеж.

    Базовый слой метку не толкует — виды записей держит тот, кто их заводит.
    Запись отличима от кортежа с тем же содержимым по типу.
    """

    label: int
    fields: tuple


class SerialError(Exception):
    """Не удалось уложить или разобрать.

    ⚠ Отказ обязан называть МЕСТО: путь в значении при укладке, сдвиг при
    разборе. Разбор чужих байтов — место, где ошибка вероятна, и «что-то пошло
    не так» здесь бесполезно.
    """


class BlockVersionError(SerialError):
    """Блок чужой версии формата.

    ⚠ Это РАСХОЖДЕНИЕ сторон, а не порча: байты целы, но говорят на другом
    языке. Разбирать наполовину хуже, чем честно отказать.
    """


class BlockCorruptError(SerialError):
    """Блок испорчен: магия, длина, свёртка, обрыв.

    ⚠ Отдельный род от расхождения версий: на порчу и на расхождение
    реагируют по-разному, и смешивать их в одно исключение значило бы
    заставить вызывающего разбирать текст.
    """


# --- varint -------------------------------------------------------------------


def _vint(n: int) -> bytes:
    """Служебный varint: 7 бит на байт, старший бит — «есть продолжение»."""
    if n < 0:
        raise SerialError(f"служебное поле не может быть отрицательным: {n}")
    out = bytearray()
    while True:
        байт = n & 0x7F
        n >>= 7
        if n:
            out.append(байт | 0x80)
        else:
            out.append(байт)
            return bytes(out)


def read_vint(data, offset: int) -> tuple[int, int]:
    """Прочитать служебный varint. Возвращает число и сдвиг за ним."""
    value = 0
    сдвиг = 0
    for номер in range(MAX_VARINT_BYTES):
        место = offset + номер
        if место >= len(data):
            raise BlockCorruptError(f"сдвиг {offset}: обрыв внутри служебного числа")
        байт = data[место]
        value |= (байт & 0x7F) << сдвиг
        if not байт & 0x80:
            if value >= 2 ** 64:
                raise BlockCorruptError(
                    f"сдвиг {offset}: служебное число шире 64 бит"
                )
            return value, место + 1
        сдвиг += 7
    raise BlockCorruptError(
        f"сдвиг {offset}: служебное число длиннее {MAX_VARINT_BYTES} байт"
    )


# --- свёртка ------------------------------------------------------------------

#: Кусок, которым считается свёртка. Кратен восьми — иначе куски сдвинули бы
#: слова. Величина — компромисс: крупнее — дороже последнее складывание пополам,
#: мельче — больше оборотов цикла в Python.
_КУСОК_СВЁРТКИ = 64 * 1024


def checksum(тело) -> int:
    """XOR-свёртка 8-байтовых слов, little-endian; хвост добивается нулями.

    ⚠ Считается не циклом по словам, а длинными числами внутри C. XOR
    сочетателен, поэтому тело режется на куски по `_КУСОК_СВЁРТКИ` байт (кратно
    восьми), куски как числа складываются XOR-ом в одно число длиной в кусок,
    а оно уже складывается пополам до одного слова. На десятке мегабайт это
    миллисекунды, а не цикл в миллион итераций, и без сдвигов всего тела как
    одного огромного числа.

    Добивка нулями записана в эталоне 078 (пустое тело даёт ноль, неполное
    последнее слово — те же байты с нулями сверху), а не только в тексте.
    Короткий последний кусок добивается сам: в little-endian недостающие байты
    — нули в старших разрядах.
    """
    if not len(тело):
        return 0
    вид = memoryview(тело)
    x = 0
    for начало in range(0, len(вид), _КУСОК_СВЁРТКИ):
        x ^= int.from_bytes(вид[начало : начало + _КУСОК_СВЁРТКИ], "little")
    слов = (min(len(вид), _КУСОК_СВЁРТКИ) + 7) // 8
    while слов > 1:
        if слов % 2:
            слов += 1
        половина = слов // 2
        бит = половина * 64
        x = (x & ((1 << бит) - 1)) ^ (x >> бит)
        слов = половина
    return x


# --- укладка ------------------------------------------------------------------


def dump_block(
    values,
    *,
    compress: bool = False,
    max_block_bytes: int = DEFAULT_MAX_BLOCK,
) -> bytes:
    """Значения верхнего уровня — в один блок.

    Пустая последовательность — ВЫРОЖДЕННЫЙ блок (4 байта): «ничего не
    произошло» — это сведение, а не отсутствие сведений.
    """
    values = tuple(values)
    if not values:
        return DEGENERATE
    писатель = _Writer()
    for номер, value in enumerate(values):
        писатель.value(value, f"значение[{номер}]", 0)
    # Без промежуточной копии: склейка ниже возьмёт буфер как есть.
    тело = писатель.out
    флаги = 0
    if compress:
        тело = zlib.compress(тело)
        флаги |= FLAG_COMPRESSED
    if len(тело) > max_block_bytes:
        # ⚠ Отказ НА УКЛАДКЕ, а не усечение и не падение читателя на той
        # стороне. Предел считается по реальному телу — так, как оно поедет.
        raise SerialError(
            f"блок длиннее допустимого: тело {len(тело)} байт при пределе "
            f"{max_block_bytes}"
        )
    return b"".join(
        (
            START,
            _U32.pack(VERSION),
            _U16.pack(флаги),
            _vint(len(тело)),
            тело,
            _U64.pack(checksum(тело)),
            END,
        )
    )


def dump(value: Any, **options) -> bytes:
    """Ровно одно значение — в самодостаточный блок."""
    return dump_block((value,), **options)


class _Writer:
    """Контекст укладки одного блока: тело и таблица интернирования строк.

    ⚠ Живёт ровно один вызов `dump_block`: номера строк сквозные на блок и
    за его пределами ничего не значат.
    """

    def __init__(self) -> None:
        self.out = bytearray()
        self._строки: dict[str, int] = {}
        #: Объекты, внутри которых мы СЕЙЧАС находимся, — на пути вниз, а не
        #: все виденные. Один объект в двух ветках законен и уложится дважды;
        #: встретить его внутри самого себя — нельзя.
        self._на_пути: set[int] = set()

    def _id(self, код: int) -> None:
        self.out += _U16.pack(код)

    def value(self, value: Any, путь: str, глубина: int) -> None:
        if глубина > MAX_DEPTH:
            raise SerialError(
                f"{путь}: вложенность глубже {MAX_DEPTH}. "
                "Либо структура и правда такая, либо в ней кольцо"
            )
        if value is None:
            self._id(Type.NONE)
            return
        # ⚠ Булево ДО целого: в Python `True` есть подвид целого, и проверка
        # на целое поймала бы его первой, превратив в единицу.
        if value is True:
            self._id(Type.TRUE)
            return
        if value is False:
            self._id(Type.FALSE)
            return
        if isinstance(value, int):
            self._int(value)
            return
        if isinstance(value, float):
            self._id(Type.F64)
            self.out += _F64.pack(value)
            return
        if isinstance(value, str):
            self._text(value, путь)
            return
        if isinstance(value, (bytes, bytearray, memoryview)):
            данные = bytes(value)
            self._id(Type.BYTES)
            self.out += _vint(len(данные))
            self.out += данные
            return
        # ⚠ datetime раньше всякой проверки на дату: он её подвид. Голая дата
        # (без времени) в наборе 078 отсутствует и отказывает ниже.
        if isinstance(value, _dt.datetime):
            self._datetime(value)
            return
        if isinstance(value, _dt.timedelta):
            self._id(Type.TIMESPAN)
            self.out += _I64.pack(_микросекунды(value))
            return
        if isinstance(value, Decimal):
            # Каноническое строковое представление, без потерь и без float.
            self._id(Type.DECIMAL)
            self._text(str(value), путь)
            return
        if isinstance(value, Fraction):
            self._id(Type.FRACTION)
            self._big_body(value.numerator)
            self._big_body(value.denominator)
            return
        if isinstance(value, Record):
            self._enter(value, путь)
            try:
                self._id(Type.RECORD)
                self.out += _vint(value.label)
                self.out += _vint(len(value.fields))
                for номер, поле in enumerate(value.fields):
                    self.value(поле, f"{путь}.поле[{номер}]", глубина + 1)
            finally:
                self._leave(value)
            return
        if isinstance(value, (list, tuple, set, frozenset)):
            код = (
                Type.LIST if isinstance(value, list)
                else Type.TUPLE if isinstance(value, tuple)
                else Type.SET
            )
            self._enter(value, путь)
            try:
                self._id(код)
                self.out += _vint(len(value))
                for номер, item in enumerate(value):
                    self.value(item, f"{путь}[{номер}]", глубина + 1)
            finally:
                self._leave(value)
            return
        if isinstance(value, dict):
            self._enter(value, путь)
            try:
                self._id(Type.DICT)
                self.out += _vint(len(value))
                for ключ, item in value.items():
                    # Ключи — любые значения: ограничения ключей — дело слоя
                    # данных, а не формата.
                    self.value(ключ, f"{путь}.ключ", глубина + 1)
                    self.value(item, f"{путь}[{ключ!r}]", глубина + 1)
            finally:
                self._leave(value)
            return
        raise SerialError(
            f"{путь}: значение вида {type(value).__name__} уложить нечем. "
            "Допустимы: пустота, булево, целое, дробное, текст, байты, "
            "дата-время, интервал, Decimal, Fraction, список, кортеж, "
            "множество, словарь, запись"
        )

    # -- составные: кольца ----------------------------------------------------

    def _enter(self, value: Any, путь: str) -> None:
        """Отказать, если значение лежит внутри самого себя.

        ⚠ Кольцо — ошибка отправителя, а не данные. Восстанавливать граф на
        той стороне мы не будем: там ждут данные, а не граф.
        """
        if id(value) in self._на_пути:
            raise SerialError(
                f"{путь}: значение содержит само себя. Кольцевые ссылки уложить "
                "нельзя - разорвите кольцо или передайте ссылку отдельным полем"
            )
        self._на_пути.add(id(value))

    def _leave(self, value: Any) -> None:
        self._на_пути.discard(id(value))

    # -- примитивы -------------------------------------------------------------

    def _int(self, value: int) -> None:
        """Минимальным фиксированным типом; шире 64 бит — big-int.

        Подбор — каскад по диапазону, не настройка: ширина укладки деталь
        записи, а не семантика, и читатель примет любую.
        """
        порядок = _UNSIGNED_ORDER if value >= 0 else _SIGNED_ORDER
        for код in порядок:
            упаковка, наименьшее, наибольшее = _FIXED_INT[код]
            if наименьшее <= value <= наибольшее:
                self._id(код)
                self.out += упаковка.pack(value)
                return
        self._id(Type.BIG_INT)
        self._big_body(value)

    def _big_body(self, value: int) -> None:
        """[байт знака][vint длина][магнитуда LE]. Ноль — один нулевой байт."""
        магнитуда = -value if value < 0 else value
        длина = max(1, (магнитуда.bit_length() + 7) // 8)
        self.out.append(1 if value < 0 else 0)
        self.out += _vint(длина)
        self.out += магнитуда.to_bytes(длина, "little")

    def _text(self, value: str, путь: str) -> None:
        номер = self._строки.get(value)
        if номер is not None:
            self._id(Type.TEXT_REF)
            self.out += _vint(номер)
            return
        try:
            данные = value.encode("utf-8")
        except UnicodeEncodeError as беда:
            raise SerialError(
                f"{путь}: текст не укладывается в UTF-8 ({беда}). "
                "Вероятно, в нём одинокие суррогаты - их место в наборе байтов"
            ) from None
        # Номер получает именно это вхождение: читатель нумерует встреченные
        # тексты тем же порядком.
        self._строки[value] = len(self._строки)
        self._id(Type.TEXT)
        self.out += _vint(len(данные))
        self.out += данные

    def _datetime(self, value: _dt.datetime) -> None:
        """[i64 микросекунды от эпохи UTC][u8: 1 — с поясом, 0 — без].

        С поясом — переводится в UTC: пояс не едет, едет момент. Без пояса
        пишется как есть, флагом 0.
        """
        if value.tzinfo is not None and value.utcoffset() is not None:
            сдвиг = value - _EPOCH_AWARE
            пояс = 1
        else:
            сдвиг = value - _EPOCH_NAIVE
            пояс = 0
        self._id(Type.DATETIME)
        self.out += _I64.pack(_микросекунды(сдвиг))
        self.out.append(пояс)


def _микросекунды(промежуток: _dt.timedelta) -> int:
    return (
        промежуток.days * 86_400_000_000
        + промежуток.seconds * 1_000_000
        + промежуток.microseconds
    )


# --- разбор -------------------------------------------------------------------


def head_flags(head) -> int:
    """Флаги из уже проверенной головы (`parse_head`)."""
    return _U16.unpack_from(head, len(START) + _U32.size)[0]


def parse_head(head, max_block_bytes: int = DEFAULT_MAX_BLOCK) -> tuple[int, int]:
    """Проверить голову обычного блока и вернуть (длина головы, длина тела).

    Голова — магия, версия, флаги и varint длины. Нужна читателю потока: по
    ней он узнаёт, сколько байт дочитать, ДО того как выделит под них память.

    ⚠ Длина сверх предела — отказ по заголовку: битый блок объявит эксабайт,
    и попытка его прочитать положит процесс.
    """
    if len(head) < len(START):
        raise BlockCorruptError("обрыв на стартовой магии блока")
    магия = bytes(head[: len(START)])
    if магия == DEGENERATE:
        raise BlockCorruptError("вырожденный блок там, где ждали значения")
    if магия != START:
        raise BlockCorruptError(
            "чужие байты на месте стартовой магии: не блок 078 или рассинхрон"
        )
    if len(head) < FIXED_HEAD:
        raise BlockCorruptError("обрыв на голове блока")
    (версия,) = _U32.unpack_from(head, len(START))
    if версия != VERSION:
        raise BlockVersionError(
            f"версия формата блока {версия}, а читатель знает {VERSION}"
        )
    (флаги,) = _U16.unpack_from(head, len(START) + _U32.size)
    if флаги & ~FLAG_COMPRESSED:
        raise BlockCorruptError(
            f"в флагах блока заняты резервные биты: {флаги:#06x}"
        )
    длина, конец = read_vint(head, FIXED_HEAD)
    if длина > max_block_bytes:
        raise BlockCorruptError(
            f"объявленная длина тела больше допустимой: {длина} > {max_block_bytes}"
        )
    return конец, длина


def load_block(
    data,
    offset: int = 0,
    *,
    max_block_bytes: int = DEFAULT_MAX_BLOCK,
) -> tuple[tuple, int]:
    """Разобрать один блок с указанного места.

    Возвращает значения верхнего уровня и сдвиг сразу за блоком. Вырожденный
    блок — пустой кортеж.

    ⚠ Целостность проверяется ДО разбора и ДО расжатия: иначе порча дала бы не
    отказ, а правдоподобный мусор.
    """
    data = memoryview(data)
    if bytes(data[offset : offset + len(DEGENERATE)]) == DEGENERATE:
        return (), offset + len(DEGENERATE)
    голова, длина = parse_head(data[offset:], max_block_bytes)
    начало = offset + голова
    конец_тела = начало + длина
    if конец_тела + TAIL > len(data):
        raise BlockCorruptError(
            f"сдвиг {offset}: блок обещает {длина} байт тела, а данных меньше"
        )
    (флаги,) = _U16.unpack_from(data, offset + len(START) + _U32.size)
    values = load_parts(
        флаги,
        data[начало:конец_тела],
        data[конец_тела : конец_тела + TAIL],
        max_block_bytes=max_block_bytes,
        где=f"сдвиг {offset}: ",
    )
    return values, конец_тела + TAIL


def load_parts(
    флаги: int,
    тело,
    хвост,
    *,
    max_block_bytes: int = DEFAULT_MAX_BLOCK,
    где: str = "",
) -> tuple:
    """Разобрать блок, чья голова уже прочитана и проверена (`parse_head`).

    Нужна читателю потока: голову он читает отдельно, чтобы узнать длину, и
    склеивать её обратно с телом ради одного вызова значило бы лишний раз
    копировать всё тело.

    ⚠ Целостность проверяется ДО разбора и ДО расжатия: иначе порча дала бы не
    отказ, а правдоподобный мусор.
    """
    тело = memoryview(тело)
    хвост = memoryview(хвост)
    if len(хвост) != TAIL:
        raise BlockCorruptError(f"{где}обрыв на хвосте блока")
    (свёртка,) = _U64.unpack_from(хвост, 0)
    if bytes(хвост[_U64.size :]) != END:
        raise BlockCorruptError(f"{где}конечная магия блока не сошлась")
    if checksum(тело) != свёртка:
        raise BlockCorruptError(f"{где}свёртка блока не сошлась")
    if флаги & FLAG_COMPRESSED:
        тело = memoryview(_inflate(тело, max_block_bytes))
    читатель = _Reader(тело)
    values = []
    while читатель.pos < len(тело):
        values.append(читатель.value(0, hashable=False))
    return tuple(values)


def _inflate(тело, предел: int) -> bytes:
    """Расжать, не выходя за предел: сжатое тело — тоже дверь для мусора."""
    распаковщик = zlib.decompressobj()
    try:
        вышло = распаковщик.decompress(тело, предел)
    except zlib.error as беда:
        raise BlockCorruptError(f"сжатое тело не расжимается: {беда}") from None
    if распаковщик.unconsumed_tail:
        raise BlockCorruptError(
            f"расжатое тело длиннее допустимого ({предел} байт)"
        )
    if not распаковщик.eof:
        raise BlockCorruptError("сжатое тело оборвано")
    return вышло


def load_stream(
    data, *, max_block_bytes: int = DEFAULT_MAX_BLOCK
) -> tuple[list[tuple], list[tuple[int, str]]]:
    """Разобрать поток блоков, перешагивая испорченные.

    Возвращает значения по блокам и отчёт о потерях: (сдвиг, причина).

    ⚠ Гранулярность потерь — БЛОК. Испорченный блок теряется целиком, и
    следующий ищется сканом по стартовой магии. Ложное срабатывание магии
    внутри мусора обрабатывается тем же сканом: ложный «вырожденный» съест
    четыре байта, ложный «обычный» не сойдётся на свёртке или конечной магии.

    ⚠ Чужая версия при СКАНЕ — тоже потеря, а не отказ всего потока: ложная
    стартовая магия посреди мусора неотличима от блока чужой версии, и
    документ 078 прямо велит ложному «обычному» валиться на версии и сканировать
    дальше. Молчаливой эта потеря не становится: причина «версия» лежит в
    отчёте, и вызывающий видит её так же, как порчу. Отказ по версии без скана
    даёт `load_block`.
    """
    data = memoryview(data)
    блоки: list[tuple] = []
    потери: list[tuple[int, str]] = []
    #: Копия для поиска магии - только если понадобится скан.
    сырое: bytes | None = None
    сдвиг = 0
    while сдвиг < len(data):
        try:
            values, сдвиг_за = load_block(data, сдвиг, max_block_bytes=max_block_bytes)
        except SerialError as беда:
            потери.append((сдвиг, str(беда)))
            if сырое is None:
                сырое = bytes(data)
            сдвиг = _следующая_магия(сырое, сдвиг + 1)
            continue
        if values:
            блоки.append(values)
        сдвиг = сдвиг_за
    return блоки, потери


def _следующая_магия(сырое: bytes, откуда: int) -> int:
    """Сдвиг следующей стартовой четвёрки (обычной или вырожденной); нет — конец."""
    префикс = START[:3]
    while True:
        место = сырое.find(префикс, откуда)
        if место < 0 or место + 4 > len(сырое):
            return len(сырое)
        if сырое[место + 3] in (START[3], DEGENERATE[3]):
            return место
        откуда = место + 1


def load(data) -> Any:
    """Ровно одно значение из ровно одного блока. Лишние байты — отказ."""
    values, конец = load_block(data)
    if конец != len(data):
        raise SerialError(f"после блока осталось {len(data) - конец} лишних байт")
    if len(values) != 1:
        raise SerialError(f"в блоке {len(values)} значений, а ждали одно")
    return values[0]


class _Reader:
    """Разбор тела одного блока. Таблица строк — своя, сквозная на блок."""

    def __init__(self, тело: memoryview) -> None:
        self.data = тело
        self.pos = 0
        self._строки: list[str] = []

    def _need(self, сколько: int, что: str) -> None:
        """⚠ Дверь для мусора: битый вход объявит длину в эксабайт."""
        if self.pos + сколько > len(self.data):
            raise BlockCorruptError(
                f"сдвиг тела {self.pos}: обещано {сколько} байт под {что}, "
                f"а осталось {max(0, len(self.data) - self.pos)}"
            )

    def _vint(self) -> int:
        value, self.pos = read_vint(self.data, self.pos)
        return value

    def _take(self, сколько: int, что: str) -> memoryview:
        self._need(сколько, что)
        кусок = self.data[self.pos : self.pos + сколько]
        self.pos += сколько
        return кусок

    def value(self, глубина: int, hashable: bool) -> Any:
        """Одно значение.

        `hashable` — значение станет ключом словаря или элементом множества.
        Тогда множество восстанавливается как frozenset: изменяемое туда не
        кладётся, а формат set от frozenset не отличает.
        """
        if глубина > MAX_DEPTH:
            raise BlockCorruptError(
                f"сдвиг тела {self.pos}: вложенность глубже {MAX_DEPTH}. "
                "Похоже на порчу или на чужой формат"
            )
        место = self.pos
        self._need(_U16.size, "id типа")
        (код,) = _U16.unpack_from(self.data, self.pos)
        self.pos += _U16.size

        if код == Type.NONE:
            return None
        if код == Type.FALSE:
            return False
        if код == Type.TRUE:
            return True
        фиксированное = _FIXED_INT.get(код)
        if фиксированное is not None:
            упаковка = фиксированное[0]
            return упаковка.unpack(self._take(упаковка.size, "целое"))[0]
        if код == Type.BIG_INT:
            return self._big_body()
        if код == Type.F64:
            return _F64.unpack(self._take(_F64.size, "дробное"))[0]
        if код == Type.F32:
            return _F32.unpack(self._take(_F32.size, "дробное"))[0]
        if код == Type.TEXT:
            длина = self._vint()
            сырое = self._take(длина, "текст")
            try:
                текст = str(сырое, "utf-8")
            except UnicodeDecodeError as беда:
                raise BlockCorruptError(
                    f"сдвиг тела {место}: текст не разбирается как UTF-8 ({беда})"
                ) from None
            self._строки.append(текст)
            return текст
        if код == Type.TEXT_REF:
            номер = self._vint()
            if номер >= len(self._строки):
                raise BlockCorruptError(
                    f"сдвиг тела {место}: ссылка на строку {номер}, а встречено "
                    f"{len(self._строки)}"
                )
            return self._строки[номер]
        if код == Type.BYTES:
            длина = self._vint()
            return bytes(self._take(длина, "байты"))
        if код == Type.DATETIME:
            микро = _I64.unpack(self._take(_I64.size, "дату-время"))[0]
            пояс = self._take(1, "признак пояса")[0]
            try:
                if пояс == 1:
                    return _EPOCH_AWARE + _dt.timedelta(microseconds=микро)
                if пояс == 0:
                    return _EPOCH_NAIVE + _dt.timedelta(microseconds=микро)
            except OverflowError:
                raise BlockCorruptError(
                    f"сдвиг тела {место}: дата-время вне диапазона лет 1-9999"
                ) from None
            raise BlockCorruptError(
                f"сдвиг тела {место}: признак пояса {пояс}, а бывает 0 или 1"
            )
        if код == Type.TIMESPAN:
            микро = _I64.unpack(self._take(_I64.size, "интервал"))[0]
            try:
                return _dt.timedelta(microseconds=микро)
            except OverflowError:
                raise BlockCorruptError(
                    f"сдвиг тела {место}: интервал вне диапазона"
                ) from None
        if код == Type.DECIMAL:
            текст = self.value(глубина + 1, hashable=False)
            if not isinstance(текст, str):
                raise BlockCorruptError(
                    f"сдвиг тела {место}: у Decimal тело не строка"
                )
            try:
                return Decimal(текст)
            except ArithmeticError:
                raise BlockCorruptError(
                    f"сдвиг тела {место}: Decimal не разбирается: {текст!r}"
                ) from None
        if код == Type.FRACTION:
            числитель = self._big_body()
            знаменатель = self._big_body()
            if знаменатель == 0:
                raise BlockCorruptError(f"сдвиг тела {место}: дробь с нулём внизу")
            return Fraction(числитель, знаменатель)
        if код in (Type.LIST, Type.TUPLE, Type.SET):
            сколько = self._vint()
            # Каждый элемент — минимум два байта id: больше объявить нечем.
            self._need(сколько * _U16.size, "элементы")
            внутри = код == Type.SET
            элементы = [
                self.value(глубина + 1, hashable=внутри or hashable)
                for _ in range(сколько)
            ]
            if код == Type.LIST:
                return элементы
            if код == Type.TUPLE:
                return tuple(элементы)
            try:
                return frozenset(элементы) if hashable else set(элементы)
            except TypeError:
                raise BlockCorruptError(
                    f"сдвиг тела {место}: в множестве нехешируемый элемент"
                ) from None
        if код == Type.DICT:
            сколько = self._vint()
            self._need(сколько * 2 * _U16.size, "пары словаря")
            out: dict = {}
            for _ in range(сколько):
                ключ = self.value(глубина + 1, hashable=True)
                try:
                    out[ключ] = self.value(глубина + 1, hashable=False)
                except TypeError:
                    raise BlockCorruptError(
                        f"сдвиг тела {место}: ключ словаря нехешируемый"
                    ) from None
            return out
        if код == Type.RECORD:
            метка = self._vint()
            сколько = self._vint()
            self._need(сколько * _U16.size, "поля записи")
            return Record(
                метка,
                tuple(
                    self.value(глубина + 1, hashable=hashable)
                    for _ in range(сколько)
                ),
            )
        # ⚠ Незнакомый id — отказ всего блока, а не пропуск: у значения нет
        # своей длины, и перешагнуть «только его» нечем.
        raise BlockCorruptError(f"сдвиг тела {место}: незнакомый id типа {код:#06x}")

    def _big_body(self) -> int:
        знак = self._take(1, "знак большого целого")[0]
        if знак not in (0, 1):
            raise BlockCorruptError(
                f"сдвиг тела {self.pos - 1}: байт знака {знак}, а бывает 0 или 1"
            )
        длина = self._vint()
        магнитуда = int.from_bytes(self._take(длина, "большое целое"), "little")
        return -магнитуда if знак else магнитуда
