# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`KernelGlobalVariablesManager` — глобальные переменные машины (концепт 040; арх 040 §5, §5а; навык `globals-manager`).

Менеджер не касается памяти: разделяемая память — внешняя среда, доступ к ней — только актами `global.var.*`
(тела и хранилище — `kernel/acts/builtin/global/`). Здесь — то, что относится к внутренней среде ядра:
- `_start`: крючки журнала — в карантин ядра; акт `global.var.open` (корень создаёт хранилища, ребёнок
  подключается по `globals_segment`); у корня — фоновый поток обслуживания пула (не зависит от цикла событий и не
  замирает под мировым локом: ребёнку, ждущему кусок, отвечают всегда);
- обёртки `kernel_global_*_atomic` — сахар над актами, не вторая дверь;
- `kernel_set_global_variable_atomic` — запись в обход префиксного запрета (приватный акт);
- пауза мира — пара идемпотентных функций над ядерным флагом `kernel_pause`;
- сток журнала — задача: одно событие `global_var_changed_non_atomic` на запись/удаление (в кадре инициатора, вне
  замков) и зеркалирование в контейнеры; рассылки ещё нет (заход 1.14) — одно оповещение «недоступно».

Обёртки `kernel_global_*_atomic`, как все `_atomic`, берут замок ядра (арх 040 §5.2, правка по вердикту 1.8):
замок реентерабелен, секция хранилища — микросекунды, код под замком кластера домен `KernelLock` не зовёт.
"""
from kernel import system_acts
from kernel.action_context import ActionFrame, FRAME_TASK, frame_scope, module_of_identity
from kernel.acts import names as act_names
from kernel.atomic import atomic_operation, silent_acts_scope
from kernel.acts.errors import ActNotRegisteredError
from kernel.globals.errors import GlobalVariableError
from kernel.globals.hooks import GlobalsHooks
from kernel.globals.values import HOOKS_KEY
from kernel.globals.model import GLOBAL_VAR_CHANGED, GLOBAL_VAR_READ, GlobalVarChangedPayload, GlobalVarReadPayload
from kernel.notifications import SEVERITY_ERROR, SEVERITY_INFO, SEVERITY_WARNING
from kernel.subsystem import KernelSubsystem
from kernel import language as language_module
from kernel.tasks import spawn_detached_kernel_task
from sync.base import in_loop_thread
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from sync.timers import AsyncPeriodicTimer

#: Ключ крючков в карантине ядра (тот же, что у тел актов).
PAUSE_NAME = 'kernel_pause'
#: Число логических ядер — намеренный дубль свойства `Kernel.cpu_count` (по образцу `kernel_language`): читают все,
#: пишет ядро при старте менеджера глобальных в корневом процессе.
CPU_COUNT_NAME = 'kernel_cpu_count'
ACT_NAMES = (act_names.GLOBAL_VAR_GET_ACT_NAME, act_names.GLOBAL_VAR_TRY_GET_ACT_NAME, act_names.GLOBAL_VAR_SET_ACT_NAME, act_names.GLOBAL_VAR_EXISTS_ACT_NAME, act_names.GLOBAL_VAR_DELETE_ACT_NAME,
             act_names.GLOBAL_VAR_KEYS_ACT_NAME, act_names.GLOBAL_VAR_PAIRS_ACT_NAME, act_names.GLOBAL_VAR_INCREMENT_ACT_NAME, act_names.GLOBAL_VAR_DECREMENT_ACT_NAME, act_names.GLOBAL_VAR_ADD_ACT_NAME,
             act_names.GLOBAL_VAR_EXCHANGE_ACT_NAME, act_names.GLOBAL_VAR_COMPARE_EXCHANGE_ACT_NAME, act_names.GLOBAL_VAR_READ_BATCH_ACT_NAME, act_names.GLOBAL_VAR_KERNEL_SET_ACT_NAME,
             act_names.GLOBAL_VAR_OPEN_ACT_NAME, act_names.GLOBAL_VAR_MAINTAIN_ACT_NAME, act_names.GLOBAL_VAR_CLOSE_ACT_NAME, act_names.GLOBAL_VAR_STATS_ACT_NAME)
#: Запасной период стока журнала: сток будится записью; раз в секунду — на случай пропущенной побудки.
DRAIN_PERIOD = 1.0
#: Предел ожидания остановки фонового потока корня при завершении: такт — миллисекунды.
MAINTENANCE_JOIN = 10.0


class KernelGlobalVariablesManager(KernelSubsystem):
    """Подсистема глобальных переменных: хранилища (актами), обёртки, пауза, фон корня, событие, зеркалирование."""

    def __init__(self, kernel):
        super().__init__(kernel, 'globals')
        settings = kernel.settings
        self._segment_setting = settings.globals_segment
        self._period = settings.globals_maintenance_period
        self._want_previous = settings.globals_old_value_in_event
        self._options = {
            'cluster_bytes': settings.globals_cluster_bytes, 'max_clusters': settings.globals_max_clusters,
            'catalog_capacity': settings.globals_catalog_capacity,
            'kernel_cluster_bytes': settings.globals_kernel_cluster_bytes,
            'kernel_max_clusters': settings.globals_kernel_max_clusters,
            'kernel_catalog_capacity': settings.globals_kernel_catalog_capacity,
            'reader_slots': settings.globals_reader_slots, 'writer_slots': settings.globals_writer_slots,
            'min_free_clusters': settings.globals_min_free_clusters,
            'max_free_clusters': settings.globals_max_free_clusters,
            'long_hold': settings.globals_long_hold_threshold,
        }
        self._acts = None
        self._segment = None
        self._hooks = GlobalsHooks(self._wake_drain, self._want_previous, settings.globals_read_events)
        self._timer = None
        self._stop = ManualResetEvent('globals.maintenance.stop')
        self._maintenance = None
        self._orphan_maintenance = None
        self._mirroring_reported = False

    # --- жизнь ---

    def _start(self):
        acts = self._kernel.acts
        self._acts = {name: acts.kernel_get_act_atomic(name) for name in ACT_NAMES}
        acts.quarantine_for_kernel().set(HOOKS_KEY, self._hooks)
        self._segment = self._acts[act_names.GLOBAL_VAR_OPEN_ACT_NAME].run(self._segment_setting, dict(self._options)).value
        # Язык системы — переменная ядра `kernel_language` (приложение к ТЗ 1.10 §7): читают все, пишет ядро.
        if self.is_root:
            self._acts[act_names.GLOBAL_VAR_KERNEL_SET_ACT_NAME].run(language_module.GLOBAL_VARIABLE, self._kernel.language)
            self._acts[act_names.GLOBAL_VAR_KERNEL_SET_ACT_NAME].run(CPU_COUNT_NAME, self._kernel.cpu_count)
        self._timer = AsyncPeriodicTimer(DRAIN_PERIOD, self._drain_tick, name='globals.changes',
                                         sanity=self._kernel.is_alive, on_error=self._drain_failed)
        if self.is_root:
            self._maintenance = spawn_thread(self._maintenance_loop, sanity=self._maintenance_wanted,
                                             name='globals.maintenance')

    def _shutdown(self):
        timer = self._timer
        if timer is not None and timer.is_running():
            timer.stop()
        if self._maintenance is not None:
            self._stop.set()
            handle, self._maintenance = self._maintenance, None
            if in_loop_thread():
                # Из потока цикла событий блокирующее ожидание запрещено (арх 006 §3): только сигнал. Такт фона и
                # закрытие хранилища разведены воротами хранилища; поток выйдет на ближайшей проверке остановки.
                self._orphan_maintenance = handle
            else:
                stop_at = system_acts.monotonic() + MAINTENANCE_JOIN
                # Исключение тела фона (не OSError и не ошибка хранилища) поднимается здесь — не глотается.
                handle.result(lambda: system_acts.monotonic() < stop_at)
        if self._acts is not None:
            self._acts[act_names.GLOBAL_VAR_CLOSE_ACT_NAME].run()
            self._kernel.acts.quarantine_for_kernel().try_remove(HOOKS_KEY)
            self._acts = None

    def _on_event_loop_attached(self, loop):
        self._timer.start(loop, spawn=spawn_detached_kernel_task)
        return 0

    @property
    def is_root(self):
        """Корень ли этот процесс для хранилища (создал сегменты) — ребёнку имя сегмента дали в конфигурации."""
        return self._segment_setting is None

    @property
    def segment_name(self):
        """Имя сегмента глобальных — для конфигурации запуска дочерних процессов (070 §2)."""
        return self._segment

    def _act(self, name):
        acts = self._acts
        if acts is None:
            from kernel.globals.errors import GlobalStoreStateError
            raise GlobalStoreStateError('менеджер глобальных переменных не стартовал или завершён')
        return acts[name]

    # --- фон корня ---

    def _maintenance_wanted(self):
        return self._kernel.is_alive() and not self._stop.is_set()

    def _maintenance_loop(self):
        """Такт фона корня: пул 2/4, заявки детей, heartbeat корня; пауза между тактами — побудкой остановки."""
        act = self._acts[act_names.GLOBAL_VAR_MAINTAIN_ACT_NAME]
        while not self._stop.is_set():
            try:
                with silent_acts_scope():
                    act.run()
            except (OSError, GlobalVariableError, ActNotRegisteredError) as error:
                if self._stop.is_set():
                    return                          # ядро завершается: хранилище закрыто или акты сняты — штатно
                # Нехватка памяти ОС под новый кусок, исчерпанные номера — не повод убивать фон: оповещение,
                # следующий такт попробует снова; всё прочее летит наверх (ручка потока его хранит).
                self._hooks.note_incident('globals.maintenance_failed', f'обслуживание пула не удалось: {error}')
            self._stop.try_wait_for(self._period)

    # --- сток журнала: событие и зеркалирование ---

    def _wake_drain(self):
        timer = self._timer
        if timer is not None:
            timer.poke()

    async def _drain_tick(self, woken):
        for code, text in self._hooks.drain_incidents():
            self._notify(SEVERITY_WARNING, code, text)
        events = self._kernel.events
        for read in self._hooks.drain_reads():
            with frame_scope(ActionFrame(kind=FRAME_TASK, module=module_of_identity(read.initiator))):
                events.kernel_emit_non_atomic(GLOBAL_VAR_READ, GlobalVarReadPayload(act=read.act, names=read.names))
        changes = self._hooks.drain_changes()
        if not changes:
            return
        for change in changes:
            payload = GlobalVarChangedPayload(
                name=change.name, value=change.value, deleted=change.deleted,
                previous=change.previous if self._want_previous else None,
                has_previous=change.has_previous if self._want_previous else False)
            # Инициатор события — модуль, чей акт записал: эмит в его кадре (менеджер событий берёт его из контекста).
            with frame_scope(ActionFrame(kind=FRAME_TASK, module=module_of_identity(change.initiator))):
                events.kernel_emit_non_atomic(GLOBAL_VAR_CHANGED, payload)
        self._mirror(changes)

    def _mirror(self, changes):
        """Зеркалирование в контейнеры — клиент рассылки `kernel_broadcast_atomic` (арх 040 §5а), заход 1.14.
        До неё — одно оповещение на процесс: контейнерам изменения не доезжают."""
        if not self._mirroring_reported:
            self._mirroring_reported = True
            self._notify(SEVERITY_INFO, 'globals.mirroring_unavailable',
                         f'зеркалирование глобальных переменных в контейнеры недоступно: рассылки '
                         f'kernel_broadcast_atomic ещё нет (заход 1.14); изменений не доставлено: {len(changes)} и далее')

    def _drain_failed(self, error):
        self._notify(SEVERITY_ERROR, 'globals.drain_failed', f'сток журнала глобальных переменных упал: {error!r}')

    # --- обёртки над актами (арх 040 §5.2) ---

    @atomic_operation('globals.get')
    def kernel_global_get_atomic(self, name):
        return self._act(act_names.GLOBAL_VAR_GET_ACT_NAME).run(name).value

    @atomic_operation('globals.try_get')
    def kernel_global_try_get_atomic(self, name):
        return self._act(act_names.GLOBAL_VAR_TRY_GET_ACT_NAME).run(name).value

    @atomic_operation('globals.set')
    def kernel_global_set_atomic(self, name, value):
        return self._act(act_names.GLOBAL_VAR_SET_ACT_NAME).run(name, value).value

    @atomic_operation('globals.exists')
    def kernel_global_exists_atomic(self, name):
        return self._act(act_names.GLOBAL_VAR_EXISTS_ACT_NAME).run(name).value

    @atomic_operation('globals.delete')
    def kernel_global_delete_atomic(self, name):
        return self._act(act_names.GLOBAL_VAR_DELETE_ACT_NAME).run(name).value

    @atomic_operation('globals.get_keys')
    def kernel_global_get_keys_atomic(self):
        return self._act(act_names.GLOBAL_VAR_KEYS_ACT_NAME).run().value

    @atomic_operation('globals.get_pairs')
    def kernel_global_get_pairs_atomic(self):
        return self._act(act_names.GLOBAL_VAR_PAIRS_ACT_NAME).run().value

    @atomic_operation('globals.increment')
    def kernel_global_increment_atomic(self, name):
        return self._act(act_names.GLOBAL_VAR_INCREMENT_ACT_NAME).run(name).value

    @atomic_operation('globals.decrement')
    def kernel_global_decrement_atomic(self, name):
        return self._act(act_names.GLOBAL_VAR_DECREMENT_ACT_NAME).run(name).value

    @atomic_operation('globals.add')
    def kernel_global_add_atomic(self, name, delta):
        return self._act(act_names.GLOBAL_VAR_ADD_ACT_NAME).run(name, delta).value

    @atomic_operation('globals.exchange')
    def kernel_global_exchange_atomic(self, name, value):
        return self._act(act_names.GLOBAL_VAR_EXCHANGE_ACT_NAME).run(name, value).value

    @atomic_operation('globals.compare_exchange')
    def kernel_global_compare_exchange_atomic(self, name, comparand, value):
        return self._act(act_names.GLOBAL_VAR_COMPARE_EXCHANGE_ACT_NAME).run(name, comparand, value).value

    @atomic_operation('globals.read_batch')
    def kernel_global_read_batch_atomic(self, names):
        return self._act(act_names.GLOBAL_VAR_READ_BATCH_ACT_NAME).run(tuple(names)).value

    @atomic_operation('globals.set_bypass')
    def kernel_set_global_variable_atomic(self, name, value):
        """Запись в обход префиксного запрета (арх 040 §5.1): канонический пользователь — bootstrap, применяющий
        зеркальную рамку в контейнере; иное применение — нарушение канона, диагностируемое ревью."""
        return self._act(act_names.GLOBAL_VAR_KERNEL_SET_ACT_NAME).run(name, value).value

    # --- пауза мира (арх 040 §5.1) ---

    @atomic_operation('globals.pause_world')
    def kernel_pause_world_atomic(self):
        """Глобальная пауза: `kernel_pause` := True (идемпотентно). Дети видят сразу (физика сегмента), контейнеры —
        зеркалированием (заход 1.14). Семантика паузы — у потребителей."""
        return self._act(act_names.GLOBAL_VAR_KERNEL_SET_ACT_NAME).run(PAUSE_NAME, True).value

    @atomic_operation('globals.resume_world')
    def kernel_resume_world_atomic(self):
        """Снять глобальную паузу: `kernel_pause` := False (идемпотентно)."""
        return self._act(act_names.GLOBAL_VAR_KERNEL_SET_ACT_NAME).run(PAUSE_NAME, False).value

    # --- диагностика ---

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot.update(segment=self._segment, is_root=self.is_root, pending=self._hooks.pending())
        if self._acts is not None:
            with silent_acts_scope():
                snapshot.update(self._acts[act_names.GLOBAL_VAR_STATS_ACT_NAME].run().value)
        return snapshot
