# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Прогон строки: правила доступа к файлам, хост библиотеки, исход (арх §0.6, §7; решение архитектора 20.10 по
доступу к файлам).

Встроенные правила открывают каталог вложений и собственную папку данного запуска. Относительные декларации
`paths` разрешаются от рабочей папки, зафиксированной при создании инструментальной активности. Стартовое место
определяется свёрнутыми правилами данного запуска.
Папку системных шрифтов ОС «только чтение» модуль ставит сам (решение владельца 03.11, `fonts`): команды,
рисующие текст, видят шрифты ОС; фильтр двери шрифтов — в доступе к файлам (`access.FsAccess`). Объявил агент ровно
этот путь сам — правило модуля не ставится, фильтр двери действует всё равно.

**Хост — один на модуль** (решение архитектора 20.10: допустимые пути — часть задачи; библиотека 0.2.0). Хост
создаётся в `init` без правил и держит пул процессов (`[pool].size`; процессы поднимаются по первому вызову, а не в
`init`); перечень и стартовое место приходят с каждым прогоном (`run(..., rules=, base=)`), и прогон, не принёсший
правил, библиотека отвергает — молча открытым доступ не становится. Пределы разбора — настройки модуля, одни у хоста,
процесса оболочки и утверждений (`limits()`). Сбои снятия и завершения, накопленные хостом, уходят оператору
оповещениями."""
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.notifications import SEVERITY_WARNING
from kernel.tools import NotInToolBodyError
from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC
from modules.safe_shell import catalog, state
from modules.safe_shell.lib.path_access import BASE_KEY
from modules.safe_shell.lib.path_access.tree import DeclarationError, declarations, effective_rules, outside_projection, path_key, spell_absolute
from modules.safe_shell.schema import SYSTEM_FONTS
from modules.safe_shell.lib.safeshell.guarded import GuardSetupError, build_rules, normalize
from modules.safe_shell.lib.safeshell.host import Host
from modules.safe_shell.lib.safeshell.lexer import Limits

#: Режим папки системных шрифтов ОС — только чтение (решение владельца 03.11).
FONTS_MODE = 'ro'
CLOSED = ('deny', 'hide_and_deny')
WORKING_DIR_VARIABLE = 'working_dir'
#: Потолок ожидания снятия процесса, секунды: дверь хоста после сигнала ждёт конец двух насосов и уборку — до трёх
#: сроков `host.KILL_REAP_WAIT` по 5 с; меньший потолок оборвал бы уборку на середине и оставил талоны сиротами.
KILL_WAIT = 20.0


class PathsError(ValueError):
    """Исполнитель отклонил набор правил."""


def working_dir():
    found, value = state.CTX.kernel_global_try_get_atomic(WORKING_DIR_VARIABLE)
    if not found or not isinstance(value, str) or not value:
        return None
    return value if state.CTX.kernel_is_absolute_path_atomic(value) else None   # `C:/…` и `//сервер/…` — тоже


def bind_working_dir(payload):
    activity = state.CTX.kernel_find_activity_atomic(payload.activity_id)
    if activity is not None and activity.tool_owner == 'safe_shell' and activity.tool_name == 'run_shell_command':
        activity.meta.set(AREA_SEMILOCAL, BASE_KEY, working_dir())


def _active_base():
    try:
        activity = state.CTX.kernel_get_current_activity_atomic()
    except NotInToolBodyError:
        return working_dir()
    return activity.meta.get(AREA_SEMILOCAL, BASE_KEY)


def path_style():
    """Стиль путей прогона — стиль хоста модуля (`Host.style`: Windows по ОС машины, акт `sys.platform`). Одна правда
    с хостом: правила, место прогона и папку шрифтов модуль приводит к виду тем же стилем, каким хост потом сверяет
    пути команд. По умолчанию библиотеки (POSIX) путь Windows `C:\\Users\\…` становился `/C:\\Users\\…`, и
    хост отвергал набор правил (трасса hymn 12.11: `run_shell_command` на Windows не работал ни с одним путём)."""
    return state.HOST.style


class FontWriteError(ValueError):
    """A declaration asks to write into the protected system font tree."""


def font_rule(declared, style):
    """Правило папки шрифтов ОС «только чтение» (`[]` — папка этой ОС неизвестна или агент объявил тот же путь сам)."""
    gate = state.FONTS
    if gate is None:
        return []
    for item in declared.values():
        if gate.covers(item.path) and item.mode != 'ro':
            entry = item.source
            raise FontWriteError(f'paths, line {entry.line}, column {entry.column}: '
                                 'System fonts are read-only. Change this paths entry to r.')
    if not state.SETTINGS.paths.auto_system_fonts:
        return []
    root = normalize(gate.root, '/', style)
    if root is None or path_key(root, style.windows) in declared:
        return []
    return [(root, FONTS_MODE)]


async def automatic_paths(calls):
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic('files'):
        return None
    if not any(fn.name == 'allowed_working_directory' and fn.function_class == FUNCTION_ASYNC
               for fn in ctx.kernel_get_module_public_functions_atomic('files')):
        return None
    base = _active_base()
    if base and state.FONTS is not None and state.FONTS.covers(base):
        return await ctx.kernel_call_module_function_async('files', 'allowed_working_directory', base, calls,
                                                            read_only=True)
    return await ctx.kernel_call_module_function_async('files', 'allowed_working_directory', base, calls)


def feed_directories():
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic('files'):
        return ()
    if not any(fn.name == 'feed_directories' and fn.function_class == FUNCTION_ATOMIC
               for fn in ctx.kernel_get_module_public_functions_atomic('files')):
        return ()
    return ctx.kernel_call_module_function_atomic('files', 'feed_directories')


def _normalize_declaration(entry, base_dir, style):
    ctx = state.CTX
    unc = (lambda path: normalize(path, '/', style)) if style.windows else None
    path = spell_absolute(entry, base_dir, ctx.kernel_is_absolute_path_atomic, ctx.kernel_sanitize_path_atomic,
                          normalize_unc=unc)
    normalized = normalize(path, '/', style)
    if normalized is None or normalized != path:
        raise DeclarationError(entry, 'invalid')
    return normalized


def rules_for(paths_text, directories=None, *, corrections=None):
    """Перечень правил и стартовое место прогона."""
    base_dir = _active_base()
    style = path_style()
    declared = declarations(paths_text, lambda entry: _normalize_declaration(entry, base_dir, style),
                            fold=style.windows, corrections=corrections)
    if directories is None:
        directories = feed_directories()
    mounts = []
    if len(directories) > 1:
        root = directories[0]
        mounts = [(root, 'ro')]
        declared = outside_projection(declared, root, fold=style.windows)
    rules = effective_rules(declared, mounts + font_rule(declared, style), fold=style.windows)
    if not rules:
        rules = [("/", "hide_and_deny")]
    try:
        built = build_rules(rules, style=style)
    except GuardSetupError as error:
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'safe_shell.path_rules_rejected', {'reason': str(error)})
        raise PathsError() from None
    place = normalize(base_dir, '/', style) if base_dir else None
    if place is None or built.набор.resolve(place) in CLOSED:
        place = directories[1] if mounts else '/'
    return rules, place


def report_faults(host):
    for fault in host.drain_teardown_faults():
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'safe_shell.teardown_failed',
                                       {'command': fault.get('command'), 'error': fault.get('error')})
    for fault in host.drain_faults():
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'safe_shell.teardown_failed',
                                       {'kind': fault.get('kind'), 'error': fault.get('error')})


def limits():
    """Пределы разбора из настроек модуля — тем же объектом их получают хост и утверждения."""
    settings = state.SETTINGS.limits
    return Limits(max_input=settings.input_bytes, max_word=settings.word_bytes, max_depth=settings.nesting,
                  max_pipeline_links=settings.pipeline_links, max_commands=settings.commands_per_line)


def link_exceptions():
    """Папки-исключения из запрета ссылок (`[links]`, решение владельца 12.11) → список библиотеки либо `None` (режим не
    `deny_except`: библиотека отвергает список при другом режиме). `system_fonts` — папка, которую показывает дверь
    шрифтов этой ОС (папки этой ОС нет — запись выпадает); остальные — как написаны: абсолютность и нормализацию
    проверяет библиотека при создании хоста громким отказом."""
    settings = state.SETTINGS.links
    if settings.mode != 'deny_except':
        return None
    found = []
    for entry in settings.exceptions:
        if entry == SYSTEM_FONTS:
            if state.FONTS is not None:
                found.append(state.FONTS.root)
        else:
            found.append(entry)
    return found


def open_host():
    """Хост модуля без правил: правила приносит каждый прогон. Процессов ноль до первого вызова (пул ленивый)."""
    host = Host(list(state.COMMAND_PATHS), access=state.ACCESS, door=state.DOOR, pool_size=state.SETTINGS.pool.size,
                module_context=state.CTX, services=catalog.SERVICES, limits=limits(), links=state.SETTINGS.links.mode,
                link_exceptions=link_exceptions())
    host.kill_wait = KILL_WAIT
    return host


async def run_line(line, allowed, rules, place, feed_attachments_dir=None, *, output=None):
    """Исполнить строку на хосте модуля с правилами этого прогона → `RunOutcome` библиотеки; смерть процесса —
    `WorkerDied` вызывающему."""
    host = state.HOST
    try:
        variables = {'FEED_ATTACHMENTS_DIR': feed_attachments_dir} if feed_attachments_dir else None
        return await host.run(line, allowed, variables=variables, location=place, rules=rules, base=place,
                              allow_closed_base=feed_attachments_dir is None, output=output)
    finally:
        report_faults(host)
