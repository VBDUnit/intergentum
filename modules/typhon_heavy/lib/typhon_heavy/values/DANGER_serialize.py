# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Граница процесса (слой 8): упаковка значения в байты и распаковка обратно.

Зачем: чтобы переслать данные между процессом-хозяином и процессом-исполнителем, значение надо
превратить в поток байтов (упаковка) и на другой стороне собрать заново (распаковка). Штатный
модуль Python (pickle) НЕ используем: его распаковка может исполнить произвольный код — это была бы
дыра ровно там, где мы строим безопасность. Поэтому свой формат с закрытым набором типов.

Работаем с тем же закрытым нативным набором, что и `DANGER_convert`: None, логическое, целое,
дробное, строка, байты, decimal.Decimal, список, словарь, кортеж, множество. Топология ссылок сохраняется полностью:
общий объект (виден из двух мест) остаётся одним и тем же, циклы (список внутри себя) конечны.

Формат — плоская таблица записей плюс номер главной записи, обрамлённая магическими метками:

    [МЕТКА-НАЧАЛО: 32 бита]   формат + версия (на будущее расширение)
    [сколько записей: 32 бита]
    далее каждая запись: [тег: 1 байт][данные]
        внутри списка/словаря/кортежа дети указаны НЕ напрямую, а номерами записей в таблице
    [номер главной записи: 32 бита]
    [МЕТКА-КОНЕЦ: 32 бита]

Все структурные числа (счётчики, длины, номера) — фиксированной ширины 32 бита: никакой возни с
«длиной длины» и никаких чисел-гуголов в полях длины.

Серотонин тратится понемногу на каждый шаг (плата за перевозку, линейная): за каждую запись, за
содержимое скаляра (байты числа, длина строки, цифры Decimal) и за каждую ссылку на ребёнка. Защиту
от слишком глубокой вложенности отдельно даёт `to_typhon` уже внутри исполнителя — здесь не дублируем.

И упаковка, и распаковка — циклом со своим списком работы, БЕЗ вложенных вызовов самих себя: глубокая
вложенность данных не переполнит системный стек ни при упаковке, ни при сборке.

Распаковщик считает вход НЕДОВЕРЕННЫМ (на стороне хозяина это выход исполнителя, где гонялся чужой
код): любой битый или враждебный байт даёт чистую ошибку PROTOCOL_VIOLATION, а не падение, зависание
или съедание памяти.
"""

import decimal
import struct

from ..serotonin import stress_square
from ..errors import TyphonError, ErrorKind

# ── Пороги гейтов по величине. Величина, ЗАЯВЛЕННАЯ ВХОДЯЩИМ ПОТОКОМ, — число от врага:
# верим худшему, что вход о себе заявил. Здесь гейт не формальность, а главная защита.
#
# _БАЙТЫ_БИТ — длина куска данных в потоке. Тяжело-честно — значение в единицы мегабайт;
#   ×10 → десятки. Порог 25 бит (32 МБ): за ним поток сам по себе подозрителен.
# _ЗАПИСИ_БИТ — число записей/элементов, заявленное потоком. Тяжело-честно миллион,
#   ×10 → 10 млн. Порог 22 бита (4.2 млн).
# _РАЗРЯДЫ_БИТ — разрядность целого, пришедшего потоком. Порог 13 бит (8192 разряда).
_РАЗРЯДЫ_БИТ = 13
_БАЙТЫ_БИТ = 25
_ЗАПИСИ_БИТ = 22



# Магические метки (по 32 бита). В начальной зашит номер версии формата: расширим формат —
# поднимем версию, и старый распаковщик честно отвергнет новый поток как «не та версия».
FORMAT_VERSION = 1
MAGIC_START = 0x54595300 | FORMAT_VERSION   # b"TYS\x01" — Typhon Serializer, версия 1
MAGIC_END = 0x54595345                      # b"TYSE" — метка конца кадра

# Теги типов записей.
_T_NONE = 0
_T_FALSE = 1
_T_TRUE = 2
_T_INT = 3
_T_FLOAT = 4
_T_STR = 5
_T_DEC = 6
_T_LIST = 7
_T_TUPLE = 8
_T_DICT = 9
_T_BYTES = 10
_T_SET = 11

# Виды Decimal.
_D_FINITE = 0
_D_INF = 1
_D_QNAN = 2   # тихий NaN
_D_SNAN = 3   # сигнальный NaN

_U32_MAX = 0xFFFFFFFF


def _violation(detail):
    """Чистая ошибка о повреждённых/враждебных данных. Сырое питоновское исключение наружу не уходит.

    Порча потока — дело хозяина: снаружи нейтральное `internal error`, как у
    `errors.protocol_violation`, подробность — в `debug`. Раньше русская подробность
    приклеивалась к тексту ошибки."""
    return TyphonError(ErrorKind.PROTOCOL_VIOLATION, "internal error",
                       debug="повреждённый поток упаковки: " + detail)


# ───────────────────────────── упаковка ─────────────────────────────

def _put_u32(serotonin, out, value):
    """Дописать беззнаковое 32-битное число (фиксированно, 4 байта, старший байт первым)."""
    serotonin.stress(1)                              # самозаряд слоя (≥1, до записи) — не полагаемся на pack
    if value < 0 or value > _U32_MAX:
        # Структурно невозможно при нормальных данных (сообщение и так не больше 4 ГБ); страховка.
        raise _violation("число не помещается в 32 бита при упаковке")
    out += struct.pack(">I", value)


def pack(serotonin, value):
    """Упаковать значение `value` (закрытый нативный набор) в байты, тратя серотонин.

    Сохраняет топологию: списки/словари/кортежи/множества запоминаем по тождеству объекта (это тот же самый
    объект, а не просто равный) и второй раз не записываем — ставим ссылку на уже выданный номер.
    Скаляры (число, строка и т.п.) пишем каждый раз заново: они неизменяемы, и «тот же или равный»
    для них неразличимо. Чужой тип (функция, frozenset, bytearray и пр.) → отказ.

    Сборка таблицы — циклом со своим списком работы: глубокая вложенность не переполнит стек.
    """
    order = []                 # объекты в порядке их номеров (номер = индекс в этом списке)
    container_index = {}       # id(контейнера) → его номер (для дедупликации общих/циклических)
    children = {}              # номер контейнера → список номеров детей (для словаря — пары номеров)
    worklist = []              # номера контейнеров, у которых ещё надо обойти детей

    def intern(obj):
        t = type(obj)
        if t is list or t is dict or t is tuple or t is set:
            key = id(obj)
            existing = container_index.get(key)
            if existing is not None:
                return existing                # уже записан — общая ссылка
            num = len(order)
            container_index[key] = num
            order.append(obj)
            worklist.append(num)               # детей обойдём позже, не рекурсией
            return num
        # скаляр: проверяем допустимость типа и заводим новый номер
        if obj is None or t is bool or t is int or t is float or t is str or t is bytes or t is decimal.Decimal:
            num = len(order)
            order.append(obj)
            return num
        # Имя питоновского класса наружу не отдаётся — см. DANGER_convert._reject.
        raise TyphonError(
            ErrorKind.TYPE, "unsupported type",
            debug="значение неподдерживаемого типа нельзя переслать между процессами")

    root_index = intern(value)
    while worklist:
        num = worklist.pop()
        obj = order[num]
        t = type(obj)
        if t is dict:
            pairs = []
            for k, v in obj.items():
                pairs.append((intern(k), intern(v)))
            children[num] = pairs
        else:                                  # список, кортеж или множество
            children[num] = [intern(c) for c in obj]

    out = bytearray()
    _put_u32(serotonin, out, MAGIC_START)
    _put_u32(serotonin, out, len(order))

    for num, obj in enumerate(order):
        t = type(obj)
        if obj is None:
            out.append(_T_NONE)
            serotonin.stress(1)
        elif t is bool:
            out.append(_T_TRUE if obj else _T_FALSE)
            serotonin.stress(1)
        elif t is int:
            nbytes = (obj.bit_length() + 7) // 8
            out.append(_T_INT)
            out.append(1 if obj < 0 else 0)
            _put_u32(serotonin, out, nbytes)
            if nbytes:
                out += abs(obj).to_bytes(nbytes, "big")
            serotonin.stress(1)
            serotonin.stress_magnitude(obj, _РАЗРЯДЫ_БИТ)   # гейт по САМОМУ числу
            # Списываем БИТЫ, а не производные байты: `(bit_length() + 7) // 8` — арифметика
            # над мерой, и её результат собрался бы до проверки. Битов ВОСЕМЬ РАЗ БОЛЬШЕ,
            # то есть цена выше — округление в сторону опасности.
            serotonin.stress(obj.bit_length())              # величина: разрядность числа
        # ⚠ Плата — ДО записи в поток. Раньше у float, str и bytes байты сначала дописывались,
        # а списание шло следом; у str и кодирование в UTF-8 шло до всякой платы.
        elif t is float:
            serotonin.stress(1)
            serotonin.stress(8)
            out.append(_T_FLOAT)
            out += struct.pack(">d", obj)
        elif t is str:
            # Длину в БАЙТАХ даёт только кодирование, поэтому гейт — по символам, до него:
            # байт в UTF-8 не больше четырёх на символ, и гейт ограничивает работу заранее.
            serotonin.stress(1)
            serotonin.stress_magnitude(len(obj), _БАЙТЫ_БИТ)
            raw = obj.encode("utf-8")
            serotonin.stress(len(raw))                  # величина — до записи в поток
            out.append(_T_STR)
            _put_u32(serotonin, out, len(raw))
            out += raw
        elif t is bytes:
            serotonin.stress(1)
            serotonin.stress_magnitude(len(obj), _БАЙТЫ_БИТ)
            serotonin.stress(len(obj))
            out.append(_T_BYTES)
            _put_u32(serotonin, out, len(obj))
            out += obj                               # байты — уже сырьё, кодировать нечего
        elif t is decimal.Decimal:
            _pack_decimal(serotonin, out, obj)       # сам списывает (слой helper'ов)
        elif t is list or t is tuple:
            kids = children[num]
            out.append(_T_LIST if t is list else _T_TUPLE)
            _put_u32(serotonin, out, len(kids))
            for ci in kids:
                _put_u32(serotonin, out, ci)
            serotonin.stress(1)
            serotonin.stress_magnitude(len(kids), _ЗАПИСИ_БИТ)
            serotonin.stress(len(kids))
        elif t is set:
            kids = children[num]
            out.append(_T_SET)
            _put_u32(serotonin, out, len(kids))
            for ci in kids:
                _put_u32(serotonin, out, ci)
            serotonin.stress(1)
            serotonin.stress_magnitude(len(kids), _ЗАПИСИ_БИТ)
            serotonin.stress(len(kids))
        else:  # dict
            pairs = children[num]
            out.append(_T_DICT)
            _put_u32(serotonin, out, len(pairs))
            for ki, vi in pairs:
                _put_u32(serotonin, out, ki)
                _put_u32(serotonin, out, vi)
            serotonin.stress(1)
            serotonin.stress_magnitude(len(pairs), _ЗАПИСИ_БИТ)
            serotonin.stress(len(pairs))
            serotonin.stress(len(pairs))   # пара: ключ и значение

    _put_u32(serotonin, out, root_index)
    _put_u32(serotonin, out, MAGIC_END)
    return bytes(out)


def _pack_int_field(serotonin, out, value):
    """Записать целое как [знак: 1 байт][сколько байт: 32 бита][байты]. Вернуть его стоимость в байтах."""
    serotonin.stress(1)                     # самозаряд слоя ДО to_bytes (аллокация nbytes байт)
    serotonin.stress_magnitude(value, _РАЗРЯДЫ_БИТ)    # гейт по САМОМУ числу, до арифметики
    serotonin.stress(value.bit_length())    # величина: разрядность (битами, не байтами — см. pack)
    nbytes = (value.bit_length() + 7) // 8
    out.append(1 if value < 0 else 0)
    _put_u32(serotonin, out, nbytes)
    if nbytes:
        out += abs(value).to_bytes(nbytes, "big")
    return nbytes



# ⚠ Перевод между цифрами и целым — КУСКАМИ. Через `int(текст)` / `str(целое)` целиком он
# упирался в стену CPython (`sys.set_int_max_str_digits`, по умолчанию 4300 цифр): Decimal
# длиннее от хоста ронял исполнитель сырым `ValueError`. Кусок в 1000 цифр под стеной при
# любой её настройке выше 1000. Плату за длину (в том числе квадратичную) вносит вызывающий
# ДО перевода.
_КУСОК_ЦИФР = 1000
_ОСНОВАНИЕ_КУСКА = 10 ** _КУСОК_ЦИФР


def _целое_из_цифр(digits):
    """Кортеж цифр 0..9 → целое, кусками по `_КУСОК_ЦИФР`."""
    целое = 0
    for начало in range(0, len(digits), _КУСОК_ЦИФР):
        кусок = digits[начало:начало + _КУСОК_ЦИФР]
        целое = целое * 10 ** len(кусок) + int("".join(str(d) for d in кусок))
    return целое


def _текст_целого(целое):
    """Неотрицательное целое → десятичный текст, кусками по `_КУСОК_ЦИФР`."""
    куски = []
    while целое >= _ОСНОВАНИЕ_КУСКА:
        целое, остаток = divmod(целое, _ОСНОВАНИЕ_КУСКА)
        куски.append("%0*d" % (_КУСОК_ЦИФР, остаток))
    куски.append(str(целое))
    return "".join(reversed(куски))

def _pack_decimal(serotonin, out, value):
    """Записать decimal.Decimal. Вернуть стоимость в серотонине.

    Конечное число: [тег][вид=конечный][знак][число — целое][показатель — целое].
    Бесконечность/NaN: [тег][вид][знак] и всё (содержимого нет).
    """
    serotonin.stress(1)                              # самозаряд слоя (≥1)
    sign, digits, exp = value.as_tuple()
    out.append(_T_DEC)
    if exp == "F":                              # бесконечность
        out.append(_D_INF)
        out.append(sign)
        return 1
    if exp == "n":                              # тихий NaN
        out.append(_D_QNAN)
        out.append(sign)
        return 1
    if exp == "N":                              # сигнальный NaN
        out.append(_D_SNAN)
        out.append(sign)
        return 1
    # конечное: число (коэффициент) и показатель — оба целые
    out.append(_D_FINITE)
    out.append(sign)
    # Плата за склейку цифр в целое — до склейки, по числу цифр. Раньше склейка шла даром,
    # а плата приходила позже, в `_pack_int_field`, уже по готовому числу.
    serotonin.stress(1)
    serotonin.stress_magnitude(len(digits), _РАЗРЯДЫ_БИТ)
    serotonin.stress(len(digits))
    # Склейка текста цифр в целое сверхлинейна по длине (миллион цифр — около секунды),
    # плата выше — линейная. Доплата — квадрат от длины, делённой на 40: у Decimal языка
    # (до 256 цифр) это десятки единиц, у мегабайтного коэффициента — выгорание до склейки.
    # Раньше остановить такую склейку могла только стена CPython на 4300 цифр, а хост вправе
    # её снять.
    stress_square(serotonin, len(digits) // 40)
    coeff = _целое_из_цифр(digits) if digits else 0
    cost_coeff = _pack_int_field(serotonin, out, coeff)
    cost_exp = _pack_int_field(serotonin, out, exp)
    return 1 + cost_coeff + cost_exp


# ───────────────────────────── распаковка ─────────────────────────────

class _Reader:
    """Курсор по байтам с проверкой границ. Вход недоверенный — любой выход за границу = ошибка."""

    __slots__ = ("data", "pos", "size", "serotonin")

    def __init__(self, serotonin, data):
        self.serotonin = serotonin
        self.data = data
        self.pos = 0
        self.size = len(data)

    def remaining(self):
        return self.size - self.pos

    def u32(self):
        self.serotonin.stress(1)                     # самозаряд слоя (≥1 на чтение)
        if self.pos + 4 > self.size:
            raise _violation("обрыв на чтении 32-битного числа")
        value = struct.unpack_from(">I", self.data, self.pos)[0]
        self.pos += 4
        return value

    def byte(self):
        self.serotonin.stress(1)                     # самозаряд слоя
        if self.pos + 1 > self.size:
            raise _violation("обрыв на чтении байта")
        b = self.data[self.pos]
        self.pos += 1
        return b

    def take(self, n):
        if n < 0 or self.pos + n > self.size:
            raise _violation("обрыв на чтении тела значения")
        self.serotonin.stress(1)                 # самозаряд ДО слайса (аллокация n байт)
        # `n` — длина куска в байтах, её мерка — порог длины байтов, как у вызывающих.
        # Раньше здесь стоял порог числа записей (22 бита): одна величина мерилась двумя
        # мерками, и кусок от 4 до 32 МБ платил здесь сверх порога, а у вызывающего — нет.
        self.serotonin.stress_magnitude(n, _БАЙТЫ_БИТ)
        self.serotonin.stress(n)
        chunk = self.data[self.pos:self.pos + n]
        self.pos += n
        return chunk


def unpack(serotonin, data):
    """Распаковать байты обратно в значение, тратя серотонин. Вход НЕДОВЕРЕННЫЙ.

    Любой битый или враждебный байт → чистая ошибка PROTOCOL_VIOLATION (без падения и зависания).
    Сборка — циклом, циклы данных безопасны (это обратные ссылки по номерам, не рекурсия).
    """
    if not isinstance(data, (bytes, bytearray)):
        raise _violation("ожидались байты")
    r = _Reader(serotonin, data)

    if r.u32() != MAGIC_START:
        raise _violation("не наш формат или другая версия сериализатора")
    count = r.u32()
    # Каждая запись — минимум 1 байт (тег). Заявленных записей не может быть больше, чем влезает.
    if count == 0:
        raise _violation("пустая таблица записей")
    if count > r.remaining():
        raise _violation("число записей больше, чем влезает в данные")

    # Декодируем записи в промежуточную форму: ('val', значение) для скаляров,
    # ('list'/'tuple', [номера]) и ('dict', [(ключ, значение)...]) для контейнеров.
    records = []
    for _ in range(count):
        # Пол за оборот — НАД цепочкой тегов: часть веток платит только через вызов
        # (`_read_int_field`, `_read_decimal`), и своей платы у оборота не было.
        serotonin.stress(1)                      # пол за запись: плата за сам шаг
        tag = r.byte()
        if tag == _T_NONE:
            records.append(("val", None)); serotonin.stress(1)
        elif tag == _T_FALSE:
            records.append(("val", False)); serotonin.stress(1)
        elif tag == _T_TRUE:
            records.append(("val", True)); serotonin.stress(1)
        elif tag == _T_INT:
            records.append(("val", _read_int_field(r, serotonin)))
        elif tag == _T_FLOAT:
            records.append(("val", struct.unpack(">d", r.take(8))[0])); serotonin.stress(1)
            serotonin.stress(8)
        elif tag == _T_STR:
            nbytes = r.u32()
            if nbytes > r.remaining():
                raise _violation("длина строки больше остатка данных")
            serotonin.stress(1)                  # плата за разбор UTF-8 — до разбора
            serotonin.stress_magnitude(nbytes, _БАЙТЫ_БИТ)
            serotonin.stress(nbytes)
            raw = r.take(nbytes)
            try:
                s = raw.decode("utf-8")
            except UnicodeDecodeError:
                raise _violation("строка не является корректным UTF-8")
            records.append(("val", s))
        elif tag == _T_BYTES:
            nbytes = r.u32()
            if nbytes > r.remaining():
                raise _violation("длина байтов больше остатка данных")
            serotonin.stress(1)
            serotonin.stress_magnitude(nbytes, _БАЙТЫ_БИТ)
            serotonin.stress(nbytes)
            records.append(("val", r.take(nbytes)))
        elif tag == _T_DEC:
            records.append(("val", _read_decimal(r, serotonin)))
        elif tag == _T_LIST or tag == _T_TUPLE:
            n = r.u32()
            if n > r.remaining() // 4:          # каждый номер ребёнка — 4 байта
                raise _violation("детей больше, чем влезает в данные")
            kids = [r.u32() for _ in range(n)]
            records.append(("list" if tag == _T_LIST else "tuple", kids))
            serotonin.stress(1)
            serotonin.stress_magnitude(n, _ЗАПИСИ_БИТ)
            serotonin.stress(n)
        elif tag == _T_SET:
            n = r.u32()
            if n > r.remaining() // 4:
                raise _violation("элементов множества больше, чем влезает в данные")
            kids = [r.u32() for _ in range(n)]
            records.append(("set", kids))
            serotonin.stress(1)
            serotonin.stress_magnitude(n, _ЗАПИСИ_БИТ)
            serotonin.stress(n)
        elif tag == _T_DICT:
            n = r.u32()
            if n > r.remaining() // 8:          # каждая пара — 8 байт (ключ+значение)
                raise _violation("пар словаря больше, чем влезает в данные")
            pairs = [(r.u32(), r.u32()) for _ in range(n)]
            records.append(("dict", pairs)); serotonin.stress(1)
            serotonin.stress_magnitude(n, _ЗАПИСИ_БИТ)
            serotonin.stress(n)
            serotonin.stress(n)   # пара: ключ и значение
        else:
            raise _violation("неизвестный тег типа %d" % tag)

    root = r.u32()
    if r.u32() != MAGIC_END:
        raise _violation("нет метки конца — данные обрезаны или повреждены")
    if r.remaining() != 0:
        raise _violation("лишние байты в хвосте")
    if root >= count:
        raise _violation("номер главной записи вне диапазона")

    # Проверяем, что все ссылки указывают на существующие записи (до сборки).
    for kind, payload in records:
        if kind == "list" or kind == "tuple" or kind == "set":
            for ci in payload:
                if ci >= count:
                    raise _violation("ссылка на несуществующую запись")
        elif kind == "dict":
            for ki, vi in payload:
                if ki >= count or vi >= count:
                    raise _violation("ссылка на несуществующую запись")

    return _reconstruct(serotonin, records, root, count)


def _read_int_field(r, serotonin):
    """Прочитать целое: [знак][сколько байт: 32 бита][байты]. Длина сверяется с остатком."""
    sign = r.byte()
    nbytes = r.u32()
    if nbytes > r.remaining():
        raise _violation("длина числа больше остатка данных")
    serotonin.stress(1)
    # Число ещё НЕ собрано: гейт ставим по длине, ЗАЯВЛЕННОЙ ПОТОКОМ (верим худшему, что
    # вход о себе заявил). Это и есть главная защита читающей стороны. Плата — до
    # `int.from_bytes`: раньше сборка числа шла первой, а гейт — после неё.
    serotonin.stress_magnitude(nbytes, _БАЙТЫ_БИТ)
    serotonin.stress(nbytes)                            # величина: столько байт прочтём
    raw = r.take(nbytes)
    magnitude = int.from_bytes(raw, "big") if nbytes else 0
    return -magnitude if sign else magnitude


def _read_decimal(r, serotonin):
    """Прочитать decimal.Decimal обратно из [вид][знак](+число+показатель для конечного)."""
    kind = r.byte()
    sign = r.byte()
    if sign not in (0, 1):
        raise _violation("неверный знак Decimal")
    if kind == _D_INF:
        serotonin.stress(1)
        return decimal.Decimal((sign, (0,), "F"))
    if kind == _D_QNAN:
        serotonin.stress(1)
        return decimal.Decimal((sign, (), "n"))
    if kind == _D_SNAN:
        serotonin.stress(1)
        return decimal.Decimal((sign, (), "N"))
    if kind != _D_FINITE:
        raise _violation("неизвестный вид Decimal %d" % kind)
    coeff = _read_int_field_value(r, serotonin)
    exp = _read_int_field_value(r, serotonin)
    if coeff < 0:
        raise _violation("коэффициент Decimal не может быть отрицательным")
    # Перевод целого в текст сверхлинеен по длине; плата за байты выше — линейная. Доплата
    # — квадрат от разрядности, делённой на 128 (`bit_length` — готовая длина в объекте, не
    # вычисление): обычный Decimal — десятки единиц, мегабайтный — выгорание до перевода.
    # Стена CPython (4300 цифр) остаётся лишь вторым рубежом.
    stress_square(serotonin, coeff.bit_length() // 128)
    try:
        текст = _текст_целого(coeff)
    except ValueError:
        # Длиннее предела CPython на перевод целого в текст (4300 цифр): честный Decimal
        # таким не бывает, а сырое питоновское исключение наружу уходить не должно.
        raise _violation("коэффициент Decimal длиннее предела CPython на перевод в текст")
    digits = tuple(int(c) for c in текст)
    try:
        return decimal.Decimal((sign, digits, exp))
    except (ValueError, decimal.InvalidOperation):
        raise _violation("невозможный Decimal")


def _read_int_field_value(r, serotonin):
    """Как _read_int_field, но возвращает чистое значение (для полей внутри Decimal)."""
    sign = r.byte()
    nbytes = r.u32()
    if nbytes > r.remaining():
        raise _violation("длина числа больше остатка данных")
    serotonin.stress(1)                                 # плата до сборки, как в _read_int_field
    serotonin.stress_magnitude(nbytes, _БАЙТЫ_БИТ)
    serotonin.stress(nbytes)
    raw = r.take(nbytes)
    magnitude = int.from_bytes(raw, "big") if nbytes else 0
    return -magnitude if sign else magnitude


def _reconstruct(serotonin, records, root, count):
    """Собрать значение из таблицы записей — циклом, без рекурсии.

    Этапы: (1) для скаляров значение уже готово; для списка/словаря заводим пустую оболочку; кортежи
    откладываем. (2) Собираем кортежи в порядке готовности их элементов (кортежи не могут образовать
    цикл сами по себе — любой цикл идёт через изменяемый список/словарь). (3) Наполняем оболочки
    списков и словарей, связывая по номерам. Циклы при этом безопасны: ссылка указывает на уже
    существующую оболочку.
    """
    serotonin.stress(1)                      # самозаряд слоя ∝ числу записей (ДО сборки графа)
    serotonin.stress_magnitude(count, _ЗАПИСИ_БИТ)
    serotonin.stress(count)
    built = [None] * count
    ready = [False] * count
    tuple_nums = []

    # Этап 1.
    for num in range(count):
        kind, payload = records[num]
        if kind == "val":
            built[num] = payload
            ready[num] = True
        elif kind == "list":
            built[num] = []                     # оболочка, наполним позже
            ready[num] = True                   # сама оболочка существует (наполнение — этап 3)
        elif kind == "dict":
            built[num] = {}
            ready[num] = True
        elif kind == "set":
            built[num] = set()                  # оболочка, наполним позже (этап 3)
            ready[num] = True
        else:                                   # tuple — отложить
            tuple_nums.append(num)

    # Этап 2: кортежи в порядке готовности (не рекурсия — повторяем проходы до полной сборки).
    pending = tuple_nums
    while pending:
        progressed = False
        still = []
        for num in pending:
            kids = records[num][1]
            if all(ready[ci] for ci in kids):
                built[num] = tuple(built[ci] for ci in kids)
                ready[num] = True
                progressed = True
            else:
                still.append(num)
        if not progressed:
            # остались кортежи, чьи элементы не готовы — это невозможный цикл только через кортежи
            raise _violation("невозможный цикл через кортежи")
        pending = still

    # Шаг 3: наполняем списки, словари и множества.
    for num in range(count):
        kind, payload = records[num]
        if kind == "list":
            target = built[num]
            for ci in payload:
                target.append(built[ci])
        elif kind == "dict":
            target = built[num]
            for ki, vi in payload:
                key = built[ki]
                try:
                    target[key] = built[vi]
                except TypeError:
                    raise _violation("ключ словаря не хэшируется")
        elif kind == "set":
            target = built[num]
            for ci in payload:
                try:
                    target.add(built[ci])
                except TypeError:
                    raise _violation("элемент множества не хэшируется")

    return built[root]
