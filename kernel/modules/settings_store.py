# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Текущие настройки в папке пользователя (ТЗ `TZ_kernel_settings_storage_and_timers` §1, §3.1, §3.4).

Где: `<папка>/kernel/settings.toml` — ядро, `<папка>/modules/<модуль>/settings.toml` — модуль. Папка — из
конфигурации запуска (`--settings_dir` либо папка по ОС, `kernel.lib.settings_dir`); нет её — ядро без папки
(встроенное, тесты): текущих файлов нет, действуют умолчания, запись отказывает.

Чтение — актами: файла нет — пустые значения; не разбирается — WARNING `modules.settings_file_broken` и прошлая
версия `settings.toml.1`; не разбирается и она — только умолчания.

Запись — без порчи: межпроцессный замок по `settings.toml.lock` (приватные акты `protected.lock`/`protected.unlock` —
файловый замок, ОС отпускает его при смерти держателя), под ним — сверка штампа (`SettingsChangedError`), битый файл
откладывается в `settings.toml.broken`, новый текст ложится приватным актом `protected.commit` с одним поколением:
временный файл со сбросом на диск, прошлая версия — в `settings.toml.1`, атомарная подмена, сброс папки. Это тот же
акт, что пишет файлы защищённых настроек: процедура «записать файл без порчи» в ядре одна.
"""
from contextlib import contextmanager
import os
import tomllib

from kernel.acts import names as act_names
from kernel.lib.settings_text import parse_toml, split_text
from kernel.lib.toml_update import remove_table, remove_values, replace_table, update_values
from kernel.lib.toml_writer import format_key
from kernel.modules.errors import ModuleSettingsError, SettingsChangedError
from kernel.modules.model import SettingsStamp
from kernel.modules.settings_model import STORAGE_CHANGES
from kernel.notifications import SEVERITY_WARNING
from sync.collections_concurrent import ConcurrentDict

__all__ = ('SettingsStore', 'CURRENT_FILE', 'KERNEL_FOLDER', 'MODULES_FOLDER', 'render_current', 'settings_section')

CURRENT_FILE = 'settings.toml'
KERNEL_FOLDER = 'kernel'
MODULES_FOLDER = 'modules'
LOCK_SUFFIX = '.lock'
BROKEN_SUFFIX = '.broken'
_ACT_NAMES = (act_names.FS_FILE_EXISTS_ACT_NAME, act_names.FS_FILE_INFO_ACT_NAME, act_names.FS_FILE_READ_ACT_NAME,
              act_names.FS_FILE_DELETE_ACT_NAME, act_names.FS_FILE_RENAME_ACT_NAME, act_names.FS_DIR_CREATE_ACT_NAME,
              act_names.PROTECTED_LOCK_ACT_NAME, act_names.PROTECTED_UNLOCK_ACT_NAME,
              act_names.PROTECTED_COMMIT_ACT_NAME)
#: Прошлых версий текущего файла: одна (`settings.toml.1`) — откат после порчи; больше человеку не нужно, настройки
#: и так в истории окна и снимков.
BACKUP_GENERATIONS = 1


class SettingsStore:
    """Пути, чтение и запись текущих файлов настроек одного ядра."""

    __slots__ = ('_kernel', '_notify', '_written', '_acts')

    def __init__(self, kernel, notify):
        self._kernel = kernel
        self._notify = notify
        #: Пути, записанные после старта: «изменено после старта» в объекте настроек.
        self._written = ConcurrentDict('modules.settings_written')
        #: Объекты актов — берутся при старте менеджера модулей от имени ядра (как у защищённого хранилища): приватный
        #: замок и запись без порчи из кадра модуля не находятся по построению; кто тронул файл — называет кадр вызова.
        self._acts = {}

    def bind_acts(self):
        get = self._kernel.acts.kernel_get_act_atomic
        self._acts = {name: get(name) for name in _ACT_NAMES}

    # --- пути ---

    def settings_dir(self):
        launch = self._kernel.launch_configuration
        return launch.settings_dir if launch is not None else None

    def folder_of(self, target):
        root = self.settings_dir()
        if root is None:
            return None
        return os.path.join(root, KERNEL_FOLDER) if target is None else os.path.join(root, MODULES_FOLDER, target)

    def current_path(self, target):
        folder = self.folder_of(target)
        return os.path.join(folder, CURRENT_FILE) if folder is not None else None

    def was_written(self, path):
        return path is not None and self._written.contains(path)

    # --- акты ---

    def _act(self, name):
        return self._acts[name]

    def file_mark(self, path):
        """`(размер, момент изменения)` файла либо `None` — файла нет."""
        if path is None or not self._act(act_names.FS_FILE_EXISTS_ACT_NAME).run(path).value:
            return None
        info = self._act(act_names.FS_FILE_INFO_ACT_NAME).run(path).value
        return (info.size, info.modified)

    def stamp(self, target, defaults_path):
        return SettingsStamp(self.file_mark(self.current_path(target)), self.file_mark(defaults_path))

    def read_text(self, path):
        """Текст файла (UTF-8, BOM снят, переводы строк — `\\n`) либо `None` — файла нет."""
        if path is None or not self._act(act_names.FS_FILE_EXISTS_ACT_NAME).run(path).value:
            return None
        data = bytes(self._act(act_names.FS_FILE_READ_ACT_NAME).run(path).value)
        return split_text(data)[0]

    # --- чтение текущего ---

    def load_current(self, target):
        """Разобранный текущий файл цели (`{}` — файла нет или папки нет); битый — прошлая версия с WARNING."""
        path = self.current_path(target)
        try:
            text = self.read_text(path)
        except UnicodeDecodeError as error:
            return self._fallback(target, path, f'не UTF-8: {error}')
        if text is None:
            return {}
        values, failure = parse_toml(text)
        if failure is None:
            return values
        return self._fallback(target, path, f'строка {failure[1]}: {failure[0]}')

    def _fallback(self, target, path, detail):
        backup = path + f'.{BACKUP_GENERATIONS}'
        try:
            text = self.read_text(backup)
        except UnicodeDecodeError:
            text = None
        values, failure = parse_toml(text) if text is not None else (None, ('нет', 0))
        source = 'прошлая версия' if failure is None else 'только умолчания'
        self._notify(SEVERITY_WARNING, 'modules.settings_file_broken',
                     f'текущие настройки {_name(target)} «{path}» не разбираются ({detail}) — действует {source}')
        return values if failure is None else {}

    # --- запись ---

    @contextmanager
    def locked(self, target):
        """Общий межпроцессный замок текущего файла и операций привязки секретов."""
        path = self.current_path(target)
        if path is None:
            raise ModuleSettingsError(f'настройки {_name(target)} не записаны: у ядра нет папки настроек (встроенное ядро '
                                      f'без конфигурации запуска) — действуют умолчания')
        folder = os.path.dirname(path)
        if not self._act(act_names.FS_FILE_EXISTS_ACT_NAME).run(folder).value:
            self._act(act_names.FS_DIR_CREATE_ACT_NAME).run(folder, True)
        settings = self._kernel.settings
        talon = self._act(act_names.PROTECTED_LOCK_ACT_NAME).run(path + LOCK_SUFFIX,
                                                                 settings.protected_settings_lock_deadline_sec).value
        try:
            yield path
        finally:
            self._act(act_names.PROTECTED_UNLOCK_ACT_NAME).run(talon)

    def commit(self, target, defaults_path, defaults_text, render, expect):
        """Записать текущий файл цели: под межпроцессным замком сверить штамп `expect`, отложить битый файл, собрать
        новый текст `render(текущий текст или None)` и положить без порчи. Синхронно — зовётся в пуле потоков.
        Вернуть штамп записанного."""
        with self.locked(target) as path:
            return self.commit_locked(path, target, defaults_path, render, expect)

    def commit_locked(self, path, target, defaults_path, render, expect, stage=None, *, generations=BACKUP_GENERATIONS):
        now = SettingsStamp(self.file_mark(path), self.file_mark(defaults_path))
        if expect is not None and not expect.same(now):
            raise SettingsChangedError(f'настройки {_name(target)} изменились с момента чтения — запись отменена; '
                                       f'прочитайте заново', now)
        try:
            current = self.read_text(path)
        except UnicodeDecodeError:
            current = None
            self._set_aside(path)
        if current is not None and parse_toml(current)[1] is not None:
            self._set_aside(path)
            current = None
        text = render(current)
        if self.file_mark(path) != now.current and current is not None:
            # Человек в редакторе замка не берёт: файл сменился, пока собирался новый текст, — собрать поверх нового.
            if expect is not None:
                raise SettingsChangedError('файл настроек изменился во время записи', self.stamp(target, defaults_path))
            current = self.read_text(path)
            text = render(current)
        if stage is not None:
            text = stage(current, text)
        self._act(act_names.PROTECTED_COMMIT_ACT_NAME).run(path, text.encode('utf-8'), generations)
        self._written.set(path, True)
        return SettingsStamp(self.file_mark(path), self.file_mark(defaults_path))

    def _set_aside(self, path):
        """Битый текущий файл не затирается — откладывается рядом (`settings.toml.broken`, прежний отложенный — поверх)."""
        broken = path + BROKEN_SUFFIX
        if self._act(act_names.FS_FILE_EXISTS_ACT_NAME).run(broken).value:
            self._act(act_names.FS_FILE_DELETE_ACT_NAME).run(broken)
        self._act(act_names.FS_FILE_RENAME_ACT_NAME).run(path, broken)
        self._notify(SEVERITY_WARNING, 'modules.settings_file_set_aside',
                     f'битый файл текущих настроек «{path}» отложен в «{broken}», записан новый')


def render_current(text, *, storage, defaults_text, defaults, values, resets, entity_roots):
    """Новый текст текущего файла: `values` — `{путь: значение}` (набор сущностей — целиком, путь — его корень),
    `resets` — пути, вернуть к умолчанию; `defaults` — значения умолчаний. Режим `changes` — в файле только
    изменённое (сброс убирает ключ); `full_copy` — файл начинается копией умолчаний (сброс пишет умолчание)."""
    changes_mode = storage == STORAGE_CHANGES
    out = text if text is not None else ('' if changes_mode else defaults_text)
    scalars = {}
    for path, value in values.items():
        if path in entity_roots:
            out = replace_table(out, path, value)
        else:
            scalars[(settings_section(path), path[-1])] = value
    if scalars:
        out = update_values(out, scalars)
    for path in sorted(resets):
        if changes_mode:
            out = remove_table(out, path) if path in entity_roots else \
                remove_values(out, [(settings_section(path), path[-1])])
        else:
            default = _at(defaults, path)
            out = replace_table(out, path, default) if path in entity_roots else \
                update_values(out, {(settings_section(path), path[-1]): default})
    tomllib.loads(out)                                   # собранное обязано читаться (либы правки сверяют и так)
    return out


def settings_section(path):
    """Секция ключа по пути — заголовок TOML (части в записи TOML через точку; корень — пустая строка)."""
    return '.'.join(format_key(part) for part in path[:-1])


def _at(tree, path):
    for part in path:
        tree = tree[part]
    return tree


def _name(target):
    return 'ядра' if target is None else f'модуля «{target}»'
