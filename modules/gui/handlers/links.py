# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Импульсы и ожидания для фронтенда (арх gui, «Связи»; ТЗ gui §12; `protocol.md` §6 `pulse`, `wait`, `waits`).

Модуль один раз на процесс смотрит рождение и смерть инструментальных активностей (асинхронные подписки ядра) и
спрашивает у модуля-владельца тула, связь ли это (`get_tool_link_semantics`, конвенция 060, по обязательной
процедуре; ответ, в том числе «нет функции», кешируется по имени тула — горячей загрузки модулей нет):
- **сообщение** — импульс `pulse {from, to, tool}` по факту доставки, когда тул кончился: адресат (из аргументов, а
  если тул находит его сам — ближайший предок вызвавшего внутри его комнаты), в чьей ленте появилось новое сообщение
  от вызвавшего. Отказанный вызов (адресат вне комнаты, нет прав) письма не оставил — импульса нет (решение владельца
  04.11: раньше импульс с адресатом в аргументах шёл сразу при рождении — и к тем, кому письмо так и не дошло);
- **ожидание** — `wait {tool, from, target, on: true}` при рождении, `on: false` при смерти; при подключении окна —
  личное `waits` со всеми текущими ожиданиями зоны.

Раздача — всем живым исполнениям `launch_gui`, каждое — только про свою зону (комната GUI-активности и вложенные).

Права изменились — событие модуля ролей `grants_changed` (конвенция 060, по обязательной процедуре): уведомление
`grants_changed {activity}` серверам, в чьей зоне эта активность; фронтенд переспрашивает адресатов.

Память — текущие ожидания и письма в пути, `{инструментальная → запись}`: восстановима наблюдением, в снимок не
едет; на «все модули загружены» и после вливания снимка — обход живых исполнений тулов.

Порядок обработчиков. Оба — задачи одного цикла и между проверкой и записью не уступают управление; но тул может
кончиться раньше, чем отработал обработчик рождения. Поэтому обработчик рождения сам проверяет, жива ли активность:
нет — закрывает запись сразу (письмо — по факту доставки, ожидание — не показывается); обработчик смерти, не найдя
записи, ничего не делает.

«Новое» сообщение от вызвавшего у предка — то, чей id ещё не попадал в импульс: память показанных id ограничена."""
import collections
import dataclasses

from kernel.activities.errors import ActivityNotFoundError
from kernel.entities.identifiers import AgentActivityId, Identifier, IdentifierError, RoomId, ToolActivityId
from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
from kernel.tools import ToolNotFoundError
from sync.collections_concurrent import ConcurrentDict

from modules.gui import state

SEMANTICS_FUNCTION = 'get_tool_link_semantics'
ROLES = 'roles'
SUBSCRIBE_GRANTS = 'subscribe_grants_changed_event_async'
UNSUBSCRIBE_GRANTS = 'unsubscribe_grants_changed_event_async'
MESSAGE = 'message'
WAIT = 'wait'
AGENT = 'agent'
TOOL = 'tool'
ACTIVITY_KINDS = (AgentActivityId, ToolActivityId, RoomId)
#: Сколько последних показанных писем помнить (защита от повторного импульса по старому письму).
SEEN_MAX = 4096


@dataclasses.dataclass(frozen=True)
class Wait:
    tool: str
    source: Identifier
    target: Identifier
    room: Identifier | None
    target_room: Identifier | None

    def value(self, on=None):
        out = {'tool': self.tool, 'from': self.source.value, 'target': self.target.value}
        if on is not None:
            out['on'] = on
        return out


@dataclasses.dataclass(frozen=True)
class Letter:
    """Письмо: кто пишет и кому оно может достаться — адресат из аргументов или предки внутри комнаты, ближайший
    первым."""
    tool: str
    source: Identifier
    room: Identifier | None
    ancestors: tuple


class LinkWatch:
    def __init__(self, ctx):
        self._ctx = ctx
        #: Имя тула → смысл (`{kind, target_argument}`) или `None` — тул не связь.
        self._semantics = ConcurrentDict(name='gui-link-semantics')
        #: Инструментальная → `Wait` / `Letter`.
        self._waits = ConcurrentDict(name='gui-waits')
        self._letters = ConcurrentDict(name='gui-letters')
        self._seen = collections.deque(maxlen=SEEN_MAX)
        self._seen_set = set()

    # --- смысл тула ---

    def semantics(self, tool_name, owner):
        found, value = self._semantics.try_get(tool_name)
        if found:
            return value
        value = self._ask(tool_name, owner)
        self._semantics.set(tool_name, value)
        return value

    def _ask(self, tool_name, owner):
        """Обязательная процедура: модуль-владелец загружен, функция есть, класс синхронный → ответ; иначе `None`."""
        ctx = self._ctx
        if not owner or not ctx.kernel_module_exists_atomic(owner):
            return None
        function_class = next((info.function_class for info in ctx.kernel_get_module_public_functions_atomic(owner)
                               if info.name == SEMANTICS_FUNCTION), None)
        if function_class == FUNCTION_ATOMIC:
            answer = ctx.kernel_call_module_function_atomic(owner, SEMANTICS_FUNCTION, tool_name)
        elif function_class == FUNCTION_NON_ATOMIC:
            answer = ctx.kernel_call_module_function_non_atomic(owner, SEMANTICS_FUNCTION, tool_name)
        else:
            return None                                   # нет функции (или класс не по конвенции) — не связь
        if not isinstance(answer, dict) or answer.get('kind') not in (MESSAGE, WAIT):
            return None
        return {'kind': answer['kind'], 'target_argument': answer.get('target_argument')}

    # --- разбор рождения ---

    @staticmethod
    def _target(arguments, name):
        if not name:
            return None
        for key, value in arguments:
            if key == name:
                try:
                    return Identifier.parse(str(value).strip(), expected=ACTIVITY_KINDS)
                except IdentifierError:
                    return None                           # адресат не id — тул откажет сам; линии нет
        return None

    def _ancestors(self, source, room):
        """Предки вызвавшего внутри его комнаты, ближайший первым."""
        try:
            lineage = self._ctx.kernel_get_activity_info_atomic(source).lineage
        except ActivityNotFoundError:
            return ()
        return tuple(card.activity_id for card in reversed(lineage) if card.activity_id != room)

    def tool_born(self, activity_id, source, room, tool_name, owner, arguments):
        """Рождение инструментальной активности (обработчик подписки или обход живых)."""
        meaning = self.semantics(tool_name, owner)
        if meaning is None or source is None:
            return
        target = self._target(arguments, meaning['target_argument'])
        alive = self._ctx.kernel_activity_exists_atomic(activity_id)
        if meaning['kind'] == WAIT:
            if target is not None and alive:
                wait = Wait(tool_name, source, target, room, self.room_of(target))
                self._waits.set(activity_id, wait)
                self.spread('wait', wait.value(on=True), (wait.room, wait.target_room))
            return
        if target is not None or meaning['target_argument'] is None:
            letter = Letter(tool_name, source, room, (target,) if target is not None else self._ancestors(source, room))
            if alive:
                self._letters.set(activity_id, letter)
            else:
                self._deliver(letter)

    def tool_gone(self, activity_id):
        """Смерть активности: ожидание кончилось; письмо — импульс по факту доставки."""
        found, wait = self._waits.try_remove(activity_id)
        if found:
            self.spread('wait', wait.value(on=False), (wait.room, wait.target_room))
        found, letter = self._letters.try_remove(activity_id)
        if found:
            self._deliver(letter)

    def prune(self):
        """Закрыть записи активностей, которых больше нет (снос комнаты целиком)."""
        for activity_id in self._waits.keys_snapshot() + self._letters.keys_snapshot():
            if not self._ctx.kernel_activity_exists_atomic(activity_id):
                self.tool_gone(activity_id)

    # --- факт доставки ---

    def _deliver(self, letter):
        for ancestor in letter.ancestors:
            try:
                messages = self._ctx.kernel_get_feed_snapshot_non_atomic(ancestor).messages
            except ActivityNotFoundError:
                continue
            for message in reversed(messages):
                if message.author == letter.source and message.id not in self._seen_set:
                    self._remember(message.id)
                    self.spread('pulse', {'from': letter.source.value, 'to': ancestor.value, 'tool': letter.tool},
                                 (letter.room, self.room_of(ancestor)))
                    return

    def _remember(self, message_id):
        if len(self._seen) == self._seen.maxlen:
            self._seen_set.discard(self._seen[0])
        self._seen.append(message_id)
        self._seen_set.add(message_id)

    # --- раздача ---

    def room_of(self, activity_id):
        try:
            return self._ctx.kernel_get_activity_info_atomic(activity_id).room_id
        except ActivityNotFoundError:
            return None

    def spread(self, kind, value, rooms):
        """Уведомление всем живым серверам, в чьей зоне хоть одна из комнат."""
        for server in state.SERVERS.values_snapshot():
            if any(server.in_zone(room) for room in rooms):
                server.broadcaster.queue_notice(kind, value)

    def waits_of(self, server):
        """Текущие ожидания зоны сервера — для личного `waits` при подключении окна."""
        return [wait.value() for _, wait in self._waits.snapshot()
                if server.in_zone(wait.room) or server.in_zone(wait.target_room)]

    # --- обход живых ---

    def rebuild(self):
        """Память заново по живым исполнениям тулов (старт, вливание снимка); импульсов при обходе нет."""
        ctx = self._ctx
        self._waits = ConcurrentDict(name='gui-waits')
        self._letters = ConcurrentDict(name='gui-letters')
        for running in ctx.kernel_get_running_tools_atomic():
            try:
                info = ctx.kernel_get_activity_info_atomic(running.activity_id)
            except ActivityNotFoundError:
                continue
            meaning = self.semantics(running.tool_name, running.owner)
            if meaning is None or info.emitter_id is None:
                continue
            target = self._target(info.arguments, meaning['target_argument'])
            if meaning['kind'] == WAIT and target is not None:
                self._waits.set(running.activity_id, Wait(running.tool_name, info.emitter_id, target, info.room_id,
                                                          self.room_of(target)))
            elif meaning['kind'] == MESSAGE and meaning['target_argument'] is None:
                self._letters.set(running.activity_id, Letter(running.tool_name, info.emitter_id, info.room_id,
                                                              self._ancestors(info.emitter_id, info.room_id)))


def watch():
    if state.LINKS is None:
        state.LINKS = LinkWatch(state.CTX)
    return state.LINKS


def _zones(apply):
    """Кеш жителей зоны (`server/zone.py`) у каждого живого сервера."""
    for server in state.SERVERS.values_snapshot():
        apply(server.zone)


async def on_tool_activity_created(payload):
    _zones(lambda zone: zone.born(payload.activity_id, payload.room_id, TOOL))
    params = payload.params
    try:
        owner = state.CTX.kernel_get_tool_info_atomic(params.tool_name).owner
    except ToolNotFoundError:
        return                                            # тул уже снят — связи нет
    watch().tool_born(payload.activity_id, payload.emitter_id, payload.room_id, params.tool_name, owner,
                      params.arguments)


async def on_activity_deleted(payload):
    _zones(lambda zone: zone.gone(payload.activity_id))
    if state.LINKS is not None:
        state.LINKS.tool_gone(payload.activity_id)
    if payload.kind == AGENT:
        _agents_changed(payload.room_id)


async def on_agent_created(payload):
    _zones(lambda zone: zone.born(payload.activity_id, payload.room_id, AGENT))
    _agents_changed(payload.room_id)


async def on_room_created(payload):
    """Родилась комната (своя, из снимка, по заказу): её жильцов кеш зоны соберёт заново."""
    _zones(lambda zone: zone.invalidate())


def _agents_changed(room_id):
    """Агент родился или умер — серверам этой зоны пересчитать «создать без задачи»."""
    for server in state.SERVERS.values_snapshot():
        if server.in_zone(room_id):
            server.reach.agents_changed()


async def on_room_deleted(payload):
    """Комната снесена целиком: записи активностей, которых больше нет, закрываются; кеш зоны — заново."""
    _zones(lambda zone: zone.invalidate())
    if state.LINKS is not None:
        state.LINKS.prune()


async def on_rebuild(payload):
    """«Снимок влит» — память заново по живым."""
    _zones(lambda zone: zone.invalidate())
    watch().rebuild()


async def on_all_modules_loaded(payload):
    """«Все модули загружены»: память по живым и подписка на «права изменились» у модуля ролей."""
    watch().rebuild()
    function_class = _function_class(state.CTX, ROLES, SUBSCRIBE_GRANTS)
    if function_class is None:
        return                                            # модуля ролей или события нет — переспрос только при подключении
    state.GRANTS_SUBSCRIPTION = await _call(state.CTX, ROLES, SUBSCRIBE_GRANTS, function_class, on_grants_changed)


async def on_grants_changed(activity_id):
    """Права активности изменились — фронтендам её зоны: переспросить адресатов."""
    links = watch()
    links.spread('grants_changed', {'activity': activity_id.value}, (links.room_of(activity_id),))
    for server in state.SERVERS.values_snapshot():
        if server.activity_id == activity_id:
            server.reach.rights_changed()                 # права самого интерфейса — его кнопки


def unsubscribe_grants(ctx):
    """Из `unload` (синхронно): отписаться у модуля ролей, если функция отписки синхронная."""
    key, state.GRANTS_SUBSCRIPTION = state.GRANTS_SUBSCRIPTION, None
    if key is None:
        return
    function_class = _function_class(ctx, ROLES, UNSUBSCRIBE_GRANTS)
    if function_class == FUNCTION_ATOMIC:
        ctx.kernel_call_module_function_atomic(ROLES, UNSUBSCRIBE_GRANTS, key)
    elif function_class == FUNCTION_NON_ATOMIC:
        ctx.kernel_call_module_function_non_atomic(ROLES, UNSUBSCRIBE_GRANTS, key)
    # Класс пары у модуля ролей — атомарно-быстрая (письмо головной 26.10; правка канона ролей §8а — у архитектора).
    # Функция отписки асинхронного класса из синхронного `unload` не зовётся — такой пары быть не должно.


def _function_class(ctx, module, name):
    if not ctx.kernel_module_exists_atomic(module):
        return None
    return next((info.function_class for info in ctx.kernel_get_module_public_functions_atomic(module)
                 if info.name == name), None)


async def _call(ctx, module, name, function_class, *args):
    if function_class == FUNCTION_ATOMIC:
        return ctx.kernel_call_module_function_atomic(module, name, *args)
    if function_class == FUNCTION_NON_ATOMIC:
        return ctx.kernel_call_module_function_non_atomic(module, name, *args)
    if function_class == FUNCTION_ASYNC:
        return await ctx.kernel_call_module_function_async(module, name, *args)
    return None
