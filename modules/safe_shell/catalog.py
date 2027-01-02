# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состав команд оболочки (арх §0.5, §0.6): встроенные команды библиотеки плюс файлы из служебных подпапок
загруженных модулей.

Пути модулей берутся у менеджера модулей, перечень файлов подпапки — актом `fs.dir.list`. Каждый чужой файл
проверяется отдельно: не загрузился — ERROR `command_load_failed`; принёс имя, которое уже есть, — ERROR
`command_conflict`; в обоих случаях файл в состав не входит, остальные входят (один сломанный модуль не лишает
оболочку прочих команд). Конфликт — отказ, а не «последний победил»: иначе состав зависел бы от порядка загрузки.

Файл команд зовёт библиотеку своего модуля по короткому имени (`import microimg`): воркер оболочки кладёт в путь
импорта папку `lib/` каждого модуля, чьи команды вошли в состав (решение владельца 27.10). Путь импорта у воркера один
на всех — поэтому одноимённые библиотеки двух модулей обязаны быть одной версии: иначе вторая молча подменилась бы
первой. Разные версии — ERROR `command_load_failed` с причиной, файл второго модуля в состав не входит."""
import os
import tomllib

from kernel.acts import names as act_names
from kernel.modules.model import STATE_LOADED
from kernel.notifications import SEVERITY_ERROR
from modules.safe_shell import schema, state
from modules.safe_shell.lib import safeshell
from modules.safe_shell.lib.safeshell.commands import BUILTIN_DIR
from modules.safe_shell.lib.safeshell.declaration import DeclarationError
from modules.safe_shell.lib.safeshell.host import HostRegistry
from modules.safe_shell.lib.safeshell.registry import RegistrationError

#: Встроенные наборы команд библиотеки (её `commands/`, кроме служебных модулей `base` и `messages`).
BUILTIN_FILES = ('text.py', 'patterns.py', 'files.py', 'finding.py', 'services.py')
#: Команды, которые движок зовёт сам, встретив конструкцию (`>` и `>>`, `<`, раскрытие шаблона имён), — роль → имя
#: зарегистрированной команды встроенного набора `services.py`.
SERVICES = {'write': '__write', 'read': '__read', 'list': '__list'}
COMMAND_SUFFIX = '.py'
#: Папка библиотек модуля и паспорт библиотеки (навык modules §3; реестр `LIBS.md`).
LIB_FOLDER = 'lib'
LIB_PASSPORT = 'LIB.toml'


def builtin_paths():
    """Пути встроенных наборов — от папки, которую называет сама библиотека (`commands.BUILTIN_DIR`): с 0.6.0 она
    сравнивает путь точно, без поправки на регистр ОС, и путь в другом написании ушёл бы к двери чужим файлом."""
    return tuple(os.path.join(BUILTIN_DIR, name) for name in BUILTIN_FILES)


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


def _act(name, *args):
    return state.CTX.kernel_get_act_atomic(name).run(*args).value


def module_libraries(command_path):
    """Папка `lib/` модуля файла команд и его библиотеки → `(папка, {имя: версия})`; папки нет — пустой набор."""
    folder = os.path.join(os.path.dirname(os.path.dirname(command_path)), LIB_FOLDER)
    try:
        entries = _act(act_names.FS_DIR_LIST_ACT_NAME, folder)
    except (FileNotFoundError, NotADirectoryError):
        return folder, {}
    found = {}
    for entry in entries:
        if entry.is_file:
            continue
        try:
            passport = tomllib.loads(bytes(_act(act_names.FS_FILE_READ_ACT_NAME,
                                                os.path.join(folder, entry.name, LIB_PASSPORT))).decode('utf-8'))
        except FileNotFoundError:
            continue                            # без паспорта — не библиотека
        found[entry.name] = str(passport.get('version', ''))
    return folder, found


def _clash(libraries, taken):
    """Первая библиотека с тем же именем и другой версией, что уже в пути импорта → `(имя, версия, версия)` или `None`."""
    for name, version in sorted(libraries.items()):
        if name in taken and taken[name][1] != version:
            return name, version, taken[name][1]
    return None


def _check_names(registry):
    for name in registry.names():
        if schema.COMMAND_SEPARATOR.search(name):
            raise DeclarationError(f'command name {name!r} contains a reserved separator (comma or semicolon)')


def compose(external=()):
    """Состав из встроенных и чужих файлов `(модуль, путь)` → `(пути, сведения о командах, папки lib/ модулей)`."""
    registry = _registry()
    paths = list(builtin_paths())
    for path in paths:
        registry.register_path(path)
    _check_names(registry)
    lib_dirs = []
    libraries_taken = {}                         # имя библиотеки → (модуль, версия)
    for module, path in external:
        folder, libraries = module_libraries(path)
        clash = _clash(libraries, libraries_taken)
        if clash is not None:
            name, version, other = clash
            state.CTX.kernel_notify_atomic(SEVERITY_ERROR, 'safe_shell.command_load_failed', {
                'module': module, 'file': os.path.basename(path),
                'reason': f'library {name} {version} differs from {name} {other} of module {libraries_taken[name][0]}'})
            continue
        trial = _registry()
        try:
            trial.register_path(path)
            _check_names(trial)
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
        if folder not in lib_dirs and libraries:
            lib_dirs.append(folder)
        for name, version in libraries.items():
            libraries_taken.setdefault(name, (module, version))
    return tuple(paths), registry.documentation()['commands'], tuple(lib_dirs)


def scan_modules():
    """Чужие файлы команд всех загруженных модулей, по порядку загрузки."""
    found = []
    for info in state.CTX.kernel_get_modules_atomic(STATE_LOADED):
        found.extend((info.name, path) for path in _module_files(info.path))
    return tuple(found)


def rebuild():
    """Пересобрать состав по загруженным модулям и заменить его целиком; хост получает новый перечень файлов команд
    (простаивающие процессы прежнего состава библиотека гасит при следующем взятии, занятые доживают прогон)."""
    external = scan_modules()
    state.COMMAND_PATHS, state.COMMANDS, state.COMMAND_LIBS = compose(external)
    taken = set(state.COMMAND_PATHS)
    state.COMMAND_PROVIDERS = tuple(dict.fromkeys(module for module, path in external if path in taken))
    state.DOOR.set_import_paths(state.COMMAND_LIBS)
    if state.HOST is not None:
        state.HOST.set_paths(list(state.COMMAND_PATHS))
