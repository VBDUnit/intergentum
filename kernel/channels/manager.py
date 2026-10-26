# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`KernelChannelManager` — каналы миров и рассылка (ТЗ 1.14 §1 п.1–8; записка `design_process_rooms.md` §2–3; арх
040 §5а).

Владеет каналом вверх (если точка входа дала его), реестром каналов миров вниз (тела процессных комнат), окном
дедупа волн и захватом канала вверх модулем. Рассылка: `kernel_broadcast_atomic` ставит волну в служебные очереди
всех каналов миров и поднимает локальное событие у себя; приём — в потоке читателя: окно дедупа → пересылка во все
каналы, кроме источника → внутренние обработчики подсистем по типу волны → локальное событие под замком ядра.
Пересылка и внутренние обработчики замок ядра не берут (записка §2): посредник, чей цикл держит замок в ожидании
памяти, не задерживает чужие волны. Каналы к воркерам пула — не миры: волны туда не идут.

Слой запросов (ТЗ 1.15е; арх 040 §5а правится после кода): `kernel_request_async` / `request_from_thread` — запрос с
ответами охватом «всё дерево» (перепись по `forwarded`) или адресно одному миру по таблице поддерева (`SubtreeTable`,
доклады `SubtreeReport` при присоединении в обе стороны); ящики запросов — на `Mailbox` слоя `sync/`; обработчики
видов запросов — `register_request_handler` (обычные — задачей цикла, поточные — в потоке читателя с отложенным
ответчиком); идентичность мира — здесь (`world_identity`), лок и кадры берут её отсюда.
"""
import collections
import dataclasses

import inspect

from kernel.action_context import (FRAME_MODULE_FUNCTION, KERNEL_IDENTITY, ActionFrame, action_context_snapshot,
                                   current_identity, current_module, frame_scope, identity_of, module_of_identity)
from kernel.atomic import atomic_operation
from kernel.channels.dedup import WaveDedupWindow
from kernel.channels.endpoint import EnvironmentEndpoint
from kernel.channels.broadcast import BROADCAST_DOOR_ACTS, FAILED, BroadcastHandle
from kernel.channels.errors import (BroadcastNoChannelsError, BroadcastPayloadError, NoRouteError, RequestBoxLimitError,
                                    RequestError, RequestHandlerError, StdioCaptureError, StdioHandleClosedError)
from kernel.channels.kinds import (REPORT_ATTACHED, REPORT_DETACHED, REQUEST_ID_BYTES, SCOPE_ROOT, SCOPE_TREE, SCOPE_WORLD, SCOPES,
                                   GlobalsSnapshot, SubtreeReport, Wave, WAVE_ID_BYTES, WorldReply, WorldRequest,
                                   check_world_identity)
from kernel.channels.node import (BODIES_ADOPTED_REQUEST, KEY_MESSAGE, MODE_BUFFER, MODE_DISCARD, PROTOCOL_NATIVE,
                                  WorldChannel, make_protocol)
from kernel.channels.requests import EMPTY_OUTCOME, RequestBox, RequestDispatcher
from kernel.channels.routing import ROUTE_SELF, ROUTE_UP, SubtreeTable
from kernel.channels.projection import FeedProjection
from kernel.channels.uplink import StdioHandleContext
from kernel import system_acts
from kernel.acts import names as act_names
from kernel.acts import scope as acts_scope
from kernel.entities.identifiers import RoomId
from kernel.entities.random import process_random_bytes
from kernel.events import FORM_SYNC, EventPayload, declare_event_kind
from kernel.events.model import SCOPE_UNDER_LOCK
from kernel.notifications import SEVERITY_ERROR, SEVERITY_INFO, SEVERITY_WARNING
from kernel.serialization.structural import PackNeedsAsyncError, StructureError, UnsupportedValueError
from kernel.subsystem import KernelSubsystem
from kernel.tasks import schedule_or_defer_detached_kernel_task, spawn_detached_kernel_task
from sync.async_floor import AsyncManualResetEvent
from sync.errors import WaitExhaustedError
from sync.signals import ManualResetEvent
from sync.atomic import Atomic
from sync.base import deadline_sanity, resolve_quantum
from sync.collections_concurrent import ConcurrentDict
from sync.collections_rw import ReadWriteDict
from sync.tasks import TaskHandle

#: Источник локальной волны в нагрузке события.
SOURCE_LOCAL = 'local'
#: Источник волны с канала вверх.
SOURCE_UPLINK = 'uplink'
#: Имя канала вверх в коллекции каналов — то же слово, что источник, но другой смысл (имя, не источник; X-11).
UPLINK_NAME = 'uplink'

BROADCAST_ARRIVED = declare_event_kind('broadcast_arrived_atomic', SCOPE_UNDER_LOCK,
                                       'волна рассылки прибыла в этот процесс (или отправлена им самим)')


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class BroadcastArrivedPayload(EventPayload):
    """Нагрузка «волна прибыла»: номер, тип, данные, откуда (`local` / `uplink` / источник канала вниз)."""

    wave_id: bytes = b''
    kind: str = ''
    payload: object = None
    source: str = SOURCE_LOCAL


#: Удержание тел одного сообщения, уехавшего ссылками: скоупы менеджера блоков, канал (для диагностики), событие
#: «усыновлено» — будит задачу дедлайна раньше срока.
_BodyHoldEntry = collections.namedtuple('_BodyHoldEntry', 'message_id holds channel adopted')


class KernelChannelManager(KernelSubsystem):
    def __init__(self, kernel):
        super().__init__(kernel, 'channels')
        settings = kernel.settings
        self._dedup = WaveDedupWindow(settings.broadcast_dedup_window_size, settings.broadcast_dedup_window_age)
        self._max_bytes = settings.broadcast_max_bytes
        self._channels = ReadWriteDict('channels.worlds')
        self._wave_handlers = ReadWriteDict('channels.wave_handlers')
        self._object_handlers = ReadWriteDict('channels.object_handlers')
        self._uplink = None
        #: Родитель представился докладом по каналу вверх (идентичность и «та же машина» известны): взводит поток
        #: читателя, ждут — в потоках пула (защищённые настройки мира в контейнере, ТЗ `TZ_kernel_protected_settings`
        #: §2.5); один раз за жизнь процесса — родитель у мира один.
        self._parent_known = ManualResetEvent('channels.parent_known')
        self._owner = None
        self._context = None
        #: Проекция ленты владельца на канал вверх (записка `design_bootstrap_and_run.md` §2.5): одна на канал — писатель
        #: в канал один; снимается вместе с захватом.
        self._projection = None
        self._sealed = False
        self._encoder = None
        self._subscription = None
        # Слой запросов (ТЗ 1.15е): идентичность мира (считается при старте — pid и хранилище уже известны), таблица
        # поддерева, диспетчер и ящики живых запросов.
        self._identity = None
        self._table = SubtreeTable()
        self._requests = RequestDispatcher(self)
        self._boxes = ReadWriteDict('channels.request_boxes')
        #: Занятые места под ящики (ТЗ 1.15ж, пакет 2.5: RQ-02/X-05): место резервируется `compare_exchange` до создания
        #: ящика и освобождается с ним — проверка потолка и занятие неделимы, N потоков сверх потолка не пройдут.
        self._box_slots = Atomic(0)
        #: Скоупы тел отправленных ссылками сообщений (ТЗ 1.15е §2.9): id сообщения → `_BodyHoldEntry`; снимает
        #: подтверждение получателя либо дедлайн `channel_body_hold_deadline`.
        self._body_holds = ConcurrentDict('channels.body_holds')
        self._box_limit = settings.request_box_limit
        self._request_deadline = settings.request_deadline
        self._quantum = resolve_quantum(None)
        #: Обработчики видов запросов от модулей (приложение 06b §2.4): вид → идентичность владельца; виды ядра
        #: здесь не числятся — по этому и отличаются (модулю их не позвать и не снять).
        self._module_request_owners = ReadWriteDict('channels.module_request_owners')

    # --- жизнь ---

    def _start(self):
        kernel = self._kernel
        self._encoder = make_protocol(kernel, PROTOCOL_NATIVE)
        self._identity = check_world_identity(tuple(kernel.globals.store_identity) + (system_acts.pid(),),
                                              'идентичность своего мира')
        # Объекты слоя запросов — до канала вверх: его читатель стартует с конструктором.
        self.register_object_handler(WorldRequest, self._on_request)
        self.register_object_handler(WorldReply, self._on_reply)
        self.register_object_handler(SubtreeReport, self._on_report)
        self.register_request_handler(BODIES_ADOPTED_REQUEST, self._on_bodies_adopted)
        # Подсистемы, стартовавшие раньше, со своими волнами и объектами каналов: глобальные (зеркало, заявки корню,
        # начальный слепок контейнеру). До канала вверх: его поток-читатель стартует с конструктором, и ранняя
        # единица (слепок сразу за заказом комнаты) не должна застать обработчик ещё не зарегистрированным.
        kernel.globals.attach_channels(self)
        spec = kernel.uplink_spec
        if spec is not None:
            # Байты внешней среды — параметр хозяина; ходят только приватными актами `environment.*`, которым пару
            # функций ядро кладёт в свой карантин (записка `design_bootstrap_and_run.md` §2.2).
            kernel.acts.quarantine_for_kernel().set(act_names.ENVIRONMENT_KEY, spec.environment)
            endpoint = EnvironmentEndpoint(kernel, chunk_size=kernel.settings.transport_read_chunk_bytes,
                                           name=UPLINK_NAME)
            self._uplink = WorldChannel(self, endpoint, spec.protocol, name=UPLINK_NAME, source=SOURCE_UPLINK)
            # Доклад о своём поддереве вверх (ТЗ 1.15е §2.5): на старте поддерево — я один; внуки доложатся сами.
            self.send_object_to(SubtreeReport(self._identity, (self._identity,), REPORT_ATTACHED, None), (self._uplink,))
        from kernel.modules.model import ALL_MODULES_LOADED
        self._subscription = kernel.events.kernel_subscribe_atomic(ALL_MODULES_LOADED, self._on_all_loaded, FORM_SYNC)

    async def _shutdown_async(self):
        uplink = self._uplink
        if uplink is not None and not uplink.is_closed:
            await self._await_adoptions_async(uplink)
            await uplink.drain_and_close_async(self._kernel.settings.transport_kill_timeout)

    async def _await_adoptions_async(self, uplink):
        """Перед закрытием канала вверх дождаться подтверждений усыновления тел, уехавших по нему ссылками (ТЗ 1.15ж,
        пакет 1.2): файлы этих тел уходят вместе с процессом, а получатель мог ещё копировать — последнее сообщение
        корневой обязано дойти целиком, не только байтами единицы. Предел — дедлайн удержания (его задачи сами
        отпускают скоупы с WARNING); раньше — если сосед закрыл канал: подтверждать уже некому."""
        settings = self._kernel.settings
        in_time = deadline_sanity(settings.channel_body_hold_deadline, system_acts.monotonic)
        quantum = settings.transport_wait_quantum
        while not uplink.is_closed and in_time():
            pending = [entry for _id, entry in self._body_holds.snapshot() if entry.channel == uplink.name]
            if not pending:
                return
            await pending[0].adopted.try_wait_for(quantum)

    def _shutdown(self):
        for channel in self._channels.values_snapshot():
            channel.close()
        if self._uplink is not None:
            self._uplink.close()
        for message_id, _entry in self._body_holds.snapshot():
            self.release_body_holds(message_id)

    # --- скоупы тел, уехавших ссылками (ТЗ 1.15е §2.9) ---

    def hold_bodies(self, message_id, holds, channel):
        """Запомнить скоупы тел сообщения, уложенного ссылками на файлы (из `send_message_async` канала, в цикле):
        отпустит подтверждение получателя (`bodies.adopted`) либо дедлайн — задача цикла с WARNING."""
        kernel = self._kernel
        entry = _BodyHoldEntry(message_id, tuple(holds), channel.name,
                               AsyncManualResetEvent(f'channels.body_hold:{message_id}'))
        self._body_holds.set(message_id, entry)
        spawn_detached_kernel_task(self._expire_body_holds_async, entry, name=f'channels.body_hold:{message_id}',
                                   loop=kernel.event_loop, kernel=kernel)

    def release_body_holds(self, message_id):
        """Отпустить скоупы тел сообщения; `False` — их нет (уже отпущены или не было)."""
        found, entry = self._body_holds.try_remove(message_id)
        if not found:
            return False
        for hold in entry.holds:
            hold.release()
        entry.adopted.set()
        return True

    async def _expire_body_holds_async(self, entry):
        deadline = self._kernel.settings.channel_body_hold_deadline
        if await entry.adopted.try_wait_for(deadline):
            return
        if self.release_body_holds(entry.message_id):
            self.notify_warning('channels.body_hold_expired',
                                f'канал «{entry.channel}»: получатель не подтвердил усыновление тел сообщения '
                                f'{entry.message_id} за {deadline} с — скоупы отпущены; файл мог смениться раньше копии, '
                                f'получатель увидит отпечаток и сделает чанк ошибочным')

    async def _on_bodies_adopted(self, request, _source):
        """Обработчик запроса «тела усыновлены»: отпустить скоупы, ответить, были ли они."""
        payload = request.payload
        if not isinstance(payload, dict) or not isinstance(payload.get(KEY_MESSAGE), str):
            raise TypeError(f'запрос «{BODIES_ADOPTED_REQUEST}»: нагрузка — словарь с текстовым id сообщения, '
                            f'получено {payload!r}')
        return self.release_body_holds(payload[KEY_MESSAGE])

    @property
    def kernel(self):
        return self._kernel

    @property
    def uplink(self):
        return self._uplink

    @property
    def dedup(self):
        return self._dedup

    def notify_info(self, code, text):
        self._safe_notify(SEVERITY_INFO, code, text)

    def notify_warning(self, code, text):
        self._safe_notify(SEVERITY_WARNING, code, text)

    def _safe_notify(self, severity, code, text):
        """Оповещение менеджера каналов из любого потока (ТЗ 1.15 §1 п.29) — дверью подсистемы."""
        self._notify_from_any_thread(severity, code, text)

    # --- каналы миров вниз ---

    def kernel_open_world_channel_non_atomic(self, name, endpoint, *, source, protocol=PROTOCOL_NATIVE,
                                             same_machine=True, room_id=None):
        """Канал к дочернему миру (тело процессной комнаты): канал строится и доклад ребёнку кодируется ДО замка ядра,
        под замком — только присоединение (`kernel_attach_world_channel_atomic`), потоки читателя и писателя стартуют
        после него (ТЗ 1.15ж, пакет 2.9: X-14, CH-13; вердикт 2.4). Потребитель сообщений — тот, кто открыл канал.
        `same_machine` — ребёнок — процесс на этой машине (из плана заказа; контейнер — ложь): по нему тела едут
        ссылкой или байтами (ТЗ 1.15е §2.9); ребёнку это сообщает доклад родителя. Внутренняя дверь ядра; модулям не
        отдаётся. Занятое имя — `ValueError`; конечная точка закрыта здесь, вне замка (её закрытие — акты)."""
        channel = WorldChannel(self, endpoint, protocol, name=name, source=source, room_id=room_id, start=False)
        channel.same_machine = bool(same_machine)
        report, _holds = self._encoder.encode_object(
            SubtreeReport(self._identity, (self._identity,), REPORT_ATTACHED, bool(same_machine)))
        try:
            self.kernel_attach_world_channel_atomic(channel, report)
        except ValueError:
            endpoint.close()                         # потоков у канала нет — стороны отпускает открывший
            endpoint.release_reader()
            endpoint.release_writer()
            raise
        channel.start_threads()
        return channel

    @atomic_operation('channels.attach_world')
    def kernel_attach_world_channel_atomic(self, channel, report=None):
        """Присоединить готовый канал (без потоков) к коллекции каналов миров под `KernelLock` (ТЗ 1.15 §1 п.28: пока
        замок у держателя «замри», перепись миров не меняется): запись в коллекцию, переходы оболочки комнаты
        (менеджер комнат) и снимков, доклад ребёнку готовыми байтами первой служебной единицей. Занятое имя —
        `ValueError`, канал не тронут. Строит канал и закрывает отвергнутую точку `kernel_open_world_channel_non_atomic`."""
        if not self._channels.try_add(channel.name, channel):
            raise ValueError(f'канал мира «{channel.name}» уже открыт')
        if report is not None and channel.carries_objects:
            channel.enqueue_service(report)
        self._kernel.rooms.world_channel_attached(channel)
        self._kernel.snapshots.child_world_attached(channel)
        return channel

    @atomic_operation('channels.globals_snapshot')
    def kernel_send_globals_snapshot_atomic(self, channel):
        """Начальный слепок глобальных контейнерному ребёнку (у него своё хранилище; ТЗ 1.14 §1 п.15) — служебная
        единица присоединения одной атомарной операцией (ТЗ 1.15ж, пакет 1.17): пары, кодирование и постановка в
        очередь канала под `KernelLock`. Сток журнала глобальных зеркалирует записи волнами под тем же замком, поэтому
        волна о записи, сделанной до слепка, не встаёт в очередь раньше слепка со старым значением. Пересылку чужих
        волн из потоков читателей замок не упорядочивает: слепок несёт поколение зеркала, снятое одним захватом с
        парами, и ребёнок применяет только волны новее (пакет 6.6). Вернуть длину единицы в байтах."""
        store, generation, pairs, frontiers = self._kernel.globals.mirror_snapshot()
        return self.send_object_to(GlobalsSnapshot(tuple(pairs), tuple(store), generation, tuple(frontiers)),
                                   (channel,))

    @atomic_operation('channels.detach_world')
    def kernel_detach_world_channel_atomic(self, name):
        """Исключить канал мира из коллекции под `KernelLock`; вернуть канал (закрывает его вызывающий, вне замка)
        либо `None` — такого канала нет."""
        found, channel = self._channels.try_get(name)
        if not found:
            return None
        self._channels.try_remove(name)
        self._kernel.rooms.world_channel_detached(channel)
        self._drop_channel_routes(channel)
        return channel

    def channel_closed(self, channel):
        """Шов узла канала (из любого потока): канал закрыт — его поддерево выбывает из таблицы с докладом вверх."""
        if channel.source != SOURCE_UPLINK and self._kernel.is_alive():
            self._drop_channel_routes(channel)

    def _drop_channel_routes(self, channel):
        worlds = self._table.remove_channel(channel)
        uplink = self._uplink
        if worlds and uplink is not None and not uplink.is_closed:
            self.send_object_to(SubtreeReport(self._identity, worlds, REPORT_DETACHED, None), (uplink,))

    def _world_channels(self):
        out = list(self._channels.values_snapshot())
        if self._uplink is not None:
            out.append(self._uplink)
        return out

    def world_channel_of_source(self, source):
        """Открытый канал вниз по источнику (id комнаты у тела процессной комнаты) или `None`."""
        for channel in self._channels.values_snapshot():
            if channel.source == source and not channel.is_closed:
                return channel
        return None

    def world_channels(self, except_channel=None):
        """Снимок каналов миров, несущих объекты (вниз и вверх), кроме `except_channel` (по имени или объекту) — для
        мирового лока: держатель пересылает «замри» ровно этому перечню и докладывает его длину (записка 1.15 §1.1)."""
        out = []
        for channel in self._world_channels():
            if not channel.carries_objects or channel.is_closed:
                continue
            if channel is except_channel or channel.name == except_channel or channel.source == except_channel:
                continue
            out.append(channel)
        return tuple(out)

    # --- рассылка ---

    def register_wave_handler(self, kind, handler, *, relay=True):
        """Внутренний обработчик волны типа `kind` у подсистемы ядра: зовётся в потоке читателя без замка ядра
        (`handler(wave, source)`); модулям не отдаётся — им событие `broadcast_arrived_atomic`. `relay=False` —
        пересылку волны дальше делает сам обработчик (мировой лок: «замри» пересылает держатель замка под замком)."""
        self._wave_handlers.set(kind, (handler, bool(relay)))

    def make_wave(self, kind, payload=None):
        """Новая волна от этого мира, уже отмеченная в окне дедупа (эхо не вернётся); отправка — `relay_wave_to`."""
        wave = Wave(process_random_bytes(WAVE_ID_BYTES), kind, payload)
        self._dedup.remember(wave.wave_id)
        return wave

    def relay_wave_to(self, wave, channels):
        """Положить готовую волну (тот же номер) в служебные очереди перечисленных каналов — из любого потока."""
        data = self._encode_wave(wave)
        for channel in channels:
            if channel.carries_objects:
                channel.enqueue_service(data)

    def send_object_to(self, value, channels):
        """Адресный ядерный объект (команда каскада, кадр ребёнка, …) готовыми байтами в служебные очереди
        перечисленных каналов — из любого потока; вернуть длину единицы в байтах."""
        data, _holds = self._encoder.encode_object(value)
        for channel in channels:
            if channel.carries_objects:
                channel.enqueue_service(data)
        return len(data)

    def register_object_handler(self, cls, handler):
        """Внутренний обработчик ядерного объекта канала (не волны): `handler(value, channel)` в потоке читателя."""
        self._object_handlers.set(cls, handler)

    def _encode_wave(self, wave):
        try:
            data, _holds = self._encoder.encode_object(wave)
        except PackNeedsAsyncError:
            raise BroadcastPayloadError('нагрузка волны требует асинхронного чтения тел (холодный чанк): жирное возят '
                                        'адресно, не рассылкой (040 §5а)') from None
        except (UnsupportedValueError, StructureError) as error:
            raise BroadcastPayloadError(f'нагрузка волны не укладывается в 078: {error}') from None
        if len(data) > self._max_bytes:
            raise BroadcastPayloadError(f'волна «{wave.kind}»: {len(data)} байт больше потолка {self._max_bytes} '
                                        f'(настройка broadcast_max_bytes) — жирное возят адресно')
        return data

    def _send_everywhere(self, data, except_channel=None):
        for channel in self._world_channels():
            if channel is except_channel or not channel.carries_objects:
                continue
            channel.enqueue_service(data)

    @atomic_operation('channels.broadcast')
    def kernel_broadcast_atomic(self, kind, payload=None):
        """Волна «случилось нечто» всему дереву процессов (040 §5а): fire-and-forget, бест-эффорт. Постановка в
        очереди писателей каналов — микросекунды; запись — потоки каналов вне замка. У себя — локальное событие.
        Дверь ведёт в акты потоков каналов: ограничение вызвавшего проверяется до постановки (06b §2.2)."""
        acts_scope.check_door_acts(BROADCAST_DOOR_ACTS, 'рассылка')
        wave = Wave(process_random_bytes(WAVE_ID_BYTES), kind, payload)
        data = self._encode_wave(wave)
        self._dedup.remember(wave.wave_id)
        self._send_everywhere(data)
        self._emit_arrived(wave, SOURCE_LOCAL)
        return wave.wave_id

    @atomic_operation('channels.broadcast_start')
    def kernel_start_broadcast_atomic(self, kind, payload, loop):
        """Начать волну с ручкой завершения (шаг `kernel_broadcast_async`, модулю не отдаётся): та же постановка, но
        каждая служебная единица несёт ручку; закрытый канал — сразу «не удалось»; ни одного канала, куда легли
        байты, — `BroadcastNoChannelsError`, и локальное событие не рождается."""
        acts_scope.check_door_acts(BROADCAST_DOOR_ACTS, 'рассылка')
        wave = Wave(process_random_bytes(WAVE_ID_BYTES), kind, payload)
        data = self._encode_wave(wave)
        channels = [channel for channel in self._world_channels() if channel.carries_objects]
        if not channels:
            raise BroadcastNoChannelsError(f'волна «{kind}»: каналов миров нет — ждать записи некому')
        handle = BroadcastHandle(wave.wave_id, loop, (channel.name for channel in channels))
        self._dedup.remember(wave.wave_id)
        queued = 0
        for channel in channels:
            if channel.enqueue_service(data, handle):
                queued += 1
            else:
                handle.mark(channel.name, FAILED, f'канал «{channel.name}» закрыт')
        if not queued:
            raise BroadcastNoChannelsError(f'волна «{kind}»: все каналы миров закрыты ({len(channels)}) — ждать '
                                           f'записи некому')
        self._emit_arrived(wave, SOURCE_LOCAL)
        return handle

    async def kernel_broadcast_async(self, kind, payload=None, *, timeout_sec):
        """Начать рассылку и дождаться записи соседям (приложение 06b §2.3): `BroadcastReport(wave_id, handed,
        failed, timed_out)` — байты легли в пайпы непосредственных соседей либо нет; транзит дальше невидим,
        доставка адресату — подтверждение прикладного уровня. Частичный исход — отчёт, не исключение (откатить
        записанное нельзя); исключение — только отказ скоупа или ни одного открытого канала. Срок `timeout_sec`
        (> 0, обязателен) — по Правилу 3 на **реальных** часах (ждём физическую запись, а не время мира: пауза
        срок не замораживает); по истечении — `timed_out`, запись из очереди не снимается — писатель допишет.
        Отмена ожидания (снос тула, выгрузка, остановка) отменяет только ожидание: байты в очереди остаются."""
        if isinstance(timeout_sec, bool) or not isinstance(timeout_sec, (int, float)):
            raise TypeError(f'timeout_sec — положительные секунды, получено {timeout_sec!r}')
        if timeout_sec <= 0:
            raise ValueError(f'timeout_sec — положительные секунды, получено {timeout_sec!r}')
        kernel = self._kernel
        handle = self.kernel_start_broadcast_atomic(kind, payload, kernel.event_loop)
        deadline = system_acts.monotonic() + timeout_sec
        while not handle.is_done() and kernel.is_alive():
            remaining = deadline - system_acts.monotonic()
            if remaining <= 0:
                break
            await handle.try_wait_for(min(self._quantum, remaining))
        return handle.report()

    def send_wave_from_any_thread(self, kind, payload=None):
        """Волна без замка ядра — для тел актов, ждущих ответа корня в собственном потоке (заявки на память,
        записка §6): постановка в очереди писателей; локального события нет — отправитель ждёт ответ в сегменте."""
        wave = Wave(process_random_bytes(WAVE_ID_BYTES), kind, payload)
        data = self._encode_wave(wave)
        self._dedup.remember(wave.wave_id)
        self._send_everywhere(data)
        return wave.wave_id

    def has_channel_up(self):
        return self._uplink is not None and self._uplink.carries_objects and not self._uplink.is_closed

    def on_kernel_object(self, channel, value):
        """Ядерный объект из потока читателя канала `channel` (записка §2): без замка ядра до локального события."""
        if isinstance(value, Wave):
            self._on_wave(channel, value)
            return
        found, handler = self._object_handlers.try_get(type(value))
        if found:
            self._run_handler(handler, value, channel, f'объекта {type(value).__name__}')
        else:
            self.notify_warning('channels.unknown_object',
                                f'канал «{channel.name}»: обработчика объекта {type(value).__name__} нет — выброшен')

    def _on_wave(self, channel, wave):
        if not self._dedup.remember(wave.wave_id):
            return
        try:
            data = self._encode_wave(wave)
        except BroadcastPayloadError as error:
            self.notify_warning('channels.unknown_object', f'канал «{channel.name}»: волну не переслать — {error}')
            data = None
        found, entry = self._wave_handlers.try_get(wave.kind)
        handler, relay = entry if found else (None, True)
        if data is not None and relay:
            self._send_everywhere(data, except_channel=channel)
        if handler is not None:
            self._run_handler(handler, wave, channel.source, f'волны «{wave.kind}»')
        # Локальное событие — задачей цикла, не из потока читателя: эмит берёт `KernelLock`, а при замершем мире
        # (мировой лок) замок у держателя — читатель, вставший на нём, не прочитал бы «отомри» (записка 1.15 §1.2).
        if self._kernel.is_alive():
            schedule_or_defer_detached_kernel_task(self._kernel, TaskHandle(f'channels.arrived:{wave.kind}'),
                                          self._arrived_async, (wave, channel.source), reason='приёме волны')

    async def _arrived_async(self, wave, source):
        if self._kernel.is_alive():
            self.kernel_broadcast_received_atomic(wave, source)

    def _run_handler(self, handler, value, where, what):
        try:
            handler(value, where)
        except Exception as error:                       # обработчик подсистемы не должен ронять поток канала
            self._safe_notify(SEVERITY_ERROR, 'channels.wave_handler_failed',
                              f'внутренний обработчик {what} упал: {type(error).__name__}: {error}')

    @atomic_operation('channels.broadcast_received')
    def kernel_broadcast_received_atomic(self, wave, source):
        """Локальное событие о прибывшей волне (040 строка 177) — внутренний шаг приёма, модулям не отдаётся."""
        self._emit_arrived(wave, source)

    def _emit_arrived(self, wave, source):
        self._kernel.events.kernel_emit_lazy_atomic(BROADCAST_ARRIVED, lambda: BroadcastArrivedPayload(
            wave_id=wave.wave_id, kind=wave.kind, payload=wave.payload, source=source))

    # --- слой запросов: идентичность, маршрут, доклады (ТЗ 1.15е §2.5) ---

    @property
    def world_identity(self):
        """Идентичность мира: идентичность хранилища глобальных (сегмент, pid корня, жетон старта корня) и свой pid —
        адрес мира для лока, заголовка кадра и запросов (вердикт §8 В1)."""
        return self._identity

    def world_identity_value(self):
        """Идентичность мира текстом — для нагрузок запросов (вердикт 2.11: на проводе текст)."""
        return self._identity.text

    def route(self, world):
        """Куда слать адресное миру `world`: `ROUTE_SELF`, канал вниз, `ROUTE_UP` либо `None` (корень и не знаю)."""
        return self._table.route(check_world_identity(world, 'адресат'), self._identity, self._uplink)

    def wait_parent_known(self, sanity):
        """Дождаться доклада родителя по каналу вверх (поток пула, не цикл): `True` — представился, `False` — ждать
        больше нечего (`sanity` ложь). Без канала вверх — сразу `False`."""
        if self._uplink is None:
            return False
        try:
            self._parent_known.wait(sanity)
        except WaitExhaustedError:
            return False
        return True

    def subtree(self):
        """Все миры моего поддерева, включая меня (по докладам снизу)."""
        return frozenset(self._table.worlds()) | {self._identity}

    def _on_report(self, report, channel):
        # Канал вверх — по источнику, не по тождеству с `_uplink`: поток-читатель стартует в конструкторе канала, а
        # доклад родителя может лежать в трубе ещё до рождения ядра — он разбирается раньше присвоения поля.
        if channel.source == SOURCE_UPLINK:
            channel.peer_identity = report.world
            channel.same_machine = bool(report.same_machine)
            self._parent_known.set()
            return
        if channel.peer_identity is None:
            channel.peer_identity = report.world
        if report.event == REPORT_ATTACHED:
            self._table.add(channel, report.worlds)
        else:
            self._table.remove_worlds(report.worlds)
        uplink = self._uplink
        if uplink is not None and not uplink.is_closed:
            self.send_object_to(report, (uplink,))

    # --- слой запросов: запросы и ответы (ТЗ 1.15е §2.4, §2.6) ---

    def register_request_handler(self, kind, handler, *, threaded=False):
        """Внутренний обработчик вида запроса у подсистемы ядра: обычный — `async handler(request, source) → result`
        задачей цикла (ответ шлёт диспетчер); поточный — `handler(request, source, responder)` в потоке читателя,
        сам пересылает и отвечает через ответчик, когда готов. Модулям не отдаётся (вердикт §8 В6)."""
        self._requests.register(kind, handler, threaded=threaded)

    @staticmethod
    def _module_kind_prefix(kind, what):
        if not isinstance(kind, str) or not kind:
            raise RequestHandlerError(f'{what}: вид запроса — непустая строка, получено {kind!r}')
        prefix, dot, _rest = kind.partition('.')
        if not dot or not prefix or not _rest:
            raise RequestHandlerError(f'{what}: вид запроса «{kind}» — «модуль.вид», первый сегмент — имя модуля')
        return prefix.casefold()

    @atomic_operation('channels.register_request_handler')
    def kernel_register_request_handler_atomic(self, kind, handler):
        """Обработчик вида запроса от модуля (приложение 06b §2.4): `kind` — «имя_модуля.вид», первый сегмент — имя
        вызывающего модуля (чужой префикс — отказ); `handler` — `async def handler(request) → значение 078` либо
        бросает: ошибка уезжает ответом инициатору. Исполняется задачей под кадром функции модуля-владельца
        (ограничения актов нет — это не тело тула); пересылку по охвату делает ядро. Вернуть `kind`."""
        owner = current_identity()
        prefix = self._module_kind_prefix(kind, 'регистрация обработчика запроса')
        if prefix != owner:
            raise RequestHandlerError(f'регистрация обработчика запроса «{kind}»: первый сегмент вида — имя модуля-'
                                      f'владельца «{owner}», а не «{prefix}»')
        if not callable(handler) or not inspect.iscoroutinefunction(handler):
            raise RequestHandlerError(f'обработчик запроса «{kind}» — `async def handler(request)`, получено '
                                      f'{type(handler).__name__}')
        if self._requests.has(kind):
            raise RequestHandlerError(f'обработчик запроса «{kind}» уже зарегистрирован')
        frame = ActionFrame(kind=FRAME_MODULE_FUNCTION, module=module_of_identity(owner), entity=kind)

        async def run_under_frame(request, _source):
            with frame_scope(frame):
                return await handler(request)

        self._module_request_owners.set(kind, owner)
        self._requests.register(kind, run_under_frame)
        return kind

    @atomic_operation('channels.unregister_request_handler')
    def kernel_unregister_request_handler_atomic(self, kind):
        """Снять обработчик вида запроса модуля: только владелец (или ядро при выгрузке); `False` — его не было;
        вид ядра — отказ. Запрос, уже ушедший в задачу, доигрывает и отвечает; новые — «обработчика нет»."""
        found, owner = self._module_request_owners.try_get(kind)
        if not found:
            if self._requests.has(kind):
                raise RequestHandlerError(f'обработчик запроса «{kind}» принадлежит ядру — модулю его не снять')
            return False
        caller = current_identity()
        if caller != owner and caller != KERNEL_IDENTITY:
            raise RequestHandlerError(f'обработчик запроса «{kind}» принадлежит модулю «{owner}», снимает «{caller}»')
        self._module_request_owners.try_remove(kind)
        return self._requests.unregister(kind)

    @atomic_operation('channels.unregister_request_handlers_of')
    def kernel_unregister_request_handlers_of_atomic(self, module):
        """Снять все обработчики запросов модуля (страховочная зачистка при выгрузке); вернуть число снятых."""
        owner = identity_of(module)
        count = 0
        for kind, who in self._module_request_owners.snapshot():
            if who == owner:
                self._module_request_owners.try_remove(kind)
                count += self._requests.unregister(kind)
        return count

    async def kernel_request_module_async(self, kind, payload=None, *, scope, target=None, deadline=None):
        """Запрос модулю другого мира (приложение 06b §2.4): `kind` — «модуль.вид» с префиксом **любого** модуля
        (чужой модуль в другом мире — это и есть межмодульный разговор через миры; в своём мире — публичные функции);
        виды ядра закрыты; охват — `tree`, `world` (адресат — идентичность мира текстом из ответов прежних запросов
        или нагрузки «прибыла», либо `RoomId` удалённой комнаты этого мира — ядро переводит его в идентичность её
        мира по каналу комнаты; комната ещё не доложилась — `NoRouteError`) или `root` — головной процесс дерева (у
        ребёнка — вверх до мира без канала вверх, у корня — себе; решение владельца 23.10: модулю, которому нужна одна
        точка на всё дерево, например хозяину общих ресурсов, иначе не узнать, кто головной). Ответы — как у `kernel_request_async`: по мирам, `missing`, `pending`; мир без
        обработчика отвечает ошибкой «вид неизвестен» (`ReplyError`). Дверь ведёт в акты каналов — проверка
        ограничения вызвавшего до отправки (§2.2)."""
        self._module_kind_prefix(kind, 'запрос модулю')
        if self._requests.has(kind) and not self._module_request_owners.contains(kind):
            raise RequestError(f'запрос модулю: вид «{kind}» принадлежит ядру — модулям закрыт')
        if scope not in (SCOPE_TREE, SCOPE_WORLD, SCOPE_ROOT):
            raise ValueError(f'запрос модулю: охват — «{SCOPE_TREE}», «{SCOPE_WORLD}» или «{SCOPE_ROOT}», получено '
                             f'{scope!r}')
        acts_scope.check_door_acts(BROADCAST_DOOR_ACTS, 'запрос модулю')
        return await self.kernel_request_async(kind, payload, scope=scope, target=target, deadline=deadline)

    def _on_request(self, request, channel):
        self._requests.on_request(request, channel)

    def _on_reply(self, reply, channel):
        self._requests.deliver_reply(reply, channel)

    def offer_reply(self, reply, source):
        """Ответ на свой запрос — в его ящик; `False` — ящика нет (снят по дедлайну)."""
        found, box = self._boxes.try_get(reply.request_id)
        if found:
            box.offer(reply, source)
        return found

    def _world_of_room(self, room_id):
        """Идентичность мира удалённой комнаты по её каналу (вердикт 19.10, отчёт 2.6 ч. II: модуль адресует комнатой,
        ядро переводит в мир); канала нет или комната ещё не доложилась — `NoRouteError`."""
        for channel in self.world_channels():
            if channel.room_id == room_id:
                if channel.peer_identity is None:
                    raise NoRouteError(f'комната {room_id.value} ещё не доложилась о своём мире: адресовать некуда '
                                       f'(повтор запроса — дело клиента)')
                return channel.peer_identity
        raise NoRouteError(f'комната {room_id.value} — не удалённая комната этого мира (канала нет): адресовать некуда')

    def _prepare_request(self, kind, payload, scope, target, deadline, reply):
        if not isinstance(kind, str) or not kind:
            raise ValueError('вид запроса — непустая строка')
        if scope not in SCOPES:
            raise ValueError(f'охват запроса — один из {SCOPES}, получено {scope!r}')
        if scope == SCOPE_WORLD and target is None:
            raise ValueError(f'запрос охватом «{SCOPE_WORLD}» требует адресата')
        if scope == SCOPE_WORLD and isinstance(target, RoomId):
            target = self._world_of_room(target)
        if deadline is None:
            deadline = self._request_deadline
        request = WorldRequest(process_random_bytes(REQUEST_ID_BYTES), self._identity, scope, target, kind, payload,
                               deadline, bool(reply))
        if scope == SCOPE_TREE:
            return request, self.world_channels(), False
        if scope == SCOPE_ROOT:
            if self.has_channel_up():
                return request, (self._uplink,), False
            return request, (), True
        route = self.route(request.target)
        if route is ROUTE_SELF:
            return request, (), True
        if route is ROUTE_UP:
            return request, (self._uplink,), False
        if route is None:
            raise NoRouteError(f'мир {request.target} этому миру неизвестен: ещё не доложился или уже отвалился '
                               f'(повтор запроса — дело клиента)')
        return request, (route,), False

    def _open_box(self, request, targets, local):
        if not request.reply or (not targets and not local):
            return None
        slots = self._box_slots
        while True:
            taken = slots.get()
            if taken >= self._box_limit:
                raise RequestBoxLimitError(f'потолок живых ящиков запросов {self._box_limit} (настройка '
                                           f'request_box_limit) достигнут: клиент плодит запросы без ответа')
            if slots.compare_exchange(taken, taken + 1) == taken:
                break
        sources = tuple(channel.source for channel in targets) if not local else (None,)
        # Головной мир каждого канала — тот, кто доложил о себе первой единицей канала: без его ответа (и его
        # `forwarded`) перепись не знает, сколько ответов ждать по каналу (ТЗ 1.15ж, пакет 5.5: найдено стендом).
        heads = {channel.source: channel.peer_identity for channel in targets} if not local else {}
        box = RequestBox(request, sources, self._kernel.event_loop, self._quantum, heads=heads)
        if not self._boxes.try_add(request.request_id, box):
            slots.decrement()
            raise RequestError(f'запрос {request.request_id!r} уже ждёт ответа: номер запроса повторён')
        return box

    def _send_request(self, request, targets, local):
        try:
            if targets:
                self.send_object_to(request, targets)
        except (PackNeedsAsyncError, UnsupportedValueError, StructureError) as error:
            raise RequestError(f'нагрузка запроса «{request.kind}» не укладывается в 078: {error}') from None
        if local:
            self._requests.on_request(request, None)

    def _close_box(self, box):
        removed, _ = self._boxes.try_remove(box.request.request_id)
        if removed:
            self._box_slots.decrement()
        return box.outcome()

    def _reply_to_owner_object(self, request_id, initiator, error):
        """Ответ владельца канала вверх на владельческий объект с номером запроса (горячая загрузка): `WorldReply` —
        по каналу вверх, родитель кладёт его в свой ящик штатным путём."""
        uplink = self._uplink
        if uplink is None or uplink.is_closed:
            raise StdioHandleClosedError('канал процесса вверх закрыт: ответ родителю некуда отправить')
        self.send_object_to(WorldReply(request_id, initiator, self._identity, 0, None, error), (uplink,))

    def open_object_reply_box(self, kind, channel, deadline):
        """Ящик ответа на свой объект, который едет в канал не запросом `WorldRequest`, а объектом своей подсистемы
        с номером запроса (горячая загрузка — `ApplySnapshot`, вердикт 1(в) разбора bootstrap): номер, инициатор,
        перепись по каналу и дедлайн — те же, что у запроса; ответ ребёнка `WorldReply` идёт в ящик штатным путём.
        Вернуть ящик (`box.request` несёт номер и инициатора); закрыть — `close_object_reply_box` в `finally`."""
        request = WorldRequest(process_random_bytes(REQUEST_ID_BYTES), self._identity, SCOPE_TREE, None, kind, None,
                               deadline, True)
        return self._open_box(request, (channel,), False)

    def close_object_reply_box(self, box):
        """Снять ящик своего объекта; вернуть итог `RequestOutcome`."""
        return self._close_box(box)

    async def kernel_request_async(self, kind, payload=None, *, scope, target=None, deadline=None, reply=True):
        """Запрос с ответами (ТЗ 1.15е §2.2): охват `tree` — во все стороны, перепись по `forwarded`; `world` — адресно
        по таблице (`NoRouteError` сразу, если маршрута нет). Ждать — до переписи или дедлайна (длительность в
        секундах; умолчание — настройка `request_deadline`). `reply=False` — отправить и вернуться. Вернуть
        `RequestOutcome(replies, missing, pending)`."""
        request, targets, local = self._prepare_request(kind, payload, scope, target, deadline, reply)
        box = self._open_box(request, targets, local)
        if box is None:
            self._send_request(request, targets, local)
            return EMPTY_OUTCOME
        try:
            self._send_request(request, targets, local)
            await box.wait_async(self._kernel.is_alive)
        finally:
            outcome = self._close_box(box)
        return outcome

    def request_from_thread(self, kind, payload=None, *, scope, target=None, deadline=None, reply=True,
                            floor_check=True, on_box=None):
        """Поточная тропа того же запроса — для носителей под замком (мировой лок: луп стоит намеренно) и тел актов
        в своих потоках; из потока цикла — нарушение этажей, кроме `floor_check=False`: синхронный акт, который по
        канону ждёт другой процесс в том потоке, где его позвали (заявка глобальных корню), — ответ приносит поток
        читателя канала, не этот цикл."""
        request, targets, local = self._prepare_request(kind, payload, scope, target, deadline, reply)
        box = self._open_box(request, targets, local)
        if box is None:
            self._send_request(request, targets, local)
            return EMPTY_OUTCOME
        try:
            if on_box is not None:
                on_box(box)                          # инициатору — ящик такта (ответ-ошибка за мир, WL-04)
            self._send_request(request, targets, local)
            box.wait_from_thread(self._kernel.is_alive, floor_check=floor_check)
        finally:
            outcome = self._close_box(box)
        return outcome

    # --- канал вверх: захват ---

    @atomic_operation('channels.has_stdio_handle')
    def kernel_has_stdio_handle_atomic(self):
        """Есть ли у процесса канал вверх (нет — ядро встроено или собрано без точки входа)."""
        return self._uplink is not None

    @atomic_operation('channels.stdio_handle_owner')
    def kernel_check_stdio_handle_is_captured_atomic(self):
        """Имя модуля, захватившего канал вверх, или `None` (не захвачен или канала нет)."""
        return self._owner

    @staticmethod
    def _in_init_of(module):
        return any(frame.kind == FRAME_MODULE_FUNCTION and frame.module == module and frame.entity == 'init'
                   for frame in action_context_snapshot())

    @atomic_operation('channels.capture_stdio_handle')
    def kernel_try_capture_stdio_handle_atomic(self):
        """Захват канала вверх модулем (ТЗ 1.14 §1 п.3): только из его `init`; эксклюзивно — занято или канала
        нет: `None`. Владение — до выгрузки модуля (снимает ядро по журналу регистраций)."""
        module = current_module()
        if module is None or not self._in_init_of(module):
            raise StdioCaptureError('захват канала процесса — только из init модуля: владение каналом вверх '
                                    'задаётся при загрузке и держится до выгрузки')
        if self._uplink is None or self._owner is not None:
            return None
        self._owner = current_identity()
        self._context = StdioHandleContext(self._uplink, self._owner, self._reply_to_owner_object)
        self._uplink.set_mode(MODE_BUFFER)
        return self._context

    @atomic_operation('channels.create_feed_projection')
    def kernel_create_feed_projection_atomic(self, policy, reports, deliver=None, on_input_end=None,
                                             deliver_change=None):
        """Проекция ленты на канал вверх у модуля, захватившего канал (записка `design_bootstrap_and_run.md` §2.5):
        очередь вывода по `policy`, доклады `reports`, вход — `deliver(сообщение)` и `deliver_change(изменение ленты)`
        (второй уровень, ТЗ 1.15и), конец входа — `on_input_end()`.
        Одна на канал; канала нет или он не у вызывающего — `StdioCaptureError`. Задачи писателя и читателя ставит
        владелец своей дверью; при выгрузке владельца проекция финиширует вместе со снятием захвата."""
        context = self._context
        if context is None or self._owner != current_identity():
            raise StdioCaptureError('проекция на канал процесса — только у модуля, захватившего канал вверх в init')
        if self._projection is not None:
            raise StdioCaptureError(f'проекция на канал процесса уже есть («{self._projection.name}»): писатель в канал '
                                    f'один')
        kernel = self._kernel
        self._projection = FeedProjection(
            f'{context.module}.uplink', policy=policy, reports=reports,
            alive=lambda: kernel.is_alive() and not context.is_closed,
            quantum=kernel.settings.transport_wait_quantum, deliver=deliver, on_input_end=on_input_end,
            channel=context, deliver_change=deliver_change)
        return self._projection

    @atomic_operation('channels.release_stdio_handle_of')
    def kernel_release_stdio_handle_of_atomic(self, module):
        """Шов автоснятия при выгрузке модуля: снять захват канала вверх этим модулем; `False` — не его."""
        if self._owner is None or self._owner != identity_of(module):
            return False
        if self._projection is not None:
            self._projection.finish()                # писатель выписывает хвост и выходит
            self._projection = None
        self._context._kill()
        self._context = None
        self._owner = None
        if self._sealed and self._uplink is not None:
            self._uplink.set_mode(MODE_DISCARD)
        return True

    def _on_all_loaded(self, payload):
        self._sealed = True
        uplink = self._uplink
        if uplink is not None and self._owner is None:
            uplink.set_mode(MODE_DISCARD)
            self._notify(SEVERITY_WARNING, 'channels.no_owner',
                         'канал процесса вверх никто не захватил в init: входящие сообщения отбрасываются (волны ходят); '
                         'обычно его берёт модуль bootstrap')
        return None

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot.update(owner=self._owner, worlds={name: channel.debug_snapshot()
                                                   for name, channel in self._channels.snapshot()},
                        uplink=self._uplink.debug_snapshot() if self._uplink is not None else None,
                        dedup=self._dedup.size(), subtree=self._table.debug_snapshot(),
                        request_boxes=self._boxes.size(), requests=self._requests.debug_snapshot(),
                        body_holds=self._body_holds.size())
        return snapshot
