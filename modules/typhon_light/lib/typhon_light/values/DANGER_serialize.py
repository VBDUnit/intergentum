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

from ..errors import TyphonError, ErrorKind
from ..serotonin import stress_square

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
# Коэффициент Decimal в кадре: 14000 бит ≈ 4200 цифр — ниже предела Python на перевод целого
# в строку (4300) и с огромным запасом над потолком точности типа (256 цифр).
_КОЭФФИЦИЕНТ_БИТ = 14000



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
    """Чистая ошибка о повреждённых/враждебных данных. Сырое питоновское исключение наружу не уходит."""
    return TyphonError(ErrorKind.PROTOCOL_VIOLATION, "corrupted data", debug="повреждённые упакованные данные: " + detail)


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
    Строки и байты — так же, по тождеству: одна строка-источник у многих совпадений едет один раз.
    Прочие скаляры (числа и т.п.) пишем каждый раз заново: они короткие. Чужой тип (функция, frozenset, bytearray и пр.) → отказ.

    Сборка таблицы — циклом со своим списком работы: глубокая вложенность не переполнит стек.
    """
    order = []                 # объекты в порядке их номеров (номер = индекс в этом списке)
    container_index = {}       # id(контейнера) → его номер (для дедупликации общих/циклических)
    children = {}              # номер контейнера → список номеров детей (для словаря — пары номеров)
    worklist = []              # номера контейнеров, у которых ещё надо обойти детей

    def intern(obj):
        serotonin.stress(1)                    # обход графа платит за каждый узел сам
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
        if t is str or t is bytes:
            # Строку и байты тоже пишем ОДИН раз на объект: сто совпадений `finditer` несут одну
            # и ту же строку-источник, и без этого кадр вырастал в сто её копий (письмо модуля
            # поиска по файлам). Тождество объекта — как у контейнеров; распаковка отдаёт один
            # объект на все ссылки, а неизменяемому это ничего не меняет.
            key = id(obj)
            existing = container_index.get(key)
            if existing is not None:
                return existing
            num = len(order)
            container_index[key] = num
            order.append(obj)
            return num
        # скаляр: проверяем допустимость типа и заводим новый номер
        if obj is None or t is bool or t is int or t is float or t is decimal.Decimal:
            num = len(order)
            order.append(obj)
            return num
        # Имя питоновского класса наружу не отдаётся — см. DANGER_convert._reject.
        raise TyphonError(
            ErrorKind.TYPE, "internal error", debug="значение неподдерживаемого типа нельзя переслать между процессами")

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
            serotonin.stress(1)
            serotonin.stress_magnitude(obj, _РАЗРЯДЫ_БИТ)   # гейт по САМОМУ числу — до to_bytes
            # Списываем БИТЫ, а не производные байты: `(bit_length() + 7) // 8` — арифметика
            # над мерой, и её результат собрался бы до проверки. Битов ВОСЕМЬ РАЗ БОЛЬШЕ,
            # то есть цена выше — округление в сторону опасности.
            serotonin.stress(obj.bit_length())              # величина: разрядность числа
            nbytes = (obj.bit_length() + 7) // 8
            out.append(_T_INT)
            out.append(1 if obj < 0 else 0)
            _put_u32(serotonin, out, nbytes)
            if nbytes:
                out += abs(obj).to_bytes(nbytes, "big")
        elif t is float:
            out.append(_T_FLOAT)
            out += struct.pack(">d", obj)
            serotonin.stress(1)
            serotonin.stress(8)
        elif t is str:
            serotonin.stress(1)
            serotonin.stress_magnitude(len(obj), _БАЙТЫ_БИТ)
            serotonin.stress(len(obj))                      # кодирование — проход по символам, до него
            raw = obj.encode("utf-8")
            out.append(_T_STR)
            _put_u32(serotonin, out, len(raw))
            out += raw
            serotonin.stress(1)
            serotonin.stress_magnitude(len(raw), _БАЙТЫ_БИТ)
            serotonin.stress(len(raw))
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
    # Строка цифр в целое — квадратично по их числу: гейт и плата ДО перевода.
    serotonin.stress(1)
    serotonin.stress_magnitude(len(digits), _РАЗРЯДЫ_БИТ)
    serotonin.stress(len(digits))
    stress_square(serotonin, len(digits))
    coeff = int("".join(str(d) for d in digits)) if digits else 0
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
        self.serotonin.stress_magnitude(n, _ЗАПИСИ_БИТ)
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
            raw = r.take(nbytes)
            try:
                s = raw.decode("utf-8")
            except UnicodeDecodeError:
                raise _violation("строка не является корректным UTF-8")
            records.append(("val", s))
            serotonin.stress(1)
            serotonin.stress_magnitude(nbytes, _БАЙТЫ_БИТ)
            serotonin.stress(nbytes)
        elif tag == _T_BYTES:
            nbytes = r.u32()
            if nbytes > r.remaining():
                raise _violation("длина байтов больше остатка данных")
            records.append(("val", r.take(nbytes)))
            serotonin.stress(1)
            serotonin.stress_magnitude(nbytes, _БАЙТЫ_БИТ)
            serotonin.stress(nbytes)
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
    # Гейт по длине, ЗАЯВЛЕННОЙ ПОТОКОМ (верим худшему, что вход о себе заявил), — главная
    # защита читающей стороны. До чтения и до перевода байтов в число.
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
    if coeff.bit_length() > _КОЭФФИЦИЕНТ_БИТ:
        # перевод в десятичную строку упёрся бы в предел Python (и был бы квадратичным)
        raise _violation("коэффициент Decimal длиннее возможного")
    # число → строка цифр квадратично по разрядности: платим до перевода
    stress_square(serotonin, coeff.bit_length() // 32 + 1)
    digits = tuple(int(c) for c in str(coeff))
    try:
        return decimal.Decimal((sign, digits, exp))
    except (ValueError, OverflowError, decimal.InvalidOperation):
        raise _violation("невозможный Decimal")


def _read_int_field_value(r, serotonin):
    """Как _read_int_field, но возвращает чистое значение (для полей внутри Decimal)."""
    sign = r.byte()
    nbytes = r.u32()
    if nbytes > r.remaining():
        raise _violation("длина числа больше остатка данных")
    serotonin.stress(1)
    serotonin.stress_magnitude(nbytes, _БАЙТЫ_БИТ)
    serotonin.stress(nbytes)                            # до чтения и до перевода в число
    raw = r.take(nbytes)
    magnitude = int.from_bytes(raw, "big") if nbytes else 0
    return -magnitude if sign else magnitude


# Глубже этого кортеж-ключ честный исполнитель прислать не может: вложенность в языке стоит
# экспоненту по глубине и выгорает к сотому уровню. Питоновский хэш кортежа рекурсивен без
# защиты стека — на глубине в сотни тысяч он роняет процесс, а не бросает ошибку.
_ГЛУБИНА_КЛЮЧА = 1000


def _плата_за_ключ(serotonin, размер, глубина):
    """Хэш ключа (и сравнение при совпадении хэшей) обходит его развёрнутое дерево: платим за
    его размер дважды и отказываем на невозможной глубине — до того, как Python начнёт хэшировать."""
    if глубина > _ГЛУБИНА_КЛЮЧА:
        raise _violation("ключ словаря или элемент множества вложен глубже возможного")
    serotonin.stress(1)
    serotonin.stress(размер)                    # хэш обходит всё развёрнутое дерево
    serotonin.stress(размер)                    # и сравнение с найденным ключом — столько же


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

    # Этап 2: кортежи — в порядке зависимостей, обходом в глубину со своим стеком.
    #
    # Раньше здесь были проходы «собрать всё, что готово» до полной сборки. Цепочка
    # `((((),),),)` в том порядке, в каком её пишет сам `pack` (корень первым), собиралась по
    # одному кортежу за проход: T проходов по T записей — квадрат при линейной плате. Обход
    # трогает каждое ребро один раз и платит за него.
    #
    # Попутно для каждого кортежа считаются развёрнутый размер и глубина: питоновский хэш
    # кортежа обходит его ПОЛНОЕ дерево (общие подкортежи — столько раз, сколько на них
    # ссылок, и без кэша), и рекурсивно. Размер нужен, чтобы заплатить за хэш ключа (этап 3),
    # глубина — чтобы не дать хэшу уронить процесс переполнением стека C.
    размер = [1] * count
    глубина = [0] * count
    потолок = serotonin.remaining + 1         # больше этого не заплатить — дальше не считаем
    в_работе = [False] * count
    курсор = [0] * count                      # с какого ребёнка продолжать: каждое ребро — один раз
    for корень in tuple_nums:
        if ready[корень]:
            continue
        стек = [корень]
        в_работе[корень] = True
        while стек:
            serotonin.stress(1)                 # шаг обхода
            num = стек[-1]
            kids = records[num][1]
            ждать = None
            while курсор[num] < len(kids):
                ci = kids[курсор[num]]
                if not ready[ci]:
                    ждать = ci
                    break
                курсор[num] += 1
            if ждать is not None:
                if в_работе[ждать]:
                    # кортежи не образуют цикл сами по себе: любой цикл идёт через список/словарь
                    raise _violation("невозможный цикл через кортежи")
                в_работе[ждать] = True
                стек.append(ждать)
                continue
            serotonin.stress(1)
            serotonin.stress_magnitude(len(kids), _ЗАПИСИ_БИТ)
            serotonin.stress(len(kids))         # сборка кортежа и счёт размера — по детям
            built[num] = tuple(built[ci] for ci in kids)
            всего, глубже = 1, 0
            for ci in kids:
                всего = min(всего + размер[ci], потолок)
                if глубина[ci] > глубже:
                    глубже = глубина[ci]
            размер[num] = всего
            глубина[num] = глубже + 1
            ready[num] = True
            в_работе[num] = False
            стек.pop()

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
                _плата_за_ключ(serotonin, размер[ki], глубина[ki])
                key = built[ki]
                try:
                    target[key] = built[vi]
                except TypeError:
                    raise _violation("ключ словаря не хэшируется")
        elif kind == "set":
            target = built[num]
            for ci in payload:
                _плата_за_ключ(serotonin, размер[ci], глубина[ci])
                try:
                    target.add(built[ci])
                except TypeError:
                    raise _violation("элемент множества не хэшируется")

    return built[root]
