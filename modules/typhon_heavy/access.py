# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Правила доступа скрипта к путям на один запуск (арх II.6.5 «Что модуль обязан сделать», II.7.2, II.7.7).

Агент объявляет реальные пути аргументом `paths` строками «путь режим» (`r` / `w` / `rw` → режимы слоя правил `ro` /
`wo` / `rw`); роль ограничивает этот аргумент обычным утверждением. Путь проверяется так, как написан: `.` и `..` —
отказ, а не нормализация (`/tmp/.. rw`, прошедший ограничение «начинается с /tmp», после нормализации открыл бы всю
файловую систему). Относительный путь достраивается от рабочей папки (глобальная `working_dir` модуля файлов), без неё
— отказ. Канонизация — текстовая (`kernel_sanitize_path_atomic`): зрячая канонизация со ссылками — у модуля файлов.

Правила точек монтирования `/mnt/feed` (только чтение), `/mnt/temp` и `/mnt/results` (чтение и запись) ставит модуль
сам — и только при загруженном модуле работы с файлами: лентовые точки живут в его затенённых файловых актах, без него
работы с чанками нет (арх §3, честная деградация), и правило на `/mnt/feed` открыло бы одноимённую папку диска.

Правило папки системных шрифтов ОС (только чтение) модуль ставит сам, рядом с лентовыми точками (решение владельца
03.11, `fonts`): скрипты, рисующие текст, видят шрифты ОС; фильтр двери шрифтов (файл шрифта, без подкаталогов на
Windows и macOS, ссылки — после разыменования) стоит в обработчике канала. Объявил агент ровно этот путь сам — правило
модуля не ставится (двух правил на путь не будет), фильтр двери действует всё равно.

Два правила на один путь отвергаются здесь — отказ приходит агенту сразу; прочую согласованность (недостижимые
правила) проверяет слой правил библиотеки в воркере. Пустой набор законен: файловой системы у скрипта нет вовсе."""
from modules.typhon_heavy import state
from modules.typhon_heavy.schema import SYSTEM_FONTS

FILES_MODULE = 'files'
FEED, TEMP, RESULTS = '/mnt/feed', '/mnt/temp', '/mnt/results'
MOUNT_RULES = ((FEED, 'ro'), (TEMP, 'rw'), (RESULTS, 'rw'))
#: Режим папки системных шрифтов ОС — только чтение (решение владельца 03.11).
FONTS_MODE = 'ro'
#: Режимы аргумента `paths` → режимы слоя правил.
MODES = {'r': 'ro', 'w': 'wo', 'rw': 'rw'}
DOT_SEGMENTS = frozenset(('.', '..'))
WORKING_DIR_VARIABLE = 'working_dir'
ROOT = '/'


class PathsError(ValueError):
    """Аргумент `paths` не разобран или набор не собрался; `line` — строка агента, `reason` — причина; `builtin` —
    ленточная точка (`/mnt/…`), которую агент перечислил сам, а она открыта всегда, со своим доступом `builtin_mode`."""

    def __init__(self, line=None, reason=None, builtin=None, builtin_mode=None):
        super().__init__(line or reason or builtin)
        self.line = line
        self.reason = reason
        self.builtin = builtin
        self.builtin_mode = builtin_mode


def working_dir():
    found, value = state.CTX.kernel_global_try_get_atomic(WORKING_DIR_VARIABLE)
    return value if found and isinstance(value, str) and state.CTX.kernel_is_absolute_path_atomic(value) else None


def mounts_available():
    return state.CTX.kernel_module_exists_atomic(FILES_MODULE)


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


def rules_for(paths_text):
    """Набор правил и база относительных путей скрипта → `(правила | None, база)`; иначе `PathsError`. `None` —
    правил нет: ядро ФС скрипту не подключается."""
    base_dir = working_dir()
    declared = _declared(paths_text, base_dir)
    mounts = mounts_available()
    if mounts:
        builtin = dict(MOUNT_RULES)
        for path, _mode in declared:
            if path in builtin:
                # Точка открыта всегда, её имя общесистемное и не переопределяется (арх §7, `additionalmessages` п. 2):
                # агенту — «не перечисляй её», а не «путь указан дважды» (он указал его один раз).
                raise PathsError(builtin=path, builtin_mode=builtin[path])
    rules = (list(MOUNT_RULES) if mounts else []) + font_rule(declared) + declared
    if not rules:
        return None, base_dir or ROOT
    seen = set()
    for path, _mode in rules:
        if path in seen:
            raise PathsError(reason=path)
        seen.add(path)
    return [list(rule) for rule in rules], base_dir or (TEMP if mounts_available() else ROOT)
