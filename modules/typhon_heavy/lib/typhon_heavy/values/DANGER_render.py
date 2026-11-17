# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Вывод значения в текст (слой значений) — обратная сторона parse_numbers.py.

Перевод целого и Decimal в строку делается ВРУЧНУЮ, с стрессом за КАЖДЫЙ выпускаемый символ:
цифры мы выпускаем сами (целое — делением с остатком по основанию; Decimal — его цифры и
показатель берём из as_tuple() и расставляем сами, с учётом знака и точки). Питоновские
str/repr/ascii/format/hex/oct/bin к ПРОИЗВОЛЬНЫМ значениям здесь не вызываются: целое и Decimal
не ограничены по величине, поэтому их вывод обязан быть посимвольным и платным.

Исключение — дробное (float): его величина ограничена 64 битами, лишней неограниченной работы
не создаёт, поэтому САМИ ЦИФРЫ дробного (округление по точности, запись e/f/g) даёт ядро Python,
а знак, группировку, ширину, набивку и выравнивание вокруг этих цифр накладывает наш код — и
платит за каждый символ (опасна именно ширина: на ней рождается неограниченная работа).

Указатель формата ({x:...}) разбираем и применяем сами; локале-зависимый тип 'n' переписываем
в свой, чтобы вывод не зависел от настроек машины. Decimal с точностью/типом поначалу не был
поддержан (обсуждалось); теперь он с точностью и типами e/f/g/% тоже разбирается и выводится
нашим кодом. Файл живёт в слое значений: ему нужны только счётчик
серотонина и ошибки (слой 1).

as_tuple() — это не стрингификация: она лишь отдаёт уже хранящиеся знак, цифры и показатель.
"""

import math

from . import DANGER_decimal as dv
from .DANGER_decimal import Dec
from . import DANGER_dictionary as ddict
from . import DANGER_set as sv
from . import DANGER_lazy as _lazy

from ..errors import TyphonError, ErrorKind
from ..config import depth_cost
from ..serotonin import stress_square

# ── Пороги гейтов по величине: когда величина сама по себе улика, а не сколько работы.
#
# _ДЛИНА_БИТ — длина текста/цифр. Тяжело-честно — документ или число в единицы мегабайт,
#   ×10 → десятки. Порог 22 бита (4.2 млн символов): вывод такого в текст — уже не
#   форматирование, а перегон данных.
# _ШИРИНА_БИТ — ширина поля и целевая ширина набивки. Опасность не в объёме, а в НАМЕРЕНИИ:
#   поле в миллион позиций — попытка раздуть строку из ничего. Типично десятки, тяжело-
#   честно сотни (ширина отчёта), ×10 → тысячи. Порог 17 бит (131072).
# _РАЗРЯДЫ_БИТ — разрядность выводимого целого. Порог 13 бит (8192 разряда) — сразу за
#   криптографией.
_ДЛИНА_БИТ = 22
_ШИРИНА_БИТ = 17
_РАЗРЯДЫ_БИТ = 13


# Символ цифры: 0→'0' … 9→'9', 10→'a' … 35→'z'. Для оснований 2..36.
_DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"


def _bits(n):
    """Число двоичных разрядов неотрицательного целого, не меньше 1 (для стресса за деление)."""
    return max(1, n.bit_length())


def _stress(serotonin, s):
    """Списать стресс за выпуск готовой строки (по символу) и вернуть её."""
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s


def int_to_text(serotonin, n, base=10):
    """Целое → строка цифр по основанию `base` (2..36), со знаком, без приставки `0x`/`0o`/`0b`
    (приставку, если нужна, добавляет вызывающий). Цифры выпускаем делением с остатком; стресс за
    каждую цифру и за стоимость деления убывающего числа. Питоновские `str`/`hex`/`oct`/`bin`
    не вызываются."""
    if not (2 <= base <= 36):
        raise TyphonError(ErrorKind.VALUE, "base must be between 2 and 36", None, guest_type='ValueError')
    neg = n < 0
    m = -n if neg else n
    digits = []
    if m == 0:
        serotonin.stress(1)
        digits.append("0")
    while m > 0:
        serotonin.stress(1)                      # символ
        serotonin.stress_magnitude(m, _РАЗРЯДЫ_БИТ)
        serotonin.stress(_bits(m))               # стоимость деления текущего числа
        digits.append(_DIGITS[m % base])
        m //= base
    if neg:
        serotonin.stress(1)
        digits.append("-")
    digits.reverse()
    return "".join(digits)


def _int_digits10(serotonin, m):
    """Десятичные цифры неотрицательного целого. Самозаряд слоя ≥1 (общий стресс за итоговую строку
    также берёт вызывающий через `_stress`). Используется только для короткого показателя Decimal."""
    serotonin.stress(1)                          # самозаряд слоя (≥1, независимо от _stress вызывающего)
    if m == 0:
        return "0"
    out = []
    while m > 0:
        out.append(_DIGITS[m % 10])
        m //= 10
    out.reverse()
    return "".join(out)


def decimal_to_text(serotonin, d):
    """Decimal → строка по правилу to-scientific-string (документированное поведение Python,
    совпадает со `str(Decimal)`).

    Знак, цифры и показатель берём из `d.as_tuple()` и расставляем сами; стресс за каждый
    выпускаемый символ. Никакого `str`/`format` над самим значением."""
    serotonin.stress(1)                          # самозаряд слоя (≥1; цифры ограничены CAP)
    sign, digits, exp = d.as_tuple()
    prefix = "-" if sign else ""
    # особые значения (в норме Typhon их не порождает: деление на ноль — отдельная ошибка)
    if exp == "F":
        return _stress(serotonin, prefix + "Infinity")
    if exp in ("n", "N"):
        return _stress(serotonin, prefix + ("sNaN" if exp == "N" else "NaN"))
    # конечное число: цифры-числа → символы вручную
    ds = "".join(_DIGITS[g] for g in digits)        # g — 0..9, символ берём сами
    n = len(ds)
    dv._stress_exp_arith(serotonin, exp)             # показатель не ограничен: сложение над ним платное
    adjusted = exp + n - 1
    if exp <= 0 and adjusted >= -6:
        # обычная запись, без экспоненты
        if exp == 0:
            body = ds
        else:
            point = n + exp                          # позиция точки в ds (может быть <= 0)
            if point <= 0:
                body = "0." + ("0" * (-point)) + ds
            else:
                body = ds[:point] + "." + ds[point:]
    else:
        # экспоненциальная запись
        mant = ds if n == 1 else ds[0] + "." + ds[1:]
        esign = "+" if adjusted >= 0 else "-"
        # Та же плата за показатель, что у `format` (`_dec_emit`): за его цифры и квадрат
        # длины в байтах — выпуск цифр делением на 10 квадратичен по разрядности. Раньше
        # здесь платилось только за выпущенные символы, и огромный показатель печатался
        # почти даром.
        serotonin.stress(1)
        serotonin.stress_magnitude(adjusted, dv._ПОЗИЦИИ_БИТ)
        serotonin.stress(adjusted.bit_length())
        stress_square(serotonin, adjusted.bit_length() // 8)
        body = mant + "E" + esign + _int_digits10(serotonin, -adjusted if adjusted < 0 else adjusted)
    return _stress(serotonin, prefix + body)


# ───────── указатель формата: разбор и применение (5.6.2) ─────────
#
# Грамматика (как у Python): [[fill]align][sign][#][0][width][grouping][.precision][type].
# Все поля разбираем и применяем сами; что не разобрали или не поддержали — чистый отказ
# (а не «как-нибудь»). Локале-зависимый тип 'n' переписываем в свой 'd' — вывод не зависит
# от настроек машины. Обслуживаются целое, строка, дробное и Decimal (с точностью и типами
# e/f/g/%; дробное и Decimal пришли подэтапом 5.6.3); логическое, None, байты и коллекции —
# через общий вывод в format_value (подэтап 5.6.6).

_ALIGNS = "<>^="
_INT_BASES = {"d": 10, "b": 2, "o": 8, "x": 16, "X": 16}


def _spec_int(serotonin, s):
    """ASCII-цифры указателя → целое, вручную (без int()). Поля ширины/точности невелики."""
    serotonin.stress(1)                 # самозаряд слоя ∝ длине поля (независимо от вызывающего)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    v = 0
    for ch in s:
        v = v * 10 + (ord(ch) - 48)
    return v


def _parse_spec(serotonin, spec):
    serotonin.stress(1)              # самозаряд слоя ∝ длине указателя (независимо от format_value)
    serotonin.stress_magnitude(len(spec), _ДЛИНА_БИТ)
    serotonin.stress(len(spec))
    fill, align, explicit_fill, i, n = " ", None, False, 0, len(spec)
    if n >= 2 and spec[1] in _ALIGNS:
        fill, align, explicit_fill, i = spec[0], spec[1], True, 2
    elif n >= 1 and spec[0] in _ALIGNS:
        align, i = spec[0], 1
    sign = "-"
    if i < n and spec[i] in "+- ":
        sign, i = spec[i], i + 1
    alt = False
    if i < n and spec[i] == "#":
        alt, i = True, i + 1
    zero = False
    if i < n and spec[i] == "0":
        zero, i = True, i + 1
        if not explicit_fill:           # ноль задаёт заполнитель '0'; выравнивание решает тип
            fill = "0"
    start = i
    while i < n and "0" <= spec[i] <= "9":
        i += 1
    width_str = spec[start:i]
    width = _spec_int(serotonin, width_str) if i > start else 0
    grouping = None
    if i < n and spec[i] in ",_":
        grouping, i = spec[i], i + 1
    precision = None
    if i < n and spec[i] == ".":
        i += 1
        start = i
        while i < n and "0" <= spec[i] <= "9":
            i += 1
        if i == start:
            raise TyphonError(ErrorKind.VALUE, "Format specifier missing precision", None, guest_type='ValueError')
        precision = _spec_int(serotonin, spec[start:i])
    typ = None
    if i < n:
        typ, i = spec[i], i + 1
    if i != n:
        raise TyphonError(ErrorKind.VALUE, "Invalid format specifier %r" % spec, None, guest_type='ValueError')
    return {"fill": fill, "align": align, "sign": sign, "alt": alt, "zero": zero,
            "width": width, "grouping": grouping, "precision": precision, "type": typ,
            "explicit_fill": explicit_fill, "width_str": width_str}


def _sign_str(negative, flag):
    if negative:
        return "-"
    if flag == "+":
        return "+"
    if flag == " ":
        return " "
    return ""


def _group_digits(serotonin, digits, sep, size):
    serotonin.stress(1)            # самозаряд слоя ∝ длине (до сборки группами)
    serotonin.stress_magnitude(len(digits), _ДЛИНА_БИТ)
    serotonin.stress(len(digits))
    out = []
    i = len(digits)
    while i > size:
        out.append(digits[i - size:i])
        i -= size
    out.append(digits[:i])
    out.reverse()
    return sep.join(out)


def _split_number(serotonin, mag):
    """Разделить величину на целую часть и остаток (с первого из '.', 'e', 'E', '%')."""
    serotonin.stress(1)               # самозаряд слоя ∝ длине
    serotonin.stress_magnitude(len(mag), _ДЛИНА_БИТ)
    serotonin.stress(len(mag))
    for i, ch in enumerate(mag):
        if ch in ".eE%":
            return mag[:i], mag[i:]
    return mag, ""


def _zero_group(serotonin, int_digits, target, sep, size):
    """Ноль-набивка целой части до ширины поля `target` с группировкой набитых нулей (как Python):
    добавляем ведущие нули до минимума цифр, при котором сгруппированная длина достигает target
    (может «перепрыгнуть» из-за разделителя). Самозаряд ∝ целевой ширине (независимо от вызывающего)."""
    serotonin.stress(1)                                   # пол: плата за сам шаг
    serotonin.stress_magnitude(target, _ШИРИНА_БИТ)       # ширина приходит ОТ СКРИПТА
    serotonin.stress(target if target > 0 else 0)         # ∝ ширине поля, ДО набивки нулями
    d = len(int_digits)
    while d + (d - 1) // size < target:
        d += 1
    return _group_digits(serotonin, "0" * (d - len(int_digits)) + int_digits, sep, size)


def _assemble_number(serotonin, sign, prefix, int_digits, frac, sp, group_size, groupable):
    """Собрать число: знак + приставка + целая часть (с группировкой) + дробь/суффикс,
    с учётом ширины/набивки/выравнивания. `frac` — '' или '.xx'/'eNN'/'%'/'.xxe+NN'.
    `groupable` — можно ли группировать целую часть (нет у inf/nan)."""
    do_group = bool(sp["grouping"]) and groupable
    gi = _group_digits(serotonin, int_digits, sp["grouping"], group_size) if do_group else int_digits
    width = sp["width"]
    # Четыре куска естественной длины — четыре отдельных списания, без сложения в аргументе.
    # Переменная `natural` остаётся для логики ниже, но ЦЕНОЙ она не служит.
    serotonin.stress(1)                              # пол: плата за сам шаг
    serotonin.stress_magnitude(width, _ШИРИНА_БИТ)   # ширина приходит ОТ СКРИПТА
    serotonin.stress(width)                          # поле наперёд — огромная ширина умирает здесь
    serotonin.stress(len(sign))
    serotonin.stress(len(prefix))
    serotonin.stress(len(gi))
    serotonin.stress(len(frac))
    natural = len(sign) + len(prefix) + len(gi) + len(frac)
    if width <= natural:
        return sign + prefix + gi + frac
    align = sp["align"] or ("=" if sp["zero"] else ">")
    pad = width - natural
    fill = sp["fill"]
    if align == "=":
        if sp["zero"] and do_group:                 # набитые нули тоже группируются
            gi = _zero_group(serotonin, int_digits, width - len(sign) - len(prefix) - len(frac),
                             sp["grouping"], group_size)
            return sign + prefix + gi + frac
        return sign + prefix + (fill * pad) + gi + frac
    if align == ">":
        return (fill * pad) + sign + prefix + gi + frac
    if align == "<":
        return sign + prefix + gi + frac + (fill * pad)
    left = pad // 2                                 # "^"
    core = sign + prefix + gi + frac
    return (fill * left) + core + (fill * (pad - left))


def _assemble_str(serotonin, body, sp):
    """Сборка строки: ширина/набивка/выравнивание (без знака/приставки/группировки; '=' запрещён)."""
    width = sp["width"]
    serotonin.stress(1)
    serotonin.stress_magnitude(width, _ШИРИНА_БИТ)
    serotonin.stress_magnitude(len(body), _ДЛИНА_БИТ)
    serotonin.stress(max(width, len(body)))          # поле наперёд
    pad = width - len(body)
    if pad <= 0:
        return body
    align = sp["align"] or "<"
    fill = sp["fill"]
    if align == ">":
        return (fill * pad) + body
    if align == "<":
        return body + (fill * pad)
    left = pad // 2                                 # "^"
    return (fill * left) + body + (fill * (pad - left))


def _format_int(serotonin, n, sp):
    typ = sp["type"]
    if typ in (None, "n"):                          # 'n' локале-зависимый → переписываем в наш 'd'
        typ = "d"
    base = _INT_BASES.get(typ)
    if base is None:
        raise TyphonError(ErrorKind.VALUE, "unknown format code for object of type %r" % typ, None, guest_type='ValueError')
    if sp["precision"] is not None:
        raise TyphonError(ErrorKind.VALUE, "Precision not allowed in integer format specifier", None, guest_type='ValueError')
    if sp["grouping"] == "," and base != 10:
        raise TyphonError(ErrorKind.VALUE, "Cannot specify ',' with this type", None, guest_type='ValueError')
    negative = n < 0
    mag = int_to_text(serotonin, -n if negative else n, base)
    if typ == "X":
        mag = mag.upper()
    prefix = ""
    if sp["alt"] and base != 10:
        prefix = {2: "0b", 8: "0o", 16: ("0X" if typ == "X" else "0x")}[base]
    return _assemble_number(serotonin, _sign_str(negative, sp["sign"]), prefix, mag, "",
                            sp, 3 if base == 10 else 4, True)


def _format_str(serotonin, s, sp):
    if sp["type"] not in (None, "s"):
        raise TyphonError(ErrorKind.VALUE, "unknown format code for str: %r" % sp["type"], None, guest_type='ValueError')
    if sp["sign"] != "-" or sp["alt"] or sp["grouping"]:
        raise TyphonError(ErrorKind.VALUE, "Sign not allowed in string format specifier", None, guest_type='ValueError')
    if sp["align"] == "=":
        raise TyphonError(ErrorKind.VALUE, "'=' alignment not allowed in string format specifier", None, guest_type='ValueError')
    body = s if sp["precision"] is None else s[:sp["precision"]]
    return _assemble_str(serotonin, body, sp)


_FLOAT_TYPES = (None, "e", "E", "f", "F", "g", "G", "%")


def _format_float(serotonin, x, sp):
    """Цифры дробного даёт ядро Python (64 бита — ограничено); знак, группировку, ширину,
    набивку и выравнивание накладываем сами."""
    typ = sp["type"]
    if typ == "n":                                  # локале-зависимый → наш машинно-независимый
        typ = "g"
    if typ not in _FLOAT_TYPES:
        raise TyphonError(ErrorKind.VALUE, "unknown format code for a float: %r" % typ, None, guest_type='ValueError')
    core = ""                                       # «цифровой» указатель: только #, точность, тип
    if sp["alt"]:
        core += "#"
    if sp["precision"] is not None:
        core += "." + _int_digits10(serotonin, sp["precision"])
    if typ is not None:
        core += typ
    # ловит и -0.0. У NaN знака в записи нет, как у Python: `str(-float('nan'))` — `nan`.
    negative = math.copysign(1.0, x) < 0.0 and x == x
    try:
        mag = format(abs(x), core)                  # ← ядро Python: округление и запись e/f/g
    except (ValueError, TypeError):
        raise TyphonError(ErrorKind.VALUE, "invalid format specifier for a float", None, guest_type='ValueError')
    serotonin.stress(1)
    serotonin.stress_magnitude(len(mag), _ДЛИНА_БИТ)
    serotonin.stress(len(mag))
    int_part, frac = _split_number(serotonin, mag)
    return _assemble_number(serotonin, _sign_str(negative, sp["sign"]), "", int_part, frac,
                            sp, 3, int_part.isdigit())


_DECIMAL_TYPES = (None, "e", "E", "f", "F", "g", "G", "%", "n")


def _dec_adjusted(d):
    return d.exp + len(d.coeff) - 1


def _dec_round_places(serotonin, d, places):
    """Привести конечный ненулевой Dec к РОВНО `places` значащим цифрам (к чётному).

    Один проход: сравниваем длину коэффициента с целью. Не хватает — дописываем нули справа и
    уменьшаем показатель. Лишние — отрезаем их одним округлением целого; если округление дало
    перенос (стало places+1 цифр, всегда вида 10…0), младший ноль убираем и показатель +1.
    Особые значения и нули возвращаются без изменений."""
    if d.is_special() or d.is_zero():
        return d
    coeff = d.coeff
    serotonin.stress(1)                                   # пол: плата за сам шаг
    serotonin.stress_magnitude(len(coeff), _ДЛИНА_БИТ)    # гейт по длине коэффициента
    serotonin.stress(len(coeff))                          # плата за коэффициент
    serotonin.stress_magnitude(places, _ДЛИНА_БИТ)        # цель приходит от скрипта (точность)
    serotonin.stress(places)                              # плата за цель
    dv._stress_exp_arith(serotonin, d.exp)                # показатель сдвинется

    surplus = len(coeff) - places
    if surplus <= 0:
        # короче цели: точность не теряется, только «раздвигаем» запись нулями
        return Dec(serotonin, "fin", d.sign, tuple(coeff) + (0,) * (-surplus), d.exp + surplus)

    whole = dv._digits_to_int(serotonin, coeff)
    rounded, _ = dv._round_int_half_even(whole, surplus)
    fresh = dv._int_to_digits(serotonin, rounded)
    shift = surplus
    if len(fresh) > places:
        # перенос через разряд: 99.97 → 100.0 — лишняя цифра всегда ноль, её и убираем
        fresh = fresh[:places]
        shift = surplus + 1
    return Dec(serotonin, "fin", d.sign, fresh, d.exp + shift)


def _dec_special_body(d):
    if d.is_inf():
        return "Infinity"
    if d.is_snan():
        return "sNaN"
    return "NaN"


def _dec_coeff_text(serotonin, coeff):
    """Цифры коэффициента → строка (символы из _DIGITS). Плата ∝ числу цифр, до сборки."""
    serotonin.stress(1)
    serotonin.stress_magnitude(len(coeff), _ДЛИНА_БИТ)
    serotonin.stress(len(coeff))
    return "".join(_DIGITS[c] for c in coeff)


def _dec_layout(serotonin, d, typ, prec):
    """Шаг 1, «раскладка» конечного Dec: округлить по точности и выбрать нотацию.

    Возвращает нейтральную тройку (цифры, точка, показатель):
      цифры      — строка значащих цифр (уже округлённых);
      точка      — сколько цифр стоит ДО десятичной точки; ≤ 0 — точка левее всех цифр
                   (впереди «0.» и нули), > len(цифры) — справа дописываются нули;
      показатель — печатаемый показатель научной записи, либо None для обычной записи.
    Как печатать знак, точку, букву и заполнение — забота шага 2."""
    if typ in ("f", "F", "%"):
        # фиксированная запись; у '%' значение ×100 — это просто показатель +2
        work = d
        if typ == "%":
            dv._stress_exp_arith(serotonin, d.exp)
            work = Dec(serotonin, "fin", d.sign, d.coeff, d.exp + 2)
        if prec is not None:
            dv._stress_exp_arith(serotonin, prec)
            work = dv.rescale(work, -prec)           # к показателю −точность, к чётному
        digits = _dec_coeff_text(serotonin, work.coeff)
        if work.is_zero() and work.exp > 0:
            return digits, 1, None                   # 0E+3 в f — это просто «0»
        dv._stress_exp_arith(serotonin, work.exp)
        return digits, len(digits) + work.exp, None

    if typ in ("e", "E"):
        # научная запись: ровно одна цифра до точки
        if prec is None:
            digits = _dec_coeff_text(serotonin, d.coeff)
            base_exp = d.exp
        elif d.is_zero():
            # нуль не округляется, а «растягивается» до prec+1 нулей при том же показателе
            dv._stress_magnitude(serotonin, prec)
            serotonin.stress(1)
            digits = "0" + "0" * prec
            base_exp = d.exp
        else:
            r = _dec_round_places(serotonin, d, prec + 1)
            digits = _dec_coeff_text(serotonin, r.coeff)
            base_exp = r.exp
        dv._stress_exp_arith(serotonin, base_exp)
        return digits, 1, base_exp + len(digits) - 1

    # без типа, g, G, n: правило str(), при точности — не больше prec значащих цифр
    work = d
    if prec is not None:
        limit = prec if prec > 0 else 1
        if not d.is_zero() and len(d.coeff) > limit:
            work = _dec_round_places(serotonin, d, limit)
    digits = _dec_coeff_text(serotonin, work.coeff)
    dv._stress_exp_arith(serotonin, work.exp)
    top = work.exp + len(digits) - 1                 # порядок старшей цифры
    if work.exp <= 0 and top >= -6:
        return digits, len(digits) + work.exp, None
    return digits, 1, top


def _dec_emit(serotonin, negative, layout, typ, sp):
    """Шаг 2, «вывод»: из тройки шага 1 собрать целую часть и хвост и отдать сборщику."""
    digits, point, shown = layout
    if point <= 0:
        dv._stress_magnitude(serotonin, -point)      # ведущие нули после «0.» — до их выпуска
        head = "0"
        rest = "0" * (-point) + digits
    elif point >= len(digits):
        dv._stress_magnitude(serotonin, point - len(digits))   # хвостовые нули целой части
        head = digits + "0" * (point - len(digits))
        rest = ""
    else:
        head = digits[:point]
        rest = digits[point:]

    tail = ("." + rest) if (rest or sp["alt"]) else ""
    if shown is not None:
        serotonin.stress(1)
        serotonin.stress_magnitude(shown, dv._ПОЗИЦИИ_БИТ)     # показатель не ограничен
        serotonin.stress(shown.bit_length())                    # плата за его цифры
        # выпуск цифр делением на 10 квадратичен по разрядности показателя: доплачиваем
        # квадрат его длины в байтах (stress_square не вычисляет квадрат вслепую). Замер:
        # показатель в 10^6 бит печатается ~30 с — такой обязан выгореть, и выгорает.
        stress_square(serotonin, shown.bit_length() // 8)
        letter = "e" if typ in ("e", "g", "n") else "E"
        mark = "-" if shown < 0 else "+"
        tail = tail + letter + mark + _int_digits10(serotonin, -shown if shown < 0 else shown)
    if typ == "%":
        tail = tail + "%"
    return _assemble_number(serotonin, _sign_str(negative, sp["sign"]), "", head, tail,
                            sp, 3, True)


def _dec_special_text(serotonin, d, sp):
    """Infinity / NaN / sNaN: тип и точность не действуют, набивки нулём нет — заполнитель
    пробел (если явный не задан), выравнивание по умолчанию вправо."""
    body = _dec_special_body(d)
    if sp["type"] == "%":
        body = body + "%"
    sign = _sign_str(d.sign == 1, sp["sign"])
    width = sp["width"]
    serotonin.stress(1)                              # пол
    serotonin.stress_magnitude(width, _ШИРИНА_БИТ)   # ширина приходит ОТ СКРИПТА
    serotonin.stress(width)                          # поле наперёд
    serotonin.stress(len(sign))
    serotonin.stress(len(body))
    room = width - len(sign) - len(body)
    if room <= 0:
        return sign + body
    fill = sp["fill"] if sp["explicit_fill"] else " "
    align = sp["align"] or ">"
    if align == "<":
        return sign + body + fill * room
    if align == "=":
        return sign + fill * room + body
    if align == "^":
        before = room // 2
        return fill * before + sign + body + fill * (room - before)
    return fill * room + sign + body


def _format_decimal(serotonin, d, sp):
    """format(Decimal, spec) по разобранному указателю `sp` — побуквенно как Python (3.13 и новее).
    Пол за запрос уже взял format_value; дальше платит каждый шаг за свою работу."""
    typ = sp["type"]
    if typ not in _DECIMAL_TYPES:
        raise TyphonError(ErrorKind.VALUE,
                          "Unknown format code %r for object of type 'Decimal'" % typ, None, guest_type='ValueError')
    if typ == "n" and sp["grouping"]:
        raise TyphonError(ErrorKind.VALUE, "Cannot specify ',' with 'n'", None, guest_type='ValueError')
    if sp["zero"] and sp["align"] is not None:
        raise TyphonError(ErrorKind.VALUE, "'0' flag is not allowed with explicit alignment", None, guest_type='ValueError')
    if sp["width_str"].startswith("0"):
        raise TyphonError(ErrorKind.VALUE,
                          "invalid format specifier: width must not start with zero", None, guest_type='ValueError')
    if d.is_special():
        return _dec_special_text(serotonin, d, sp)
    layout = _dec_layout(serotonin, d, typ, sp["precision"])
    return _dec_emit(serotonin, d.sign == 1, layout, typ, sp)


def _str_repr(serotonin, s):
    """repr() строки точь-в-точь как Python. Кавычка как в Python: одинарная; если в строке есть «'»
    и нет «"» — двойная. Экранируем обратный слеш, выбранную кавычку, перевод строки, возврат
    каретки, табуляцию. Любой ОСТАЛЬНОЙ непечатаемый символ (классификация — ch.isprintable():
    категория Unicode «Other»/«Separator», кроме пробела 0x20) экранируем по ширине кодовой точки:
    \\xXX (≤0xff), \\uXXXX (≤0xffff), \\UXXXXXXXX (выше). Печатаемые, включая не-ASCII буквы, — как
    есть. Это в точности поведение CPython repr."""
    serotonin.stress(1)                 # самозаряд слоя ∝ длине ДО построения (независимо от _stress)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    quote = '"' if ("'" in s and '"' not in s) else "'"
    out = [quote]
    for ch in s:
        if ch == "\\":
            out.append("\\\\")
        elif ch == quote:
            out.append("\\" + quote)
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif not ch.isprintable():
            o = ord(ch)
            if o <= 0xff:
                out.append("\\x%02x" % o)
            elif o <= 0xffff:
                out.append("\\u%04x" % o)
            else:
                out.append("\\U%08x" % o)
        else:
            out.append(ch)
    out.append(quote)
    return _stress(serotonin, "".join(out))


def _bytes_repr(serotonin, b):
    """repr() байтов точь-в-точь как Python: форма b'...'. Кавычка как у строки (одинарная; если есть
    «'» и нет «"» — двойная). Экранируем обратный слеш, выбранную кавычку, перевод строки, возврат
    каретки, табуляцию. Печатаемый ASCII (0x20..0x7e) — как символ; всё прочее (управляющие и все байты
    ≥0x80) — как \\xHH. \\u/\\U у байтов не бывает (значения только 0..255). str(bytes) совпадает с
    repr(bytes), поэтому это сразу и str-, и repr-форма."""
    serotonin.stress(1)                 # самозаряд слоя ∝ длине ДО построения
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    quote = '"' if (0x27 in b and 0x22 not in b) else "'"
    qb = 0x22 if quote == '"' else 0x27
    out = ["b", quote]
    for byte in b:                               # обход байтов даёт числа
        if byte == 0x5c:                         # обратный слеш
            out.append("\\\\")
        elif byte == qb:                         # выбранная кавычка
            out.append("\\" + quote)
        elif byte == 0x0a:
            out.append("\\n")
        elif byte == 0x0d:
            out.append("\\r")
        elif byte == 0x09:
            out.append("\\t")
        elif 0x20 <= byte <= 0x7e:
            out.append(chr(byte))
        else:
            out.append("\\x%02x" % byte)
    out.append(quote)
    return _stress(serotonin, "".join(out))


def _container_text(serotonin, value, level=0):
    """Коллекция → текст НАШИМ обходом (не питоновским выводом). Элементы печатаются в форме repr
    (как и у Python: и str, и repr коллекции показывают элементы через repr). Стресс: экспонента по
    глубине вложенности (1.11^уровень) + за каждый выпускаемый символ + стресс элементов в to_repr."""
    serotonin.stress(depth_cost(level))                   # экспонента по глубине вложенности
    deeper = level + 1
    if isinstance(value, list):
        body = ", ".join(to_repr(serotonin, el, deeper) for el in value)
        return _stress(serotonin, "[" + body + "]")
    if isinstance(value, tuple):
        if len(value) == 1:
            return _stress(serotonin, "(" + to_repr(serotonin, value[0], deeper) + ",)")   # одиночный кортеж
        body = ", ".join(to_repr(serotonin, el, deeper) for el in value)
        return _stress(serotonin, "(" + body + ")")
    if isinstance(value, ddict.TyphonDict):
        pairs = ddict.iter_pairs(value)
        body = ", ".join(to_repr(serotonin, k, deeper) + ": " + to_repr(serotonin, v, deeper) for k, v in pairs)
        return _stress(serotonin, "{" + body + "}")
    if isinstance(value, sv.TyphonSet):
        items = sv.iter_items(value)
        if not items:
            return _stress(serotonin, "set()")       # пустое множество — set(), а не {} (это пустой словарь)
        body = ", ".join(to_repr(serotonin, el, deeper) for el in items)
        return _stress(serotonin, "{" + body + "}")
    raise TyphonError(ErrorKind.INTERNAL, "internal formatting error", None,
                      debug="не коллекция в выводе коллекции")


def _lazy_text(serotonin, value):
    """Текст ленивой последовательности — детерминированно, без адресов: range(a, b[, c]) либо <вид>."""
    serotonin.stress(1)                          # самозаряд слоя (≥1; поэлементный — в обходе ниже)
    if value.kind == "range":
        body = int_to_text(serotonin, value.a, 10) + ", " + int_to_text(serotonin, value.b, 10)
        if value.c != 1:
            body += ", " + int_to_text(serotonin, value.c, 10)
        return _stress(serotonin, "range(" + body + ")")
    return _stress(serotonin, "<" + value.kind + ">")


def _тип_ли(значение):
    from . import DANGER_types as _типы
    return _типы.это_тип(значение)


def to_text(serotonin, value, level=0):
    """str()-форма значения (обычный текст): то, что подставляется в f-поле без указателя и при !s.
    Числа — нашим выводом (без питоновских str/format); строка — она сама; логическое — True/False;
    «ничего» — None; коллекция — нашим обходом (элементы в repr)."""
    from . import DANGER_exceptions as exceptions
    if isinstance(value, exceptions.ExceptionValue):
        return exceptions.text(serotonin, value, False, level)
    if value is None:
        return _stress(serotonin, "None")
    # Печать типа совпадает с питоновской: `str(int)` даёт `<class 'int'>`. Совпадение
    # здесь важнее краткости — печать типа встречается в отладке.
    if _тип_ли(value):
        return _stress(serotonin, repr(value))
    if isinstance(value, bool):
        return _stress(serotonin, "True" if value else "False")
    if isinstance(value, str):
        return _stress(serotonin, value)
    if isinstance(value, bytes):
        return _bytes_repr(serotonin, value)
    if isinstance(value, (int, float, Dec)):
        return format_value(serotonin, value, "")        # пустой указатель → плоский вывод числа
    if isinstance(value, (list, tuple, ddict.TyphonDict, sv.TyphonSet)):
        return _container_text(serotonin, value, level)
    if isinstance(value, _lazy.LazySeq):
        return _lazy_text(serotonin, value)
    from . import DANGER_regex as _re
    r = _re.render(value)
    if r is not None:
        return _stress(serotonin, r)
    from . import DANGER_math as _math
    rm = _math.render(value)
    if rm is not None:
        return _stress(serotonin, rm)
    from . import DANGER_files as _files
    rf = _files.render(value)
    if rf is not None:
        return _stress(serotonin, rf)
    from . import DANGER_handles as _handles
    if _handles.is_handle(value):
        # 0.10.0: `@typhon_str`, иначе `@typhon_repr` — у живого объекта. Мёртвый и объект без
        # пометок печатается капсулой ниже: печать к фасаду мёртвого не лезет.
        from . import DANGER_protocol as _протокол
        текст = _протокол.текст(serotonin, value, False)
        if текст is not None:
            return текст
    rh = _handles.render(value)   # ⚠ ОТСЮДА В РЕЕСТР НЕ ЛЕЗТЬ: МЁРТВЫЙ хэндл обязан печататься.
    if rh is not None:            # Проверка живости здесь сломала бы диагностику ровно тогда, когда
                                  # она нужнее всего: разбираешь, почему объект недействителен, и не
                                  # можешь его показать. Печать читает только капсулу, не объект.
        # Хэндл печатается как <Имя> — детерминированно, без адресов памяти.
        #
        # Печать разрешена, хотя почти всё остальное хэндлу запрещено, и это не
        # послабление: значение, которое нельзя показать, невозможно отлаживать. Скрипт,
        # получивший не тот объект, должен иметь возможность это увидеть — иначе ошибка
        # проявится позже и в другом месте. Показывается при этом только имя типа — ничего
        # о самом объекте.
        return _stress(serotonin, rh)
    # ХВОСТ. Был INTERNAL с именем ПИТОНОВСКОГО класса реализации — два нарушения разом:
    # internal означает «сломалась библиотека» и не должен уходить наружу как реакция на
    # значение, а имя класса — прямое раскрытие внутреннего устройства. Теперь честный отказ
    # по типу, без имени типа в тексте вовсе — см. _reject_render.
    _reject_render(value, "не выводится в текст")


def _reject_render(value, что):
    """Отказ по типу для значения, которое в текст не выводится.

    Вид ошибки — TYPE, а не INTERNAL: internal означает «сломалась библиотека» и не должен
    уходить наружу как реакция на значение.

    Имя типа в текст НЕ подставляется вовсе — ни питоновского класса (это раскрытие
    внутреннего устройства), ни языкового. Языкового нельзя по простой причине: досюда
    доходит только тип, которого `type_name` тоже не знает, и обращение к нему подняло бы
    ту самую внутреннюю ошибку, которую мы здесь и убираем. Читающему достаточно знать, что
    произошло; как библиотека устроена внутри — не его дело."""
    raise TyphonError(ErrorKind.TYPE,
                      "internal error", None, debug="значение неподдерживаемого типа %s" % что)


def to_repr(serotonin, value, level=0):
    """repr()-форма. Отличается от to_text только для строк (кавычки+экранирование). Для коллекций
    совпадает (элементы и так в repr). Числа/логическое/«ничего» — как str."""
    from . import DANGER_exceptions as exceptions
    if isinstance(value, exceptions.ExceptionValue):
        return exceptions.text(serotonin, value, True, level)
    if isinstance(value, str):
        return _str_repr(serotonin, value)
    if isinstance(value, (list, tuple, ddict.TyphonDict, sv.TyphonSet)):
        return _container_text(serotonin, value, level)
    if isinstance(value, Dec):
        # ⚠ repr у Decimal — `Decimal('1.5')`, как у Python, а не `1.5`. Раньше `[Decimal('1.5')]`
        # печатался как `[1.5]`, неотличимо от списка float: скрипт молча видел другой текст.
        return _stress(serotonin, "Decimal('" + to_text(serotonin, value, level) + "')")
    from . import DANGER_handles as _handles
    if _handles.is_handle(value):
        # 0.10.0: `repr(obj)`, `{obj!r}`, объект внутри печатаемого списка — `@typhon_repr`
        # (не `@typhon_str`: как у Python). Нет пометки или мёртвый — капсула.
        from . import DANGER_protocol as _протокол
        текст = _протокол.текст(serotonin, value, True)
        if текст is not None:
            return текст
        return _stress(serotonin, _handles.render(value))
    return to_text(serotonin, value, level)


def to_ascii(serotonin, value, level=0):
    """ascii()-форма: как repr, затем не-ASCII символы экранируются \\xXX / \\uXXXX / \\UXXXXXXXX."""
    r = to_repr(serotonin, value, level)
    serotonin.stress(1)                 # самозаряд слоя ∝ длине repr ДО цикла раздувания
    serotonin.stress_magnitude(len(r), _ДЛИНА_БИТ)
    serotonin.stress(len(r))
    out = []
    for ch in r:
        o = ord(ch)
        if o < 0x80:
            out.append(ch)
        elif o <= 0xff:
            out.append("\\x%02x" % o)
        elif o <= 0xffff:
            out.append("\\u%04x" % o)
        else:
            out.append("\\U%08x" % o)
    return _stress(serotonin, "".join(out))


def render_field(serotonin, value, conversion, spec):
    """Общий ФИНИШЁР одного поля для f-строк И str.format (DRY: один движок, два места).
    Применяет преобразование (!s/!r/!a) и указатель формата — нашим выводом в текст.
    `conversion`: None / "s" / "r" / "a". `spec`: строка (уже собранная, в т.ч. из вложенных полей)."""
    if conversion == "s":
        value = to_text(serotonin, value)
    elif conversion == "r":
        value = to_repr(serotonin, value)
    elif conversion == "a":
        value = to_ascii(serotonin, value)
    return format_value(serotonin, value, spec)            # сам списывает (вкл. ширину указателя — ДО сборки)


def format_value(serotonin, value, spec):
    """Применить указатель формата к значению: целое, строка, дробное, Decimal; логическое,
    None, байты и коллекции — через общий вывод 5.6.6 (для коллекций указатель применяется к тексту)."""
    serotonin.stress(1)                      # стресс за разбор указателя
    serotonin.stress_magnitude(len(spec), _ДЛИНА_БИТ)
    serotonin.stress(len(spec))
    sp = _parse_spec(serotonin, spec)
    if isinstance(value, bool):
        # как в Python (bool — подтип int): пустой указатель → True/False; непустой → как целое 0/1
        if spec == "":
            return _stress(serotonin, "True" if value else "False")
        return _format_int(serotonin, int(value), sp)
    if isinstance(value, int):
        return _format_int(serotonin, value, sp)
    if isinstance(value, str):
        return _format_str(serotonin, value, sp)
    if isinstance(value, float):
        return _format_float(serotonin, value, sp)
    if isinstance(value, Dec):
        return _format_decimal(serotonin, value, sp)
    if value is None:
        if spec != "":
            raise TyphonError(ErrorKind.VALUE, "unsupported format string passed to none", None)
        return _stress(serotonin, "None")
    if isinstance(value, bytes):
        # Байты выводятся своим repr-видом (b'...'), как в Python: `f"{b'a'}"` даёт "b'a'".
        # Ветки не было вовсе, отчего `str(b'a')` работал, а `f'{x}'` и `'{}'.format(x)`
        # падали — при том что `f'{x!r}'` работал, потому что идёт через to_repr.
        #
        # УКАЗАТЕЛЬ ФОРМАТА на байтах ОТВЕРГАЕТСЯ — как и в Python, где `f"{b'a':>10}"`
        # даёт TypeError: у байтов нет форматирования с указателем. Без этой проверки мы
        # оказались бы МЯГЧЕ Python, а расхождение одностороннее (Typhon.md, «Язык» →
        # «Отличия от Python»): мы бываем строже и никогда мягче. Программа, работающая
        # здесь, обязана работать и там.
        if spec != "":
            raise TyphonError(ErrorKind.TYPE,
                              "unsupported format string passed to bytes", None)
        return _format_str(serotonin, to_repr(serotonin, value), sp)
    if isinstance(value, (list, tuple, ddict.TyphonDict, sv.TyphonSet)):
        return _format_str(serotonin, _container_text(serotonin, value), sp)
    from . import DANGER_handles as _handles
    if _handles.is_handle(value):
        # `f"{h}"` печатает <Имя>; `f"{h:>10}"` ОТВЕРГАЕТСЯ — ровно как у байтов выше.
        #
        # Ветка нужна отдельно от `to_text`, потому что поле f-строки без преобразования
        # (!s/!r) приходит сюда напрямую, минуя `to_text`: без неё `str(h)` работал бы, а
        # `f"{h}"` падал — та самая несогласованность, которую чинили для байтов.
        #
        # Указатель отвергается затем, что выравнивание и ширина — это форматирование
        # ТЕКСТА, а у хэндла текста нет: есть служебная пометка о том, какой объект лежит в
        # переменной. Разрешив `{h:>10}`, мы бы позволили скрипту верстать по ней таблицы, и
        # длина пометки стала бы наблюдаемой величиной, от которой зависит вывод.
        if spec != "":
            raise TyphonError(ErrorKind.TYPE,
                              "unsupported format string passed to this object", None,
                          debug="указатель формата неприменим к хэндлу пакета")
        # 0.10.0: тот же текст, что у `str(obj)` (`@typhon_str` у живого); мёртвый — капсула.
        return to_text(serotonin, value)
    from . import DANGER_exceptions as exceptions
    if isinstance(value, exceptions.ExceptionValue):
        if spec:
            raise TyphonError(ErrorKind.TYPE, "unsupported format string passed to exception",
                              guest_type="TypeError")
        return exceptions.text(serotonin, value)
    # ХВОСТ форматирования — тот же случай, см. to_text.
    _reject_render(value, "не выводится по указателю формата")
