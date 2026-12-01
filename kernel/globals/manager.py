# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`KernelGlobalVariablesManager` — глобальные переменные машины (концепт 040; арх 040 §5, §5а; навык `globals-manager`).

Менеджер не касается памяти: разделяемая память — внешняя среда, доступ к ней — только актами `global.var.*`
(тела и хранилище — `kernel/acts/builtin/global/`). Здесь — то, что относится к внутренней среде ядра:
- `_start`: крючки журнала — в карантин ядра; акт `global.var.open` (корень создаёт хранилища, ребёнок
  подключается по `globals_segment`); у корня — фоновый поток обслуживания пула (не зависит от цикла событий и не
  замирает под мировым локом: ребёнку, ждущему кусок, отвечают всегда);
- обёртки `kernel_global_*_atomic` — сахар над актами, не вторая дверь;
- `kernel_set_global_variable_atomic` — запись в обход префиксного запрета (приватный акт); внутренний путь ядра,
  модулю не отдаётся (ТЗ 1.14 §1 п.17);
- пауза мира — пара идемпотентных функций над ядерным флагом `kernel_pause`; дверь чтения флага и дверь ожидания
  снятия (ТЗ 1.15з §2.1); наблюдатель флага — таймер с периодом `globals_pause_poll_period`: приватный акт
  `global.var.pause_observe` читает флаг и отмечает переход в рабочих часах процесса (`PauseClock`, их читает акт
  `sys.time.work`), переход «стоим → идём» будит ждущих снятия; каждый переход — событие `world_paused_atomic` /
  `world_resumed_atomic` (источник — своё изменение или сосед); все наблюдения — под замком ядра (такт наблюдателя
  зовёт атомарное чтение флага), поэтому порядок событий — порядок переходов;
- сток журнала — задача: одно событие `global_var_changed_non_atomic` на запись/удаление (в кадре инициатора, вне
  замков) и зеркалирование волной `global_var_changed` (ТЗ 1.14 §1 п.16);
- приём волн (`attach_channels` — зовёт менеджер каналов при старте): зеркало чужого хранилища применяется в потоке
  читателя канала внутренним путём (без замка ядра и цикла событий: мировой лок замораживает цикл, а зеркало обязано
  доезжать); заявка ребёнка на толстый кусок — во входящие корня; начальный слепок контейнеру — применяется так же.

Обёртки `kernel_global_*_atomic`, как все `_atomic`, берут замок ядра (арх 040 §5.2, правка по вердикту 1.8):
замок реентерабелен, секция хранилища — микросекунды, код под замком кластера домен `KernelLock` не зовёт.
"""
import asyncio

from kernel import __version__, system_acts
from kernel.action_context import ActionFrame, FRAME_TASK, frame_scope, acting_as_kernel_scope, module_of_identity
from kernel.acts import names as act_names
from kernel.atomic import atomic_operation, silent_acts_scope
from kernel.acts.errors import ActNotRegisteredError
from kernel.channels.scopes import SCOPE_WORLD
from kernel.globals.errors import GlobalStoreStateError, GlobalVariableError
from kernel.globals.hooks import SKIP_MIRROR, FatRequest, GlobalsHooks
from kernel.globals.pause import PauseClock
from kernel.globals.values import HOOKS_KEY, PAUSE_CLOCK_KEY, is_store_local_name
from kernel.globals.model import (PAUSE_SOURCE_NEIGHBOR, PAUSE_SOURCE_OWN, WORLD_PAUSED, WORLD_RESUMED,
                                  WorldPauseChangedPayload)
from kernel.globals.model import (FAT_REQUEST, GLOBAL_VAR_CHANGED, GLOBAL_VAR_READ, GLOBALS_SNAPSHOT_REQUEST,
                                  KEY_FRONTIERS, KEY_GENERATION, KEY_NEED, KEY_PAIRS, KEY_PID, KEY_SINCE, KEY_STORE, KEY_TOKEN,
                                  MIRROR_WAVE, GlobalVarChangedPayload, GlobalVarReadPayload, check_generation,
                                  mirror_wave_payload, store_root_identity)
from kernel.globals.sequence import PARENT, MirrorSequencer
from kernel.launch_config import system_root
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from kernel.subsystem import KernelSubsystem
from kernel import language as language_module
from kernel.tasks import spawn_detached_kernel_task, stop_kernel_timer_async
from sync.async_floor import AsyncManualResetEvent
from sync.atomic import Atomic
from sync.base import deadline_sanity, in_loop_thread
from sync.collections_concurrent import ConcurrentDict
from sync.errors import WaitExhaustedError
from sync.signals import ManualResetEvent
from sync.threads import run_blocking, spawn_thread
from sync.timers import AsyncPeriodicTimer

#: Ключ крючков в карантине ядра (тот же, что у тел актов).
PAUSE_NAME = 'kernel_pause'
#: Число логических ядер — намеренный дубль свойства `Kernel.cpu_count` (по образцу `kernel_language`): читают все,
#: пишет ядро при старте менеджера глобальных в корневом процессе. Факт машины, а не дерева: имя хранилища
#: (`kernel_local_`, вердикт по вопросу 4 отчёта 1.14) — у контейнера своё число ядер.
CPU_COUNT_NAME = 'kernel_local_cpu_count'
#: Хеш кода ядра — дубль свойства `Kernel.code_hash` (ТЗ 1.15 §1 п.31): факт дерева (одна копия кода на машину, в
#: контейнере — тот же примонтированный корень), поэтому без `kernel_local_`.
KERNEL_HASH_NAME = 'kernel_hash'
#: Версия программы, опубликованная при старте вместе с хешем ядра.
KERNEL_VERSION_NAME = 'kernel_version'
#: Среда процесса — кортеж `(система, релиз, машина, версия python)`, дубль `Kernel.environment`: факт машины
#: (у контейнера своя среда и своё хранилище), поэтому `kernel_local_` (вердикт 1.14 по вопросу 4).
ENVIRONMENT_NAME = 'kernel_local_environment'
#: Папка, откуда запущена система (где лежат `kernel/`, `modules/`, `docs_ru/`), — `system_root()` (решение владельца
#: 09.11: не «папка установки» — установки нет, систему просто запускают из папки). Нужна правам ролей: граница
#: «документация системы». Факт машины: у контейнера корень примонтирован по своему пути — поэтому `kernel_local_`.
LAUNCH_DIR_NAME = 'kernel_local_launch_dir'
ACT_NAMES = (act_names.GLOBAL_VAR_GET_ACT_NAME, act_names.GLOBAL_VAR_TRY_GET_ACT_NAME, act_names.GLOBAL_VAR_SET_ACT_NAME, act_names.GLOBAL_VAR_EXISTS_ACT_NAME, act_names.GLOBAL_VAR_DELETE_ACT_NAME,
             act_names.GLOBAL_VAR_KEYS_ACT_NAME, act_names.GLOBAL_VAR_PAIRS_ACT_NAME, act_names.GLOBAL_VAR_INCREMENT_ACT_NAME, act_names.GLOBAL_VAR_DECREMENT_ACT_NAME, act_names.GLOBAL_VAR_ADD_ACT_NAME,
             act_names.GLOBAL_VAR_EXCHANGE_ACT_NAME, act_names.GLOBAL_VAR_COMPARE_EXCHANGE_ACT_NAME, act_names.GLOBAL_VAR_READ_BATCH_ACT_NAME, act_names.GLOBAL_VAR_KERNEL_SET_ACT_NAME,
             act_names.GLOBAL_VAR_OPEN_ACT_NAME, act_names.GLOBAL_VAR_MAINTAIN_ACT_NAME, act_names.GLOBAL_VAR_CLOSE_ACT_NAME, act_names.GLOBAL_VAR_STATS_ACT_NAME,
             act_names.GLOBAL_VAR_MIRROR_SNAPSHOT_ACT_NAME, act_names.GLOBAL_VAR_MIRROR_APPLY_ACT_NAME,
             act_names.GLOBAL_VAR_PAUSE_OBSERVE_ACT_NAME)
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
        self._gap_timeout = settings.globals_mirror_gap_timeout
        self._pause_period = settings.globals_pause_poll_period
        self._sequencer = None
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
        self._identity = None
        self._hooks = GlobalsHooks(self._wake_drain, self._want_previous, settings.globals_read_events)
        self._timer = None
        self._pause_timer = None
        self._pause_clock = None
        #: Ждущие снятия паузы: ключ — id события, значение — (цикл, событие); будятся из любого потока.
        self._pause_waiters = ConcurrentDict('globals.pause_waiters')
        #: Страховка контейнера ещё не ушла (1): уходит тактом, когда мир родителя известен по его докладу.
        self._insurance_due = Atomic(0)
        self._stop = ManualResetEvent('globals.maintenance.stop')
        self._maintenance = None
        self._orphan_maintenance = None

    # --- жизнь ---

    def _start(self):
        acts = self._kernel.acts
        self._acts = {name: acts.kernel_get_act_atomic(name) for name in ACT_NAMES}
        acts.quarantine_for_kernel().set(HOOKS_KEY, self._hooks)
        self._segment, self._identity = self._acts[act_names.GLOBAL_VAR_OPEN_ACT_NAME].run(
            self._segment_setting, dict(self._options)).value
        # Язык системы — переменная ядра `kernel_language` (приложение к ТЗ 1.10 §7): читают все, пишет ядро.
        # Записи старта корня хранилища — не изменения дерева: волной не едут. Язык дерево уже знает (дети получают
        # язык родителя аргументом запуска), число ядер — значение хранилища (`kernel_local_`).
        if self.is_root:
            token = SKIP_MIRROR.set(True)
            try:
                self._acts[act_names.GLOBAL_VAR_KERNEL_SET_ACT_NAME].run(language_module.GLOBAL_VARIABLE,
                                                                         self._kernel.language)
                self._acts[act_names.GLOBAL_VAR_KERNEL_SET_ACT_NAME].run(CPU_COUNT_NAME, self._kernel.cpu_count)
                self._acts[act_names.GLOBAL_VAR_KERNEL_SET_ACT_NAME].run(KERNEL_HASH_NAME, self._kernel.code_hash)
                self._acts[act_names.GLOBAL_VAR_KERNEL_SET_ACT_NAME].run(KERNEL_VERSION_NAME, __version__)
                self._acts[act_names.GLOBAL_VAR_KERNEL_SET_ACT_NAME].run(ENVIRONMENT_NAME, self._kernel.environment)
                self._acts[act_names.GLOBAL_VAR_KERNEL_SET_ACT_NAME].run(LAUNCH_DIR_NAME, system_root())
            finally:
                SKIP_MIRROR.reset(token)
        # Порядок волн зеркала (ТЗ 1.15ж, пакет 6.6). Контейнерный ребёнок — корень своего хранилища, чья корневая
        # комната едет по каналу: начальный слепок пришлёт родитель сразу за заказом, до него волны копятся.
        self._sequencer = MirrorSequencer(self._apply_change,
                                          awaiting_since=system_acts.monotonic() if self._awaits_snapshot() else None,
                                          own=self._identity)
        self._timer = AsyncPeriodicTimer(DRAIN_PERIOD, self._drain_tick, name='globals.changes',
                                         sanity=self._kernel.is_alive, on_error=self._drain_failed)
        # Рабочие часы процесса (ТЗ 1.15з §2.2): тело акта `sys.time.work` берёт их из карантина ядра; первое чтение —
        # отметка «стоим с этого момента», если процесс родился на паузе (ребёнок, контейнер со слепком). События этого
        # перехода нет: модулей ещё нет, состояние читается флагом.
        self._pause_clock = PauseClock(self._wake_pause_waiters)
        acts.quarantine_for_kernel().set(PAUSE_CLOCK_KEY, self._pause_clock)
        self._observe_pause(announce=False)
        self._pause_timer = AsyncPeriodicTimer(self._pause_period, self._pause_tick, name='globals.pause',
                                               sanity=self._kernel.is_alive, on_error=self._pause_failed)
        if self.is_root:
            self._maintenance = spawn_thread(self._maintenance_loop, sanity=self._maintenance_wanted,
                                             name='globals.maintenance')

    async def _shutdown_async(self):
        for timer in (self._timer, self._pause_timer):
            await stop_kernel_timer_async(self._kernel, timer)

    def _shutdown(self):
        for timer in (self._timer, self._pause_timer):
            if timer is not None and timer.is_running():
                timer.stop()
        self._wake_pause_waiters()                       # ждущие снятия увидят смерть ядра на ближайшем витке
        if self._maintenance is not None:
            self._stop.set()
            handle, self._maintenance = self._maintenance, None
            if in_loop_thread():
                # Из потока цикла событий блокирующее ожидание запрещено (арх 006 §3): только сигнал. Такт фона и
                # закрытие хранилища разведены воротами хранилища; поток выйдет на ближайшей проверке остановки.
                self._orphan_maintenance = handle
            else:
                # Исключение тела фона (не OSError и не ошибка хранилища) поднимается здесь — не глотается.
                handle.result(deadline_sanity(MAINTENANCE_JOIN, system_acts.monotonic))
        if self._acts is not None:
            self._acts[act_names.GLOBAL_VAR_CLOSE_ACT_NAME].run()
            self._kernel.acts.quarantine_for_kernel().try_remove(HOOKS_KEY)
            self._kernel.acts.quarantine_for_kernel().try_remove(PAUSE_CLOCK_KEY)
            self._acts = None

    def _on_event_loop_attached(self, loop):
        self._timer.start(loop, spawn=spawn_detached_kernel_task)
        self._pause_timer.start(loop, spawn=spawn_detached_kernel_task)
        if self._sequencer is not None and self._sequencer.awaiting:
            # Страховка (пакет 6.6): после старта контейнер сам спрашивает корень хранилища родителя о поколении —
            # слепок, обогнанный волной или потерянный, догоняется ответом. Доклад родителя может прийти позже
            # приклейки цикла: тогда спросить некого, и страховка ждёт такта, на котором мир родителя известен.
            self._insurance_due.set(1)
            self._timer.poke()
        return 0

    def _try_insure(self):
        """Отправить страховку контейнера, если она ещё не ушла и мир родителя уже известен; ровно один раз."""
        if self._insurance_due.get() == 0:
            return
        uplink = self._kernel.channels.uplink
        if uplink is None or uplink.peer_identity is None:
            return
        if self._insurance_due.compare_exchange(1, 0) != 1:
            return
        spawn_detached_kernel_task(self._insure_async, name='globals.mirror_insurance', loop=self._kernel.event_loop,
                                   kernel=self._kernel)

    async def _insure_async(self):
        """Страховка: пометка «спрошено» — в пуле потоков (замок упорядочивателя держит и поток читателя канала, поток
        цикла его не ждёт — вердикт (б) к находке 1.15з), затем сам запрос."""
        await self._sequenced(self._sequencer.mark_asked, PARENT)
        await self._ask_snapshot_async(PARENT, None, False)

    async def _sequenced(self, fn, *args):
        """Дверь упорядочивателя из корутины: в пуле потоков, не в потоке цикла (его поточный замок держит и читатель
        канала; ждать его в цикле — нарушение этажей слоя, находка 3.13t отчёта 1.15з)."""
        return await run_blocking(fn, *args, sanity=self._kernel.is_alive)

    def _awaits_snapshot(self):
        """Контейнерный ребёнок: хранилище своё (сегмента не дали), корневая комната — по каналу от родителя."""
        from kernel.launch_config import ROOT_ROOM_CHANNEL
        launch = self._kernel.launch_configuration
        return self.is_root and launch is not None and launch.root_room == ROOT_ROOM_CHANNEL

    @property
    def is_root(self):
        """Корень ли этот процесс для хранилища (создал сегменты) — ребёнку имя сегмента дали в конфигурации."""
        return self._segment_setting is None

    @property
    def segment_name(self):
        """Имя сегмента глобальных — для конфигурации запуска дочерних процессов (070 §2)."""
        return self._segment

    def attach_snapshot_hooks(self, hooks):
        """Подсистема снимков подключает крючок журнала к крючкам тел актов (отключает — `None`)."""
        self._hooks.snapshot_hooks = hooks

    @property
    def store_identity(self):
        """Идентичность хранилища этого мира `(имя сегмента, pid корня, жетон старта корня)` — в волнах зеркала:
        мир с тем же хранилищем изменение уже видит физикой сегмента и волну не применяет."""
        return self._identity

    # --- рассылка: приём и отправка (ТЗ 1.14 §1 п.16–18) ---

    def attach_channels(self, channels):
        """Связи с менеджером каналов — зовёт он сам при старте (каналы стартуют после глобальных)."""
        channels.register_wave_handler(MIRROR_WAVE, self._on_mirror_wave)
        channels.register_request_handler(FAT_REQUEST, self._on_fat_request, threaded=True)
        channels.register_request_handler(GLOBALS_SNAPSHOT_REQUEST, self._on_snapshot_request)
        from kernel.channels.kinds import GlobalsSnapshot
        channels.register_object_handler(GlobalsSnapshot, self._on_snapshot)
        self._hooks.set_request_sender(self._send_fat_request)

    def _send_fat_request(self, store, pid, token, need):
        """Из тела акта ребёнка: заявка запросом адресно корню хранилища поточной тропой ящика — без замка ядра
        (ждущий кусок поток мог его держать) и без цикла. Вернуть, ответил ли корень к дедлайну; маршрута нет —
        `GlobalStoreStateError` («корень недоступен»); ошибка в ответе корня — тоже."""
        from kernel.channels.errors import NoRouteError, ReplyError
        channels = self._kernel.channels
        root = store_root_identity(store)
        payload = {KEY_STORE: tuple(store), KEY_PID: pid, KEY_TOKEN: token, KEY_NEED: need}
        try:
            # Акт `global.var.set` синхронный по канону (атомарный акт): кусок он ждал и раньше в том потоке, где его
            # позвали, — в том числе в потоке цикла, стоящем на время ожидания; ответ приносит читатель канала, не
            # этот цикл, самодедлока нет — сторож этажей выключен осознанно.
            outcome = channels.request_from_thread(FAT_REQUEST, payload, scope=SCOPE_WORLD, target=root,
                                                   floor_check=False)
        except NoRouteError as error:
            raise GlobalStoreStateError(f'хранилище «{store[0]}»: заявку корню на толстый кусок доставить некому — '
                                        f'корень недоступен ({error})') from error
        answer = outcome.replies.get(root)
        if isinstance(answer, ReplyError):
            raise GlobalStoreStateError(f'хранилище «{store[0]}»: корень отверг заявку на толстый кусок — {answer}')
        return root in outcome.replies

    def _on_fat_request(self, request, _source, responder):
        """Поточный обработчик (поток читателя канала): заявка ребёнка с отложенным ответчиком — во входящие своего
        хранилища; фон корня ответит статусом, обслужив её. Не корень или чужое хранилище — ошибка в ответе."""
        payload = request.payload
        if not isinstance(payload, dict):
            raise TypeError(f'запрос «{FAT_REQUEST}»: нагрузка — словарь, получено {type(payload).__name__}')
        store = tuple(payload[KEY_STORE])
        fat = FatRequest(int(payload[KEY_PID]), int(payload[KEY_TOKEN]), int(payload[KEY_NEED]), responder)
        if not self.is_root or not self._hooks.offer_fat_request(store, fat):
            from kernel.channels.errors import error_text
            responder.reply(error=error_text(GlobalStoreStateError(
                f'хранилище «{store[0]}»: этот мир (pid {system_acts.pid()}) его корнем не является — заявка на '
                f'толстый кусок не обслуживается')))

    def _on_mirror_wave(self, wave, source):
        """Поток читателя: изменение из мира с другим хранилищем — через упорядочиватель (новее применённого для
        имени; контейнер до слепка — копит); своё — нет."""
        payload = wave.payload
        if tuple(payload['store']) == self._identity or self._acts is None or is_store_local_name(payload['name']):
            return
        generation = check_generation(payload.get(KEY_GENERATION), f'волна зеркала «{payload["name"]}»: поколение')
        self._sequencer.on_wave(payload['store'], payload['name'], payload['value'], payload['deleted'], generation,
                                system_acts.monotonic())

    def _on_snapshot(self, snapshot, channel):
        """Начальный слепок глобальных контейнерному ребёнку (у него своё хранилище) — сразу после заказа комнаты."""
        if self._acts is not None:
            self._sequencer.on_snapshot(snapshot.store, snapshot.generation, snapshot.pairs, snapshot.frontiers)

    def _apply_change(self, change):
        token = SKIP_MIRROR.set(True)
        try:
            with acting_as_kernel_scope('globals.apply_mirrored'), silent_acts_scope():
                self._act(act_names.GLOBAL_VAR_MIRROR_APPLY_ACT_NAME).run(change.name, change.value, change.deleted,
                                                                          list(change.source), change.generation)
        finally:
            SKIP_MIRROR.reset(token)

    def mirror_snapshot(self):
        """`(идентичность пары хранилищ, поколение зеркала, записи с автором, покрытие)` — слепок контейнеру и ответ на
        запрос слепка (пакет 6.6; решение к отчёту 1.15ж, вопрос 3). Покрытие (что этот мир уже применил от чужих
        источников) читается ДО захвата хранилищ: записи видят всё обещанное. Внутренний путь ядра (акт приватный)."""
        frontiers = self._sequencer.covered()
        identity, generation, pairs = self._act(act_names.GLOBAL_VAR_MIRROR_SNAPSHOT_ACT_NAME).run().value
        return identity, generation, pairs, frontiers

    async def _on_snapshot_request(self, request, _source):
        """Корень хранилища: слепок зеркала по запросу получателя с дырой (или страховка контейнера). `since` — что
        получатель уже покрыл: у нас не новее — только поколение, без пар."""
        payload = request.payload
        if not isinstance(payload, dict):
            raise TypeError(f'запрос «{GLOBALS_SNAPSHOT_REQUEST}»: нагрузка — словарь, получено {type(payload).__name__}')
        store = tuple(payload[KEY_STORE])
        if store != tuple(self._identity):
            raise GlobalStoreStateError(f'запрос слепка зеркала хранилища «{store[0] if store else store}»: этот мир '
                                        f'(pid {system_acts.pid()}) — корень другого хранилища')
        since = payload.get(KEY_SINCE)
        identity, generation, pairs, frontiers = self.mirror_snapshot()
        if since is not None and generation <= check_generation(since, 'since запроса слепка'):
            pairs = None
        return {KEY_STORE: tuple(identity), KEY_GENERATION: generation, KEY_PAIRS: pairs, KEY_FRONTIERS: frontiers}

    async def _ask_snapshot_async(self, store, since, gap):
        """Запросить слепок у корня источника (`PARENT` — хранилище родителя по его докладу) и отдать ответ
        упорядочивателю; неудача — источник спросят на следующем сроке."""
        from kernel.channels.errors import NoRouteError, ReplyError
        channels = self._kernel.channels
        asked = store                                  # что отмечено запрошенным — то и сбросить при неудаче
        if store is PARENT:
            uplink = channels.uplink
            parent = None if uplink is None else uplink.peer_identity
            if parent is None:
                await self._sequenced(self._sequencer.request_failed, PARENT)
                return
            store = tuple(parent)[:3]
        store = tuple(store)
        if gap:
            self._notify(SEVERITY_WARNING, 'globals.mirror_gap',
                         f'дыра в нумерации волн зеркала хранилища «{store[0]}» дольше {self._gap_timeout} с (волна '
                         f'потеряна): запрос слепка у корня, покрыто до поколения {since}')
        root = store_root_identity(store)
        try:
            outcome = await channels.kernel_request_async(GLOBALS_SNAPSHOT_REQUEST, {KEY_STORE: store, KEY_SINCE: since},
                                                          scope=SCOPE_WORLD, target=root)
        except NoRouteError as error:
            await self._sequenced(self._sequencer.request_failed, asked)
            self._notify(SEVERITY_WARNING, 'globals.mirror_snapshot_failed',
                         f'слепок зеркала хранилища «{store[0]}» запросить некому: {error}')
            return
        answer = outcome.replies.get(root)
        if answer is None or isinstance(answer, ReplyError):
            await self._sequenced(self._sequencer.request_failed, asked)
            self._notify(SEVERITY_WARNING, 'globals.mirror_snapshot_failed',
                         f'корень хранилища «{store[0]}» не дал слепок зеркала: {answer or "нет ответа к дедлайну"}')
            return
        await self._sequenced(self._sequencer.on_snapshot, answer[KEY_STORE], answer[KEY_GENERATION], answer[KEY_PAIRS],
                              answer.get(KEY_FRONTIERS) or ())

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
        self._try_insure()
        try:
            due = await self._sequenced(self._sequencer.due_requests, system_acts.monotonic(), self._gap_timeout)
        except WaitExhaustedError:
            if self._kernel.is_alive():
                raise
            return
        # Точка приостановки: пока такт ждал упорядочиватель в пуле, ядро могло завершиться и снять акты (находка
        # гейта 1.16). Мёртвому ядру такту рассылать и докладывать нечего; дальше по такту приостановок нет — проверка
        # в потоке цикла неделима с остатком такта.
        if not self._kernel.is_alive():
            return
        for store, since in due:
            spawn_detached_kernel_task(self._ask_snapshot_async, store, since, store is not PARENT,
                                       name='globals.mirror_snapshot', loop=self._kernel.event_loop, kernel=self._kernel)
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
        """Зеркалирование — клиент рассылки `kernel_broadcast_atomic` (арх 040 §5а; ТЗ 1.14 §1 п.16): волна на
        изменение; применённое из волны обратно не едет (анти-эхо по построению). Волна, не влезшая в рассылку
        (значение больше потолка волны), — оповещение, не молчание."""
        from kernel.channels.errors import BroadcastPayloadError
        broadcast = self._kernel.channels.kernel_broadcast_atomic
        for change in changes:
            if change.mirrored or is_store_local_name(change.name):
                continue
            try:
                broadcast(MIRROR_WAVE, mirror_wave_payload(self._identity, change.name, change.value, change.deleted,
                                                           generation=change.generation))
            except BroadcastPayloadError as error:
                self._notify(SEVERITY_WARNING, 'globals.mirror_failed',
                             f'изменение глобальной переменной «{change.name}» не зеркалировано: {error}')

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
        """Запись в обход префиксного запрета (арх 040 §5.1) — внутренний путь ядра: модулю не отдаётся (ТЗ 1.14 §1
        п.17), зеркало контейнеру применяет само ядро."""
        return self._act(act_names.GLOBAL_VAR_KERNEL_SET_ACT_NAME).run(name, value).value

    # --- пауза мира (арх 040 §5.1) ---

    @atomic_operation('globals.pause_world')
    def kernel_pause_world_atomic(self):
        """Глобальная пауза: `kernel_pause` := True (идемпотентно). Дети видят сразу (физика сегмента), контейнеры —
        зеркалированием. Семантика паузы — у потребителей. Рабочие часы этого процесса стоят с этого момента."""
        result = self._act(act_names.GLOBAL_VAR_KERNEL_SET_ACT_NAME).run(PAUSE_NAME, True).value
        self._observe_pause(PAUSE_SOURCE_OWN)
        return result

    @atomic_operation('globals.resume_world')
    def kernel_resume_world_atomic(self):
        """Снять глобальную паузу: `kernel_pause` := False (идемпотентно). Рабочие часы этого процесса идут с этого
        момента, ждущие снятия будятся сразу (соседи по сегменту — своим опросом)."""
        result = self._act(act_names.GLOBAL_VAR_KERNEL_SET_ACT_NAME).run(PAUSE_NAME, False).value
        self._observe_pause(PAUSE_SOURCE_OWN)
        return result

    @atomic_operation('globals.is_world_paused')
    def kernel_is_world_paused_atomic(self):
        """Взведена ли пауза мира — одно чтение флага `kernel_pause` своего хранилища (у контейнера — зеркала).
        Единственная правда о паузе в ядре (ТЗ 1.15з §2.1); заодно — наблюдение перехода для рабочих часов."""
        return self._observe_pause()

    @property
    def pause_seen(self):
        """Пауза, замеченная наблюдением (поле рабочих часов, без чтения общей памяти): горячему пути — границе шага
        эффектора; к точному флагу он идёт, только если пауза замечена. Паузу соседа видит не позже периода опроса."""
        clock = self._pause_clock
        return clock is not None and clock.paused

    def _observe_pause(self, source=PAUSE_SOURCE_NEIGHBOR, *, announce=True):
        """Прочитать флаг своего хранилища и отметить переход в рабочих часах процесса → флаг. Переход — событие
        «взяли / сняли паузу» (зовущий — атомарная операция: эмит под замком; на старте менеджера — без события)."""
        paused, changed = self._act(act_names.GLOBAL_VAR_PAUSE_OBSERVE_ACT_NAME).run().value
        if changed is not None and announce:
            self._kernel.events.kernel_emit_atomic(WORLD_PAUSED if changed else WORLD_RESUMED,
                                                   WorldPauseChangedPayload(paused=changed, source=source))
        return bool(paused)

    async def kernel_wait_world_resumed_async(self, abort=None):
        """Дождаться снятия паузы мира (канон 020: единая точка, перед рождением тула и на границах длинных тел):
        снята — возврат сразу; взведена — ожидание по Правилу 3 квантами периода опроса. Точный флаг читается на входе и
        после того, как наблюдатель заметил снятие (своё снятие отмечается сразу, соседа — не позже периода): флаг в
        общей памяти раз в период читает один наблюдатель, а не каждый ждущий — тысяча удержанных тулов не превращается
        в тысячу чтений сегмента на период. Ожидание отменяемо — отмена задачи проходит сквозь паузу. Смерть ядра —
        `KernelNotAliveError` (это не снятие). `abort` — вызываемый без аргументов, вернувший исключение, прерывает
        ожидание им (снятие эффектора на границе шага, выгрузка модуля — ТЗ 1.15з §2.5–2.6)."""
        if not self.kernel_is_world_paused_atomic():
            return
        from kernel.kernel import KernelNotAliveError
        loop = asyncio.get_running_loop()
        event = AsyncManualResetEvent(name='globals.pause_waiter')
        key = id(event)
        self._pause_waiters.set(key, (loop, event))
        try:
            while True:
                event.clear()                       # побудка после сброса и до проверки — не теряется: ждём на событии
                if not self._kernel.is_alive() or self._acts is None:     # хранилище закрыто — ядро завершается
                    raise KernelNotAliveError('ядро завершено во время ожидания снятия паузы мира')
                # Без наблюдателя (цикл ядра не прицеплен) снятие соседом замечать некому — читаем флаг сами.
                watched = self._pause_timer is not None and self._pause_timer.is_running()
                if (not watched or not self.pause_seen) and not self.kernel_is_world_paused_atomic():
                    return
                if abort is not None:
                    error = abort()
                    if error is not None:
                        raise error
                await event.try_wait_for(self._pause_period)
        finally:
            self._pause_waiters.try_remove(key)

    def _wake_pause_waiters(self):
        """Разбудить ждущих снятия (из любого потока; рабочие часы зовут на переходе «стоим → идём»)."""
        for loop, event in self._pause_waiters.values_snapshot():
            event.set_from_thread(loop)

    async def _pause_tick(self, woken):
        """Наблюдатель флага: переход (пауза или снятие соседом по сегменту, волной зеркала) — в рабочие часы и
        событием. Через атомарное чтение флага: наблюдения сериализованы замком ядра вместе с событиями."""
        self.kernel_is_world_paused_atomic()

    def _pause_failed(self, error):
        self._notify(SEVERITY_ERROR, 'globals.pause_watch_failed', f'наблюдатель паузы мира упал: {error!r}')

    # --- диагностика ---

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot.update(segment=self._segment, is_root=self.is_root, pending=self._hooks.pending(),
                        pause=self._pause_clock.debug_snapshot() if self._pause_clock is not None else None,
                        pause_waiters=self._pause_waiters.size())
        if self._acts is not None:
            with silent_acts_scope():
                snapshot.update(self._acts[act_names.GLOBAL_VAR_STATS_ACT_NAME].run().value)
        return snapshot
