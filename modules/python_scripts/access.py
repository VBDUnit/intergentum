# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Правила доступа `sfs` скрипта к путям на один запуск (арх II.6.2, II.6.3) — тот же разбор, что у TyphonHeavy
(`modules/typhon_heavy/access.py`; модули независимы, код скопирован, арх §3). Правила — рамка для скрипта, который
пользуется `sfs`, а не граница: обычный `open()` идёт мимо (арх II.6.3). Имена точек монтирования — из настроек
(`[mounts]`, арх §13).

Агент объявляет реальные пути аргументом `paths` строками «путь режим» (`r` / `w` / `rw` → режимы слоя правил `ro` /
`wo` / `rw`); роль ограничивает этот аргумент обычным утверждением. Путь проверяется так, как написан: `.` и `..` —
отказ, а не нормализация (`/tmp/.. rw`, прошедший ограничение «начинается с /tmp», после нормализации открыл бы всю
файловую систему). Относительный путь достраивается от рабочей папки (глобальная `working_dir` модуля файлов), без неё
— отказ. Канонизация — текстовая (`kernel_sanitize_path_atomic`): зрячая канонизация со ссылками — у модуля файлов.

Правила точек монтирования `/mnt/feed` (только чтение), `/mnt/temp` и `/mnt/results` (чтение и запись) ставит модуль
сам — и только при загруженном модуле работы с файлами: лентовые точки живут в его затенённых файловых актах, без него
работы с чанками нет (арх §3, честная деградация), и правило на `/mnt/feed` открыло бы одноимённую папку диска.

Два правила на один путь отвергаются здесь — отказ приходит агенту сразу; прочую согласованность (недостижимые
правила) проверяет слой правил библиотеки в воркере. Пустой набор законен: файловой системы у скрипта нет вовсе."""
from kernel.acts import names as act_names
from modules.python_scripts import state
from modules.python_scripts.lib import fontgate
from modules.python_scripts.schema import SYSTEM_FONTS

FILES_MODULE = 'files'
#: Переменная окружения с папкой Windows (папка шрифтов — `%WINDIR%\Fonts`).
WINDIR_VARIABLE = 'WINDIR'
#: Режимы аргумента `paths` → режимы слоя правил.
MODES = {'r': 'ro', 'w': 'wo', 'rw': 'rw'}
DOT_SEGMENTS = frozenset(('.', '..'))
WORKING_DIR_VARIABLE = 'working_dir'
ROOT = '/'


class PathsError(ValueError):
    """Аргумент `paths` не разобран или набор не собрался; `line` — строка агента, `reason` — причина."""

    def __init__(self, line=None, reason=None):
        super().__init__(line or reason)
        self.line = line
        self.reason = reason


def working_dir():
    found, value = state.CTX.kernel_global_try_get_atomic(WORKING_DIR_VARIABLE)
    return value if found and isinstance(value, str) and state.CTX.kernel_is_absolute_path_atomic(value) else None


def mounts_available():
    return state.CTX.kernel_module_exists_atomic(FILES_MODULE)


def mount_rules():
    """Правила точек монтирования из настроек: входы — только чтение, черновики и результаты — чтение и запись."""
    mounts = state.SETTINGS.mounts
    return ((mounts.uploads_name, 'ro'), (mounts.temp_name, 'rw'), (mounts.outputs_name, 'rw'))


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


def font_root(ctx):
    """Папка системных шрифтов этой ОС (`fontgate.root_for`) либо `None`: система — атомарным актом `sys.platform`, папка
    Windows — атомарным актом `sys.env.get`. Тем же видом, что пути правил (`kernel_sanitize_path_atomic`)."""
    system = ctx.kernel_get_act_atomic(act_names.PLATFORM_ACT_NAME).run().value.system
    windir = ctx.kernel_get_act_atomic(act_names.ENV_GET_ACT_NAME).run(WINDIR_VARIABLE).value
    root = fontgate.root_for(fontgate.system_of(system), windir)
    return None if root is None else ctx.kernel_sanitize_path_atomic(root).rstrip('/')


def link_exceptions():
    """Папки-исключения из запрета ссылок (`[links]`, решение владельца 12.11; `milieu_fs` 0.11.1) → список слоя правил
    либо `None` (режим не `deny_except`: слой отвергает список при другом режиме). `system_fonts` — папка шрифтов этой ОС
    (её нет — запись выпадает); остальные — как написаны: абсолютность и отсутствие шаблонов проверяет слой при сборке."""
    settings = state.SETTINGS.links
    if settings.mode != 'deny_except':
        return None
    found = []
    for entry in settings.exceptions:
        if entry == SYSTEM_FONTS:
            if state.FONT_ROOT is not None:
                found.append(state.FONT_ROOT)
        else:
            found.append(entry)
    return found


def rules_for(paths_text):
    """Набор правил и база относительных путей скрипта → `(правила | None, база)`; иначе `PathsError`. `None` —
    правил нет: ядро ФС скрипту не подключается."""
    base_dir = working_dir()
    rules = (list(mount_rules()) if mounts_available() else []) + _declared(paths_text, base_dir)
    if not rules:
        return None, base_dir or ROOT
    seen = set()
    for path, _mode in rules:
        if path in seen:
            raise PathsError(reason=path)
        seen.add(path)
    return [list(rule) for rule in rules], base_dir or (state.SETTINGS.mounts.temp_name if mounts_available() else ROOT)
