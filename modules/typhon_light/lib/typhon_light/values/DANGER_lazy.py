# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""Ленивые последовательности (слой значений): range, enumerate, zip, reversed.

Это «рецепты» обхода, а не материализованные данные: создание дёшево (хранит рамки или источники),
а стресс за выдачу берётся ПОЭЛЕМЕНТНО в момент, когда элемент реально достают (поток). Поэтому
range(10**9) рождается за копейки, а `for i in range(10**9)` дренит серотонин по шагам и умирает В
ХОДЕ обхода, а не на снимке. Список/кортеж/строка/словарь остаются жадными — они уже в памяти.

Re-iterable: каждый stream() даёт свежий генератор, повторный обход возможен. Это отличие от
питоновских enumerate/zip/reversed (там итератор одноразовый): у нас нет скрытого изменяемого
состояния, что для песочницы чище. Задокументировано как намеренное расхождение.

Файл — часть границы значений (DANGER_): ему позволено строить кортежи-пары напрямую (это ссылки
на уже существующие значения, не копии — как в Python enumerate/zip). `ops` импортируется ЛЕНИВО
внутри методов: ops зависит от нас (type_name/iter_*), импорт наверху замкнул бы круг.
"""

from ..errors import TyphonError, ErrorKind


# Пороги гейтов по величине: подобраны по типичным объёмам с запасом.
#
# _ПОРОГ_ЧИСЛА — для чисел, которые поток ВЫДАЁТ (индексы range, счётчик enumerate).
#   типично        тысячи-миллионы
#   тяжело-честно  миллиард итераций у генератора отчётов
#   34 бита ≈ 17 млрд — с запасом выше: честные индексы молчат, а граница range,
#   пришедшая извне с 34+ битами, уже сама по себе странная.
_ПОРОГ_ЧИСЛА = 34

# _ПОРОГ_РЯДА — ширина строки zip (сколько источников слито).
#   типично        2-3 источника
#   тяжело-честно  десятки
#   10 бит = 1024 — выше любого честного числа источников.
_ПОРОГ_РЯДА = 10


def _mag(n):
    """Размер целого в битах, не меньше 1.

    ⚠ НЕ ЗАМЕНЯТЬ на `stress_magnitude`: это РАЗНЫЕ вещи, и подмена меняет цену.
    `_mag` даёт размер ЦЕЛИКОМ (заряд всегда), а `stress_magnitude(n, порог)` — только
    превышение НАД порогом (заряд обычно нулевой). Одна такая подмена уже была сделана и
    уронила расход на четверти контрольных образцов — поймано сверкой снимка.

    Правильно: гейт `stress_magnitude` ставится СВЕРХ прежнего заряда, а не вместо него."""
    return max(1, n.bit_length())


class LazySeq:
    """Лёгкий держатель рецепта обхода. kind ∈ {range, enumerate, zip, reversed, finditer}.

        range:     a=start, b=stop, c=step   (целые, step != 0)
        enumerate: a=источник, b=start        (start — целое)
        zip:       a=кортеж источников
        reversed:  a=источник
        finditer:  a=program, b=subject, c=source  (односторонний поток находок Match)
    """
    __slots__ = ("kind", "a", "b", "c")

    def __init__(self, kind, a, b=None, c=None):
        self.kind = kind
        self.a = a
        self.b = b
        self.c = c

    def stream(self, serotonin):
        serotonin.stress(1)                       # самозаряд слоя (поэлементно — в потоках ниже)
        if self.kind == "range":
            return _stream_range(serotonin, self.a, self.b, self.c)
        if self.kind == "enumerate":
            return _stream_enumerate(serotonin, self.a, self.b)
        if self.kind == "zip":
            return _stream_zip(serotonin, self.a)
        if self.kind == "reversed":
            return _stream_reversed(serotonin, self.a)
        if self.kind == "finditer":
            from . import DANGER_regex as _re   # лениво — поток находок живёт в regex (его скан-логика)
            return _re.stream_finditer(serotonin, *self.a)   # a = (program, subject, source, pos, endpos)
        raise TyphonError(ErrorKind.INTERNAL, "internal error", None, debug="неизвестный ленивый вид %r" % self.kind)


def make_range(start, stop, step):
    return LazySeq("range", start, stop, step)


def make_enumerate(source, start):
    return LazySeq("enumerate", source, start)


def make_zip(sources):
    return LazySeq("zip", sources)


def make_reversed(source):
    return LazySeq("reversed", source)


def make_finditer(program, subject, source, pos=0, endpos=None):
    """Ленивый односторонний поток находок re.finditer в окне [pos, endpos] (см. stream_finditer в
    DANGER_regex). Данные regex-специфичны — пакуем их одним кортежем в слот `a`, LazySeq остаётся
    обобщённым держателем."""
    return LazySeq("finditer", (program, subject, source, pos, endpos))


def range_len(value):
    """Число элементов range без материализации: len(питон-range) — O(1) формула, не построение.
    Длина шире машинного целого — чистый отказ, как OverflowError в Python, а не сбой."""
    try:
        return len(range(value.a, value.b, value.c))
    except OverflowError:
        raise TyphonError(ErrorKind.VALUE, "Python int too large to convert to C ssize_t")


def range_nonempty(value):
    """Есть ли в range хотя бы один элемент (для истинности, без построения)."""
    start, stop, step = value.a, value.b, value.c
    return (start < stop) if step > 0 else (start > stop)


# ───────── потоки (генераторы): стресс поэлементно в момент выдачи ─────────

def _stream_range(serotonin, start, stop, step):
    serotonin.stress(1)                          # база (как +1 в снимке iter_elements)
    cur = start
    if step > 0:
        while cur < stop:
            # Списание до действия: шаг и величина выдаваемого числа — разные страхи, два
            # списания. `_mag` считал биты вручную; `stress_magnitude` делает ровно это и есть
            # обычная форма гейта (bit_length читает готовую длину, дёшев для числа любого
            # размера).
            serotonin.stress(1)                          # шаг потока
            serotonin.stress_magnitude(cur, _ПОРОГ_ЧИСЛА)  # гейт: ДОБАВКА, не замена
            serotonin.stress(_mag(cur))                  # величина — как было до правки
            yield cur
            cur += step
    else:
        while cur > stop:
            serotonin.stress(1)                          # шаг потока
            serotonin.stress_magnitude(cur, _ПОРОГ_ЧИСЛА)  # гейт: ДОБАВКА, не замена
            serotonin.stress(_mag(cur))                  # величина — как было до правки
            yield cur
            cur += step


def _stream_enumerate(serotonin, source, start):
    from . import DANGER_ops as ops         # лениво — иначе круговой импорт ops <-> lazy
    serotonin.stress(1)
    i = start
    for x in ops.iter_stream(serotonin, source, "enumerate"):
        serotonin.stress(1)                              # шаг потока
        serotonin.stress_magnitude(i, _ПОРОГ_ЧИСЛА)      # гейт: ДОБАВКА, не замена
        serotonin.stress(_mag(i))                        # величина — как было до правки
        yield (i, x)                         # пара (индекс, элемент): ссылка, не копия — как Python
        i += 1


def _stream_zip(serotonin, sources):
    from . import DANGER_ops as ops
    serotonin.stress(1)
    # Номер аргумента — с единицы, как их считает пишущий. У `zip` источников сколько
    # угодно, и без номера автору пришлось бы проверять все по очереди.
    iters = [ops.iter_stream(serotonin, s, "zip argument #%d" % (номер + 1))
             for номер, s in enumerate(sources)]
    if not iters:                            # zip() без источников — пустой поток
        return
    while True:
        # Контейнер и его ширина — разные страхи, отдельные списания. Платим ДО сборки ряда,
        # по его ширине наперёд: ряд, оборвавшийся на исчерпанном источнике, тоже работа.
        serotonin.stress(1)                              # сам кортеж-строка
        serotonin.stress_magnitude(len(iters), _ПОРОГ_РЯДА)  # гейт по ширине ряда
        serotonin.stress(len(iters))                     # по слоту (ссылки, не копии)
        row = []
        for it in iters:
            try:
                row.append(next(it))
            except StopIteration:
                return                       # кратчайший источник исчерпан — конец
        yield tuple(row)


def _stream_reversed(serotonin, source):
    from . import DANGER_ops as ops
    items = ops.iter_elements(serotonin, source, "reversed")  # нужен конец → материализуем
    serotonin.stress(1)
    i = len(items) - 1
    while i >= 0:
        serotonin.stress(1)
        yield items[i]
        i -= 1
