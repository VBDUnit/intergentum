# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Имена встроенных актов ядра (041_builtin) — одно публичное объявление (вердикт архитектора по A-04 второго ревью):
на него ссылаются и тела (`kernel/acts/builtin/*`, регистрируя акты), и ядро (менеджеры, дверь `system_acts`). Ядро не
импортирует пакет тел ради имени, а тело не знает, кто его зовёт. Модуль — лист: ни одного импорта из ядра.
"""

#: Окончание имени асинхронного двойника синхронного встроенного акта (`proc.kill` → `proc.kill_async`).
ASYNC_TWIN_SUFFIX = '_async'


def async_twin(name):
    """Имя асинхронного двойника синхронного встроенного акта — одно правило на регистрацию и на вызывающих."""
    return name + ASYNC_TWIN_SUFFIX


# --- домен `sys`: само ядро узнаёт время, случайность, pid и окружение только этими актами ---
#: монотонные секунды — ими сторож честности замеряет атомарные акты.
CLOCK_ACT_NAME = 'sys.time.monotonic'
#: секунды эпохи по стенным часам.
WALL_CLOCK_ACT_NAME = 'sys.time.now'
#: рабочие секунды процесса — монотонные без времени, проведённого на паузе мира (ТЗ 1.15з §2.2): ими меряются
#: сроки работы мира (дедлайн цепочки эффекторов, простой аренды воркера).
WORK_CLOCK_ACT_NAME = 'sys.time.work'
#: местное время кортежем — источник `system_acts.local_datetime`.
LOCAL_TIME_ACT_NAME = 'sys.time.local'
#: случайные байты — зерно генератора ядра, один раз за жизнь процесса.
ENTROPY_ACT_NAME = 'sys.random.bytes'
#: идентификатор процесса.
PID_ACT_NAME = 'sys.pid'
#: Жив ли процесс с таким pid (зомби — мёртв): вопрос мира примитивов слоя (`sync/world.py`).
PROCESS_ALIVE_ACT_NAME = 'sys.process.alive'
#: Жетон старта процесса (целое в единицах ОС) или None — отличает переиспользованный pid от прежнего процесса.
PROCESS_START_TOKEN_ACT_NAME = 'sys.process.start_token'
#: Перечень процессов машины (ТЗ 1.15 §2.6): pid и имя всегда; `parent`, `path` — по запросу полями.
PROCESS_LIST_ACT_NAME = 'sys.process.list'
#: имя хоста.
HOSTNAME_ACT_NAME = 'sys.hostname'
#: переменная окружения.
ENV_GET_ACT_NAME = 'sys.env.get'
#: текст локали ОС — язык системы при `kernel_language = "auto"`.
LOCALE_ACT_NAME = 'sys.locale'
#: число процессоров.
CPU_COUNT_ACT_NAME = 'sys.cpu_count'
#: система, релиз, машина, версия python — регистр путей у менеджера блоков.
PLATFORM_ACT_NAME = 'sys.platform'
#: путь интерпретатора текущего процесса — запуск процессов-воркеров тем же интерпретатором (заход 1.11в).
EXECUTABLE_ACT_NAME = 'sys.executable'
#: ОЗУ машины — цели менеджера блоков.
MEMORY_ACT_NAME = 'sys.memory.info'
#: паспорт текущей машины и его хеш — хеш в каждом кадре снимка (ТЗ 1.15ж, пакет 6.1).
MACHINE_PASSPORT_ACT_NAME = 'sys.machine.passport'

# --- домен `fs`: файлы и папки (публичные; модуль работы с файлами затеняет их целиком) ---
FS_BINARY_APPEND_ACT_NAME = 'fs.binary.append'
FS_BINARY_CHECK_FILLED_ACT_NAME = 'fs.binary.check_filled'
FS_BINARY_HASH_ACT_NAME = 'fs.binary.hash'
FS_BINARY_PATCH_ACT_NAME = 'fs.binary.patch'
FS_BINARY_PROBE_ACT_NAME = 'fs.binary.probe'
FS_BINARY_READ_ACT_NAME = 'fs.binary.read'
FS_BINARY_READ_PROTECTED_ACT_NAME = 'fs.binary.read_protected'
FS_BINARY_SCAN_SIGNATURE_ACT_NAME = 'fs.binary.scan_signature'
FS_BINARY_STREAM_READ_BEGIN_ACT_NAME = 'fs.binary.stream_read.begin'
FS_BINARY_STREAM_READ_FINISH_ACT_NAME = 'fs.binary.stream_read.finish'
FS_BINARY_STREAM_READ_NEXT_ACT_NAME = 'fs.binary.stream_read.next'
FS_BINARY_STREAM_WRITE_BEGIN_ACT_NAME = 'fs.binary.stream_write.begin'
FS_BINARY_STREAM_WRITE_FINISH_ACT_NAME = 'fs.binary.stream_write.finish'
FS_BINARY_STREAM_WRITE_NEXT_ACT_NAME = 'fs.binary.stream_write.next'
FS_BINARY_WRITE_ACT_NAME = 'fs.binary.write'
FS_DIR_CREATE_ACT_NAME = 'fs.dir.create'
FS_DIR_DELETE_ACT_NAME = 'fs.dir.delete'
FS_DIR_LIST_ACT_NAME = 'fs.dir.list'
FS_DRIVE_LIST_ACT_NAME = 'fs.drive.list'
FS_FILE_APPEND_ACT_NAME = 'fs.file.append'
FS_FILE_DELETE_ACT_NAME = 'fs.file.delete'
FS_FILE_EXISTS_ACT_NAME = 'fs.file.exists'
FS_FILE_INFO_ACT_NAME = 'fs.file.info'
FS_FILE_LINK_INFO_ACT_NAME = 'fs.file.link_info'
FS_FILE_READ_ACT_NAME = 'fs.file.read'
FS_FILE_RENAME_ACT_NAME = 'fs.file.rename'
FS_FILE_SESSION_CLOSE_ACT_NAME = 'fs.file.session.close'
FS_FILE_SESSION_FLUSH_ACT_NAME = 'fs.file.session.flush'
FS_FILE_SESSION_OPEN_ACT_NAME = 'fs.file.session.open'
FS_FILE_SESSION_READ_ACT_NAME = 'fs.file.session.read'
FS_FILE_SESSION_SEEK_ACT_NAME = 'fs.file.session.seek'
FS_FILE_SESSION_TELL_ACT_NAME = 'fs.file.session.tell'
FS_FILE_SESSION_TRUNCATE_ACT_NAME = 'fs.file.session.truncate'
FS_FILE_SESSION_WRITE_ACT_NAME = 'fs.file.session.write'
FS_FILE_WRITE_ACT_NAME = 'fs.file.write'
#: Акты домена `fs` в алфавитном порядке — без семейств `fs.tree` и `fs.watch` (ниже, своими перечнями): их
#: модуль файлов затеняет отдельно (часть 2 ТЗ `TZ_kernel_fs_watcher`).
FS_ACT_NAMES = (FS_BINARY_APPEND_ACT_NAME, FS_BINARY_CHECK_FILLED_ACT_NAME, FS_BINARY_HASH_ACT_NAME, FS_BINARY_PATCH_ACT_NAME, FS_BINARY_PROBE_ACT_NAME, FS_BINARY_READ_ACT_NAME, FS_BINARY_READ_PROTECTED_ACT_NAME, FS_BINARY_SCAN_SIGNATURE_ACT_NAME, FS_BINARY_STREAM_READ_BEGIN_ACT_NAME, FS_BINARY_STREAM_READ_FINISH_ACT_NAME, FS_BINARY_STREAM_READ_NEXT_ACT_NAME, FS_BINARY_STREAM_WRITE_BEGIN_ACT_NAME, FS_BINARY_STREAM_WRITE_FINISH_ACT_NAME, FS_BINARY_STREAM_WRITE_NEXT_ACT_NAME, FS_BINARY_WRITE_ACT_NAME, FS_DIR_CREATE_ACT_NAME, FS_DIR_DELETE_ACT_NAME, FS_DIR_LIST_ACT_NAME, FS_DRIVE_LIST_ACT_NAME, FS_FILE_APPEND_ACT_NAME, FS_FILE_DELETE_ACT_NAME, FS_FILE_EXISTS_ACT_NAME, FS_FILE_INFO_ACT_NAME, FS_FILE_LINK_INFO_ACT_NAME, FS_FILE_READ_ACT_NAME, FS_FILE_RENAME_ACT_NAME, FS_FILE_SESSION_CLOSE_ACT_NAME, FS_FILE_SESSION_FLUSH_ACT_NAME, FS_FILE_SESSION_OPEN_ACT_NAME, FS_FILE_SESSION_READ_ACT_NAME, FS_FILE_SESSION_SEEK_ACT_NAME, FS_FILE_SESSION_TELL_ACT_NAME, FS_FILE_SESSION_TRUNCATE_ACT_NAME, FS_FILE_SESSION_WRITE_ACT_NAME, FS_FILE_WRITE_ACT_NAME)

#: Обход дерева пачками (решение владельца 24.10, ТЗ `TZ_kernel_fs_watcher` §1.1): сессия begin / next / finish.
FS_TREE_BEGIN_ACT_NAME = 'fs.tree.begin'
FS_TREE_NEXT_ACT_NAME = 'fs.tree.next'
FS_TREE_FINISH_ACT_NAME = 'fs.tree.finish'
FS_TREE_ACT_NAMES = (FS_TREE_BEGIN_ACT_NAME, FS_TREE_NEXT_ACT_NAME, FS_TREE_FINISH_ACT_NAME)
#: Публичное наблюдение за изменениями (ТЗ `TZ_kernel_fs_watcher` §1.2): один путь — одно наблюдение. Приватный
#: двойник ядра — домен `watch` ниже: внутренностям ядра нельзя идти через затенение модуля.
FS_WATCH_BEGIN_ACT_NAME = 'fs.watch.begin'
FS_WATCH_NEXT_ACT_NAME = 'fs.watch.next'
FS_WATCH_FINISH_ACT_NAME = 'fs.watch.finish'
FS_WATCH_ACT_NAMES = (FS_WATCH_BEGIN_ACT_NAME, FS_WATCH_NEXT_ACT_NAME, FS_WATCH_FINISH_ACT_NAME)

# --- домен `block`: файлы менеджера блоков (своп, ссылки, наблюдение) ---
BLOCK_STAT_ACT_NAME = 'block.stat'
BLOCK_READ_BEGIN_ACT_NAME = 'block.read.begin'
BLOCK_READ_NEXT_ACT_NAME = 'block.read.next'
BLOCK_READ_FINISH_ACT_NAME = 'block.read.finish'
BLOCK_WRITE_BEGIN_ACT_NAME = 'block.write.begin'
BLOCK_WRITE_NEXT_ACT_NAME = 'block.write.next'
BLOCK_WRITE_FINISH_ACT_NAME = 'block.write.finish'
BLOCK_WARM_ACT_NAME = 'block.warm'
BLOCK_LINK_ACT_NAME = 'block.link'
BLOCK_UNLINK_ACT_NAME = 'block.unlink'
BLOCK_DELETE_ACT_NAME = 'block.delete'
#: Все акты домена в порядке регистрации — менеджер блоков берёт их пачкой при старте.
BLOCK_ACT_NAMES = (BLOCK_STAT_ACT_NAME, BLOCK_READ_BEGIN_ACT_NAME, BLOCK_READ_NEXT_ACT_NAME, BLOCK_READ_FINISH_ACT_NAME, BLOCK_WRITE_BEGIN_ACT_NAME, BLOCK_WRITE_NEXT_ACT_NAME, BLOCK_WRITE_FINISH_ACT_NAME, BLOCK_WARM_ACT_NAME, BLOCK_LINK_ACT_NAME, BLOCK_UNLINK_ACT_NAME, BLOCK_DELETE_ACT_NAME)

# --- домен `protected`: файлы защищённых настроек модулей (приватные; ТЗ `TZ_kernel_protected_settings` §2.4) ---
PROTECTED_READ_ACT_NAME = 'protected.read'
PROTECTED_READ_GENERATION_ACT_NAME = 'protected.read_generation'
PROTECTED_COMMIT_ACT_NAME = 'protected.commit'
PROTECTED_RESET_ACT_NAME = 'protected.reset'
PROTECTED_KEY_READ_ACT_NAME = 'protected.key_read'
PROTECTED_KEY_WRITE_ACT_NAME = 'protected.key_write'
#: Синхронные акты домена; у каждого — асинхронный близнец с окончанием `_async` (как у `fs.*`).
PROTECTED_SYNC_ACT_NAMES = (PROTECTED_READ_ACT_NAME, PROTECTED_READ_GENERATION_ACT_NAME, PROTECTED_COMMIT_ACT_NAME,
                            PROTECTED_RESET_ACT_NAME, PROTECTED_KEY_READ_ACT_NAME, PROTECTED_KEY_WRITE_ACT_NAME)
#: Замок записи хранилища (межпроцессный файловый замок под талоном): только синхронные — его берут и отпускают в
#: одном потоке, шагом записи в пуле слоя у асинхронных дверей.
PROTECTED_LOCK_ACT_NAME = 'protected.lock'
PROTECTED_UNLOCK_ACT_NAME = 'protected.unlock'
PROTECTED_LOCK_ACT_NAMES = (PROTECTED_LOCK_ACT_NAME, PROTECTED_UNLOCK_ACT_NAME)
#: Хранилища ключей ОС для главного ключа (решение архитектора 24.10: все три ОС); только синхронные — их зовёт шаг
#: записи или чтения хранилища, у асинхронных дверей он уже в пуле слоя.
PROTECTED_DPAPI_PROTECT_ACT_NAME = 'protected.keystore.dpapi.protect'
PROTECTED_DPAPI_UNPROTECT_ACT_NAME = 'protected.keystore.dpapi.unprotect'
PROTECTED_KEYCHAIN_STORE_ACT_NAME = 'protected.keystore.keychain.store'
PROTECTED_KEYCHAIN_LOAD_ACT_NAME = 'protected.keystore.keychain.load'
PROTECTED_KEYCHAIN_REMOVE_ACT_NAME = 'protected.keystore.keychain.remove'
PROTECTED_SECRET_SERVICE_STORE_ACT_NAME = 'protected.keystore.secret_service.store'
PROTECTED_SECRET_SERVICE_LOAD_ACT_NAME = 'protected.keystore.secret_service.load'
PROTECTED_SECRET_SERVICE_REMOVE_ACT_NAME = 'protected.keystore.secret_service.remove'
PROTECTED_KEYSTORE_ACT_NAMES = (PROTECTED_DPAPI_PROTECT_ACT_NAME, PROTECTED_DPAPI_UNPROTECT_ACT_NAME,
                                PROTECTED_KEYCHAIN_STORE_ACT_NAME, PROTECTED_KEYCHAIN_LOAD_ACT_NAME,
                                PROTECTED_KEYCHAIN_REMOVE_ACT_NAME, PROTECTED_SECRET_SERVICE_STORE_ACT_NAME,
                                PROTECTED_SECRET_SERVICE_LOAD_ACT_NAME, PROTECTED_SECRET_SERVICE_REMOVE_ACT_NAME)
PROTECTED_ACT_NAMES = (PROTECTED_SYNC_ACT_NAMES + tuple(f'{name}_async' for name in PROTECTED_SYNC_ACT_NAMES)
                       + PROTECTED_LOCK_ACT_NAMES + PROTECTED_KEYSTORE_ACT_NAMES)

# --- домен `watch`: наблюдение за файлами ОС (приватные; менеджер блоков и наблюдатель настроек менеджера модулей) ---
WATCH_BEGIN_ACT_NAME = 'watch.begin'
WATCH_ADD_ACT_NAME = 'watch.add'
WATCH_REMOVE_ACT_NAME = 'watch.remove'
WATCH_NEXT_ACT_NAME = 'watch.next'
WATCH_FINISH_ACT_NAME = 'watch.finish'
#: Отпечаток пути `FileStamp | None` — атомарный: им обёртка файловых актов ядра снимает состояние до и после записи
#: (учёт эха наблюдателя ФС, ТЗ `TZ_kernel_fs_watcher` §1.3), а наблюдатель — по сигналу ОС.
WATCH_STAMP_ACT_NAME = 'watch.stamp'
#: Все акты домена в порядке регистрации — потребители берут их пачкой при старте (приватные видны только ядру).
WATCH_ACT_NAMES = (WATCH_BEGIN_ACT_NAME, WATCH_ADD_ACT_NAME, WATCH_REMOVE_ACT_NAME, WATCH_NEXT_ACT_NAME,
                   WATCH_FINISH_ACT_NAME, WATCH_STAMP_ACT_NAME)

# --- домен `global`: сегмент глобальных переменных (акты публичные и служебные) ---
GLOBAL_VAR_OPEN_ACT_NAME = 'global.var.open'
GLOBAL_VAR_CLOSE_ACT_NAME = 'global.var.close'
GLOBAL_VAR_MAINTAIN_ACT_NAME = 'global.var.maintain'
GLOBAL_VAR_STATS_ACT_NAME = 'global.var.stats'
#: Слепок для зеркала: пары и поколение одним захватом (ТЗ 1.15ж, пакет 6.6).
GLOBAL_VAR_MIRROR_SNAPSHOT_ACT_NAME = 'global.var.mirror_snapshot'
GLOBAL_VAR_MIRROR_APPLY_ACT_NAME = 'global.var.mirror_apply'
#: Наблюдение паузы мира (ТЗ 1.15з §2.2): прочитать флаг своего хранилища и отметить переход в рабочих часах.
GLOBAL_VAR_PAUSE_OBSERVE_ACT_NAME = 'global.var.pause_observe'
GLOBAL_VAR_KERNEL_SET_ACT_NAME = 'global.var.kernel_set'
GLOBAL_VAR_GET_ACT_NAME = 'global.var.get'
GLOBAL_VAR_TRY_GET_ACT_NAME = 'global.var.try_get'
GLOBAL_VAR_SET_ACT_NAME = 'global.var.set'
GLOBAL_VAR_EXISTS_ACT_NAME = 'global.var.exists'
GLOBAL_VAR_DELETE_ACT_NAME = 'global.var.delete'
GLOBAL_VAR_KEYS_ACT_NAME = 'global.var.keys'
GLOBAL_VAR_PAIRS_ACT_NAME = 'global.var.pairs'
GLOBAL_VAR_INCREMENT_ACT_NAME = 'global.var.increment'
GLOBAL_VAR_DECREMENT_ACT_NAME = 'global.var.decrement'
GLOBAL_VAR_ADD_ACT_NAME = 'global.var.add'
GLOBAL_VAR_EXCHANGE_ACT_NAME = 'global.var.exchange'
GLOBAL_VAR_COMPARE_EXCHANGE_ACT_NAME = 'global.var.compare_exchange'
GLOBAL_VAR_READ_BATCH_ACT_NAME = 'global.var.read_batch'

# --- домен `proc`: дочерние процессы (публичные; ручки — талоны карантина) ---
PROC_SPAWN_ACT_NAME = 'proc.spawn'
PROC_ALIVE_ACT_NAME = 'proc.alive'
#: Асинхронный двойник `proc.alive` — единственный двойник, вписанный в каталог 041_builtin явно.
PROC_ALIVE_ASYNC_ACT_NAME = 'proc.alive_async'
PROC_WAIT_ACT_NAME = 'proc.wait'
PROC_KILL_ACT_NAME = 'proc.kill'
#: Управление процессом, которого система не запускала, — по ручке «pid + жетон старта» (письмо №4 пачки A).
PROC_TERMINATE_ACT_NAME = 'proc.terminate'
PROC_PRIORITY_ACT_NAME = 'proc.priority'
PROC_AFFINITY_ACT_NAME = 'proc.affinity'
#: Остановить контейнер у демона по имени (`<runtime> kill <имя>`; ТЗ 1.15ж, пакет 6.12; арх 030 §4.3).
PROC_CONTAINER_KILL_ACT_NAME = 'proc.container.kill'
#: Все акты домена `proc` (без двойников `_async`), порядок регистрации.
PROC_ACT_NAMES = (PROC_SPAWN_ACT_NAME, PROC_ALIVE_ACT_NAME, PROC_WAIT_ACT_NAME, PROC_KILL_ACT_NAME,
                  PROC_CONTAINER_KILL_ACT_NAME, PROC_TERMINATE_ACT_NAME, PROC_PRIORITY_ACT_NAME, PROC_AFFINITY_ACT_NAME)

# --- домен `stdio`: байтовые потоки дочерних процессов (потоки — талоны карантина из `proc.spawn`); собственные
#     байты процесса — домен `environment` ---
STDIO_READ_BEGIN_ACT_NAME = 'stdio.read.begin'
STDIO_READ_NEXT_ACT_NAME = 'stdio.read.next'
STDIO_READ_FINISH_ACT_NAME = 'stdio.read.finish'
STDIO_WRITE_ACT_NAME = 'stdio.write'
STDIO_CLOSE_ACT_NAME = 'stdio.close'
#: Синхронные двойники актов потоков — для собственных потоков канала мира (ТЗ 1.14 §1 п.7; записка
#: `design_process_rooms.md` §5): поток читателя и поток писателя живут без цикла событий.
STDIO_READ_BEGIN_SYNC_ACT_NAME = 'stdio.read.begin_sync'
STDIO_READ_NEXT_SYNC_ACT_NAME = 'stdio.read.next_sync'
STDIO_READ_FINISH_SYNC_ACT_NAME = 'stdio.read.finish_sync'
STDIO_WRITE_SYNC_ACT_NAME = 'stdio.write_sync'
# --- домен `environment`: байты внешней среды процесса — пара функций хозяина из параметров запуска ядра (записка
#     `design_bootstrap_and_run.md` §2.2); приватные: по ним идёт канал ядра вверх ---
ENVIRONMENT_READ_ACT_NAME = 'environment.read'
ENVIRONMENT_WRITE_ACT_NAME = 'environment.write'
ENVIRONMENT_CLOSE_WRITE_ACT_NAME = 'environment.close_write'
ENVIRONMENT_ACT_NAMES = (ENVIRONMENT_READ_ACT_NAME, ENVIRONMENT_WRITE_ACT_NAME, ENVIRONMENT_CLOSE_WRITE_ACT_NAME)
#: Ключ пары функций хозяина в карантине ядра: кладёт ядро до постройки канала вверх, берут тела актов `environment.*`.
ENVIRONMENT_KEY = 'kernel.environment'
#: Все акты домена `stdio` (без двойников `_async`), порядок регистрации.
STDIO_ACT_NAMES = (STDIO_READ_BEGIN_ACT_NAME, STDIO_READ_NEXT_ACT_NAME, STDIO_READ_FINISH_ACT_NAME,
                   STDIO_WRITE_ACT_NAME, STDIO_CLOSE_ACT_NAME)
