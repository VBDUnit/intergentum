# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`KernelModuleManager` — обнаружение и загрузка модулей, контексты, публичные функции, выгрузка при завершении
(концепт 060; арх 060; арх 070 §2 п.6, §6; ТЗ 1.13 §1–§2; записка `design_modules_manager.md`).

Шасси (навык `kernel` §9): реестр записей модулей (`EntityRegistry`), реестр публичных функций, табель; ни одного
модуля менеджер не знает по имени. Загрузка — явной дверью `kernel_load_modules_non_atomic` после сборки `Kernel`
(ТЗ §1 п.8): обнаружение актами → табель и целостность → проходы по зависимостям и приоритету → для каждого модуля
три такта: атомарно «объявить» (событие под замком), вне замка импорт/контекст/`init` под кадром и перехватом,
атомарно «зачесть». Выгрузка — только при завершении системы (`unload_all_async` из `kernel_shutdown_async`), в
обратном порядке загрузки, по ТЗ §1 п.9: двери закрыты → тулы остановлены и дождались → эффекторы дождались →
`unload(ctx)` → остатки журнала контекста в обратном порядке → страховочная зачистка по владельцу → карантин →
контекст погашен. Политика ошибок — заглушка до захода 16 (ТЗ §1 п.14).
"""
import asyncio
import copy
from contextlib import nullcontext
import dataclasses
import functools
import inspect
import os
import traceback

from kernel import system_acts
from kernel.action_context import (ActionFrame, FRAME_MODULE_FUNCTION, FRAME_PUBLIC_FUNCTION, FRAME_TASK, KERNEL_IDENTITY,
                                   current_identity, current_module, frame_scope)
from kernel.atomic import KernelGateError, atomic_operation
from kernel.blocks import normalize_path
from kernel.acts.errors import ActNotRegisteredError, ActRegistrationError
from kernel.activities.model import MetaChangePayload
from kernel.entities.meta import CARRIER_MODULE, DOOR_MODULE, Meta, MetaMutation, meta_route, set_meta_route
from kernel.events import declare_operation_events
from kernel.registry import emit_registry_after, emit_registry_before
from kernel.events.errors import EventKindError, SubscriptionError
from kernel.lib.names import check_identifier, check_not_kernel_name
from kernel.settings import KERNEL_DEFAULTS_PATH
from kernel.lib.settings_markup import blocks, matches_secret, scan, secret_patterns
from kernel.lib.settings_path import dotted_key
from kernel.lib.settings_text import parse_toml
from kernel.lib.toml_update import update_values
from kernel.lib.validation import ValidationError, validate
from kernel.integrity import IntegrityChecker, digest
from kernel.acts import names as act_names
from kernel.modules import discovery, loader, protected, remote
from kernel.modules import protected_remote, settings_bindings, settings_secrets
from kernel.modules.protected_container import ProtectedContainerBridge
from kernel.modules.settings_model import KERNEL_SECTION_MODULE, Settings, build_settings
from kernel.modules.settings_store import SettingsStore, render_current, settings_section
from kernel.modules.settings_watch import SettingsWatcher
from kernel.modules.context import (JOURNAL_ACT, JOURNAL_ASSERTION, JOURNAL_CAPTURE_CONTEXT, JOURNAL_EFFECTOR, JOURNAL_EVENT_KIND,
                                    JOURNAL_FS_WATCHER, JOURNAL_REQUEST_HANDLER, JOURNAL_RUN_HOLD, JOURNAL_ACT_BLOCK, JOURNAL_STDIO_HANDLE,
                                    JOURNAL_PUBLIC_FUNCTION, JOURNAL_SHADOW, JOURNAL_SUBSCRIPTION, JOURNAL_TOOL,
                                    ModuleContext)
from kernel.modules.errors import (ProtectedSettingsError, ProtectedSettingsUnavailableError, ProtectedSettingsFileError, ModuleContextTransferError, ModuleLoadError, ModuleNotLoadedError,
                                   ModuleSettingsError, ModuleUnloadingError, ModulesAlreadyLoadedError,
                                   PublicFunctionClassError, PublicFunctionNotFoundError,
                                   PublicFunctionRegistrationError, SettingsChangedError)
from kernel.modules.model import (ALL_MODULES_LOADED, KERNEL_SETTINGS_TARGET, MODULE_SETTINGS_CHANGED, ModuleSettingsChangedPayload, FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_CLASSES, PREPARE_UNLOAD, SettingsWriteOutcome,
                                  FUNCTION_NON_ATOMIC, KERNEL_SECTIONS, MODULE_LOADED, MODULE_LOADING,
                                  MODULE_UNLOADED, MODULE_UNLOADING, SETTINGS_FILE, STATE_DISABLED, STATE_DISCOVERED, STATE_LOADING,
                                  STATE_FAILED, STATE_LOADED, STATE_MISSING, STATE_UNLOADED, STATE_UNLOADING, STATES,
                                  SYSTEM_SHUTTING_DOWN, LoadReport, ModuleEventPayload, ModuleInfo, ModulesPayload,
                                  ModulesTable, PublicFunctionInfo)
from kernel.notifications import SEVERITY_ERROR, SEVERITY_INFO, SEVERITY_WARNING
from kernel.registry import EntityRegistry, wait_idle_async
from kernel.subsystem import KernelSubsystem
from kernel.tasks import schedule_or_defer_detached_kernel_task
from kernel.tools.errors import ToolInUseError, ToolNotFoundError
from sync import settings as sync_settings
from sync.async_floor import AsyncAutoResetEvent, AsyncLock
from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentDict
from kernel.errors.boundary import report_boundary
from kernel.errors.kinds import ErrorKind
from sync.base import deadline_sanity
from sync.errors import WaitExhaustedError
from sync.tasks import TaskHandle
from sync.threads import run_blocking
from kernel.multimodal.errors import EffectorInUseError, EffectorNotRegisteredError
from kernel.rules.errors import AssertionRegistrationError

#: Метасловарь модуля (ТЗ 1.15и, пакет В: для любого словаря — событие ядра).
CHANGE_MODULE_META = declare_operation_events('kernel_change_module_meta_atomic')


#: Значения нет (не путать с `None` — у настроек ядра это законное значение).
_ABSENT = object()


def _merge_entities(origin, mine, fresh):
    """Трёхстороннее слияние набора сущностей: `origin` — набор при чтении копии, `mine` — в копии, `fresh` — на
    диске сейчас. Сущность и поле, которых копия не меняла, — из свежего; изменённые копией — из копии; удалённая
    копией сущность удаляется."""
    out = copy.deepcopy(fresh)
    for name in set(origin) | set(mine):
        before, after = origin.get(name), mine.get(name)
        if before == after:
            continue
        if after is None:
            out.pop(name, None)
            continue
        if not isinstance(after, dict) or not isinstance(before, dict) or not isinstance(out.get(name), dict):
            out[name] = copy.deepcopy(after)
            continue
        entity = out[name]
        for field in set(before) | set(after):
            if before.get(field, _ABSENT) == after.get(field, _ABSENT):
                continue
            if field in after:
                entity[field] = copy.deepcopy(after[field])
            else:
                entity.pop(field, None)
    return out


def _leaf_paths(tree, path=()):
    """Пути листьев дерева (части — как в дереве)."""
    out = []
    for key, value in tree.items():
        if isinstance(value, dict):
            out.extend(_leaf_paths(value, path + (key,)))
        else:
            out.append(path + (key,))
    return out


def _leaves(tree, path=()):
    """Пары «путь листа → значение»."""
    out = []
    for key, value in tree.items():
        if isinstance(value, dict):
            out.extend(_leaves(value, path + (key,)))
        else:
            out.append((path + (key,), value))
    return out


def _changed_keys(before, after, prefix=()):
    """Ключи `секция.ключ` (верхний уровень — просто `ключ`), чьё значение изменилось, появилось или пропало."""
    out = []
    for name in set(before) | set(after):
        old, new = before.get(name), after.get(name)
        if isinstance(old, dict) and isinstance(new, dict):
            out.extend(_changed_keys(old, new, (*prefix, name)))
        elif old != new:
            out.append(dotted_key((*prefix, name)))
    return out


class _ModuleRecord:
    """Запись реестра модулей (внутренняя; наружу — `ModuleInfo`)."""

    __slots__ = ('name', 'path', 'folder_name', 'manifest', 'entry', 'settings', 'tool_timeouts', 'unsafe', 'state',
                 'failure', 'context', 'functions', 'meta', 'order', 'active_calls')

    def __init__(self, candidate, entry):
        self.name = candidate.name
        self.path = candidate.path
        self.folder_name = candidate.folder_name
        self.manifest = candidate.manifest
        self.entry = entry
        self.settings = candidate.settings
        self.tool_timeouts = candidate.tool_timeouts
        self.unsafe = candidate.unsafe
        self.state = STATE_DISCOVERED
        self.failure = None
        self.context = None
        self.functions = None
        self.meta = Meta(DOOR_MODULE, f'module:{candidate.name}', carrier=(CARRIER_MODULE, candidate.name))
        self.order = None
        #: Живые вызовы публичных функций модуля (вердикт к отчёту 1.13, в.3): выгрузка ждёт нуля до дедлайна.
        self.active_calls = Atomic(0)

    @property
    def critical(self):
        return self.entry.critical

    @property
    def requires(self):
        return tuple(dep.casefold() for dep in self.manifest.requires_modules) if self.manifest is not None else ()

    def info(self):
        manifest = self.manifest
        return ModuleInfo(self.name, self.path, self.critical, self.entry.files is not None, self.unsafe,
                          manifest.priority if manifest is not None else 0.0, self.requires,
                          manifest.disabled if manifest is not None else False, self.state, self.failure,
                          self.active_calls.get())


@dataclasses.dataclass(frozen=True, slots=True)
class _PublicFunction:
    module: str
    name: str
    function: object
    description: str
    function_class: str
    catch_errors: bool = False

    def info(self):
        try:
            signature = str(inspect.signature(self.function))
        except (TypeError, ValueError):
            signature = '(…)'
        return PublicFunctionInfo(self.module, self.name, self.description, self.function_class, signature,
                                  self.catch_errors)


async def _module_task(module, name, fn, args):
    """Тело задачи модуля под кадром «задача» с его идентичностью (поверх кадра задачи ядра)."""
    with frame_scope(ActionFrame(kind=FRAME_TASK, module=module, entity=name)):
        return await fn(*args)


class KernelModuleManager(KernelSubsystem):
    """Подсистема модулей: реестр, загрузка проходами, контексты, публичные функции, выгрузка при завершении."""

    def __init__(self, kernel):
        super().__init__(kernel, 'modules')
        settings = kernel.settings
        self._registry = EntityRegistry('modules.registry')              # имя → `_ModuleRecord`
        self._functions = EntityRegistry('modules.public_functions')    # (модуль, имя) → `_PublicFunction`
        #: Регистр путей — по платформе (акт `sys.platform` в `_start`), как у менеджера блоков и наблюдателя ФС.
        self._case_insensitive_paths = False
        #: Защищённые настройки модулей (ТЗ `TZ_kernel_protected_settings`): файлы в папках модулей, ключ рядом с ядром.
        self._protected = protected.ProtectedStore(kernel, self._notify)
        #: Миры в контейнерах: ребёнку — запросы вверх, родителю — ответы детям (ТЗ там же, §2.5).
        self._protected_bridge = ProtectedContainerBridge(kernel, self)
        self._table = ModulesTable()
        self._loaded_once = False
        self._order = []                                                # имена в порядке загрузки
        self._allow_unsafe = settings.modules_allow_unsafe
        self._unload_timeout = settings.modules_unload_timeout
        self._init_warning = settings.modules_init_warning
        self._wait_public_calls = settings.modules_unload_wait_public_calls
        self._quantum = settings.tools_wait_quantum
        self._calls_changed = AsyncAutoResetEvent(name='modules.calls_changed')
        #: Живые фоновые задачи модулей: номер → (модуль, ручка) — до `unload(ctx)` их отменяют и дожидаются.
        self._module_tasks = ConcurrentDict('modules.tasks')
        self._module_task_ids = Atomic(0)
        #: Текущие настройки в папке пользователя (ТЗ `TZ_kernel_settings_storage_and_timers`): пути, чтение, запись.
        self._settings_store = SettingsStore(kernel, self._notify)
        #: Слитые значения целей, с которыми сравнивается следующее изменение файлов (`None` — ядро).
        self._settings_seen = ConcurrentDict('modules.settings_seen')
        #: Слияние и сравнение с прошлым — по одному (дверь записи и наблюдатель): иначе слияние по старым файлам
        #: могло бы лечь в «виденное» позже свежего и выпустить устаревшее событие (ТЗ §10 п.1).
        self._settings_refresh = AsyncLock('modules.settings_refresh')
        #: Сменённые секреты по цели (`{модуль: frozenset путей «секция.ключ»}`) — до ближайшего слияния: в слитых
        #: значениях у секрета всегда `""`, сравнение их смены не видит (ТЗ §10 п.5).
        self._secret_changes = ConcurrentDict('modules.settings_secret_changes')
        #: Наблюдатель файлов настроек (ТЗ `TZ_kernel_settings_live` К3): изменение → событие, решает модуль.
        self._settings_watch = SettingsWatcher(kernel, self._settings_store, self._settings_file_changed_async,
                                               self._notify)

    # --- сборка ---

    def _start(self):
        self._settings_watch.bind_acts()
        self._settings_store.bind_acts()
        platform = self._kernel.acts.kernel_get_act_atomic(act_names.PLATFORM_ACT_NAME).run().value
        self._case_insensitive_paths = platform.system == 'Windows'
        self._protected.bind_acts(self._kernel.acts)
        self._protected_bridge.register()
        self._kernel.events.set_owner_criticality_resolver(self._is_critical)
        errors = self._kernel.errors_or_none
        if errors is not None:
            errors.set_owner_criticality_resolver(self._is_critical)
        set_meta_route(CARRIER_MODULE, self.kernel_change_module_meta_atomic)

    @atomic_operation('modules.change_module_meta')
    def kernel_change_module_meta_atomic(self, meta, mutation):
        """Дверь меты модуля: «перед» (вето) → мутация под замком словаря со сбором «было → стало» → словарь отпущен
        → «после» с изменениями; носитель — `('module', имя)`. Только ядру: модуль меняет мету её методами."""
        if not isinstance(mutation, MetaMutation):
            raise TypeError('мутация меты — MetaMutation')
        events, carrier, description = self._kernel.events, meta.carrier, mutation.description
        emit_registry_before(events, CHANGE_MODULE_META[0],
                             lambda: MetaChangePayload(carrier=carrier, meta=meta, change=description))
        changes = []
        result = meta.apply_to_store(mutation, changes)
        emit_registry_after(events, CHANGE_MODULE_META[1],
                            lambda: MetaChangePayload(carrier=carrier, meta=meta, change=description,
                                                      changes=tuple(changes)), self._notify, 'modules.veto_ignored')
        return result

    def _on_event_loop_attached(self, loop):
        self._settings_watch.start(loop)
        return 0

    async def _shutdown_async(self):
        await self._settings_watch.stop_async()

    def _shutdown(self):
        self._settings_watch.stop()
        if meta_route(CARRIER_MODULE) == self.kernel_change_module_meta_atomic:
            set_meta_route(CARRIER_MODULE, None)
        loaded = [record.name for record in self._registry.values() if record.state == STATE_LOADED]
        if loaded:
            self._notify(SEVERITY_WARNING, 'modules.shutdown_without_unload',
                         f'синхронное завершение ядра при загруженных модулях ({", ".join(loaded)}): unload не '
                         f'вызывался — штатное завершение идёт через kernel_shutdown_async')
        for record in self._registry.values():
            if record.context is not None:
                record.context._kill()

    def _is_critical(self, owner):
        record = self._registry.get(owner.casefold() if isinstance(owner, str) else owner)
        return record is not None and record.critical

    def _events(self):
        return self._kernel.events

    def _emit(self, event, factory):
        self._events().kernel_emit_lazy_atomic(event, factory).warn_if_vetoed(self._notify, 'modules.veto_ignored')

    # --- загрузка (явная дверь, вне замка; такты — атомарные операции) ---

    def kernel_load_modules_non_atomic(self, directory, table=None):
        """Загрузить модули папки по табелю (арх 070 §2 п.6): обнаружение → табель и целостность → проходы →
        «все модули загружены». Критическая проблема — `ModuleLoadError` со всеми найденными проблемами. Зовёт
        до-ядерный `main` один раз; модулям через контекст не отдаётся."""
        if self._loaded_once:
            raise ModulesAlreadyLoadedError('модули уже загружались: смена состава модулей — рестарт системы')
        self._loaded_once = True
        try:
            self._table = ModulesTable.from_raw(table if table is not None else {})
        except (ValidationError, TypeError) as error:
            raise ModuleLoadError((f'табель модулей не по форме: {error}',)) from None
        fatal = []
        try:
            candidates, skipped = discovery.discover(self._kernel.acts, directory)
        except OSError as error:                         # папки нет, не папка, нет прав — критическая проблема загрузки
            raise ModuleLoadError((f'папка модулей не читается: {error}',)) from None
        for folder in skipped:
            self._notify(SEVERITY_INFO, 'modules.folder_skipped', f'папка «{folder}» без main.py — не модуль')
        discovery.check_infinite_priority(candidates)
        for candidate in candidates:
            if candidate.unsafe and candidate.problem is None and not self._allow_unsafe:
                candidate.problem = ('небезопасный модуль (папка unsafe_* / *_unsafe) при выключенной настройке '
                                     'modules_allow_unsafe не грузится')
                self._notify(SEVERITY_ERROR, 'modules.unsafe_refused', f'«{candidate.folder_name}»: {candidate.problem}')
            elif candidate.problem is not None:
                self._notify(SEVERITY_ERROR, 'modules.candidate_rejected', f'«{candidate.folder_name}»: {candidate.problem}')
            if candidate.problem is not None and self._table.entry(candidate.name).critical:
                fatal.append(f'критический модуль «{candidate.name}» ({candidate.folder_name}): {candidate.problem}')
        winners, losers, collision_fatal = discovery.resolve_collisions(candidates, self._table)
        fatal.extend(collision_fatal)
        for loser, text in losers:
            loser.problem = text
        for text in {text for _, text in losers}:
            self._notify(SEVERITY_ERROR, 'modules.name_collision', text)
        for candidate in candidates:
            if candidate.problem is None and winners.get(candidate.name) is candidate:
                self._harvest_secrets_at_load(candidate)
        records = self._register_records_atomic(candidates, winners)
        for name in self._table.critical_names():
            record = records.get(name)
            if record is None:
                fatal.append(f'критический модуль «{name}» не найден в папке модулей')
            elif record.state == STATE_DISABLED:
                fatal.append(f'критический модуль «{name}» отключён настройкой [module].disabled — считается отсутствующим')
        self._check_integrity(records, fatal)
        if fatal:
            raise ModuleLoadError(fatal)
        # Проходы не обрываются на первой критической проблеме (ТЗ 1.15ж, пакет 6.21; вердикт 5.3 а): все проблемы —
        # одним списком; загруженные к этому моменту модули выгрузит завершение ядра (`kernel_shutdown_async`).
        report = self._run_passes(records, fatal)
        if fatal:
            raise ModuleLoadError(fatal)
        self._watch_settings(records)
        self._finish_loading_atomic()
        return report

    # --- настройки на ходу (ТЗ `TZ_kernel_settings_live` К3; решение архитектора 21.10) ---

    def _watch_settings(self, records):
        """Поставить под наблюдение оба файла каждой цели — умолчания (их меняет `git pull`) и текущий (его может ещё не
        быть); с чем сравнивать — слитые значения на момент загрузки."""
        for record in records.values():
            if record.state == STATE_LOADED:
                self._settings_seen.set(record.name, copy.deepcopy(record.settings))
                self._settings_watch.watch(os.path.join(record.path, SETTINGS_FILE), record.name)
                self._watch_current(record.name)
        if self._kernel.launch_configuration is not None:
            self._settings_seen.set(KERNEL_SETTINGS_TARGET, self._kernel_values())
            self._settings_watch.watch(KERNEL_DEFAULTS_PATH, None)
            self._watch_current(None)

    def _watch_current(self, target):
        path = self._settings_store.current_path(target)
        if path is not None:
            self._settings_watch.watch(path, target)

    def _kernel_values(self):
        """Слитые значения ядра (умолчания поставки и текущий файл) — словарь имён `KernelSettings`."""
        settings = self._build_settings(None, with_current=True, caller=KERNEL_IDENTITY)[0]
        return settings.values()

    async def _settings_file_changed_async(self, target):
        """Файл цели изменился (наблюдатель) либо его записала дверь: слить заново и, если значения другие, — у ядра
        применить своё (`KernelConfig`), затем событие; у модуля — событие под замком. Значения те же — ничего: лишних
        событий и рекурсии модуль на своей же записи не получает (ТЗ §10 п.1)."""
        async with self._settings_refresh.held(self._kernel.is_alive):
            await self._refresh_settings_async(target)

    async def _refresh_settings_async(self, target):
        key = KERNEL_SETTINGS_TARGET if target is None else target
        if target is not None:
            record = self._registry.get(target.casefold())
            if record is None or record.state != STATE_LOADED:
                return
            await self._harvest_current_secrets_async(target)
        secrets = self._secret_changes.try_remove(target)[1] or frozenset() if target is not None else frozenset()
        settings = (await self._build_settings_async(target, with_current=True, caller=KERNEL_IDENTITY, report=True))[0]
        values = settings.values()
        found, previous = self._settings_seen.try_get(key)
        previous = previous if found else {}
        if values == previous and not secrets:
            return
        self._settings_seen.set(key, copy.deepcopy(values))
        if target is None:
            # Ядру — только изменившиеся имена: живой объект настроек мог собраться не из этих файлов (встраивание).
            changed = {name: value for name, value in values.items() if previous.get(name, _ABSENT) != value}
            await self._kernel.config.apply_file_values_async(changed)
            self._kernel_settings_changed_atomic(values, previous)
        else:
            status = {dotted_key(path): (settings.has_secret_field(path) and settings.node(path).secret_set,
                                         settings.secret_binding(path)) for path in secrets}
            self._module_settings_changed_atomic(target, values, previous, status)

    def _note_secret_changes(self, name, paths):
        paths = frozenset(paths)
        if paths:
            self._secret_changes.add_or_update(name, paths, lambda before: before | paths)

    @atomic_operation('modules.kernel_settings_changed')
    def _kernel_settings_changed_atomic(self, values, previous):
        changed = tuple(sorted(_changed_keys(previous, values)))
        self._kernel.events.kernel_emit_atomic(MODULE_SETTINGS_CHANGED, ModuleSettingsChangedPayload(
            module=KERNEL_SETTINGS_TARGET, values=copy.deepcopy(values), changed=changed))

    @atomic_operation('modules.module_settings_changed')
    def _module_settings_changed_atomic(self, name, values, previous, secrets=frozenset()):
        """Файл модуля изменился: паспорт `[module]` — только перезапуском (WARNING, ничего не применяется);
        `[tool_timeouts]` — ядра, применяется сразу; остальное — событием, копию модуль подменит сам («принял»)."""
        record = self._registry.get(name.casefold())
        if record is None or record.state != STATE_LOADED:
            return
        if values.get('module', {}) != record.settings.get('module', {}):
            self._notify(SEVERITY_WARNING, 'modules.settings_passport_changed',
                         f'в настройках модуля «{name}» изменена секция [module] — паспорт модуля меняется только '
                         f'перезапуском; изменения файла не применены')
            return
        timeouts = values.get('tool_timeouts', {})
        if timeouts != record.tool_timeouts:
            try:
                timeouts = discovery.tool_timeouts_of(values)
            except ValueError as error:
                self._notify(SEVERITY_WARNING, 'modules.settings_timeouts_rejected',
                             f'настройки модуля «{name}»: {error} — прежние таймауты тулов остаются')
            else:
                record.tool_timeouts = dict(timeouts)
                record.settings['tool_timeouts'] = dict(timeouts)
                self._kernel.tools.set_module_timeout_overrides(name, timeouts)
        own_before = {key: value for key, value in previous.items() if key not in KERNEL_SECTIONS}
        own_after = {key: value for key, value in values.items() if key not in KERNEL_SECTIONS}
        changed = tuple(sorted(set(_changed_keys(own_before, own_after)) | set(secrets)))
        if changed:
            self._kernel.events.kernel_emit_atomic(MODULE_SETTINGS_CHANGED, ModuleSettingsChangedPayload(
                module=name, values=copy.deepcopy(own_after), changed=changed, secret_status=dict(secrets)))

    @atomic_operation('modules.accept_settings')
    def kernel_accept_module_settings_atomic(self, name, values):
        """Модуль принял новые значения своих настроек (обычно — из события изменения файла): копия ядра, которую
        отдаёт `kernel_get_module_settings_atomic`, становится ими; секции ядра (`[module]`, `[tool_timeouts]`)
        остаются ядра."""
        record = self._record(name)
        if not isinstance(values, dict):
            raise ModuleSettingsError(f'настройки модуля «{name}»: принимается словарь значений, получено '
                                      f'{type(values).__name__}')
        kept = {key: value for key, value in record.settings.items() if key in KERNEL_SECTIONS}
        accepted = {key: copy.deepcopy(value) for key, value in values.items() if key not in KERNEL_SECTIONS}
        accepted.update(kept)
        record.settings = accepted

    @atomic_operation('modules.register_records')
    def _register_records_atomic(self, candidates, winners):
        records = {}
        for candidate in candidates:
            entry = self._table.entry(candidate.name)
            record = _ModuleRecord(candidate, entry)
            if candidate.problem is not None:
                record.state, record.failure = STATE_FAILED, candidate.problem
            elif winners.get(candidate.name) is not candidate:
                record.state, record.failure = STATE_FAILED, 'коллизия имени: остался другой модуль'
            elif candidate.manifest.disabled:
                record.state = STATE_DISABLED
                self._notify(SEVERITY_INFO, 'modules.disabled', f'модуль «{candidate.name}» отключён настройкой')
            key = candidate.name
            if record.state == STATE_FAILED and self._registry.contains(key):
                key = f'{candidate.name}@{candidate.folder_name}'
                record.name = key
            self._registry.set(key, record)
            if record.state != STATE_FAILED or candidate.name not in records:
                records.setdefault(candidate.name, record)
        return records

    def _check_integrity(self, records, fatal):
        checker = IntegrityChecker(self._kernel.acts)
        for name, record in records.items():
            if record.state != STATE_DISCOVERED or record.entry.files is None:
                continue
            report = checker.check(record.path, record.manifest.hash_include, record.manifest.hash_exclude,
                                   record.entry.files)
            if report.ok:
                continue
            text = f'модуль «{name}»: перечень файлов не сошёлся с табелем — {report.describe()}'
            self._notify(SEVERITY_ERROR, 'modules.integrity_failed', text)
            self._set_state_atomic(record, STATE_FAILED, text)
            if record.critical:
                fatal.append(text)

    def _run_passes(self, records, fatal):
        """Проходы (арх 060 «Порядок загрузки»): грузится первый готовый проход, порядок пересчитывается — упавший
        модуль делает зависящих от него неготовыми; остаток без готовых — цикл или цепная реакция."""
        remaining = {name: record for name, record in records.items() if record.state == STATE_DISCOVERED}
        loaded = []
        failed = {name: record.failure for name, record in records.items() if record.state == STATE_FAILED}
        while remaining:
            requires = {name: record.requires for name, record in remaining.items()}
            priority = {name: record.manifest.priority for name, record in remaining.items()}
            passes, stuck = loader.order_passes(tuple(remaining), requires, priority, loaded)
            if not passes:
                self._fail_stuck(stuck, remaining, records, loaded, failed, fatal)
                break
            for name in passes[0]:
                record = remaining.pop(name)
                if self._load_one(record, fatal):
                    loaded.append(name)
                else:
                    failed[name] = record.failure
        return LoadReport(tuple(loaded), failed)

    def _fail_dependent(self, record, records, unmet, failed, fatal):
        reasons = []
        for dep in unmet:
            dep_record = records.get(dep)
            if dep_record is None:
                reasons.append(f'зависимость «{dep}» не найдена')
            elif dep_record.state == STATE_DISABLED:
                reasons.append(f'зависимость «{dep}» отключена')
            else:
                reasons.append(f'зависимость «{dep}» не загружена: {dep_record.failure}')
        text = f'модуль «{record.name}» не загружен — ' + '; '.join(reasons)
        self._notify(SEVERITY_ERROR, 'modules.dependency_unmet', text)
        self._set_state_atomic(record, STATE_FAILED, text)
        failed[record.name] = text
        if record.critical:
            fatal.append(text)

    def _fail_stuck(self, stuck, remaining, records, loaded, failed, fatal):
        """Застрявшие: сначала волнами отваливаются те, чья зависимость не грузится (нет, отключена, упала) — с
        корневой причиной по цепочке; что осталось — замкнуто в цикл."""
        pending = {name: remaining.pop(name) for name in stuck}
        changed = True
        while changed:
            changed = False
            for name, record in tuple(pending.items()):
                unmet = [dep for dep in record.requires if dep not in loaded and dep not in pending]
                if unmet:
                    del pending[name]
                    self._fail_dependent(record, records, unmet, failed, fatal)
                    changed = True
        if pending:
            names = ', '.join(sorted(pending))
            text = f'цикл зависимостей: {names} — порядка загрузки не существует'
            self._notify(SEVERITY_ERROR, 'modules.dependency_cycle', text)
            for record in pending.values():
                self._set_state_atomic(record, STATE_FAILED, text)
                failed[record.name] = text
            if any(record.critical for record in pending.values()):
                fatal.append(text)

    def _load_one(self, record, fatal):
        """Три такта загрузки одного модуля; `True` — загружен. Провал критического — в `fatal`, не исключением."""
        name = record.name
        self._announce_atomic(record, MODULE_LOADING, STATE_LOADING)
        try:
            main = loader.import_main(name, record.path)
            record.functions = loader.protocol_functions(main, name)
        except loader.ModuleImportError as error:
            text = str(error)
            self._notify(SEVERITY_ERROR, 'modules.candidate_rejected', text)
            self._set_state_atomic(record, STATE_FAILED, text)
            if record.critical:
                fatal.append(text)
            return False
        context = ModuleContext(self._kernel, self, name)
        record.context = context
        if record.tool_timeouts:
            self._kernel.tools.set_module_timeout_overrides(name, record.tool_timeouts)
        started = system_acts.monotonic()
        error_text, error, carry_on = self._call_protocol(record, 'init', ErrorKind.MODULE_INIT_ERROR, context)
        if error_text is not None:
            text = f'init модуля «{name}» упал: {error_text}'
            if self._kernel.errors_or_none is None:
                self._notify(SEVERITY_ERROR, 'modules.init_failed', text)
            with frame_scope(ActionFrame(kind=FRAME_MODULE_FUNCTION, module=name, entity='rollback')):
                self._remove_leftovers(record)
                self._sweep_owner(record)
            context._kill()
            self._set_state_atomic(record, STATE_FAILED, text)
            if record.critical:
                fatal.append(text)
            if not carry_on:
                raise error                     # строгий режим: откат сделан — исключение загрузке (080 §2)
            return False
        elapsed = system_acts.monotonic() - started
        if self._init_warning and elapsed > self._init_warning:
            self._notify(SEVERITY_WARNING, 'modules.slow_init',
                         f'init модуля «{name}» занял {elapsed:.3f} с (порог {self._init_warning} с): тяжёлое — по '
                         f'событию «все модули загружены», не в init')
        self._loaded_atomic(record)
        return True

    def call_state(self, module, function_name, *args):
        """Опрос одной функции состояния модуля для кадра снимка (1.15б, записка §5.5): `(результат | STATE_MISSING,
        секунды, текст ошибки | None)`; функция зовётся под кадром `module_function` с контекстом модуля первым
        аргументом, время — монотонным атомарным актом (под замком ядра можно). Модуль не загружен — `None`."""
        record = self._registry.get(module.casefold() if isinstance(module, str) else None)
        if record is None or record.state != STATE_LOADED or record.functions is None:
            return None
        function = record.functions[function_name]
        started = system_acts.monotonic()
        with frame_scope(ActionFrame(kind=FRAME_MODULE_FUNCTION, module=record.name, entity=function_name)):
            try:
                result = function(record.context, *args)
            except Exception as error:
                # Функция состояния «не ответила» (080 §2): доклад; строгий режим — исключение снятию кадра.
                if not report_boundary(self._kernel, error, ErrorKind.MODULE_STATE_ERROR, culprit=record.name,
                                       where=f'{function_name} модуля «{record.name}»'):
                    if self._kernel.errors_or_none is not None:
                        raise
                return STATE_MISSING, system_acts.monotonic() - started, f'{type(error).__name__}: {error}'
        return result, system_acts.monotonic() - started, None

    def collect_states(self, function_name, arguments_of):
        """Опрос функции состояния у всех загруженных модулей в порядке загрузки: `((имя, результат | STATE_MISSING,
        секунды, текст ошибки | None), …)`; `arguments_of(имя)` — аргументы после контекста."""
        out = []
        for name in self._order:
            record = self._registry.get(name)
            if record is None or record.state != STATE_LOADED:
                continue
            outcome = self.call_state(record.name, function_name, *arguments_of(record.name))
            if outcome is not None:
                out.append((record.name,) + outcome)
        return tuple(out)

    def _call_protocol(self, record, function_name, kind, *args):
        """Вызов одной из восьми функций под кадром и перехватом (080 слой 1) → `(текст ошибки, исключение, продолжать)`
        или `(None, None, True)`. Доклад — воронкой с классом `kind` и модулем-виновником; «продолжать» — нет в строгом
        режиме: вызывающая операция сначала доводит свою уборку, потом перебрасывает исключение (080 §2). Ядро без
        воронки — продолжать, оповещение даёт вызывающий."""
        function = record.functions[function_name]
        with frame_scope(ActionFrame(kind=FRAME_MODULE_FUNCTION, module=record.name, entity=function_name)):
            try:
                function(*args)
            except Exception as error:
                text = f'{type(error).__name__}: {error}\n{traceback.format_exc()}'
                if self._kernel.errors_or_none is None:
                    return text, error, True
                carry_on = report_boundary(self._kernel, error, kind, culprit=record.name,
                                           where=f'{function_name} модуля «{record.name}»')
                return text, error, carry_on
        return None, None, True

    @atomic_operation('modules.announce')
    def _announce_atomic(self, record, event, state):
        record.state = state
        self._emit(event, lambda: ModuleEventPayload(module=record.name, state=state))

    @atomic_operation('modules.set_state')
    def _set_state_atomic(self, record, state, failure=None):
        record.state = state
        if failure is not None:
            record.failure = failure

    @atomic_operation('modules.loaded')
    def _loaded_atomic(self, record):
        record.state = STATE_LOADED
        record.order = len(self._order)
        self._order.append(record.name)
        self._emit(MODULE_LOADED, lambda: ModuleEventPayload(module=record.name, state=STATE_LOADED))

    @atomic_operation('modules.finish_loading')
    def _finish_loading_atomic(self):
        self._emit(ALL_MODULES_LOADED, lambda: ModulesPayload(modules=tuple(self._order)))

    # --- выгрузка при завершении (ТЗ §1 п.9) ---

    @atomic_operation('modules.announce_shutdown')
    def announce_shutdown_atomic(self, exit_code):
        """Событие «система завершается» — первый такт `kernel_shutdown_async` (без вето)."""
        self._emit(SYSTEM_SHUTTING_DOWN, lambda: ModulesPayload(modules=tuple(self._order), exit_code=exit_code))

    async def unload_all_async(self):
        """Выгрузить все загруженные модули в обратном порядке загрузки (зовёт `kernel_shutdown_async`)."""
        for name in reversed(tuple(self._order)):
            record = self._registry.get(name)
            if record is not None and record.state == STATE_LOADED:
                await self._unload_one_async(record)

    @atomic_operation('modules.mark_unloading')
    def _mark_unloading_atomic(self, record):
        record.state = STATE_UNLOADING
        record.context._close_registrations()          # новых регистраций нет (M-05)
        self._emit(MODULE_UNLOADING, lambda: ModuleEventPayload(module=record.name, state=STATE_UNLOADING))

    @atomic_operation('modules.mark_unloaded')
    def _mark_unloaded_atomic(self, record):
        record.state = STATE_UNLOADED
        self._emit(MODULE_UNLOADED, lambda: ModuleEventPayload(module=record.name, state=STATE_UNLOADED))

    async def _unload_one_async(self, record):
        name = record.name
        self._mark_unloading_atomic(record)
        with frame_scope(ActionFrame(kind=FRAME_MODULE_FUNCTION, module=name, entity='unload')):
            # Один монотонный дедлайн на три фазы ожидания — тулы, эффекторы, публичные вызовы (ТЗ 1.15ж, пакет 1.12:
            # M-01, M-08; вердикт 5.1): фаза, съевшая дедлайн, не отменяет следующих — они закрывают двери и идут дальше.
            deadline = system_acts.monotonic() + self._unload_timeout
            await self._prepare_unload(record, deadline)
            await self._drain_entities(record, deadline)
            await self._drain_public_calls(record, deadline)
            await self._drain_tasks(record)
            error_text, error, carry_on = self._call_protocol(record, 'unload', ErrorKind.MODULE_UNLOAD_ERROR,
                                                              record.context)
            if error_text is not None and self._kernel.errors_or_none is None:
                self._notify(SEVERITY_ERROR, 'modules.unload_failed', f'unload модуля «{name}» упал: {error_text}')
            # Регистрации, вошедшие до пометки, дописывают журнал (атомарные — микросекунды): снимок журнала — после.
            await wait_idle_async(self._kernel, self._calls_changed,
                                  lambda: record.context._registrations_in_flight() > 0, deadline, self._quantum_value())
            self._remove_leftovers(record)
            self._sweep_owner(record)
            self._kernel.acts.kernel_drop_quarantine_atomic(name)
        record.context._kill()
        self._mark_unloaded_atomic(record)
        if not carry_on:
            raise error                         # строгий режим: уборка доведена — исключение завершению (080 §2)

    async def _prepare_unload(self, record, deadline):
        """Стадия «асинхронная подготовка к выгрузке» (арх 060; ТЗ 1.15ж, пакет 1.18): `prepare_unload_async(ctx)`
        модуля, если она есть, — задачей модуля (кадр «задача», отсоединённый контекст; контекст модуля ещё жив, его
        сущности ещё не остановлены) до общего дедлайна выгрузки; не уложилась — отменена, WARNING
        `modules.unload_timeout`; упала — ERROR `modules.unload_failed`; выгрузка идёт дальше в обоих случаях."""
        function = record.functions.get(PREPARE_UNLOAD)
        if function is None:
            return
        name = record.name
        handle = self._spawn_module_task(name, function, (record.context,), PREPARE_UNLOAD, awaited=True)
        try:
            await handle.result_async(deadline_sanity(deadline - system_acts.monotonic(), system_acts.monotonic,
                                                      alive=self._kernel.is_alive),
                                      self._quantum_value())
        except WaitExhaustedError:
            handle.cancel()
            # Отмена лишь просьба: доходит до задачи на её следующем `await`. Пока она не закончилась, подготовка идёт
            # параллельно с `unload` — дождаться её конца (отмена — один шаг цикла, уборка модуля — его дело; срок —
            # квант, вечного ожидания нет). Найдено на 3.13: после отмены выгрузка не отдавала цикл ни разу.
            await self._settle_cancelled(handle, f'{PREPARE_UNLOAD} модуля «{name}»')
            if self._kernel.is_alive():
                self._notify(SEVERITY_WARNING, 'modules.unload_timeout',
                             f'модуль «{name}»: {PREPARE_UNLOAD} не завершилась за {self._unload_timeout} с — '
                             f'отменена, выгрузка продолжается')
        except Exception as error:
            # Подготовка — задача модуля, ожидание её — выгрузка: доклад и дальше по фазам (перебрасывать на середине
            # выгрузки значит бросить остальные фазы недоделанными).
            if self._kernel.errors_or_none is None:
                self._notify(SEVERITY_ERROR, 'modules.unload_failed',
                             f'{PREPARE_UNLOAD} модуля «{name}» упала: {type(error).__name__}: {error}')
            else:
                report_boundary(self._kernel, error, ErrorKind.MODULE_UNLOAD_ERROR, culprit=name,
                                where=f'{PREPARE_UNLOAD} модуля «{name}»')

    async def _drain_tasks(self, record):
        """Перед `unload(ctx)`: асинхронные обработчики модуля закрыты (идущие отменены, не начатые выйдут первой
        строкой), его фоновые задачи отменены; дождаться их конца — каждую не дольше кванта (запуск 27.10: обработчики
        и задачи переживали выгрузку и шли через погашенный контекст). Отмена — не ошибка модуля."""
        name = record.name
        # Выгрузка сама может идти в задаче этого модуля (bootstrap зовёт остановку по концу канала) — её не отменять.
        current = asyncio.current_task()
        handles = list(self._kernel.events.close_handlers_of(name, spare=current))
        for who, handle in self._module_tasks.values_snapshot():
            if who == name and handle.task is not current:
                handle.cancel()
                handles.append(handle)
        for handle in handles:
            await self._settle_cancelled(handle, f'задача «{handle.name}» модуля «{name}»')

    async def _settle_cancelled(self, handle, what):
        """Дождаться конца отменённой задачи не дольше кванта; задача, глотающая отмену, — ERROR и дальше."""
        try:
            await handle.result_within_async(self._quantum_value(), system_acts.monotonic, alive=self._kernel.is_alive)
        except WaitExhaustedError:
            if self._kernel.is_alive():
                self._notify(SEVERITY_ERROR, 'modules.unload_failed',
                             f'{what} не закончилась и после отмены — выгрузка продолжается рядом с ней')
        except BaseException:
            if not handle.is_done():
                raise                                      # отменяют саму выгрузку — не наша задача
            # Исход отменённой задачи (её CancelledError или ошибка уборки) уже разобран выше по смыслу: отменена.

    async def _drain_entities(self, record, deadline):
        """Тулы: запрет новых, остановка живых с причиной «выгрузка», ожидание; эффекторы: запрет новых, ожидание.
        Ожидания — квантовые циклы менеджеров до общего дедлайна; вышел в любой фазе — один WARNING и дальше."""
        name = record.name
        tools = self._kernel.tools
        tools_drained = await tools.kernel_retire_tools_of_async(name, tools.STOP_UNLOADED, deadline=deadline)
        effectors_drained = await self._kernel.multimodal.kernel_retire_effectors_of_async(name, deadline=deadline)
        if not (tools_drained and effectors_drained) and self._kernel.is_alive():
            self._notify(SEVERITY_WARNING, 'modules.unload_timeout',
                         f'модуль «{name}»: живые исполнения тулов или эффекторов не завершились за '
                         f'{self._unload_timeout} с — выгрузка продолжается, остатки снимаются принудительно')

    def _quantum_value(self):
        return self._quantum if self._quantum is not None else sync_settings.current().quantum

    async def _drain_public_calls(self, record, deadline):
        """Живые вызовы публичных функций модуля: новых после `unloading` нет (счётчик берётся с перепроверкой
        состояния), текущие ждутся до общего дедлайна выгрузки при `modules_unload_wait_public_calls`; дедлайн вышел
        или ожидание выключено при живых вызовах — WARNING `modules.unload_busy`, выгрузка продолжается."""
        if record.active_calls.get() == 0:
            return
        if self._wait_public_calls:
            await wait_idle_async(self._kernel, self._calls_changed, lambda: record.active_calls.get() > 0, deadline,
                                  self._quantum_value())
        busy = record.active_calls.get()
        if busy > 0:
            self._notify(SEVERITY_WARNING, 'modules.unload_busy',
                         f'модуль «{record.name}»: {busy} живых вызовов публичных функций на момент выгрузки '
                         f'({"дедлайн " + str(self._unload_timeout) + " с вышел" if self._wait_public_calls else "ожидание выключено настройкой"}) — '
                         f'выгрузка продолжается, вызовы завершатся на выгруженном модуле')

    def _remove_leftovers(self, record):
        """Остатки журнала контекста в обратном порядке регистрации — с предупреждением по каждому."""
        kernel = self._kernel
        for kind, key in reversed(record.context._journal_snapshot()):
            removed = self._remove_one(kernel, record, kind, key)
            record.context._journal_drop(kind, key)
            if removed:
                self._notify(SEVERITY_WARNING, 'modules.registration_auto_removed',
                             f'модуль «{record.name}»: регистрация вида {kind} «{key}» снята ядром — модуль не снял '
                             f'её сам в unload')

    def _remove_one(self, kernel, record, kind, key):
        """Снять одну запись журнала; `False` — её уже нет (модуль снял сам)."""
        try:
            if kind == JOURNAL_SUBSCRIPTION:
                return kernel.events.kernel_unsubscribe_atomic(key)
            if kind == JOURNAL_TOOL:
                try:
                    kernel.tools.kernel_delete_tool_atomic(key)
                except ToolInUseError:
                    kernel.tools.kernel_discard_tool_atomic(key)
                return True
            if kind == JOURNAL_PUBLIC_FUNCTION:
                return self.kernel_unregister_public_function_atomic(key)
            if kind == JOURNAL_EFFECTOR:
                try:
                    kernel.multimodal.kernel_delete_effector_atomic(key)
                except EffectorInUseError:
                    kernel.multimodal.kernel_discard_effector_atomic(key)
                return True
            if kind == JOURNAL_ASSERTION:
                if not kernel.rules.kernel_assertion_exists_atomic(key):
                    return False
                kernel.rules.kernel_delete_assertion_atomic(key)
                return True
            if kind == JOURNAL_ACT:
                if not kernel.acts.kernel_act_exists_atomic(key):
                    return False
                kernel.acts.kernel_delete_act_atomic(key)
                return True
            if kind == JOURNAL_SHADOW:
                kernel.acts.kernel_unshadow_act_atomic(key)
                return True
            if kind == JOURNAL_EVENT_KIND:
                return bool(kernel.events.kernel_delete_event_kinds_of_atomic(record.name, (key,)))
            if kind == JOURNAL_STDIO_HANDLE:
                return kernel.channels.kernel_release_stdio_handle_of_atomic(record.name)
            if kind == JOURNAL_CAPTURE_CONTEXT:
                return kernel.snapshots.kernel_release_capture_context_atomic(key)
            if kind == JOURNAL_ACT_BLOCK:
                return kernel.acts.kernel_unblock_act_atomic(key)
            if kind == JOURNAL_RUN_HOLD:
                return kernel.activities.kernel_release_run_hold_atomic(key)
            if kind == JOURNAL_REQUEST_HANDLER:
                return kernel.channels.kernel_unregister_request_handler_atomic(key)
            if kind == JOURNAL_FS_WATCHER:
                return kernel.file_watch.kernel_close_fs_watcher_atomic(key)
        except (ToolNotFoundError, EffectorNotRegisteredError, PublicFunctionNotFoundError):
            return False
        except (ActRegistrationError, ActNotRegisteredError, SubscriptionError, EventKindError,
                AssertionRegistrationError) as error:
            # Ошибки владения и состояния снимаемой записи — громко, выгрузка продолжается; прочее — программная
            # ошибка ядра, ей не место в строке оповещения: пусть падает (M-10).
            self._notify(SEVERITY_ERROR, 'modules.auto_remove_failed',
                         f'модуль «{record.name}»: не удалось снять {kind} «{key}»: {type(error).__name__}: {error}')
            return False
        return False

    def _sweep_owner(self, record):
        """Страховочная зачистка по владельцу: что осталось мимо журнала — отдельное предупреждение (дырка журнала)."""
        kernel = self._kernel
        name = record.name
        counts = {
            'subscriptions': kernel.events.kernel_unsubscribe_all_of_atomic(name),
            'tools': len(kernel.tools.kernel_delete_all_tools_of_atomic(name)),
            'public_functions': self.kernel_unregister_all_public_functions_of_atomic(name),
            'effectors': len(kernel.multimodal.kernel_delete_all_effectors_of_atomic(name)),
            'assertions': kernel.rules.kernel_delete_all_assertions_of_atomic(name),
            'acts': kernel.acts.kernel_delete_all_acts_of_atomic(name),
            'shadows': kernel.acts.kernel_unshadow_all_of_atomic(name),
            'act_blocks': kernel.acts.kernel_unblock_acts_of_atomic(name),
            'event_kinds': kernel.events.kernel_delete_event_kinds_of_atomic(name),
            'capture_contexts': kernel.snapshots.kernel_release_all_capture_contexts_of_atomic(name),
            'run_holds': sum(kernel.activities.kernel_release_run_hold_atomic(number)
                             for number in kernel.activities.kernel_run_holds_of_atomic(name)),
            'request_handlers': kernel.channels.kernel_unregister_request_handlers_of_atomic(name),
            'fs_watchers': (kernel.file_watch.kernel_close_all_fs_watchers_of_atomic(name)
                            if kernel.is_started('file_watch') else 0),
        }
        found = {kind: count for kind, count in counts.items() if count}
        if found:
            self._notify(SEVERITY_WARNING, 'modules.journal_gap',
                         f'модуль «{name}»: регистрации мимо журнала контекста сняты по владельцу: {found}')

    # --- чтения ---

    def _record(self, name):
        key = name.casefold() if isinstance(name, str) else None
        record = self._registry.get(key) if key is not None else None
        if record is None:
            raise ModuleNotLoadedError(f'модуль «{name}» не найден в папке модулей')
        return record

    def _loaded_record(self, name):
        record = self._record(name)
        if record.state == STATE_UNLOADING:
            raise ModuleUnloadingError(f'модуль «{name}» выгружается: новых вызовов нет')
        if record.state != STATE_LOADED:
            raise ModuleNotLoadedError(f'модуль «{name}» не загружен (состояние {record.state}'
                                       f'{": " + record.failure if record.failure else ""})')
        return record

    @atomic_operation('modules.get_names')
    def kernel_get_module_names_atomic(self):
        """Имена загруженных модулей в порядке загрузки."""
        return tuple(name for name in self._order if self._registry.get(name).state == STATE_LOADED)

    @atomic_operation('modules.exists')
    def kernel_module_exists_atomic(self, name):
        """Загружен ли модуль; выгружающийся — уже «нет» (концепт 040)."""
        record = self._registry.get(name.casefold()) if isinstance(name, str) else None
        return record is not None and record.state == STATE_LOADED

    @atomic_operation('modules.check_protected_file')
    def kernel_check_protected_file_atomic(self, act_name, path):
        """Ответ обёртке публичного файлового акта (ТЗ `TZ_kernel_protected_settings` §2.4, решение 26.10): файл
        защищённых настроек в папке модуля — отказ `ProtectedSettingsFileError` и чтению, и записи; прочие файлы —
        `None`. Относительный путь не проверяется (публичные `fs.*` его не разрешают — как у свопа)."""
        if not isinstance(path, str) or not os.path.isabs(path):
            return None
        normalized = normalize_path(path, self._case_insensitive_paths)
        key = normalize_path(self._protected.key_path(), self._case_insensitive_paths)
        if normalized in (key, key + protected.KEY_LOCK_SUFFIX, key + protected.TMP_SUFFIX):
            raise ProtectedSettingsFileError(f'{act_name}: {path} — файл главного ключа защищённых настроек, для '
                                             f'публичных fs.* закрыт')
        folder, name = os.path.split(normalized)
        if not protected.is_store_file_name(name):
            return None
        for record in self._registry.values():
            if folder in (normalize_path(record.path, self._case_insensitive_paths),
                          normalize_path(self._protected_folder(record.name), self._case_insensitive_paths)):
                raise ProtectedSettingsFileError(f'{act_name}: {path} — файл защищённых настроек модуля '
                                                 f'«{record.name}», для публичных fs.* закрыт')
        return None

    # --- защищённые настройки модулей (ТЗ `TZ_kernel_protected_settings` §2.2–§2.3) ---

    def _protected_folder(self, name, module_path=None):
        """Папка файлов защищённых настроек модуля: `<папка настроек>/modules/<модуль>`; у ядра без папки настроек
        (встроенное, тесты) — папка модуля, как прежде."""
        folder = self._settings_store.folder_of(name)
        if folder is not None:
            return folder
        return module_path if module_path is not None else self._record(name).path

    def _protected_step_sanity(self):
        """Ожидание шага в пуле: ожидание замка записи и чтение с записью — каждое не дольше срока замка."""
        return deadline_sanity(3 * self._kernel.settings.protected_settings_lock_deadline_sec, system_acts.monotonic,
                               alive=self._kernel.is_alive)

    def _protected_get(self, name, path, sync):
        protected.check_path(path, self._kernel.settings.protected_settings_max_name_chars)
        tree = self._protected.load(name, self._protected_folder(name), sync=sync)
        found, value = protected.get_at(tree, path)
        if sync and found:
            protected.check_sync_value(value, self._kernel.settings)
        return found, value

    def _protected_set(self, name, path, value, sync):
        protected.check_path(path, self._kernel.settings.protected_settings_max_name_chars)
        if sync:
            protected.check_sync_value(value, self._kernel.settings)
        self._protected.update(name, self._protected_folder(name),
                               lambda tree: (protected.set_at(tree, path, value), None), sync=sync)

    def _protected_delete(self, name, path, sync):
        protected.check_path(path, self._kernel.settings.protected_settings_max_name_chars)
        return self._protected.update(name, self._protected_folder(name),
                                      lambda tree: protected.delete_at(tree, path), sync=sync)

    def _protected_list(self, name, path, sync):
        if path != ():
            protected.check_path(path, self._kernel.settings.protected_settings_max_name_chars)
        return protected.names_at(self._protected.load(name, self._protected_folder(name), sync=sync), path)

    def kernel_get_protected_setting_non_atomic(self, name, path):
        """Значение защищённой настройки модуля по пути → `(найдено, значение)`; только мелочь (строка, байты) и файл
        не больше синхронного предела — иначе `ProtectedSettingsLimitError` с подсказкой «зовите `_async`»."""
        self._protected_bridge.refuse_sync()
        return self._protected_get(name, path, True)

    def kernel_set_protected_setting_non_atomic(self, name, path, value):
        """Положить строку или байты по пути (поддерево по пути заменяется)."""
        self._protected_bridge.refuse_sync()
        return self._protected_set(name, path, value, True)

    def kernel_delete_protected_setting_non_atomic(self, name, path):
        """Удалить узел по пути → было ли."""
        self._protected_bridge.refuse_sync()
        return self._protected_delete(name, path, True)

    def kernel_list_protected_settings_non_atomic(self, name, path=()):
        """Имена детей узла по пути (без значений), по алфавиту; узла нет — пусто."""
        self._protected_bridge.refuse_sync()
        return self._protected_list(name, path, True)

    # Асинхронные двери в мире в контейнере идут запросом миру-родителю (`protected_container`); путь проверяется
    # здесь же — отказ формы не стоит похода по каналу.

    async def kernel_get_protected_setting_async(self, name, path):
        if await self._protected_bridge.in_container_async():
            protected.check_path(path, self._kernel.settings.protected_settings_max_name_chars)
            return await self._protected_bridge.call_async(protected_remote.KIND_GET,
                                                           protected_remote.get_body(name, path))
        return await run_blocking(self._protected_get, name, path, False, sanity=self._protected_step_sanity())

    async def kernel_set_protected_setting_async(self, name, path, value):
        if await self._protected_bridge.in_container_async():
            protected.check_path(path, self._kernel.settings.protected_settings_max_name_chars)
            return await self._protected_bridge.call_async(protected_remote.KIND_SET,
                                                           protected_remote.set_body(name, path, value))
        return await run_blocking(self._protected_set, name, path, value, False,
                                  sanity=self._protected_step_sanity())

    async def kernel_delete_protected_setting_async(self, name, path):
        if await self._protected_bridge.in_container_async():
            protected.check_path(path, self._kernel.settings.protected_settings_max_name_chars)
            return await self._protected_bridge.call_async(protected_remote.KIND_DELETE,
                                                           protected_remote.path_body(name, path))
        return await run_blocking(self._protected_delete, name, path, False, sanity=self._protected_step_sanity())

    async def kernel_list_protected_settings_async(self, name, path=()):
        if await self._protected_bridge.in_container_async():
            if path != ():
                protected.check_path(path, self._kernel.settings.protected_settings_max_name_chars)
            return await self._protected_bridge.call_async(protected_remote.KIND_GET,
                                                           protected_remote.get_body(name, path, listing=True))
        return await run_blocking(self._protected_list, name, path, False, sanity=self._protected_step_sanity())

    async def kernel_reset_protected_settings_async(self, name):
        """Сбросить защищённые настройки модуля: удалить `settings.bin` и все поколения → было ли что удалять."""
        if await self._protected_bridge.in_container_async():
            return await self._protected_bridge.call_async(protected_remote.KIND_RESET,
                                                           protected_remote.path_body(name, ()))
        return await run_blocking(self._protected.reset, name, self._protected_folder(name),
                                  sanity=self._protected_step_sanity())

    @atomic_operation('modules.get_info')
    def kernel_get_module_info_atomic(self, name):
        return self._record(name).info()

    @atomic_operation('modules.get_modules')
    def kernel_get_modules_atomic(self, state=None):
        """Справки обо всех обнаруженных модулях (по имени); `state` — фильтр по состоянию."""
        if state is not None and state not in STATES:
            raise ValueError(f'состояние модуля — одно из {STATES}, получено {state!r}')
        return tuple(record.info() for record in self._registry.values() if state is None or record.state == state)

    @atomic_operation('modules.get_hashes')
    def kernel_get_module_hashes_atomic(self):
        """Хеши загруженных модулей для заголовка кадра снимка (ТЗ 1.15 §1 п.31): имя → дайджест перечня табеля
        (`kernel.integrity.digest`), у модуля без защиты хешем — `None`."""
        out = {}
        for name in self._order:
            record = self._registry.get(name)
            if record is not None and record.state == STATE_LOADED:
                out[name] = digest(record.entry.files) if record.entry.files is not None else None
        return out

    @atomic_operation('modules.get_meta')
    def kernel_get_module_meta_atomic(self, name):
        """Живая мета модуля (ТЗ §1 п.12): области и владельца клеит ядро, как у любой сущности."""
        return self._record(name).meta

    # --- настройки модуля (через контекст) ---

    @atomic_operation('modules.get_settings')
    def kernel_get_module_settings_atomic(self, name, schema=None):
        record = self._record(name)
        values = {key: copy.deepcopy(value) for key, value in record.settings.items() if key not in KERNEL_SECTIONS}
        if schema is None:
            return values
        try:
            return validate(values, schema, where=SETTINGS_FILE)
        except ValidationError as error:
            raise ModuleSettingsError(f'настройки модуля «{name}» не по схеме: {error}') from None

    # --- фоновые задачи модуля (арх 060 «Фоновые задачи»; ТЗ 1.15ж, пакет 1.13: N-01) ---

    def kernel_spawn_task_non_atomic(self, module, fn, args, name, awaited=False):
        """Поставить `fn(*args)` фоновой задачей модуля (через ctx: `kernel_spawn_task_non_atomic(fn, *args, name=…)`).
        Ставится из любого потока и из синхронного обработчика: контекст задачи — отсоединённый (флаги замка и
        обработчика постановщика задаче не принадлежат; иначе задача, рождённая под замком, умирала бы на гейте
        первого акта); внутри — кадр «задача» с идентичностью модуля; цикла ещё нет — задача ждёт сигнала «цикл
        запущен». Упала — ERROR `modules.task_failed` с именем модуля и задачи; `awaited` — исход разбирает ожидающий
        ручки, доклада нет. Вернуть ручку задачи слоя."""
        self._loaded_record(module)
        if not callable(fn):
            raise TypeError(f'задача модуля «{module}»: тело — вызываемое (async def), получено {type(fn).__name__}')
        if not isinstance(name, str) or not name:
            raise TypeError(f'задача модуля «{module}»: имя задачи обязательно — по нему она видна в диагностике')
        return self._spawn_module_task(module, fn, args, name, awaited)

    def _spawn_module_task(self, module, fn, args, name, awaited):
        """Постановка задачи модуля без проверки состояния (стадия подготовки к выгрузке ставит её модулю,
        который уже «выгружается»)."""
        number = self._module_task_ids.increment()
        handle = TaskHandle(f'{module}:{name}', on_done=lambda done: self._module_tasks.try_remove(number))
        self._module_tasks.set(number, (module, handle))
        if awaited:
            handle.set_failure_handler(lambda failed: None)        # исход разбирает ожидающий
        else:
            handle.set_failure_handler(lambda failed: self._task_failed(module, name, failed.error))
        schedule_or_defer_detached_kernel_task(self._kernel, handle, _module_task, (module, name, fn, args), reason=f'задаче модуля «{module}»')
        return handle

    def _task_failed(self, module, name, error):
        """Задача модуля без своего разбора упала (080 §2 п.2): `background_task_error` с модулем-виновником;
        вызывающего у задачи нет — доклад и всё. Ядро без воронки — оповещение, как до неё."""
        if not self._kernel.is_alive():
            return
        if self._kernel.errors_or_none is None:
            self._notify(SEVERITY_ERROR, 'modules.task_failed',
                         f'задача «{name}» модуля «{module}» упала: {type(error).__name__}: {error}')
            return
        report_boundary(self._kernel, error, ErrorKind.BACKGROUND_TASK_ERROR, culprit=module,
                        where=f'задача «{name}» модуля «{module}»')

    # --- настройки: умолчания в поставке, текущие в папке пользователя (ТЗ `TZ_kernel_settings_storage_and_timers`) ---
    # Пять дверей: копия текущих (`kernel_read_settings_async`), запись изменённой копии (`kernel_write_settings_async`),
    # одно секретное поле (`kernel_set_settings_secret_async`), копия умолчаний (`kernel_read_default_settings_async`),
    # папка настроек (`kernel_get_settings_dir_atomic`). Ядро — теми же дверями, `target=None`.

    @atomic_operation('modules.get_settings_dir')
    def kernel_get_settings_dir_atomic(self):
        """Папка настроек пользователя (её пользуются двери настроек; `None` — ядро без папки)."""
        return self._settings_store.settings_dir()

    def _defaults_path(self, target):
        if target is None:
            return KERNEL_DEFAULTS_PATH
        return os.path.join(self._record(target).path, SETTINGS_FILE)

    def _defaults_text(self, target, path):
        try:
            text = self._settings_store.read_text(path)
        except UnicodeDecodeError as error:
            raise ModuleSettingsError(f'умолчания настроек «{path}» не в UTF-8: {error}') from None
        if text is None:
            if target is None:
                raise ModuleSettingsError(f'файла умолчаний настроек ядра «{path}» нет — поставка неполна')
            return ''                                    # модуль без настроек: умолчаний нет
        return text

    def _secret_state(self, target):
        """Пути заданных секретов модуля (строками) — из его защищённых настроек; у ядра секретов нет."""
        if target is None:
            return frozenset(), {}
        tree = self._protected.load(target, self._protected_folder(target), sync=False)
        found, secrets = protected.get_at(tree, (settings_secrets.SECRETS_ROOT,))
        versions = {path: value[0] for path, value in _leaves(tree.get(settings_bindings.BINDINGS, {}))}
        return (frozenset(_leaf_paths(secrets)) if found and isinstance(secrets, dict) else frozenset()), versions

    def _storage(self):
        return self._kernel.settings.settings_storage

    async def secret_status_async(self, target):
        """Снимок признаков и версий без значений секретов для защищённого канала миров."""
        target = self._record(target).name
        if await self._protected_bridge.in_container_async():
            return await self._protected_bridge.call_async(protected_remote.KIND_GET, {
                'module': target, 'path': (), 'settings_status': True})
        present, versions = await run_blocking(self._secret_state, target, sanity=self._settings_sanity())
        return tuple((path, path in present, versions.get(path, settings_bindings.INITIAL))
                     for path in present | versions.keys())

    async def _build_settings_async(self, target, **options):
        remote = None
        if target is not None and await self._protected_bridge.in_container_async():
            status = await self.secret_status_async(target)
            remote = ({tuple(path) for path, present, version in status if present},
                      {tuple(path): version for path, present, version in status})
        return await run_blocking(functools.partial(self._build_settings, target, remote=remote, **options),
                                  sanity=self._settings_sanity())

    def _build_settings(self, target, *, with_current, caller, report=False, remote=None):
        """Собрать копию настроек цели синхронно (акты; зовётся в пуле потоков): умолчания, текущий файл, секреты."""
        from kernel.config import config_class_of       # конфиг ядра стоит на менеджере модулей — импорт здесь
        if target is not None:
            self._record(target)
        store = self._settings_store
        defaults_path = self._defaults_path(target)
        within_deadline = self._settings_sanity()
        stamp = store.stamp(target, defaults_path)
        while True:
            defaults_text = self._defaults_text(target, defaults_path)
            current = self._current_values(target) if with_current else {}
            secrets, bindings = self._secret_state(target) if remote is None else remote
            observed = store.stamp(target, defaults_path)
            if stamp.same(observed):
                break
            if not within_deadline():
                raise SettingsChangedError('файл настроек продолжает меняться во время чтения', observed)
            stamp = observed
        settings, merged = build_settings(
            target=target, defaults_text=defaults_text, current_values=current, storage=self._storage(),
            defaults_path=defaults_path, current_path=store.current_path(target),
            stamp=stamp, changed_since_start=store.was_written(store.current_path(target)),
            secrets_set=secrets, bindings=bindings, apply_class=config_class_of if target is None else None,
            caller=caller)
        if report:
            self._report_merge(target, merged)
        return settings, defaults_text

    def _current_values(self, target):
        """Текущий файл цели без паспорта модуля: секция `[module]` в текущем файле не действует (WARNING), кроме
        `[module].disabled` — отключить модуль человек может сам (решение архитектора 28.10)."""
        values = self._settings_store.load_current(target)
        passport = values.get(KERNEL_SECTION_MODULE) if target is not None else None
        if passport is None:
            return values
        values = {key: value for key, value in values.items() if key != KERNEL_SECTION_MODULE}
        if isinstance(passport, dict) and 'disabled' in passport:
            values[KERNEL_SECTION_MODULE] = {'disabled': passport['disabled']}
        if not isinstance(passport, dict) or set(passport) - {'disabled'}:
            self._notify(SEVERITY_WARNING, 'modules.settings_passport_in_current',
                         f'в текущих настройках модуля «{target}» есть секция [module] — паспорт модуля берётся только '
                         f'из поставки, ключи кроме disabled не действуют')
        return values

    def _report_merge(self, target, merged):
        name = 'ядра' if target is None else f'модуля «{target}»'
        for code, paths, what in (('modules.settings_key_obsolete', merged.obsolete,
                                   'ключей уже нет в умолчаниях — значения не применяются'),
                                  ('modules.settings_type_mismatch', merged.mismatched,
                                   'значение не подходит типу умолчания — действует умолчание'),
                                  ('modules.settings_key_missing', merged.missing,
                                   'ключей нет в текущем файле (полная копия) — взяты из умолчаний')):
            if paths:
                listed = ', '.join('.'.join(str(part) for part in path) for path in paths)
                self._notify(SEVERITY_WARNING, code, f'настройки {name}: {listed} — {what}')

    def _settings_sanity(self):
        return deadline_sanity(3 * self._kernel.settings.protected_settings_lock_deadline_sec, system_acts.monotonic,
                               alive=self._kernel.is_alive)

    async def kernel_read_settings_async(self, target):
        """Копия текущих настроек цели (`target` — модуль либо `None` — ядро): умолчания поставки, поверх — текущий
        файл из папки пользователя; разметка — из умолчаний; значений секретов нет. Копия — значение: её правки видны
        только держателю, вступают — дверью записи. Вписанные руками в текущий файл секреты ядро сперва забирает."""
        await self._harvest_current_secrets_async(target)
        caller = current_identity()
        return (await self._build_settings_async(target, with_current=True, caller=caller))[0]

    async def kernel_read_default_settings_async(self, target):
        """Копия умолчаний цели — файла поставки, без текущего файла (штамп — общий: копию можно записать)."""
        caller = current_identity()
        return (await self._build_settings_async(target, with_current=False, caller=caller))[0]

    async def kernel_write_settings_async(self, settings, *, rebase=False):
        """Записать изменённую копию: только изменённые в ней ключи, всегда в папку пользователя. Копия снимается на
        входе; изменения перепроверяются по свежим умолчаниям; штамп — сверяется с диском под замком записи
        (`SettingsChangedError`). Ядро: валидаторы `KernelSettings`, вето, `live` — сразу, `restart` — после перезапуска,
        `fixed` — отказ. Модуль: всё — `pending`, применяет модуль по событию. Вернуть `SettingsWriteOutcome`.

        После записи дверь сразу сливает файлы и, если значения другие, выпускает событие изменения настроек — не
        дожидаясь наблюдателя (ТЗ §10 п.1). `rebase=True` — встречная запись не отказ: копия читается заново, изменения
        ложатся на неё, запись повторяется; повтор бывает, только если кто-то успел записать (ТЗ §10 п.3)."""
        if not isinstance(settings, Settings):
            raise TypeError(f'дверь записи настроек принимает копию Settings (из двери чтения), получено '
                            f'{type(settings).__name__}')
        copy_ = settings.copy()
        while True:
            try:
                outcome = await self._write_settings_once_async(copy_)
                break
            except SettingsChangedError:
                if not rebase:
                    raise
                copy_ = await self._rebased_async(copy_)
        await self._settings_file_changed_async(copy_.target)
        return outcome

    async def _rebased_async(self, copy_):
        """Изменения копии — на свежие настройки цели. Набор сущностей копия хранит целиком, поэтому на свежий набор
        кладётся только его разница с прочитанным (по сущностям и полям): чужая правка соседней сущности, сделанная
        между чтением и записью, остаётся."""
        changes = copy_.pending_changes()
        fresh = await self.kernel_read_settings_async(copy_.target)
        for path, value in changes.values.items():
            if path in changes.sources:
                fresh.set_entities(path, changes.origins[path], value, changes.sources[path])
                continue
            if fresh.entity_root(path) == path and isinstance(value, dict):
                value = _merge_entities(changes.origins.get(path) or {}, value, fresh.get(path, {}))
            fresh.set(path, value)
        for path in changes.resets:
            fresh.reset(path)
        for path in changes.cleared:
            fresh.clear_secret(path)
        return fresh

    async def _write_settings_once_async(self, copy_):
        target = copy_.target
        changes = copy_.pending_changes()
        caller = current_identity()
        values, resets = {}, set()
        for path, value in changes.values.items():
            root = copy_.entity_root(path)
            if root is not None:
                values[root] = copy_.get(root)               # набор сущностей хранится целиком
            else:
                values[path] = value
        if not values and not changes.resets and not changes.cleared:
            return SettingsWriteOutcome(target, copy_.stamp, (), (), ())
        fresh, defaults_text = await self._build_settings_async(target, with_current=True, caller=caller)
        if copy_.stamp is not None and not copy_.stamp.same(fresh.stamp):
            raise SettingsChangedError('файл настроек изменился с момента чтения — прочитайте его заново', fresh.stamp)
        # Проверка изменений целого набора использует тот же текущий файл, что и формирование копии.
        for path, value in values.items():
            fresh.check_value(path, value)
        original_rows = {path: fresh.get(path, {}) for path in changes.resets if fresh.entity_root(path) == path}
        for path in changes.resets:
            fresh.reset(path)
            resets.add(path)
        for path in changes.cleared:
            fresh.clear_secret(path)
        names = tuple(sorted('.'.join(str(part) for part in path) for path in (*values, *resets)))
        if target is None:
            async def commit(accepted, accepted_resets):
                render = self._commit_render(None, defaults_text, fresh, accepted, accepted_resets)
                return await run_blocking(self._settings_store.commit, None, fresh.defaults_path, defaults_text, render,
                                          copy_.stamp, sanity=self._settings_sanity())
            defaults = parse_toml(defaults_text)[0] or {}
            return await self._kernel.config.write_settings_async(values, resets, defaults, commit)
        render = self._commit_render(target, defaults_text, fresh, values, resets)
        moves = {}
        for root in (*values, *resets):
            if fresh.entity_root(root) != root:
                continue
            before = original_rows[root] if root in resets else fresh.get(root, {})
            after = values[root] if root in values else fresh.get(root)
            if isinstance(before, dict) and isinstance(after, dict):
                moves.update(settings_bindings.transitions(fresh, root, before, after, changes.sources.get(root, {})))
        cleared_in_place = changes.cleared - moves.keys()
        for path in changes.cleared:
            moves[path] = (None, moves.get(path, (None, None))[1])
        if moves and await self._protected_bridge.in_container_async():
            raise ModuleSettingsError('привязки секретов и настройки подключения меняет мир-владелец хранилища')
        if moves:
            stamp = await run_blocking(self._commit_bindings, target, fresh, render, moves, cleared_in_place,
                                       sanity=self._settings_sanity())
        else:
            stamp = await run_blocking(self._settings_store.commit, target, fresh.defaults_path, defaults_text, render,
                                       copy_.stamp, sanity=self._settings_sanity())
        return SettingsWriteOutcome(target, stamp, (), names, ())

    def _recover_bindings(self, name, folder, text):
        changed = self._protected.update(name, folder, lambda tree: settings_bindings.recover(
            tree, settings_bindings.fingerprint(text)), sync=False)
        self._note_secret_changes(name, changed)

    def _commit_bindings(self, name, fresh, render, moves, cleared_in_place):
        store = self._settings_store
        folder = self._protected_folder(name)
        with store.locked(name) as path:
            current = store.read_text(path)
            self._recover_bindings(name, folder, current)
            version = self._kernel.kernel_random_bytes_atomic(16).hex()

            def stage(before, after):
                if before == after:
                    # Удаление и новое создание с теми же полями различимы и после потери питания.
                    after += f'\n# settings revision {version}\n'
                previous, following = map(settings_bindings.fingerprint, (before, after))
                self._protected.update(name, folder, lambda tree: settings_bindings.prepare(
                    tree, moves, previous, following, version, cleared_in_place), sync=False)
                return after

            try:
                return store.commit_locked(path, name, fresh.defaults_path, render, fresh.stamp, stage)
            finally:
                self._recover_bindings(name, folder, store.read_text(path))

    def _commit_render(self, target, defaults_text, fresh, values, resets):
        defaults = parse_toml(defaults_text)[0] or {}
        entity_roots = frozenset(root for root in (fresh.entity_root(path) for path in (*values, *resets))
                                 if root is not None)
        storage = self._storage()

        def render(current_text):
            return render_current(current_text, storage=storage, defaults_text=defaults_text, defaults=defaults,
                                  values=values, resets=resets, entity_roots=entity_roots)
        return render

    async def commit_kernel_settings_async(self, values):
        """Записать значения настроек ядра в его текущий файл (зовёт `KernelConfig` под своим замком: проверки, вето и
        классы применения уже пройдены). `values` — `{(имя,): значение}`."""
        def build():
            defaults_text = self._defaults_text(None, KERNEL_DEFAULTS_PATH)
            fresh = build_settings(target=None, defaults_text=defaults_text, current_values={},
                                   storage=self._storage(), defaults_path=KERNEL_DEFAULTS_PATH,
                                   current_path=self._settings_store.current_path(None), stamp=None,
                                   changed_since_start=False)[0]
            render = self._commit_render(None, defaults_text, fresh, values, set())
            return self._settings_store.commit(None, KERNEL_DEFAULTS_PATH, defaults_text, render, None)
        return await run_blocking(build, sanity=self._settings_sanity())

    # --- секретные поля (ТЗ `TZ_kernel_protected_settings` §2.8; решения 26.10 и 27.10; ТЗ §3.3 настроек) ---
    # Значение — в защищённых настройках модуля по пути; в текущем файле — `""`; в объекте настроек — нет вообще.
    # Вписанное руками в текущий файл забирает только корневой мир; вписанное в файл умолчаний не используется (ERROR).

    def _harvest_secrets_at_load(self, candidate):
        """Загрузка, до `init`: копия настроек модуля — умолчания и текущий файл, без секретов; вписанные в текущий
        файл секреты — в защищённые настройки (в файле — `""`); вписанные в умолчания — ERROR, не используются."""
        defaults_path = os.path.join(candidate.path, SETTINGS_FILE)
        try:
            defaults_text = self._settings_store.read_text(defaults_path) or ''
        except UnicodeDecodeError:
            return                                   # не UTF-8 — обнаружение уже отказало бы в разборе
        self._refuse_secrets_in_defaults(candidate.name, defaults_text)
        self._harvest_current_secrets(candidate.name, defaults_text, defaults_path, candidate.path, note=False)
        current = self._current_values(candidate.name)
        settings, merged = build_settings(
            target=candidate.name, defaults_text=defaults_text, current_values=current, storage=self._storage(),
            defaults_path=defaults_path, current_path=self._settings_store.current_path(candidate.name),
            stamp=None, changed_since_start=False)
        self._report_merge(candidate.name, merged)
        candidate.settings = settings.values()
        disabled = current.get(KERNEL_SECTION_MODULE, {}).get('disabled')
        if isinstance(disabled, bool) and candidate.manifest is not None and disabled != candidate.manifest.disabled:
            candidate.manifest = dataclasses.replace(candidate.manifest, disabled=disabled)

    def _refuse_secrets_in_defaults(self, name, defaults_text):
        typed = [leaf for leaf in settings_secrets.leaves(defaults_text) if leaf.value != '']
        if typed:
            keys = ', '.join('.'.join(str(part) for part in leaf.path) for leaf in typed)
            self._notify(SEVERITY_ERROR, 'modules.settings_secret_in_defaults',
                         f'модуль «{name}»: в файле умолчаний вписаны секреты ({keys}) — не используются; задайте их в '
                         f'окне настроек (секрет в поставке — открытым текстом в репозитории)')

    def _harvest_current_secrets(self, name, defaults_text, defaults_path, module_path, note=True):
        """Секреты, вписанные руками в текущий файл модуля: в защищённые настройки, в файле — `""`. Синхронно. `note` —
        отметить сменённые (значение не то, что в хранилище) для события изменения настроек; при загрузке — нет."""
        path = self._settings_store.current_path(name)
        if path is None or self._protected_bridge.child_of_kernel():
            return
        patterns = secret_patterns(blocks(scan(defaults_text))) if defaults_text else set()
        if not patterns:
            return
        folder = self._protected_folder(name, module_path)
        store = self._settings_store
        initial = self._protected.load(name, folder, sync=False)
        if not initial and not store.file_mark(path):
            return
        with store.locked(name):
            try:
                text = store.read_text(path)
            except UnicodeDecodeError:
                return
            if settings_bindings.PENDING in self._protected.load(name, folder, sync=False):
                self._recover_bindings(name, folder, text)
            current, failure = parse_toml(text or '')
            if failure is not None:
                return
            typed = {key: value for key, value in _leaves(current)
                     if isinstance(value, str) and value and matches_secret(key, patterns)}
            settings = build_settings(target=name, defaults_text=defaults_text, current_values=current,
                storage=self._storage(), defaults_path=defaults_path, current_path=path,
                stamp=store.stamp(name, defaults_path), changed_since_start=False)[0]

            def reconcile(tree):
                updated = tree
                changed = set()
                bindings = dict(_leaves(tree.get(settings_bindings.BINDINGS, {})))
                stored = dict(_leaves(tree.get(settings_secrets.SECRETS_ROOT, {})))
                for key in stored.keys() | typed.keys() | bindings.keys():
                    root = settings.entity_root(key)
                    if root and len(key) == len(root) + 2:
                        row = settings.get(key[:-1], None)
                        present = row is not None and settings.has_secret_field(key)
                        endpoint = settings_bindings.fields(settings, root, {key[-2]: row}).get(key) if present else None
                        version, old_endpoint = settings_bindings.binding(tree, key)
                        # Первая встреча действительного старого ключа привязывает его к текущему адресу.
                        if (not present and (key in stored or old_endpoint is not None)) or (
                                key in bindings and endpoint != old_endpoint):
                            updated = protected.delete_at(updated, settings_secrets.store_path(key))[0]
                            version = self._kernel.kernel_random_bytes_atomic(16).hex()
                            changed.add(key)
                        if key not in bindings or old_endpoint != endpoint or key in changed:
                            updated = protected.set_at(updated, (settings_bindings.BINDINGS, *key), (version, endpoint))
                    if key in typed and settings.has_secret_field(key) and protected.get_at(
                            updated, settings_secrets.store_path(key)) != (True, typed[key]):
                        updated = protected.set_at(updated, settings_secrets.store_path(key), typed[key])
                        changed.add(key)
                return updated, changed

            try:
                changed = self._protected.update(name, folder, reconcile, sync=False)
            except ProtectedSettingsError as error:
                if not typed:
                    raise
                self._notify(SEVERITY_ERROR, 'modules.settings_secret_not_harvested',
                             f'модуль «{name}»: хранилище не приняло секреты из текущих настроек ({error})')
                return
            if note:
                self._note_secret_changes(name, changed)
            if typed:
                # Здесь прежняя версия содержит открытый ключ. Обычная ротация сохранила бы его в settings.toml.1.
                store.commit_locked(path, name, defaults_path,
                    lambda current_text: update_values(current_text, {(settings_section(key), key[-1]): '' for key in typed}),
                    settings.stamp, generations=0)
                self._notify(SEVERITY_INFO, 'modules.settings_secret_harvested',
                             f'модуль «{name}»: секреты из файла перенесены в защищённые настройки '
                             f'({", ".join(dotted_key(key) for key in typed)})')

    async def _harvest_current_secrets_async(self, target):
        if target is None:
            return
        record = self._record(target)
        defaults_path = os.path.join(record.path, SETTINGS_FILE)
        defaults_text = self._defaults_text(target, defaults_path)
        await run_blocking(self._harvest_current_secrets, target, defaults_text, defaults_path, record.path,
                           sanity=self._settings_sanity())

    def _settings_secret(self, name, key_path, sync, describe, expected, destination=None):
        name = self._record(name).name
        path = settings_secrets.secret_path(key_path)
        protected.check_path(path, self._kernel.settings.protected_settings_max_name_chars)
        tree = self._protected.load(name, self._protected_folder(name), sync=sync)
        version, endpoint = settings_bindings.binding(tree, key_path)
        found, value = protected.get_at(tree, path)
        if destination is not None and found and settings_bindings.origin(destination) != endpoint:
            raise ProtectedSettingsUnavailableError('адрес подключения отличается от адреса привязки секрета')
        if describe:
            return found, version
        if version == 'pending' or (expected is not None and version != expected):
            raise ProtectedSettingsUnavailableError('привязка секрета изменилась с момента выбора подключения')
        if found and sync:
            protected.check_sync_value(value, self._kernel.settings)
        return found, value

    def kernel_get_settings_secret_non_atomic(self, name, path, *, describe=False):
        self._protected_bridge.refuse_sync()
        return self._settings_secret(name, path, True, describe, None)

    async def kernel_get_settings_secret_async(self, name, path, *, describe=False, expected=None, destination=None):
        if await self._protected_bridge.in_container_async():
            return await self._protected_bridge.call_async(protected_remote.KIND_GET, {
                'module': name, 'path': path, 'settings_field': True, 'describe': describe, 'expected': expected, 'destination': destination})
        return await run_blocking(self._settings_secret, name, path, False, describe, expected, destination,
                                  sanity=self._protected_step_sanity())

    @staticmethod
    def _secret_endpoint(settings, path):
        settings.check_secret_write(path)
        root = settings.entity_root(path)
        if root is not None and len(path) == len(root) + 2:
            return settings_bindings.fields(settings, root, {path[-2]: settings.get(path[:-1])}).get(path)
        return None

    def _write_secret(self, target, key_path, value, expected, caller, origin_guard):
        store = self._settings_store
        folder = self._protected_folder(target)
        with store.locked(target) if store.current_path(target) else nullcontext() as path:
            if path:
                self._recover_bindings(target, folder, store.read_text(path))
            settings = self._build_settings(target, with_current=True, caller=caller)[0]
            endpoint = self._secret_endpoint(settings, key_path)
            if origin_guard is not _ABSENT and endpoint != origin_guard:
                raise ModuleSettingsError('адрес подключения в дочернем мире отличается от адреса у владельца ключа')

            def change(tree):
                version, old_endpoint = settings_bindings.binding(tree, key_path)
                if version == 'pending' or (expected is not None and expected != version):
                    raise ModuleSettingsError('привязка секрета изменилась; обновите настройки')
                slot = settings_secrets.store_path(key_path)
                stored = protected.get_at(tree, slot)[1]
                updated = tree
                if value and settings.entity_root(key_path) is not None:
                    updated = protected.set_at(tree, (settings_bindings.BINDINGS, *key_path), (version, endpoint))
                if (stored or '') == value and old_endpoint == endpoint:
                    return tree, False
                updated = protected.set_at(updated, slot, value) if value else protected.delete_at(updated, slot)[0]
                return updated, True

            return self._protected.update(target, folder, change, sync=False)

    async def kernel_set_settings_secret_async(self, target, path, value, *, expected=None):
        await self.set_bound_secret_async(target, path, value, expected, _ABSENT)

    async def set_bound_secret_async(self, target, path, value, expected, origin_guard):
        target = self._record(target).name
        key_path = settings_secrets.secret_path(path)[1:]
        protected.check_path(key_path, self._kernel.settings.protected_settings_max_name_chars)
        if not isinstance(value, str):
            raise TypeError(f'значение секрета настроек — строка, получено {type(value).__name__}')
        if await self._protected_bridge.in_container_async():
            local, _ = await run_blocking(functools.partial(self._build_settings, target, with_current=True,
                caller=current_identity(), remote=(set(), {})), sanity=self._settings_sanity())
            endpoint = self._secret_endpoint(local, key_path)
            if origin_guard is not _ABSENT and endpoint != origin_guard:
                raise ModuleSettingsError('адрес подключения отличается между мирами')
            await self._protected_bridge.call_async(protected_remote.KIND_SET, {
                'module': target, 'path': key_path, 'value': value, 'settings_field': True,
                'expected': expected, 'origin_guard': endpoint})
        else:
            await self._harvest_current_secrets_async(target)
            changed = await run_blocking(self._write_secret, target, key_path, value, expected, current_identity(), origin_guard,
                                         sanity=self._settings_sanity())
            if not changed:
                return
        self._note_secret_changes(target, (key_path,))
        await self._settings_file_changed_async(target)

    # --- публичные функции (арх 060 «Публичные функции модуля») ---

    @atomic_operation('modules.register_public_function')
    def kernel_register_public_function_atomic(self, name, function, description, function_class, *,
                                               catch_errors=False):
        """Зарегистрировать публичную функцию от имени вызывающего модуля; гейты — ТЗ §2.2. `catch_errors` — ловить ли
        её ошибки воронкой (вердикт 1 открытия 1.16; по умолчанию — нет: межмодульный вызов — питон как есть, 080 §2
        п.4); пойманная ошибка всё равно летит вызывающему."""
        owner = current_identity()
        record = self._registry.get(owner)
        if record is None or record.state not in (STATE_LOADING, STATE_LOADED):
            raise PublicFunctionRegistrationError(f'публичные функции регистрирует загружаемый модуль, а не «{owner}»')
        key = check_identifier(name, PublicFunctionRegistrationError, 'имя публичной функции')
        check_not_kernel_name(key, PublicFunctionRegistrationError, 'имя публичной функции')
        if not callable(function):
            raise PublicFunctionRegistrationError(f'публичная функция «{name}» — вызываемый объект')
        if function_class not in FUNCTION_CLASSES:
            raise PublicFunctionRegistrationError(f'класс функции «{name}» — один из {FUNCTION_CLASSES}, '
                                                  f'получено {function_class!r}')
        is_coroutine = inspect.iscoroutinefunction(function)
        if is_coroutine != (function_class == FUNCTION_ASYNC):
            raise PublicFunctionRegistrationError(f'функция «{name}»: форма ({"async def" if is_coroutine else "def"}) '
                                                  f'не совпадает с классом {function_class}')
        if not isinstance(description, str) or not description.strip():
            raise PublicFunctionRegistrationError(f'описание функции «{name}» — непустая строка')
        if not isinstance(catch_errors, bool):
            raise PublicFunctionRegistrationError(f'catch_errors функции «{name}» — булево')
        entry = _PublicFunction(owner, key, function, description, function_class, catch_errors)
        if not self._functions.try_add((owner, key), entry):
            raise PublicFunctionRegistrationError(f'публичная функция «{key}» у модуля «{owner}» уже есть')
        return entry.info()

    @atomic_operation('modules.unregister_public_function')
    def kernel_unregister_public_function_atomic(self, name):
        """Снять свою публичную функцию: `True` — была, `False` — уже нет; чужую — ошибка."""
        owner = current_identity()
        key = name.casefold() if isinstance(name, str) else None
        if key is None:
            raise PublicFunctionNotFoundError('имя публичной функции — строка')
        if not self._functions.contains((owner, key)):
            if any(module != owner for module, fname in self._functions.keys() if fname == key):
                raise PublicFunctionNotFoundError(f'публичная функция «{name}» принадлежит другому модулю: снимает '
                                                  f'только владелец')
            return False
        return self._functions.try_remove((owner, key))[0]

    @atomic_operation('modules.unregister_all_public_functions_of')
    def kernel_unregister_all_public_functions_of_atomic(self, module):
        identity = module.casefold()
        return len(self._functions.remove_where(lambda key, entry: key[0] == identity))

    @atomic_operation('modules.get_public_functions')
    def kernel_get_module_public_functions_atomic(self, name):
        record = self._loaded_record(name)
        return tuple(entry.info() for key, entry in self._functions.items() if key[0] == record.name)

    def _resolve(self, module, function, function_class):
        record = self._loaded_record(module)
        key = function.casefold() if isinstance(function, str) else None
        entry = self._functions.get((record.name, key)) if key is not None else None
        if entry is None:
            raise PublicFunctionNotFoundError(f'у модуля «{record.name}» нет публичной функции «{function}»')
        if entry.function_class != function_class:
            raise PublicFunctionClassError(f'функция «{record.name}.{entry.name}» задекларирована как '
                                           f'{entry.function_class}, вызвана как {function_class}')
        return entry

    @staticmethod
    def _check_arguments(entry, args, kwargs):
        """Проверка аргументов на входе вызова → кортеж отданных в этот вызов пультов (арх 060 «Пульты»): их ядро
        гасит, когда вызов кончился. Пульт принимается только от создателя и только раз (`remote.give`)."""
        stack = list(args) + list(kwargs.values())
        seen = set()
        remotes = []
        while stack:
            item = stack.pop()
            if isinstance(item, ModuleContext):
                raise ModuleContextTransferError('контекст модуля среди аргументов публичной функции: контекст — '
                                                 'идентичность, он непередаваем (арх 040 §1.3)')
            if id(item) in seen:
                continue
            seen.add(id(item))
            if remote.is_remote_control(item):
                remotes.append(item)
            elif isinstance(item, dict):
                stack.extend(item.values())
            elif isinstance(item, (list, tuple, set, frozenset)):
                stack.extend(item)
        caller = current_module()
        for item in remotes:
            remote.give(item, caller, f'{entry.module}.{entry.name}')
        return tuple(remotes)

    @staticmethod
    def _frame(entry):
        return frame_scope(ActionFrame(kind=FRAME_PUBLIC_FUNCTION, module=entry.module, entity=entry.name))

    def _enter_call(self, module, function, function_class, args, kwargs):
        """Вход в вызов публичной функции: разрешение, аргументы, счётчик живых вызовов с перепроверкой состояния.

        Порядок «инкремент, затем перепроверка» закрывает гонку с выгрузкой: пометка `unloading` атомарна, а ожидание
        нуля счётчика идёт после неё; значит, либо перепроверка видит `loaded` — и выгрузка увидит наш инкремент,
        либо видит `unloading` — и вызов отказывается, откатив счётчик. Без перепроверки вызов мог бы проскочить между
        «разрешено» и «помечен» и исполняться на уже выгружаемом модуле. Отданные в вызов пульты — третьим: дверь
        гасит их в `finally` (арх 060 «Пульты», П2)."""
        entry = self._resolve(module, function, function_class)
        remotes = self._check_arguments(entry, args, kwargs)
        record = self._registry.get(entry.module)
        record.active_calls.add(1)
        if record.state != STATE_LOADED:
            self._leave_call(record, remotes)
            raise ModuleUnloadingError(f'модуль «{record.name}» выгружается: новых вызовов нет')
        return entry, record, remotes

    def _leave_call(self, record, remotes=()):
        for item in remotes:                            # пульты вызова гаснут с его концом (арх 060 «Пульты», П2)
            remote.kill(item)
        if record.active_calls.add(-1) == 1:            # add возвращает прежнее значение: ушёл последний
            loop = self._kernel.event_loop               # побудка из любого потока — в поток цикла; цикла нет —
            if loop is not None:                        # ждать некому, выгрузка проверяет счётчик по кванту
                self._calls_changed.set_from_thread(loop)

    @atomic_operation('modules.call_function')
    def kernel_call_module_function_atomic(self, module, function, *args, **kwargs):
        """Вызов атомарно-быстрой публичной функции под замком; класс обязан совпасть (арх 060)."""
        entry, record, remotes = self._enter_call(module, function, FUNCTION_ATOMIC, args, kwargs)
        try:
            with self._frame(entry):
                result = entry.function(*args, **kwargs)
        except Exception as error:
            self._public_function_failed(entry, error)
            raise
        finally:
            self._leave_call(record, remotes)
        if inspect.isawaitable(result):
            if inspect.iscoroutine(result):
                result.close()
            raise KernelGateError(f'атомарно-быстрая функция «{entry.module}.{entry.name}» вернула корутину: '
                                  f'асинхронное из-под замка ядра запрещено (З-10)')
        return result

    def kernel_call_module_function_non_atomic(self, module, function, *args, **kwargs):
        """Вызов долгой синхронной публичной функции вне замка."""
        entry, record, remotes = self._enter_call(module, function, FUNCTION_NON_ATOMIC, args, kwargs)
        try:
            with self._frame(entry):
                return entry.function(*args, **kwargs)
        except Exception as error:
            self._public_function_failed(entry, error)
            raise
        finally:
            self._leave_call(record, remotes)

    async def kernel_call_module_function_async(self, module, function, *args, **kwargs):
        """Вызов асинхронной публичной функции."""
        entry, record, remotes = self._enter_call(module, function, FUNCTION_ASYNC, args, kwargs)
        try:
            with self._frame(entry):
                return await entry.function(*args, **kwargs)
        except Exception as error:
            self._public_function_failed(entry, error)
            raise
        finally:
            self._leave_call(record, remotes)

    def _public_function_failed(self, entry, error):
        """Функция с перехватом упала: доклад с владельцем функции (вызывающему исключение летит всё равно —
        вердикты 1 и 3 открытия 1.16); без перехвата — ничего, питон как есть."""
        if entry.catch_errors:
            report_boundary(self._kernel, error, ErrorKind.PUBLIC_FUNCTION_ERROR, culprit=entry.module,
                            where=f'публичная функция «{entry.module}.{entry.name}»')

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot.update({'modules': {record.name: record.state for record in self._registry.values()},
                         'order': tuple(self._order), 'public_functions': self._functions.size()})
        return snapshot
