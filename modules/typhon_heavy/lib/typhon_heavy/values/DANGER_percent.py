# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`'%s and %d' % (a, b)` — старое форматирование строк, как в Python (0.11.1).

Модели пишут `%` постоянно; отказ с подсказкой f-строки стоил лишних запусков.

Устройство: каждая директива `%[(имя)][флаги][ширина][.точность]тип` переводится в указатель
формата и отдаётся ТОМУ ЖЕ движку, что f-строки и `str.format` (`DANGER_render.format_value`):
один вывод чисел, одна цена символа, одна защита от огромной ширины. Своего вывода цифр здесь
нет. Тексты ошибок — дословно CPython (сверяет тест перебором против настоящего Python).

Цена: разбор шаблона — за каждый его символ ДО разбора, с гейтом по длине; директива —
единица; поле платит движок формата; сборка результата — за его длину.

Байты (`b'%d' % 5`) не входят: у них по-прежнему отказ с рецептом (`DANGER_ops._coerce`).
"""

from . import DANGER_render as _render
from . import DANGER_dictionary as ddict
from .DANGER_decimal import Dec
from . import DANGER_decimal as dv
from ..errors import TyphonError, ErrorKind

_ДЛИНА_БИТ = 22                                 # тот же порог, что у вывода текста (render)
_ФЛАГИ = "#0- +"
_ТИПЫ = "diouxXeEfFgGcrsa%"


def _ошибка_типа(текст):
    raise TyphonError(ErrorKind.TYPE, текст, None, guest_type='TypeError')


def _ошибка_значения(текст):
    raise TyphonError(ErrorKind.VALUE, текст, None, guest_type='ValueError')


class _Аргументы(object):
    """Источник значений для директив: кортеж по порядку, одиночное значение или словарь."""

    __slots__ = ("значения", "номер", "словарь")

    def __init__(self, args):
        self.словарь = args if isinstance(args, ddict.TyphonDict) else None
        if type(args) is tuple:
            self.значения = list(args)
        else:
            self.значения = [args]
        self.номер = 0

    def следующий(self):
        if self.номер >= len(self.значения):
            _ошибка_типа("not enough arguments for format string")
        v = self.значения[self.номер]
        self.номер += 1
        return v

    def по_имени(self, serotonin, имя):
        if self.словарь is None:
            _ошибка_типа("format requires a mapping")
        найдено, v = ddict.lookup(self.словарь, имя)
        if not найдено:
            raise TyphonError(ErrorKind.KEY, repr(имя), None, guest_type='KeyError')
        return v


def percent_format(serotonin, fmt, args):
    """`fmt % args` для строки `fmt`. Возвращает строку."""
    serotonin.stress(1)
    serotonin.stress_magnitude(len(fmt), _ДЛИНА_БИТ)
    serotonin.stress(len(fmt))                                   # разбор шаблона — за символ
    ист = _Аргументы(args)
    части = []
    по_имени = False
    i = 0
    n = len(fmt)
    while i < n:
        j = fmt.find("%", i)
        if j < 0:
            части.append(fmt[i:])
            break
        части.append(fmt[i:j])
        i = j + 1
        if i >= n:
            _ошибка_значения("incomplete format")
        serotonin.stress(1)                                      # директива
        # (имя)
        ключ = None
        if fmt[i] == "(":
            глубина = 1
            k = i + 1
            while k < n and глубина:
                if fmt[k] == "(":
                    глубина += 1
                elif fmt[k] == ")":
                    глубина -= 1
                k += 1
            if глубина:
                _ошибка_значения("incomplete format key")
            ключ = fmt[i + 1:k - 1]
            i = k
            по_имени = True
        флаги = ""
        while i < n and fmt[i] in _ФЛАГИ:
            флаги += fmt[i]
            i += 1
        ширина = None
        if i < n and fmt[i] == "*":
            ширина = _целое_из(ист.следующий(), "* wants int")
            i += 1
        else:
            k = i
            while i < n and fmt[i].isdigit() and fmt[i] in "0123456789":
                i += 1
            if i > k:
                ширина = int(fmt[k:i])
        точность = None
        if i < n and fmt[i] == ".":
            i += 1
            if i < n and fmt[i] == "*":
                точность = _целое_из(ист.следующий(), "* wants int")
                i += 1
            else:
                k = i
                while i < n and fmt[i] in "0123456789":
                    i += 1
                точность = int(fmt[k:i]) if i > k else 0
        # длина (h, l, L) — Python её принимает и пропускает
        while i < n and fmt[i] in "hlL":
            i += 1
        if i >= n:
            _ошибка_значения("incomplete format")
        тип = fmt[i]
        i += 1
        if тип == "%":
            части.append("%")
            continue
        if тип not in _ТИПЫ:
            _ошибка_значения("unsupported format character '%s' (0x%x) at index %d"
                             % (тип, ord(тип), i - 1))
        if ширина is not None and ширина < 0:                    # `*` с отрицательным: «-»
            флаги += "-"
            ширина = -ширина
        значение = ист.по_имени(serotonin, ключ) if ключ is not None else ист.следующий()
        части.append(_поле(serotonin, значение, флаги, ширина, точность, тип))
    if not по_имени and ист.словарь is None and ист.номер < len(ист.значения):
        _ошибка_типа("not all arguments converted during string formatting")
    итог = "".join(части)
    serotonin.stress(len(итог))                                  # сборка результата
    return итог


def _целое_из(v, текст):
    if isinstance(v, bool) or not isinstance(v, int):
        _ошибка_типа(текст)
    return v


def _имя_типа(v):
    from . import DANGER_ops as ops
    return ops.type_name(v)


def _как_целое(v, тип):
    """Значение для d/i/u/o/x/X/c — как в CPython: d принимает дробное и Decimal (усечение)."""
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, int):
        return v
    if тип in "diu":
        if isinstance(v, float):
            if v != v:
                _ошибка_значения("cannot convert float NaN to integer")
            if v in (float("inf"), float("-inf")):
                _ошибка_значения("cannot convert float infinity to integer")
            return int(v)
        if isinstance(v, Dec):
            return dv.to_int(v)
        _ошибка_типа("%%%s format: a real number is required, not %s" % (тип, _имя_типа(v)))
    _ошибка_типа("%%%s format: an integer is required, not %s" % (тип, _имя_типа(v)))


def _как_дробное(v, тип):
    if isinstance(v, bool):
        return float(int(v))
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, Dec):
        return dv.to_float(v)
    _ошибка_типа("must be real number, not %s" % _имя_типа(v))


def _выровнять(текст, флаги, ширина):
    if ширина is None or len(текст) >= ширина:
        return текст
    if "-" in флаги:
        return текст + " " * (ширина - len(текст))
    return " " * (ширина - len(текст)) + текст


def _поле(serotonin, v, флаги, ширина, точность, тип):
    if ширина is not None:
        serotonin.stress_magnitude(ширина, _ДЛИНА_БИТ)          # огромная ширина — до работы
        serotonin.stress(ширина)
    if тип in "sra":
        if тип == "s":
            текст = _render.to_text(serotonin, v)
        elif тип == "r":
            текст = _render.to_repr(serotonin, v)
        else:
            текст = _render.to_ascii(serotonin, v)
        if точность is not None:
            текст = текст[:точность]
        return _выровнять(текст, флаги, ширина)
    if тип == "c":
        if isinstance(v, str):
            if len(v) != 1:
                _ошибка_типа("%c requires int or char")             # дословно CPython 3.11–3.13
            текст = v
        elif isinstance(v, int) and not isinstance(v, bool):
            if not 0 <= v <= 0x10FFFF:
                _ошибка_значения("%c arg not in range(0x110000)")
            текст = chr(v)
        else:
            _ошибка_типа("%c requires int or char")
        return _выровнять(текст, флаги, ширина)
    if тип in "diuoxX":
        n = _как_целое(v, тип)
        основа = {"d": "d", "i": "d", "u": "d", "o": "o", "x": "x", "X": "X"}[тип]
        цифры = _render.format_value(serotonin, -n if n < 0 else n, основа)
        if точность is not None and len(цифры) < точность:
            цифры = "0" * (точность - len(цифры)) + цифры
        префикс = ""
        if "#" in флаги and тип in "oxX":
            префикс = {"o": "0o", "x": "0x", "X": "0X"}[тип]
        знак = "-" if n < 0 else ("+" if "+" in флаги else (" " if " " in флаги else ""))
        тело = знак + префикс + цифры
        if (ширина is not None and "0" in флаги and "-" not in флаги
                and len(тело) < ширина):
            тело = знак + префикс + "0" * (ширина - len(тело)) + цифры
        return _выровнять(тело, флаги, ширина)
    # e E f F g G
    x = _как_дробное(v, тип)
    указатель = ""
    if "-" in флаги:
        указатель += "<"
    if "+" in флаги:
        указатель += "+"
    elif " " in флаги:
        указатель += " "
    if "#" in флаги:
        указатель += "#"
    if "0" in флаги and "-" not in флаги:
        указатель += "0"
    if ширина is not None:
        указатель += str(ширина)
    указатель += "." + str(6 if точность is None else точность)
    указатель += тип
    return _render.format_value(serotonin, x, указатель)
