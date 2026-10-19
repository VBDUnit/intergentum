# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Слой запросов: ящик, ответчик, диспетчер (ТЗ 1.15е §2.4, §2.6; арх 040 §5а — правится после кода).

Ящик `RequestBox` — обобщение почтового ящика инициатора мирового лока (`AckCollector` 1.15а): перепись ожидаемых
ответов по докладам о пересылке (`forwarded` в каждом ответе — ровно механика «залочился»), дедлайн — длительность от
отправки, две тропы ожидания на одном `Mailbox` слоя `sync/` (асинхронная — клиент в корутине; поточная — инициатор
под замком, луп заморожен намеренно). Состояние счёта меняет только ждущий — гонок по построению нет.

Диспетчер `RequestDispatcher` живёт у менеджера каналов и работает в потоке читателя канала без замка ядра: решает
«мне / переслать», ставит обычный обработчик задачей цикла с отсоединённым контекстом, поточный зовёт на месте с
ответчиком в руках (`Responder` — отложенный: ответить можно из любого потока и в любой момент, грант арбитра
отвечает из такта протухания), шлёт ответ по маршруту инициатора.
"""
import collections

from kernel import system_acts
from kernel.atomic import detached_context
from kernel.channels.errors import (NoRouteError, ReplyError, RequestDeadlineError, RequestError,
                                    UnknownRequestError, error_text)
from kernel.channels.kinds import SCOPE_ROOT, SCOPE_TREE, WorldReply, check_world_identity
from kernel.channels.routing import ROUTE_SELF, ROUTE_UP
from kernel.notifications import SEVERITY_WARNING
from kernel.tasks import schedule_or_defer_detached_kernel_task, spawn_kernel_task
from sync.atomic import Atomic
from sync.base import deadline_sanity, resolve_quantum
from sync.collections_rw import ReadWriteDict
from sync.errors import WaitExhaustedError
from sync.mailbox import Mailbox
from sync.tasks import TaskHandle

#: Итог запроса: `replies` — `{идентичность мира: результат | ReplyError}`, `missing` — источники каналов без единого
#: ответа к дедлайну, `pending` — сколько ожидаемых по переписи ответов не пришло (внуки, доложенные числом),
#: `sources` — `{идентичность мира: источник канала, по которому пришёл его ответ}`: тем же словом, что `missing`, так
#: называются миры в перечнях неответивших (ТЗ 1.15ж, пакет 4.8).
RequestOutcome = collections.namedtuple('RequestOutcome', 'replies missing pending sources', defaults=({},))
EMPTY_OUTCOME = RequestOutcome({}, (), 0, {})


_Failure = collections.namedtuple('_Failure', 'world text')


class RequestBox:
    """Ящик одного запроса инициатора: ответы кладут потоки читателей, разбирает ждущий (одна из двух троп)."""

    __slots__ = ('request', 'replies', 'sources', 'per_channel', 'expected', 'received', '_box', '_started', '_failed',
                 '_heads', '_heads_waiting')

    def __init__(self, request, sources, loop, quantum, heads=None):
        self.request = request
        self.replies = {}
        self.sources = {}
        #: Доклады по каналам — по источнику канала (id комнаты у тела процессной комнаты; `uplink` у канала вверх):
        #: так же их называет перечень неответивших и пометка когерентности снимка.
        self.per_channel = {source: 0 for source in sources}
        self.expected = len(sources)
        self.received = 0
        self._box = Mailbox(f'channels.request.{request.kind}', loop=loop, quantum=quantum)
        self._started = system_acts.monotonic()
        #: Миры, за которых ответила ошибкой сторона инициатора (ТЗ 1.15ж, пакет 2.11: WL-04, вердикт 2.5): мир
        #: доложил, что отпустил себя сам, — его ответа больше не будет; пришедший позже настоящий ответ заменяет
        #: значение, но не считается вторым.
        self._failed = set()
        #: Головной мир канала (источник → идентичность, доложенная ребёнком; `None` — ещё не доложился). Ответ внука
        #: может обогнать ответ ребёнка — без этого счёт «пришло ≥ ждём» закрыл бы ящик до того, как ребёнок сообщит
        #: своё `forwarded`. Канал с неизвестным головным ждёт по одному счёту, как раньше.
        self._heads = dict(heads or {})
        self._heads_waiting = {source for source, world in self._heads.items() if world is not None}

    def offer(self, reply, source):
        """Из потока читателя (или из цикла при ответе себе): ответ с подходящим номером."""
        self._box.post((reply, source))

    def offer_failure(self, world, source, text):
        """Ответ-ошибка за мир `world` (из любого потока): мир сообщил, что ответа не будет (самоотпуск держателя
        во время фазы); уже ответивший мир не трогается."""
        self._box.post((_Failure(check_world_identity(world, 'мир ответа-ошибки'), text), source))

    def _absorb(self, box):
        for reply, source in box.drain():
            world = reply.world
            self.sources.setdefault(world, source)
            if source in self._heads_waiting and world == self._heads[source]:
                self._heads_waiting.discard(source)
            if isinstance(reply, _Failure):
                if world in self.replies:
                    continue                           # мир успел ответить сам — его ответ и есть итог
                self._failed.add(world)
                value, forwarded = ReplyError(reply.text), 0
            else:
                value = ReplyError(reply.error) if reply.error is not None else reply.result
                forwarded = reply.forwarded
                if world in self._failed:
                    self._failed.discard(world)
                    self.replies[world] = value        # за него уже засчитано — значение уточнено, счёт тот же
                    continue
            self.received += 1
            self.expected += forwarded
            if source in self.per_channel:
                self.per_channel[source] += 1
            self.replies[world] = value
        return self.received >= self.expected and not self._heads_waiting

    def remaining(self):
        return max(0.0, self._started + self.request.deadline - system_acts.monotonic())

    def wait_from_thread(self, sanity, *, floor_check=True):
        return self._box.wait(self._absorb, sanity, self.remaining(), floor_check=floor_check)

    async def wait_async(self, sanity):
        return await self._box.wait_async(self._absorb, sanity, self.remaining())

    def outcome(self):
        missing = tuple(source for source, count in self.per_channel.items() if count == 0)
        return RequestOutcome(dict(self.replies), missing, max(0, self.expected - self.received), dict(self.sources))


class Responder:
    """Отложенный ответчик поточного обработчика: пересылает запрос (`relay`) и отвечает (`reply`) из любого потока,
    в любой момент — один раз."""

    __slots__ = ('_dispatcher', 'request', '_channel', '_replied')

    def __init__(self, dispatcher, request, channel):
        self._dispatcher = dispatcher
        self.request = request
        self._channel = channel
        self._replied = Atomic(0)

    @property
    def source(self):
        """Источник канала, откуда пришёл запрос (`None` — запрос себе)."""
        return None if self._channel is None else self._channel.source

    @property
    def channel(self):
        """Канал, откуда пришёл запрос (`None` — запрос себе): обратный путь для адресного без ответа («отмер»)."""
        return self._channel

    def relay(self, channels, *, request=None):
        """Переслать запрос в перечисленные каналы (кроме источника); вернуть число пересылок для `forwarded`.
        `request` — тот же запрос с другой нагрузкой для детей (номер обязан совпасть: по нему идут ответы)."""
        if request is None:
            request = self.request
        elif request.request_id != self.request.request_id:
            raise RequestError('пересылка вниз — тот же запрос: номер запроса менять нельзя')
        return self._dispatcher.relay(request, channels, except_channel=self._channel)

    def reply(self, result=None, *, error=None, forwarded=0):
        if self._replied.compare_exchange(0, 1) != 0:
            raise RequestError(f'запрос «{self.request.kind}» уже отвечен: ответчик одноразовый')
        self._dispatcher.send_reply(self.request, self._channel, result=result, error=error, forwarded=forwarded)


class RequestDispatcher:
    def __init__(self, manager):
        self._manager = manager
        self._kernel = manager.kernel
        self._handlers = ReadWriteDict('channels.request_handlers')
        self._quantum = resolve_quantum(None)

    # --- реестр обработчиков ---

    def register(self, kind, handler, *, threaded=False):
        if not isinstance(kind, str) or not kind:
            raise ValueError('вид запроса — непустая строка')
        if not callable(handler):
            raise TypeError(f'обработчик запроса «{kind}» — вызываемое')
        if not self._handlers.try_add(kind, (handler, bool(threaded))):      # проверка и вставка — один захват (X-05)
            raise ValueError(f'обработчик запроса «{kind}» уже зарегистрирован')

    def unregister(self, kind):
        """Снять обработчик вида; `False` — его не было. Запрос, уже ушедший в задачу, доигрывает и отвечает."""
        removed, _entry = self._handlers.try_remove(kind)
        return removed

    def has(self, kind):
        return self._handlers.contains(kind)

    # --- отправка ---

    def relay(self, request, channels, *, except_channel=None):
        targets = [channel for channel in channels
                   if channel is not except_channel and channel.carries_objects and not channel.is_closed]
        if targets:
            self._manager.send_object_to(request, targets)
        return len(targets)

    def send_reply(self, request, source, *, result=None, error=None, forwarded=0):
        """Свой ответ инициатору: в канал, откуда пришёл запрос (путь ответа — обратный путь запроса по построению:
        дерево без циклов), запросу себе — в свой ящик; при `reply=False` у запроса — ничего."""
        if not request.reply:
            return
        reply = WorldReply(request.request_id, request.initiator, self._manager.world_identity, forwarded, result, error)
        if source is None:
            self.deliver_reply(reply, None)
        elif not source.is_closed:
            self._manager.send_object_to(reply, (source,))

    def deliver_reply(self, reply, source):
        """Ответ, пришедший с канала `source` (или свой себе, `None`): инициатор — я → в ящик (нет ящика — поздний
        ответ, INFO); иначе транзит по маршруту инициатора, кроме канала, откуда пришёл; маршрута нет — INFO
        `channels.reply_unroutable`."""
        manager = self._manager
        if reply.initiator == manager.world_identity:
            if not manager.offer_reply(reply, None if source is None else source.source):
                manager.notify_info('channels.late_reply',
                                    f'ответ мира {reply.world} на запрос {reply.request_id.hex()}: ящик уже снят по '
                                    f'дедлайну — поздний ответ штатен')
            return
        route = manager.route(reply.initiator)
        channel = manager.uplink if route is ROUTE_UP else route
        if route is ROUTE_SELF or channel is None or channel is source:
            manager.notify_info('channels.reply_unroutable',
                                f'ответ мира {reply.world} инициатору {reply.initiator}: маршрута нет — выброшен')
            return
        manager.send_object_to(reply, (channel,))

    # --- приём (поток читателя) ---

    def on_request(self, request, channel):
        """Запрос с канала `channel` (поток читателя) либо свой адресный себе (`channel=None`, из цикла)."""
        manager = self._manager
        if request.scope == SCOPE_TREE:
            targets = manager.world_channels(except_channel=channel) if channel is not None else ()
            self._execute(request, channel, relay_targets=targets)
            return
        if request.scope == SCOPE_ROOT:
            uplink = manager.uplink if manager.has_channel_up() else None
            if uplink is None:
                self._execute(request, channel, relay_targets=())
            elif channel is uplink:
                self.send_reply(request, channel, error=error_text(NoRouteError(
                    'запрос корню пришёл сверху: корень выше, маршрут нарушен')))
            else:
                self.relay(request, (uplink,))
            return
        route = manager.route(request.target)
        if route is ROUTE_SELF:
            self._execute(request, channel, relay_targets=())
            return
        next_channel = manager.uplink if route is ROUTE_UP else route
        if next_channel is None or next_channel is channel:
            self.send_reply(request, channel, error=error_text(NoRouteError(
                f'мир {request.target} этому миру неизвестен: ещё не доложился или уже отвалился')))
            return
        self.relay(request, (next_channel,))

    def _execute(self, request, channel, *, relay_targets):
        source = None if channel is None else channel.source
        found, entry = self._handlers.try_get(request.kind)
        if not found:
            forwarded = self.relay(request, relay_targets)
            self._manager.notify_warning('channels.unknown_request',
                                         f'вид запроса «{request.kind}» неизвестен этому миру: версии миров разошлись')
            self.send_reply(request, channel, forwarded=forwarded,
                            error=error_text(UnknownRequestError(f'вид запроса «{request.kind}» неизвестен')))
            return
        handler, threaded = entry
        if threaded:
            responder = Responder(self, request, channel)
            try:
                handler(request, source, responder)
            except Exception as error:                   # ответ инициатору: ошибка мира — данные, не падение потока
                self._manager.notify_warning('channels.request_handler_failed',
                                             f'поточный обработчик запроса «{request.kind}» упал: {error_text(error)}')
                if responder._replied.compare_exchange(0, 1) == 0:
                    self.send_reply(request, channel, error=error_text(error))
            return
        forwarded = self.relay(request, relay_targets)
        schedule_or_defer_detached_kernel_task(self._kernel, TaskHandle(f'channels.request:{request.kind}'),
                                      self._run_async, (handler, request, channel, forwarded), reason='приёме запроса')

    async def _run_async(self, handler, request, channel, forwarded):
        kernel = self._kernel
        source = None if channel is None else channel.source
        handle = spawn_kernel_task(handler, request, source, name=f'channels.request_body:{request.kind}',
                                   loop=kernel.event_loop, context=detached_context())
        try:
            result = await handle.result_async(
                deadline_sanity(request.deadline, system_acts.monotonic, alive=kernel.is_alive)
                if request.deadline > 0 else kernel.is_alive, self._quantum)
        except WaitExhaustedError:
            handle.cancel()
            error = RequestDeadlineError(f'обработчик запроса «{request.kind}» не уложился в {request.deadline} с')
            self._manager.notify_warning('channels.request_handler_failed', error_text(error))
            self.send_reply(request, channel, forwarded=forwarded, error=error_text(error))
            return
        except Exception as error:                       # падение обработчика — ответ с ошибкой и оповещение
            self._manager.notify_warning('channels.request_handler_failed',
                                         f'обработчик запроса «{request.kind}» упал: {error_text(error)}')
            self.send_reply(request, channel, forwarded=forwarded, error=error_text(error))
            return
        self.send_reply(request, channel, forwarded=forwarded, result=result)

    def debug_snapshot(self):
        return {'handlers': sorted(self._handlers.keys_snapshot())}
