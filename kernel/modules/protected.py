# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Защищённые настройки модулей (ТЗ `TZ_kernel_protected_settings`; черновик архитектуры
`docs_ru/design/draft_architecture_protected_settings.md`).

Файлы в папке модуля внутри папки настроек пользователя (`<папка>/modules/<модуль>/`; ядро без папки — папка самого
модуля): `settings.bin` — текущая версия; `settings.bin.<n>` — прошлые версии (`n` ≥ 1 без ведущих
нулей, 1 — самая свежая); `*.tmp` — новая версия и копии поколений до подмены; `settings.lock` — файл межпроцессного
замка записи. Имя нарочно нейтральное (решение 24.10). Публичные `fs.*` на этих файлах в папке любого модуля и на
файле главного ключа отказывают (решение 26.10): их читает и меняет только приватный контур `protected.*`.

Содержимое: весь словарь модуля — одно значение сериализации 078, затем конверт набора шифров 1
(`kernel.lib.cipher.suite`): снаружи не видно ни значений, ни имён. Источник правды — диск: каждое чтение читает
файл, кешей нет. Запись — под межпроцессным замком (`FileRangeMutex` по `settings.lock`; ОС отпускает его при смерти
держателя): прочитать текущую версию, изменить, проверить лимиты, запечатать свежими случайными байтами, положить
одним актом `protected.commit`. Поверх файла, который не читается ни в одной версии, не пишется никогда.

Главный ключ — 32 случайных байта; его запись — файл `protected_settings_key_path`, по умолчанию `local.bin` в папке
настроек пользователя (ядро без папки — рядом с `kernel_table.toml`); создаётся под своим замком при первой записи, если его нет и у модуля нет
файла хранилища. Сам ключ хранит хранилище ключей ОС (Windows — DPAPI, macOS — связка ключей, Linux — Secret
Service), а файл — блоб или имя элемента; нет хранилища или оно не отвечает — ключ лежит в файле как есть, с WARNING."""
import contextlib
import os

from kernel.acts import names as act_names
from kernel.launch_config import SYSTEM_ROOT
from kernel.lib import module_hash
from kernel.lib.cipher import suite
from kernel.acts.errors import ActRefusedRuntimeError
from kernel.modules.errors import (ProtectedSettingsCorruptedError, ProtectedSettingsKeyError,
                                   ProtectedSettingsLimitError)
from kernel.notifications import SEVERITY_CRITICAL, SEVERITY_ERROR, SEVERITY_INFO, SEVERITY_WARNING
from kernel.serialization import (SerializationError, kernel_deserialize_value_non_atomic,
                                  kernel_serialize_value_non_atomic)
from sync.atomic import Atomic

STORE_FILE = module_hash.PROTECTED_STORE_FILE
LOCK_FILE = module_hash.PROTECTED_LOCK_FILE
is_store_file_name = module_hash.is_protected_store_file
KEY_FILE = 'local.bin'
KEY_LOCK_SUFFIX = '.lock'
#: Временный файл записи ключа (тело акта `protected.key_write`: временный файл, сброс, подмена).
TMP_SUFFIX = '.tmp'
#: Запись файла ключа: сигнатура, версия, способ хранения, данные способа. Способ пишется при создании ключа, и
#: читается ключ тем же способом — без угадывания (черновик архитектуры §7).
KEY_MAGIC = suite.MAGIC
KEY_VERSION = 1
KEY_HEADER_BYTES = len(KEY_MAGIC) + 2
#: Ключ как есть (запасной путь: хранилища ключей ОС нет) — данные: 32 байта ключа.
KEY_PLAIN = 0
#: Windows, DPAPI учётной записи — данные: блоб DPAPI с ключом.
KEY_DPAPI = 1
#: macOS, связка ключей — данные: имя учётной записи элемента (ASCII).
KEY_KEYCHAIN = 2
#: Linux, Secret Service — данные: значение атрибута `id` элемента (ASCII).
KEY_SECRET_SERVICE = 3
KEY_METHODS = (KEY_PLAIN, KEY_DPAPI, KEY_KEYCHAIN, KEY_SECRET_SERVICE)
#: Имя службы элемента в связке ключей и атрибут `application` в Secret Service — нейтральное (решение 24.10).
KEYSTORE_SERVICE = 'settings-key'
KEYSTORE_LABEL = 'settings key'
#: Способ по ОС (`sys.platform`: система); иной ОС — сразу запасной путь.
_OS_METHODS = {'Windows': KEY_DPAPI, 'Darwin': KEY_KEYCHAIN, 'Linux': KEY_SECRET_SERVICE}


def check_path(path, max_chars):
    """Путь значения — непустой кортеж непустых строк не длиннее `max_chars`."""
    if not isinstance(path, tuple) or not path:
        raise TypeError(f'путь защищённой настройки — непустой кортеж строк, получено {path!r}')
    for part in path:
        if not isinstance(part, str):
            raise TypeError(f'часть пути защищённой настройки — строка, получено {type(part).__name__}')
        if not part:
            raise ValueError('часть пути защищённой настройки — непустая строка')
        if len(part) > max_chars:
            raise ProtectedSettingsLimitError(f'имя «{part[:16]}…» длиннее {max_chars} символов '
                                              f'(protected_settings_max_name_chars)')
    return path


def _depth(value):
    if isinstance(value, dict):
        return 1 + max((_depth(item) for item in value.values()), default=0)
    return 0


def _nodes(value):
    if isinstance(value, dict):
        return len(value) + sum(_nodes(item) for item in value.values())
    return 0


def _check_names(value, max_chars):
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str) or not key:
                raise TypeError('ключ словаря защищённой настройки — непустая строка')
            if len(key) > max_chars:
                raise ProtectedSettingsLimitError(f'имя «{key[:16]}…» длиннее {max_chars} символов '
                                                  f'(protected_settings_max_name_chars)')
            _check_names(item, max_chars)


def check_sync_value(value, settings):
    """Синхронные двери — только для мелочи: строка не длиннее `…_sync_value_chars` или байты не длиннее
    `…_sync_value_bytes`; иное — отказ с подсказкой «зовите `_async`»."""
    if isinstance(value, str) and len(value) <= settings.protected_settings_sync_value_chars:
        return value
    if isinstance(value, bytes) and len(value) <= settings.protected_settings_sync_value_bytes:
        return value
    raise ProtectedSettingsLimitError(
        f'синхронная дверь защищённых настроек — для строки до {settings.protected_settings_sync_value_chars} '
        f'символов или байт до {settings.protected_settings_sync_value_bytes}; получено {type(value).__name__} — '
        f'зовите двери _async')


class ProtectedStore:
    """Хранилище защищённых настроек модулей одного процесса. Транспорт — синхронные приватные акты `protected.*`;
    асинхронные двери менеджера исполняют этот же код шагом в пуле слоя: логика одна (DRY), а ожидание замка записи
    никогда не идёт в потоке цикла."""

    def __init__(self, kernel, notify):
        self._kernel = kernel
        self._notify = notify
        #: Потеря ключа объявляется один раз на процесс (CRITICAL), дальше — только отказы вызывающим.
        self._key_lost_reported = Atomic(0)
        #: Объекты приватных актов `protected.*` — берутся при старте менеджера модулей от имени ядра (как у менеджера
        #: блоков): от имени модуля приватный акт не находится по построению.
        self._acts = {}
        #: Способ хранения нового ключа по ОС (`bind_acts`); запасной путь объявляется один раз на процесс.
        self._os_method = KEY_PLAIN
        self._unprotected_reported = Atomic(0)

    def bind_acts(self, acts):
        self._acts = {name: acts.kernel_get_act_atomic(name)
                      for name in act_names.PROTECTED_SYNC_ACT_NAMES + act_names.PROTECTED_LOCK_ACT_NAMES
                      + act_names.PROTECTED_KEYSTORE_ACT_NAMES}
        system = acts.kernel_get_act_atomic(act_names.PLATFORM_ACT_NAME).run().value.system
        self._os_method = _OS_METHODS.get(system, KEY_PLAIN)

    @property
    def _settings(self):
        return self._kernel.settings

    def _act(self, name):
        return self._acts[name]

    def key_path(self):
        """Файл главного ключа: настройка `protected_settings_key_path`; иначе `local.bin` в папке настроек пользователя
        (ТЗ `TZ_kernel_settings_storage_and_timers` §1); у ядра без папки — рядом с `kernel_table.toml`, как прежде."""
        configured = self._settings.protected_settings_key_path
        if configured is not None:
            return configured
        launch = self._kernel.launch_configuration
        if launch is not None and launch.settings_dir is not None:
            return os.path.join(launch.settings_dir, KEY_FILE)
        table = launch.kernel_table_path if launch is not None else None
        return os.path.join(os.path.dirname(table) if table else SYSTEM_ROOT, KEY_FILE)

    def _ensure_folder(self, folder):
        """Папка хранилища в папке настроек пользователя создаётся при первой записи (чтение папок не создаёт)."""
        acts = self._kernel.acts
        if folder and not acts.kernel_get_act_atomic(act_names.FS_FILE_EXISTS_ACT_NAME).run(folder).value:
            acts.kernel_get_act_atomic(act_names.FS_DIR_CREATE_ACT_NAME).run(folder, True)

    # --- замки ---

    @contextlib.contextmanager
    def _locked(self, path):
        """Замок записи по файлу замков `path` — приватными актами (файловый замок — внешний мир): взять с ожиданием
        не дольше `protected_settings_lock_deadline_sec`, отпустить тем же потоком."""
        talon = self._act(act_names.PROTECTED_LOCK_ACT_NAME).run(
            path, self._settings.protected_settings_lock_deadline_sec).value
        try:
            yield
        finally:
            self._act(act_names.PROTECTED_UNLOCK_ACT_NAME).run(talon)

    # --- ключ ---

    def _read_key(self):
        """Главный ключ или `None` — файла ключа нет. Ключ не раскрывается (формат, чужая учётная запись, хранилище
        ОС недоступно или элемент пропал) — `ProtectedSettingsKeyError`: новый ключ поверх не создаётся."""
        path = self.key_path()
        data = self._act(act_names.PROTECTED_KEY_READ_ACT_NAME).run(path).value
        if data is None:
            return None
        if (len(data) < KEY_HEADER_BYTES or data[:len(KEY_MAGIC)] != KEY_MAGIC or data[len(KEY_MAGIC)] != KEY_VERSION
                or data[len(KEY_MAGIC) + 1] not in KEY_METHODS):
            raise self._key_unreadable(path, 'формат файла')
        method, payload = data[len(KEY_MAGIC) + 1], data[KEY_HEADER_BYTES:]
        try:
            if method == KEY_PLAIN:
                key = payload
            elif method == KEY_DPAPI:
                key = self._act(act_names.PROTECTED_DPAPI_UNPROTECT_ACT_NAME).run(payload).value
            elif method == KEY_KEYCHAIN:
                key = self._act(act_names.PROTECTED_KEYCHAIN_LOAD_ACT_NAME).run(
                    KEYSTORE_SERVICE, payload.decode('ascii')).value
            else:
                key = self._act(act_names.PROTECTED_SECRET_SERVICE_LOAD_ACT_NAME).run(
                    self._attributes(payload.decode('ascii'))).value
        except (ActRefusedRuntimeError, UnicodeDecodeError) as error:
            raise self._key_unreadable(path, str(error)) from None
        if key is None or len(key) != suite.MASTER_BYTES:
            raise self._key_unreadable(path, 'в хранилище ключей ОС нет элемента ключа или он не того размера')
        return key

    @staticmethod
    def _key_unreadable(path, reason):
        return ProtectedSettingsKeyError(f'главный ключ защищённых настроек ({path}) не раскрывается: {reason}; новый '
                                         f'ключ поверх не создаётся, защищённые настройки модулей недоступны')

    @staticmethod
    def _attributes(item_id):
        return {'application': KEYSTORE_SERVICE, 'id': item_id}

    def _seal_key(self, key):
        """Запись файла ключа: хранилищем ключей ОС, где оно есть и отвечает; иначе — ключ как есть с WARNING раз
        на процесс."""
        method = self._os_method
        try:
            if method == KEY_DPAPI:
                return KEY_DPAPI, self._act(act_names.PROTECTED_DPAPI_PROTECT_ACT_NAME).run(key).value
            if method in (KEY_KEYCHAIN, KEY_SECRET_SERVICE):
                item_id = self._kernel.kernel_random_bytes_atomic(16).hex()
                if method == KEY_KEYCHAIN:
                    self._act(act_names.PROTECTED_KEYCHAIN_STORE_ACT_NAME).run(KEYSTORE_SERVICE, item_id, key)
                else:
                    self._act(act_names.PROTECTED_SECRET_SERVICE_STORE_ACT_NAME).run(
                        KEYSTORE_LABEL, self._attributes(item_id), key)
                return method, item_id.encode('ascii')
        except ActRefusedRuntimeError as error:
            reason = str(error)
        else:
            reason = 'на этой ОС хранилища ключей нет'
        if self._unprotected_reported.increment() == 0:
            self._notify(SEVERITY_WARNING, 'modules.protected_settings_key_unprotected',
                         f'главный ключ защищённых настроек лежит файлом без защиты ОС: {reason}')
        return KEY_PLAIN, key

    def _key_lost(self, module):
        if self._key_lost_reported.increment() == 0:
            self._notify(SEVERITY_CRITICAL, 'modules.protected_settings_key_lost',
                         'файла главного ключа нет, а файлы защищённых настроек модулей есть: новый ключ поверх не '
                         'создаётся; выход — сброс защищённых настроек модуля')
        return ProtectedSettingsKeyError(f'защищённые настройки модуля «{module}»: главный ключ потерян — файл не '
                                         f'читается и не перезаписывается; выход — сброс')

    def _create_key(self):
        """Создать главный ключ под его замком: другой процесс мог создать ключ, пока ждали замок, — тогда берётся его."""
        path = self.key_path()
        self._ensure_folder(os.path.dirname(path))
        with self._locked(path + KEY_LOCK_SUFFIX):
            key = self._read_key()
            if key is None:
                key = self._kernel.kernel_random_bytes_atomic(suite.MASTER_BYTES)
                method, payload = self._seal_key(key)
                self._act(act_names.PROTECTED_KEY_WRITE_ACT_NAME).run(
                    path, KEY_MAGIC + bytes((KEY_VERSION, method)) + payload)
                self._notify(SEVERITY_INFO, 'modules.protected_settings_key_created',
                             f'создан главный ключ защищённых настроек (способ {method}: '
                             f'{"файлом" if method == KEY_PLAIN else "хранилищем ключей ОС"})')
            return key

    # --- чтение ---

    def _open(self, module, key, sealed, folder):
        """Расшифровать текущую версию, при порче — свежее годное поколение (ERROR); годной нет — отказ."""
        try:
            return kernel_deserialize_value_non_atomic(suite.open_sealed(key, sealed)), False
        except (suite.CipherFormatError, suite.CipherIntegrityError, SerializationError):
            pass
        path = os.path.join(folder, STORE_FILE)
        read_generation = self._act(act_names.PROTECTED_READ_GENERATION_ACT_NAME)
        for n in range(1, self._settings.protected_settings_generations + 1):
            older = read_generation.run(path, n).value
            if older is None:
                continue
            try:
                value = kernel_deserialize_value_non_atomic(suite.open_sealed(key, older))
            except (suite.CipherFormatError, suite.CipherIntegrityError, SerializationError):
                continue
            self._notify(SEVERITY_ERROR, 'modules.protected_settings_recovered',
                         f'защищённые настройки модуля «{module}»: текущая версия негодна, значение взято из поколения '
                         f'{n}; следующая запись восстановит файл')
            return value, True
        self._notify(SEVERITY_ERROR, 'modules.protected_settings_corrupted',
                     f'защищённые настройки модуля «{module}»: ни одна версия не читается; запись поверх запрещена, '
                     f'выход — сброс')
        raise ProtectedSettingsCorruptedError(f'защищённые настройки модуля «{module}» не читаются ни в одной версии '
                                              f'(испорчены или ключ не тот); выход — сброс')

    def load(self, module, folder, *, sync):
        """Словарь модуля целиком (пустой — файла нет)."""
        sealed = self._act(act_names.PROTECTED_READ_ACT_NAME).run(os.path.join(folder, STORE_FILE)).value
        if sealed is None:
            return {}
        self._check_sync_file(sealed, sync)
        key = self._read_key()
        if key is None:
            raise self._key_lost(module)
        return self._open(module, key, sealed, folder)[0]

    def _check_sync_file(self, sealed, sync):
        limit = self._settings.protected_settings_sync_file_bytes
        if sync and len(sealed) > limit:
            raise ProtectedSettingsLimitError(f'файл защищённых настроек — {len(sealed)} байт, синхронные двери — до '
                                              f'{limit} (protected_settings_sync_file_bytes): зовите двери _async')

    # --- запись ---

    def update(self, module, folder, change, *, sync):
        """Изменить словарь модуля под замком записи: `change(словарь) → (новый словарь, результат)`; тот же объект
        словаря — изменений нет, файл не переписывается. Возврат — результат `change`."""
        settings = self._settings
        path = os.path.join(folder, STORE_FILE)
        self._ensure_folder(folder)
        with self._locked(os.path.join(folder, LOCK_FILE)):
            sealed = self._act(act_names.PROTECTED_READ_ACT_NAME).run(path).value
            if sealed is None:
                current, key = {}, None
            else:
                self._check_sync_file(sealed, sync)
                key = self._read_key()
                if key is None:
                    raise self._key_lost(module)
                current = self._open(module, key, sealed, folder)[0]
            updated, result = change(current)
            if updated is current:
                return result                            # ничего не изменилось — файл не переписывается
            self._check_shape(updated)
            plain = kernel_serialize_value_non_atomic(updated)
            if len(plain) > settings.protected_settings_max_file_bytes:
                raise ProtectedSettingsLimitError(
                    f'защищённые настройки модуля «{module}» — {len(plain)} байт, предел '
                    f'{settings.protected_settings_max_file_bytes} (protected_settings_max_file_bytes)')
            if key is None:
                key = self._read_key() or self._create_key()
            fresh = self._kernel.kernel_random_bytes_atomic(suite.FRESH_BYTES)
            self._act(act_names.PROTECTED_COMMIT_ACT_NAME).run(path, suite.seal(key, plain, fresh),
                                                               settings.protected_settings_generations)
            return result

    def reset(self, module, folder):
        with self._locked(os.path.join(folder, LOCK_FILE)):
            removed = self._act(act_names.PROTECTED_RESET_ACT_NAME).run(os.path.join(folder, STORE_FILE)).value
        if removed:
            self._notify(SEVERITY_WARNING, 'modules.protected_settings_reset',
                         f'модуль «{module}» сбросил свои защищённые настройки')
        return removed

    def _check_shape(self, value):
        settings = self._settings
        _check_names(value, settings.protected_settings_max_name_chars)
        if _depth(value) > settings.protected_settings_max_depth:
            raise ProtectedSettingsLimitError(f'вложенность защищённых настроек глубже '
                                              f'{settings.protected_settings_max_depth} (protected_settings_max_depth)')
        if _nodes(value) > settings.protected_settings_max_keys:
            raise ProtectedSettingsLimitError(f'узлов защищённых настроек больше {settings.protected_settings_max_keys} '
                                              f'(protected_settings_max_keys)')


# --- операции над словарём (чистые: копия по пути, без побочек) ---

def get_at(tree, path):
    node = tree
    for part in path:
        if not isinstance(node, dict) or part not in node:
            return False, None
        node = node[part]
    return True, node


def set_at(tree, path, value):
    """Новый словарь с `value` по пути (промежуточные узлы создаются; не-словарь на пути — заменяется словарём)."""
    updated = dict(tree)
    node = updated
    for part in path[:-1]:
        child = node.get(part)
        child = dict(child) if isinstance(child, dict) else {}
        node[part] = child
        node = child
    node[path[-1]] = value
    return updated


def delete_at(tree, path):
    """`(новый словарь, было ли)`; не было — тот же объект."""
    found, _value = get_at(tree, path)
    if not found:
        return tree, False
    updated = dict(tree)
    node = updated
    for part in path[:-1]:
        child = dict(node[part])
        node[part] = child
        node = child
    del node[path[-1]]
    return updated, True


def names_at(tree, path):
    found, node = get_at(tree, path) if path else (True, tree)
    if not found or not isinstance(node, dict):
        return ()
    return tuple(sorted(node))
