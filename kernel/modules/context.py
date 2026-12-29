# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`ModuleContext` — пропуск модуля (арх 040 §1.2–§1.3; навык `kernel` §7; ТЗ 1.13 §1 п.15–17, §2.1).

Держит непубличную ссылку на `Kernel`, неизменяемую идентичность (каноническое имя), флаг «жив» и журнал
регистраций. Все `kernel_*`-двери всех подсистем — явные делегаты, написанные руками, каждый под декоратором двери
своего класса (`kernel/modules/doors.py`): дверь проверяет «жив», ставит кадр `module_function` с именем модуля
(подстановка идентичности: тул модуля B, позванный из обработчика A, действует как B) и следит, что делегат зовёт
функцию ядра того же класса (`_atomic` → только `_atomic`); класс целиком проверяется при импорте
(`check_context_doors`) и линтером (`context_door_match`). Регистрирующие делегаты добавляют запись в журнал, снимающие — убирают; по журналу менеджер модулей
снимает остатки при выгрузке в обратном порядке. Полноту делегатов держит contract-тест: каждая дверь подсистем либо
здесь, либо в `KERNEL_ONLY_DOORS`; двери со своей формой (без имени модуля в аргументах) — в `CONTEXT_SHAPED_DOORS`.

Чего контекст не даёт: ссылку на `Kernel`, чужие контексты, операции от чужого имени. После выгрузки — погашен:
любой вызов, включая оповещение, — `ModuleContextDeadError` с именем модуля-зомби. Непередаваем: экземпляр среди
аргументов публичной функции отвергает менеджер модулей (`ModuleContextTransferError`).
"""
import functools

from kernel.entities.chunks import KEEP
from kernel.action_context import identity_of
from kernel.modules.doors import (async_door, atomic_door, check_context_doors, check_target, long_atomic_door,
                                  non_atomic_door)
from kernel.modules.errors import ModuleContextDeadError, ModuleUnloadingError
from kernel.rules.model import NOT_PROVIDED
from kernel.tools.model import RoomToolRootCreateParameters
from sync.busy_cell import BusyCell
from sync.collections_rw import ReadWriteList

#: Виды записей журнала регистраций (порядок снятия при выгрузке — обратный журналу).
JOURNAL_EVENT_KIND = 'event_kinds'
JOURNAL_ACT = 'acts'
JOURNAL_SHADOW = 'shadows'
JOURNAL_ASSERTION = 'assertions'
JOURNAL_EFFECTOR = 'effectors'
JOURNAL_PUBLIC_FUNCTION = 'public_functions'
JOURNAL_TOOL = 'tools'
JOURNAL_SUBSCRIPTION = 'subscriptions'
#: Захват канала процесса вверх (ТЗ 1.14 §1 п.3): владение — от init модуля до выгрузки, снимает ядро.
JOURNAL_STDIO_HANDLE = 'stdio_handle'
#: Контексты захвата снимков (ТЗ 1.15 §1 п.5): ключ — сам контекст; не освобождённый модулем снимает ядро.
JOURNAL_CAPTURE_CONTEXT = 'capture_contexts'
#: Жетон блокировки акта (ТЗ блокировки актов §4; прежде — рубильник запуска процессов, ТЗ 1.15ж M-04) — снимается
#: за модулем при выгрузке.
JOURNAL_ACT_BLOCK = 'act_blocks'
#: Удержание «не завершай Run» (записка `design_bootstrap_and_run.md` §2.4): ключ — номер удержания; не закрытое
#: модулем к выгрузке закрывает ядро.
JOURNAL_RUN_HOLD = 'run_holds'
#: Обработчики видов запросов между мирами (ТЗ 2.6, приложение 06b §2.4): ключ — вид «модуль.вид».
JOURNAL_REQUEST_HANDLER = 'request_handlers'
#: Наблюдатели файловой системы (ТЗ `TZ_kernel_fs_watcher` §1.4): ключ — номер наблюдателя; закрытый модулем
#: вычёркивается сам, не закрытый к выгрузке закрывает ядро.
JOURNAL_FS_WATCHER = 'fs_watchers'
JOURNAL_KINDS = (JOURNAL_EVENT_KIND, JOURNAL_ACT, JOURNAL_SHADOW, JOURNAL_ASSERTION, JOURNAL_EFFECTOR,
                 JOURNAL_PUBLIC_FUNCTION, JOURNAL_TOOL, JOURNAL_SUBSCRIPTION, JOURNAL_STDIO_HANDLE,
                 JOURNAL_CAPTURE_CONTEXT, JOURNAL_ACT_BLOCK, JOURNAL_RUN_HOLD, JOURNAL_REQUEST_HANDLER,
                 JOURNAL_FS_WATCHER)

#: Двери ядра, которых у контекста нет по построению: сигнал цикла от `main`, дверь загрузки, швы автоснятия и
#: внутренние операции менеджеров (ТЗ §1 п.16). Менеджер блоков — скрытая подсистема: наружу только двери без блока.
KERNEL_ONLY_DOORS = frozenset((
    'kernel_attach_event_loop_non_atomic', 'kernel_load_modules_non_atomic',
    # Защищённые настройки: вопрос «файл хранилища?» задаёт сама дверь проверки файловых актов (ТЗ
    # `TZ_kernel_protected_settings` §2.4) — модулю его задавать незачем, отдельной двери у контекста нет.
    'kernel_check_protected_file_atomic',
    # Двери метасловарей носителей (ТЗ 1.15и, пакет В): модуль меняет мету её методами, дверь зовёт сама мета.
    'kernel_change_activity_meta_atomic', 'kernel_change_free_message_meta_atomic', 'kernel_change_chunk_meta_atomic',
    'kernel_change_module_meta_atomic',
    # «Удалить, если сообщение не менялось» — дверь живого сообщения (`cas_remove_atomic`), по id модулю не дана (В3).
    'kernel_cas_remove_unchanged_message_atomic',
    'kernel_delete_all_acts_of_atomic', 'kernel_drop_quarantine_atomic', 'kernel_unshadow_all_of_atomic',
    'kernel_unblock_acts_of_atomic',
    'kernel_unsubscribe_all_of_atomic', 'kernel_delete_event_kinds_of_atomic',
    'kernel_delete_all_assertions_of_atomic', 'kernel_delete_all_tools_of_atomic',
    'kernel_stop_tool_executions_of_atomic', 'kernel_retire_tools_of_async', 'kernel_discard_tool_atomic',
    'kernel_delete_all_effectors_of_atomic', 'kernel_retire_effectors_of_async', 'kernel_discard_effector_atomic',
    'kernel_unregister_all_public_functions_of_atomic',
    'kernel_advance_world_epoch_atomic', 'kernel_configure_room_root_atomic', 'kernel_finish_activity_atomic',
    'kernel_place_message_atomic', 'kernel_delete_room_contents_atomic',
    'kernel_account_cold_read_atomic', 'kernel_adopt_block_atomic', 'kernel_commit_block_temperature_atomic',
    'kernel_create_block_from_bytes_atomic', 'kernel_create_block_from_file_async', 'kernel_decide_temperature_atomic',
    'kernel_detach_block_file_atomic', 'kernel_get_block_body_location_atomic', 'kernel_hold_block_file_atomic',
    'kernel_index_block_file_atomic', 'kernel_mark_block_corrupted_atomic', 'kernel_begin_block_read_atomic',
    'kernel_read_block_async', 'kernel_reclassify_block_atomic', 'kernel_register_cold_block_atomic',
    'kernel_register_link_block_atomic', 'kernel_release_block_file_atomic', 'kernel_request_temperature_async',
    'kernel_retire_file_atomic', 'kernel_take_deferred_files_atomic', 'kernel_try_read_block_atomic',
    # Тело у другого мира (ТЗ 1.15е §2.8): источник окон даёт ядро (материализация снимка), модулю его не отдать.
    'kernel_create_block_from_remote_async', 'kernel_register_remote_block_atomic',
    'kernel_create_binary_chunk_from_remote_async', 'kernel_create_binary_chunk_from_held_file_async',
    'kernel_broadcast_received_atomic', 'kernel_release_stdio_handle_of_atomic', 'kernel_request_async',
    # Шаг рассылки с ожиданием и зачистка обработчиков запросов при выгрузке (ТЗ 2.6, приложение 06b §2.3–2.4).
    'kernel_start_broadcast_atomic', 'kernel_unregister_request_handlers_of_atomic',
    'kernel_release_all_capture_contexts_of_atomic', 'kernel_close_fs_watcher_atomic',
    'kernel_close_all_fs_watchers_of_atomic', 'kernel_run_holds_of_atomic', 'kernel_set_main_room_atomic',
    'kernel_replace_mirror_feed_atomic', 'kernel_rebuild_room_mirror_long_atomic',
    # Коллекция каналов миров (ТЗ 1.15 §1 п.28): присоединяет и исключает только тело процессной комнаты (ядро).
    'kernel_attach_world_channel_atomic', 'kernel_detach_world_channel_atomic', 'kernel_send_globals_snapshot_atomic',
    'kernel_open_world_channel_non_atomic',
    'kernel_delete_room_if_exists_long_atomic',
    # Исполнительная фаза мирового лока для носителей операций других подсистем ядра (снимок под замером, 1.15ж 4.7).
    'kernel_run_under_world_lock_long_atomic',
    'kernel_get_feed_state_atomic', 'kernel_activities_exist_by_text_atomic',
    'kernel_set_room_shell_state_atomic',
    # Внутренние операции вливания снимка (1.15в; записка §8.7): зовёт только фаза вливания под замком.
    'kernel_pour_room_atomic', 'kernel_pour_activity_atomic', 'kernel_pour_message_atomic',
    'kernel_pour_message_content_atomic', 'kernel_pour_meta_atomic', 'kernel_pour_text_extension_atomic',
    'kernel_pour_returning_chunks_atomic',
    'kernel_clear_world_long_atomic',
    'kernel_mark_chunk_corrupted_atomic', 'kernel_restore_execution_atomic', 'kernel_get_all_activities_atomic',
    'kernel_find_message_anywhere_long_atomic', 'kernel_find_chunk_anywhere_long_atomic',
    # Запись в обход префиксного запрета — внутренний путь ядра (зеркалирование, пауза мира); модулю не отдаётся
    # (ТЗ 1.14 §1 п.17: канонический пользователь «bootstrap в контейнере» снят — зеркалит ядро).
    'kernel_set_global_variable_atomic',
    # Подмена живого объекта настроек — внутренний шаг `kernel_config_async` (ТЗ 1.15е-0 §3); сама ручка — внутренняя
    # у `KernelConfig`: модуль меняет настройки ядра той же дверью записи, что и настройки модулей (`target=None`; ТЗ
    # `TZ_kernel_settings_storage_and_timers` §2, решение архитектора 28.10, вопрос В9).
    'kernel_replace_settings_atomic', 'kernel_config_async',
    # Приёмники ловушек процесса — их вешает до-ядерный `main` (080 §2 п.3; заход 1.16), модулю не отдаются.
    'kernel_handle_uncaught_exception_non_atomic', 'kernel_handle_loop_exception_non_atomic',
))
#: Двери, у которых форма на контексте своя: имя модуля подставляет контекст, источник оповещения — идентичность,
#: прерывание ожидания снятия паузы — выгрузка самого модуля (ТЗ 1.15з, вердикт 5); доклад об ошибке — без виновника в
#: аргументах: виновник — сам модуль (080 §1: «поймал чужое исключение, доложил, продолжил»; заход 1.16); наблюдатель ФС
#: — вычёркивание из журнала при закрытии подставляет контекст (ТЗ `TZ_kernel_fs_watcher` §1.4).
CONTEXT_SHAPED_DOORS = frozenset(('kernel_notify_atomic', 'kernel_get_module_settings_atomic',
                                  'kernel_accept_module_settings_atomic',
                                  'kernel_register_public_function_atomic',
                                  'kernel_unregister_public_function_atomic', 'kernel_spawn_task_non_atomic',
                                  'kernel_wait_world_resumed_async', 'kernel_report_error_atomic',
                                  'kernel_report_error_non_atomic', 'kernel_create_fs_watcher_atomic',
                                  'kernel_get_protected_setting_non_atomic', 'kernel_set_protected_setting_non_atomic',
                                  'kernel_delete_protected_setting_non_atomic',
                                  'kernel_list_protected_settings_non_atomic', 'kernel_get_protected_setting_async',
                                  'kernel_set_protected_setting_async', 'kernel_delete_protected_setting_async',
                                  'kernel_list_protected_settings_async', 'kernel_reset_protected_settings_async',
                                  'kernel_get_settings_secret_non_atomic', 'kernel_get_settings_secret_async',
                                  'kernel_open_snapshot_read_async'))


def _registration(method):
    """Регистрирующий делегат: операция и запись журнала — внутри ячейки регистраций контекста; модуль выгружается —
    `ModuleUnloadingError` до операции (ТЗ 1.15ж, пакет 2.8: M-05)."""
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        if not self._registrations.try_enter():
            raise ModuleUnloadingError(f'модуль «{self._name}» выгружается: новых регистраций нет')
        try:
            return method(self, *args, **kwargs)
        finally:
            self._registrations.leave()
    return wrapper


class ModuleContext:
    """Пропуск модуля: идентичность, журнал регистраций, делегаты всех дверей ядра."""

    def __init__(self, kernel, manager, module_name):
        if not isinstance(module_name, str) or not module_name:
            raise ValueError('имя модуля контекста — непустая строка')
        self._kernel = kernel
        self._manager = manager
        self._name = module_name
        self._alive = True
        self._journal = ReadWriteList(f'modules.journal.{module_name}')
        #: Ячейка регистраций (ТЗ 1.15ж, пакет 2.8: M-05): регистрирующий делегат входит в неё на время «операция +
        #: запись журнала»; пометка «выгружается» закрывает её, и менеджер ждёт ушедших в окне, прежде чем снимать
        #: остатки — ни одной регистрации мимо журнала и ни одной после снятия остатков.
        self._registrations = BusyCell()

    @property
    def module_name(self):
        """Каноническое имя модуля-владельца (неизменяемо)."""
        return self._name

    @property
    def is_alive(self):
        return self._alive

    def __repr__(self):
        return f'ModuleContext({self._name!r}, {"жив" if self._alive else "погашен"})'

    # --- служебное (для менеджера модулей) ---

    def _kill(self):
        self._alive = False

    def _check_alive(self):
        if not self._alive:
            raise ModuleContextDeadError(f'контекст модуля «{self._name}» погашен: модуль выгружен, вызовы через '
                                         f'его контекст — ошибка (арх 040 §1.3)')

    def _invoke(self, fn, *args, **kwargs):
        """Вызов функции ядра из-за открытой двери: класс функции обязан совпасть с классом двери."""
        return check_target(fn)(*args, **kwargs)

    async def _invoke_async(self, fn, *args, **kwargs):
        return await check_target(fn)(*args, **kwargs)

    def _close_registrations(self):
        """Пометка «выгружается»: новых регистраций нет; ушедшие в операцию дописывают журнал (зовёт менеджер)."""
        self._registrations.retire()

    def _registrations_in_flight(self):
        return self._registrations.entries

    @staticmethod
    def _journal_key(key):
        # Имена — без регистра (M-06): регистрация «Leaky.Probe» и снятие «leaky.probe» — одна запись.
        return key.casefold() if isinstance(key, str) else key

    def _journal_add(self, kind, key):
        self._journal.append((kind, self._journal_key(key)))

    def _journal_drop(self, kind, key):
        key = self._journal_key(key)
        self._journal.remove_first_where(lambda item: item[0] == kind and item[1] == key)

    def _journal_has(self, kind, key):
        key = self._journal_key(key)
        return self._journal.index_where(lambda item: item[0] == kind and item[1] == key) >= 0

    def _journal_snapshot(self):
        """Снимок журнала в порядке регистрации (кортеж пар «вид, ключ»)."""
        return self._journal.snapshot()

    # --- своя форма: оповещения, настройки, публичные функции ---

    @atomic_door
    def kernel_report_error_atomic(self, error, kind, where=None):
        """Доклад об ошибке, пойманной модулем самим (080 §1), из-под замка: виновник — этот модуль, не аргумент."""
        return self._invoke(self._kernel.errors.kernel_report_error_atomic, error, kind, self._name, where)

    @non_atomic_door
    def kernel_report_error_non_atomic(self, error, kind, where=None):
        """Доклад об ошибке, пойманной модулем самим (080 §1), вне замка: виновник — этот модуль."""
        return self._invoke(self._kernel.errors.kernel_report_error_non_atomic, error, kind, self._name, where)

    @atomic_door
    def kernel_get_error_counters_atomic(self):
        return self._invoke(self._kernel.errors.kernel_get_error_counters_atomic)

    @atomic_door
    def kernel_notify_atomic(self, severity, code, payload=None):
        """Оповещение ядра от имени модуля: источник — идентичность; код начинается с имени модуля (ТЗ §1 п.15)."""
        if not isinstance(code, str) or code.split('.', 1)[0].casefold() != self._name:
            raise ValueError(f'код оповещения модуля «{self._name}» — «{self._name}.событие», получено {code!r}')
        return self._invoke(self._kernel.notifications.kernel_notify_atomic, severity, code, payload,
                            source=self._name)

    @atomic_door
    def kernel_get_module_settings_atomic(self, schema=None):
        """Настройки своего модуля: копия без секций ядра либо экземпляр `schema` через валидатор ядра."""
        return self._invoke(self._manager.kernel_get_module_settings_atomic, self._name, schema)

    @atomic_door
    def kernel_accept_module_settings_atomic(self, values):
        """Принять новые значения своих настроек (из события `module_settings_changed_atomic`): копия ядра, которую
        отдаёт `kernel_get_module_settings_atomic`, становится ими; секции ядра остаются ядра."""
        return self._invoke(self._manager.kernel_accept_module_settings_atomic, self._name, values)

    @async_door
    async def kernel_read_settings_async(self, target):
        """Копия текущих настроек модуля (`target` — имя) либо ядра (`None`): умолчания и текущий файл из папки
        пользователя; значений секретов нет. Копия — значение: правки вступают только дверью записи."""
        return await self._invoke_async(self._manager.kernel_read_settings_async, target)

    @async_door
    async def kernel_read_default_settings_async(self, target):
        """Копия умолчаний модуля либо ядра — файла поставки."""
        return await self._invoke_async(self._manager.kernel_read_default_settings_async, target)

    @async_door
    async def kernel_write_settings_async(self, settings, *, rebase=False):
        """Записать изменённую копию настроек (из двери чтения) — только изменённые ключи, в папку пользователя;
        `rebase=True` — встречную запись не отказывать, а наложить изменения на свежие настройки."""
        return await self._invoke_async(self._manager.kernel_write_settings_async, settings, rebase=rebase)

    @async_door
    async def kernel_set_settings_secret_async(self, target, path, value, *, expected=None):
        """Задать одно секретное поле настроек модуля `target`; `""` — стереть (решение 27.10)."""
        return await self._invoke_async(self._manager.kernel_set_settings_secret_async, target, path, value, expected=expected)

    @atomic_door
    def kernel_get_settings_dir_atomic(self):
        """Папка настроек пользователя (`None` — ядро без папки)."""
        return self._invoke(self._manager.kernel_get_settings_dir_atomic)

    # --- защищённые настройки своего модуля (ТЗ `TZ_kernel_protected_settings` §2.3): только своё, по построению ---

    @non_atomic_door
    def kernel_get_protected_setting_non_atomic(self, path):
        """Своя защищённая настройка по пути → `(найдено, значение)`; синхронно — только мелочь."""
        return self._invoke(self._manager.kernel_get_protected_setting_non_atomic, self._name, path)

    @non_atomic_door
    def kernel_set_protected_setting_non_atomic(self, path, value):
        return self._invoke(self._manager.kernel_set_protected_setting_non_atomic, self._name, path, value)

    @non_atomic_door
    def kernel_delete_protected_setting_non_atomic(self, path):
        return self._invoke(self._manager.kernel_delete_protected_setting_non_atomic, self._name, path)

    @non_atomic_door
    def kernel_list_protected_settings_non_atomic(self, path=()):
        return self._invoke(self._manager.kernel_list_protected_settings_non_atomic, self._name, path)

    @async_door
    async def kernel_get_protected_setting_async(self, path):
        return await self._invoke_async(self._manager.kernel_get_protected_setting_async, self._name, path)

    @async_door
    async def kernel_set_protected_setting_async(self, path, value):
        return await self._invoke_async(self._manager.kernel_set_protected_setting_async, self._name, path, value)

    @async_door
    async def kernel_delete_protected_setting_async(self, path):
        return await self._invoke_async(self._manager.kernel_delete_protected_setting_async, self._name, path)

    @async_door
    async def kernel_list_protected_settings_async(self, path=()):
        return await self._invoke_async(self._manager.kernel_list_protected_settings_async, self._name, path)

    @async_door
    async def kernel_reset_protected_settings_async(self):
        """Сбросить свои защищённые настройки целиком (решение архитектора 24.10)."""
        return await self._invoke_async(self._manager.kernel_reset_protected_settings_async, self._name)

    @non_atomic_door
    def kernel_get_settings_secret_non_atomic(self, path, *, describe=False):
        """Секрет своего `settings.toml` по пути ключа → `(задан, значение)` (ТЗ `TZ_kernel_protected_settings` §2.8)."""
        return self._invoke(self._manager.kernel_get_settings_secret_non_atomic, self._name, path, describe=describe)

    @async_door
    async def kernel_get_settings_secret_async(self, path, *, describe=False, expected=None, destination=None):
        return await self._invoke_async(self._manager.kernel_get_settings_secret_async, self._name, path, describe=describe, expected=expected, destination=destination)

    @non_atomic_door
    def kernel_spawn_task_non_atomic(self, fn, *args, name, awaited=False):
        """Фоновая задача модуля (арх 060): `fn(*args)` — `async def`; из любого потока и из синхронного обработчика;
        упала — ERROR `modules.task_failed`, при `awaited` исход разбирает ожидающий ручки. Голый `spawn_task` слоя
        в модулях запрещён (линтер `module_bare_task`)."""
        return self._invoke(self._manager.kernel_spawn_task_non_atomic, self._name, fn, args, name, awaited)

    @atomic_door
    @_registration
    def kernel_register_public_function_atomic(self, name, function, description, function_class, *,
                                               catch_errors=False):
        result = self._invoke(self._manager.kernel_register_public_function_atomic, name, function, description,
                              function_class, catch_errors=catch_errors)
        self._journal_add(JOURNAL_PUBLIC_FUNCTION, result.name)
        return result

    @atomic_door
    def kernel_unregister_public_function_atomic(self, name):
        result = self._invoke(self._manager.kernel_unregister_public_function_atomic, name)
        self._journal_drop(JOURNAL_PUBLIC_FUNCTION, name.casefold() if isinstance(name, str) else name)
        return result

    # --- snapshots (1.15б) ---

    @atomic_door
    @_registration
    def kernel_create_capture_context_atomic(self, settings):
        """Контекст захвата снимков от имени модуля; в журнал регистраций — сам контекст."""
        context = self._invoke(self._kernel.snapshots.kernel_create_capture_context_atomic, settings)
        self._journal_add(JOURNAL_CAPTURE_CONTEXT, context)
        return context

    @atomic_door
    def kernel_release_capture_context_atomic(self, context):
        result = self._invoke(self._kernel.snapshots.kernel_release_capture_context_atomic, context)
        self._journal_drop(JOURNAL_CAPTURE_CONTEXT, context)
        return result

    @async_door
    async def kernel_write_snapshot_async(self, frame, frame_path, bodies_dir):
        return await self._invoke_async(self._kernel.snapshots.kernel_write_snapshot_async, frame, frame_path, bodies_dir)

    @async_door
    async def kernel_read_snapshot_async(self, frame_path, bodies_dir):
        return await self._invoke_async(self._kernel.snapshots.kernel_read_snapshot_async, frame_path, bodies_dir)

    @async_door
    async def kernel_open_snapshot_read_async(self, i_frame, p_frames=(), bodies=None, *, read_body=None):
        return await self._invoke_async(self._kernel.snapshots.kernel_open_snapshot_read_async, i_frame, p_frames,
                                        bodies, owner=self, read_body=read_body)

    @async_door
    async def kernel_materialize_snapshot_async(self, i_frame, p_frames=(), bodies=None, params=None):
        return await self._invoke_async(self._kernel.snapshots.kernel_materialize_snapshot_async, i_frame, p_frames,
                                        bodies, params)

    @long_atomic_door
    def kernel_set_snapshot_long_atomic(self, materialized, params=None):
        return self._invoke(self._kernel.snapshots.kernel_set_snapshot_long_atomic, materialized, params)

    @long_atomic_door
    def kernel_create_room_from_snapshot_long_atomic(self, materialized, params, emitter_activity_id,
                                                     isolation='local'):
        return self._invoke(self._kernel.snapshots.kernel_create_room_from_snapshot_long_atomic, materialized, params,
                            emitter_activity_id, isolation)

    @async_door
    async def kernel_apply_snapshot_to_room_async(self, room_id, materialized, params=None):
        return await self._invoke_async(self._kernel.snapshots.kernel_apply_snapshot_to_room_async, room_id,
                                        materialized, params)

    @atomic_door
    def kernel_is_snapshot_loading_atomic(self):
        return self._invoke(self._kernel.snapshots.kernel_is_snapshot_loading_atomic)

    @non_atomic_door
    def kernel_read_frame_passport_hash_non_atomic(self, data):
        return self._invoke(self._kernel.snapshots.kernel_read_frame_passport_hash_non_atomic, data)

    # --- modules ---

    @atomic_door
    def kernel_get_module_hashes_atomic(self):
        return self._invoke(self._manager.kernel_get_module_hashes_atomic)

    @atomic_door
    def kernel_get_module_names_atomic(self):
        return self._invoke(self._manager.kernel_get_module_names_atomic)

    @atomic_door
    def kernel_module_exists_atomic(self, name):
        return self._invoke(self._manager.kernel_module_exists_atomic, name)

    @atomic_door
    def kernel_get_module_info_atomic(self, name):
        return self._invoke(self._manager.kernel_get_module_info_atomic, name)

    @atomic_door
    def kernel_get_modules_atomic(self, state=None):
        return self._invoke(self._manager.kernel_get_modules_atomic, state)

    @atomic_door
    def kernel_get_module_meta_atomic(self, name):
        return self._invoke(self._manager.kernel_get_module_meta_atomic, name)

    @atomic_door
    def kernel_get_module_public_functions_atomic(self, name):
        return self._invoke(self._manager.kernel_get_module_public_functions_atomic, name)

    @atomic_door
    def kernel_call_module_function_atomic(self, module, function, *args, **kwargs):
        return self._invoke(self._manager.kernel_call_module_function_atomic, module, function, *args, **kwargs)

    @non_atomic_door
    def kernel_call_module_function_non_atomic(self, module, function, *args, **kwargs):
        return self._invoke(self._manager.kernel_call_module_function_non_atomic, module, function, *args, **kwargs)

    @async_door
    async def kernel_call_module_function_async(self, module, function, *args, **kwargs):
        return await self._invoke_async(self._manager.kernel_call_module_function_async, module, function, *args,
                                        **kwargs)

    @async_door
    async def kernel_shutdown_async(self, exit_code=0):
        return await self._invoke_async(self._kernel.kernel_shutdown_async, exit_code)

    # --- kernel ---

    @atomic_door
    def kernel_get_version_atomic(self) -> str:
        return self._invoke(self._kernel.kernel_get_version_atomic)

    @atomic_door
    def kernel_get_boot_record_atomic(self):
        return self._invoke(self._kernel.kernel_get_boot_record_atomic)

    @atomic_door
    def kernel_get_launch_configuration_atomic(self):
        return self._invoke(self._kernel.kernel_get_launch_configuration_atomic)

    # --- настройки ядра извне (ТЗ 1.15е-0 §3): инициатор события — модуль из кадра ---

    @atomic_door
    def kernel_config_pending_atomic(self):
        return self._invoke(self._kernel.config.kernel_config_pending_atomic)

    @async_door
    async def kernel_collect_includes_async(self, text=None, *, path=None, base_path=None, options=None):
        return await self._invoke_async(self._kernel.kernel_collect_includes_async, text, path=path, base_path=base_path, options=options)

    @non_atomic_door
    def kernel_detect_text_encoding_non_atomic(self, sample):
        return self._invoke(self._kernel.kernel_detect_text_encoding_non_atomic, sample)

    @atomic_door
    def kernel_random_bytes_atomic(self, count):
        return self._invoke(self._kernel.kernel_random_bytes_atomic, count)

    @atomic_door
    def kernel_random_below_atomic(self, bound):
        return self._invoke(self._kernel.kernel_random_below_atomic, bound)

    @atomic_door
    def kernel_random_float_atomic(self):
        return self._invoke(self._kernel.kernel_random_float_atomic)

    @non_atomic_door
    def kernel_encode_base_non_atomic(self, data, scheme, **options):
        return self._invoke(self._kernel.kernel_encode_base_non_atomic, data, scheme, **options)

    @non_atomic_door
    def kernel_decode_base_non_atomic(self, text, scheme, **options):
        return self._invoke(self._kernel.kernel_decode_base_non_atomic, text, scheme, **options)

    @non_atomic_door
    def kernel_create_base_encoder_non_atomic(self, scheme, **options):
        return self._invoke(self._kernel.kernel_create_base_encoder_non_atomic, scheme, **options)

    @non_atomic_door
    def kernel_create_base_decoder_non_atomic(self, scheme, **options):
        return self._invoke(self._kernel.kernel_create_base_decoder_non_atomic, scheme, **options)

    @atomic_door
    def kernel_generate_tool_call_text_atomic(self, tool_name, arguments, *, payload=None):
        return self._invoke(self._kernel.kernel_generate_tool_call_text_atomic, tool_name, arguments, payload=payload)

    @atomic_door
    def kernel_match_wildcard_atomic(self, pattern, text, *, case_sensitive=True, classes=False):
        return self._invoke(self._kernel.kernel_match_wildcard_atomic, pattern, text, case_sensitive=case_sensitive, classes=classes)

    @atomic_door
    def kernel_edit_distance_atomic(self, left, right, *, limit=None, transpositions=False):
        return self._invoke(self._kernel.kernel_edit_distance_atomic, left, right, limit=limit, transpositions=transpositions)

    @atomic_door
    def kernel_string_similarity_atomic(self, left, right, *, threshold=0.0, transpositions=False):
        return self._invoke(self._kernel.kernel_string_similarity_atomic, left, right, threshold=threshold, transpositions=transpositions)

    @non_atomic_door
    def kernel_parse_strict_yaml_non_atomic(self, text):
        return self._invoke(self._kernel.kernel_parse_strict_yaml_non_atomic, text)

    @non_atomic_door
    def kernel_dump_strict_yaml_non_atomic(self, value, *, documents=False):
        return self._invoke(self._kernel.kernel_dump_strict_yaml_non_atomic, value, documents=documents)

    @non_atomic_door
    def kernel_load_yaml_non_atomic(self, text, *, schema=None, documents=False, lenient=False):
        return self._invoke(self._kernel.kernel_load_yaml_non_atomic, text, schema=schema, documents=documents,
                            lenient=lenient)

    @non_atomic_door
    def kernel_dump_yaml_non_atomic(self, value, *, schema=None, documents=False, indent=2, width=100,
                                    sort_keys=False):
        return self._invoke(self._kernel.kernel_dump_yaml_non_atomic, value, schema=schema, documents=documents,
                            indent=indent, width=width, sort_keys=sort_keys)

    @non_atomic_door
    def kernel_load_yaml_document_non_atomic(self, text, *, schema=None):
        return self._invoke(self._kernel.kernel_load_yaml_document_non_atomic, text, schema=schema)

    @non_atomic_door
    def kernel_dump_yaml_document_non_atomic(self, document):
        return self._invoke(self._kernel.kernel_dump_yaml_document_non_atomic, document)

    @async_door
    async def kernel_expand_includes_async(self, text, base_path, options=None, cache=None):
        return await self._invoke_async(self._kernel.kernel_expand_includes_async, text, base_path, options, cache)

    @non_atomic_door
    def kernel_expand_includes_non_atomic(self, text, base_path, options, cache):
        return self._invoke(self._kernel.kernel_expand_includes_non_atomic, text, base_path, options, cache)

    @atomic_door
    def kernel_find_repetition_atomic(self, sequence, min_period=1, min_repeats=2):
        return self._invoke(self._kernel.kernel_find_repetition_atomic, sequence, min_period, min_repeats)

    @atomic_door
    def kernel_get_action_context_atomic(self, include_self=False):
        return self._invoke(self._kernel.kernel_get_action_context_atomic, include_self)

    @non_atomic_door
    def kernel_parse_text_template_non_atomic(self, template, options=None):
        return self._invoke(self._kernel.kernel_parse_text_template_non_atomic, template, options)

    @non_atomic_door
    def kernel_get_template_data_names_non_atomic(self, template, options=None):
        return self._invoke(self._kernel.kernel_get_template_data_names_non_atomic, template, options)

    @non_atomic_door
    def kernel_get_template_lod_branch_counts_non_atomic(self, template, options=None):
        return self._invoke(self._kernel.kernel_get_template_lod_branch_counts_non_atomic, template, options)

    @async_door
    async def kernel_render_text_async(self, template, data=None, options=None):
        return await self._invoke_async(self._kernel.kernel_render_text_async, template, data, options)

    @atomic_door
    def kernel_sanitize_path_atomic(self, path, anchor=None):
        return self._invoke(self._kernel.kernel_sanitize_path_atomic, path, anchor)

    @atomic_door
    def kernel_is_absolute_path_atomic(self, path):
        return self._invoke(self._kernel.kernel_is_absolute_path_atomic, path)

    @non_atomic_door
    def kernel_fence_markdown_non_atomic(self, text, *, start=0):
        return self._invoke(self._kernel.kernel_fence_markdown_non_atomic, text, start=start)

    @non_atomic_door
    def kernel_try_render_text_non_atomic(self, template, data=None, options=None):
        return self._invoke(self._kernel.kernel_try_render_text_non_atomic, template, data, options)


    # --- lock ---


    # --- acts ---

    @atomic_door
    @_registration
    def kernel_block_act_atomic(self, name):
        token = self._invoke(self._kernel.acts.kernel_block_act_atomic, name)
        self._journal_add(JOURNAL_ACT_BLOCK, token)
        return token

    @atomic_door
    def kernel_unblock_act_atomic(self, token):
        result = self._invoke(self._kernel.acts.kernel_unblock_act_atomic, token)
        if result:
            self._journal_drop(JOURNAL_ACT_BLOCK, token)
        return result

    @atomic_door
    def kernel_get_act_blockers_atomic(self, name):
        return self._invoke(self._kernel.acts.kernel_get_act_blockers_atomic, name)

    @atomic_door
    def kernel_act_exists_atomic(self, name):
        return self._invoke(self._kernel.acts.kernel_act_exists_atomic, name)

    @atomic_door
    def kernel_delete_act_atomic(self, name):
        result = self._invoke(self._kernel.acts.kernel_delete_act_atomic, name)
        self._journal_drop(JOURNAL_ACT, name)
        return result

    @atomic_door
    def kernel_find_acts_atomic(self, pattern, max_results=1):
        return self._invoke(self._kernel.acts.kernel_find_acts_atomic, pattern, max_results)

    @atomic_door
    def kernel_get_act_atomic(self, name):
        return self._invoke(self._kernel.acts.kernel_get_act_atomic, name)

    @atomic_door
    def kernel_get_acts_atomic(self):
        return self._invoke(self._kernel.acts.kernel_get_acts_atomic)

    @atomic_door
    @_registration
    def kernel_get_or_register_act_atomic(self, name, body, categories, arguments, sync, description, *, kind='bare', visibility='public', wrapper=None):
        result = self._invoke(self._kernel.acts.kernel_get_or_register_act_atomic, name, body, categories, arguments, sync, description, kind=kind, visibility=visibility, wrapper=wrapper)
        # В журнал — только свой акт, и один раз (M-03): чужой видимый акт модуль не регистрировал, свой существующий
        # уже записан при первой регистрации.
        if result.owner == identity_of(self._name) and not self._journal_has(JOURNAL_ACT, name):
            self._journal_add(JOURNAL_ACT, name)
        return result

    @atomic_door
    @_registration
    def kernel_register_act_atomic(self, name, body, categories, arguments, sync, description, *, kind='bare', visibility='public', wrapper=None):
        result = self._invoke(self._kernel.acts.kernel_register_act_atomic, name, body, categories, arguments, sync, description, kind=kind, visibility=visibility, wrapper=wrapper)
        self._journal_add(JOURNAL_ACT, name)
        return result

    @atomic_door
    @_registration
    def kernel_shadow_act_atomic(self, name, body, *, wrapper=None, kind=None):
        result = self._invoke(self._kernel.acts.kernel_shadow_act_atomic, name, body, wrapper=wrapper, kind=kind)
        self._journal_add(JOURNAL_SHADOW, name)
        return result

    @atomic_door
    def kernel_unshadow_act_atomic(self, name):
        result = self._invoke(self._kernel.acts.kernel_unshadow_act_atomic, name)
        self._journal_drop(JOURNAL_SHADOW, name)
        return result


    # --- notifications ---


    # --- events ---

    @atomic_door
    def kernel_emit_atomic(self, name, payload):
        return self._invoke(self._kernel.events.kernel_emit_atomic, name, payload)

    @atomic_door
    def kernel_emit_lazy_atomic(self, name, factory):
        return self._invoke(self._kernel.events.kernel_emit_lazy_atomic, name, factory)

    @non_atomic_door
    def kernel_emit_lazy_non_atomic(self, name, factory):
        return self._invoke(self._kernel.events.kernel_emit_lazy_non_atomic, name, factory)

    @non_atomic_door
    def kernel_emit_non_atomic(self, name, payload):
        return self._invoke(self._kernel.events.kernel_emit_non_atomic, name, payload)

    @atomic_door
    def kernel_event_kind_exists_atomic(self, name):
        return self._invoke(self._kernel.events.kernel_event_kind_exists_atomic, name)

    @atomic_door
    def kernel_get_event_kinds_atomic(self):
        return self._invoke(self._kernel.events.kernel_get_event_kinds_atomic)

    @atomic_door
    def kernel_get_subscriptions_atomic(self, name):
        return self._invoke(self._kernel.events.kernel_get_subscriptions_atomic, name)

    @atomic_door
    @_registration
    def kernel_register_event_kind_atomic(self, name, description, scope):
        result = self._invoke(self._kernel.events.kernel_register_event_kind_atomic, name, description, scope)
        self._journal_add(JOURNAL_EVENT_KIND, name)
        return result

    @atomic_door
    def kernel_delete_event_kind_atomic(self, name):
        result = self._invoke(self._kernel.events.kernel_delete_event_kind_atomic, name)
        self._journal_drop(JOURNAL_EVENT_KIND, name)
        return result

    @atomic_door
    @_registration
    def kernel_subscribe_atomic(self, name, handler, form, priority=0, emits=()):
        result = self._invoke(self._kernel.events.kernel_subscribe_atomic, name, handler, form, priority, emits)
        self._journal_add(JOURNAL_SUBSCRIPTION, result)
        return result

    @atomic_door
    def kernel_unsubscribe_atomic(self, subscription_id):
        result = self._invoke(self._kernel.events.kernel_unsubscribe_atomic, subscription_id)
        self._journal_drop(JOURNAL_SUBSCRIPTION, subscription_id)
        return result


    # --- blocks ---

    @atomic_door
    def kernel_check_file_access_atomic(self, act_name, path, mutating):
        return self._invoke(self._kernel.blocks.kernel_check_file_access_atomic, act_name, path, mutating)

    @atomic_door
    def kernel_collect_leaked_holds_atomic(self):
        return self._invoke(self._kernel.blocks.kernel_collect_leaked_holds_atomic)

    @atomic_door
    def kernel_get_swap_state_atomic(self):
        return self._invoke(self._kernel.blocks.kernel_get_swap_state_atomic)

    @atomic_door
    def kernel_is_file_used_by_block_atomic(self, path):
        return self._invoke(self._kernel.blocks.kernel_is_file_used_by_block_atomic, path)

    @async_door
    async def kernel_run_swap_cycle_async(self):
        return await self._invoke_async(self._kernel.blocks.kernel_run_swap_cycle_async)


    # --- activities ---

    @atomic_door
    def kernel_get_main_room_atomic(self):
        return self._invoke(self._kernel.activities.kernel_get_main_room_atomic)

    @atomic_door
    @_registration
    def kernel_hold_run_atomic(self, reason):
        result = self._invoke(self._kernel.activities.kernel_hold_run_atomic, reason)
        self._journal_add(JOURNAL_RUN_HOLD, result.hold_id)
        return result

    @atomic_door
    def kernel_release_run_hold_atomic(self, hold_id):
        result = self._invoke(self._kernel.activities.kernel_release_run_hold_atomic, hold_id)
        self._journal_drop(JOURNAL_RUN_HOLD, hold_id)
        return result

    @atomic_door
    def kernel_activity_exists_atomic(self, activity_id):
        return self._invoke(self._kernel.activities.kernel_activity_exists_atomic, activity_id)

    @atomic_door
    def kernel_add_message_atomic(self, activity_id, message):
        return self._invoke(self._kernel.activities.kernel_add_message_atomic, activity_id, message)

    @atomic_door
    def kernel_add_universe_message_atomic(self, activity_id, message):
        """В конец ленты от служебного автора `universe` (канон v26.97): сообщение без автора-активности."""
        return self._invoke(self._kernel.activities.kernel_add_universe_message_atomic, activity_id, message)

    @atomic_door
    def kernel_add_message_if_absent_atomic(self, activity_id, message):
        return self._invoke(self._kernel.activities.kernel_add_message_if_absent_atomic, activity_id, message)

    @atomic_door
    def kernel_apply_feed_change_atomic(self, activity_id, change):
        return self._invoke(self._kernel.activities.kernel_apply_feed_change_atomic, activity_id, change)

    @atomic_door
    def kernel_add_multi_messages_atomic(self, pairs):
        return self._invoke(self._kernel.activities.kernel_add_multi_messages_atomic, pairs)

    @atomic_door
    def kernel_append_chunk_atomic(self, activity_id, message_id, chunk, *, concatenate=False):
        return self._invoke(self._kernel.activities.kernel_append_chunk_atomic, activity_id, message_id, chunk,
                            concatenate=concatenate)

    @atomic_door
    def kernel_concatenate_text_chunks_atomic(self, activity_id, message_id):
        return self._invoke(self._kernel.activities.kernel_concatenate_text_chunks_atomic, activity_id, message_id)

    @atomic_door
    def kernel_attach_chunk_by_id_atomic(self, activity_id, message_id, chunk_id, position=None):
        return self._invoke(self._kernel.activities.kernel_attach_chunk_by_id_atomic, activity_id, message_id, chunk_id,
                            position)

    @atomic_door
    def kernel_change_message_meta_atomic(self, activity_id, message_id, mutation):
        return self._invoke(self._kernel.activities.kernel_change_message_meta_atomic, activity_id, message_id, mutation)

    @atomic_door
    def kernel_collect_messages_ascending_atomic(self, start_activity_id, predicate, options):
        return self._invoke(self._kernel.activities.kernel_collect_messages_ascending_atomic, start_activity_id, predicate, options)

    @atomic_door
    def kernel_create_agent_activity_atomic(self, room_id, params):
        return self._invoke(self._kernel.activities.kernel_create_agent_activity_atomic, room_id, params)

    @atomic_door
    def kernel_create_agent_room_atomic(self, emitter_activity_id, params, isolation='local', meta=()):
        return self._invoke(self._kernel.activities.kernel_create_agent_room_atomic, emitter_activity_id, params, isolation, meta)

    @atomic_door
    def kernel_create_binary_chunk_from_bytes_atomic(self, data, *, type_hint=None, extension='bin', want_cold=False, id_tail=None):
        return self._invoke(self._kernel.activities.kernel_create_binary_chunk_from_bytes_atomic, data, type_hint=type_hint, extension=extension, want_cold=want_cold, id_tail=id_tail)

    @async_door
    async def kernel_create_binary_chunk_from_file_async(self, path, *, type_hint=None, extension='bin', want_cold=False, id_tail=None, fingerprint=None):
        return await self._invoke_async(self._kernel.activities.kernel_create_binary_chunk_from_file_async, path, type_hint=type_hint, extension=extension, want_cold=want_cold, id_tail=id_tail, fingerprint=fingerprint)

    @atomic_door
    def kernel_create_launched_room_atomic(self, launch_params):
        return self._invoke(self._kernel.activities.kernel_create_launched_room_atomic, launch_params)

    @atomic_door
    def kernel_create_tool_activity_atomic(self, emitter_activity_id, params):
        return self._invoke(self._kernel.activities.kernel_create_tool_activity_atomic, emitter_activity_id, params)

    @atomic_door
    def kernel_create_tool_room_atomic(self, emitter_activity_id, params, isolation='local', meta=()):
        return self._invoke(self._kernel.activities.kernel_create_tool_room_atomic, emitter_activity_id, params, isolation, meta)

    @async_door
    async def kernel_delete_activity_async(self, activity_id, cancel=True):
        return await self._invoke_async(self._kernel.activities.kernel_delete_activity_async, activity_id, cancel)

    @atomic_door
    def kernel_delete_activity_atomic(self, activity_id):
        return self._invoke(self._kernel.activities.kernel_delete_activity_atomic, activity_id)

    @long_atomic_door
    def kernel_delete_room_long_atomic(self, room_id):
        return self._invoke(self._kernel.activities.kernel_delete_room_long_atomic, room_id)

    @atomic_door
    def kernel_find_activity_atomic(self, activity_id):
        return self._invoke(self._kernel.activities.kernel_find_activity_atomic, activity_id)

    @atomic_door
    def kernel_find_in_lineage_atomic(self, activity_id, meta_key, meta_value=None, first_only=False):
        return self._invoke(self._kernel.activities.kernel_find_in_lineage_atomic, activity_id, meta_key, meta_value, first_only)

    @atomic_door
    def kernel_find_live_emitter_atomic(self, activity_id):
        return self._invoke(self._kernel.activities.kernel_find_live_emitter_atomic, activity_id)

    @atomic_door
    def kernel_suggest_attachments_atomic(self, activity_id, name):
        return self._invoke(self._kernel.activities.kernel_suggest_attachments_atomic, activity_id, name)

    @atomic_door
    def kernel_resolve_chunk_atomic(self, start_activity_id, reference):
        return self._invoke(self._kernel.activities.kernel_resolve_chunk_atomic, start_activity_id, reference)

    @atomic_door
    def kernel_resolve_binary_chunk_atomic(self, start_activity_id, reference):
        return self._invoke(self._kernel.activities.kernel_resolve_binary_chunk_atomic, start_activity_id, reference)

    @atomic_door
    def kernel_find_message_ascending_atomic(self, start_activity_id, predicate, options):
        return self._invoke(self._kernel.activities.kernel_find_message_ascending_atomic, start_activity_id, predicate, options)

    @atomic_door
    def kernel_find_messages_atomic(self, activity_id, meta_key, meta_value=None, backwards=True):
        return self._invoke(self._kernel.activities.kernel_find_messages_atomic, activity_id, meta_key, meta_value, backwards)

    @non_atomic_door
    def kernel_find_messages_iterative_non_atomic(self, activity_id, predicate, batch=256, limit=None):
        return self._invoke(self._kernel.activities.kernel_find_messages_iterative_non_atomic, activity_id, predicate, batch, limit)

    @atomic_door
    def kernel_find_top_room_atomic(self, activity_id):
        return self._invoke(self._kernel.activities.kernel_find_top_room_atomic, activity_id)

    @atomic_door
    def kernel_get_activities_of_tool_atomic(self, tool_name):
        return self._invoke(self._kernel.activities.kernel_get_activities_of_tool_atomic, tool_name)

    @atomic_door
    def kernel_get_activity_atomic(self, activity_id):
        return self._invoke(self._kernel.activities.kernel_get_activity_atomic, activity_id)

    @atomic_door
    def kernel_get_activity_info_atomic(self, activity_id):
        return self._invoke(self._kernel.activities.kernel_get_activity_info_atomic, activity_id)

    @atomic_door
    def kernel_get_activity_meta_atomic(self, activity_id):
        return self._invoke(self._kernel.activities.kernel_get_activity_meta_atomic, activity_id)

    @atomic_door
    def kernel_get_descendants_atomic(self, activity_id):
        """Живые потомки по родословной в пределах комнаты (К-5): внуки через умерший посредник видны, вложенная
        комната — лист; у комнаты — все жильцы."""
        return self._invoke(self._kernel.activities.kernel_get_descendants_atomic, activity_id)

    @atomic_door
    def kernel_get_child_activities_atomic(self, activity_id):
        return self._invoke(self._kernel.activities.kernel_get_child_activities_atomic, activity_id)

    @atomic_door
    def kernel_get_emitter_atomic(self, activity_id):
        return self._invoke(self._kernel.activities.kernel_get_emitter_atomic, activity_id)

    @atomic_door
    def kernel_get_feed_generations_atomic(self, activity_id):
        return self._invoke(self._kernel.activities.kernel_get_feed_generations_atomic, activity_id)

    @atomic_door
    def kernel_get_feed_length_atomic(self, activity_id):
        return self._invoke(self._kernel.activities.kernel_get_feed_length_atomic, activity_id)

    @non_atomic_door
    def kernel_get_feed_messages_non_atomic(self, activity_id, from_index=0, max_count=None):
        return self._invoke(self._kernel.activities.kernel_get_feed_messages_non_atomic, activity_id, from_index, max_count)

    @non_atomic_door
    def kernel_get_feed_snapshot_non_atomic(self, activity_id, from_index=0, max_count=None, light=False):
        return self._invoke(self._kernel.activities.kernel_get_feed_snapshot_non_atomic, activity_id, from_index, max_count, light)

    @atomic_door
    def kernel_get_feed_generation_atomic(self, activity_id):
        return self._invoke(self._kernel.activities.kernel_get_feed_generation_atomic, activity_id)

    @atomic_door
    def kernel_get_message_generation_atomic(self, activity_id, message_id):
        return self._invoke(self._kernel.activities.kernel_get_message_generation_atomic, activity_id, message_id)

    # --- «сравнить поколение и изменить» (ТЗ `TZ_kernel_cas`): первым — ожидаемое поколение меняемого объекта ---

    @atomic_door
    def kernel_cas_add_message_atomic(self, expected_generation, activity_id, message):
        return self._invoke(self._kernel.activities.kernel_cas_add_message_atomic, expected_generation, activity_id,
                            message)

    @atomic_door
    def kernel_cas_insert_message_after_atomic(self, expected_generation, activity_id, anchor_message_id, message):
        return self._invoke(self._kernel.activities.kernel_cas_insert_message_after_atomic, expected_generation,
                            activity_id, anchor_message_id, message)

    @atomic_door
    def kernel_cas_insert_message_at_atomic(self, expected_generation, activity_id, index, message):
        return self._invoke(self._kernel.activities.kernel_cas_insert_message_at_atomic, expected_generation,
                            activity_id, index, message)

    @atomic_door
    def kernel_cas_remove_message_atomic(self, expected_generation, activity_id, message_id):
        return self._invoke(self._kernel.activities.kernel_cas_remove_message_atomic, expected_generation, activity_id,
                            message_id)

    @atomic_door
    def kernel_cas_replace_feed_range_atomic(self, expected_generation, activity_id, from_message_id, to_message_id,
                                             new_messages):
        return self._invoke(self._kernel.activities.kernel_cas_replace_feed_range_atomic, expected_generation,
                            activity_id, from_message_id, to_message_id, new_messages)

    @atomic_door
    def kernel_cas_replace_messages_by_meta_atomic(self, expected_generation, activity_id, meta_key, new_messages,
                                                   stop_when_key_not_found=True, *, meta_value=None, insert_at=None):
        return self._invoke(self._kernel.activities.kernel_cas_replace_messages_by_meta_atomic, expected_generation,
                            activity_id, meta_key, new_messages, stop_when_key_not_found, meta_value=meta_value,
                            insert_at=insert_at)

    @atomic_door
    def kernel_cas_replace_messages_by_indexes_atomic(self, expected_generation, activity_id, start_index, count,
                                                      new_messages):
        return self._invoke(self._kernel.activities.kernel_cas_replace_messages_by_indexes_atomic, expected_generation,
                            activity_id, start_index, count, new_messages)

    @atomic_door
    def kernel_cas_replace_message_content_atomic(self, expected_generation, activity_id, message_id, source_message,
                                                  meta_mode):
        return self._invoke(self._kernel.activities.kernel_cas_replace_message_content_atomic, expected_generation,
                            activity_id, message_id, source_message, meta_mode)

    @atomic_door
    def kernel_cas_append_chunk_atomic(self, expected_generation, activity_id, message_id, chunk, *, concatenate=False):
        return self._invoke(self._kernel.activities.kernel_cas_append_chunk_atomic, expected_generation, activity_id,
                            message_id, chunk, concatenate=concatenate)

    @atomic_door
    def kernel_cas_insert_chunk_at_atomic(self, expected_generation, activity_id, message_id, index, chunk):
        return self._invoke(self._kernel.activities.kernel_cas_insert_chunk_at_atomic, expected_generation,
                            activity_id, message_id, index, chunk)

    @atomic_door
    def kernel_cas_remove_chunk_atomic(self, expected_generation, activity_id, message_id, index):
        return self._invoke(self._kernel.activities.kernel_cas_remove_chunk_atomic, expected_generation, activity_id,
                            message_id, index)

    @atomic_door
    def kernel_cas_attach_chunk_by_id_atomic(self, expected_generation, activity_id, message_id, chunk_id,
                                             position=None):
        return self._invoke(self._kernel.activities.kernel_cas_attach_chunk_by_id_atomic, expected_generation,
                            activity_id, message_id, chunk_id, position)

    @atomic_door
    def kernel_cas_change_message_meta_atomic(self, expected_generation, activity_id, message_id, mutation):
        return self._invoke(self._kernel.activities.kernel_cas_change_message_meta_atomic, expected_generation,
                            activity_id, message_id, mutation)

    @atomic_door
    def kernel_cas_concatenate_text_chunks_atomic(self, expected_generation, activity_id, message_id):
        return self._invoke(self._kernel.activities.kernel_cas_concatenate_text_chunks_atomic, expected_generation,
                            activity_id, message_id)

    @atomic_door
    def kernel_get_message_at_atomic(self, activity_id, index):
        return self._invoke(self._kernel.activities.kernel_get_message_at_atomic, activity_id, index)

    @atomic_door
    def kernel_get_message_atomic(self, activity_id, message_id):
        return self._invoke(self._kernel.activities.kernel_get_message_atomic, activity_id, message_id)

    @atomic_door
    def kernel_insert_chunk_at_atomic(self, activity_id, message_id, index, chunk):
        return self._invoke(self._kernel.activities.kernel_insert_chunk_at_atomic, activity_id, message_id, index, chunk)

    @atomic_door
    def kernel_insert_message_after_atomic(self, activity_id, anchor_message_id, message):
        return self._invoke(self._kernel.activities.kernel_insert_message_after_atomic, activity_id, anchor_message_id, message)

    @atomic_door
    def kernel_insert_message_at_atomic(self, activity_id, index, message):
        return self._invoke(self._kernel.activities.kernel_insert_message_at_atomic, activity_id, index, message)

    @atomic_door
    def kernel_remove_chunk_atomic(self, activity_id, message_id, index):
        return self._invoke(self._kernel.activities.kernel_remove_chunk_atomic, activity_id, message_id, index)

    @atomic_door
    def kernel_remove_message_atomic(self, activity_id, message_id):
        return self._invoke(self._kernel.activities.kernel_remove_message_atomic, activity_id, message_id)

    @atomic_door
    def kernel_replace_feed_range_atomic(self, activity_id, from_message_id, to_message_id, new_messages):
        return self._invoke(self._kernel.activities.kernel_replace_feed_range_atomic, activity_id, from_message_id, to_message_id, new_messages)

    @atomic_door
    def kernel_compare_exchange_message_content_atomic(self, activity_id, message_id, new_chunks, comparand_chunks, *,
                                                       comparison=None):
        return self._invoke(self._kernel.activities.kernel_compare_exchange_message_content_atomic, activity_id,
                            message_id, new_chunks, comparand_chunks, comparison=comparison)

    @atomic_door
    def kernel_compare_exchange_message_content_and_meta_atomic(self, activity_id, message_id, new_chunks,
                                                                comparand_chunks, new_meta, comparand_meta, *,
                                                                comparison=None):
        return self._invoke(self._kernel.activities.kernel_compare_exchange_message_content_and_meta_atomic,
                            activity_id, message_id, new_chunks, comparand_chunks, new_meta, comparand_meta,
                            comparison=comparison)

    @atomic_door
    def kernel_exchange_message_content_atomic(self, activity_id, message_id, new_chunks):
        return self._invoke(self._kernel.activities.kernel_exchange_message_content_atomic, activity_id, message_id,
                            new_chunks)

    @atomic_door
    def kernel_exchange_message_content_and_meta_atomic(self, activity_id, message_id, new_chunks, new_meta):
        return self._invoke(self._kernel.activities.kernel_exchange_message_content_and_meta_atomic, activity_id,
                            message_id, new_chunks, new_meta)

    @atomic_door
    def kernel_copy_chunk_atomic(self, chunk, *, content=KEEP, type_hint=KEEP, extension=KEEP, id_tail=KEEP):
        return self._invoke(self._kernel.activities.kernel_copy_chunk_atomic, chunk, content=content,
                            type_hint=type_hint, extension=extension, id_tail=id_tail)

    @atomic_door
    def kernel_replace_message_content_atomic(self, activity_id, message_id, source_message, meta_mode):
        return self._invoke(self._kernel.activities.kernel_replace_message_content_atomic, activity_id, message_id,
                            source_message, meta_mode)

    @atomic_door
    def kernel_replace_messages_by_indexes_atomic(self, activity_id, start_index, count, new_messages):
        return self._invoke(self._kernel.activities.kernel_replace_messages_by_indexes_atomic, activity_id, start_index, count, new_messages)

    @atomic_door
    def kernel_replace_messages_by_meta_atomic(self, activity_id, meta_key, new_messages, stop_when_key_not_found=True,
                                               *, meta_value=None, insert_at=None):
        return self._invoke(self._kernel.activities.kernel_replace_messages_by_meta_atomic, activity_id, meta_key, new_messages, stop_when_key_not_found,
                            meta_value=meta_value, insert_at=insert_at)

    @atomic_door
    def kernel_replace_or_add_message_atomic(self, activity_id, message_id_or_none, message):
        return self._invoke(self._kernel.activities.kernel_replace_or_add_message_atomic, activity_id, message_id_or_none, message)

    @async_door
    async def kernel_wait_activity_gone_async(self, activity_id, quantum=None):
        return await self._invoke_async(self._kernel.activities.kernel_wait_activity_gone_async, activity_id, quantum)


    # --- globals ---

    @atomic_door
    def kernel_global_add_atomic(self, name, delta):
        return self._invoke(self._kernel.globals.kernel_global_add_atomic, name, delta)

    @atomic_door
    def kernel_global_compare_exchange_atomic(self, name, comparand, value):
        return self._invoke(self._kernel.globals.kernel_global_compare_exchange_atomic, name, comparand, value)

    @atomic_door
    def kernel_global_decrement_atomic(self, name):
        return self._invoke(self._kernel.globals.kernel_global_decrement_atomic, name)

    @atomic_door
    def kernel_global_delete_atomic(self, name):
        return self._invoke(self._kernel.globals.kernel_global_delete_atomic, name)

    @atomic_door
    def kernel_global_exchange_atomic(self, name, value):
        return self._invoke(self._kernel.globals.kernel_global_exchange_atomic, name, value)

    @atomic_door
    def kernel_global_exists_atomic(self, name):
        return self._invoke(self._kernel.globals.kernel_global_exists_atomic, name)

    @atomic_door
    def kernel_global_get_atomic(self, name):
        return self._invoke(self._kernel.globals.kernel_global_get_atomic, name)

    @atomic_door
    def kernel_global_get_keys_atomic(self):
        return self._invoke(self._kernel.globals.kernel_global_get_keys_atomic)

    @atomic_door
    def kernel_global_get_pairs_atomic(self):
        return self._invoke(self._kernel.globals.kernel_global_get_pairs_atomic)

    @atomic_door
    def kernel_global_increment_atomic(self, name):
        return self._invoke(self._kernel.globals.kernel_global_increment_atomic, name)

    @atomic_door
    def kernel_global_read_batch_atomic(self, names):
        return self._invoke(self._kernel.globals.kernel_global_read_batch_atomic, names)

    @atomic_door
    def kernel_global_set_atomic(self, name, value):
        return self._invoke(self._kernel.globals.kernel_global_set_atomic, name, value)

    @atomic_door
    def kernel_global_try_get_atomic(self, name):
        return self._invoke(self._kernel.globals.kernel_global_try_get_atomic, name)

    @atomic_door
    def kernel_pause_world_atomic(self):
        return self._invoke(self._kernel.globals.kernel_pause_world_atomic)

    @atomic_door
    def kernel_resume_world_atomic(self):
        return self._invoke(self._kernel.globals.kernel_resume_world_atomic)

    @atomic_door
    def kernel_is_world_paused_atomic(self):
        return self._invoke(self._kernel.globals.kernel_is_world_paused_atomic)

    @async_door
    async def kernel_wait_world_resumed_async(self):
        """Дождаться снятия паузы мира (канон 020: обвязки рождения тулов, границы длинных тел). Выгрузка модуля
        прерывает ожидание `ModuleUnloadingError`: выгрузка на паузе не ждёт замершую работу (вердикт 5 ТЗ 1.15з)."""
        return await self._invoke_async(self._kernel.globals.kernel_wait_world_resumed_async,
                                        abort=self._unloading_error)

    # --- грубые часы и секундомер (заход К-2 ТЗ 2.6; вердикты В1 и В6) ---

    @atomic_door
    def kernel_get_coarse_time_atomic(self):
        """Снимок грубых часов ядра `CoarseTime(monotonic, work, tick, period, local)` (точность ± период
        `kernel_clock_period_ms`; `local` — календарное местное время с поясом) — без актов, тулу без флага внешнего
        взаимодействия доступен. Момент для записи в ленту — актами времени, не отсюда."""
        return self._invoke(self._kernel.clock.kernel_get_coarse_time_atomic)

    @atomic_door
    def kernel_create_stopwatch_atomic(self, timeout=None):
        """Секундомер по грубым рабочим часам: пауза мира его замораживает, срок не наступает раньше заказанного.
        Все сроки, таймауты и длительности мира в модуле — только им (навык `tools` §9, `modules` §8б)."""
        return self._invoke(self._kernel.clock.kernel_create_stopwatch_atomic, timeout)

    @atomic_door
    @_registration
    def kernel_create_fs_watcher_atomic(self, path, recursive=False):
        """Наблюдатель файловой системы от имени модуля (`on_change += async-обработчик`, `close()`); в журнал
        регистраций — его номер: не закрытый к выгрузке закрывает ядро, закрытый вычёркивается сам."""
        holder = []
        watcher = self._invoke(self._kernel.file_watch.kernel_create_fs_watcher_atomic, path, recursive,
                               on_closed=lambda: self._journal_drop(JOURNAL_FS_WATCHER, holder[0]))
        holder.append(watcher.number)
        self._journal_add(JOURNAL_FS_WATCHER, watcher.number)
        return watcher

    def _unloading_error(self):
        if self._registrations.retired:
            return ModuleUnloadingError(f'модуль «{self._name}» выгружается: ожидание снятия паузы мира прервано')
        return None

    # --- channels (заход 1.14) ---

    @atomic_door
    def kernel_broadcast_atomic(self, kind, payload=None):
        return self._invoke(self._kernel.channels.kernel_broadcast_atomic, kind, payload)

    # --- рассылка с ожиданием и запросы между мирами (ТЗ 2.6, приложение 06b §2.3–2.4) ---

    @async_door
    async def kernel_broadcast_async(self, kind, payload=None, *, timeout_sec):
        return await self._invoke_async(self._kernel.channels.kernel_broadcast_async, kind, payload,
                                        timeout_sec=timeout_sec)

    @atomic_door
    def kernel_register_request_handler_atomic(self, kind, handler):
        result = self._invoke(self._kernel.channels.kernel_register_request_handler_atomic, kind, handler)
        self._journal_add(JOURNAL_REQUEST_HANDLER, result)
        return result

    @atomic_door
    def kernel_unregister_request_handler_atomic(self, kind):
        result = self._invoke(self._kernel.channels.kernel_unregister_request_handler_atomic, kind)
        self._journal_drop(JOURNAL_REQUEST_HANDLER, kind)
        return result

    @async_door
    async def kernel_request_module_async(self, kind, payload=None, *, scope, target=None, deadline=None):
        return await self._invoke_async(self._kernel.channels.kernel_request_module_async, kind, payload, scope=scope,
                                        target=target, deadline=deadline)

    # --- мировой лок (040 §5б) ---

    @async_door
    async def kernel_world_lock_acquire_async(self, queue_timeout, deadline=None):
        return await self._invoke_async(self._kernel.world_lock.kernel_world_lock_acquire_async, queue_timeout,
                                        deadline)

    @async_door
    async def kernel_world_lock_release_async(self, token):
        return await self._invoke_async(self._kernel.world_lock.kernel_world_lock_release_async, token)

    @long_atomic_door
    def kernel_check_activities_exist_long_atomic(self, activity_ids, grant_token=None):
        return self._invoke(self._kernel.world_lock.kernel_check_activities_exist_long_atomic, activity_ids, grant_token)

    @atomic_door
    def kernel_has_stdio_handle_atomic(self):
        return self._invoke(self._kernel.channels.kernel_has_stdio_handle_atomic)

    @atomic_door
    def kernel_check_stdio_handle_is_captured_atomic(self):
        return self._invoke(self._kernel.channels.kernel_check_stdio_handle_is_captured_atomic)

    @atomic_door
    @_registration
    def kernel_try_capture_stdio_handle_atomic(self):
        result = self._invoke(self._kernel.channels.kernel_try_capture_stdio_handle_atomic)
        if result is not None:
            self._journal_add(JOURNAL_STDIO_HANDLE, 'uplink')
        return result

    @atomic_door
    def kernel_create_feed_projection_atomic(self, policy, reports, deliver=None, on_input_end=None,
                                             deliver_change=None):
        # Журнала нет: проекция живёт на захвате канала и снимается вместе с ним.
        return self._invoke(self._kernel.channels.kernel_create_feed_projection_atomic, policy, reports, deliver,
                            on_input_end, deliver_change)


    # --- rules ---

    @atomic_door
    def kernel_assertion_exists_atomic(self, name):
        return self._invoke(self._kernel.rules.kernel_assertion_exists_atomic, name)

    @atomic_door
    def kernel_assertion_tree_has_async_nodes_atomic(self, tree):
        return self._invoke(self._kernel.rules.kernel_assertion_tree_has_async_nodes_atomic, tree)

    @non_atomic_door
    def kernel_assertion_tree_replace_async_nodes_non_atomic(self, tree, const_or_decision):
        return self._invoke(self._kernel.rules.kernel_assertion_tree_replace_async_nodes_non_atomic, tree, const_or_decision)

    @async_door
    async def kernel_check_assertion_tree_async(self, tree, data=NOT_PROVIDED, context=None):
        return await self._invoke_async(self._kernel.rules.kernel_check_assertion_tree_async, tree, data, context)

    @atomic_door
    def kernel_delete_assertion_atomic(self, name):
        result = self._invoke(self._kernel.rules.kernel_delete_assertion_atomic, name)
        self._journal_drop(JOURNAL_ASSERTION, name)
        return result

    @atomic_door
    def kernel_get_rules_history_settings_atomic(self):
        return self._invoke(self._kernel.rules.kernel_get_rules_history_settings_atomic)

    @atomic_door
    def kernel_get_assertions_atomic(self):
        return self._invoke(self._kernel.rules.kernel_get_assertions_atomic)

    @non_atomic_door
    def kernel_parse_assertion_tree_non_atomic(self, source, format='toml', *, name=None, strict=False):
        return self._invoke(self._kernel.rules.kernel_parse_assertion_tree_non_atomic, source, format, name=name, strict=strict)

    @atomic_door
    @_registration
    def kernel_register_assertion_atomic(self, name, body, schema, sync_allowed, description, *, prose=None, can_run_sync=None, body_async=None, awaits=False, disable_code_protection_because_author_guarantees_safety=False, history_safe=False):
        result = self._invoke(self._kernel.rules.kernel_register_assertion_atomic, name, body, schema, sync_allowed, description, prose=prose, can_run_sync=can_run_sync, body_async=body_async, awaits=awaits, disable_code_protection_because_author_guarantees_safety=disable_code_protection_because_author_guarantees_safety, history_safe=history_safe)
        self._journal_add(JOURNAL_ASSERTION, name)
        return result

    @non_atomic_door
    def kernel_serialize_assertion_tree_non_atomic(self, tree, format='toml'):
        return self._invoke(self._kernel.rules.kernel_serialize_assertion_tree_non_atomic, tree, format)


    # --- tools ---

    @async_door
    async def kernel_delete_tool_async(self, name):
        result = await self._invoke_async(self._kernel.tools.kernel_delete_tool_async, name)
        self._journal_drop(JOURNAL_TOOL, name)
        return result

    @atomic_door
    def kernel_delete_tool_atomic(self, name):
        result = self._invoke(self._kernel.tools.kernel_delete_tool_atomic, name)
        self._journal_drop(JOURNAL_TOOL, name)
        return result

    @atomic_door
    def kernel_find_current_tool_atomic(self):
        return self._invoke(self._kernel.tools.kernel_find_current_tool_atomic)

    @atomic_door
    def kernel_find_tool_atomic(self, text, include_aliases=False):
        return self._invoke(self._kernel.tools.kernel_find_tool_atomic, text, include_aliases)

    @atomic_door
    def kernel_find_tools_atomic(self, pattern, max_results=64):
        return self._invoke(self._kernel.tools.kernel_find_tools_atomic, pattern, max_results)

    @atomic_door
    def kernel_get_execution_lifetime_atomic(self):
        return self._invoke(self._kernel.tools.kernel_get_execution_lifetime_atomic)

    @atomic_door
    def kernel_get_current_activity_atomic(self):
        return self._invoke(self._kernel.tools.kernel_get_current_activity_atomic)

    @atomic_door
    def kernel_get_group_info_atomic(self, group):
        return self._invoke(self._kernel.tools.kernel_get_group_info_atomic, group)

    @atomic_door
    def kernel_get_running_tools_atomic(self):
        return self._invoke(self._kernel.tools.kernel_get_running_tools_atomic)

    @atomic_door
    def kernel_validate_tool_call_atomic(self, params):
        return self._invoke(self._kernel.tools.kernel_validate_tool_call_atomic, params)

    @atomic_door
    def kernel_get_tool_info_atomic(self, name):
        return self._invoke(self._kernel.tools.kernel_get_tool_info_atomic, name)

    @non_atomic_door
    def kernel_prepare_tool_description_non_atomic(self, name, description, arguments=(), *, literal=False):
        return self._invoke(self._kernel.tools.kernel_prepare_tool_description_non_atomic, name, description,
                            arguments, literal=literal)

    @non_atomic_door
    def kernel_render_tool_description_non_atomic(self, info, language=None, **options):
        return self._invoke(self._kernel.tools.kernel_render_tool_description_non_atomic, info, language, **options)

    @non_atomic_door
    @_registration
    def kernel_register_tool_non_atomic(self, name, body, description, arguments=(), **options):
        result = self._invoke(self._kernel.tools.kernel_register_tool_non_atomic, name, body, description, arguments,
                              **options)
        self._journal_add(JOURNAL_TOOL, name)
        return result

    @non_atomic_door
    @_registration
    def kernel_register_agent_room_tool_non_atomic(self, name, description, arguments, root, **options):
        result = self._invoke(self._kernel.tools.kernel_register_agent_room_tool_non_atomic, name, description,
                              arguments, root, **options)
        self._journal_add(JOURNAL_TOOL, name)
        return result

    @atomic_door
    def kernel_get_tools_atomic(self):
        return self._invoke(self._kernel.tools.kernel_get_tools_atomic)

    @atomic_door
    def kernel_get_tools_in_group_atomic(self, group):
        return self._invoke(self._kernel.tools.kernel_get_tools_in_group_atomic, group)

    @atomic_door
    @_registration
    def kernel_register_agent_room_tool_atomic(self, name, description, arguments, root, *, aliases=(), group=None, meta=(), visible=True, required=True, default_timeout, timeout_text=None):
        result = self._invoke(self._kernel.tools.kernel_register_agent_room_tool_atomic, name, description, arguments, root, aliases=aliases, group=group, meta=meta, visible=visible, required=required, default_timeout=default_timeout, timeout_text=timeout_text)
        self._journal_add(JOURNAL_TOOL, name)
        return result

    @atomic_door
    @_registration
    def kernel_register_simple_tool_atomic(self, name, body, description, arguments, categories, *, external, compress_prompt=None, meta=(), aliases=(), group=None, visible=True, required=True, wraps_next_call=False, default_timeout, timeout_text=None):
        result = self._invoke(self._kernel.tools.kernel_register_simple_tool_atomic, name, body, description, arguments, categories, external=external, compress_prompt=compress_prompt, meta=meta, aliases=aliases, group=group, visible=visible, required=required, wraps_next_call=wraps_next_call, default_timeout=default_timeout, timeout_text=timeout_text)
        self._journal_add(JOURNAL_TOOL, name)
        return result

    @atomic_door
    @_registration
    def kernel_register_tool_atomic(self, name, body, description, arguments=(), *, aliases=(), group=None, external=False, meta=(), visible=True, required=True, wraps_next_call=False, default_timeout, timeout_text=None, pause_aware=False):
        result = self._invoke(self._kernel.tools.kernel_register_tool_atomic, name, body, description, arguments, aliases=aliases, group=group, external=external, meta=meta, visible=visible, required=required, wraps_next_call=wraps_next_call, default_timeout=default_timeout, timeout_text=timeout_text, pause_aware=pause_aware)
        self._journal_add(JOURNAL_TOOL, name)
        return result

    @atomic_door
    @_registration
    def kernel_register_tool_room_tool_atomic(self, name, description, arguments=(), root=RoomToolRootCreateParameters(), *, aliases=(), group=None, meta=(), visible=True, required=True, default_timeout, timeout_text=None):
        result = self._invoke(self._kernel.tools.kernel_register_tool_room_tool_atomic, name, description, arguments, root, aliases=aliases, group=group, meta=meta, visible=visible, required=required, default_timeout=default_timeout, timeout_text=timeout_text)
        self._journal_add(JOURNAL_TOOL, name)
        return result

    @atomic_door
    def kernel_set_tool_enabled_atomic(self, name, enabled):
        return self._invoke(self._kernel.tools.kernel_set_tool_enabled_atomic, name, enabled)

    @atomic_door
    def kernel_tool_exists_atomic(self, name):
        return self._invoke(self._kernel.tools.kernel_tool_exists_atomic, name)

    @atomic_door
    def kernel_update_tool_atomic(self, name, changes):
        return self._invoke(self._kernel.tools.kernel_update_tool_atomic, name, changes)


    # --- multimodal ---

    @atomic_door
    def kernel_build_chain_atomic(self, names):
        return self._invoke(self._kernel.multimodal.kernel_build_chain_atomic, names)

    @async_door
    async def kernel_delete_effector_async(self, name):
        result = await self._invoke_async(self._kernel.multimodal.kernel_delete_effector_async, name)
        self._journal_drop(JOURNAL_EFFECTOR, name)
        return result

    @atomic_door
    def kernel_delete_effector_atomic(self, name):
        result = self._invoke(self._kernel.multimodal.kernel_delete_effector_atomic, name)
        self._journal_drop(JOURNAL_EFFECTOR, name)
        return result

    @atomic_door
    def kernel_effector_exists_atomic(self, name):
        return self._invoke(self._kernel.multimodal.kernel_effector_exists_atomic, name)

    @non_atomic_door
    def kernel_detect_content_type_or_ambiguity_non_atomic(self, chunk, extension=None):
        return self._invoke(self._kernel.multimodal.kernel_detect_content_type_or_ambiguity_non_atomic, chunk, extension)

    @async_door
    async def kernel_detect_content_type_or_ambiguity_async(self, chunk, extension=None):
        return await self._invoke_async(self._kernel.multimodal.kernel_detect_content_type_or_ambiguity_async, chunk, extension)

    @atomic_door
    def kernel_find_effectors_atomic(self, pattern, max_results=1):
        return self._invoke(self._kernel.multimodal.kernel_find_effectors_atomic, pattern, max_results)

    @non_atomic_door
    def kernel_find_route_non_atomic(self, source, target, *, max_steps=None, use_analyzers=False, use_generators=False, synchronous=False, preferred_execution=None):
        return self._invoke(self._kernel.multimodal.kernel_find_route_non_atomic, source, target, max_steps=max_steps, use_analyzers=use_analyzers, use_generators=use_generators, synchronous=synchronous, preferred_execution=preferred_execution)

    @non_atomic_door
    def kernel_get_chunk_tokens_non_atomic(self, chunk, unknown=-1, *, estimator=None, upper_bound=False):
        return self._invoke(self._kernel.multimodal.kernel_get_chunk_tokens_non_atomic, chunk, unknown, estimator=estimator, upper_bound=upper_bound)

    @non_atomic_door
    def kernel_get_chunks_tokens_non_atomic(self, chunks, fallback=None, *, estimator=None, upper_bound=False):
        return self._invoke(self._kernel.multimodal.kernel_get_chunks_tokens_non_atomic, chunks, fallback, estimator=estimator, upper_bound=upper_bound)

    @atomic_door
    def kernel_get_effectors_atomic(self):
        return self._invoke(self._kernel.multimodal.kernel_get_effectors_atomic)

    @atomic_door
    def kernel_get_effector_atomic(self, name):
        return self._invoke(self._kernel.multimodal.kernel_get_effector_atomic, name)

    @non_atomic_door
    def kernel_get_message_tokens_non_atomic(self, message, fallback=None, *, estimator=None, upper_bound=False):
        return self._invoke(self._kernel.multimodal.kernel_get_message_tokens_non_atomic, message, fallback, estimator=estimator, upper_bound=upper_bound)

    @non_atomic_door
    def kernel_get_messages_tokens_non_atomic(self, messages, fallback=None, *, estimator=None, upper_bound=False):
        return self._invoke(self._kernel.multimodal.kernel_get_messages_tokens_non_atomic, messages, fallback, estimator=estimator, upper_bound=upper_bound)

    @atomic_door
    def kernel_normalize_type_hint_atomic(self, hint):
        return self._invoke(self._kernel.multimodal.kernel_normalize_type_hint_atomic, hint)

    @atomic_door
    @_registration
    def kernel_register_effector_atomic(self, effector):
        result = self._invoke(self._kernel.multimodal.kernel_register_effector_atomic, effector)
        self._journal_add(JOURNAL_EFFECTOR, effector.name)
        return result


check_context_doors(ModuleContext)
