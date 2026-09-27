# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейты регистрации утверждений (арх 042 §3; навык `assertions` §8; навык `kernel` §9; записка §7).

Гейт — единственное место, где канон принуждается физически: имя по конвенции каталога (неймспейс через точку,
только позитивная форма), обе прозы, тело нужного протокола, схема на сигнатуре тела, и защита от дурака «в теле
утверждения нет регулярных выражений и исполнения кода» (деревья пишут роли и скиллы, в них текст от людей и
агентов — утверждение на `re` стало бы ReDoS-дырой в правах). Модули — доверенный код; модуль, который приносит
безопасную реализацию таких механизмов (TyphonLight), снимает защиту для своего утверждения флагом регистрации
`disable_code_protection_because_author_guarantees_safety` — ядро имён модулей не знает (вердикт к отчёту 1.9).

Поиск кода — статический обход кодовых объектов (тело, вложенные функции, замыкания, функции модуля, на которые
тело ссылается по имени): ссылки на модуль `re`/`_sre` и его функции, на `eval`/`exec`/`compile`/`__import__`,
`importlib`. Предел честности: «любой Тьюринг-полный механизм» статически не распознаётся — это вопрос
архитектору, а не повод гадать.
"""
import builtins
import inspect
import types

from kernel.rules.errors import AssertionRegistrationError
from kernel.rules.schema import NODES

#: Имена, одно появление которых в коде тела — отказ.
_FORBIDDEN_NAMES = frozenset(('eval', 'exec', 'compile', '__import__', 'importlib', 'import_module', 're', '_sre',
                              'sre_compile', 'sre_parse', '_compile', 'regex'))
#: Модули регулярных выражений и загрузки кода.
_FORBIDDEN_MODULES = frozenset(('re', '_sre', 'sre_compile', 'sre_parse', 're._compiler', 're._parser', 'importlib',
                                'regex'))
_FORBIDDEN_BUILTINS = (builtins.eval, builtins.exec, builtins.compile, builtins.__import__)
#: Предел обхода функций при поиске (защита от обхода всего интерпретатора по ссылкам).
_SCAN_LIMIT = 4000


def _module_of(value):
    return getattr(value, '__module__', None) or ''


def _is_forbidden_object(value):
    if isinstance(value, types.ModuleType):
        return value.__name__ in _FORBIDDEN_MODULES or value.__name__.split('.')[0] in ('re', 'importlib')
    if any(value is forbidden for forbidden in _FORBIDDEN_BUILTINS):
        return True
    module = _module_of(value)
    if module in _FORBIDDEN_MODULES or module.split('.')[0] in ('re', 'importlib'):
        return True
    return type(value).__module__ in ('re', '_sre') or type(value).__name__ in ('Pattern', 'SRE_Pattern')


def find_code_mechanisms(*functions):
    """Кортеж находок «где и что»: пусто — регулярок и исполнения кода не видно."""
    findings = []
    seen = set()
    stack = [(function, getattr(function, '__qualname__', repr(function))) for function in functions
             if function is not None]
    while stack and len(seen) < _SCAN_LIMIT:
        function, where = stack.pop()
        if id(function) in seen:
            continue
        seen.add(id(function))
        if isinstance(function, (types.MethodType, staticmethod, classmethod)):
            function = function.__func__
        code = getattr(function, '__code__', None)
        if code is None:
            if _is_forbidden_object(function):
                findings.append(f'{where}: {function!r}')
            continue
        namespace = getattr(function, '__globals__', {})
        codes = [code]
        while codes:
            current = codes.pop()
            for name in current.co_names:
                if name in _FORBIDDEN_NAMES:
                    findings.append(f'{where}: имя «{name}»')
                    continue
                if name not in namespace:
                    continue
                value = namespace[name]
                if _is_forbidden_object(value):
                    findings.append(f'{where}: «{name}» → {_module_of(value) or getattr(value, "__name__", value)}')
                elif isinstance(value, types.FunctionType):
                    stack.append((value, value.__qualname__))
            for const in current.co_consts:
                if isinstance(const, types.CodeType):
                    codes.append(const)
        for cell in getattr(function, '__closure__', None) or ():
            try:
                value = cell.cell_contents
            except ValueError:                       # пустая ячейка — нечего смотреть
                continue
            if _is_forbidden_object(value):
                findings.append(f'{where}: замыкание → {_module_of(value) or value!r}')
            elif isinstance(value, (types.FunctionType, types.MethodType)):
                stack.append((value, getattr(value, '__qualname__', repr(value))))
    return tuple(dict.fromkeys(findings))


def check_name(name):
    """Имя по конвенции каталога 042_builtin §0 → casefold; иначе отказ."""
    if not isinstance(name, str):
        raise AssertionRegistrationError(f'имя утверждения — строка, получено {type(name).__name__}')
    key = name.casefold()
    segments = key.split('.')
    if len(segments) < 2:
        raise AssertionRegistrationError(f'имя утверждения {name!r} — «неймспейс.имя» (не меньше двух сегментов)')
    for segment in segments:
        if (not segment or not segment.isascii() or not (segment[0].isalpha() or segment[0] == '_') or
                not all(char.isalnum() or char == '_' for char in segment)):
            raise AssertionRegistrationError(f'имя утверждения {name!r}: сегмент {segment!r} — латиница, цифры и «_», '
                                             f'не с цифры')
    last = segments[-1]
    if last.startswith('not_') or '_not_' in last or last.endswith('_not'):
        raise AssertionRegistrationError(f'имя утверждения {name!r} не в позитивной форме: отрицание даёт bool.not '
                                         f'в дереве (каталог 042_builtin §0), а не отдельное имя')
    return key


def check_prose(name, prose, required):
    """Проза — словарь «код языка → вызываемое params → фраза»; обязательные языки — `required` (ru, en)."""
    if not isinstance(prose, dict) or not prose:
        raise AssertionRegistrationError(
            f'утверждение «{name}»: prose обязательна (концепт 042 «Обязательный метод прозы») — словарь '
            f'{{"ru": фраза_ru, "en": фраза_en, …}}, где фраза — вызываемое params → текст; получено {type(prose).__name__}')
    for language, function in prose.items():
        if not isinstance(language, str) or not language:
            raise AssertionRegistrationError(f'утверждение «{name}»: ключ prose — код языка строкой, получено {language!r}')
        if not callable(function):
            raise AssertionRegistrationError(f'утверждение «{name}»: prose["{language}"] — вызываемое params → фраза')
    missing = [language for language in required if language not in prose]
    if missing:
        raise AssertionRegistrationError(f'утверждение «{name}»: в prose нет обязательных языков {missing} '
                                         f'(обязательны как минимум {", ".join(required)})')


def check_body(name, body, schema):
    """Тело — функция; генератор → составное; схема ложится на сигнатуру. Вернуть «составное ли»."""
    if not isinstance(body, types.FunctionType):
        raise AssertionRegistrationError(f'утверждение «{name}»: тело — функция (def), получено {type(body).__name__}')
    if inspect.iscoroutinefunction(body) or inspect.isasyncgenfunction(body):
        raise AssertionRegistrationError(f'утверждение «{name}»: тело — не async def; асинхронный вид — can_run_sync '
                                         f'+ body_async')
    composite = inspect.isgeneratorfunction(body)
    if not composite and any(parameter.kind == NODES or parameter.kind == 'assertion' for parameter in schema):
        raise AssertionRegistrationError(f'утверждение «{name}»: вложенные узлы в схеме, а тело — не генератор: '
                                         f'вложенное проверяет движок по просьбе `result = yield inner(value)`')
    check_signature(name, body, schema, 'тело')
    return composite


def check_signature(name, function, schema, label):
    try:
        signature = inspect.signature(function)
    except (TypeError, ValueError):
        raise AssertionRegistrationError(f'утверждение «{name}»: у {label} нет читаемой сигнатуры') from None
    arguments = {parameter.name: None for parameter in schema}
    if 'ctx' in signature.parameters:
        arguments['ctx'] = None
    try:
        signature.bind(None, **arguments)
    except TypeError as error:
        raise AssertionRegistrationError(f'утверждение «{name}»: схема не ложится на сигнатуру {label} '
                                         f'(argument, {", ".join(arguments)}): {error}') from None


def check_async_hooks(name, schema, can_run_sync, body_async):
    if can_run_sync is None and body_async is None:
        return False
    if can_run_sync is None or body_async is None:
        raise AssertionRegistrationError(f'утверждение «{name}»: асинхронный вид — оба крючка вместе '
                                         f'(can_run_sync и body_async; арх 042 §cb)')
    if not isinstance(can_run_sync, types.FunctionType) or inspect.iscoroutinefunction(can_run_sync):
        raise AssertionRegistrationError(f'утверждение «{name}»: can_run_sync — обычная функция (def)')
    if not inspect.iscoroutinefunction(body_async):
        raise AssertionRegistrationError(f'утверждение «{name}»: body_async — async def')
    check_signature(name, can_run_sync, schema, 'can_run_sync')
    check_signature(name, body_async, schema, 'body_async')
    return True


#: Флаг регистрации, снимающий защиту кода для одного утверждения: имя объясняет и что снимаем, и почему.
DISABLE_CODE_PROTECTION = 'disable_code_protection_because_author_guarantees_safety'


def check_code(name, registrar, functions):
    findings = find_code_mechanisms(*functions)
    if findings:
        raise AssertionRegistrationError(
            f'утверждение «{name}» от «{registrar}»: в коде тела найдены регулярные выражения или исполнение кода '
            f'({"; ".join(findings[:5])}) — ReDoS-дыра в правах. Безопасную реализацию таких механизмов приносит '
            f'отдельный модуль (TyphonLight); если автор гарантирует безопасность, регистрация — с флагом '
            f'{DISABLE_CODE_PROTECTION}=True (снятие защиты фиксируется оповещением ядра)')
