# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Язык системы (приложение к ТЗ 1.10 §7): настройка `kernel_language` — `ru` | `en` | `auto`.

`auto` — язык операционной системы, полученный атомарным актом `sys.locale` (внешний мир — только актами):
код языка из текста локали есть среди поддерживаемых — он, иначе английский. Фактически выбранный язык ядро
кладёт в глобальную переменную `kernel_language` при старте менеджера глобальных; все функции с необязательным
параметром языка берут его отсюда через `Kernel.language`.

Здесь же — всё, что в ядре касается словарей языков (ревизия 1.1–1.10, этап 10): константы языков, выбор текста
с одной цепочкой отката (`pick_text`) и гейт словаря с обязательными языками (`check_language_bank`); банки
текстов тулов, описания тулов и прозы утверждений зовут их, своих цепочек и констант не держат.
"""
#: MECHANISM: Язык системы
import types

RUSSIAN = 'ru'
ENGLISH = 'en'
SUPPORTED_LANGUAGES = (RUSSIAN, ENGLISH)
#: Языки, обязательные у всякого двуязычного текста системы (описания тулов и аргументов, прозы утверждений).
REQUIRED_LANGUAGES = SUPPORTED_LANGUAGES
DEFAULT_LANGUAGE = ENGLISH
AUTO = 'auto'
LANGUAGE_SETTINGS = SUPPORTED_LANGUAGES + (AUTO,)
GLOBAL_VARIABLE = 'kernel_language'

#: Имена языков, которыми ОС называет локаль словами (Windows: «Russian_Russia.1251»).
_BY_NAME = {'russian': RUSSIAN, 'english': ENGLISH}


def language_code(locale_text):
    """Код языка из текста локали (`ru_RU.UTF-8`, `Russian_Russia.1251`, `en-US`) или `None`."""
    if not isinstance(locale_text, str) or not locale_text:
        return None
    head = locale_text.strip().casefold()
    for separator in ('_', '-', '.', '@'):
        head = head.split(separator, 1)[0]
    if head in _BY_NAME:
        return _BY_NAME[head]
    if len(head) == 2 and head.isalpha():
        return head
    return None


def pick_text(bank, language, system_language=None):
    """Значение словаря языков с одной цепочкой отката: язык → язык системы → английский → первое имеющееся;
    пустой словарь — `None`. Значение отдаётся как есть (у проз утверждений это вызываемое)."""
    for candidate in (language, system_language, DEFAULT_LANGUAGE):
        if candidate is not None:
            value = bank.get(candidate)
            if value is not None:
                return value
    return next(iter(bank.values()), None)


def check_language_bank(name, bank, error_class, what, value_check, value_hint='непустой текст'):
    """Гейт словаря «код языка → значение»: словарь не пуст, ключи — коды языков строками, каждое значение проходит
    `value_check`, обязательные языки (`REQUIRED_LANGUAGES`) на месте; нарушение — `error_class`."""
    if not isinstance(bank, (dict, types.MappingProxyType)) or not bank:
        raise error_class(f'{what} «{name}» — словарь языков {{"ru": …, "en": …}} ({value_hint} на каждом), получено '
                          f'{type(bank).__name__}{" (пустой)" if isinstance(bank, (dict, types.MappingProxyType)) else ""}')
    for language, value in bank.items():
        if not isinstance(language, str) or not language:
            raise error_class(f'{what} «{name}»: ключ словаря языков — код языка строкой, получено {language!r}')
        if not value_check(value):
            raise error_class(f'{what} «{name}»: значение для языка «{language}» — {value_hint}')
    missing = [language for language in REQUIRED_LANGUAGES if language not in bank]
    if missing:
        raise error_class(f'{what} «{name}»: нет обязательных языков {missing} (обязательны {", ".join(REQUIRED_LANGUAGES)})')


def resolve_language(setting, locale_text):
    """Язык системы по настройке и тексту локали ОС."""
    if setting != AUTO:
        if setting not in SUPPORTED_LANGUAGES:
            raise ValueError(f'kernel_language — одно из {LANGUAGE_SETTINGS}, получено {setting!r}')
        return setting
    code = language_code(locale_text)
    return code if code in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE
