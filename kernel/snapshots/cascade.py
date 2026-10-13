# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Каскад сквозных контекстов — матрёшка (ТЗ 1.15 §1 п.21–22, §2.7; записка `design_snapshots_and_world_lock.md` §9.2).

Две стороны одного механизма, обе — внутри менеджера снимков:

- **`CaptureCascade`** — сторона родителя: сквозной контекст (`through=True`) командует зеркальным контекстам в
  дочерних мирах объектами `capture_command` (создать / снять с запросом / обновить / освободить) по каналам вниз,
  принимает кадры детей объектами `child_frame` **в потоке читателя** и кладёт их в журнал записью «вложенный кадр»
  (без замка — `journal.append` потокобезопасен); следующий кадр контекста, который заказал, несёт их записями
  `CHILD_FRAME`. Запрос каскадирует без изменений (п.21): «какой хочешь» — зеркало решает само, «полный» — по явной
  просьбе и по интервалу головного. Родитель детей не ждёт (п.22).
- **`MirrorContexts`** — сторона ребёнка: команды с канала вверх → очередь команд, которую разбирает одна задача
  цикла с отсоединённым контекстом (поток читателя замок не берёт; команды исполняются строго по очереди — две
  укладки одного зеркала не накладываются, ТЗ 1.15ж пакет 1.7) → обычный `CaptureContext` от имени ядра с
  идентификатором каскада головного контекста (один на всё дерево: внуки адресуются им же, операция лока «сними I»
  находит зеркало по нему на любой глубине); кадры — вверх объектами строго по возрастанию номера: кадр старее уже
  отданного (укладка P, которую обогнало I держателя под замером) уронен с предупреждением
  `snapshots.stale_frame_dropped`; переполнение очереди записи вверх или кадр больше единицы транспорта — кадр
  уронен с предупреждением, зеркало теряет базу (следующий его кадр — I по его же контракту).

Команда снизу или кадр сверху — рассинхрон топологии: предупреждение `snapshots.cascade_misrouted`, ничего не делается.
Упавшая команда у ребёнка — ERROR `snapshots.mirror_failed` (задача цикла без него умерла бы молча), зеркало и
исполнитель живут.
"""
import dataclasses

from kernel.atomic import detached_context
from kernel.entities.activity import RemoteRoomActivity
from kernel.entities.identifiers import IdentifierError, RoomId
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from kernel.snapshots.capture import Selection
from kernel.snapshots.model import (ACTION_CAPTURE, ACTION_CREATE, ACTION_RELEASE, ACTION_UPDATE, COHERENCE_AFTER_TIMEOUT,
                                    COHERENCE_FROZEN, OPERATION_CAPTURE_I, REQUEST_FULL, CaptureVetoedError)
from kernel.snapshots.transport import CaptureCommand, ChildFrame
from kernel.world_lock.model import WorldLockError
from kernel.tasks import schedule_or_defer_kernel_task
from sync.async_floor import AsyncAutoResetEvent
from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentDict, ConcurrentQueue
from sync.collections_rw import ReadWriteDict
from sync.errors import WaitExhaustedError
from sync.tasks import TaskHandle


def mirror_settings(settings):
    """Настройки зеркала из настроек головного (записка §9.2): выборка — весь мир ребёнка, «насквозь» — внукам,
    собственного интервала I нет (п.21: периодичность — у головного), остальное — как у головного."""
    return dataclasses.replace(settings, rooms=None, through=True, i_frame_interval=None)


class CaptureCascade:
    """Сторона родителя: команды вниз, кадры детей — в журнал."""

    __slots__ = ('_manager',)

    def __init__(self, manager):
        self._manager = manager

    # --- адресаты ---

    def _targets(self, context):
        """Каналы дочерних миров из выборки контекста: весь мир — все каналы вниз с объектами; перечень комнат —
        каналы, чей источник — процессная комната из выборки (по цепочке комнат)."""
        channels = self._manager.kernel.channels
        uplink = channels.uplink
        out = []
        settings = context.settings
        selection = None
        if settings.rooms is not None:
            selection = Selection(settings.rooms, self._manager.kernel.activities._registry)
        for channel in channels.world_channels():
            if channel is uplink:
                continue
            if selection is None or self._in_selection(selection, channel.source):
                out.append(channel)
        return out

    def _in_selection(self, selection, source):
        try:
            room_id = RoomId(source)
        except IdentifierError:
            return False
        activities = self._manager.kernel.activities
        if not activities.kernel_activity_exists_atomic(room_id):
            return False
        room = activities.kernel_get_activity_atomic(room_id)
        return isinstance(room, RemoteRoomActivity) and selection.contains(room.id, room.room_id)

    def targets_of(self, context):
        """Каналы дочерних миров из выборки контекста — носителю замера (записка §9.5)."""
        return tuple(self._targets(context))

    def _send(self, context, command, channels=None):
        targets = self._targets(context) if channels is None else list(channels)
        if targets:
            self._manager.kernel.channels.send_object_to(command, targets)

    # --- события контекстов (вызывает менеджер) ---

    def on_context_created(self, context):
        if context.settings.through:
            self._send(context, CaptureCommand(context.cascade_id, ACTION_CREATE, settings=mirror_settings(context.settings)))

    def on_capture(self, context, request):
        """После атомарной фазы снятия: детям тот же запрос (`REQUEST_*`)."""
        if context.settings.through:
            self._send(context, CaptureCommand(context.cascade_id, ACTION_CAPTURE, request=request))

    def on_settings_changed(self, context, changes):
        if context.settings.through and changes:
            self._send(context, CaptureCommand(context.cascade_id, ACTION_UPDATE, changes=dict(changes)))

    def on_context_released(self, context):
        if context.settings.through:
            self._send(context, CaptureCommand(context.cascade_id, ACTION_RELEASE))

    def on_child_world_attached(self, channel):
        """Новый канал дочернего мира: каждому живому сквозному контексту, в чью выборку он входит, — «создать»
        (ядро помнит сквозные контексты, ТЗ §2.7)."""
        for context in self._manager.live_contexts():
            if context.settings.through and channel in self._targets(context):
                self._send(context, CaptureCommand(context.cascade_id, ACTION_CREATE, settings=mirror_settings(context.settings)),
                           channels=(channel,))

    # --- кадры детей (поток читателя) ---

    def on_child_frame(self, frame, channel):
        manager = self._manager
        if not manager.hooks.note_child_frame(frame.context_id, channel.source, frame.kind, frame.number, frame.base,
                                              frame.data, frame.token):
            # Кадр тяжелее потолка журнала — уронен один (ТЗ 1.15ж, пакет 1.8: snap-10а): линия ребёнка разорвана,
            # ребёнку — «полный», чтобы она началась заново; прочие читатели журнала ничего не потеряли.
            manager.notify_from_thread(SEVERITY_WARNING, 'snapshots.journal_entry_dropped',
                                       f'кадр {frame.kind} №{frame.number} ребёнка «{channel.source}» для контекста '
                                       f'{frame.context_id} ({len(frame.data)} байт) тяжелее потолка журнала '
                                       f'({manager.hooks.journal.max_bytes} байт, настройка snapshot_journal_max_bytes) '
                                       f'— уронен; ребёнку послан «полный»')
            manager.kernel.channels.send_object_to(CaptureCommand(frame.context_id, ACTION_CAPTURE, request=REQUEST_FULL),
                                                   (channel,))
        if frame.token is not None:                      # кадр замера: держатель этого мира ждёт его (записка §9.5)
            manager.note_frozen_frame(frame.token, channel.source)


class MirrorContexts:
    """Сторона ребёнка: зеркальные контексты по командам родителя."""

    __slots__ = ('_manager', '_mirrors', '_dropping', '_commands', '_signal', '_executor', '_sent')

    def __init__(self, manager):
        self._manager = manager
        self._mirrors = ReadWriteDict('snapshots.mirrors')
        self._dropping = False
        self._commands = ConcurrentQueue('snapshots.mirror_commands')        # поток читателя кладёт, исполнитель берёт
        self._signal = AsyncAutoResetEvent('snapshots.mirror_commands')
        self._executor = Atomic(0)                                           # 1 — задача-исполнитель поставлена
        self._sent = ConcurrentDict('snapshots.mirror_sent')                 # id зеркала → номер последнего кадра вверх

    def get(self, context_id):
        found, context = self._mirrors.try_get(context_id)
        return context if found else None

    def create(self, context_id, settings):
        """Зеркальный контекст по команде «создать» (идемпотентно: повтор — то же зеркало); вето на создание —
        предупреждение и `None`. Владелец — ядро (операция зовётся от его имени)."""
        context = self.get(context_id)
        if context is not None:
            return context
        manager = self._manager
        try:
            context = manager._create_mirror_context_atomic(settings, context_id)
        except CaptureVetoedError as error:
            manager.notify(SEVERITY_WARNING, 'snapshots.mirror_vetoed',
                           f'зеркальный контекст {context_id} не создан: {error}')
            return None
        self._mirrors.set(context_id, context)
        return context

    def count(self):
        return self._mirrors.size()

    # --- команды (поток читателя → очередь → одна задача цикла) ---

    def on_command(self, command, channel):
        """Из потока читателя: команду — в очередь; исполнителя поставить один раз (первый — ставит, остальные —
        будят). Цикла ещё нет — исполнитель отложен до сигнала и разберёт очередь, когда стартует."""
        kernel = self._manager.kernel
        if not kernel.is_alive():
            return
        self._commands.enqueue(command)
        if self._executor.compare_exchange(0, 1) == 0:
            schedule_or_defer_kernel_task(kernel, TaskHandle('snapshots.cascade'), self._run_async, (),
                                          context=detached_context(), reason='команде каскада снимков')
            return
        loop = kernel.event_loop
        if loop is not None:
            self._signal.set_from_thread(loop)

    def pending_commands(self):
        """Команды в очереди исполнителя (диагностика и тесты)."""
        return self._commands.size()

    async def _run_async(self):
        """Исполнитель: команды строго по очереди, пока ядро живо; упавшая команда — ERROR, исполнитель живёт."""
        kernel = self._manager.kernel
        while kernel.is_alive():
            found, command = self._commands.try_dequeue()
            if not found:
                try:
                    await self._signal.wait(lambda: kernel.is_alive() and self._commands.size() == 0)
                except WaitExhaustedError:
                    pass                                            # ядро умерло либо очередь пополнилась
                continue
            await self._handle_async(command)

    async def _handle_async(self, command):
        manager = self._manager
        if not manager.kernel.is_alive():
            return
        try:
            await self._execute_async(command)
        except Exception as error:                                  # граница задачи ядра: молчать нельзя (080)
            if manager.kernel.is_alive():
                manager.notify(SEVERITY_ERROR, 'snapshots.mirror_failed',
                               f'команда каскада «{command.action}» контексту {command.context_id} упала: '
                               f'{type(error).__name__}: {error}')

    async def _execute_async(self, command):
        manager = self._manager
        context_id, action = command.context_id, command.action
        if action == ACTION_CREATE:
            self.create(context_id, command.settings)
            return
        context = self.get(context_id)
        if context is None or not context.is_alive:
            return                                                  # команда незнакомому зеркалу — тишина
        if action == ACTION_CAPTURE:
            context._coherence = ((COHERENCE_AFTER_TIMEOUT, False, ()) if command.coherence == COHERENCE_AFTER_TIMEOUT
                                  else None)
            try:
                if command.request == REQUEST_FULL:
                    tail, main = await context.capture_i_frame_async()
                    frames = (tail, main) if tail is not None else (main,)
                else:
                    frames = (await context.capture_frame_async(),)
            finally:
                context._coherence = None
            for frame in frames:
                self._send_up(context_id, context, frame)
        elif action == ACTION_UPDATE:
            context.update_settings(**command.changes)
        elif action == ACTION_RELEASE:
            self._mirrors.try_remove(context_id)
            self._sent.try_remove(context_id)
            context.release()

    # --- кадры вверх ---

    def _is_stale(self, context_id, number):
        """Номер кадра против последнего отданного вверх по этому зеркалу — одним захватом: `True` — кадр старее
        (укладку обогнал I держателя под замером), наверх не едет; иначе номер запомнен."""
        def advance(found, previous):
            return (not found or number > previous), number
        found, previous = self._sent.update_or_remove(context_id, advance)
        return found and number <= previous

    def _send_up(self, context_id, context, frame, token=None):
        """Кадр зеркала — объектом вверх строго по возрастанию номера; потолок очереди записи или единицы транспорта
        → кадр уронен (ТЗ §2.7)."""
        manager = self._manager
        kernel = manager.kernel
        try:
            uplink = kernel.channels.uplink
            if uplink is None or uplink.is_closed:
                return
            if self._is_stale(context_id, frame.number):
                manager.notify(SEVERITY_WARNING, 'snapshots.stale_frame_dropped',
                               f'кадр {frame.kind} №{frame.number} зеркала {context_id} старее уже отданного вверх '
                               f'(его укладку обогнал I под замером) — наверх не едет; база зеркала — отданный I')
                return
            settings = kernel.settings
            reason = None
            if uplink.writes_pending() >= settings.snapshot_child_frame_queue:
                reason = (f'очередь записи канала вверх полна ({settings.snapshot_child_frame_queue} единиц, настройка '
                          f'snapshot_child_frame_queue): родитель не успевает читать')
            elif len(frame.bytes) > settings.transport_max_unit_bytes:
                reason = (f'кадр {len(frame.bytes)} байт больше единицы транспорта ({settings.transport_max_unit_bytes}, '
                          f'настройка transport_max_unit_bytes)')
            if reason is not None:
                context._has_base = False                           # ребёнок помнит: следующий его кадр — I
                if not self._dropping:
                    self._dropping = True
                    manager.notify(SEVERITY_WARNING, 'snapshots.child_frame_dropped',
                                   f'кадр {frame.kind} №{frame.number} зеркала {context_id} уронен: {reason}; '
                                   f'следующий кадр зеркала — I')
                return
            self._dropping = False
            kernel.channels.send_object_to(ChildFrame(context_id, frame.kind, frame.number, frame.base, frame.bytes,
                                                      token), (uplink,))
        finally:
            frame.release()                                         # скоупы тел наверху бессмысленны (ТЗ п.34)

    def release_all(self):
        for context_id, context in self._mirrors.snapshot():
            self._mirrors.try_remove(context_id)
            self._sent.try_remove(context_id)
            context.release()

    # --- операция лока «сними I зеркала» (поток-держатель, под его замком; записка §9.5) ---

    def capture_frozen(self, arguments, token):
        """Операция `OPERATION_CAPTURE_I` в этом мире: дождаться кадров замера от прямых детей (не дольше `wait`),
        снять I зеркала с пометкой когерентности, уложить синхронно и отправить вверх с пометкой токена; вернуть
        `{number, missing}` для «сделано». Зеркала нет — ошибка (мир попадёт в перечень «без кадра» у инициатора)."""
        if not isinstance(arguments, dict):
            raise WorldLockError(f'операция «{OPERATION_CAPTURE_I}»: аргументы — словарь, получено {type(arguments).__name__}')
        context_id = arguments.get('context_id')
        context = self.get(context_id)
        if context is None or not context.is_alive:
            raise WorldLockError(f'операция «{OPERATION_CAPTURE_I}»: зеркала контекста {context_id} в этом мире нет')
        manager = self._manager
        channels = manager.kernel.channels
        expected = {channel.source for channel in channels.world_channels(except_channel=channels.uplink)}
        arrived = manager.wait_frozen_frames(token, expected, arguments.get('wait') or 0.0) if token is not None else set()
        missing = tuple(sorted(expected - arrived))
        context._coherence = (COHERENCE_FROZEN, not missing, missing)
        try:
            tail, main = manager._capture_i_long_atomic(context, True, token)
            for captured in (tail, main):
                if captured is not None:
                    self._send_up(context_id, context, context._finish(captured), token)
        finally:
            context._coherence = None
        return {'number': main.number, 'missing': list(missing)}


__all__ = ['CaptureCascade', 'MirrorContexts', 'mirror_settings']
