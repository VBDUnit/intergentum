# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейты регистрации тулов (арх 044 §2; приложение к ТЗ 1.10 §1): имя и алиасы, тело, аргументы, описания,
таймаут, мета. Коллизии строк проверяет менеджер — они зависят от реестра."""
import inspect
import types

from kernel.language import check_language_bank
from kernel.lib.callables import free_variables, is_nested
from kernel.lib.names import check_identifier, check_not_kernel_name
from kernel.tools.errors import ToolRegistrationError
from kernel.tools.model import (ARGUMENT_KINDS, MAX_TIMEOUT, MAX_TOOL_NAME_LENGTH, RESERVED_ARGUMENT_NAMES, TEXT, RoomAgentRootCreateParameters,
                                RoomToolRootCreateParameters, ToolArgument)



def check_name(name, what='имя тула'):
    """snake_case латиницей, не с цифры (общий гейт идентификаторов), не выдаёт себя за ядро (гейт «не ядро» —
    префикс `kernel_` в любом написании и само слово, ТЗ 1.13 §1 п.13); вернуть casefold."""
    key = check_identifier(name, ToolRegistrationError, what)
    check_not_kernel_name(key, ToolRegistrationError, what)
    return key


def check_tool_name(name, what='имя тула'):
    """Имя тула или алиас: общий гейт имён (`check_name`) и потолок длины `MAX_TOOL_NAME_LENGTH` (арх 044 §2, v26.55);
    на имена аргументов потолок не распространяется."""
    key = check_name(name, what)
    if len(key) > MAX_TOOL_NAME_LENGTH:
        raise ToolRegistrationError(f'{what} «{name}»: длина {len(key)} больше {MAX_TOOL_NAME_LENGTH} — потолок протоколов '
                                    f'провайдеров инференса (адаптеры имена не переименовывают)')
    return key


def check_aliases(name, aliases):
    keys = tuple(check_tool_name(alias, f'алиас тула «{name}»') for alias in aliases)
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


def check_pause_aware(name, value):
    """Флаг «сам соблюдает паузу» (арх 044 §7г) — строго `bool`: линтер перечня сверяет литерал `True`, а «истинное
    значение» вроде `1` или `'yes'` прошло бы мимо смысла."""
    if type(value) is not bool:
        raise ToolRegistrationError(f'тул «{name}»: pause_aware — True или False, получено {value!r}')
    return value


def check_description(name, description, what='описание тула'):
    """Словарь «язык → непустой текст» с обязательными `ru` и `en` (общий гейт словарей языков); вернуть
    неизменяемое отображение."""
    check_language_bank(name, description, ToolRegistrationError, what,
                        lambda text: isinstance(text, str) and bool(text.strip()), 'непустая строка текста')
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
        check_default(name, argument)
        out.append(ToolArgument(key, argument.kind, description, bool(argument.optional), bool(argument.secret),
                                argument.default))
    return tuple(out)


def check_default(name, argument):
    """Умолчание — только у необязательного текстового несекретного аргумента и только строкой: обязательный
    передаётся всегда, у вложений нет текстового значения, секрет не лежит в сведениях о туле, которые видят все."""
    if argument.default is None:
        return
    where = f'тул «{name}»: умолчание аргумента «{argument.name}»'
    if not argument.optional:
        raise ToolRegistrationError(f'{where} — только у необязательного аргумента')
    if argument.kind != TEXT:
        raise ToolRegistrationError(f'{where} — только у текстового аргумента (у вложений текстового значения нет)')
    if argument.secret:
        raise ToolRegistrationError(f'{where} — не у секретного: сведения о туле видят все')
    if not isinstance(argument.default, str):
        raise ToolRegistrationError(f'{where} — строка, получено {type(argument.default).__name__}')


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


def check_configure(name, function):
    """Функция настройки корневой-агента (приложение §4а): обычная `def` уровня модуля — не корутина, не метод, без
    замыканий (`__closure__` пуст, как у тел актов) и не вложенная; состояние модуля — через переменные модуля."""
    if not isinstance(function, types.FunctionType):
        raise ToolRegistrationError(f'комнатный тул «{name}»: функция настройки корневой — функция, получено '
                                    f'{type(function).__name__}')
    if inspect.iscoroutinefunction(function):
        raise ToolRegistrationError(f'комнатный тул «{name}»: функция настройки корневой исполняется под замком ядра '
                                    f'синхронно — async def не принимается')
    if free_variables(function) or is_nested(function):
        raise ToolRegistrationError(f'комнатный тул «{name}»: функция настройки корневой «{function.__qualname__}» — '
                                    f'функция уровня модуля без замыканий (состояние модуля — переменные модуля)')
    return function


def check_room_root(name, root, arguments, expected):
    """Декларация корня комнатного тула (приложение §4а): класс `expected` (вид корня задан регистрацией — подмена
    вида при изменении невозможна); объявленный аргумент изоляции существует и текстовый; функция настройки — по
    `check_configure`. Вернуть нормализованную декларацию."""
    if type(root) is not expected:
        raise ToolRegistrationError(f'комнатный тул «{name}»: декларация корня — {expected.__name__}, получено '
                                    f'{type(root).__name__}')
    isolation = root.isolation_argument
    if isolation is not None:
        by_name = {argument.name: argument for argument in arguments}
        if not isinstance(isolation, str) or isolation.casefold() not in by_name:
            raise ToolRegistrationError(f'комнатный тул «{name}»: аргумент изоляции «{isolation}» не объявлен среди '
                                        f'аргументов')
        if by_name[isolation.casefold()].kind != TEXT:
            raise ToolRegistrationError(f'комнатный тул «{name}»: аргумент изоляции «{isolation}» должен быть текстовым')
        isolation = by_name[isolation.casefold()].name
    flags = tuple(getattr(root, flag) for flag in ('allow_local', 'allow_process', 'allow_container'))
    if not all(isinstance(flag, bool) for flag in flags):
        raise ToolRegistrationError(f'комнатный тул «{name}»: флаги режимов изоляции allow_* — булевы')
    if not any(flags):
        raise ToolRegistrationError(f'комнатный тул «{name}»: ни один режим изоляции не разрешён (allow_local, '
                                    f'allow_process, allow_container — все ложь) — запускать такую комнату негде')
    if expected is RoomToolRootCreateParameters:
        return RoomToolRootCreateParameters(isolation, *flags)
    return RoomAgentRootCreateParameters(check_configure(name, root.configure), isolation, *flags)


def check_categories(name, categories):
    out = tuple(categories)
    if not out or any(not isinstance(item, str) or not item for item in out):
        raise ToolRegistrationError(f'тул «{name}»: категории — хотя бы одна непустая строка (концепт 044)')
    return out
