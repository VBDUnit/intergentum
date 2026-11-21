# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Прогон строки: правила доступа к файлам, хост библиотеки, исход (арх §0.6, §7; решение архитектора 20.10 по
доступу к файлам).

Встроенные правила открывают каталог вложений и собственную папку данного запуска. Относительные пути
в аргументе paths разрешаются от рабочей папки. Стартовое место определяется правилами данного запуска.
Папку системных шрифтов ОС «только чтение» модуль ставит сам (решение владельца 03.11, `fonts`): команды,
рисующие текст, видят шрифты ОС; фильтр двери шрифтов — в доступе к файлам (`access.FsAccess`). Объявил агент ровно
этот путь сам — правило модуля не ставится, фильтр двери действует всё равно.

**Хост — один на модуль** (решение архитектора 20.10: допустимые пути — часть задачи; библиотека 0.2.0). Хост
создаётся в `init` без правил и держит пул процессов (`[pool].size`; процессы поднимаются по первому вызову, а не в
`init`); перечень и стартовое место приходят с каждым прогоном (`run(..., rules=, base=)`), и прогон, не принёсший
правил, библиотека отвергает — молча открытым доступ не становится. Пределы разбора — настройки модуля, одни у хоста,
процесса оболочки и утверждений (`limits()`). Сбои снятия и завершения, накопленные хостом, уходят оператору
оповещениями."""
from kernel.notifications import SEVERITY_WARNING
from modules.safe_shell import catalog, state
from modules.safe_shell.schema import SYSTEM_FONTS
from modules.safe_shell.lib.safeshell.guarded import GuardSetupError, build_rules, normalize
from modules.safe_shell.lib.safeshell.host import Host
from modules.safe_shell.lib.safeshell.lexer import Limits

#: Режим папки системных шрифтов ОС — только чтение (решение владельца 03.11).
FONTS_MODE = 'ro'
#: Режимы аргумента `paths` (как у TyphonHeavy) → режимы библиотеки.
MODES = {'r': 'ro', 'w': 'wo', 'rw': 'rw'}
CLOSED = ('deny', 'hide_and_deny')
DOT_SEGMENTS = frozenset(('.', '..'))
WORKING_DIR_VARIABLE = 'working_dir'
#: Потолок ожидания снятия процесса, секунды: дверь хоста после сигнала ждёт конец двух насосов и уборку — до трёх
#: сроков `host.KILL_REAP_WAIT` по 5 с; меньший потолок оборвал бы уборку на середине и оставил талоны сиротами.
KILL_WAIT = 20.0


class PathsError(ValueError):
    """Аргумент `paths` не разобран или перечень не собрался; `line` — строка агента, `reason` — причина; `builtin` —
    ленточная точка (`/mnt/…`), которую агент перечислил сам, а она открыта всегда, со своим доступом `builtin_mode`;
    `twice` — путь, перечисленный дважды."""

    def __init__(self, line=None, reason=None, builtin=None, builtin_mode=None, twice=None):
        super().__init__(line or reason or builtin or twice)
        self.line = line
        self.reason = reason
        self.builtin = builtin
        self.builtin_mode = builtin_mode
        self.twice = twice


def working_dir():
    found, value = state.CTX.kernel_global_try_get_atomic(WORKING_DIR_VARIABLE)
    if not found or not isinstance(value, str) or not value:
        return None
    return value if state.CTX.kernel_is_absolute_path_atomic(value) else None   # `C:/…` и `//сервер/…` — тоже


def path_style():
    """Стиль путей прогона — стиль хоста модуля (`Host.style`: Windows по ОС машины, акт `sys.platform`). Одна правда
    с хостом: правила, место прогона и папку шрифтов модуль приводит к виду тем же стилем, каким хост потом сверяет
    пути команд. По умолчанию библиотеки (POSIX) путь Windows `C:\\Users\\…` становился `/C:\\Users\\…`, и
    хост отвергал набор правил (трасса hymn 12.11: `run_shell_command` на Windows не работал ни с одним путём)."""
    return state.HOST.style


def font_rule(declared):
    """Правило папки шрифтов ОС «только чтение» (`[]` — папка этой ОС неизвестна или агент объявил тот же путь сам)."""
    gate = state.FONTS
    if gate is None:
        return []
    root = normalize(gate.root, '/', path_style())
    if root is None or any(path == root for path, _mode in declared):
        return []
    return [(root, FONTS_MODE)]


def check_declared(declared, builtin):
    """Объявленные пути против ленточных точек и друг друга: точку агент не объявляет (она открыта всегда, имя
    общесистемное и не переопределяется), путь — один раз. Отказ своим текстом, до сборки набора: иначе агенту ушёл
    бы текст библиотеки о «двух правилах на один путь» (трасса sandal 09.11, `paths: проекция w`)."""
    seen = set()
    for path, _mode in declared:
        if path in builtin:
            raise PathsError(builtin=path, builtin_mode=builtin[path])
        if path in seen:
            raise PathsError(twice=path)
        seen.add(path)


def feed_directories():
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic('files'):
        return ()
    return ctx.kernel_call_module_function_atomic('files', 'feed_directories')


def rules_for(paths_text, directories=None):
    """Перечень правил и стартовое место прогона по аргументу `paths` → `(правила, место)`; иначе `PathsError`."""
    base_dir = working_dir()
    declared = []
    for raw in (paths_text or '').splitlines():
        line = raw.strip()
        if not line:
            continue
        path, _, mode = line.rpartition(' ')
        path = path.strip()
        if not path or mode not in MODES or DOT_SEGMENTS & set(path.replace('\\', '/').split('/')):
            # `.` и `..` — отказ, а не нормализация: роль проверяет строку как написана, и `/tmp/.. rw`, прошедший
            # ограничение «начинается с /tmp», после нормализации открыл бы всю файловую систему (правила TyphonHeavy).
            raise PathsError(line=line)
        if not state.CTX.kernel_is_absolute_path_atomic(path):    # одно определение с ядром: `C:/…` — абсолютный
            if base_dir is None:
                raise PathsError(line=line)
            path = base_dir.rstrip('/') + '/' + path
        normalized = normalize(path, '/', path_style())
        if normalized is None:
            raise PathsError(line=line)     # не сводится к пути: «/» на его месте открыл бы всю файловую систему
        declared.append((normalized, MODES[mode]))
    if directories is None:
        directories = feed_directories()
    mounts = []
    if len(directories) > 1:
        root, output_dir, *_ = directories
        mounts = [(root, 'ro'), (output_dir, 'rw')]
        for path, mode in declared:
            if path == root or path.startswith(root + '/'):
                raise PathsError(builtin=path, builtin_mode='ro' if mode == 'ro' else 'rw')
    check_declared(declared, dict(mounts))
    rules = mounts + font_rule(declared) + declared
    try:
        built = build_rules(rules, style=path_style())
    except GuardSetupError as error:
        raise PathsError(reason=str(error)) from None
    place = normalize(base_dir, '/', path_style()) if base_dir else None
    if place is None or built.набор.resolve(place) in CLOSED:
        place = directories[1] + '/temp' if mounts else '/'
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
                services=catalog.SERVICES, limits=limits(), links=state.SETTINGS.links.mode,
                link_exceptions=link_exceptions())
    host.kill_wait = KILL_WAIT
    return host


async def run_line(line, allowed, rules, place, output_dir=None):
    """Исполнить строку на хосте модуля с правилами этого прогона → `RunOutcome` библиотеки; смерть процесса —
    `WorkerDied` вызывающему."""
    host = state.HOST
    try:
        variables = {'OUTPUT_DIR': output_dir} if output_dir else None
        return await host.run(line, allowed, variables=variables, location=place, rules=rules, base=place,
                              allow_closed_base=output_dir is None)
    finally:
        report_faults(host)
