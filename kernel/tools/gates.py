# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейты регистрации тулов (арх 044 §2; приложение к ТЗ 1.10 §1): имя и алиасы, тело, аргументы, описания,
таймаут, мета. Коллизии строк проверяет менеджер — они зависят от реестра."""
import inspect
import types

from kernel.language import REQUIRED_LANGUAGES
from kernel.tools.errors import ToolRegistrationError
from kernel.tools.model import ARGUMENT_KINDS, MAX_TIMEOUT, RESERVED_ARGUMENT_NAMES, ToolArgument

_NAME_CHARS = frozenset('abcdefghijklmnopqrstuvwxyz0123456789_')
KERNEL_PREFIX = 'kernel_'


def check_name(name, what='имя тула'):
    """snake_case латиницей, не с цифры, без префикса `kernel_` (регистронезависимо); вернуть casefold."""
    if not isinstance(name, str) or not name:
        raise ToolRegistrationError(f'{what} — непустая строка, получено {name!r}')
    key = name.casefold()
    if key[0].isdigit() or any(char not in _NAME_CHARS for char in key):
        raise ToolRegistrationError(f'{what} «{name}» не по канону: латиница, цифры и «_», не с цифры')
    if key.startswith(KERNEL_PREFIX):
        raise ToolRegistrationError(f'{what} «{name}»: префикс «kernel_» — привилегия функций ядра')
    return key


def check_aliases(name, aliases):
    keys = tuple(check_name(alias, f'алиас тула «{name}»') for alias in aliases)
    if len(set(keys)) != len(keys):
        raise ToolRegistrationError(f'тул «{name}»: алиасы повторяются')
    if name in keys:
        raise ToolRegistrationError(f'тул «{name}»: алиас совпадает с именем')
    return keys


def check_body(name, body):
    if not isinstance(body, (types.FunctionType, types.MethodType)) or not inspect.iscoroutinefunction(body):
        raise ToolRegistrationError(f'тул «{name}»: тело — только async def (канон v26.20), получено '
                                    f'{getattr(body, "__name__", type(body).__name__)}')
    return body


def check_description(name, description, what='описание тула'):
    """Словарь «язык → непустой текст» с обязательными `ru` и `en`; вернуть неизменяемое отображение."""
    if not isinstance(description, dict):
        raise ToolRegistrationError(f'{what} «{name}» — словарь языков {{"ru": …, "en": …}}, получено '
                                    f'{type(description).__name__}')
    for language, text in description.items():
        if not isinstance(language, str) or not language or not isinstance(text, str) or not text.strip():
            raise ToolRegistrationError(f'{what} «{name}»: язык «{language}» — непустая строка текста')
    missing = [language for language in REQUIRED_LANGUAGES if language not in description]
    if missing:
        raise ToolRegistrationError(f'{what} «{name}»: нет обязательных языков {missing} (канон 044: ru и en)')
    return types.MappingProxyType(dict(description))


def check_arguments(name, arguments):
    out = []
    seen = set()
    for argument in arguments:
        if not isinstance(argument, ToolArgument):
            raise ToolRegistrationError(f'тул «{name}»: аргумент — ToolArgument, получено {type(argument).__name__}')
        key = check_name(argument.name, f'имя аргумента тула «{name}»')
        if key in RESERVED_ARGUMENT_NAMES:
            raise ToolRegistrationError(f'тул «{name}»: имя аргумента «{argument.name}» зарезервировано (арх 044 §2.1)')
        if key in seen:
            raise ToolRegistrationError(f'тул «{name}»: аргумент «{argument.name}» повторяется')
        seen.add(key)
        if argument.kind not in ARGUMENT_KINDS:
            raise ToolRegistrationError(f'тул «{name}»: вид аргумента «{argument.name}» — одно из {ARGUMENT_KINDS}, '
                                        f'получено {argument.kind!r}')
        description = check_description(name, argument.description, f'описание аргумента «{argument.name}» тула')
        out.append(ToolArgument(key, argument.kind, description, bool(argument.optional), bool(argument.secret)))
    return tuple(out)


def check_timeout(name, value, what='таймаут'):
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ToolRegistrationError(f'тул «{name}»: {what} — целое число секунд ≥ 0 (0 — вечный), получено {value!r}')
    return min(value, MAX_TIMEOUT)


def check_timeout_text(name, value):
    if value is None:
        return None
    return check_description(name, value, 'текст замечания о таймауте тула')


def check_meta(name, meta):
    """Мета регистрации — кортеж пар или словарь; ключи — непустые строки."""
    pairs = tuple(meta.items()) if isinstance(meta, dict) else tuple(meta)
    out = []
    for pair in pairs:
        if not isinstance(pair, tuple) or len(pair) != 2 or not isinstance(pair[0], str) or not pair[0]:
            raise ToolRegistrationError(f'тул «{name}»: мета — пары (ключ, значение) с непустым строковым ключом, '
                                        f'получено {pair!r}')
        out.append((pair[0], pair[1]))
    return tuple(out)


def check_group(name, group):
    if group is None:
        return None
    if not isinstance(group, str) or not group.strip():
        raise ToolRegistrationError(f'тул «{name}»: группа — непустая строка или None')
    return group


def check_categories(name, categories):
    out = tuple(categories)
    if not out or any(not isinstance(item, str) or not item for item in out):
        raise ToolRegistrationError(f'тул «{name}»: категории — хотя бы одна непустая строка (концепт 044)')
    return out
