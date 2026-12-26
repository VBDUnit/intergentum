# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`KernelSnapshotManager` — снятие снимков в одном процессе (концепт 090; арх 078 §3; ТЗ 1.15 §1 п.1–15, §2.3–§2.9;
записка `design_snapshots_and_world_lock.md` §5–§7).

Подсистема владеет журналом изменений с курсорами, крючком менеджеров, реестром контекстов захвата, сборщиком
фактов и двумя операциями снятия: `_capture_p_atomic` (чтение журнала от курсора, схлопывание, опрос состояний) и
`_capture_i_long_atomic` (обход мира с проверкой дедлайна между активностями). Записи кадра строятся под замком —
событие «кадр снят» видит их до укладки; байты — вне замка, в контексте.

Двери для модулей — `kernel_create_capture_context_atomic` / `kernel_release_capture_context_atomic`
(контекст — журнал регистраций `ModuleContext`, при выгрузке снимается ядром), хранение кадра —
`kernel_write_snapshot_async` / `kernel_read_snapshot_async`; `kernel_release_all_capture_contexts_of_atomic` —
страховочный шов выгрузки, только ядру. Загрузка (1.15в; записка §8): фаза 1 — `kernel_materialize_snapshot_async`
(вне замка; `materialize.py`), фаза 2 — `kernel_set_snapshot_long_atomic` и `kernel_create_room_from_snapshot_long_atomic`
(под замком, кадр контекста `snapshot_load` на всю операцию; `load.py`), флаг — `kernel_is_snapshot_loading_atomic`.
"""
import collections
from kernel import system_acts
from kernel.acts import names as act_names
from kernel.action_context import (FRAME_SNAPSHOT_LOAD, ActionFrame, action_context_snapshot, current_identity,
                                   frame_scope)
from kernel.atomic import atomic_operation, check_deadline, long_atomic_operation, tighten_deadline
from kernel.entities.activity import (ISOLATION_CONTAINER, ISOLATION_LOCAL, SHELL_ATTACHED, RemoteRoomActivity, RoomActivity,
                                      ToolActivity)
from kernel.entities.chunks import BinaryChunk
from kernel.entities.identifiers import ChunkId, IdentifierError
from kernel.notifications import SEVERITY_WARNING
from kernel.subsystem import KernelSubsystem
from kernel.serialization import kernel_deserialize_first_non_atomic
from kernel.serialization.format import EMPTY_MAGIC
from kernel.serialization.record import Record
from kernel.snapshots import records as fr
from kernel.snapshots.capture import (Planned, Selection, StateCollector, capture_activity, child_frame_record, coalesce,
                                      feed_is_nested, notification_record)
from kernel.snapshots.cascade import CaptureCascade, MirrorContexts
from kernel.snapshots.context import CaptureContext, Captured
from kernel.snapshots.facts import PROCESSES_REQUEST, FactsCollector
from kernel.snapshots.hooks import SnapshotHooks
from kernel.snapshots.journal import ENTRY_CHILD_FRAME, ENTRY_NOTIFICATION, ChangeJournal
from kernel.snapshots.load import SnapshotLoader
from kernel.snapshots.materialize import (CHUNK_WINDOW_REQUEST, KEY_CHUNK, KEY_OFFSET, KEY_SIZE, MaterializedWorld,
                                          materialize_async)
from kernel.snapshots.model import (ACTION_CAPTURE, CAPTURE_CONTEXT_CREATING, COHERENCE_AFTER_TIMEOUT, COHERENCE_FROZEN,
                                    CaptureInfo,
                                    FRAME_CAPTURED, FRAME_COLLECTED, FRAME_I, FRAME_P, FRAME_RELEASED, OPERATION_CAPTURE_I,
                                    PROCESSES_NONE, REQUEST_FULL, CaptureContextPayload, CaptureVetoedError,
                                    ChunkNotFoundError, FrameCollectedPayload, FramePayload, FrameReleasedPayload,
                                    FrameSubstitutionError, MaterializedConsumedError, SnapshotApplyRefusedError,
                                    SnapshotApplyTimeoutError, WindowTooLargeError)
from kernel.snapshots.read import open_snapshot_read_async
from kernel.snapshots.settings import CaptureSettings, LoadParams
from kernel.snapshots.storage import SnapshotReader, SnapshotWriter
from kernel.snapshots.transport import APPLY_SNAPSHOT_REPLY, ApplySnapshot, CaptureCommand, ChildFrame
from kernel.world_lock.model import CARRIER_DEADLINE_CEILING
from sync.atomic import Atomic
from sync.collections_rw import ReadWriteDict
from sync.mailbox import Mailbox
from kernel.snapshots.context import release_leaked_frame
from kernel.activities.errors import ActivityParamsError
from kernel.activities.model import MessageChangePayload
from kernel.events import FORM_SYNC

#: События «после» всех дверей метасловарей (ТЗ 1.15и, пакет В) — источник журнала меты снимков.
META_CHANGED_EVENTS = tuple(f'after_{operation}' for operation in (
    'kernel_change_activity_meta_atomic', 'kernel_change_message_meta_atomic', 'kernel_change_free_message_meta_atomic',
    'kernel_change_chunk_meta_atomic', 'kernel_change_module_meta_atomic',
    # CAS-дверь меты сообщения (ТЗ `TZ_kernel_cas`, В4): та же правка метасловаря с проверкой поколения.
    'kernel_cas_change_message_meta_atomic'))
from kernel.channels.errors import ReplyError

#: Потолок операции обхода мира (`_long_atomic`): физика — I на сотнях активностей с тысячами сообщений — секунды;
#: минута — страховка от бесконечности, не ожидание.
I_FRAME_DEADLINE = 60.0
#: Потолок операции вливания (`_long_atomic`): параметр загрузки подтягивает дедлайн вниз (`tighten_deadline`), вверх
#: — никогда; десять минут — страховка от бесконечности при вливании мира на тысячи активностей, не ожидание.
SET_SNAPSHOT_DEADLINE = 600.0
#: Префикс идентификатора контекста захвата.
CONTEXT_ID_PREFIX = 'capture_'
#: Доля остатка дедлайна операции лока, отдаваемая детям на ожидание кадров их детей (записка §9.5): половина — на
#: кадры детей, половина — на свой I и ответ «сделано»; каждый уровень вниз делит свою долю так же.
CHILD_WAIT_SHARE = 0.5
#: Шаг ожидания кадров детей потоком-держателем между проверками: кадр будит раньше, шаг — страховка часов.
FROZEN_WAIT_STEP = 0.05


class KernelSnapshotManager(KernelSubsystem):
    def __init__(self, kernel):
        super().__init__(kernel, 'snapshots')
        settings = kernel.settings
        self._leaked_frames = collections.deque()
        self._journal = ChangeJournal(settings.snapshot_journal_max_bytes, self._overflowed)
        self._hooks = SnapshotHooks(self._journal)
        self._contexts = ReadWriteDict('snapshots.contexts')
        self._ids = Atomic(0)
        self._facts = None
        self._states = None
        self._warning = settings.snapshot_module_state_warning
        self._default_facts_period = settings.snapshot_facts_period
        self._frames = Atomic(0)
        self._cascade = CaptureCascade(self)
        self._mirrors = MirrorContexts(self)
        self._machine_passport_hash = None          # берётся в _start: акты ещё не стартовали
        #: Кадры детей с пометкой замера (записка §9.5): токен → источники каналов, чьи кадры уже пришли; кладёт
        #: поток читателя, ждёт поток-держатель на поточном событии.
        #: Кадры замера: поток читателя кладёт пары (токен, источник), поток-держатель разбирает (`Mailbox`, 1.15е §2.3).
        self._frozen_frames = Mailbox('snapshots.frozen_frames', quantum=FROZEN_WAIT_STEP)
        self._meta_journal_live = Atomic(0)

    # --- жизнь ---

    def _start(self):
        kernel = self._kernel
        self._states = StateCollector(kernel, self._notify, self._warning)
        self._facts = FactsCollector(kernel, self._hooks, self._default_facts_period, self._notify)
        kernel.activities.attach_snapshot_hooks(self._hooks)
        kernel.notifications.attach_snapshot_hooks(self._hooks)
        kernel.globals.attach_snapshot_hooks(self._hooks)
        # Журнал меты — подписчик событий «после» всех дверей метасловарей (ТЗ 1.15и, пакет В): изменение и его
        # запись — в одной атомарной операции носителя, порядок записей — порядок изменений под замком ядра.
        self._meta_journal_live.set(1)
        for name in META_CHANGED_EVENTS:
            kernel.events.kernel_subscribe_atomic(name, self._on_meta_changed, FORM_SYNC)
        kernel.channels.register_object_handler(CaptureCommand, self._on_capture_command)
        kernel.channels.register_object_handler(ChildFrame, self._on_child_frame)
        kernel.channels.register_request_handler(PROCESSES_REQUEST, self._facts.list_processes_async)
        kernel.channels.register_request_handler(CHUNK_WINDOW_REQUEST, self._read_chunk_window_async)
        kernel.world_lock.register_operation(OPERATION_CAPTURE_I, self._mirrors.capture_frozen,
                                             children=self._child_wait_arguments)
        # Паспорт машины — один раз на жизнь ядра (ТЗ 1.15ж, пакет 6.1; концепт 090 «Паспорт машины»): в каждый I- и
        # P-кадр вшивается только его хеш; решений по нему ядро не принимает.
        self._machine_passport_hash = kernel.acts.kernel_get_act_atomic(
            act_names.MACHINE_PASSPORT_ACT_NAME).run().value.hash

    def _on_meta_changed(self, payload):
        """Изменения метасловаря — в журнал снимков (`report_meta`), по одному на ключ, в порядке изменения."""
        if not self._meta_journal_live.get():
            return None
        if isinstance(payload, MessageChangePayload):
            meta, changes = payload.message.meta, payload.meta_changes
        else:
            meta, changes = payload.meta, payload.changes
        # К выдаче P из сообщения уже мог исчезнуть источник склейки.
        if isinstance(payload, MessageChangePayload):
            holders = (payload.activity_id,)
        elif meta.carrier is not None:
            holders = None
        elif hasattr(payload.carrier, 'room_id'):
            holders = (payload.carrier.id,)
        else:
            holders = tuple(dict.fromkeys(aid for aid, _ in payload.placements))
        addresses = None
        if holders is not None:
            addresses = tuple((aid, activity.room_id) for aid in holders
                              if (activity := self._kernel.activities.kernel_find_activity_atomic(aid)) is not None)
        for change in changes:
            self._hooks.report_meta(meta, *change, addresses=addresses)
        return None

    async def _read_chunk_window_async(self, request, _source):
        """Обработчик запроса окна тела чанка (ТЗ 1.15е §2.8): чанк по идентификатору в любой ленте мира →
        `read_async` окна (холодное тело читается из файла, в ОЗУ не поднимается) → байты. Окно больше настройки
        `request_body_window_bytes` — `WindowTooLargeError`; чанка нет — `ChunkNotFoundError` (ответ с `error`)."""
        kernel = self._kernel
        payload = request.payload
        if not isinstance(payload, dict):
            raise TypeError(f'запрос «{CHUNK_WINDOW_REQUEST}»: нагрузка — словарь, получено {type(payload).__name__}')
        offset, size = payload[KEY_OFFSET], payload[KEY_SIZE]
        window = kernel.settings.request_body_window_bytes
        if not isinstance(size, int) or isinstance(size, bool) or size < 0 or size > window:
            raise WindowTooLargeError(f'окно тела {size!r} байт больше настройки request_body_window_bytes={window} '
                                      f'этого мира (или не целое ≥ 0)')
        try:
            chunk_id = ChunkId(payload[KEY_CHUNK])
        except IdentifierError as error:            # идентификатор чужого мира не по форме — такого чанка здесь нет
            raise ChunkNotFoundError(f'идентификатор чанка в запросе окна не по форме: {error}') from error
        found = kernel.activities.kernel_find_chunk_anywhere_long_atomic(chunk_id)
        if found is None:
            raise ChunkNotFoundError(f'чанка {chunk_id.value} в этом мире нет: тело недоступно')
        chunk = found[2]
        if not isinstance(chunk, BinaryChunk):
            raise ChunkNotFoundError(f'чанк {chunk_id.value} не бинарный: окна тела у него нет')
        return bytes(await chunk.read_async(offset, size))

    async def _shutdown_async(self):
        if self._facts is not None:
            await self._facts.stop_async()

    def _shutdown(self):
        kernel = self._kernel
        self._meta_journal_live.set(0)          # подписки умирают с менеджером событий; журнал меты молчит с этой минуты
        kernel.globals.attach_snapshot_hooks(None)
        kernel.notifications.attach_snapshot_hooks(None)
        kernel.activities.attach_snapshot_hooks(None)
        if self._facts is not None:
            self._facts.stop()
        self._mirrors.release_all()                         # зеркала каскада — вместе с подсистемой (snap-16)
        for context in self._contexts.values_snapshot():
            context._kill()
        self._journal.activate(False)
        self._journal.clear()

    @property
    def kernel(self):
        """Ядро — укладчику контекста (`SnapshotPackContext` строится вне замка над ядром) и вливателю."""
        return self._kernel

    @property
    def hooks(self):
        return self._hooks

    @property
    def cascade(self):
        """Сторона родителя каскада сквозных контекстов (записка §9.2)."""
        return self._cascade

    def live_contexts(self):
        return self._contexts.values_snapshot()

    def mirror_context(self, context_id):
        """Зеркальный контекст по id контекста родителя либо `None` (сторона ребёнка)."""
        return self._mirrors.get(context_id)

    def create_mirror_context(self, context_id, settings):
        """Зеркальный контекст, как его создаёт команда «создать» родителя (идемпотентно; вето — `None` с
        предупреждением) — шов для стендов и тестов стороны ребёнка без цикла событий."""
        return self._mirrors.create(context_id, settings)

    def child_world_attached(self, channel):
        """Шов менеджера каналов (под его атомарной операцией): новому дочернему миру — «создать» от каждого
        сквозного контекста, в чью выборку он входит."""
        self._cascade.on_child_world_attached(channel)

    # --- кадры замера (записка §9.5): поток читателя кладёт, поток-держатель ждёт ---

    def note_frozen_frame(self, token, source):
        """Из потока читателя: пришёл кадр ребёнка с пометкой замера `token` по каналу с источником `source`."""
        self._frozen_frames.post((token, source))

    def wait_frozen_frames(self, token, expected, seconds):
        """Поточное ожидание держателя: кадры замера `token` от каждого источника из `expected`, не дольше `seconds`
        (ТЗ 1.15 §1 п.37, вариант (а)); вернуть источники, чьи кадры пришли. Кадры чужих токенов (замер, которого
        уже никто не ждёт) — выбрасываются вместе с разбором: лок эксклюзивен, второго замера одновременно нет."""
        expected = frozenset(expected)
        arrived = set()

        def ready(box):
            for item_token, source in box.drain():
                if item_token == token:
                    arrived.add(source)
            return expected <= arrived
        self._frozen_frames.wait(ready, self._kernel.is_alive, max(0.0, float(seconds)))
        return frozenset(arrived & expected)

    # --- объекты каскада из потоков читателей каналов (без замка) ---

    def _on_capture_command(self, command, channel):
        if channel is not self._kernel.channels.uplink:
            self._misrouted(f'команда каскада «{command.action}» пришла по каналу вниз «{channel.name}»')
            return
        self._mirrors.on_command(command, channel)

    def _on_child_frame(self, frame, channel):
        if channel is self._kernel.channels.uplink:
            self._misrouted(f'кадр ребёнка №{frame.number} пришёл по каналу вверх')
            return
        self._cascade.on_child_frame(frame, channel)

    def _misrouted(self, text):
        self.notify_from_thread(SEVERITY_WARNING, 'snapshots.cascade_misrouted', text + ' — отвергнуто')

    def notify_from_thread(self, severity, code, text):
        """Оповещение из потока читателя канала (замок там не берут) — дверью подсистемы."""
        self._notify_from_any_thread(severity, code, text)

    def notify(self, severity, code, payload=None):
        """Оповещение от имени подсистемы — вливателю и материализации (источник — `snapshots`)."""
        return self._notify(severity, code, payload)

    def report_state_call(self, what, name, seconds, error):
        """Итог вызова функции состояния модуля при загрузке — тот же отчёт, что у снятия (`StateCollector`)."""
        return self._states.report(what, name, seconds, error)

    def reset_capture_bases(self):
        """Замещение мира: у всех живых контексов захвата база сброшена — следующий кадр каждого честный I нового
        мира (память опроса модулей и множество отданных тел очищены)."""
        for context in self._contexts.values_snapshot():
            context._has_base = False
            context._known = set()               # новое поколение: идущая укладка старого мира сюда не допишет
            context._recorder.reset()

    def _on_event_loop_attached(self, loop):
        return self._facts.on_event_loop_attached(loop) if self._facts is not None else 0

    def _overflowed(self):
        self._notify(SEVERITY_WARNING, 'snapshots.journal_overflow',
                     f'журнал изменений переполнен (потолок {self._journal.max_bytes} байт, настройка '
                     f'snapshot_journal_max_bytes): хвост обрезан, отстающие контексты теряют базу и отдадут I; '
                     f'следующее предупреждение — после снятия без переполнения')

    # --- контексты ---

    @atomic_operation('snapshots.create_context')
    def kernel_create_capture_context_atomic(self, settings):
        """Контекст захвата от имени вызывающего (владелец — идентичность); событие «создаётся контекст захвата»
        с вето — `CaptureVetoedError`, контекст не создан."""
        if not isinstance(settings, CaptureSettings):
            raise TypeError(f'настройки контекста захвата — CaptureSettings, получено {type(settings).__name__}')
        return self._new_context(settings, None)

    @atomic_operation('snapshots.create_mirror')
    def _create_mirror_context_atomic(self, settings, cascade_id):
        """Зеркальный контекст по команде родителя (записка §9.2): владелец — ядро, идентификатор каскада — головного
        контекста (один на всё дерево: внуки адресуются им же). Только ядру."""
        if not isinstance(settings, CaptureSettings):
            raise TypeError(f'настройки зеркала — CaptureSettings, получено {type(settings).__name__}')
        return self._new_context(settings, cascade_id)

    def _new_context(self, settings, cascade_id):
        owner = current_identity()
        result = self._kernel.events.kernel_emit_atomic(CAPTURE_CONTEXT_CREATING,
                                                        CaptureContextPayload(owner=owner, settings=settings))
        result.raise_if_vetoed(CaptureVetoedError, f'создание контекста захвата владельцем «{owner}»')
        context = CaptureContext(self, f'{CONTEXT_ID_PREFIX}{self._ids.increment() + 1}', owner, settings, cascade_id)
        self._journal.activate(True)             # до нумерации: записи, кладущиеся сейчас, уже ловятся
        self._journal.drain()
        context._cursor = self._journal.head     # интервал первого кадра — с создания контекста (арх 090 §1.1 п.10)
        self._contexts.set(context.id, context)
        self._contexts_changed()
        self._cascade.on_context_created(context)
        return context

    @atomic_operation('snapshots.release_context')
    def kernel_release_capture_context_atomic(self, context):
        """Освободить контекст; `True` — был жив, `False` — уже освобождён."""
        if not isinstance(context, CaptureContext):
            raise TypeError(f'контекст захвата — CaptureContext, получено {type(context).__name__}')
        found, _ = self._contexts.try_remove(context.id)
        if not found:
            return False
        context._kill()
        self._contexts_changed()
        self._cascade.on_context_released(context)
        return True

    @atomic_operation('snapshots.release_all_of')
    def kernel_release_all_capture_contexts_of_atomic(self, owner):
        """Страховочный шов выгрузки: снять все контексты владельца; вернуть число снятых."""
        count = 0
        for context in self._contexts.values_snapshot():
            if context.owner == owner and self.kernel_release_capture_context_atomic(context):
                count += 1
        return count

    @atomic_operation('snapshots.settings_changed')
    def _settings_changed_atomic(self, context):
        self._contexts_changed()

    def settings_changed(self, context, changes):
        """Контекст сменил меняемые настройки: пересчитать сборщик фактов, зеркалам детей — «обновить»."""
        self._settings_changed_atomic(context)
        self._cascade.on_settings_changed(context, changes)

    def _contexts_changed(self):
        contexts = self._contexts.values_snapshot()
        if not contexts:
            self._journal.activate(False)
            self._journal.clear()
        else:
            self._journal.activate(True)
            self._trim(contexts)
        self._facts.reconfigure([context.settings for context in contexts])

    def contexts_count(self):
        return self._contexts.size()

    def journal_state(self):
        return self._journal.state()

    def facts_state(self):
        return self._facts.state()

    # --- снятие: атомарная фаза (под замком) ---

    def _header(self, context, kind, number, base, time):
        kernel = self._kernel
        settings = context.settings
        return fr.header(kind=kind, number=number, base=base, time=time, pid=system_acts.pid(),
                         world=tuple(kernel.globals.store_identity), epoch=kernel.activities.world_epoch,
                         kernel_hash=kernel.code_hash, environment=kernel.environment,
                         module_hashes=tuple(sorted(kernel.modules.kernel_get_module_hashes_atomic().items())),
                         context_id=context.id,
                         selection=None if settings.rooms is None else tuple(room.value for room in settings.rooms),
                         bodies_policy=settings.bodies, processes=settings.processes, coherence=context._coherence,
                         machine_passport_hash=self._machine_passport_hash, main_room=self._main_room_of(settings))

    def _main_room_of(self, settings):
        """Главная комната мира для заголовка (под замком ядра): её id всегда, даже вне выборки кадра (вердикт к
        разбору 4(а)): загрузка с замещением сама решает, есть ли такая среди влитых; `None` — главной нет."""
        main = self._kernel.activities.kernel_get_main_room_atomic()
        return None if main is None else main.value

    def _child_wait_arguments(self, arguments):
        """Аргументы «сними I» для детей этого мира (решение архитектора к отчёту 1.15ж, вопрос 1): срок ожидания
        кадров внуков — `max(W − floor, 0) × factor + floor` от своего `W`. Глубину знать не нужно; на глубине срок
        сходится к `floor`, и самый глубокий мир кадр снять успевает."""
        if not isinstance(arguments, dict):
            return arguments
        settings = self._kernel.settings
        floor = settings.snapshot_child_wait_floor
        wait = arguments.get('wait') or 0.0
        return dict(arguments, wait=max(wait - floor, 0.0) * settings.snapshot_child_wait_factor + floor)

    def _selection(self, context):
        return Selection(context.settings.rooms, self._kernel.activities)

    def _tool_activities(self, selection):
        out = []
        for activity in self._kernel.activities.kernel_get_all_activities_atomic():
            if (isinstance(activity, ToolActivity) and not isinstance(activity, RoomActivity)
                    and selection.contains(activity.id, activity.room_id)):
                out.append(activity)
        return tuple(out)

    def _state_records(self, context, kind, selection):
        if not context.settings.module_state:
            return []
        tools = self._tool_activities(selection)
        by_module = {}
        for activity in tools:
            by_module.setdefault(activity.tool_owner, []).append(activity)
        cache = {}

        def tools_of(name):
            found = cache.get(name)
            if found is None:
                found = cache[name] = tuple(by_module.get(name, ()))
            return found
        capture = self._capture_info(context, kind)
        records = self._states.module_records(kind, context._recorder, tools_of, capture)
        records += self._states.tool_records(kind, context._recorder, tools, capture)
        return records

    @staticmethod
    def _capture_info(context, kind):
        """Описание захвата для функций состояния: номер — у кадра, который сейчас снимается (ещё не присвоен контексту)."""
        settings = context.settings
        return CaptureInfo(context_id=context.id, owner=context.owner, kind=kind, number=context._number + 1,
                           base=None if kind == FRAME_I else context._number, through=bool(settings.through),
                           selection=None if settings.rooms is None else tuple(room.value for room in settings.rooms),
                           bodies=settings.bodies, cascade_id=context.cascade_id, bodies_limit=settings.bodies_limit)

    def _fact_records(self, context, kind):
        facts = self._facts.facts()
        settings = context.settings
        if facts is None:
            return []
        out = []
        if settings.facts and (kind == FRAME_I or context._facts_time is None or facts.time > context._facts_time):
            values = {'memory': facts.memory, 'cpu_count': facts.cpu_count}
            for name in settings.facts:
                out.append(fr.fact(name, facts.time, values[name]))
            context._facts_time = facts.time
        if kind == FRAME_I and settings.processes != PROCESSES_NONE:
            for info in facts.processes.get(settings.processes, {}).values():
                out.append(fr.process(settings.processes, info.pid, info.name, info.start, info.parent, info.path))
        return out

    @staticmethod
    def _ready(records):
        return [Planned(None, record) for record in records]

    def _trim(self, contexts=None):
        """Обрезать прочитанное всеми, кто ещё читает ленту: контекст, чей курсор ниже пола (журнал потерян), обрезку
        не держит — его следующий кадр I, лента ему не нужна (ТЗ 1.15ж, пакет 1.8: snap-05); если таких все — лента не
        нужна никому."""
        journal = self._journal
        if contexts is None:
            contexts = self._contexts.values_snapshot()
        if contexts:
            cursors = [context._cursor for context in contexts if not journal.lost(context._cursor)]
            journal.trim(min(cursors) if cursors else journal.head)

    def _build_p(self, context, entries, started):
        settings = context.settings
        selection = self._selection(context)
        plan = list(coalesce(entries, selection, settings, context.cascade_id))
        plan += self._ready(self._state_records(context, FRAME_P, selection))
        plan += self._ready(self._fact_records(context, FRAME_P))
        number = context._number + 1
        base = context._number
        time = system_acts.local_datetime()
        header = self._header(context, FRAME_P, number, base, time) if plan else None
        context._number = number
        context._since_i += 1
        self._frames.increment()
        plan = tuple(plan)
        self._kernel.events.kernel_emit_atomic(FRAME_COLLECTED, FrameCollectedPayload(
            context_id=context.id, owner=context.owner, kind=FRAME_P, number=number, base=base, plan=plan))
        return Captured(FRAME_P, number, base, time, header, plan, system_acts.monotonic() - started, context._known)

    @atomic_operation('snapshots.capture_p')
    def _capture_p_atomic(self, context):
        """Атомарная фаза P: журнал от курсора → схлопывание → опрос состояний → факты; базы нет — `None`."""
        started = system_acts.monotonic()
        journal = self._journal
        journal.drain()
        if not context._has_base or journal.lost(context._cursor):
            context._has_base = False
            return None
        entries = journal.read_from(context._cursor)
        try:
            return self._build_p(context, entries, started)
        except BaseException:
            context._has_base = False            # фаза упала (подписчик «снимки собраны») — кадра не будет, база погибла
            raise
        finally:
            context._cursor = journal.head
            self._trim()

    @long_atomic_operation('snapshots.capture_i', I_FRAME_DEADLINE)
    def _capture_i_long_atomic(self, context, want_tail, token=None):
        """Атомарная фаза I: хвостовой P по журналу (по просьбе), затем обход мира с проверкой дедлайна. `token` —
        пометка замера: кадры детей этого замера ложатся в I, а не в хвост (записка §9.5: I каждого уровня содержит I
        детей)."""
        return self._capture_i_under_lock(context, want_tail, token)

    def _capture_i_frozen_non_atomic(self, context, token):
        """Носитель операции лока «сними I зеркала контекста X» (ТЗ 1.15 §1 п.24, п.37; записка §9.5): четыре такта
        по дереву — дверью мирового лока, она и держит замок (ТЗ 1.15ж, пакет 4.7: X-08); своё I — после сбора
        «сделано» и до «отомри» (кадры детей уже в журнале, дети ещё стоят); неполный первый такт снимок не отменяет —
        пометка когерентности несёт перечень миров без кадра, неответившим после «отомри» уходит «полный» с пометкой
        «после таймаута» (вне замка). Вернуть `(хвост | None, I)`."""
        kernel = self._kernel
        channels = kernel.channels
        targets = self._cascade.targets_of(context)
        arguments = {'context_id': context.cascade_id, 'wait': token.deadline * CHILD_WAIT_SHARE}

        def local(done, missing):
            names = list(missing)
            for _world, (result, _error) in done.items():
                if isinstance(result, dict):
                    for name in result.get('missing') or ():
                        if name not in names:
                            names.append(name)
            context._coherence = (COHERENCE_FROZEN, not names, tuple(names))
            try:
                return self._capture_i_under_lock(context, True, token.value)
            finally:
                context._coherence = None
        outcome = kernel.world_lock.kernel_run_under_world_lock_long_atomic(token, OPERATION_CAPTURE_I, arguments,
                                                                            local=local, abort_on_incomplete=False)
        tail, main = outcome.local_result
        _kind, strict, names = fr.parse_header(main.header).coherence
        if not strict:
            self._notify(SEVERITY_WARNING, 'snapshots.freeze_incomplete',
                         f'снимок под мировым локом (контекст {context.id}, кадр I №{main.number}): без кадра к '
                         f'дедлайну остались миры {list(names)} — когерентность не гарантирована')
            late = [channel for channel in targets if channel.source in names]
            if late:
                channels.send_object_to(CaptureCommand(context.cascade_id, ACTION_CAPTURE, request=REQUEST_FULL,
                                                       coherence=COHERENCE_AFTER_TIMEOUT), late)
        return tail, main

    def _capture_i_under_lock(self, context, want_tail, token):
        """Тело фазы I под уже взятым замком (дверь выше — и носитель замера, который держит замок своей операцией)."""
        started = system_acts.monotonic()
        journal = self._journal
        kernel = self._kernel
        journal.drain()
        tail = None
        entries = journal.read_from(context._cursor) if not journal.lost(context._cursor) else ()
        frozen = ()
        if token is not None:
            frozen = tuple(entry for entry in entries
                           if entry.kind == ENTRY_CHILD_FRAME and entry.data[6] == token)
            entries = tuple(entry for entry in entries if entry not in frozen)
        try:
            if want_tail and entries and context._has_base:
                tail = self._build_p(context, entries, started)
                entries = ()
                started = system_acts.monotonic()
            entries = tuple(entries) + frozen
            settings = context.settings
            context._known = set()               # новое поколение отданных тел: I самодостаточен
            context._recorder.reset()
            selection = self._selection(context)
            plan = []
            for activity in kernel.activities.kernel_get_all_activities_atomic():
                if selection.contains(activity.id, activity.room_id):
                    plan.append(Planned(fr.LABEL_ACTIVITY, capture_activity(activity, kernel.activities,
                                                                            feed_is_nested(settings, activity))))
                    check_deadline()
            plan += self._ready(fr.global_var(name, value) for name, value in kernel.globals.kernel_global_get_pairs_atomic())
            plan += self._ready(self._state_records(context, FRAME_I, selection))
            plan.append(Planned(None, fr.state_of_kernel(kernel.tools.timeout_counters())))
            if settings.notifications:
                plan += self._ready(notification_record(entry.data) for entry in entries
                                    if entry.kind == ENTRY_NOTIFICATION)
            nested = (child_frame_record(entry.data, context.cascade_id) for entry in entries
                      if entry.kind == ENTRY_CHILD_FRAME)
            plan += self._ready(record for record in nested if record is not None)
            plan += self._ready(self._fact_records(context, FRAME_I))
            number = context._number + 1
            time = system_acts.local_datetime()
            header = self._header(context, FRAME_I, number, None, time)
            context._number = number
            context._has_base = True
            context._since_i = 0
            context._last_i = number
            self._frames.increment()
            plan = tuple(plan)
            self._kernel.events.kernel_emit_atomic(FRAME_COLLECTED, FrameCollectedPayload(
                context_id=context.id, owner=context.owner, kind=FRAME_I, number=number, base=None, plan=plan))
            return tail, Captured(FRAME_I, number, None, time, header, plan, system_acts.monotonic() - started,
                                  context._known)
        except BaseException:
            context._has_base = False            # фаза упала — ни хвоста, ни I не будет, база погибла
            raise
        finally:
            context._cursor = journal.head
            self._trim()

    # --- событие «кадр снят» (под замком, после укладки) ---

    @atomic_operation('snapshots.frame_captured')
    def _frame_captured_atomic(self, context, kind, number, records):
        """Эмит «кадр снят» с готовыми записями; подмена не по форме — `FrameSubstitutionError`, база потеряна."""
        payload = FramePayload(context_id=context.id, owner=context.owner, kind=kind, number=number, records=records)
        result = self._kernel.events.kernel_emit_atomic(FRAME_CAPTURED, payload)
        if result.payload is None or not result.substitutions:
            return records
        substituted = result.payload.records
        culprit = result.payload.substituted_by[-1] if result.payload.substituted_by else '?'
        if not isinstance(substituted, tuple) or not all(isinstance(r, Record) and r.label in fr.FRAME_LABELS
                                                         for r in substituted):
            context._has_base = False
            raise FrameSubstitutionError(f'обработчик «{culprit}» подменил записи кадра {kind} №{number} не по форме: '
                                         f'ожидается кортеж записей кадра зарегистрированных меток')
        return substituted

    def check_state_value(self, record):
        return self._states.check_value(record)

    # --- вне замка ---

    @property
    def leaked_frames(self):
        """Брошенные кадры от финализаторов (`deque`: `append` без замков); разбирает `drain_leaked_frames`."""
        return self._leaked_frames

    def drain_leaked_frames(self):
        """Закрыть скоупы брошенных кадров и предупредить о каждом — вне сборщика (snap-11)."""
        while True:
            try:
                entry = self._leaked_frames.popleft()
            except IndexError:
                return
            release_leaked_frame(entry, self._notify)

    def frame_released(self, context, frame):
        self.drain_leaked_frames()
        self._kernel.events.kernel_emit_non_atomic(FRAME_RELEASED, FrameReleasedPayload(
            context_id=context.id, owner=context.owner, kind=frame.kind, number=frame.number, size=len(frame.bytes)))

    # --- загрузка (1.15в; записка §8) ---

    async def kernel_open_snapshot_read_async(self, i_frame, p_frames=(), bodies=None, *, owner=None, read_body=None):
        """Открыть выборочное чтение лент из цепочки снимка (без вливания в мир)."""
        return await open_snapshot_read_async(self._kernel, i_frame, p_frames, bodies, owner, read_body=read_body)

    async def kernel_materialize_snapshot_async(self, i_frame, p_frames=(), bodies=None, params=None):
        """Фаза 1: кадры (объекты с байтами либо байты) и коллекция тел «знак → байты | путь» → `MaterializedWorld`;
        мир не тронут, отказ — `SnapshotLoadError` и наследники."""
        return await materialize_async(self._kernel, self._notify, i_frame, p_frames, bodies, params)

    @long_atomic_operation('snapshots.set_snapshot', SET_SNAPSHOT_DEADLINE)
    def kernel_set_snapshot_long_atomic(self, materialized, params=None):
        """Фаза 2: вливание материализованного мира замещением либо добавлением (`params` — те же, что у
        материализации, по умолчанию её); дедлайн — из параметров. Вернуть `LoadOutcome`."""
        loader = SnapshotLoader(self, materialized, params)
        tighten_deadline(loader.params.deadline)
        # Удержание Run (записка `design_bootstrap_and_run.md` §2.4): замещение сносит главную корневую, её место
        # занимает первая корневая из снимка; на это время исчезновение главной Run не заканчивает, а сбой посреди
        # вливания удержание всё равно закрывает.
        with self._kernel.activities.kernel_hold_run_atomic('загрузка снимка'), \
                frame_scope(ActionFrame(kind=FRAME_SNAPSHOT_LOAD)):
            return loader.run_world()

    @long_atomic_operation('snapshots.create_room_from_snapshot', SET_SNAPSHOT_DEADLINE)
    def kernel_create_room_from_snapshot_long_atomic(self, materialized, params, emitter_activity_id,
                                                     isolation=ISOLATION_LOCAL):
        """Комната из снимка под живым эмиттером (кадр — ровно одна корневая комната): `local` — весь кадр в этом
        процессе; `process` / `container` — оболочка с id из снимка и заказ ребёнку со всем снимком (1.15д; записка
        §9.4). Вернуть id комнаты."""
        loader = SnapshotLoader(self, materialized, params)
        tighten_deadline(loader.params.deadline)
        with frame_scope(ActionFrame(kind=FRAME_SNAPSHOT_LOAD)):
            return loader.run_room(emitter_activity_id, isolation).room_id

    async def kernel_apply_snapshot_to_room_async(self, room_id, materialized, params=None):
        """Горячая загрузка живому ребёнку (ТЗ 1.15 §2.7; записка §9.4; ответ — вердикт 1(в) разбора bootstrap,
        записка `design_bootstrap_and_run.md` §3): комната обязана быть удалённой и с подключённым телом (иначе
        `ActivityParamsError`); объект `apply_snapshot` с байтами кадров, коллекцией тел (контейнеру — по настройке
        `snapshot_container_bodies`), номером запроса и инициатором — в канал комнаты; ждать ответа ребёнка не дольше
        дедлайна вливания плюс `snapshot_apply_delivery_allowance`. «Применил» — лента-зеркало оболочки заменяется
        лентой главной комнаты из того же снимка (живые объекты материализации ложатся в неё); отказ —
        `SnapshotApplyRefusedError` с причиной ребёнка; молчания — `SnapshotApplyTimeoutError`; в обоих случаях зеркало
        не тронуто. Вернуть `None`."""
        from kernel.snapshots.delivery import prepare_bodies_for_container_async
        if not isinstance(materialized, MaterializedWorld):
            raise TypeError(f'ребёнку отправляется MaterializedWorld, получено {type(materialized).__name__}')
        if params is None:
            params = materialized.params
        if not isinstance(params, LoadParams):
            raise TypeError(f'параметры загрузки — LoadParams, получено {type(params).__name__}')
        if materialized.consumed:
            raise MaterializedConsumedError('этот материализованный мир уже влит: зеркало из него не построить — '
                                            'материализуй кадры заново')
        kernel = self._kernel
        room = kernel.activities.kernel_find_activity_atomic(room_id)
        if not isinstance(room, RemoteRoomActivity):
            raise ActivityParamsError(f'горячая загрузка снимка: {getattr(room_id, "value", room_id)} — не удалённая '
                                      f'комната (процесс или контейнер)')
        channel = kernel.channels.world_channel_of_source(room.id.value)
        if room.shell_state != SHELL_ATTACHED or channel is None:
            raise ActivityParamsError(f'горячая загрузка снимка: тело комнаты {room.id.value} не подключено '
                                      f'(состояние оболочки «{room.shell_state}») — снимок некому доставить')
        deadline = params.deadline + kernel.settings.snapshot_apply_delivery_allowance
        box = kernel.channels.open_object_reply_box(APPLY_SNAPSHOT_REPLY, channel, deadline)
        try:
            snapshot = ApplySnapshot(materialized.frames[0], materialized.frames[1:], materialized.bodies_collection,
                                     params, box.request.request_id, box.request.initiator)
            if room.isolation == ISOLATION_CONTAINER:
                snapshot = await prepare_bodies_for_container_async(kernel, snapshot)
            data, _holds = await channel.protocol.encode_object_async(snapshot)
            if not channel.enqueue_service(data):            # канал закрылся за время укладки (snap-22) — не молча
                raise ActivityParamsError(f'горячая загрузка снимка: тело комнаты {room.id.value} отключилось до '
                                          f'доставки снимка (канал «{channel.name}» закрыт: {channel.close_reason})')
            await box.wait_async(kernel.is_alive)
        finally:
            outcome = kernel.channels.close_object_reply_box(box)
        if not outcome.replies:
            raise SnapshotApplyTimeoutError(f'горячая загрузка снимка: комната {room.id.value} не ответила за '
                                            f'{deadline:g} с — исход у ребёнка неизвестен, зеркало не тронуто')
        for answer in outcome.replies.values():
            if isinstance(answer, ReplyError):
                raise SnapshotApplyRefusedError(f'горячая загрузка снимка: комната {room.id.value} отказала — {answer}')
        self.kernel_rebuild_room_mirror_long_atomic(room.id, materialized, params)
        return None

    @long_atomic_operation('snapshots.rebuild_room_mirror', SET_SNAPSHOT_DEADLINE)
    def kernel_rebuild_room_mirror_long_atomic(self, room_id, materialized, params=None):
        """Лента-зеркало оболочки — по снимку, который её ребёнок применил: замена целиком лентой главной комнаты
        снимка и накат её хвоста P (код вливания); дедлайн — из параметров. Только ядру: зовёт горячая загрузка."""
        loader = SnapshotLoader(self, materialized, params)
        tighten_deadline(loader.params.deadline)
        with frame_scope(ActionFrame(kind=FRAME_SNAPSHOT_LOAD)):
            loader.run_mirror(room_id)

    @atomic_operation('snapshots.is_loading')
    def kernel_is_snapshot_loading_atomic(self):
        """Идёт ли вливание снимка в этом контексте действия: истина у синхронных подписчиков событий вливания и
        задач, поставленных из них; у воскрешённых тел — ложь."""
        return any(frame.kind == FRAME_SNAPSHOT_LOAD for frame in action_context_snapshot())

    # --- хранение ---

    def kernel_read_frame_passport_hash_non_atomic(self, data):
        """Хеш паспорта машины из байт кадра (концепт 090 «Паспорт машины», арх 090; ТЗ 1.15ж, пакет 6.1): разбирается
        только первая запись — заголовок; вырожденный P заголовка не несёт → `None`; первая запись не заголовок кадра —
        `ValueError`. Что делать с несовпадением хеша — решает читающий, ядро решений по нему не принимает."""
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError(f'байты кадра — bytes, получено {type(data).__name__}')
        if bytes(data) == EMPTY_MAGIC:
            return None
        first, _end = kernel_deserialize_first_non_atomic(data)
        return fr.parse_header(first).machine_passport_hash

    async def kernel_write_snapshot_async(self, frame, frame_path, bodies_dir):
        """Кадр в файл, отложенные тела — файлами по знакам в каталоге тел (тела раньше кадра); вернуть пути тел."""
        return await SnapshotWriter(self._kernel).write_async(frame, frame_path, bodies_dir)

    async def kernel_read_snapshot_async(self, frame_path, bodies_dir):
        """`(SnapshotFrameI | SnapshotFrameP, {знак тела: путь файла})`."""
        return await SnapshotReader(self._kernel).read_async(frame_path, bodies_dir)

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot.update(contexts=self._contexts.size(), journal=self._journal.state()._asdict(), frames=self._frames.get(),
                        facts=repr(self._facts.state()) if self._facts is not None else None)
        return snapshot


__all__ = ['KernelSnapshotManager', 'I_FRAME_DEADLINE', 'SET_SNAPSHOT_DEADLINE']
