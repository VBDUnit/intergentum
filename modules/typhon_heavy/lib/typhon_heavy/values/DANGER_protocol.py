# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""Протокол объекта фасада (0.10.0): что делает синтаксис языка с объектом пакета.

`obj[k]`, `len(obj)`, `for x in obj`, `obj + x`, `obj == x`, `str(obj)` … — всё, что Python
делает «магическими» методами, кроме вызова объекта как функции. Таблица пометок — ОДНА, в
`facade_kit.ПРОТОКОЛ`; здесь — диспетчер по ней.

# ─────────────── ⚠ язык зовёт ПО ПОМЕТКЕ, не по имени ───────────────

Функция берётся из реестра типов (`TypeRegistry.protocol_of`), куда её положила регистрация по
пометке. Ни одна строка здесь не спрашивает объект «есть ли у тебя `__len__`»: такой вопрос
дёргал бы код фасада мимо границы и мимо учёта.

# ─────────────── ⚠ путь вызова — тот же, что у явного метода ───────────────

Разворот цели (освобождённый — `stale reference`), белый список (функция из реестра),
разворот аргументов (только своя пачка, только белый список значений), проверка платежа,
проверка возврата по таблице, заворачивание. Плюс СВОЙ пол за неявный вызов
(`ЦЕНА_НЕЯВНОГО`): синтаксис, вызывающий код фасада, не должен быть дешевле явного вызова —
каждый слой платит сам, «уже оплачено в фасаде» не довод.

# ─────────────── контекст прогона ───────────────

Операции языка (`ops`, `render`, встройки) реестров не получают: им их не передавали, потому
что значения языка в реестрах не нуждались. Хэндл — нуждается. Реестры прогона кладутся в
переменную контекста при старте (`установить`) и снимаются в `finally` (`снять`); вне прогона
контекста нет, и объект пакета без реестра — `stale reference`, как и раньше.
"""

import contextvars

from ..config import depth_cost
from ..errors import TyphonError, ErrorKind
from .. import facade_kit as _kit
from . import DANGER_handles as handles
from . import DANGER_calls as calls


# Пол Typhon за НЕЯВНЫЙ вызов фасада — сверх цены границы и сверх того, что платит фасад.
#
# ⚠ Величина — ЗАМЕРОМ плотности горения, не на глаз. Замер (цикл из 30 тысяч протокольных
# операций над фасадом, платящим 1 за вызов, против голого цикла языка в том же процессе):
#
#     пол 10    getitem 0.53, len 0.58, str 0.48, == 0.53, поток 0.61   — ДЕШЕВЛЕ голого цикла
#     пол 80    getitem 0.92, str 0.82, len 1.01                        — всё ещё на грани
#     пол 140   все пути вызова ≥ 1.0 с запасом (числа — в отчёте 0.10.0)
#
# Пол 10 продавал секунду горения вдвое дешевле цикла `i = i + 1`: синтаксис, зовущий код
# фасада, оказывался выгоднейшим способом жечь процессор. Дешевле голого цикла
# не должно быть ничего.
ЦЕНА_НЕЯВНОГО = 140

_КОНТЕКСТ = contextvars.ContextVar("typhon_heavy_protocol", default=None)


def установить(registry, type_registry, milieu=None):
    """Начало прогона. Возвращает жетон для `снять`. `milieu` — для жетона файла скрипта
    (его чтение заряжает кортизол фасада)."""
    return _КОНТЕКСТ.set((registry, type_registry, milieu))


def снять(жетон):
    _КОНТЕКСТ.reset(жетон)


def _реестры():
    к = _КОНТЕКСТ.get()
    if к is None:
        return None, None
    return к[0], к[1]


def milieu_прогона():
    к = _КОНТЕКСТ.get()
    return None if к is None else к[2]


# Ответы диспетчера, которых нет среди значений языка.
class _Знак(object):
    __slots__ = ("имя",)

    def __init__(self, имя):
        self.имя = имя

    def __repr__(self):
        return "<%s>" % self.имя


НЕТ_ПОМЕТКИ = _Знак("нет пометки")      # у типа нет такой возможности
НЕ_МОЁ = _Знак("не моё")                # фасад вернул NOT_MINE
КОНЕЦ = _Знак("конец потока")           # фасад вернул STOP


def есть(handle, ключ):
    """Есть ли у типа объекта эта пометка. По имени типа из капсулы: живость не нужна."""
    _, type_registry = _реестры()
    if type_registry is None:
        return False
    return type_registry.protocol_of(handle._type_name, ключ) is not None


def позвать(serotonin, handle, ключ, args=()):
    """Неявный вызов: пометка `ключ` у объекта `handle` с аргументами-значениями языка.

    Возвращает значение языка, либо `НЕТ_ПОМЕТКИ`, `НЕ_МОЁ`, `КОНЕЦ`. Цели без пометки — не
    ошибка здесь: текст отказа знает вызывающий (у `len` один, у `+` другой)."""
    serotonin.stress(1)                                            # начали
    registry, type_registry = _реестры()
    serotonin.stress(1)                                            # поиск пометки
    функция = None
    if type_registry is not None:
        функция = type_registry.protocol_of(handle._type_name, ключ)
    if функция is None:
        return НЕТ_ПОМЕТКИ
    объект, имя_типа = calls.развернуть_цель(serotonin, registry, handle)   # освобождённый — отказ
    пометка = _kit.ПОМЕТКИ[ключ]
    serotonin.stress(calls.ЦЕНА_ГРАНИЦЫ)                           # граница
    serotonin.stress(ЦЕНА_НЕЯВНОГО)                                # свой пол за неявный вызов
    своя_пачка = calls._пачка_типа(type_registry, имя_типа)
    видимое = calls._имя(type_registry, имя_типа)                  # тексты — не ключом (0.11.0)
    from . import DANGER_files as _files
    отметка = _files.отметка_жетонов()                             # жетоны файлов — на вызов
    try:
        развёрнутые = []
        for а in args:
            serotonin.stress(1)
            развёрнутые.append(_для_фасада(serotonin, registry, type_registry, а, своя_пачка))
        имя_члена = функция.__name__
        результат = calls._вызвать_и_проверить(
            serotonin, видимое, имя_члена, calls._неоплачиваемый(type_registry, имя_типа),
            lambda: функция(объект, *развёрнутые))
    finally:
        _files.погасить_жетоны(отметка)
    return _принять(serotonin, registry, type_registry, видимое, имя_члена, пометка,
                    результат, своя_пачка)


# ───────────────────────── вход: значение языка → фасад ─────────────────────────

def _для_фасада(serotonin, registry, type_registry, значение, своя_пачка, level=0):
    """Аргумент протокола. Срез индекса приходит питоновским `slice` — он рождается только
    внутри скобок индекса (`ops`), язык создать его не может. Границы — целые или None,
    гейт по разрядности до создания."""
    serotonin.stress(depth_cost(level))
    if type(значение) is slice:
        части = []
        for граница in (значение.start, значение.stop, значение.step):
            if граница is not None:
                serotonin.stress_magnitude(граница, calls._БИТ_ЦЕЛОГО_БЕСПЛАТНО)
            части.append(граница)
        return slice(части[0], части[1], части[2])
    if type(значение) is tuple:
        serotonin.stress(len(значение))
        return tuple(_для_фасада(serotonin, registry, type_registry, э, своя_пачка, level + 1)
                     for э in значение)
    return calls.развернуть_значение(serotonin, registry, значение, level, type_registry,
                                     своя_пачка)


# ───────────────────────── выход: возврат фасада → язык ─────────────────────────

def _сломан(имя_типа, имя_члена, правда):
    return calls._фасад_сломан(имя_типа, имя_члена, правда)


# Итераторы встроенных списка и кортежа: дочитываются без исполнения кода фасада.
_ИТЕРАТОРЫ_ВСТРОЕННЫХ = (type(iter([])), type(iter(())))


def _принять(serotonin, registry, type_registry, имя_типа, имя_члена, пометка, результат,
             своя_пачка):
    """Проверить возврат по таблице ДО использования и завернуть. Только `is` и `type(...)`:
    истинность, длину, текст сырого объекта не спрашиваем никогда."""
    serotonin.stress(1)                                            # проверка возврата
    вид = пометка.возврат
    if результат is _kit.STOP and вид != "next":
        raise _сломан(имя_типа, имя_члена, "%s.%s вернул STOP, а он законен только у "
                                           "@typhon_next" % (имя_типа, имя_члена))
    if результат is _kit.NOT_MINE and вид not in ("value|mine", "bool|mine"):
        raise _сломан(имя_типа, имя_члена, "%s.%s вернул NOT_MINE, а он законен только у "
                                           "операторов и сравнений" % (имя_типа, имя_члена))
    if вид == "none":
        return None                                                # как Python: возврат не нужен
    if вид in ("value|mine", "bool|mine") and результат is _kit.NOT_MINE:
        return НЕ_МОЁ
    if вид == "next" and результат is _kit.STOP:
        return КОНЕЦ
    if вид in ("bool", "bool|mine"):
        if type(результат) is not bool:
            raise _сломан(имя_типа, имя_члена, "%s.%s обязан вернуть bool, вернул %s"
                          % (имя_типа, имя_члена, type(результат).__name__))
        return результат
    if вид == "len":
        if type(результат) is not int:
            raise _сломан(имя_типа, имя_члена, "%s.%s (длина) обязан вернуть int, вернул %s"
                          % (имя_типа, имя_члена, type(результат).__name__))
        serotonin.stress_magnitude(результат, calls._БИТ_ЦЕЛОГО_БЕСПЛАТНО)
        if результат < 0:
            raise _сломан(имя_типа, имя_члена, "%s.%s вернул отрицательную длину"
                          % (имя_типа, имя_члена))
        return результат
    if вид in ("str", "int", "float"):
        ожидается = {"str": str, "int": int, "float": float}[вид]
        if type(результат) is not ожидается:
            raise _сломан(имя_типа, имя_члена, "%s.%s обязан вернуть %s, вернул %s"
                          % (имя_типа, имя_члена, вид, type(результат).__name__))
        # Длину строки и разрядность целого оплачивает заворачивание — как у любого возврата.
    if вид == "iter":
        # ⚠ ДВА МИРА. В обычном Python `__iter__` обязан вернуть итератор, и естественная
        # запись — `return iter(self._items)`. Итератор ВСТРОЕННОГО списка или кортежа кода
        # фасада не исполняет — его можно дочитать здесь, заплатив за длину ДО чтения. Генератор
        # (код фасада на каждом шаге, мимо проверки платежа) — нет: для ленивого — объект
        # своего фасада с `@typhon_next`.
        if type(результат) in _ИТЕРАТОРЫ_ВСТРОЕННЫХ:
            import operator
            сколько = operator.length_hint(результат)
            serotonin.stress_magnitude(сколько, calls._БИТ_ЦЕЛОГО_БЕСПЛАТНО)
            serotonin.stress(сколько)
            результат = list(результат)
        if type(результат) is not list:
            класс = type(результат)
            ключ = (type_registry.ключ_класса(класс)              # по тождеству класса
                    if type_registry is not None else None)
            следующий = (ключ is not None
                         and type_registry.protocol_of(ключ, ("next",)) is not None)
            if not следующий:
                raise _сломан(имя_типа, имя_члена,
                              "%s.%s (перебор) обязан вернуть список или объект своего фасада "
                              "с @typhon_next, вернул %s"
                              % (имя_типа, имя_члена, type(результат).__name__))
    serotonin.stress(1)                                            # за сам возврат
    return calls.завернуть_возврат(serotonin, registry, type_registry, результат, 0,
                                   своя_пачка)


# ───────────────────────── пути языка ─────────────────────────

def _тип(v):
    from . import DANGER_ops as ops
    return ops.type_name(v)


def _отказ(текст):
    raise TyphonError(ErrorKind.TYPE, текст, None)


# Индекс.

def элемент(serotonin, h, ключ):
    r = позвать(serotonin, h, ("getitem",), (ключ,))
    if r is НЕТ_ПОМЕТКИ:
        _отказ("'%s' object is not subscriptable" % h._видимое)
    return r


def записать(serotonin, h, ключ, значение):
    r = позвать(serotonin, h, ("setitem",), (ключ, значение))
    if r is НЕТ_ПОМЕТКИ:
        _отказ("'%s' object does not support item assignment" % h._видимое)


def удалить(serotonin, h, ключ):
    r = позвать(serotonin, h, ("delitem",), (ключ,))
    if r is НЕТ_ПОМЕТКИ:
        _отказ("'%s' object doesn't support item deletion" % h._видимое)


def удалить_атрибут(serotonin, h, имя):
    r = позвать(serotonin, h, ("delattr",), (имя,))
    if r is НЕТ_ПОМЕТКИ:
        _отказ("'%s' object attribute '%s' is read-only" % (h._видимое, имя))


# Длина и истинность.

def длина(serotonin, h):
    r = позвать(serotonin, h, ("len",))
    if r is НЕТ_ПОМЕТКИ:
        _отказ("object of type '%s' has no len()" % h._видимое)
    return r


def истинность(serotonin, h):
    """Как Python: `bool` → иначе `len` (0 — ложь) → иначе истина. Живость проверил
    вызывающий (`ops.truthiness`)."""
    r = позвать(serotonin, h, ("bool",))
    if r is not НЕТ_ПОМЕТКИ:
        return r
    r = позвать(serotonin, h, ("len",))
    if r is not НЕТ_ПОМЕТКИ:
        return r != 0
    return True


# Перебор.

def перебираемый(h):
    return есть(h, ("iter",))


def перебор(serotonin, h):
    """Итератор Python по значениям языка. Каждый `for` зовёт `@typhon_iter` заново.

    Вернул список — перебор списка. Вернул объект с `@typhon_next` — ленивый поток: шаг —
    полный неявный вызов `next`; `STOP` — конец."""
    r = позвать(serotonin, h, ("iter",))
    if r is НЕТ_ПОМЕТКИ:
        _отказ("'%s' object is not iterable" % h._видимое)
    if type(r) is list:
        return iter(r)
    return _поток(serotonin, r)


def _поток(serotonin, поток):
    while True:
        шаг = позвать(serotonin, поток, ("next",))
        if шаг is КОНЕЦ:
            return
        if шаг is НЕТ_ПОМЕТКИ:                                  # проверено в `_принять`
            _отказ("'%s' object is not an iterator" % поток._видимое)
        yield шаг


def содержит(serotonin, элемент_, h):
    """`x in obj`: `@typhon_contains` → иначе перебор с `==` → иначе не перебираем."""
    r = позвать(serotonin, h, ("contains",), (элемент_,))
    if r is not НЕТ_ПОМЕТКИ:
        return r
    if not перебираемый(h):
        _отказ("argument of type '%s' is not iterable" % h._видимое)
    from . import DANGER_ops as ops
    for э in перебор(serotonin, h):
        if ops._deep_equal(serotonin, элемент_, э, 0):
            return True
    return False


# Операторы.

def бинарный(serotonin, оп, a, b):
    """Как Python: левый со своей пометкой → правый с отражённой → отказ."""
    if handles.is_handle(a):
        r = позвать(serotonin, a, ("operator", оп, False), (b,))
        if r is not НЕТ_ПОМЕТКИ and r is not НЕ_МОЁ:
            return r
    if handles.is_handle(b):
        r = позвать(serotonin, b, ("operator", оп, True), (a,))
        if r is not НЕТ_ПОМЕТКИ and r is not НЕ_МОЁ:
            return r
    _отказ("unsupported operand type(s) for %s: '%s' and '%s'" % (оп, _тип(a), _тип(b)))


def унарный(serotonin, оп, h):
    r = позвать(serotonin, h, ("unary", оп))
    if r is НЕТ_ПОМЕТКИ:
        if оп == "abs":
            _отказ("bad operand type for abs(): '%s'" % h._видимое)
        _отказ("bad operand type for unary %s: '%s'" % (оп, h._видимое))
    return r


# Сравнения.

_ОТРАЖЁННОЕ = {"==": "==", "!=": "!=", "<": ">", ">": "<", "<=": ">=", ">=": "<="}


def _сравнить(serotonin, оп, a, b):
    """Левый `оп`, затем отражённый у правого. Ответ bool или `НЕ_МОЁ`."""
    if handles.is_handle(a):
        r = позвать(serotonin, a, ("compare", оп), (b,))
        if r is not НЕТ_ПОМЕТКИ and r is not НЕ_МОЁ:
            return r
    if handles.is_handle(b):
        r = позвать(serotonin, b, ("compare", _ОТРАЖЁННОЕ[оп]), (a,))
        if r is not НЕТ_ПОМЕТКИ and r is not НЕ_МОЁ:
            return r
    return НЕ_МОЁ


def равны(serotonin, a, b):
    """`==` с объектом пакета: сначала тождество (фасад не зовётся), потом пометки."""
    serotonin.stress(1)
    if a is b:
        return True
    r = _сравнить(serotonin, "==", a, b)
    return False if r is НЕ_МОЁ else r


def не_равны(serotonin, a, b):
    serotonin.stress(1)
    if a is b:
        return False
    r = _сравнить(serotonin, "!=", a, b)
    if r is not НЕ_МОЁ:
        return r
    return not равны(serotonin, a, b)


def порядок(serotonin, оп, a, b):
    r = _сравнить(serotonin, оп, a, b)
    if r is НЕ_МОЁ:
        _отказ("'%s' not supported between instances of '%s' and '%s'"
               % (оп, _тип(a), _тип(b)))
    return r


# Текст и числа.

def _живой(serotonin, h):
    registry, _ = _реестры()
    return registry is not None and registry.is_live(serotonin, registry.номер_своего(h))


def текст(serotonin, h, как_repr):
    """Текст объекта: `str` → `@typhon_str`, иначе `@typhon_repr`; `repr` → `@typhon_repr`.
    Нет пометки или объект освобождён — `<ИмяТипа>`: печать мёртвого не лезет к фасаду.
    Возвращает строку или None (тогда печатает вызывающий своим способом)."""
    ключи = (("repr",),) if как_repr else (("str",), ("repr",))
    for ключ in ключи:
        if есть(h, ключ):
            if not _живой(serotonin, h):
                return None
            return позвать(serotonin, h, ключ)
    return None


def число(serotonin, h, вид):
    """`int(obj)` / `float(obj)`. Без пометки — None: отказ даёт встройка своим текстом."""
    r = позвать(serotonin, h, (вид,))
    if r is НЕТ_ПОМЕТКИ:
        return None
    return r


def ключи_типа(type_registry, имя_типа):
    """Возможности протокола типа словами записи — для промпта и каталога."""
    if type_registry is None:
        return ()
    return tuple(_kit.ПОМЕТКИ[к].запись for к in type_registry.protocol_keys_of(имя_типа))
