# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состав команд оболочки (арх §0.5, §0.6): встроенные команды библиотеки плюс файлы из служебных подпапок
загруженных модулей.

Пути модулей берутся у менеджера модулей, перечень файлов подпапки — актом `fs.dir.list`. Каждый чужой файл
проверяется отдельно: не загрузился — ERROR `command_load_failed`; принёс имя, которое уже есть, — ERROR
`command_conflict`; в обоих случаях файл в состав не входит, остальные входят (один сломанный модуль не лишает
оболочку прочих команд). Конфликт — отказ, а не «последний победил»: иначе состав зависел бы от порядка загрузки."""
import os

from kernel.acts import names as act_names
from kernel.modules.model import STATE_LOADED
from kernel.notifications import SEVERITY_ERROR
from modules.safe_shell import state
from modules.safe_shell.lib import safeshell
from modules.safe_shell.lib.safeshell.declaration import DeclarationError
from modules.safe_shell.lib.safeshell.host import HostRegistry
from modules.safe_shell.lib.safeshell.registry import RegistrationError

#: Встроенные наборы команд библиотеки (её `commands/`, кроме служебных модулей `base` и `messages`).
BUILTIN_FILES = ('text.py', 'patterns.py', 'files.py', 'finding.py', 'services.py')
#: Команды, которые движок зовёт сам, встретив конструкцию (`>` и `>>`, `<`, раскрытие шаблона имён), — роль → имя
#: зарегистрированной команды встроенного набора `services.py`.
SERVICES = {'write': '__write', 'read': '__read', 'list': '__list'}
COMMAND_SUFFIX = '.py'


def builtin_paths():
    folder = os.path.join(os.path.dirname(safeshell.__file__), 'commands')
    return tuple(os.path.join(folder, name) for name in BUILTIN_FILES)


def _registry():
    return HostRegistry(loader=state.DOOR.load_command_file)


def _module_files(path):
    """Файлы команд в служебной подпапке модуля по пути `path` (нет подпапки — пусто)."""
    folder = os.path.join(path, state.SETTINGS.commands.folder)
    try:
        entries = state.CTX.kernel_get_act_atomic(act_names.FS_DIR_LIST_ACT_NAME).run(folder).value
    except (FileNotFoundError, NotADirectoryError):
        return ()
    return tuple(os.path.join(folder, entry.name) for entry in sorted(entries, key=lambda item: item.name)
                 if entry.is_file and entry.name.endswith(COMMAND_SUFFIX))


def compose(external=()):
    """Состав из встроенных и чужих файлов `(модуль, путь)` → `(пути, сведения о командах)`."""
    registry = _registry()
    paths = list(builtin_paths())
    for path in paths:
        registry.register_path(path)
    for module, path in external:
        trial = _registry()
        try:
            trial.register_path(path)
        except (RegistrationError, DeclarationError) as error:
            state.CTX.kernel_notify_atomic(SEVERITY_ERROR, 'safe_shell.command_load_failed',
                                           {'module': module, 'file': os.path.basename(path), 'reason': str(error)})
            continue
        taken = sorted(set(trial.names()) & set(registry.names()))
        if taken:
            state.CTX.kernel_notify_atomic(SEVERITY_ERROR, 'safe_shell.command_conflict',
                                           {'module': module, 'file': os.path.basename(path), 'names': taken})
            continue
        registry.register_path(path)
        paths.append(path)
    return tuple(paths), registry.documentation()['commands']


def scan_modules():
    """Чужие файлы команд всех загруженных модулей, по порядку загрузки."""
    found = []
    for info in state.CTX.kernel_get_modules_atomic(STATE_LOADED):
        found.extend((info.name, path) for path in _module_files(info.path))
    return tuple(found)


def rebuild():
    """Пересобрать состав по загруженным модулям и заменить его целиком; хост получает новый перечень файлов команд
    (простаивающие процессы прежнего состава библиотека гасит при следующем взятии, занятые доживают прогон)."""
    state.COMMAND_PATHS, state.COMMANDS = compose(scan_modules())
    if state.HOST is not None:
        state.HOST.set_paths(list(state.COMMAND_PATHS))
