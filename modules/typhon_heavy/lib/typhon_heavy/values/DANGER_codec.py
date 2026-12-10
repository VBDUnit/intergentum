# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""Кодеки строка↔байты: закрытый белый список кодировок и политик ошибок, с предоплатой стресса.

Только перечисленные кодировки и только три политики ошибок. Сами преобразования берём из штатной
таблицы кодеков Python — это чистый расчёт, ограниченный длиной данных, без файлов, сети и исполнения
кода, поэтому безопасно; стресс — по длине.

Метка порядка байтов (BOM) задаётся именем кодировки, своя логика не нужна: utf-16/utf-32 (с BOM,
порядок определяется/пишется автоматически) против -le/-be (без BOM, фиксированный порядок); у utf-8
это utf-8 (без) против utf-8-sig (с). «Unicode» отдельной кодировкой не является — его кодировки и
есть utf-8/16/32.

Предоплата кодирования (строка → байты): точную длину результата заранее не знаем, поэтому списываем
ПО ВЕРХНЕЙ ОЦЕНКЕ до кодирования (перебрать не страшно, недобрать нельзя). На один символ строки:
utf-8/utf-16/utf-32 — 4 байта (utf-16 — из-за суррогатных пар: символ выше U+FFFF даёт 4 байта; у
utf-8 максимум тоже 4; utf-32 ровно 4), однобайтовые (ascii/latin-1/cp1251) — 1 байт, плюс запас на BOM.
"""

from ..errors import TyphonError, ErrorKind

# Множитель кодировки — наша константа (байт максимум на символ), 1..4. Гейт формальный,
# ради единообразия лестницы: разрешение требует гейта на КАЖДЫЙ операнд.
_КОЭФФИЦИЕНТ_БИТ = 4


# Порог гейта по длине текста/байтов. Типично сотни символов, тяжело-честно документ в
# десятки МБ. Порог 25 бит (32 МБ) — на тяжёлом-честном.
_ТЕКСТ_БИТ = 25

# Codec and policy names normally occupy fewer than ten characters.
_NAME_BITS = 7

# имя кодировки → верхняя оценка байт на один символ строки (для предоплаты ДО кодирования)
_ENCODINGS = {
    "utf-8": 4, "utf-8-sig": 4,
    "ascii": 1, "latin-1": 1, "cp1251": 1,
    "utf-16": 4, "utf-16-le": 4, "utf-16-be": 4,
    "utf-32": 4, "utf-32-le": 4, "utf-32-be": 4,
}
_ERRORS = frozenset({"strict", "replace", "ignore"})
_BOM_ALLOWANCE = 4          # запас байт на метку порядка (utf-8-sig=3, utf-16=2, utf-32=4)


def _normalize(name):
    """Привести имя кодировки к виду белого списка: нижний регистр, '_' → '-'."""
    return name.lower().replace("_", "-")


def _check(serotonin, encoding, errors):
    """Проверить кодировку и политику ошибок по белому списку. Вернуть нормализованное имя кодировки."""
    serotonin.stress(1)                              # самозаряд слоя (≥1) ДО любой работы
    if not isinstance(encoding, str):
        raise TyphonError(ErrorKind.TYPE, "encoding name must be a string", guest_type='TypeError')
    serotonin.stress_magnitude(len(encoding), _NAME_BITS)
    serotonin.stress(len(encoding))
    enc = _normalize(encoding)
    if enc not in _ENCODINGS:
        serotonin.stress(len(encoding))  # rendering the rejected name
        raise TyphonError(ErrorKind.VALUE,
                          "unknown encoding: %r" % encoding, guest_type='ValueError')
    if not isinstance(errors, str):
        raise TyphonError(ErrorKind.TYPE, "errors must be a string", guest_type='TypeError')
    serotonin.stress_magnitude(len(errors), _NAME_BITS)
    serotonin.stress(len(errors))
    if errors not in _ERRORS:
        raise TyphonError(ErrorKind.VALUE,
                          "errors policy must be 'strict', 'replace' or 'ignore'", guest_type='ValueError')
    return enc


def encode(serotonin, text, encoding, errors="strict"):
    """Строка → байты. Предоплата по верхней оценке ДО кодирования."""
    enc = _check(serotonin, encoding, errors)
    # Верхняя оценка ДО кодирования, лестницей. Множитель кодировки — наша константа
    # (сколько байт максимум на символ), длинным числом стать не может.
    serotonin.stress(1)                                  # пол: плата за сам шаг
    serotonin.stress_magnitude(len(text), _ТЕКСТ_БИТ)    # гейт по длине входа
    serotonin.stress_magnitude(_ENCODINGS[enc], _КОЭФФИЦИЕНТ_БИТ)
    serotonin.stress(len(text))                          # «списать ширину»
    # безопасно: длина и множитель ограничены гейтами выше и оплачены по отдельности
    serotonin.stress(len(text) * _ENCODINGS[enc])        # байт на символ
    serotonin.stress(_BOM_ALLOWANCE)                     # запас на метку порядка байт
    try:
        return text.encode(enc, errors)
    except UnicodeError as e:
        raise TyphonError(ErrorKind.VALUE, "encoding failed", debug="не удалось закодировать строку: %s" % e, guest_type='ValueError')


def decode(serotonin, data, encoding, errors="strict"):
    """Байты → строка. Стресс по длине входа (символов в результате не больше, чем входных байт)."""
    enc = _check(serotonin, encoding, errors)
    serotonin.stress(1)                                  # пол: плата за сам шаг
    serotonin.stress_magnitude(len(data), _ТЕКСТ_БИТ)    # гейт по длине входа
    serotonin.stress(len(data))                          # величина
    try:
        return data.decode(enc, errors)
    except UnicodeError as e:
        raise TyphonError(ErrorKind.VALUE, "decoding failed", debug="не удалось раскодировать байты: %s" % e, guest_type='ValueError')
