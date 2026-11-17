# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Разбор строки в число (слой значений).

Перевод текста в число делается ВРУЧНУЮ, с стрессом на опасность за КАЖДЫЙ прочитанный символ
и за КАЖДЫЙ шаг роста результата. Питоновский `int()` на строке НЕ используется — поэтому
сверхлинейная (квадратичная) стоимость перевода длинного числа оплачивается по ходу, и
гигантский литерал умирает на серотонине ещё до того, как соберётся. Это закрывает дыру по
построению, а не перечислением случаев.

Кого обслуживает (один и тот же код):
  - лексер (слой 3): числовые литералы и шестнадцатеричные экранирования в строках;
  - интерпретатор (этап 5.6.4): функции `int(...)` / `float(...)` / `Decimal(...)` во время работы.

Разбор в `Decimal` тоже ручной: строку читаем сами по своей грамматике (знак, цифры, точка,
показатель), а САМО ЗНАЧЕНИЕ собираем из уже разобранных частей фабрикой собственного типа
`Dec` (`DANGER_decimal.make_fin` и др.). Питоновский разбор строки (`Decimal("...")`) не
вызывается — это упаковка готовых компонентов, а не стрингификация.

Почему файл живёт здесь, в слое значений: ему нужны только счётчик серотонина (слой 1) и ошибки
(слой 1); ни лексер, ни парсер ему не требуются, а пользуются им оба — значит общий низкий
кирпич, без кольцевой зависимости (лексер/парсер смотрят вниз на слой значений, не наоборот).

Дробное (float) — оговорённое исключение. Сам перевод десятичной записи в ближайшее двоичное
число (корректное округление — сложный алгоритм, руками легко наврать) делает готовое средство
Python, но НЕ голым вызовом: снаружи мы списываем стресс по длине входа, а питоновскую ошибку
заворачиваем в чистую ошибку Typhon. Размер float ограничен 64 битами, поэтому лишней опасности
он не несёт.
"""

from . import DANGER_decimal as dv

from ..errors import TyphonError, ErrorKind

# Значение цифры: '0'..'9' → 0..9, 'a'..'z' → 10..35. Для оснований 2..36.
_DIGIT_VALUE = {ch: i for i, ch in enumerate("0123456789abcdefghijklmnopqrstuvwxyz")}


# Пороги по типичным объёмам с запасом.
#   _ЗАПИСЬ_БИТ — длина текстовой записи числа: типично единицы-десятки символов,
#     тяжело-честно тысяча (координата высокой точности), ×10 → десять тысяч.
#     Порог 14 бит (16384). Ниже стены CPython на 4300 цифр — она бэкстоп, не защита.
#   _РЕЗУЛЬТАТ_БИТ — разрядность накопленного числа при переводе по Горнеру:
#     типично десятки бит, тяжело-честно тысячи (большое целое), ×10 → десятки тысяч.
#     Порог 16 бит (65536 разрядов ≈ 20 тысяч цифр).
_ЗАПИСЬ_БИТ = 14
_РЕЗУЛЬТАТ_БИТ = 16


def _bits(n):
    """Число двоичных разрядов неотрицательного целого, не меньше 1 (для стресса за шаг)."""
    return max(1, n.bit_length())


def parse_int_digits(serotonin, digits, base, position=None):
    """Перевод строки ЦИФР в целое по основанию `base` (2..36).

    `digits` — только цифры: без знака, без приставки `0x`/`0o`/`0b`, без разделителей `_`
    (их убирает вызывающий). Метод Горнера: result = result*base + цифра, на каждом шаге —
    стресс за прочитанный символ и за стоимость умножения растущего результата на основание.
    Неверная для основания цифра → чистая ошибка Typhon. Питоновский `int()` не вызывается.
    """
    result = 0
    for ch in digits:
        serotonin.stress(1)                              # стресс за прочитанный символ
        d = _DIGIT_VALUE.get(ch.lower())
        if d is None or d >= base:
            raise TyphonError(ErrorKind.VALUE,
                              "invalid literal for int(): digit %r for base %d" % (ch, base),
                              position, guest_type='ValueError')
        # Шаг и разрядность накопленного — разные опасности, списываются по отдельности.
        serotonin.stress(1)                              # шаг перевода
        serotonin.stress_magnitude(result, _РЕЗУЛЬТАТ_БИТ)   # гейт по разрядности
        serotonin.stress(_bits(result))                  # величина: столько разрядов
        result = result * base + d
    return result


def parse_float_text(serotonin, text, position=None):
    """Перевод десятичной записи в ближайшее двоичное дробное (float).

    Корректное округление выполняет готовое средство Python, но стресс за длину входа списываем
    САМИ и наперёд: с запасом по квадрату длины, потому что корректное округление длинной записи
    в худшем случае требует работы с большими числами сверхлинейно. Вход уже оплачен при
    создании, так что переплата безопасна, а гигантская запись умирает здесь, до перевода.
    Питоновскую ошибку (кривая запись) превращаем в чистую ошибку Typhon. Результат — 64 бита.
    """
    n = len(text)
    # Квадрат по длине записи: корректное округление длинной записи требует работы с
    # большими числами сверхлинейно. Лестница — гейт, гейт, ширина, доплата.
    serotonin.stress(1)                                  # пол: плата за сам шаг
    serotonin.stress_magnitude(n, _ЗАПИСЬ_БИТ)           # гейт ДО умножения
    serotonin.stress(n)                                  # «списать ширину»
    # безопасно: `n` ограничен гейтом по _ЗАПИСЬ_БИТ выше и уже оплачен как ширина
    serotonin.stress(n * n)                              # ~ n^2, консервативно
    try:
        return float(text)
    except (ValueError, OverflowError):
        raise TyphonError(ErrorKind.VALUE, "could not convert string to float", position, guest_type='ValueError')


_INT_PREFIX = {"x": 16, "o": 8, "b": 2}     # 0x/0o/0b → основание


def parse_int_text(serotonin, text, base=10, position=None):
    """Полный разбор строки в целое (как питоновский `int(s, base)`), но вручную.

    Грамматика наша и строгая: пробелы по краям, необязательный знак, приставка `0x`/`0o`/`0b`
    (для основания 0 — определяет основание; для 2/8/16 — необязательна), разделители `_` ТОЛЬКО
    между цифрами (и один сразу после приставки). Сами цифры в целое переводит `parse_int_digits`
    (Горнер, с стрессом). Питоновский `int()` не вызывается. Что не по грамматике — чистый отказ.
    """
    serotonin.stress(1)                              # пол: плата за сам шаг
    serotonin.stress_magnitude(len(text), _ЗАПИСЬ_БИТ)   # гейт по длине записи
    serotonin.stress(len(text))                      # стресс за просмотр всей строки
    if base != 0 and not (2 <= base <= 36):
        raise TyphonError(ErrorKind.VALUE, "int() base must be >= 2 and <= 36, or 0", position, guest_type='ValueError')
    s = _ascii_цифры(text.strip())              # int() обрезает пробелы; чужие цифры — как в Python
    i, n = 0, len(s)
    sign = 1
    if i < n and s[i] in "+-":
        sign = -1 if s[i] == "-" else 1
        i += 1
    eff = 10 if base == 0 else base
    had_prefix = False
    if i + 1 < n and s[i] == "0" and s[i + 1] in "xXoObB":
        pfx = _INT_PREFIX[s[i + 1].lower()]
        if base == 0 or base == pfx:
            eff, had_prefix, i = pfx, True, i + 2
    digits, prev_digit = [], False
    j = i
    while j < n:
        ch = s[j]
        if ch == "_":
            if not prev_digit and not (had_prefix and j == i):
                raise TyphonError(ErrorKind.VALUE, "invalid literal: misplaced underscore", position, guest_type='ValueError')
            prev_digit = False
            j += 1
            continue
        digits.append(ch)
        prev_digit = True
        j += 1
    if not digits:
        raise TyphonError(ErrorKind.VALUE, "invalid literal: no digits", position, guest_type='ValueError')
    if not prev_digit:                          # закончилось подчёркиванием
        raise TyphonError(ErrorKind.VALUE, "invalid literal: trailing underscore", position, guest_type='ValueError')
    if base == 0 and not had_prefix and len(digits) > 1 and digits[0] == "0" \
            and any(d != "0" for d in digits):
        raise TyphonError(ErrorKind.VALUE, "leading zeros in decimal integer literals are not permitted", position, guest_type='ValueError')
    return sign * parse_int_digits(serotonin, "".join(digits), eff, position)


_НЕ_DECIMAL = "could not convert string to Decimal"


def _ascii_цифры(текст):
    """Цифры других письменностей (`١٢٣`, `१२३`) → ASCII, как их понимает Python в `int()` и
    `Decimal()`. Остальные символы не трогаются. Работа ∝ длине, её оплачивает вызывающий."""
    if текст.isascii():
        return текст
    return "".join(str(int(ch)) if (not ch.isascii() and ch.isdecimal()) else ch for ch in текст)


def parse_decimal_text(serotonin, text, position=None):
    """Разбор строки в Decimal вручную, БЕЗ питоновского `Decimal("...")` на разбор.

    Сами читаем по символам: пробелы по краям, необязательный знак, спецслова inf/infinity/nan/
    snan, иначе — цифры, необязательная точка с дробными цифрами, необязательный показатель e/E.
    Decimal нестрого относится к `_` (просто их убираем). Цифры других письменностей
    принимаются, как в Python. Готовое ЗНАЧЕНИЕ собираем из разобранных частей фабрикой
    `make_fin` (знак, цифры, показатель) — это упаковка компонентов, не разбор строки.

    Любой отказ — один текст, как у Python: `could not convert string to Decimal`. NaN с
    ненулевой диагностической нагрузкой (`NaN123`) — явный отказ `nan-payload`: нагрузку наш
    тип не хранит, а молча её потерять значило бы отдать другое значение.

    Представление как у Python: ведущие нули коэффициента убираем (одну цифру оставляем),
    хвостовые сохраняем (значимы), показатель = явный − число дробных цифр.
    """
    serotonin.stress(1)                              # пол: плата за сам шаг
    serotonin.stress_magnitude(len(text), _ЗАПИСЬ_БИТ)   # гейт по длине записи
    serotonin.stress(len(text))                      # стресс за просмотр всей строки
    s = _ascii_цифры(text.strip().replace("_", ""))  # Decimal обрезает пробелы и нестрого убирает '_'
    i, n = 0, len(s)
    if n == 0:
        raise TyphonError(ErrorKind.VALUE, _НЕ_DECIMAL, position, guest_type='ValueError')
    sign = 0
    if s[i] in "+-":
        sign = 1 if s[i] == "-" else 0
        i += 1
    rest = s[i:].lower()
    if rest in ("inf", "infinity"):
        return dv.make_inf(serotonin, sign)
    for слово, сигнальный in (("snan", True), ("nan", False)):
        if rest.startswith(слово):
            нагрузка = rest[len(слово):]
            if нагрузка and not (нагрузка.isascii() and нагрузка.isdigit()):
                raise TyphonError(ErrorKind.VALUE, _НЕ_DECIMAL, position, guest_type='ValueError')
            if нагрузка.strip("0"):
                from ..lang.parser import _ЭТО_НЕ_PYTHON
                raise TyphonError(
                    ErrorKind.PYTHON_MISMATCH,
                    "a NaN with diagnostic digits is blocked here: write Decimal('NaN'). "
                    + _ЭТО_НЕ_PYTHON, position, mismatch="nan-payload")
            return dv.make_nan(serotonin, sign, signaling=сигнальный)
    int_part = []
    while i < n and "0" <= s[i] <= "9":
        int_part.append(s[i]); i += 1
    frac_part = []
    if i < n and s[i] == ".":
        i += 1
        while i < n and "0" <= s[i] <= "9":
            frac_part.append(s[i]); i += 1
    if not int_part and not frac_part:
        raise TyphonError(ErrorKind.VALUE, _НЕ_DECIMAL, position, guest_type='ValueError')
    exp = 0
    if i < n and s[i] in "eE":
        i += 1
        esign = 1
        if i < n and s[i] in "+-":
            esign = -1 if s[i] == "-" else 1
            i += 1
        edigits = []
        while i < n and "0" <= s[i] <= "9":
            edigits.append(s[i]); i += 1
        if not edigits:
            raise TyphonError(ErrorKind.VALUE, _НЕ_DECIMAL, position, guest_type='ValueError')
        exp = esign * parse_int_digits(serotonin, "".join(edigits), 10, position)
    if i != n:
        raise TyphonError(ErrorKind.VALUE, _НЕ_DECIMAL, position, guest_type='ValueError')
    coeff = int_part + frac_part
    exp = exp - len(frac_part)
    serotonin.stress(1)                               # пол: плата за сам шаг
    serotonin.stress_magnitude(len(coeff), _ЗАПИСЬ_БИТ)
    serotonin.stress(len(coeff))                      # стресс за сборку цифр коэффициента
    digits = tuple(ord(c) - 48 for c in coeff)
    return dv.make_fin(serotonin, sign, digits, exp)
