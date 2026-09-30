# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Язык системы (приложение к ТЗ 1.10 §7): настройка `kernel_language` — `ru` | `en` | `auto`.

`auto` — язык операционной системы, полученный атомарным актом `sys.locale` (внешний мир — только актами):
код языка из текста локали есть среди поддерживаемых — он, иначе английский. Фактически выбранный язык ядро
кладёт в глобальную переменную `kernel_language` при старте менеджера глобальных; все функции с необязательным
параметром языка берут его отсюда через `Kernel.language`.
"""

SUPPORTED_LANGUAGES = ('ru', 'en')
#: Языки, обязательные у всякого двуязычного текста системы (описания тулов и аргументов, прозы утверждений).
REQUIRED_LANGUAGES = SUPPORTED_LANGUAGES
DEFAULT_LANGUAGE = 'en'
AUTO = 'auto'
LANGUAGE_SETTINGS = SUPPORTED_LANGUAGES + (AUTO,)
GLOBAL_VARIABLE = 'kernel_language'

#: Имена языков, которыми ОС называет локаль словами (Windows: «Russian_Russia.1251»).
_BY_NAME = {'russian': 'ru', 'english': 'en'}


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


def resolve_language(setting, locale_text):
    """Язык системы по настройке и тексту локали ОС."""
    if setting != AUTO:
        if setting not in SUPPORTED_LANGUAGES:
            raise ValueError(f'kernel_language — одно из {LANGUAGE_SETTINGS}, получено {setting!r}')
        return setting
    code = language_code(locale_text)
    return code if code in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE
