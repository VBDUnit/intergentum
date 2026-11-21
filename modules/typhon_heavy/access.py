# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Правила доступа скрипта к путям на один запуск (арх II.6.5 «Что модуль обязан сделать», II.7.2, II.7.7).

Агент объявляет реальные пути аргументом `paths` строками «путь режим» (`r` / `w` / `rw` → режимы слоя правил `ro` /
`wo` / `rw`); роль ограничивает этот аргумент обычным утверждением. Путь проверяется так, как написан: `.` и `..` —
отказ, а не нормализация (`/tmp/.. rw`, прошедший ограничение «начинается с /tmp», после нормализации открыл бы всю
файловую систему). Относительный путь достраивается от рабочей папки (глобальная `working_dir` модуля файлов), без неё
— отказ. Канонизация — текстовая (`kernel_sanitize_path_atomic`): зрячая канонизация со ссылками — у модуля файлов.

Встроенные правила ленты выдаются на конкретную активность через модуль files.

Правило папки системных шрифтов ОС (только чтение) модуль ставит сам, рядом с лентовыми точками (решение владельца
03.11, `fonts`): скрипты, рисующие текст, видят шрифты ОС; фильтр двери шрифтов (файл шрифта, без подкаталогов на
Windows и macOS, ссылки — после разыменования) стоит в обработчике канала. Объявил агент ровно этот путь сам — правило
модуля не ставится (двух правил на путь не будет), фильтр двери действует всё равно.

Повторные объявления одного пути с тем же режимом сворачиваются до передачи воркеру. Разные режимы для одного
пути отвергаются здесь; недостижимые правила проверяет библиотека. Пустой набор законен."""
from kernel.acts import names as act_names
from modules.typhon_heavy import state
from modules.typhon_heavy.host import WINDOWS
from modules.typhon_heavy.schema import SYSTEM_FONTS

FILES_MODULE = 'files'
#: Режим папки системных шрифтов ОС — только чтение (решение владельца 03.11).
FONTS_MODE = 'ro'
#: Режимы аргумента `paths` → режимы слоя правил.
MODES = {'r': 'ro', 'w': 'wo', 'rw': 'rw'}
DOT_SEGMENTS = frozenset(('.', '..'))
WORKING_DIR_VARIABLE = 'working_dir'
ROOT = '/'


class PathsError(ValueError):
    """Ошибочная строка `paths`, объявление пути вложения или конфликт режимов доступа."""

    def __init__(self, *, line=None, feed_path=None, conflict_path=None):
        super().__init__(line or feed_path or conflict_path)
        self.line = line
        self.feed_path = feed_path
        self.conflict_path = conflict_path


def working_dir():
    found, value = state.CTX.kernel_global_try_get_atomic(WORKING_DIR_VARIABLE)
    return value if found and isinstance(value, str) and state.CTX.kernel_is_absolute_path_atomic(value) else None


def feed_directories():
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic(FILES_MODULE):
        return ()
    return ctx.kernel_call_module_function_atomic(FILES_MODULE, 'feed_directories')


def _declared(paths_text, base_dir):
    declared = []
    for raw in (paths_text or '').splitlines():
        line = raw.strip()
        if not line:
            continue
        path, _, mode = line.rpartition(' ')
        path = path.strip()
        if not path or mode not in MODES or DOT_SEGMENTS & set(path.replace('\\', '/').split('/')):
            raise PathsError(line=line)
        if not state.CTX.kernel_is_absolute_path_atomic(path):      # `C:\\…` — тоже абсолютный (дверь ядра)
            if base_dir is None:
                raise PathsError(line=line)
            path = base_dir.rstrip('/') + '/' + path
        try:
            clean = state.CTX.kernel_sanitize_path_atomic(path)
        except ValueError:                  # опасный путь — отказ ядра (`PathSanitizeError`, наследник ValueError)
            raise PathsError(line=line) from None
        declared.append((clean.rstrip('/') or ROOT, MODES[mode]))
    return declared


def font_rule(declared):
    """Правило папки шрифтов ОС «только чтение» (`[]` — папка этой ОС неизвестна или агент объявил тот же путь сам)."""
    gate = state.FONTS
    if gate is None:
        return []
    root = state.CTX.kernel_sanitize_path_atomic(gate.root).rstrip('/')
    if any(path == root for path, _mode in declared):
        return []
    return [(root, FONTS_MODE)]


def link_exceptions():
    """Папки-исключения из запрета ссылок (`[links]`, решение владельца 12.11; TyphonHeavy 0.11.1) → список библиотеки
    либо `None` (режим не `deny_except`: библиотека отвергает список при другом режиме). `system_fonts` — папка, которую
    показывает дверь шрифтов этой ОС, тем же видом, что её правило (папки этой ОС нет — запись выпадает); остальные —
    как написаны: абсолютность и отсутствие шаблонов проверяет библиотека при сборке громким отказом."""
    settings = state.SETTINGS.links
    if settings.mode != 'deny_except':
        return None
    found = []
    for entry in settings.exceptions:
        if entry == SYSTEM_FONTS:
            if state.FONTS is not None:
                found.append(state.CTX.kernel_sanitize_path_atomic(state.FONTS.root).rstrip('/'))
        else:
            found.append(entry)
    return found


def rules_for(paths_text, directories=None):
    """Правила файловой системы и база относительных путей скрипта."""
    if directories is None:
        directories = feed_directories()
    base_dir = working_dir()
    declared = _declared(paths_text, base_dir)
    mounts = []
    if len(directories) > 1:
        root, output_dir, *_ = directories
        mounts = [(root, 'ro'), (output_dir, 'rw')]
        for path, _mode in declared:
            if path == root or path.startswith(root + '/'):
                raise PathsError(feed_path=path)
    # Сравнение как в наборе правил воркера, где на Windows регистр не различается.
    fold = (len(declared) > 1 and
            state.CTX.kernel_get_act_atomic(act_names.PLATFORM_ACT_NAME).run().value.system == WINDOWS)
    unique = {}
    for path, mode in declared:
        key = path.lower() if fold else path
        previous = unique.setdefault(key, (path, mode))
        if previous[1] != mode:
            raise PathsError(conflict_path=path)
    rules = mounts + font_rule(declared) + list(unique.values())
    base = base_dir or (directories[1] + '/temp' if mounts else ROOT)
    return ([list(rule) for rule in rules] or None), base
