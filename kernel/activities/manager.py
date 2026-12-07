# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`KernelActivityManager` — реестр активностей и операции лент (арх 040 §3; арх 020 §1; арх 030 §1, §3, §5;
навык `data-units` §7). Стартует после менеджера блоков: ленты держат сообщения с чанками, чанки — блоки.

Реестр — `ReadWriteDict` id → `Activity`, единственная точка правды «какие активности существуют»; комнаты
живут там же. Индекс прямых детей — второй `ReadWriteDict` (эмиттер → кортеж детей) для
`kernel_get_child_activities_atomic`. Мутации — атомарные операции под `KernelLock` с парой производных
событий «перед» (вето → диагностируемая ошибка вызвавшему) / «после»; чтения мимо замка опираются на
RW-структуры лент.

Комнаты (приложение к ТЗ 1.10 §4а, третий круг): комнату порождает комнатный тул — `kernel_create_tool_activity_atomic`
по признаку регистрации уходит на отдельную ветку и одной атомарной операцией создаёт комнату,
корневую и один объект `Feed`: корень-тул — из нагрузки следующего вызова, корень-агент — пустая корневая, которую
тут же, под замком, настраивает синхронная функция комнатного тула от имени его модуля. Программные двери с готовыми
параметрами — `kernel_create_tool_room_atomic` / `kernel_create_agent_room_atomic`; удалённые режимы — транспорт
заход 1.14. Первого сообщения у комнаты нет; имя и владелец тула у комнаты — породившего комнатного тула (у комнаты
от двери — `None`: её породил не тул), аргументы вызова — поле комнаты. Признак корневой,
защита корневой от обычного удаления, итеративный снос поддерева. Стык с менеджером тулов (заход 1.10; приложение к ТЗ 1.10) — швы: при создании
инструментальной активности — проверка «тул зарегистрирован и включён», формальная проверка аргументов, заглушка
секретов, регистрация исполнения и постановка задачи-обвязки; при удалении — отмена обвязки; у комнаты — тело-ждун.
Аргументы запуска — поле записи (источник для рестарта из снимка), первое сообщение — проекция в строгом YAML.

Мета сообщения в ленте привязана к ленте (`_MessageMetaHost`): её мутация идёт через
`kernel_change_message_meta_atomic` с событиями изменения сообщения (`meta_changed=True`, арх 011).
"""

import asyncio
import dataclasses
import inspect
import weakref

from kernel import system_acts
from kernel.action_context import (FRAME_TOOL_BODY, KERNEL_IDENTITY, action_context_snapshot, current_identity,
                                   identity_of)
from kernel.activities.search import search_ascending, trajectory
from kernel.activities.errors import (ActivityNotFoundError, ActivityParamsError, ChunkNotFoundError, FeedRangeError,
                                      IsolationNotSupportedError, MessageNotFoundError, MetaModeError,
                                      RootActivityError)
from kernel.activities.model import (KEEP_META, MERGE_KEEP, MERGE_OVERWRITE, MERGE_SILENT, MERGE_STRICT, META_MODES,
                                     PUBLIC_REPLACE_REST_MERGE, REPLACE_ALL, ActivityDeletePayload, ActivityPayload,
                                     FEED_EDITED, FEED_INSERTED, FEED_REMOVED, FeedChange, MessageChangePayload,
                                     MetaChangePayload, ToolCreatePayload,
                                     MessagePayload, MessagesPayload, MetaMergeReport, CONTENT_COMPARISON,
                                     BinaryChunkLookup, ContentComparison, chunks_equal, first_message_parts)
from kernel.atomic import (GATE_ITERATIVE_SEARCH, assert_allowed_here, atomic_operation, check_deadline,
                           long_atomic_operation, tighten_deadline)
from kernel.entities import epoch as world_epoch
from kernel.entities.activity import (AGENT, ISOLATION_LOCAL, ISOLATIONS, PAYLOAD_ARGUMENT, ROOM, ROOM_CLASSES, SHELL_STATES, TOOL,
                                      Activity, AgentActivity, AgentActivityParams, RemoteRoomActivity, RoomActivity,
                                      ToolActivity, ToolLaunchParams, check_meta_pairs)
from kernel.entities.cas import CasOutcome, check_expected_generation
from kernel.entities.chunks import KEEP, BinaryChunk, Chunk, TextChunk, concatenate_text_chunks
from kernel.entities.feed import Feed, FeedSnapshot
from kernel.entities.identifiers import (AgentActivityId, ChunkId, Identifier, MessageId, RoomId,
                                         ToolActivityId, custom_tail, new_identifier_with_custom_tail)
from kernel.entities.message import ChunkStub, Message, MessageSnapshot, ServiceAuthor
from kernel.entities.meta import (AREA_GLOBAL, CARRIER_ACTIVITY, CARRIER_CHUNK, CARRIER_MESSAGE, DOOR_DETACHED, OP_REPLACE_OWN,
                                  OP_SET, OP_TRY_DELETE, Meta, MetaMutation, MetaScopeHeldError, meta_route,
                                  set_leak_reporter, set_meta_route)
from kernel.entities.predicates import (COND_EQUALS, COND_EXISTS, MessagePredicate, SearchOptions,
                                         check_predicate)
from kernel.entities.random import process_random_bytes
from kernel.events import declare_operation_events
from kernel.events.errors import EventVetoedError
from kernel.notifications import SEVERITY_WARNING
from kernel.registry import emit_registry_after, emit_registry_before
from kernel.activities.run import RunHold
from kernel.subsystem import KernelSubsystem
from kernel.tools.printing import split_payload
from kernel.tasks import schedule_or_defer_detached_kernel_task
from sync.tasks import TaskHandle
from sync import settings as sync_settings
from sync.async_floor import AsyncManualResetEvent
from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentDict
from sync.collections_rw import ReadWriteDict, ReadWriteSet

#: Производные события операций (арх 050 §2): имя выводится из операции, скоуп — из постфикса.
ADD = declare_operation_events('kernel_add_message_atomic')
ADD_UNIVERSE = declare_operation_events('kernel_add_universe_message_atomic')
ADD_IF_ABSENT = declare_operation_events('kernel_add_message_if_absent_atomic')
ADD_MULTI = declare_operation_events('kernel_add_multi_messages_atomic')
INSERT_AFTER = declare_operation_events('kernel_insert_message_after_atomic')
INSERT_AT = declare_operation_events('kernel_insert_message_at_atomic')
REPLACE_CONTENT = declare_operation_events('kernel_replace_message_content_atomic')
#: «Сравнить и заменить» содержимое сообщения (ТЗ `TZ_kernel_message_compare_exchange`): у каждой двери — своя пара.
COMPARE_EXCHANGE_CONTENT = declare_operation_events('kernel_compare_exchange_message_content_atomic')
COMPARE_EXCHANGE_CONTENT_META = declare_operation_events('kernel_compare_exchange_message_content_and_meta_atomic')
EXCHANGE_CONTENT = declare_operation_events('kernel_exchange_message_content_atomic')
EXCHANGE_CONTENT_META = declare_operation_events('kernel_exchange_message_content_and_meta_atomic')
REPLACE_OR_ADD = declare_operation_events('kernel_replace_or_add_message_atomic')
REPLACE_RANGE = declare_operation_events('kernel_replace_feed_range_atomic')
REPLACE_BY_META = declare_operation_events('kernel_replace_messages_by_meta_atomic')
REPLACE_BY_INDEXES = declare_operation_events('kernel_replace_messages_by_indexes_atomic')
REPLACE_MIRROR = declare_operation_events('kernel_replace_mirror_feed_atomic')
REMOVE = declare_operation_events('kernel_remove_message_atomic')
APPEND_CHUNK = declare_operation_events('kernel_append_chunk_atomic')
INSERT_CHUNK = declare_operation_events('kernel_insert_chunk_at_atomic')
REMOVE_CHUNK = declare_operation_events('kernel_remove_chunk_atomic')
ATTACH_CHUNK = declare_operation_events('kernel_attach_chunk_by_id_atomic')
CHANGE_META = declare_operation_events('kernel_change_message_meta_atomic')
#: Метасловари носителей вне лент (ТЗ 1.15и, пакет В): у каждого словаря — своё событие ядра.
CHANGE_ACTIVITY_META = declare_operation_events('kernel_change_activity_meta_atomic')
CHANGE_FREE_MESSAGE_META = declare_operation_events('kernel_change_free_message_meta_atomic')
CHANGE_CHUNK_META = declare_operation_events('kernel_change_chunk_meta_atomic')
CONCATENATE = declare_operation_events('kernel_concatenate_text_chunks_atomic')
CREATE_AGENT = declare_operation_events('kernel_create_agent_activity_atomic')
CREATE_TOOL = declare_operation_events('kernel_create_tool_activity_atomic')
CREATE_TOOL_ROOM = declare_operation_events('kernel_create_tool_room_atomic')
CREATE_AGENT_ROOM = declare_operation_events('kernel_create_agent_room_atomic')
CREATE_LAUNCHED_ROOM = declare_operation_events('kernel_create_launched_room_atomic')
DELETE = declare_operation_events('kernel_delete_activity_atomic')
DELETE_ROOM = declare_operation_events('kernel_delete_room_long_atomic')
#: «Сравнить поколение и изменить» (ТЗ `TZ_kernel_cas`): у каждой CAS-двери — своя пара (вердикт В5).
CAS_ADD = declare_operation_events('kernel_cas_add_message_atomic')
CAS_INSERT_AFTER = declare_operation_events('kernel_cas_insert_message_after_atomic')
CAS_INSERT_AT = declare_operation_events('kernel_cas_insert_message_at_atomic')
CAS_REMOVE = declare_operation_events('kernel_cas_remove_message_atomic')
CAS_REMOVE_UNCHANGED = declare_operation_events('kernel_cas_remove_unchanged_message_atomic')
CAS_REPLACE_RANGE = declare_operation_events('kernel_cas_replace_feed_range_atomic')
CAS_REPLACE_BY_META = declare_operation_events('kernel_cas_replace_messages_by_meta_atomic')
CAS_REPLACE_BY_INDEXES = declare_operation_events('kernel_cas_replace_messages_by_indexes_atomic')
CAS_REPLACE_CONTENT = declare_operation_events('kernel_cas_replace_message_content_atomic')
CAS_APPEND_CHUNK = declare_operation_events('kernel_cas_append_chunk_atomic')
CAS_INSERT_CHUNK = declare_operation_events('kernel_cas_insert_chunk_at_atomic')
CAS_REMOVE_CHUNK = declare_operation_events('kernel_cas_remove_chunk_atomic')
CAS_ATTACH_CHUNK = declare_operation_events('kernel_cas_attach_chunk_by_id_atomic')
CAS_CONCATENATE = declare_operation_events('kernel_cas_concatenate_text_chunks_atomic')
CAS_CHANGE_META = declare_operation_events('kernel_cas_change_message_meta_atomic')
#: Удаления и вставки в середину — по имени события (`feed_changes`): обычные и CAS-двери вместе.
_REMOVE_EVENTS = (REMOVE[1], CAS_REMOVE[1], CAS_REMOVE_UNCHANGED[1])
_INSERT_EVENTS = (INSERT_AFTER[1], INSERT_AT[1], CAS_INSERT_AFTER[1], CAS_INSERT_AT[1])

#: События «после» операций, кладущих сообщение в ленту, — один перечень на все проекции ленты (перекачка вниз у
#: процессных комнат, выход бутстрапа): выводится из объявлений, не из литералов, и дополняется вместе с ними
#: (ТЗ 1.15ж, пакет 1.5: CH-08, B-02, N-02). Замены и удаления — не добавления. Нагрузка одиночных — `MessagePayload`,
#: пачки — `MessagesPayload`; разбирать их одинаково — `added_messages` из `kernel.activities.model`.
MESSAGE_ADDED_EVENTS = (ADD[1], ADD_IF_ABSENT[1], ADD_MULTI[1], REPLACE_OR_ADD[1], CAS_ADD[1], ADD_UNIVERSE[1])
#: События «после» всех прочих операций, меняющих ленту или сообщение (ТЗ 1.15и, пакет А): правки, удаления, вставки в
#: середину (позиция у ленты и зеркала разная — вставка едет вторым уровнем с якорем), пачечные замены. Разбор нагрузок —
#: `feed_changes`. «Заменить или добавить» — в обоих перечнях: ветка добавления — добавление, ветка замены — правка (по
#: виду нагрузки). Замена зеркала целиком — не здесь: её применил собеседник, обратно она не едет.
MESSAGE_CHANGED_EVENTS = (INSERT_AFTER[1], INSERT_AT[1], REPLACE_CONTENT[1], REPLACE_OR_ADD[1], REPLACE_RANGE[1],
                          REPLACE_BY_META[1], REPLACE_BY_INDEXES[1], REMOVE[1], APPEND_CHUNK[1], INSERT_CHUNK[1],
                          REMOVE_CHUNK[1], ATTACH_CHUNK[1], CHANGE_META[1], CONCATENATE[1], CHANGE_CHUNK_META[1],
                          COMPARE_EXCHANGE_CONTENT[1], COMPARE_EXCHANGE_CONTENT_META[1], EXCHANGE_CONTENT[1],
                          EXCHANGE_CONTENT_META[1], CAS_INSERT_AFTER[1], CAS_INSERT_AT[1], CAS_REMOVE[1],
                          CAS_REMOVE_UNCHANGED[1], CAS_REPLACE_RANGE[1], CAS_REPLACE_BY_META[1],
                          CAS_REPLACE_BY_INDEXES[1], CAS_REPLACE_CONTENT[1], CAS_APPEND_CHUNK[1], CAS_INSERT_CHUNK[1],
                          CAS_REMOVE_CHUNK[1], CAS_ATTACH_CHUNK[1], CAS_CONCATENATE[1], CAS_CHANGE_META[1])
def _new_activity_id(kind, params):
    """Идентификатор рождающейся активности: с хвостом автора из параметров (`id_tail`) или обычный."""
    tail = getattr(params, 'id_tail', None)
    return new_identifier_with_custom_tail(kind, tail) if tail is not None else kind.generate()


def feed_changes(payload):
    """Пары `(activity_id, FeedChange)` события из `MESSAGE_CHANGED_EVENTS`, в порядке операции. Один разбор на всех
    подписчиков: правка сообщения (нагрузка изменения) — конечный вид; удаление и вставка (нагрузка сообщения) — по
    имени события; пачечная замена — удаления по id, затем вставки цепочкой якорей от сообщения перед куском."""
    if isinstance(payload, MessageChangePayload):
        if payload.message is None:
            return ()
        return ((payload.activity_id, FeedChange(FEED_EDITED, payload.message.id, payload.message)),)
    if isinstance(payload, MetaChangePayload):           # мета чанка — правка каждого сообщения, где он лежит
        return tuple((activity_id, FeedChange(FEED_EDITED, message.id, message))
                     for activity_id, message in payload.placements)
    if isinstance(payload, MessagePayload):
        if payload.event in _REMOVE_EVENTS:
            return ((payload.activity_id, FeedChange(FEED_REMOVED, payload.message_id)),)
        if payload.event == REPLACE_OR_ADD[1]:
            return ()                                  # ветка добавления — первым уровнем (`added_messages`)
        if payload.event in _INSERT_EVENTS:
            message = payload.message
            return ((payload.activity_id, FeedChange(FEED_INSERTED, message.id, message, payload.anchor_id)),)
        raise TypeError(f'событие {payload.event!r} — не изменение ленты: нагрузку сообщения разбирают удаление и '
                        f'вставки')
    if isinstance(payload, MessagesPayload):
        activity_id = payload.activity_id
        out = [(activity_id, FeedChange(FEED_REMOVED, removed)) for removed in payload.removed_ids]
        out.extend((item_activity, FeedChange(FEED_EDITED, message.id, message))
                   for item_activity, message in payload.edited_items)
        if payload.item_anchor_ids:                    # замена с сохранёнными: новые — между ними, якорь у каждой
            for (item_activity, message), anchor in zip(payload.items, payload.item_anchor_ids, strict=True):
                out.append((item_activity, FeedChange(FEED_INSERTED, message.id, message, anchor)))
            return tuple(out)
        anchor = payload.anchor_id
        for item_activity, message in payload.items:
            out.append((item_activity, FeedChange(FEED_INSERTED, message.id, message, anchor)))
            anchor = message.id
        return tuple(out)
    raise TypeError(f'нагрузка события изменения ленты — MessageChangePayload, MessagePayload или MessagesPayload, '
                    f'получено {type(payload).__name__}')


#: Событие «активность удалена» — для тех, кто ждёт смерти корневой (бутстрап).
ACTIVITY_DELETED_EVENT = DELETE[1]

#: Дедлайн сноса комнаты: 30 с — снос конечен по построению (дерево), а дольше под замком мир стоять не должен.
DELETE_ROOM_DEADLINE = 30.0
#: Потолок операций масштаба мира; рабочий срок — настройка `activities_world_scan_deadline` (подтягивается в теле).
WORLD_SCAN_DEADLINE = 60.0
#: Порция итеративного поиска по умолчанию — 256 сообщений: между порциями замки коллекций отпускаются.
ITERATIVE_BATCH = 256


_identity = current_identity


def _with_place(found, entry, chunk, place):
    if found and entry[0]() is chunk:
        return True, (entry[0], entry[1] | {place})
    return True, (weakref.ref(chunk), frozenset((place,)))


def _without_place(found, entry, chunk, place):
    if not found or entry[0]() is not chunk:
        return found, entry
    rest = entry[1] - {place}
    return bool(rest), ((entry[0], rest) if rest else None)



class _MessageBinding:
    """Привязка сообщения (и его меты) к ленте: методы-операции объекта и мутации меты уходят в операции менеджера."""

    __slots__ = ('manager', 'activity_id', 'message_id')

    def __init__(self, manager, activity_id, message_id):
        self.manager = manager
        self.activity_id = activity_id
        self.message_id = message_id


def _writable_triples(meta, owner):
    """Мета, которую `owner` вправе писать, тройками `(область, имя, значение)`: глобальное и своё."""
    return tuple((key.area, key.name, value) for key, value in meta.all_value_pairs_raw()
                 if key.area == AREA_GLOBAL or key.owner == owner)


def _tail_of(chunk):
    """Хвост видимого имени чанка или `None` (id ещё не родился или хвоста нет): рождать id ради вопроса нельзя."""
    return custom_tail(chunk.id) if chunk.identifier_generated else None


def _name_of(chunk):
    """Имя вложения для учёта ленты — `(хвост, расширение)` — или `None` (хвоста нет / id не родился)."""
    tail = _tail_of(chunk)
    return (tail, chunk.extension) if tail is not None else None


def _name_deltas(added, removed):
    """`{имя: ±держатели}` одной мутации: легли `added`, ушли `removed` (кортежи чанков до и после)."""
    deltas = {}
    for chunks, sign in ((added, 1), (removed, -1)):
        for chunk in chunks:
            name = _name_of(chunk)
            if name is not None:
                deltas[name] = deltas.get(name, 0) + sign
    return deltas


class _NameClaims:
    """Занятость имён в пределах одной операции над лентой (арх 005 «Коллизии хвостов»): имя занято, если его держат
    чанки ленты, кроме уходящих этой операцией (`leaving` — прежние чанки заменяемого сообщения), либо его уже заняли
    новые чанки этой же операции. Чанк, остающийся в сообщении, уходит и приходит обратно — своё имя сохраняет;
    имя, которое держал только уходящий, достаётся новому без ` (2)` (решение архитектора 21.10)."""

    __slots__ = ('_feed', '_delta')

    def __init__(self, feed, leaving=()):
        self._feed = feed
        self._delta = {}
        for name, count in _name_deltas((), leaving).items():
            self._delta[name] = count

    def taken(self, name):
        return self._feed.name_holders(name) + self._delta.get(name, 0) > 0

    def claim(self, name):
        self._delta[name] = self._delta.get(name, 0) + 1


def _triples_equal(left, right):
    return {(area, name): value for area, name, value in left} == {(area, name): value for area, name, value in right}


class KernelActivityManager(KernelSubsystem):
    """Подсистема активностей и лент; наружу — операции, живые объекты, живые выборки и снимки."""

    def __init__(self, kernel):
        super().__init__(kernel, 'activities')
        self._registry = ReadWriteDict('activities.registry')
        #: Где лежит каждый чанк лент (вердикт (а) к мете чанка, ТЗ 1.15и): `id(чанк) → (слабая ссылка, места)`, место —
        #: `(id активности, id сообщения)`. Ведут укладка, вынимание и правка сообщения — три точки, через которые проходит
        #: любое изменение ленты, — и снятие активности с реестра (её места уходят разом); правка меты чанка по нему —
        #: правка каждого сообщения, где чанк лежит. Ссылка на чанк слабая: индекс чанков не держит, а запись чужого
        #: объекта с тем же `id` отличается по ссылке.
        self._chunk_places = ConcurrentDict('activities.chunk_places')
        self._children = ReadWriteDict('activities.children')
        self._remote_rooms = None                     # оркестратор удалённых комнат — подсистема комнат (`attach_remote_rooms`)
        self._events = None
        self._blocks = None
        self._epoch = None
        self._created = Atomic(0)
        self._deleted = Atomic(0)
        self._mutations = Atomic(0)
        self._vetoes = Atomic(0)
        #: Ждуны смерти активности (вердикт по F-26; второе ревью, R-05 — побудка адресная): id → (цикл ждуна,
        #: событие). Запись заводит первый ждун, снимает смерть активности; ждун, ушедший раньше смерти, запись
        #: не трогает — её заберёт смерть, а до неё она стоит ровно столько же, сколько сама активность.
        self._death_waiters = ConcurrentDict('activities.death_waiters')
        #: Крючок журнала снимков (1.15б): ставит подсистема снимков при старте (`attach_snapshot_hooks`); до неё и
        #: после останова — `None`, менеджер ничего не пишет.
        self._snapshot_hooks = None
        # Жизнь Run (записка `design_bootstrap_and_run.md` §2.3–§2.4): главная корневая — первая созданная комната без
        # эмиттера; удержания «не завершай Run». Поля меняются только под замком ядра (атомарные операции), поэтому
        # решение «конец Run» и смена главной не расходятся.
        self._main_room = None
        self._had_main = False
        self._run_holds = ReadWriteDict('activities.run_holds')
        #: Живые комнаты без эмиттера верхнего уровня — для политики завершения «все корневые» (концепт 030).
        self._root_rooms = ReadWriteSet('activities.root_rooms')
        self._hold_numbers = Atomic(0)
        self._run_ending = Atomic(0)

    def attach_snapshot_hooks(self, hooks):
        """Подсистема снимков подключает (объект) или отключает (`None`) крючок журнала изменений."""
        self._snapshot_hooks = hooks

    def _announce_death(self, activity_id):
        """Снятие с реестра состоялось: будим ждунов этой активности (из любого потока — в поток их цикла)."""
        found, entry = self._death_waiters.try_remove(activity_id)
        if found:
            for loop, event in entry:                    # по событию на каждый цикл, где ждут (ТЗ 1.15ж, пакет 2.12)
                event.set_from_thread(loop)

    def _start(self):
        self._events = self._kernel.events
        self._blocks = self._kernel.blocks
        self._epoch = self._new_epoch()
        world_epoch.bind(self._epoch)
        set_leak_reporter(self._report_scope_leak)
        for kind, route in self._meta_routes():
            set_meta_route(kind, route)

    def _shutdown(self):
        for kind, route in self._meta_routes():
            if meta_route(kind) == route:              # снимается только свой маршрут
                set_meta_route(kind, None)
        set_leak_reporter(None)
        world_epoch.unbind()

    def _meta_routes(self):
        return ((CARRIER_ACTIVITY, self.kernel_change_activity_meta_atomic),
                (CARRIER_MESSAGE, self._route_message_meta), (CARRIER_CHUNK, self.kernel_change_chunk_meta_atomic))

    def _place_chunks(self, activity_id, message_id, added, removed):
        """Учесть места чанков сообщения: `added` легли в сообщение, `removed` его покинули (по тождеству объекта —
        равные по значению чанки разные)."""
        place = (activity_id, message_id)
        kept = {id(chunk) for chunk in added}
        for chunk in removed:
            if id(chunk) not in kept:
                self._chunk_places.update_or_remove(id(chunk), lambda found, entry, chunk=chunk: _without_place(
                    found, entry, chunk, place))
        gone = {id(chunk) for chunk in removed}
        for chunk in added:
            if id(chunk) not in gone:
                self._chunk_places.update_or_remove(id(chunk), lambda found, entry, chunk=chunk: _with_place(
                    found, entry, chunk, place))

    def _messages_holding(self, chunk):
        """`((id активности, сообщение), …)` — где сейчас лежит чанк (живые ленты, сообщение и правда держит его)."""
        found, entry = self._chunk_places.try_get(id(chunk))
        if not found or entry[0]() is not chunk:
            return ()
        out = []
        for activity_id, message_id in entry[1]:
            alive, activity = self._registry.try_get(activity_id)
            if not alive:
                continue
            present, message = activity._feed.try_get(message_id)
            if present and any(held is chunk for held in message.chunks_non_atomic()):
                out.append((activity_id, message))
        return tuple(out)

    def _route_message_meta(self, meta, mutation):
        """Дверь меты сообщения: в ленте — изменение сообщения ленты (его пара событий); вне ленты — своя пара."""
        binding = meta.binding
        if binding is not None:
            return self.kernel_change_message_meta_atomic(binding.activity_id, binding.message_id, mutation)
        return self.kernel_change_free_message_meta_atomic(meta, mutation)

    def _change_meta(self, pair, carrier, meta, mutation, placements=()):
        """Изменение словаря носителя: «перед» (вето) → мутация под замком словаря со сбором «было → стало» → замок
        словаря отпущен → «после» с изменениями; всё под замком ядра (операция атомарная)."""
        if not isinstance(mutation, MetaMutation):
            raise TypeError('мутация меты — MetaMutation')
        description = mutation.description
        self._emit_before(pair, lambda: MetaChangePayload(carrier=carrier, meta=meta, change=description,
                                                          placements=placements))
        changes = []
        result = meta.apply_to_store(mutation, changes)
        self._emit_after(pair, lambda: MetaChangePayload(carrier=carrier, meta=meta, change=description,
                                                         changes=tuple(changes), placements=placements))
        return result

    @atomic_operation('activities.change_activity_meta')
    def kernel_change_activity_meta_atomic(self, meta, mutation):
        """Дверь меты активности: пара событий изменения словаря, носитель — сама активность. Только ядру
        (`KERNEL_ONLY_DOORS`): модуль меняет мету её методами."""
        return self._change_meta(CHANGE_ACTIVITY_META, meta.container(), meta, mutation)

    @atomic_operation('activities.change_free_message_meta')
    def kernel_change_free_message_meta_atomic(self, meta, mutation):
        """Дверь меты сообщения вне ленты (ещё не положенного или уже вынутого): своя пара событий — правка меты
        сообщения ленты идёт через `kernel_change_message_meta_atomic`. Только ядру."""
        return self._change_meta(CHANGE_FREE_MESSAGE_META, meta.container(), meta, mutation)

    @atomic_operation('activities.change_chunk_meta')
    def kernel_change_chunk_meta_atomic(self, meta, mutation):
        """Дверь меты чанка — и вне ленты, и в ней (чанк один на несколько сообщений: носитель — сам чанк); места
        чанка в лентах — в нагрузке (`placements`): правка его меты — правка каждого такого сообщения. Только ядру."""
        chunk = meta.container()
        placements = self._messages_holding(chunk) if chunk is not None else ()
        return self._change_meta(CHANGE_CHUNK_META, chunk, meta, mutation, placements)

    def _report_scope_leak(self, text):
        self._notify(SEVERITY_WARNING, 'activities.meta_scope_leaked', text)

    @staticmethod
    def _new_epoch():
        return process_random_bytes(16).hex()

    # --- эпоха мира (потребитель — скоупы меты; двигает загрузка снимка, 1.15) ---

    @property
    def mutation_count(self):
        """Число мутаций лент и сообщений с рождения менеджера — тестам «мир не тронут» (1.15в) и отладочной панели."""
        return self._mutations.get()

    @property
    def world_epoch(self):
        return self._epoch

    @atomic_operation('activities.advance_world_epoch')
    def kernel_advance_world_epoch_atomic(self):
        """Новая эпоха мира (замещение мира загрузкой снимка); вернуть её. Дверь для менеджера снимков."""
        self._epoch = self._new_epoch()
        world_epoch.bind(self._epoch)
        return self._epoch

    # --- служебное ---

    def _activity(self, activity_id):
        if not isinstance(activity_id, (AgentActivityId, ToolActivityId, RoomId)):
            raise ActivityNotFoundError(f'идентификатор активности — AgentActivityId/ToolActivityId/RoomId, '
                                        f'получено {activity_id!r}')
        found, activity = self._registry.try_get(activity_id)
        if not found:
            raise ActivityNotFoundError(f'активности {activity_id.value} нет в реестре')
        return activity

    def _feed_of(self, activity_id):
        return self._activity(activity_id)._feed

    def _message(self, activity, message_id):
        if not isinstance(message_id, MessageId):
            raise MessageNotFoundError(f'идентификатор сообщения — MessageId, получено {message_id!r}')
        found, message = activity._feed.try_get(message_id)
        if not found:
            raise MessageNotFoundError(f'сообщения {message_id.value} нет в ленте {activity.id.value}')
        return message

    @staticmethod
    def _cas(target, expected, run):
        """«Сравнить поколение и изменить» (ТЗ `TZ_kernel_cas`): сверка поколения `target` (лента или сообщение — тот
        объект, который операция меняет) под замком до события «перед» и до любой правки. Совпало — `run()` (операция
        как обычная, со своей парой событий) → `CasOutcome(True, результат, новое поколение)`; не совпало — ничего не
        тронуто, событий нет → `CasOutcome(False, None, текущее)`."""
        check_expected_generation(expected)
        current = target.change_counter
        if current != expected:
            return CasOutcome(False, None, current)
        result = run()
        return CasOutcome(True, result, target.change_counter)

    def _emit_before(self, pair, factory):
        """Событие «перед»: вето → диагностируемая ошибка вызвавшему (контракт отказа, 050 п.4)."""
        try:
            return emit_registry_before(self._events, pair[0], factory)
        except EventVetoedError:
            self._vetoes.increment()
            raise

    def _emit_after(self, pair, factory):
        """Событие «после»: откатывать нечего — вето даёт одно предупреждение `activities.veto_ignored`."""
        return emit_registry_after(self._events, pair[1], factory, self._notify, 'activities.veto_ignored')

    @staticmethod
    def _default_author():
        for frame in reversed(action_context_snapshot()):
            if frame.activity is not None:
                return frame.activity
        return None

    @staticmethod
    def _check_message(message):
        if not isinstance(message, Message):
            raise TypeError(f'сообщение — Message, получено {type(message).__name__}')
        if message.meta.is_bound:
            raise ValueError(f'сообщение {message.id.value} уже лежит в ленте: в две ленты одно сообщение не кладут')
        return message

    @classmethod
    def _check_new_message(cls, message):
        """Проверка сообщения, которое кладёт в ленту живая дверь, открытая модулю: сверх `_check_message` — автора
        `universe` модуль не подставляет (арх 010 §7: только дверью `kernel_add_universe_message_atomic`). Ядро —
        перекачка лент процессных комнат — кладёт такие сообщения как есть; вливание снимка и зеркало оболочки идут
        своими дверями, закрытыми модулю, и этой проверки не проходят."""
        cls._check_message(message)
        if message.author is ServiceAuthor.UNIVERSE and current_identity() != KERNEL_IDENTITY:
            raise PermissionError(f'сообщение {message.id.value} с автором universe кладёт только дверь '
                                  f'kernel_add_universe_message_atomic (арх 010 §7): модуль автора universe не ставит')
        return message

    def _copy_chunk_with_tail(self, chunk, tail):
        identifier = new_identifier_with_custom_tail(ChunkId, tail)
        if isinstance(chunk, BinaryChunk):
            copy = BinaryChunk(chunk._block, self._blocks, type_hint=chunk.type_hint, extension=chunk.extension,
                               identifier=identifier)
        else:
            copy = TextChunk(chunk.text, type_hint=chunk.type_hint, extension=chunk.extension, identifier=identifier)
        copy.meta.initialize_raw(tuple((key.area, key.name, key.owner, value)
                                       for key, value in chunk.meta.all_value_pairs_raw()))
        return copy

    def _unique_chunk(self, feed, chunk, claims=None):
        """Вход чанка в ленту: id рождается здесь (ТЗ 1.15ж, пакет 6.8; вердикт 7.3(а)) — атомарная операция менеджера,
        атомарные акты разрешены; репортёр меты под замком ключа читает уже рождённый id (снимок не теряет мету
        чанка). Имя `(хвост, расширение)` занято (`claims` — занятость в пределах операции) → чанк-копия по ссылке на
        то же содержимое с припиской ` (2)`, ` (3)`… к хвосту (арх 005); номер — наименьший свободный."""
        tail = custom_tail(chunk.id)
        if tail is None:
            return chunk
        if claims is None:
            claims = _NameClaims(feed)
        extension = chunk.extension
        if not claims.taken((tail, extension)):
            claims.claim((tail, extension))
            return chunk
        number = 2
        while claims.taken((f'{tail} ({number})', extension)):
            number += 1
        final = f'{tail} ({number})'
        claims.claim((final, extension))
        return self._copy_chunk_with_tail(chunk, final)

    def _ensure_unique_tails(self, feed, message):
        claims = _NameClaims(feed)
        for index, chunk in enumerate(message.chunks_non_atomic()):
            unique = self._unique_chunk(feed, chunk, claims)   # без хвоста чанк возвращается как есть
            if unique is not chunk:
                message._replace_chunk_at(index, unique)

    def _place(self, activity, message, index, *, keep_time=False, author=None):
        """Уложить сообщение в ленту: хвосты, метка времени и автор, привязка меты, вставка. `keep_time` (только
        вливание снимка, 1.15в — вердикт В-4): время сообщения из записи сохраняется, укладка его не перештамповывает."""
        feed = activity._feed
        self._ensure_unique_tails(feed, message)
        message._stamp(author if author is not None else self._default_author(),
                       message.time if keep_time and message.time is not None
                       else system_acts.local_datetime())
        feed._insert(index, message)
        message._bind(_MessageBinding(self, activity.id, message.id))
        self._place_chunks(activity.id, message.id, message.chunks_non_atomic(), ())
        feed._count_names(_name_deltas(message.chunks_non_atomic(), ()))
        self._mutations.increment()
        hooks = self._snapshot_hooks
        if hooks is not None:
            hooks.note_message_placed(*self._feed_address(activity), message, index)

    def _take_out(self, activity, message_id):
        message = activity._feed._remove(message_id)
        if message is not None:
            self._place_chunks(activity.id, message_id, (), message.chunks_non_atomic())
            activity._feed._count_names(_name_deltas((), message.chunks_non_atomic()))
            message._unbind()
            message._mark_deleted()
            hooks = self._snapshot_hooks
            if hooks is not None:
                hooks.note_message_removed(*self._feed_address(activity), message_id)
        return message

    @staticmethod
    def _feed_address(activity):
        """Адрес ленты для журнала снимков: `(id владельца ленты, id комнаты)`. Лента локальной комнаты — лента
        корневой (концепт 030), в кадре она едет один раз, у корневой, — и записи об изменениях адресуют корневую, с
        какой бы стороны к общей ленте ни обратились (событие ядра при этом несёт id, к которому обратились). Лента
        оболочки процессной комнаты — её зеркало: корневая живёт в ребёнке и в кадре родителя её нет по построению,
        записи адресуют саму оболочку (ТЗ 1.15ж, пакет 1.6: snap-01)."""
        if isinstance(activity, RemoteRoomActivity):
            return activity.id, activity.room_id
        if isinstance(activity, RoomActivity):
            return activity.root_id, activity.id
        return activity.id, activity.room_id

    # --- создание чанков (бинарный чанк рождается только здесь: блок — internal) ---

    @atomic_operation('activities.copy_chunk')
    def kernel_copy_chunk_atomic(self, chunk, *, content=KEEP, type_hint=KEEP, extension=KEEP, identifier=None):
        """Копия чанка (ТЗ `TZ_kernel_copy_chunk`; было — `TZ_kernel_message_compare_exchange`): не заданное — как у
        исходного. Содержимое: текстовый + `str` — текстовый, бинарный + `bytes` — бинарный на новом блоке; не задано —
        то же (у бинарного — ТОТ ЖЕ блок: байты не читаются и не копируются; флаг «ошибочный», температура и кеши блока —
        общие, байты-то те же). Вид не меняется. Подсказка типа и расширение — новые или прежние; мета — как есть, с
        владельцами (это перенос, не подделка: значения и владельцы не меняются). Видимое имя — то же (решение
        архитектора 21.10: модель не должна путаться): новый id с прежним хвостом имени (у исходного без своего хвоста —
        с его прежним id целиком); id исходного ещё не родился — имени никто не видел, родится свой. Новое расширение
        меняет видимое имя — это решение вызывающего. Явный `identifier` — по воле вызывающего."""
        if identifier is None and chunk.identifier_generated:
            tail = custom_tail(chunk.id)
            identifier = new_identifier_with_custom_tail(ChunkId, tail if tail is not None else chunk.id.value)
        hint = chunk.type_hint if type_hint is KEEP else type_hint
        suffix = chunk.extension if extension is KEEP else extension
        if isinstance(chunk, TextChunk):
            text = chunk.text if content is KEEP else content
            if not isinstance(text, str):
                raise TypeError(f'содержимое текстового чанка — str, получено {type(content).__name__}')
            copy = TextChunk(text, type_hint=hint, extension=suffix, identifier=identifier)
        elif isinstance(chunk, BinaryChunk):
            if content is KEEP:
                block = chunk._block
            elif isinstance(content, (bytes, bytearray, memoryview)):
                block = self._blocks.kernel_create_block_from_bytes_atomic(bytes(content))
            else:
                raise TypeError(f'содержимое бинарного чанка — bytes, получено {type(content).__name__}')
            copy = BinaryChunk(block, self._blocks, type_hint=hint, extension=suffix, identifier=identifier)
        else:
            raise TypeError(f'чанк — TextChunk/BinaryChunk, получено {type(chunk).__name__}')
        pairs = chunk.meta.all_value_pairs_raw()          # скоупы — у словаря, где их открыли: копия их не несёт
        if pairs:
            copy.meta.initialize_raw(tuple((key.area, key.name, key.owner, value) for key, value in pairs))
        return copy

    @atomic_operation('activities.create_binary_chunk')
    def kernel_create_binary_chunk_from_bytes_atomic(self, data, *, type_hint=None, extension='bin', want_cold=False,
                                                     identifier=None):
        block = self._blocks.kernel_create_block_from_bytes_atomic(data, want_cold=want_cold)
        return BinaryChunk(block, self._blocks, type_hint=type_hint, extension=extension, identifier=identifier)

    async def kernel_create_binary_chunk_from_file_async(self, path, *, type_hint=None, extension='bin', want_cold=False,
                                                         identifier=None, fingerprint=None):
        """Бинарный чанк из файла (больше порога — ссылка, меньше — копия). `fingerprint=(размер, mtime_ns)` —
        ожидаемый отпечаток (запись тела по ссылке от другой системы): файл другой — `BlockSourceError` до чтения
        (ТЗ 1.15ж, пакет 4.4: SER-03), как у `kernel_create_binary_chunk_from_held_file_async`."""
        block = await self._blocks.kernel_create_block_from_file_async(path, want_cold=want_cold, fingerprint=fingerprint)
        return BinaryChunk(block, self._blocks, type_hint=type_hint, extension=extension, identifier=identifier)

    async def create_binary_chunk_from_file_version_async(self, path, size, *, type_hint, extension, identifier,
                                                          recorded_path, recorded_stamp, hashes, hash_chunk_size, head):
        """Чанк со ссылкой на заданную версию файла, без копирования всего тела."""
        block = await self._blocks.open_file_version_async(path, size, recorded_path=recorded_path,
                                                          recorded_stamp=recorded_stamp, hashes=hashes,
                                                          hash_chunk_size=hash_chunk_size, head=head)
        return BinaryChunk(block, self._blocks, type_hint=type_hint, extension=extension, identifier=identifier)

    async def kernel_create_binary_chunk_from_held_file_async(self, path, fingerprint, *, type_hint=None, extension='bin',
                                                              identifier=None):
        """Бинарный чанк из собственного файла ДРУГОГО ядра под его удержанием (тело по ссылке между процессами одной
        машины, 1.15е §2.9): всегда копия в свой своп, холодная (больше порога — вечно холодная, не ссылка: своп
        чужого ядра источником не берётся, концепт 010); `fingerprint=(размер, mtime_ns)` из записи отправителя —
        файл другой → `BlockSourceError`. Только ядру (`KERNEL_ONLY_DOORS`): получатель канала миров."""
        block = await self._blocks.kernel_create_block_from_file_async(path, want_cold=True, link=False,
                                                                       fingerprint=fingerprint)
        return BinaryChunk(block, self._blocks, type_hint=type_hint, extension=extension, identifier=identifier)

    async def kernel_create_binary_chunk_from_remote_async(self, size, head, fetch, *, name, type_hint=None,
                                                           extension='bin', identifier=None):
        """Бинарный чанк с телом у другого мира (ТЗ 1.15е §2.8): блок с удалённой подложкой — тело читается окнами
        через `fetch(offset, size)`, которое даёт вызывающий (материализация снимка). Только ядру (`KERNEL_ONLY_DOORS`):
        модуль источника окон не держит."""
        block = await self._blocks.kernel_create_block_from_remote_async(size, head, fetch, name=name)
        return BinaryChunk(block, self._blocks, type_hint=type_hint, extension=extension, identifier=identifier)

    @atomic_operation('activities.mark_chunk_corrupted')
    def kernel_mark_chunk_corrupted_atomic(self, chunk, reason):
        """Пометить тело бинарного чанка ошибочным (снять нельзя — функции нет): блок — internal, наружу только
        чанк; потребитель — материализация снимка с политикой `snapshot_missing_body = corrupted` (1.15в). Только
        ядру (`KERNEL_ONLY_DOORS`)."""
        if not isinstance(chunk, BinaryChunk):
            raise TypeError(f'ошибочным помечается бинарный чанк ядра, получено {type(chunk).__name__}')
        return self._blocks.kernel_mark_block_corrupted_atomic(chunk._block, reason)

    # --- активности: чтение ---

    @atomic_operation('activities.exists')
    def kernel_activity_exists_atomic(self, activity_id):
        if not isinstance(activity_id, (AgentActivityId, ToolActivityId, RoomId)):
            return False
        return self._registry.contains(activity_id)

    @atomic_operation('activities.exist_by_text')
    def kernel_activities_exist_by_text_atomic(self, texts):
        """Есть ли активности с такими текстами идентификаторов — операция «делай X» мирового лока по всем мирам
        (040 §5б): тексты, потому что идентификаторы ездят между мирами строками. Зовётся под `KernelLock` (замок
        реентерабелен: декоратор только подтверждает класс; ТЗ 1.15ж, пакет 4.15 — имя без постфикса было обещанием,
        которого никто не проверял)."""
        known = {identifier.value for identifier, _ in self._registry.snapshot()}
        return {text: text in known for text in texts}

    @atomic_operation('activities.find_activity')
    def kernel_find_activity_atomic(self, activity_id):
        """Живая активность по id или `None` — одна проверка вместо «спросить, потом взять» (стиль «не нашёл»:
        `find` → объект или `None`, `get` → объект или ошибка; вердикт по S-14 второго ревью)."""
        if not isinstance(activity_id, (AgentActivityId, ToolActivityId, RoomId)):
            return None
        found, activity = self._registry.try_get(activity_id)
        return activity if found else None

    @atomic_operation('activities.get_activity')
    def kernel_get_activity_atomic(self, activity_id):
        """Живая активность (`AgentActivity` / `ToolActivity` / комната): поля закрыты, операции — методами."""
        return self._activity(activity_id)

    @atomic_operation('activities.get_info')
    def kernel_get_activity_info_atomic(self, activity_id):
        return self._activity(activity_id)._info()

    @atomic_operation('activities.get_emitter')
    def kernel_get_emitter_atomic(self, activity_id):
        return self._activity(activity_id).emitter_id

    @atomic_operation('activities.get_meta')
    def kernel_get_activity_meta_atomic(self, activity_id):
        """Живая мета активности (свойства агента задаются сообщениями в ленте; мета — редкость, но она есть)."""
        return self._activity(activity_id).meta

    @atomic_operation('activities.get_children')
    def kernel_get_child_activities_atomic(self, activity_id):
        """Кортеж id ПРЯМЫХ детей; глубокий обход — забота вызывающего, порциями (040 §3.1)."""
        self._activity(activity_id)
        found, children = self._children.try_get(activity_id)
        return children if found else ()

    @atomic_operation('activities.get_descendants')
    def kernel_get_descendants_atomic(self, activity_id):
        """Кортеж id живых потомков по родословной в пределах комнаты (заход К-5 ТЗ 2.6; вердикт В4): у агента или тула —
        жильцы его комнаты, в чьей родословной есть он (внуки через умерший тул-посредник — тоже: карточки родословной
        переживают предка, индекс детей — нет); у комнаты — все её живые жильцы. Вложенная комната — лист: внутрь
        дверь не заходит (горизонт — комната). Порядок — порядок реестра; дерево строит вызывающий по `lineage`."""
        activity = self._activity(activity_id)
        if isinstance(activity, RoomActivity):
            horizon, ancestor = activity.id, None
        else:
            horizon, ancestor = activity.room_id, activity.id
        out = []
        for candidate in self._registry.values_snapshot():
            if candidate.room_id != horizon or candidate.id == ancestor:
                continue
            if ancestor is None or any(card.activity_id == ancestor for card in candidate.lineage):
                out.append(candidate.id)
        return tuple(out)

    @atomic_operation('activities.get_activities_of_tool')
    def kernel_get_activities_of_tool_atomic(self, tool_name):
        """Кортеж id живых инструментальных активностей с этим именем тула (у комнатного тула — порождённые им
        комнаты: они носят его имя). Занятость тула при удалении (арх 044 §5) менеджер тулов спрашивает здесь."""
        return tuple(activity.id for activity in self._registry.values_snapshot()
                     if isinstance(activity, ToolActivity) and activity.tool_name == tool_name)

    @atomic_operation('activities.find_live_emitter')
    def kernel_find_live_emitter_atomic(self, activity_id):
        """Ближайший живой предок по родословной; корневая жива, пока жива комната — для неё это сама комната."""
        activity = self._activity(activity_id)
        for card in reversed(activity.lineage):
            if self._registry.contains(card.activity_id):
                return card.activity_id
        if activity.is_root:
            return activity.room_id
        return activity.room_id if activity.room_id is not None and self._registry.contains(activity.room_id) else None

    @atomic_operation('activities.find_top_room')
    def kernel_find_top_room_atomic(self, activity_id):
        """`(room_id, root_id)` самой верхней комнаты — подъём с пробоем границ комнат (только топология);
        активность вне комнат — `None`."""
        activity = self._activity(activity_id)
        room_id = activity.id if isinstance(activity, RoomActivity) else activity.room_id
        if room_id is None:
            return None
        while True:
            room = self._activity(room_id)
            parent = room.room_id
            if parent is None:
                return room.id, room.root_id
            room_id = parent

    @atomic_operation('activities.get_feed_generation')
    def kernel_get_feed_generation_atomic(self, activity_id):
        """Поколение ленты активности (комната и её корневая — одна лента): растёт от вставки и удаления сообщений и от
        любой правки любого сообщения ленты (лента — их контейнер). Ожидание для CAS-дверей ленты."""
        return self._activity(activity_id)._feed.change_counter

    @atomic_operation('activities.get_message_generation')
    def kernel_get_message_generation_atomic(self, activity_id, message_id):
        """Поколение сообщения ленты (любая его правка, включая мету). Ожидание для CAS-дверей сообщения."""
        return self._message(self._activity(activity_id), message_id).change_counter

    # --- активности: создание ---

    @staticmethod
    def _lineage_for(emitter, room_id):
        if emitter is None or isinstance(emitter, RoomActivity) or emitter.room_id != room_id:
            return ()
        return emitter.lineage + (emitter._card(),)

    def _register(self, activity):
        self._registry.set(activity.id, activity)
        if isinstance(activity, RoomActivity) and activity.emitter_id is None and activity.room_id is None:
            self._root_rooms.add(activity.id)
            if self._main_room is None:
                self._main_room = activity.id           # первая комната без эмиттера — главная (как главный поток ОС)
                self._had_main = True
        if activity.emitter_id is not None:
            self._children.add_or_update(activity.emitter_id, (activity.id,), lambda ids: ids + (activity.id,))
        self._created.increment()
        hooks = self._snapshot_hooks
        if hooks is not None:
            hooks.note_activity_created(activity)

    def _unregister(self, activity):
        self._registry.try_remove(activity.id)
        feed = activity._feed
        if feed is not None:
            for message in feed.messages():
                self._place_chunks(activity.id, message.id, (), message.chunks_non_atomic())
        self._children.try_remove(activity.id)
        if activity.emitter_id is not None:
            found, ids = self._children.try_get(activity.emitter_id)
            if found:
                rest = tuple(item for item in ids if item != activity.id)
                if rest:
                    self._children.set(activity.emitter_id, rest)
                else:
                    self._children.try_remove(activity.emitter_id)
        self._deleted.increment()
        if self._root_rooms.try_remove(activity.id):
            if activity.id == self._main_room:
                self._main_room = None
            self._end_run_if_due()

    @staticmethod
    def _apply_meta_pairs(meta, pairs):
        for area, key, value in pairs:
            meta.set(area, key, value)

    @property
    def _tools(self):
        """Менеджер тулов — стартует последним; до него инструментальные активности не создаются."""
        if not self._kernel.is_started('tools'):
            raise ActivityParamsError('менеджер тулов ещё не стартовал: инструментальные активности создаются после '
                                      'полной сборки ядра')
        return self._kernel.tools

    def _placed_arguments(self, feed, arguments, claims):
        """Для печати первого сообщения выбрать имена в его ленте, включая вложенную нагрузку."""
        plain, payload = split_payload(arguments)
        placed = []
        for name, value in plain:
            if not isinstance(value, str):
                value = tuple(self._unique_chunk(feed, chunk, claims) for chunk in value)
            placed.append((name, value))
        if payload is not None:
            nested = self._placed_arguments(feed, payload.arguments, claims)
            placed.append((PAYLOAD_ARGUMENT, dataclasses.replace(payload, arguments=nested)))
        return tuple(placed)

    def _write_first_message(self, activity, tool, arguments):
        """Первое сообщение инструментальной активности пишет ядро — всегда, нейтрально, валидным строгим YAML
        (арх 020 §1; приложение к ТЗ 1.10 §6); секретные аргументы — заглушкой; вложения — чанками сразу за именем."""
        tools = self._tools
        masked = tools.masked_arguments(tool, arguments)
        placed = self._placed_arguments(activity._feed, masked, _NameClaims(activity._feed))
        parts = first_message_parts(activity.tool_name, placed, tools.feed_texts())
        chunks = tuple(TextChunk(part) if isinstance(part, str) else part for part in parts)
        message = Message(chunks, author=activity.id)
        self._place(activity, message, None)
        return message.id

    def _write_start_messages(self, activity, messages):
        """Стартовые сообщения ленты (приложение к ТЗ 1.10 §4): автор — как задан, иначе сама активность."""
        for message in messages:
            if message.author is None:
                message._set("_author", activity.id)
            self._place(activity, message, None)

    def _new_tool_activity(self, identifier, emitter_id, room_id, created, feed, lineage, params, tool):
        """Запись инструментальной активности (или корневой-тула комнаты): аргументы по схеме, секреты заглушкой."""
        tools = self._tools
        tools.check_call_arguments(tool, params.arguments)
        return ToolActivity(self, identifier, emitter_id, room_id, created, feed, lineage, tool.name, tool.owner,
                            tools.masked_arguments(tool, params.arguments), params.launch_check is not None)

    @atomic_operation('activities.create_agent')
    def kernel_create_agent_activity_atomic(self, room_id, params):
        """Агентная активность в комнате: пустая лента (плюс стартовые сообщения), мета из параметров; эмиттер —
        активность из контекста."""
        if not isinstance(params, AgentActivityParams):
            raise ActivityParamsError(f'параметры агентной активности — AgentActivityParams, получено {type(params).__name__}')
        room = self._activity(room_id)
        if not isinstance(room, RoomActivity):
            raise ActivityParamsError(f'{room_id.value} — не комната: агентная активность создаётся в комнате')
        emitter_id = self._default_author()
        emitter = self._activity(emitter_id) if emitter_id is not None and self._registry.contains(emitter_id) else None
        self._emit_before(CREATE_AGENT, lambda: ActivityPayload(kind=AGENT, emitter_id=emitter_id, room_id=room_id,
                                                                params=params))
        identifier = _new_activity_id(AgentActivityId, params)
        activity = AgentActivity(self, identifier, emitter.id if emitter is not None else None, room_id,
                                 system_acts.local_datetime(), Feed(identifier.value), self._lineage_for(emitter, room_id))
        activity._feed.subscribe(activity, container=True)
        self._apply_meta_pairs(activity.meta, params.meta)
        self._register(activity)
        self._write_start_messages(activity, params.start_messages)
        self._emit_after(CREATE_AGENT, lambda: ActivityPayload(activity_id=identifier, kind=AGENT,
                                                               emitter_id=activity.emitter_id, room_id=room_id,
                                                               params=params))
        return identifier

    @atomic_operation('activities.create_tool')
    def kernel_create_tool_activity_atomic(self, emitter_activity_id, params):
        """Инструментальная активность: тул зарегистрирован и включён, аргументы по схеме, запись с родословной и
        аргументами, первое сообщение от ядра, стартовые сообщения, регистрация исполнения и задача-обвязка
        (шаги 1–4 из 020 §2; тело — в задаче, вне замка). Комнатный тул уходит на ветку комнат (§4а)."""
        if not isinstance(params, ToolLaunchParams):
            raise ActivityParamsError(f'параметры запуска тула — ToolLaunchParams, получено {type(params).__name__}')
        emitter = self._activity(emitter_activity_id)
        room_id = emitter.id if isinstance(emitter, RoomActivity) else emitter.room_id
        tools = self._tools
        tool = tools.resolve_for_launch(params.tool_name)
        params = tools.with_defaults(tool, params)
        if tool.is_room_tool:
            payload, isolation, arguments = tools.room_call_parameters(tool, params)
            if payload is None:
                return self._create_room(emitter, AgentActivityParams(), isolation, params.meta, spawner=tool,
                                         arguments=arguments, launch_check=params.launch_check)
            return self._create_room(emitter, payload, isolation, params.meta, spawner=tool, arguments=arguments)
        body = self._tool_body(self._emit_before(CREATE_TOOL, lambda: ToolCreatePayload(
            kind=TOOL, emitter_id=emitter.id, room_id=room_id, params=params, body=tool.body)), tool)
        identifier = _new_activity_id(ToolActivityId, params)
        activity = self._new_tool_activity(identifier, emitter.id, room_id, system_acts.local_datetime(),
                                           Feed(identifier.value), self._lineage_for(emitter, room_id), params, tool)
        activity._feed.subscribe(activity, container=True)
        self._apply_meta_pairs(activity.meta, params.meta)
        self._register(activity)
        self._write_first_message(activity, tool, params.arguments)
        self._write_start_messages(activity, params.start_messages)
        tools.on_tool_activity_created(activity, tool, params, _identity(), body=body)
        self._emit_after(CREATE_TOOL, lambda: ToolCreatePayload(activity_id=identifier, kind=TOOL,
                                                                emitter_id=emitter.id, room_id=room_id, params=params,
                                                                body=body))
        return identifier

    @staticmethod
    def _tool_body(result, tool):
        """Тело запуска после «перед»: подменили — то, что оставили подписчики (функция-корутина, иначе — ошибка
        подписчика до создания активности); не подменяли или подписчиков нет — тело тула."""
        if result is None or not result.substitutions:
            return tool.body
        body = result.payload.body
        if not inspect.iscoroutinefunction(body):
            raise TypeError(f'подмена тела тула «{tool.name}» в «перед созданием»: нужна функция-корутина '
                            f'(async def), получено {type(body).__name__} ({", ".join(result.substitutions)})')
        return body

    def _create_room(self, emitter, root_params, isolation, meta, *, spawner=None, arguments=None, launch_check=None,
                     ids=None):
        """Комната (приложение §4а) — одна атомарная операция: `RoomActivity` под именем породившего комнатного тула
        (`spawner`; от двери — без имени тула), корневая (тул из
        `ToolLaunchParams` либо пустой агент из `AgentActivityParams`) и ОДИН объект ленты (арх 030 §1); у
        корневой-тула — первое сообщение и стартовые сообщения, запись исполнения; у корневой-агента — стартовые
        сообщения, затем функция настройки комнатного тула под замком (`spawner`; отказ — комната завершается с
        ошибкой сразу после события создания). Функция-проверка (`launch_check`) корня-агента откладывает настройку
        до своего успеха; у корня-тула она едет в его параметры. Первого сообщения у комнаты нет. Удалённые режимы —
        заход 1.14: честная ошибка до любой мутации."""
        if isolation not in ISOLATIONS:
            raise ActivityParamsError(f'режим изоляции — один из {ISOLATIONS}, получено {isolation!r}')
        if isolation != ISOLATION_LOCAL:
            return self._create_remote_room(emitter, root_params, isolation, meta, spawner, arguments, launch_check)
        tools = self._tools
        tool_rooted = isinstance(root_params, ToolLaunchParams)
        root_tool = tools.resolve_root_tool(root_params.tool_name) if tool_rooted else None
        if tool_rooted:
            root_params = tools.with_defaults(root_tool, root_params)
        events = CREATE_TOOL_ROOM if tool_rooted else CREATE_AGENT_ROOM
        caller = _identity()
        emitter_id = emitter.id if emitter is not None else None
        parent_room = None if emitter is None else (emitter.id if isinstance(emitter, RoomActivity) else emitter.room_id)
        if ids is not None:
            room_id, root_id = ids
            self._check_free_ids(room_id, root_id, tool_rooted)
        else:
            room_id = RoomId.generate()
            root_id = _new_activity_id(ToolActivityId if tool_rooted else AgentActivityId, root_params)
        created = system_acts.local_datetime()
        stored_arguments = tools.masked_arguments(spawner, tuple(arguments.items())) if spawner is not None else ()
        checked = launch_check is not None or (tool_rooted and root_params.launch_check is not None)
        room, root = self._room_pair(
            isolation, room_id, root_id, emitter_id, parent_room, created, self._lineage_for(emitter, parent_room),
            spawner.name if spawner is not None else None, spawner.owner if spawner is not None else None,
            stored_arguments, checked,
            (lambda feed: self._new_tool_activity(root_id, room_id, room_id, created, feed, (), root_params, root_tool))
            if tool_rooted else (lambda feed: AgentActivity(self, root_id, room_id, room_id, created, feed, ())))
        self._emit_before(events, lambda: ActivityPayload(kind=ROOM, emitter_id=emitter_id, room_id=parent_room,
                                                          params=root_params))
        self._apply_meta_pairs(room.meta, meta)
        self._apply_meta_pairs(root.meta, root_params.meta)
        self._register(room)
        self._register(root)
        if tool_rooted:
            self._write_first_message(root, root_tool, root_params.arguments)
        self._write_start_messages(root, root_params.start_messages)
        failure = (None, None)
        if spawner is not None and not tool_rooted and launch_check is None:
            failure = tools.configure_room_root(room, root, spawner, arguments)
        self._emit_after(events, lambda: ActivityPayload(activity_id=room_id, kind=ROOM, emitter_id=emitter_id,
                                                         room_id=parent_room, params=root_params,
                                                         root_activity_id=root_id))
        if failure[0] is not None:
            tools.finish_stillborn_room(room, *failure)
            return room_id
        if tool_rooted:
            tools.on_room_created(room, spawner, caller)
            tools.on_tool_activity_created(root, root_tool, root_params, caller)
        else:
            tools.on_room_created(room, spawner, caller, launch_check,
                                  arguments if launch_check is not None else None)
        return room_id

    def _room_pair(self, isolation, room_id, root_id, emitter_id, parent_room, created, lineage, tool_name, tool_owner,
                   arguments, checked, make_root):
        """Пара «комната + корневая» на одном объекте ленты (арх 030 §1) — кирпич создания и вливания из снимка:
        комната нужного режима изоляции, корневая от `make_root(лента)`, контейнерное ребро ленты — корневая,
        комната — пассажир того же объекта. Вернуть `(комната, корневая)`."""
        feed = Feed(root_id.value)
        room = ROOM_CLASSES[isolation](self, room_id, emitter_id, parent_room, created, feed, lineage, tool_name,
                                       tool_owner, arguments, checked, root_id)
        root = make_root(feed)
        feed.subscribe(root, container=True)
        feed.subscribe(room, container=False)
        return room, root

    def attach_remote_rooms(self, orchestrator):
        """Шов подсистемы комнат (вердикт 2.9 к ТЗ 1.15ж; пакет 4.10): удалённую комнату оркеструет она — проверка
        изоляции, заказ ребёнку, тело, снос плана; менеджер активностей строит только оболочку и знает оркестратора
        по этому шву, не по имени подсистемы. `None` — отключить (остановка подсистемы комнат)."""
        self._remote_rooms = orchestrator

    def _orchestrator(self):
        orchestrator = self._remote_rooms
        if orchestrator is None:
            raise ActivityParamsError('удалённые комнаты недоступны: подсистема комнат не подключена (не стартовала '
                                      'или уже остановлена)')
        return orchestrator

    def _check_free_ids(self, room_id, root_id, tool_rooted):
        """Идентификаторы, выданные родителем процессной комнаты (ТЗ 1.14 §1 п.11): вида комнаты и корневой, не заняты."""
        if not isinstance(room_id, RoomId):
            raise ActivityParamsError(f'идентификатор комнаты — RoomId, получено {type(room_id).__name__}')
        expected = ToolActivityId if tool_rooted else AgentActivityId
        if not isinstance(root_id, expected):
            raise ActivityParamsError(f'идентификатор корневой — {expected.__name__} (вид корня заказа), получено '
                                      f'{type(root_id).__name__}')
        for identifier in (room_id, root_id):
            if self._registry.contains(identifier):
                raise ActivityParamsError(f'идентификатор {identifier.value} уже занят в этом процессе')

    def _create_remote_room(self, emitter, root_params, isolation, meta, spawner, arguments, launch_check):
        """Комната в отдельном процессе или контейнере у родителя (030 §4.2; ТЗ 1.14 §1 п.10–14): одна атомарная
        операция — запись комнаты с собственной лентой-зеркалом (корневая живёт в ребёнке, у родителя её нет),
        идентификаторы комнаты и корневой выдаёт родитель, пара событий двери — штатная; заказ ребёнку и тело
        удалённой комнаты — у подсистемы комнат. Функция-проверка вызывающего остаётся у родителя (на записи
        исполнения), функция настройки корня-агента зовётся ребёнком: код через границу процессов не едет."""
        rooms = self._orchestrator()
        rooms.check_isolation_available(isolation)
        tools = self._tools
        tool_rooted = isinstance(root_params, ToolLaunchParams)
        if tool_rooted:
            tools.resolve_root_tool(root_params.tool_name)
        events = CREATE_TOOL_ROOM if tool_rooted else CREATE_AGENT_ROOM
        caller = _identity()
        emitter_id = emitter.id if emitter is not None else None
        parent_room = None if emitter is None else (emitter.id if isinstance(emitter, RoomActivity) else emitter.room_id)
        room_id = RoomId.generate()
        root_id = _new_activity_id(ToolActivityId if tool_rooted else AgentActivityId, root_params)
        if tool_rooted:
            launch_check = root_params.launch_check
            request = dataclasses.replace(root_params, launch_check=None)
        elif spawner is not None:
            request = ToolLaunchParams(spawner.name, tuple(arguments.items()))
        else:
            request = root_params
        feed = Feed(root_id.value)
        created = system_acts.local_datetime()
        stored_arguments = tools.masked_arguments(spawner, tuple(arguments.items())) if spawner is not None else ()
        room = ROOM_CLASSES[isolation](self, room_id, emitter_id, parent_room, created, feed,
                                       self._lineage_for(emitter, parent_room),
                                       spawner.name if spawner is not None else None,
                                       spawner.owner if spawner is not None else None, stored_arguments,
                                       launch_check is not None, root_id)
        self._emit_before(events, lambda: ActivityPayload(kind=ROOM, emitter_id=emitter_id, room_id=parent_room,
                                                          params=root_params))
        feed.subscribe(room, container=True)
        self._apply_meta_pairs(room.meta, meta)
        self._register(room)
        rooms.plan_remote_room(room, request, tuple(meta))       # до события: его обработчики уже пишут в очередь
        self._emit_after(events, lambda: ActivityPayload(activity_id=room_id, kind=ROOM, emitter_id=emitter_id,
                                                         room_id=parent_room, params=root_params,
                                                         root_activity_id=root_id))
        tools.on_room_created(room, spawner, caller, launch_check, body=rooms.remote_room_body_async)
        return room_id

    @atomic_operation('activities.create_launched_room')
    def kernel_create_launched_room_atomic(self, launch_params):
        """Комната, заказанная родителем (ТЗ 1.14 §1 п.11–12; записка §4.4): у ребёнка — локальная, без эмиттера,
        с идентификаторами от родителя. Заказ — корень-тул, корень-агент или вызов комнатного тула с аргументами
        (функция настройки корневой исполняется здесь, где живёт корневая; аргумент изоляции у ребёнка не действует —
        комната своя). Только из кода модуля (обычно — модуля старта), не из тела тула."""
        self._orchestrator().check_launch_params(launch_params)
        self._door_emitter(None)
        request = launch_params.request
        ids = (launch_params.room_id, launch_params.root_id)
        meta = check_meta_pairs(launch_params.meta)
        self._emit_before(CREATE_LAUNCHED_ROOM, lambda: ActivityPayload(kind=ROOM, params=request))
        if isinstance(request, ToolLaunchParams):
            tool = self._tools.resolve_for_launch(request.tool_name)
            if tool.is_room_tool:
                payload, _isolation, arguments = self._tools.room_call_parameters(tool, request, select_isolation=False)
                root = payload if payload is not None else AgentActivityParams()
                room_id = self._create_room(None, root, ISOLATION_LOCAL, meta, spawner=tool, arguments=arguments,
                                            ids=ids)
            else:
                room_id = self._create_room(None, request, ISOLATION_LOCAL, meta, ids=ids)
        else:
            room_id = self._create_room(None, request, ISOLATION_LOCAL, meta, ids=ids)
        self._emit_after(CREATE_LAUNCHED_ROOM, lambda: ActivityPayload(activity_id=room_id, kind=ROOM, params=request,
                                                                       root_activity_id=launch_params.root_id))
        return room_id

    def _door_emitter(self, emitter_activity_id):
        """Эмиттер программной двери комнаты: пустой (корневая комната процесса, служебные комнаты модулей) — только
        из кода модуля, не из тела тула."""
        if emitter_activity_id is not None:
            return self._activity(emitter_activity_id)
        if current_identity() == KERNEL_IDENTITY or any(frame.kind == FRAME_TOOL_BODY for frame in action_context_snapshot()):
            raise ActivityParamsError('комната без эмиттера — только из кода модуля, не из тела тула')
        return None

    @atomic_operation('activities.create_tool_room')
    def kernel_create_tool_room_atomic(self, emitter_activity_id, params, isolation=ISOLATION_LOCAL, meta=()):
        """Программная дверь (приложение §4а): комната с корнем-тулом по готовым `ToolLaunchParams` — без перевода
        из текста; `meta` — пары меты самой комнаты."""
        if not isinstance(params, ToolLaunchParams):
            raise ActivityParamsError(f'параметры корневой-тула — ToolLaunchParams, получено {type(params).__name__}')
        return self._create_room(self._door_emitter(emitter_activity_id), params, isolation, check_meta_pairs(meta))

    @atomic_operation('activities.create_agent_room')
    def kernel_create_agent_room_atomic(self, emitter_activity_id, params, isolation=ISOLATION_LOCAL, meta=()):
        """Программная дверь (приложение §4а): комната с корнем-агентом по готовым `AgentActivityParams` (стартовые
        сообщения ложатся как переданы); `meta` — пары меты самой комнаты."""
        if not isinstance(params, AgentActivityParams):
            raise ActivityParamsError(f'параметры корневой-агента — AgentActivityParams, получено {type(params).__name__}')
        return self._create_room(self._door_emitter(emitter_activity_id), params, isolation, check_meta_pairs(meta))

    @atomic_operation('activities.configure_room_root')
    def kernel_configure_room_root_atomic(self, room_id, spawner, arguments):
        """Отложенная настройка корневой-агента после успеха функции-проверки (§4а) — отдельной атомарной
        операцией из обвязки ждуна менеджера тулов (`spawner` — комнатный тул, породивший комнату); комнаты или
        корневой уже нет — ничего. Вернуть `(замечание, текст ошибки)`."""
        found, room = self._registry.try_get(room_id)
        if not found:
            return None, None
        found, root = self._registry.try_get(room.root_id)
        if not found:
            return None, None
        return self._tools.configure_room_root(room, root, spawner, arguments)

    # --- вливание из снимка (1.15в; записка §8.3 шаг 4, §8.7) — только ядру (`KERNEL_ONLY_DOORS`) ---

    @staticmethod
    def restored_params(prepared):
        """Параметры создания для нагрузки событий влитой активности — из записи снимка (аргументы — как в записи,
        секретные уже заглушкой; функции-проверки нет: её вернёт событие воскрешения); тот же вид заказа едет ребёнку
        у комнаты из снимка в режиме процесса (вливатель, 1.15д)."""
        if prepared.kind == TOOL:
            return ToolLaunchParams(prepared.tool_name, prepared.arguments)
        return AgentActivityParams()

    def _pour_messages(self, activity, messages):
        """Лента влитой активности — укладкой с сохранением времени записи; событий по сообщениям нет (они едут
        внутри записи активности, как в P-кадре — вердикт В-5)."""
        for message in messages or ():
            self._check_message(message)
            self._place(activity, message, None, keep_time=True)

    @atomic_operation('activities.pour_room')
    def kernel_pour_room_atomic(self, room, root, *, emitter_id=None, launch=None):
        """Влить комнату из снимка: локальную — парой «комната + корневая» (идентификаторы, время создания,
        родословная, поля тула, мета с владельцами из записи и лента корневой — из подготовленных записей
        `PreparedActivity` материализации); удалённую (процесс, контейнер; ТЗ 1.15 §1 п.33, п.35) — одной оболочкой
        «заказана» с лентой-зеркалом (из записи корневой, если она в кадре — комната из снимка в процессе, иначе из
        записи самой оболочки) и заказом ребёнку `launch` (`LaunchParams` со снимком или без; `None` — ребёнка не
        будет, тело оболочки — обрыв), корневая у родителя не рождается. События — штатная пара создания комнаты с
        `restored=True`; исполнений не рождает (воскрешение — отдельный шаг). `emitter_id` — перепривязка комнаты из
        снимка под живого эмиттера (родительская комната и родословная строятся заново от него, карточки снимка
        отбрасываются); без него — из записи. Вернуть id комнаты."""
        remote = room.isolation != ISOLATION_LOCAL
        root_id = root.identifier if root is not None else room.root_id
        tool_rooted = root.kind == TOOL if root is not None else isinstance(root_id, ToolActivityId)
        if root is None and not remote:
            raise ActivityParamsError(f'локальная комната {room.identifier.value} из снимка вливается парой с корневой')
        if launch is not None and not remote:
            raise ActivityParamsError(f'заказ ребёнку — только у удалённой комнаты, {room.identifier.value} локальная')
        self._check_free_ids(room.identifier, root_id, tool_rooted)
        if root is not None and (root.room_id != room.identifier or root.emitter_id != room.identifier):
            raise ActivityParamsError(f'{root.identifier.value} — не корневая комнаты {room.identifier.value}')
        if emitter_id is None:
            emitter_id, parent_room_id, lineage = room.emitter_id, room.room_id, room.lineage
        else:
            emitter = self._activity(emitter_id)
            parent_room_id = emitter.id if isinstance(emitter, RoomActivity) else emitter.room_id
            lineage = self._lineage_for(emitter, parent_room_id)
        events = CREATE_TOOL_ROOM if tool_rooted else CREATE_AGENT_ROOM
        params = self.restored_params(root) if root is not None else (
            ToolLaunchParams(room.tool_name, room.arguments) if room.tool_name is not None else AgentActivityParams())
        self._emit_before(events, lambda: ActivityPayload(kind=ROOM, emitter_id=emitter_id, room_id=parent_room_id,
                                                          params=params, restored=True))
        if remote:
            feed = Feed(root_id.value)
            live_room = ROOM_CLASSES[room.isolation](self, room.identifier, emitter_id, parent_room_id, room.created, feed,
                                                     lineage, room.tool_name, room.tool_owner, room.arguments,
                                                     room.launch_checked, root_id)
            feed.subscribe(live_room, container=True)
            live_room.meta.restore_pairs_raw(room.meta_pairs)
            self._register(live_room)
            self._pour_messages(live_room, root.messages if root is not None else room.messages)
            if launch is not None:
                self._orchestrator().plan_remote_room(live_room, launch.request, launch.meta, launch.snapshot)
        else:
            def make_root(feed):
                if tool_rooted:
                    return ToolActivity(self, root.identifier, room.identifier, room.identifier, root.created, feed,
                                        root.lineage, root.tool_name, root.tool_owner, root.arguments, root.launch_checked)
                return AgentActivity(self, root.identifier, room.identifier, room.identifier, root.created, feed,
                                     root.lineage)
            live_room, live_root = self._room_pair(room.isolation, room.identifier, root.identifier, emitter_id,
                                                   parent_room_id, room.created, lineage, room.tool_name, room.tool_owner,
                                                   room.arguments, room.launch_checked, make_root)
            live_room.meta.restore_pairs_raw(room.meta_pairs)
            live_root.meta.restore_pairs_raw(root.meta_pairs)
            self._register(live_room)
            self._register(live_root)
            self._pour_messages(live_root, root.messages)
        self._emit_after(events, lambda: ActivityPayload(activity_id=room.identifier, kind=ROOM, emitter_id=emitter_id,
                                                         room_id=parent_room_id, params=params,
                                                         root_activity_id=root_id, restored=True))
        return room.identifier

    @atomic_operation('activities.pour_activity')
    def kernel_pour_activity_atomic(self, prepared):
        """Влить агентную или инструментальную активность из снимка (не комнату и не корневую — они парой): поля из
        подготовленной записи, мета с владельцами, лента с временем записи; комната обязана быть живой; тул может быть
        не зарегистрирован (владелец отсутствует — активность всё равно существует); события — штатная пара
        создания с `restored=True`; исполнения не рождает. Вернуть id."""
        if prepared.kind == ROOM:
            raise ActivityParamsError(f'{prepared.identifier.value} — комната: вливается парой с корневой')
        if self._registry.contains(prepared.identifier):
            raise ActivityParamsError(f'идентификатор {prepared.identifier.value} уже занят в этом процессе')
        room = self._activity(prepared.room_id)
        if not isinstance(room, RoomActivity):
            raise ActivityParamsError(f'{prepared.room_id.value} — не комната: активность из снимка вливается в комнату')
        if prepared.emitter_id == room.id:
            raise ActivityParamsError(f'{prepared.identifier.value} — корневая комнаты {room.id.value}: вливается парой')
        tool = prepared.kind == TOOL
        events = CREATE_TOOL if tool else CREATE_AGENT
        params = self.restored_params(prepared)
        self._emit_before(events, lambda: ActivityPayload(kind=prepared.kind, emitter_id=prepared.emitter_id,
                                                          room_id=room.id, params=params, restored=True))
        feed = Feed(prepared.identifier.value)
        if tool:
            activity = ToolActivity(self, prepared.identifier, prepared.emitter_id, room.id, prepared.created, feed,
                                    prepared.lineage, prepared.tool_name, prepared.tool_owner, prepared.arguments,
                                    prepared.launch_checked)
        else:
            activity = AgentActivity(self, prepared.identifier, prepared.emitter_id, room.id, prepared.created, feed,
                                     prepared.lineage)
        feed.subscribe(activity, container=True)
        activity.meta.restore_pairs_raw(prepared.meta_pairs)
        self._register(activity)
        self._pour_messages(activity, prepared.messages)
        self._emit_after(events, lambda: ActivityPayload(activity_id=prepared.identifier, kind=prepared.kind,
                                                         emitter_id=prepared.emitter_id, room_id=room.id, params=params,
                                                         restored=True))
        return prepared.identifier

    @atomic_operation('activities.pour_message')
    def kernel_pour_message_atomic(self, activity_id, message, index=None):
        """Сообщение хвоста P в ленту с временем из записи: в конец — пара событий «добавлено», по позиции — пара
        «вставлено по индексу» (накат хвоста — штатными операциями, арх 090 §6). Вернуть id сообщения."""
        return self._add(ADD if index is None else INSERT_AT, activity_id, message, index, keep_time=True)

    @staticmethod
    def _restore_meta_view(target, source):
        """Мета носителя в конечном виде записи: лишние записи снимаются владельцами из записи, остальные —
        кладутся как в записи (`restore_pairs_raw`)."""
        pairs = tuple((key.area, key.name, key.owner, value) for key, value in source.all_pairs_raw())
        wanted = {(area, name, owner) for area, name, owner, _ in pairs}
        for key, _ in target.all_pairs_raw():
            if (key.area, key.name, key.owner) not in wanted:
                target.apply_raw(MetaMutation(OP_TRY_DELETE, key.area, key.name, key.owner))
        if pairs:
            target.restore_pairs_raw(pairs)

    @atomic_operation('activities.pour_message_content')
    def kernel_pour_message_content_atomic(self, activity_id, message):
        """Сообщение ленты в конечном виде записи хвоста (`MESSAGE_CHANGED`): чанки и мета заменяются целиком, id и
        автор сохраняются; пара событий «замена содержимого» с флагами данных и меты."""
        activity = self._activity(activity_id)
        existing = self._message(activity, message.id)

        def apply():
            claims = _NameClaims(activity._feed, existing.chunks_non_atomic())
            existing._replace_chunks(tuple(self._unique_chunk(activity._feed, chunk, claims)
                                           for chunk in message.chunks_non_atomic()))
            self._restore_meta_view(existing.meta, message.meta)
        self._change(REPLACE_CONTENT, activity, existing, 'restore content from snapshot', apply, data=True, meta=True)

    @atomic_operation('activities.pour_text_extension')
    def kernel_pour_text_extension_atomic(self, activity_id, message_id, position, chunk_id, text, chunks_after):
        """Накат записи «чанк дописан текстом» (1.15г): текстовый чанк на `position` заменяется чанком «прежний +
        `text`» с идентификатором из записи (подсказка, расширение, мета — прежние), после него добавляются
        `chunks_after`; пара событий «добавлен чанк», журнал снимков видит дописывание — повторное снятие даёт ту же
        запись. Только ядру."""
        activity = self._activity(activity_id)
        message = self._message(activity, message_id)
        chunks = message.chunks_non_atomic()
        if not isinstance(position, int) or isinstance(position, bool) or not 0 <= position < len(chunks):
            raise FeedRangeError(f'позиция чанка {position!r} вне сообщения {message_id.value}')
        old = chunks[position]
        if not isinstance(old, TextChunk):
            raise ChunkNotFoundError(f'чанк {position} сообщения {message_id.value} не текстовый — дописывать нечего')
        merged = TextChunk(old.text + text, type_hint=old.type_hint, extension=old.extension, identifier=chunk_id)
        pairs = old.meta.all_pairs_raw()
        if pairs:
            merged.meta.initialize_raw(tuple((key.area, key.name, key.owner, value) for key, value in pairs))

        def apply():
            claims = _NameClaims(activity._feed, (old,))
            message._replace_chunk_at(position, self._unique_chunk(activity._feed, merged, claims))
            for chunk in chunks_after:
                message._append_chunk(self._unique_chunk(activity._feed, chunk, claims))
            message.notify_change()
        self._change(APPEND_CHUNK, activity, message, 'extend text from snapshot', apply,
                     extend=(position, len(old.text)))

    @atomic_operation('activities.pour_meta')
    def kernel_pour_meta_atomic(self, activity_id, message_id, area, name, owner, value=None, *, delete=False):
        """Переход меты носителя из хвоста P (`META_SET` / `META_DELETED`): активности (`message_id is None`) либо
        сообщения её ленты; запись кладётся с владельцем из записи, снятие — тем же владельцем, отсутствие
        снимаемого — тишина. События — двери носителя (ТЗ 1.15и, пакет В): у сообщения ленты — пара изменения
        сообщения с `meta_changed=True`, у активности — пара изменения её словаря."""
        activity = self._activity(activity_id)
        meta = activity.meta if message_id is None else self._message(activity, message_id).meta
        if delete:
            meta.apply_raw(MetaMutation(OP_TRY_DELETE, area, name, owner))
        else:
            meta.restore_pairs_raw(((area, name, owner, value),))
        return None

    @atomic_operation('activities.apply_feed_change')
    def kernel_apply_feed_change_atomic(self, activity_id, change):
        """Изменение ленты от собеседника по каналу между мирами (`FeedChange`, ТЗ 1.15и, пакет А) — штатными
        операциями ленты, теми же, что у наката хвоста снимка в зеркало (правка — `kernel_pour_message_content_atomic`,
        удаление — `kernel_remove_message_atomic`), со своими парами событий. Вернуть, применено ли.

        Правка того, чего нет (сообщение пришло мимо канала или уже удалено), — WARNING `activities.feed_change_orphan`
        и мимо; удаление того, чего нет, — тишина (удаление идемпотентно); вставка уже лежащего — мимо (сверка по id,
        как у «добавить, если нет»); якоря вставки нет — в конец с тем же WARNING. Время сообщения из канала
        сохраняется (у зеркала время собеседника). Лента — только главной комнаты процесса (или её корневой) либо
        оболочки удалённой комнаты: это ленты, которые зеркалят друг друга по каналу."""
        if not isinstance(change, FeedChange):
            raise TypeError(f'изменение ленты — FeedChange, получено {type(change).__name__}')
        activity = self._activity(activity_id)
        if not self._mirrors_a_channel(activity):
            raise ActivityParamsError(f'{activity_id.value}: изменения по каналу применяются только к ленте главной '
                                      f'комнаты процесса и к оболочке удалённой комнаты')
        present = activity._feed.index_of(change.message_id) is not None
        if change.kind == FEED_REMOVED:
            if present:
                self.kernel_remove_message_atomic(activity_id, change.message_id)
            return present
        if change.kind == FEED_EDITED:
            if not present:
                self._feed_change_orphan(activity_id, change, f'правка сообщения {change.message_id.value}, которого '
                                                              f'в ленте нет')
                return False
            self.kernel_pour_message_content_atomic(activity_id, change.message)
            return True
        if present:
            return False
        anchor = change.anchor_id
        if anchor is None:
            self._add(INSERT_AT, activity_id, change.message, 0, keep_time=True)
        elif activity._feed.index_of(anchor) is not None:
            self._add(INSERT_AFTER, activity_id, change.message, None, anchor=anchor, keep_time=True)
        else:
            self._feed_change_orphan(activity_id, change, f'вставка {change.message_id.value} после {anchor.value}, '
                                                          f'которого в ленте нет — легла в конец')
            self._add(INSERT_AT, activity_id, change.message, activity._feed.length(), keep_time=True)
        return True

    def _mirrors_a_channel(self, activity):
        if isinstance(activity, RemoteRoomActivity):
            return True
        main = self._main_room
        if main is None:
            return False
        if activity.id == main:
            return True
        found, room = self._registry.try_get(main)
        return found and room.root_id == activity.id

    def _feed_change_orphan(self, activity_id, change, what):
        self._notify(SEVERITY_WARNING, 'activities.feed_change_orphan',
                     f'лента {activity_id.value}: изменение по каналу «{change.kind}» не нашло адресата — {what}')

    @atomic_operation('activities.get_all')
    def kernel_get_all_activities_atomic(self):
        """Кортеж всех живых активностей на момент (снимок реестра) — вливанию снимка для осей слияния и предочистки;
        только ядру (`KERNEL_ONLY_DOORS`): модулю мир целиком не отдаётся."""
        return self._registry.values_snapshot()

    @long_atomic_operation('activities.find_message_anywhere', WORLD_SCAN_DEADLINE)
    def kernel_find_message_anywhere_long_atomic(self, message_id):
        """`(id активности, сообщение)` по идентификатору сообщения во всех лентах мира либо `None` — обход реестра
        (переход меты сообщения из хвоста P адресует носитель без ленты); только ядру."""
        tighten_deadline(self._kernel.settings.activities_world_scan_deadline)
        for activity in self._registry.values_snapshot():
            check_deadline()
            if isinstance(activity, RoomActivity) and not isinstance(activity, RemoteRoomActivity):
                continue                                     # лента локальной комнаты — у корневой; зеркало оболочки своё
            found, message = activity._feed.try_get(message_id)
            if found:
                return activity.id, message
        return None

    @long_atomic_operation('activities.find_chunk_anywhere', WORLD_SCAN_DEADLINE)
    def kernel_find_chunk_anywhere_long_atomic(self, chunk_id):
        """`(id активности, сообщение, чанк)` по идентификатору чанка во всех лентах мира либо `None`; только ядру."""
        tighten_deadline(self._kernel.settings.activities_world_scan_deadline)
        for activity in self._registry.values_snapshot():
            if isinstance(activity, RoomActivity) and not isinstance(activity, RemoteRoomActivity):
                continue
            for message in activity._feed.messages():
                check_deadline()
                for chunk in message.chunks_non_atomic():
                    if chunk.identifier_generated and chunk.id == chunk_id:
                        return activity.id, message, chunk
        return None

    @long_atomic_operation('activities.clear_world', WORLD_SCAN_DEADLINE)
    def kernel_clear_world_long_atomic(self):
        """Предочистка при замещении мира снимком (арх 090 §6 шаг 3): снос всех активностей верхнего уровня (комнаты —
        поддеревом; срок — меньший из настройки и остатка охватывающей долгой операции вливания) с штатными событиями
        удаления. Вернуть число снесённых активностей."""
        tighten_deadline(self._kernel.settings.activities_world_scan_deadline)
        before = self._deleted.get()
        for activity in self._registry.values_snapshot():
            check_deadline()
            if activity.room_id is not None or not self._registry.contains(activity.id):
                continue
            if isinstance(activity, RoomActivity):
                self._delete_room_tree(activity, include_room=True, deadline=False)
            else:
                self._delete_one(activity)
        return self._deleted.get() - before

    # --- активности: удаление ---

    def _delete_one(self, activity):
        """Непосредственное удаление (одна дверь для обычного удаления и сноса): событие «перед» без вето,
        снятие с реестра, шов менеджера тулов (отмена обвязки, побудка ожидающих), событие «после». Лента остаётся
        у держателей ссылок как есть."""
        last = activity._feed.messages()
        last_message = last[-1] if last else None
        result = self._events.kernel_emit_lazy_atomic(DELETE[0], lambda: ActivityDeletePayload(
            activity_id=activity.id, kind=activity.kind, emitter_id=activity.emitter_id, room_id=activity.room_id,
            last_message=last_message, is_root=activity.is_root))
        result.warn_if_vetoed(self._notify, 'activities.veto_ignored',
                              f'удаление активности {activity.id.value} — несущая механика пересылки, отменять поздно')
        self._unregister(activity)
        hooks = self._snapshot_hooks
        if hooks is not None:
            hooks.note_activity_removed(activity)
        self._announce_death(activity.id)
        activity._feed.unsubscribe(activity)
        if isinstance(activity, ToolActivity) and self._kernel.is_started('tools'):
            self._kernel.tools.on_activity_deleted(activity)
        if isinstance(activity, RemoteRoomActivity) and self._remote_rooms is not None:
            self._remote_rooms.on_room_deleted(activity)
        self._events.kernel_emit_lazy_atomic(DELETE[1], lambda: ActivityDeletePayload(
            activity_id=activity.id, kind=activity.kind, emitter_id=activity.emitter_id, room_id=activity.room_id,
            last_message=last_message, is_root=activity.is_root))

    # --- жизнь Run: главная корневая и удержания (записка `design_bootstrap_and_run.md` §2.3–§2.4) ---

    @atomic_operation('activities.get_main_room')
    def kernel_get_main_room_atomic(self):
        """Идентификатор главной корневой комнаты процесса — первой созданной комнаты без эмиттера — или `None`."""
        return self._main_room

    @atomic_operation('activities.set_main_room')
    def kernel_set_main_room_atomic(self, room_id):
        """Назначить главную комнату (загрузка снимка с замещением — главной становится названная кадром, записка
        `design_bootstrap_and_run.md` §2.3): комната без эмиттера на верхнем уровне или `None` (главной нет — конец Run
        решит закрытие последнего удержания). Только ядру (`KERNEL_ONLY_DOORS`)."""
        if room_id is not None:
            room = self._activity(room_id)
            if not isinstance(room, RoomActivity) or room.emitter_id is not None or room.room_id is not None:
                raise ActivityParamsError(f'главной может быть только комната без эмиттера на верхнем уровне, '
                                          f'{room_id.value} — не такая')
            self._had_main = True
        self._main_room = room_id
        self._end_run_if_due()

    @atomic_operation('activities.hold_run')
    def kernel_hold_run_atomic(self, reason):
        """Открыть удержание «не завершай Run»: пока открыто хотя бы одно, исчезновение главной корневой Run не
        заканчивает; комната без эмиттера, созданная под удержанием, когда главной нет, становится главной (замена
        корневой загрузкой снимка). Вернуть `RunHold` (`release()` или `with`)."""
        if not isinstance(reason, str) or not reason:
            raise ValueError('удержание Run: причина — непустая строка (видна в диагностике)')
        number = self._hold_numbers.increment()
        self._run_holds.set(number, (reason, current_identity()))
        return RunHold(self.kernel_release_run_hold_atomic, number, reason)

    @atomic_operation('activities.release_run_hold')
    def kernel_release_run_hold_atomic(self, hold_id):
        """Закрыть удержание по номеру (зовёт `RunHold.release`); не было — `False`. Закрылось последнее, а главной нет
        — Run кончается."""
        found, _entry = self._run_holds.try_remove(hold_id)
        if found:
            self._end_run_if_due()
        return found

    @atomic_operation('activities.run_holds_of')
    def kernel_run_holds_of_atomic(self, owner):
        """Номера удержаний, открытых модулем `owner` (имя; снятие остатков модуля при выгрузке)."""
        identity = identity_of(owner)
        return tuple(number for number, (_reason, who) in self._run_holds.snapshot() if who == identity)

    def _end_run_if_due(self):
        """Под замком ядра: по политике завершения (`run_end_policy`, концепт 030) нет главной — или нет ни одной
        комнаты без эмиттера, — а была; удержаний нет — Run кончается: остановка ядра с кодом 0 задачей (из-под замка
        не ждут). Один раз."""
        if not self._had_main or self._run_holds.size():
            return
        if self._kernel.settings.run_end_policy == 'all_root_rooms':
            if self._root_rooms.size():
                return
        elif self._main_room is not None:
            return
        if self._run_ending.compare_exchange(0, 1) != 0:
            return
        kernel = self._kernel
        schedule_or_defer_detached_kernel_task(kernel, TaskHandle('activities.run_ended'), kernel.kernel_shutdown_async,
                                               (0,), reason='исчезновении главной корневой комнаты')

    @atomic_operation('activities.delete')
    def kernel_delete_activity_atomic(self, activity_id):
        """Рубить с плеча: дети продолжают жить (их родословная помнит родителя). Корневую и комнату — нельзя."""
        activity = self._activity(activity_id)
        if isinstance(activity, RoomActivity):
            raise RootActivityError(f'{activity_id.value} — комната: используй kernel_delete_room_long_atomic')
        if activity.is_root:
            raise RootActivityError(f'{activity_id.value} — корневая активность комнаты {activity.room_id.value}: '
                                    f'используй kernel_delete_room_long_atomic')
        self._delete_one(activity)

    @atomic_operation('activities.finish')
    def kernel_finish_activity_atomic(self, activity_id):
        """Финал инструментальной активности обвязкой менеджера тулов (приложение к ТЗ 1.10 §3, §4): штатная смерть
        после возврата тела (защита корневой — для внешних вызывающих: `kernel_delete_activity_atomic` её не
        удаляет). Корневая и комната — одно целое (концепт 030, ТЗ 2.4 часть I): финал любой из них — снос комнаты
        post-order той же операцией (жильцы, корневая, комната); состояния «корневой нет, комната есть» не
        существует. Нет активности — `False`."""
        found, activity = self._registry.try_get(activity_id)
        if found:
            if isinstance(activity, RoomActivity):
                # Финал ждуна по отказу проверки, таймауту или отмене: комната уходит вместе с содержимым (снос).
                self._delete_room_tree(activity, include_room=True, deadline=False)
            elif activity.is_root:
                self._delete_room_tree(self._activity(activity.room_id), include_room=True, deadline=False)
            else:
                self._delete_one(activity)
        return found

    async def kernel_delete_activity_async(self, activity_id, cancel=True):
        """Отменить работающее тело и дождаться его остановки, затем удалить (приложение к ТЗ 1.10 §9):
        `cancel=True` — отмена задачи-обвязки (тело останавливается при живой активности: «прервано» в ленту,
        событие «завершила исполнение», удаление обвязкой); `cancel=False` — ожидание естественной смерти.
        Агентная активность — немедленно атомарное удаление; комната — отмена ждуна и снос / ожидание."""
        activity = self.kernel_get_activity_atomic(activity_id)
        if not isinstance(activity, ToolActivity):
            self.kernel_delete_activity_atomic(activity_id)
            return
        tools = self._tools
        if isinstance(activity, RoomActivity):
            if cancel:
                self.kernel_delete_room_long_atomic(activity_id)
            await tools.wait_execution_gone_async(activity_id)
            return
        if cancel:
            tools.cancel_execution(activity_id, tools.STOP_CANCELLED)
        await tools.wait_execution_gone_async(activity_id)
        if self._registry.contains(activity_id):
            self.kernel_delete_activity_atomic(activity_id)

    def _room_members(self, room):
        """Состав комнаты — по принадлежности (`room_id`), не по дереву эмиттеров: активности без эмиттера (создал
        модуль) и сироты умерших родителей — такие же жильцы; вложенные комнаты тянут своих."""
        members = {room.id: room}
        grew = True
        while grew:
            grew = False
            for activity in self._registry.values_snapshot():
                if activity.id not in members and activity.room_id in members:
                    members[activity.id] = activity
                    grew = True
        return members

    def _delete_room_tree(self, room, include_room, *, deadline=True, keep_root=False):
        """Итеративный post-order по дереву детей (с кончиков ветвей к корню); дерево обхода — эмиттеры внутри
        состава, у кого эмиттера в составе нет — подвешен к своей комнате. `include_room=False` — без самой комнаты,
        `keep_root=True` — и без корневой: снос содержимого в финале корневой (ТЗ 2.4 часть I), пока она жива —
        результаты жильцов дотекают в общую ленту раньше её ответа."""
        members = self._room_members(room)
        root_id = room.root_id
        children = {}
        for activity in members.values():
            if activity is room:
                continue
            parent = activity.emitter_id if activity.emitter_id in members else activity.room_id
            children.setdefault(parent, []).append(activity)
        stack = [(room, False)]
        while stack:
            if deadline:
                check_deadline()
            activity, expanded = stack.pop()
            if expanded:
                if (activity is room and not include_room) or (keep_root and activity.id == root_id):
                    continue
                if self._registry.contains(activity.id):
                    self._delete_one(activity)
                continue
            stack.append((activity, True))
            for child in reversed(children.get(activity.id, ())):
                stack.append((child, False))

    @long_atomic_operation('activities.delete_room', DELETE_ROOM_DEADLINE)
    def kernel_delete_room_long_atomic(self, room_id):
        """Снос комнаты: post-order по дереву детей, на каждой активности — полное событие «перед удалением»;
        вложенные комнаты — тем же обходом."""
        self._delete_room(self._activity(room_id))

    @long_atomic_operation('activities.delete_room_if_exists', DELETE_ROOM_DEADLINE)
    def kernel_delete_room_if_exists_long_atomic(self, room_id):
        """Снос комнаты, терпящий её отсутствие (ТЗ 1.15ж, пакет 2.7: X-22): проверка и снос — одна операция под
        замком, «спросить, потом снести» двумя операциями оставляло окно, в котором комнату сносил другой поток, и
        снос падал на «нет в реестре». Вернуть, была ли комната снесена этой операцией."""
        room = self.kernel_find_activity_atomic(room_id)
        if room is None:
            return False
        self._delete_room(room)
        return True

    def _delete_room(self, room):
        room_id = room.id
        if not isinstance(room, RoomActivity):
            raise RootActivityError(f'{room_id.value} — не комната')
        self._emit_before(DELETE_ROOM, lambda: ActivityDeletePayload(activity_id=room_id, kind=ROOM,
                                                                     emitter_id=room.emitter_id, room_id=room.room_id))
        self._delete_room_tree(room, include_room=True)
        self._emit_after(DELETE_ROOM, lambda: ActivityDeletePayload(activity_id=room_id, kind=ROOM,
                                                                    emitter_id=room.emitter_id, room_id=room.room_id))

    @atomic_operation('activities.delete_room_contents')
    def kernel_delete_room_contents_atomic(self, room_id):
        """Снос жильцов комнаты без корневой и без неё самой — первый шаг финала корневой у менеджера тулов (ТЗ 2.4
        часть I): жильцы умирают при живой корневой, их результаты ложатся в общую ленту раньше её ответа. Без
        дедлайна по той же причине, что и снос в `kernel_finish_activity_atomic`: финал не обрывается посередине.
        Только ядру (`KERNEL_ONLY_DOORS`); комнаты нет — ничего."""
        found, room = self._registry.try_get(room_id)
        if found:
            self._delete_room_tree(room, include_room=False, deadline=False, keep_root=True)

    async def kernel_wait_activity_gone_async(self, activity_id, quantum=None):
        """Дождаться, пока активности не станет (Правило 3): побудка — её удалением у этого менеджера, квант —
        страховка актуальности (`quantum` или квант слоя); ядро завершено — выход без ожидания."""
        wait = quantum if quantum is not None else sync_settings.current().quantum
        if not self._registry.contains(activity_id):
            return
        # Порядок — семантика: сначала встать в ждуны, потом проверить наличие. Смерть, случившаяся между этими
        # двумя шагами, уже видит запись и взводит событие; смерть до записи видна проверкой.
        loop = asyncio.get_running_loop()
        candidate = AsyncManualResetEvent(name=f'activities.death:{activity_id.value}')

        def join(found, pairs):
            # Ждуны — `id → ((цикл, событие), …)`: событие асинхронного этажа принадлежит своему циклу, ждуны из
            # другого цикла процесса (старые-13) получают своё, а не чужое.
            pairs = pairs if found else ()
            if any(owner is loop for owner, _event in pairs):
                return True, pairs
            return True, pairs + ((loop, candidate),)
        self._death_waiters.update_or_remove(activity_id, join)
        _, pairs = self._death_waiters.try_get(activity_id)
        event = next((event for owner, event in pairs or () if owner is loop), candidate)
        while self._registry.contains(activity_id):
            if not self._kernel.is_alive():
                return
            await event.try_wait_for(wait)

    # --- ленты: чтение ---

    @atomic_operation('activities.place_message')
    def kernel_place_message_atomic(self, activity_id, message):
        """Уложить сообщение в конец ленты без пары событий «добавлено» — финальное сообщение обвязки менеджера
        тулов внутри её собственной операции финала (арх 020 §2 шаг 3; событие финала — `tool_activity_finished`).
        Вернуть id сообщения."""
        activity = self._activity(activity_id)
        self._check_message(message)
        self._place(activity, message, None)
        return message.id

    @atomic_operation('activities.get_feed_length')
    def kernel_get_feed_length_atomic(self, activity_id):
        return self._activity(activity_id)._feed.length()

    @atomic_operation('activities.get_message')
    def kernel_get_message_atomic(self, activity_id, message_id):
        return self._message(self._activity(activity_id), message_id)

    @atomic_operation('activities.get_message_at')
    def kernel_get_message_at_atomic(self, activity_id, index):
        found, message = self._activity(activity_id)._feed.try_get_at(index)
        if not found:
            raise MessageNotFoundError(f'в ленте {activity_id.value} нет сообщения с индексом {index}')
        return message

    @atomic_operation('activities.set_room_shell_state')
    def kernel_set_room_shell_state_atomic(self, room_id, state):
        """Состояние оболочки процессной комнаты (`SHELL_*`; ТЗ 1.15 §1 п.28) — меняют только менеджеры комнат и
        каналов, этой дверью (ТЗ 1.15ж, пакет 4.7: X-08, старые-07). `True` — оболочка жива и состояние записано;
        `False` — её уже нет. Только ядру (`KERNEL_ONLY_DOORS`)."""
        if state not in SHELL_STATES:
            raise ValueError(f'состояние оболочки — одно из {SHELL_STATES}, получено {state!r}')
        found, shell = self._registry.try_get(room_id)
        if not found:
            return False
        if not isinstance(shell, RemoteRoomActivity):
            raise TypeError(f'{room_id}: состояние оболочки есть только у процессной комнаты, это {type(shell).__name__}')
        shell._shell_state = state
        return True

    @atomic_operation('activities.get_feed_state')
    def kernel_get_feed_state_atomic(self, activity):
        """`(поколение ленты, кортеж её сообщений)` объекта активности одним взглядом под замком — захвату кадра
        снимка (ТЗ 1.15ж, пакет 4.7: старые-07 — не приватная лента чужой сущности). Объект, а не id: активность,
        родившаяся и снятая в одном окне журнала, в реестре уже не найдётся, а её запись о рождении едет с лентой
        на момент снятия. Только ядру (`KERNEL_ONLY_DOORS`)."""
        if not isinstance(activity, Activity):
            raise TypeError(f'активность — объект Activity, получено {type(activity).__name__}')
        feed = activity._feed
        return feed.change_counter, feed.messages()

    @atomic_operation('activities.get_feed_generations')
    def kernel_get_feed_generations_atomic(self, activity_id):
        return tuple((message.id, message.change_counter) for message in self._activity(activity_id)._feed.messages())

    def kernel_get_feed_messages_non_atomic(self, activity_id, from_index=0, max_count=None):
        """Живая выборка: кортеж живых сообщений на момент; `max_count` — потолок, не точное число."""
        if not isinstance(from_index, int) or isinstance(from_index, bool) or from_index < 0:
            raise ValueError(f'from_index — целое ≥ 0, получено {from_index!r}')
        if max_count is not None and (not isinstance(max_count, int) or isinstance(max_count, bool) or max_count < 0):
            raise ValueError(f'max_count — целое ≥ 0 или None, получено {max_count!r}')
        messages = self._activity(activity_id)._feed.messages()
        return messages[from_index:] if max_count is None else messages[from_index:from_index + max_count]

    def _message_snapshot(self, message, light):
        chunks = tuple(ChunkStub(chunk.id, chunk.visible_name, chunk.size, chunk.type_hint, chunk.extension)
                       if light and isinstance(chunk, BinaryChunk) else chunk for chunk in message.chunks_non_atomic())
        return MessageSnapshot(message.id, message.author, message.time, message.meta.pairs(), chunks,
                               message.change_counter, message.is_deleted)

    def kernel_get_feed_snapshot_non_atomic(self, activity_id, from_index=0, max_count=None, light=False):
        """Снимок ленты по постулату снимков: снимки сообщений и мет; `light` — бинарные чанки заглушками."""
        activity = self._activity(activity_id)
        messages = self.kernel_get_feed_messages_non_atomic(activity_id, from_index, max_count)
        return FeedSnapshot(activity_id, activity._feed.change_counter,
                            tuple(self._message_snapshot(message, light) for message in messages))

    @staticmethod
    def _meta_key_predicate(meta_key, meta_value):
        """Предикат «ключ меты есть» (`meta_value is None`) либо «ключ равен значению» (строки — без регистра)."""
        if meta_value is None:
            return MessagePredicate(meta_key=meta_key, meta_condition=COND_EXISTS)
        return MessagePredicate(meta_key=meta_key, meta_condition=COND_EQUALS, meta_value=meta_value)

    @atomic_operation('activities.find_messages')
    def kernel_find_messages_atomic(self, activity_id, meta_key, meta_value=None, backwards=True):
        """Поиск по текущей ленте по ключу меты (и значению); задом наперёд по умолчанию."""
        found = self._ascend(activity_id, self._meta_key_predicate(meta_key, meta_value),
                             SearchOptions(stop_at_start=True, backwards=backwards), False)
        return tuple((message.id, message) for _, message in found)

    def _trajectory(self, start, options):
        return trajectory(start, options, lambda card: self._registry.try_get(card.activity_id)[1])

    def _ascend(self, start_activity_id, predicate, options, first_only):
        check_predicate(predicate)
        if not isinstance(options, SearchOptions):
            raise TypeError(f'опции поиска — SearchOptions, получено {type(options).__name__}')
        return search_ascending(
            self._trajectory(self._activity(start_activity_id), options), predicate, options,
            messages=lambda activity: activity._feed.messages(),
            snapshot=lambda message: self._message_snapshot(message, False), first_only=first_only)

    @atomic_operation('activities.find_in_lineage')
    def kernel_find_in_lineage_atomic(self, activity_id, meta_key, meta_value=None, first_only=False):
        """Как `kernel_find_messages_atomic`, но восходяще по родословной в пределах комнаты."""
        found = self._ascend(activity_id, self._meta_key_predicate(meta_key, meta_value), SearchOptions(), first_only)
        return tuple((message.id, message) for _, message in found)

    @atomic_operation('activities.resolve_binary_chunk')
    def kernel_resolve_binary_chunk_atomic(self, start_activity_id, reference):
        """Полный ID с расширением без учёта регистра. Область поиска та же, что у восходящего поиска."""
        if not isinstance(reference, str):
            raise TypeError('ссылка на бинарный чанк должна быть строкой')
        key = reference.casefold()
        found = None
        for activity in self._trajectory(self._activity(start_activity_id), SearchOptions()):
            for message in reversed(activity._feed.messages()):
                for chunk in message.chunks_non_atomic():
                    if not isinstance(chunk, BinaryChunk):
                        continue
                    if chunk.attachment_reference.casefold() != key:
                        continue
                    if found is None:
                        found = chunk
                    elif found.id != chunk.id:
                        return BinaryChunkLookup(None, ambiguous=True)
        return BinaryChunkLookup(found)

    @atomic_operation('activities.find_message_ascending')
    def kernel_find_message_ascending_atomic(self, start_activity_id, predicate, options):
        """Первое совпадение `(activity_id, сообщение)` вверх по родословной; нет — `None`."""
        found = self._ascend(start_activity_id, predicate, options, True)
        return found[0] if found else None

    @atomic_operation('activities.collect_messages_ascending')
    def kernel_collect_messages_ascending_atomic(self, start_activity_id, predicate, options):
        return tuple(self._ascend(start_activity_id, predicate, options, False))

    def kernel_find_messages_iterative_non_atomic(self, activity_id, predicate, batch=ITERATIVE_BATCH, limit=None):
        """Итеративный поиск порциями без замка ядра; из-под замка и из синхронного обработчика — гейт З-10."""
        assert_allowed_here(GATE_ITERATIVE_SEARCH)
        predicate = check_predicate(predicate)
        if not isinstance(batch, int) or isinstance(batch, bool) or batch < 1:
            raise ValueError(f'порция — целое ≥ 1, получено {batch!r}')
        out = []
        index = 0
        while True:
            portion = self.kernel_get_feed_messages_non_atomic(activity_id, index, batch)
            if not portion:
                return tuple(out)
            for message in portion:
                if predicate.matches(message):
                    out.append((message.id, message))
                    if limit is not None and len(out) >= limit:
                        return tuple(out)
            index += len(portion)

    # --- ленты: мутации ---

    def _add(self, pair, activity_id, message, index, anchor=None, *, keep_time=False, author=None):
        activity = self._activity(activity_id)
        if author is None:
            self._check_new_message(message)
        if anchor is not None:
            position = activity._feed.index_of(anchor)
            if position is None:
                raise MessageNotFoundError(f'якорного сообщения {anchor.value} в ленте {activity_id.value} нет')
            index = position + 1
        elif index is not None:
            length = activity._feed.length()
            if not isinstance(index, int) or isinstance(index, bool) or index < 0 or index > length:
                raise FeedRangeError(f'индекс {index!r} вне ленты {activity_id.value} длиной {length}')
        position = index if index is not None else activity._feed.length()
        self._emit_before(pair, lambda: MessagePayload(activity_id=activity_id, message_id=message.id, message=message,
                                                       position=position))
        self._place(activity, message, index, keep_time=keep_time, author=author)
        self._emit_after(pair, lambda: MessagePayload(activity_id=activity_id, message_id=message.id, message=message,
                                                      position=position, anchor_id=self._id_before(activity, position)))
        return message.id

    @staticmethod
    def _id_before(activity, position):
        """Id сообщения перед позицией `position` ленты (`None` — позиция первая): якорь для зеркала."""
        if position <= 0:
            return None
        found, message = activity._feed.try_get_at(position - 1)
        return message.id if found else None

    @atomic_operation('activities.add_message')
    def kernel_add_message_atomic(self, activity_id, message):
        return self._add(ADD, activity_id, message, None)

    @atomic_operation('activities.add_universe_message')
    def kernel_add_universe_message_atomic(self, activity_id, message):
        """В конец ленты от служебного автора `universe` (канон v26.97: арх 010 §7, 040 §3.1) — для сообщений, у
        которых нет и не может быть автора-активности; события и проверки — как у `kernel_add_message_atomic`, своя
        пара событий. Сообщение приходит без автора: автора ставит дверь, никто другой."""
        self._check_message(message)
        if message.author is not None:
            raise ValueError(f'сообщение {message.id.value} уже с автором {message.author!r}: автора universe ставит '
                             f'дверь, сообщение приходит без автора')
        return self._add(ADD_UNIVERSE, activity_id, message, None, author=ServiceAuthor.UNIVERSE)

    @atomic_operation('activities.add_message_if_absent')
    def kernel_add_message_if_absent_atomic(self, activity_id, message):
        """Добавить сообщение в конец ленты, если сообщения с таким id в ней нет (ТЗ 1.14 §1 п.13): общий кирпич
        перекачек лент процессных комнат — по обе стороны канала и после восстановления из снимка («сверка по id
        навсегда», 090 §6). `True` — добавлено (с парой событий этой операции); `False` — уже есть, тишина. Время
        сообщения, если оно есть, сохраняется: у зеркала время ребёнка — порядок ленты ребёнка истина (ТЗ 1.15ж,
        пакет 6.24; вердикт 8.1)."""
        activity = self._activity(activity_id)
        if activity._feed.index_of(message.id) is not None:
            return False
        self._add(ADD_IF_ABSENT, activity_id, message, None, keep_time=True)
        return True

    @atomic_operation('activities.insert_message_after')
    def kernel_insert_message_after_atomic(self, activity_id, anchor_message_id, message):
        return self._add(INSERT_AFTER, activity_id, message, None, anchor=anchor_message_id)

    @atomic_operation('activities.insert_message_at')
    def kernel_insert_message_at_atomic(self, activity_id, index, message):
        return self._add(INSERT_AT, activity_id, message, index)

    @atomic_operation('activities.cas_add_message')
    def kernel_cas_add_message_atomic(self, expected_generation, activity_id, message):
        """Добавить в конец, если поколение ленты не менялось → `CasOutcome` (результат — id сообщения)."""
        feed = self._activity(activity_id)._feed
        return self._cas(feed, expected_generation, lambda: self._add(CAS_ADD, activity_id, message, None))

    @atomic_operation('activities.cas_insert_message_after')
    def kernel_cas_insert_message_after_atomic(self, expected_generation, activity_id, anchor_message_id, message):
        feed = self._activity(activity_id)._feed
        return self._cas(feed, expected_generation,
                         lambda: self._add(CAS_INSERT_AFTER, activity_id, message, None, anchor=anchor_message_id))

    @atomic_operation('activities.cas_insert_message_at')
    def kernel_cas_insert_message_at_atomic(self, expected_generation, activity_id, index, message):
        feed = self._activity(activity_id)._feed
        return self._cas(feed, expected_generation, lambda: self._add(CAS_INSERT_AT, activity_id, message, index))

    @atomic_operation('activities.add_multi_messages')
    def kernel_add_multi_messages_atomic(self, pairs):
        """Несколько сообщений в несколько лент за одну операцию: либо все, либо ни одной; один повод на пачку."""
        items = tuple(pairs)
        prepared = []
        for pair in items:
            if not isinstance(pair, tuple) or len(pair) != 2:
                raise TypeError(f'элемент пачки — кортеж (activity_id, message), получено {pair!r}')
            activity_id, message = pair
            prepared.append((self._activity(activity_id), self._check_new_message(message)))
        if len({id(message) for _, message in prepared}) != len(prepared):
            raise ValueError('одно сообщение дважды в пачке')
        self._emit_before(ADD_MULTI, lambda: MessagesPayload(items=items))
        ids = []
        for activity, message in prepared:
            self._place(activity, message, None)
            ids.append(message.id)
        ids = tuple(ids)
        self._emit_after(ADD_MULTI, lambda: MessagesPayload(items=items, message_ids=ids))
        return ids

    @atomic_operation('activities.remove_message')
    def kernel_remove_message_atomic(self, activity_id, message_id):
        activity = self._activity(activity_id)
        self._remove_message(REMOVE, activity, self._message(activity, message_id))

    @atomic_operation('activities.cas_remove_message')
    def kernel_cas_remove_message_atomic(self, expected_generation, activity_id, message_id):
        """Удалить сообщение, если поколение ЛЕНТЫ не менялось → `CasOutcome`."""
        activity = self._activity(activity_id)
        message = self._message(activity, message_id)
        return self._cas(activity._feed, expected_generation, lambda: self._remove_message(CAS_REMOVE, activity, message))

    @atomic_operation('activities.cas_remove_unchanged_message')
    def kernel_cas_remove_unchanged_message_atomic(self, expected_generation, activity_id, message_id):
        """Удалить сообщение, если поколение САМОГО СООБЩЕНИЯ не менялось → `CasOutcome`. Дверь живого сообщения
        (`message.cas_remove_atomic`); двери контекста модуля у неё нет (вердикт В3)."""
        activity = self._activity(activity_id)
        message = self._message(activity, message_id)
        return self._cas(message, expected_generation,
                         lambda: self._remove_message(CAS_REMOVE_UNCHANGED, activity, message))

    def _remove_message(self, pair, activity, message):
        activity_id, message_id = activity.id, message.id
        self._emit_before(pair, lambda: MessagePayload(activity_id=activity_id, message_id=message_id, message=message))
        self._take_out(activity, message_id)
        self._mutations.increment()
        self._emit_after(pair, lambda: MessagePayload(activity_id=activity_id, message_id=message_id, message=message))

    def _change(self, pair, activity, message, description, apply, *, data=True, meta=False, append=False,
                extend=None, meta_changes=None):
        """Изменение сообщения: события «перед/после» с флагами, между ними — `apply()` (внутренний код ядра).
        `description` — текст либо вызываемое: вычисляется только при сборке нагрузки (есть подписчики), чтобы
        описание не рождало побочных эффектов вроде ленивого идентификатора чанка (второе ревью, R-09).
        `append` — изменение есть добавка чанка в конец: журнал снимков запоминает число чанков до неё (1.15б);
        `extend` — `(позиция, прежняя длина текста)`: дописан хвост текстового чанка (склейка; 1.15г)."""
        def payload():
            change = description() if callable(description) else description
            return MessageChangePayload(activity_id=activity.id, message_id=message.id, message=message,
                                        data_changed=data, meta_changed=meta, change=change,
                                        meta_changes=tuple(meta_changes) if meta_changes else ())
        self._emit_before(pair, payload)
        hooks = self._snapshot_hooks
        before = message.chunk_count_non_atomic() if hooks is not None and append else None
        chunks_before = message.chunks_non_atomic()
        result = apply()
        chunks_after = message.chunks_non_atomic()
        if chunks_after != chunks_before:
            self._place_chunks(activity.id, message.id, chunks_after, chunks_before)
            activity._feed._count_names(_name_deltas(chunks_after, chunks_before))
        self._mutations.increment()
        if hooks is not None:
            hooks.note_message_changed(*self._feed_address(activity), message, before, meta, extend)
        self._emit_after(pair, payload)
        return result

    @atomic_operation('activities.change_message_meta')
    def kernel_change_message_meta_atomic(self, activity_id, message_id, mutation):
        """Мутация меты сообщения в ленте (дверь привязки `Meta`): пара событий изменения с `meta_changed=True`."""
        if not isinstance(mutation, MetaMutation):
            raise TypeError('мутация меты — MetaMutation')
        found, activity = self._registry.try_get(activity_id)
        message = activity._feed.try_get(message_id)[1] if found else None
        if message is None:
            # Ленты или сообщения уже нет (удалено между вызовом и замком) — отказ вызывающему, правка не применена.
            raise MessageNotFoundError(f'сообщения {message_id.value} в ленте {activity_id.value} больше нет')
        return self._change_message_meta(CHANGE_META, activity, message, mutation)

    @atomic_operation('activities.cas_change_message_meta')
    def kernel_cas_change_message_meta_atomic(self, expected_generation, activity_id, message_id, mutation):
        """Мутация меты сообщения в ленте, если поколение сообщения не менялось → `CasOutcome` (вердикт В4 (а)): сверка
        поколения и та же механика меты — мутация применяется как у обычной двери, в том числе её `compare_exchange`
        (решение по значению ключа остаётся за метой)."""
        if not isinstance(mutation, MetaMutation):
            raise TypeError('мутация меты — MetaMutation')
        activity = self._activity(activity_id)
        message = self._message(activity, message_id)
        return self._cas(message, expected_generation,
                         lambda: self._change_message_meta(CAS_CHANGE_META, activity, message, mutation))

    def _change_message_meta(self, pair, activity, message, mutation):
        changes = []
        return self._change(pair, activity, message, mutation.description,
                            lambda: message.meta.apply_to_store(mutation, changes), data=False, meta=True,
                            meta_changes=changes)

    @atomic_operation('activities.append_chunk')
    def kernel_append_chunk_atomic(self, activity_id, message_id, chunk, *, concatenate=False):
        """Добавить чанк в конец сообщения. `concatenate=True` (по умолчанию выключено; вердикт к отчёту 1.15б,
        вопрос 3): текстовый чанк, продолжающий последний текстовый (`concatenate_text_chunks`), вливается в него —
        последний чанк заменяется склейкой; для журнала снимков это изменение конечного вида, не добавка."""
        activity = self._activity(activity_id)
        self._append_chunk(APPEND_CHUNK, activity, self._message(activity, message_id), chunk, concatenate)

    @atomic_operation('activities.cas_append_chunk')
    def kernel_cas_append_chunk_atomic(self, expected_generation, activity_id, message_id, chunk, *, concatenate=False):
        """Добавить чанк в конец, если поколение сообщения не менялось → `CasOutcome`."""
        activity = self._activity(activity_id)
        message = self._message(activity, message_id)
        return self._cas(message, expected_generation, lambda: self._append_chunk(CAS_APPEND_CHUNK, activity, message, chunk, concatenate))

    def _append_chunk(self, pair, activity, message, chunk, concatenate):
        if not isinstance(chunk, Chunk):
            raise TypeError(f'чанк — TextChunk/BinaryChunk, получено {type(chunk).__name__}')
        chunks = message.chunks_non_atomic() if concatenate else ()
        merged = concatenate_text_chunks(chunks[-1:] + (chunk,)) if chunks else ()
        if len(merged) == 1:
            def apply():
                message._replace_chunk_at(len(chunks) - 1, self._unique_chunk(
                    activity._feed, merged[0], _NameClaims(activity._feed, chunks[-1:])))
                message.notify_change()
            self._change(pair, activity, message, lambda: f'append chunk {chunk.visible_name} (concatenated)', apply,
                         extend=(len(chunks) - 1, len(chunks[-1].text)))
            return

        def apply():
            message._append_chunk(self._unique_chunk(activity._feed, chunk))
        self._change(pair, activity, message, lambda: f'append chunk {chunk.visible_name}', apply, append=True)

    @atomic_operation('activities.concatenate_text_chunks')
    def kernel_concatenate_text_chunks_atomic(self, activity_id, message_id):
        """Склеить соседние текстовые чанки сообщения в ленте (`concatenate_text_chunks`); вернуть число ушедших
        чанков; склеивать нечего — ноль без события и без мутации."""
        activity = self._activity(activity_id)
        return self._concatenate_text_chunks(CONCATENATE, activity, self._message(activity, message_id))

    @atomic_operation('activities.cas_concatenate_text_chunks')
    def kernel_cas_concatenate_text_chunks_atomic(self, expected_generation, activity_id, message_id):
        """Склеить соседние текстовые чанки, если поколение сообщения не менялось → `CasOutcome`."""
        activity = self._activity(activity_id)
        message = self._message(activity, message_id)
        return self._cas(message, expected_generation, lambda: self._concatenate_text_chunks(CAS_CONCATENATE, activity, message))

    def _concatenate_text_chunks(self, pair, activity, message):
        chunks = message.chunks_non_atomic()
        merged = concatenate_text_chunks(chunks)
        gone = len(chunks) - len(merged)
        if gone == 0:
            return 0

        def apply():
            claims = _NameClaims(activity._feed, chunks)
            message._replace_chunks(tuple(self._unique_chunk(activity._feed, chunk, claims) for chunk in merged))
            return gone
        return self._change(pair, activity, message, f'concatenate text chunks (-{gone})', apply)

    @atomic_operation('activities.insert_chunk_at')
    def kernel_insert_chunk_at_atomic(self, activity_id, message_id, index, chunk):
        activity = self._activity(activity_id)
        self._insert_chunk_at(INSERT_CHUNK, activity, self._message(activity, message_id), index, chunk)

    @atomic_operation('activities.cas_insert_chunk_at')
    def kernel_cas_insert_chunk_at_atomic(self, expected_generation, activity_id, message_id, index, chunk):
        """Вставить чанк по индексу, если поколение сообщения не менялось → `CasOutcome`."""
        activity = self._activity(activity_id)
        message = self._message(activity, message_id)
        return self._cas(message, expected_generation, lambda: self._insert_chunk_at(CAS_INSERT_CHUNK, activity, message, index, chunk))

    def _insert_chunk_at(self, pair, activity, message, index, chunk):
        message_id = message.id
        if not isinstance(chunk, Chunk):
            raise TypeError(f'чанк — TextChunk/BinaryChunk, получено {type(chunk).__name__}')
        if not isinstance(index, int) or isinstance(index, bool) or index < 0 or index > message.chunk_count_non_atomic():
            raise FeedRangeError(f'индекс чанка {index!r} вне сообщения {message_id.value}')

        def apply():
            message._insert_chunk(index, self._unique_chunk(activity._feed, chunk))
        self._change(pair, activity, message, f'insert chunk at {index}', apply)

    @atomic_operation('activities.remove_chunk')
    def kernel_remove_chunk_atomic(self, activity_id, message_id, index):
        activity = self._activity(activity_id)
        return self._remove_chunk(REMOVE_CHUNK, activity, self._message(activity, message_id), index)

    @atomic_operation('activities.cas_remove_chunk')
    def kernel_cas_remove_chunk_atomic(self, expected_generation, activity_id, message_id, index):
        """Удалить чанк по индексу, если поколение сообщения не менялось → `CasOutcome`."""
        activity = self._activity(activity_id)
        message = self._message(activity, message_id)
        return self._cas(message, expected_generation, lambda: self._remove_chunk(CAS_REMOVE_CHUNK, activity, message, index))

    def _remove_chunk(self, pair, activity, message, index):
        message_id = message.id
        if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < message.chunk_count_non_atomic():
            raise FeedRangeError(f'индекс чанка {index!r} вне сообщения {message_id.value}')
        return self._change(pair, activity, message, f'remove chunk at {index}', lambda: message._remove_chunk(index))

    def _find_chunk(self, activity, chunk_id):
        """Чанк по id в разрешённой области: лента активности + ленты живых предков в комнате (правило М-7)."""
        for candidate in self._trajectory(activity, SearchOptions()):
            for message in candidate._feed.messages():
                for chunk in message.chunks_non_atomic():
                    if chunk.identifier_generated and chunk.id == chunk_id:
                        return chunk
        raise ChunkNotFoundError(f'чанк {chunk_id.value} не найден в ленте {activity.id.value} и родословной комнаты')

    @atomic_operation('activities.attach_chunk_by_id')
    def kernel_attach_chunk_by_id_atomic(self, activity_id, message_id, chunk_id, position=None):
        """Вставка существующего чанка по ссылке: байты не копируются; коллизия хвоста → чанк-копия по ссылке."""
        activity = self._activity(activity_id)
        return self._attach_chunk_by_id(ATTACH_CHUNK, activity, self._message(activity, message_id), chunk_id, position)

    @atomic_operation('activities.cas_attach_chunk_by_id')
    def kernel_cas_attach_chunk_by_id_atomic(self, expected_generation, activity_id, message_id, chunk_id, position=None):
        """Вставить существующий чанк по ссылке, если поколение сообщения не менялось → `CasOutcome`."""
        activity = self._activity(activity_id)
        message = self._message(activity, message_id)
        return self._cas(message, expected_generation, lambda: self._attach_chunk_by_id(CAS_ATTACH_CHUNK, activity, message, chunk_id, position))

    def _attach_chunk_by_id(self, pair, activity, message, chunk_id, position):
        message_id = message.id
        if not isinstance(chunk_id, ChunkId):
            raise ChunkNotFoundError(f'идентификатор чанка — ChunkId, получено {chunk_id!r}')
        chunk = self._find_chunk(activity, chunk_id)
        if position is not None and (not isinstance(position, int) or isinstance(position, bool)
                                     or not 0 <= position <= message.chunk_count_non_atomic()):
            raise FeedRangeError(f'позиция {position!r} вне сообщения {message_id.value}')

        def apply():
            name = _name_of(chunk)
            placed = chunk
            if name is not None:
                already = any(existing is chunk for existing in message.chunks_non_atomic())
                if (not already and activity._feed.name_holders(name)
                        and not self._tail_belongs_here(activity._feed, chunk)):
                    placed = self._unique_chunk(activity._feed, chunk)
            if position is None:
                message._append_chunk(placed)
            else:
                message._insert_chunk(position, placed)
            return placed.id
        return self._change(pair, activity, message, f'attach chunk {chunk_id.value}', apply)

    @staticmethod
    def _tail_belongs_here(feed, chunk):
        """Хвост занят этим же чанком в этой ленте (разделение по ссылке внутри ленты — не коллизия)."""
        for message in feed.messages():
            for existing in message.chunks_non_atomic():
                if existing is chunk:
                    return True
        return False

    def _merge_meta(self, target, source_meta, mode, owner):
        """Слияние меты при замене содержимого (арх 040 §3.1): истина — действующая мета по id; трогаются только
        ключи, на которые у вызывающего есть право записи; чужие остаются как есть в любом режиме."""
        if mode == KEEP_META:
            return MetaMergeReport()
        writable, invisible, current, collisions = self._merge_plan(target, source_meta, owner)
        replaced, kept = [], []
        if mode == REPLACE_ALL:
            target.apply_raw(MetaMutation(OP_REPLACE_OWN, None, None, owner, pairs=tuple(writable)))
            replaced = [key.name for key, value in writable if key.full in current and current[key.full] != value]
            return MetaMergeReport(tuple(replaced), (), invisible)
        if mode == PUBLIC_REPLACE_REST_MERGE:
            publics = tuple((key, value) for key, value in writable if key.area == AREA_GLOBAL)
            target.apply_raw(MetaMutation(OP_REPLACE_OWN, AREA_GLOBAL, None, owner, pairs=publics))
            for key, value in writable:
                if key.area != AREA_GLOBAL:
                    target.apply_raw(MetaMutation(OP_SET, key.area, key.name, owner, value=value))
            replaced = [key.name for key, value in writable if key.full in current and current[key.full] != value]
            return MetaMergeReport(tuple(replaced), (), invisible)
        if mode == MERGE_STRICT and collisions:
            self._refuse_strict(collisions)
        for key, value in writable:
            collided = key.full in current and current[key.full] != value
            if collided and mode == MERGE_KEEP:
                kept.append(key.name)
                continue
            if collided:
                replaced.append(key.name)
            target.apply_raw(MetaMutation(OP_SET, key.area, key.name, owner, value=value))
        if collisions and mode in (MERGE_OVERWRITE, MERGE_KEEP):
            self._notify(SEVERITY_WARNING, 'activities.meta_merge_collision',
                         f'слияние меты ({mode}) владельца «{owner}»: коллизии по ключам '
                         f'{", ".join(key.name for key, _ in collisions)} — '
                         f'{"заменены" if mode == MERGE_OVERWRITE else "оставлены старые"}')
        return MetaMergeReport(tuple(replaced), tuple(kept), invisible)

    @atomic_operation('activities.replace_message_content')
    def kernel_replace_message_content_atomic(self, activity_id, message_id, source_message, meta_mode):
        """Заменить содержимое (чанки) существующего сообщения; автор и id сохраняются; мета — по обязательному режиму."""
        activity = self._activity(activity_id)
        return self._replace_message_content(REPLACE_CONTENT, activity, self._message(activity, message_id),
                                             source_message, meta_mode)

    @atomic_operation('activities.cas_replace_message_content')
    def kernel_cas_replace_message_content_atomic(self, expected_generation, activity_id, message_id, source_message, meta_mode):
        """Заменить содержимое сообщения, если поколение сообщения не менялось → `CasOutcome`."""
        activity = self._activity(activity_id)
        message = self._message(activity, message_id)
        return self._cas(message, expected_generation, lambda: self._replace_message_content(CAS_REPLACE_CONTENT, activity, message, source_message, meta_mode))

    def _replace_message_content(self, pair, activity, message, source_message, meta_mode):
        if not isinstance(meta_mode, str) or meta_mode not in META_MODES:
            raise MetaModeError(f'режим меты — один из {META_MODES}, получено {meta_mode!r} (callable-режима нет)')
        if not isinstance(source_message, Message):
            raise TypeError(f'источник — Message, получено {type(source_message).__name__}')
        owner = _identity()

        def apply():
            claims = _NameClaims(activity._feed, message.chunks_non_atomic())
            chunks = tuple(self._unique_chunk(activity._feed, chunk, claims)
                           for chunk in source_message.chunks_non_atomic())
            message._replace_chunks(chunks)
            return self._merge_meta(message.meta, source_message.meta, meta_mode, owner)
        if meta_mode == MERGE_STRICT:
            # Строгий режим отказывает ДО изменений: проверка коллизий без записи.
            self._merge_meta_dry_run(message.meta, source_message.meta, owner)
        self._refuse_held(message.meta, source_message.meta, meta_mode, owner)
        return self._change(pair, activity, message, f'replace content ({meta_mode})', apply,
                            data=True, meta=meta_mode != KEEP_META)

    @atomic_operation('activities.compare_exchange_message_content')
    def kernel_compare_exchange_message_content_atomic(self, activity_id, message_id, new_chunks, comparand_chunks, *,
                                                       comparison=None):
        """Заменить чанки сообщения на `new_chunks`, если текущие равны образцу по `comparison` → `(заменено,
        прежние_чанки)`; не равны — ничего не меняется, событий нет (ТЗ `TZ_kernel_message_compare_exchange`).
        `comparison=None` — `CONTENT_COMPARISON` (всё, кроме тождества)."""
        exchanged, chunks, _meta = self._exchange_content(COMPARE_EXCHANGE_CONTENT, activity_id, message_id, new_chunks,
                                                          comparand_chunks, None, None, comparison)
        return exchanged, chunks

    @atomic_operation('activities.compare_exchange_message_content_and_meta')
    def kernel_compare_exchange_message_content_and_meta_atomic(self, activity_id, message_id, new_chunks,
                                                                comparand_chunks, new_meta, comparand_meta, *,
                                                                comparison=None):
        """Равны образцу и чанки, и мета — заменить и то, и другое одной операцией → `(заменено, прежние_чанки,
        прежняя_мета)`. Мета — тройки `(область, ключ, значение)` того, что вызывающий вправе писать (глобальное, своё
        полулокальное и локальное); чужое закрытое не сравнивается и остаётся как было."""
        return self._exchange_content(COMPARE_EXCHANGE_CONTENT_META, activity_id, message_id, new_chunks,
                                      comparand_chunks, new_meta, comparand_meta, comparison)

    @atomic_operation('activities.exchange_message_content')
    def kernel_exchange_message_content_atomic(self, activity_id, message_id, new_chunks):
        """Заменить чанки сообщения безусловно → прежние чанки."""
        return self._exchange_content(EXCHANGE_CONTENT, activity_id, message_id, new_chunks, None, None, None,
                                      CONTENT_COMPARISON)[1]

    @atomic_operation('activities.exchange_message_content_and_meta')
    def kernel_exchange_message_content_and_meta_atomic(self, activity_id, message_id, new_chunks, new_meta):
        """Заменить безусловно чанки и мету, которую вызывающий вправе писать → `(прежние_чанки, прежняя_мета)`."""
        return self._exchange_content(EXCHANGE_CONTENT_META, activity_id, message_id, new_chunks, None, new_meta, None,
                                      CONTENT_COMPARISON)[1:]

    def _exchange_content(self, pair, activity_id, message_id, new_chunks, comparand_chunks, new_meta, comparand_meta,
                          comparison):
        """Общее тело четырёх дверей: сравнение с образцом (если он дан) и замена одной операцией `_change`."""
        if comparison is None:
            comparison = CONTENT_COMPARISON
        if not isinstance(comparison, ContentComparison):
            raise TypeError(f'сравнение — ContentComparison, получено {type(comparison).__name__}')
        activity = self._activity(activity_id)
        message = self._message(activity, message_id)
        new_chunks = self._chunks_argument(new_chunks, 'новые чанки')
        owner = _identity()
        source_meta = self._detached_meta(new_meta, 'новая мета') if new_meta is not None else None
        previous_chunks = message.chunks_non_atomic()
        previous_meta = _writable_triples(message.meta, owner)
        if comparand_chunks is not None:
            comparand_chunks = self._chunks_argument(comparand_chunks, 'образец чанков')
            equal = chunks_equal(previous_chunks, comparand_chunks, comparison)
            if equal and comparand_meta is not None:
                expected = _writable_triples(self._detached_meta(comparand_meta, 'образец меты'), owner)
                equal = _triples_equal(previous_meta, expected)
            if not equal:
                return False, previous_chunks, previous_meta

        def apply():
            claims = _NameClaims(activity._feed, previous_chunks)
            chunks = tuple(self._unique_chunk(activity._feed, chunk, claims) for chunk in new_chunks)
            message._replace_chunks(chunks)
            if source_meta is not None:
                return self._merge_meta(message.meta, source_meta, REPLACE_ALL, owner)
            return None
        if source_meta is not None:
            self._refuse_held(message.meta, source_meta, REPLACE_ALL, owner)
        self._change(pair, activity, message, pair[0].removeprefix('before_kernel_'), apply, data=True,
                     meta=source_meta is not None)
        return True, previous_chunks, previous_meta

    @staticmethod
    def _chunks_argument(chunks, what):
        if not isinstance(chunks, (tuple, list)):
            raise TypeError(f'{what} — кортеж чанков, получено {type(chunks).__name__}')
        for chunk in chunks:
            if not isinstance(chunk, Chunk):
                raise TypeError(f'{what}: чанк — TextChunk/BinaryChunk, получено {type(chunk).__name__}')
        return tuple(chunks)

    @staticmethod
    def _detached_meta(triples, what):
        """Тройки `(область, ключ, значение)` → словарь вне сущностей с владельцем-вызывающим (проверка имён и
        значений — обычной записью словаря; чужого владельца так не положить)."""
        if not isinstance(triples, (tuple, list)):
            raise TypeError(f'{what} — кортеж троек (область, ключ, значение), получено {type(triples).__name__}')
        meta = Meta(DOOR_DETACHED)
        for item in triples:
            if not isinstance(item, tuple) or len(item) != 3:
                raise TypeError(f'{what}: элемент — тройка (область, ключ, значение), получено {item!r}')
            meta.set(*item)
        return meta

    @staticmethod
    def _merge_plan(target, source_meta, owner):
        """Отбор для слияния меты без записи: `(writable, invisible, current, collisions)` — пары источника, на
        которые у `owner` есть право записи; число чужих; действующая мета по полному имени; коллизии значений."""
        writable, invisible = [], 0
        for key, value in source_meta.all_value_pairs_raw():
            if key.area == AREA_GLOBAL or key.owner == owner:
                writable.append((key, value))
            else:
                invisible += 1
        current = {key.full: value for key, value in target.all_value_pairs_raw()}
        collisions = [(key, value) for key, value in writable if key.full in current and current[key.full] != value]
        return writable, invisible, current, collisions

    @staticmethod
    def _refuse_strict(collisions):
        names = ', '.join(key.name for key, _ in collisions)
        raise MetaModeError(f'строгое слияние меты: коллизии по ключам {names} — операция не выполнена')

    def _refuse_held(self, target, source_meta, mode, owner):
        """До любых правок операции (чанки меняются раньше меты): ключ, который слияние перепишет или снимет, держат
        живые скоупы — `MetaScopeHeldError` целиком (решение архитектора 28.10). Хранилище меты откажет и само — эта
        проверка нужна, чтобы отказ не застал чанки уже заменёнными."""
        if mode == KEEP_META:
            return
        held = {key.full: key for key in target.held_keys_raw()}
        if not held:
            return
        writable, _invisible, current, collisions = self._merge_plan(target, source_meta, owner)
        touched = {key.full for key, _ in writable}
        if mode == MERGE_KEEP:
            touched -= {key.full for key, _ in collisions}
        if mode in (REPLACE_ALL, PUBLIC_REPLACE_REST_MERGE):
            touched |= {full for full, key in held.items()
                        if (key.area == AREA_GLOBAL or key.owner == owner)
                        and (mode == REPLACE_ALL or key.area == AREA_GLOBAL)}
        names = sorted(held[full].name for full in touched if full in held)
        if names:
            raise MetaScopeHeldError(f'замена содержимого ({mode}) переписала бы ключи меты {names}, которые держат '
                                     f'живые скоупы: операция не выполнена — чужая защита пропала бы посреди скоупа '
                                     f'(арх 011 §4)')

    def _merge_meta_dry_run(self, target, source_meta, owner):
        collisions = self._merge_plan(target, source_meta, owner)[3]
        if collisions:
            self._refuse_strict(collisions)

    @atomic_operation('activities.replace_or_add_message')
    def kernel_replace_or_add_message_atomic(self, activity_id, message_id_or_none, message):
        """«Заменить или добавить» (концепт 020): есть сообщение с таким id → его содержимое и мета заменяются
        (id и автор сохраняются); нет → сообщение добавляется в конец."""
        activity = self._activity(activity_id)
        self._check_new_message(message)
        existing = None
        if message_id_or_none is not None and isinstance(message_id_or_none, MessageId):
            existing = activity._feed.try_get(message_id_or_none)[1]
        if existing is None:
            return self._add(REPLACE_OR_ADD, activity_id, message, None)
        owner = _identity()
        self._refuse_held(existing.meta, message.meta, MERGE_SILENT, owner)

        def apply():
            claims = _NameClaims(activity._feed, existing.chunks_non_atomic())
            existing._replace_chunks(tuple(self._unique_chunk(activity._feed, chunk, claims)
                                           for chunk in message.chunks_non_atomic()))
            self._merge_meta(existing.meta, message.meta, MERGE_SILENT, owner)
            return existing.id
        return self._change(REPLACE_OR_ADD, activity, existing, 'replace or add', apply, data=True, meta=True)

    def _replace_span(self, pair, activity, start, count, new_messages):
        """Общее ядро замен диапазона: удалить `count` сообщений с позиции `start`, вставить новые туда же."""
        new_messages = tuple(self._check_new_message(message) for message in new_messages)
        old = activity._feed.messages()[start:start + count]
        old_ids = tuple(message.id for message in old)
        self._emit_before(pair, lambda: MessagesPayload(activity_id=activity.id, items=tuple((activity.id, m) for m in new_messages),
                                                        message_ids=old_ids))
        for message in old:
            self._take_out(activity, message.id)
        for offset, message in enumerate(new_messages):
            self._place(activity, message, start + offset)
        new_ids = tuple(message.id for message in new_messages)
        self._mutations.increment()
        self._emit_after(pair, lambda: MessagesPayload(activity_id=activity.id, items=tuple((activity.id, m) for m in new_messages),
                                                       message_ids=new_ids, removed_ids=old_ids,
                                                       anchor_id=self._id_before(activity, start)))
        return new_ids

    @atomic_operation('activities.replace_mirror_feed')
    def kernel_replace_mirror_feed_atomic(self, room_id, messages):
        """Лента-зеркало оболочки удалённой комнаты целиком заменяется сообщениями из снимка, который её ребёнок
        применил (вердикт 1(в) разбора bootstrap; записка `design_bootstrap_and_run.md` §3): время сообщений из записи
        сохраняется; одна пара событий замены — не «добавлено», поэтому ни одна проекция ленты её не повторяет. Только
        ядру (подсистема снимков), только оболочке — у локальной комнаты лента своя, не зеркало. Вернуть новые id."""
        activity = self._activity(room_id)
        if not isinstance(activity, RemoteRoomActivity):
            raise ActivityParamsError(f'{room_id.value} — не оболочка удалённой комнаты: заменять зеркалом нечего')
        messages = tuple(self._check_message(message) for message in messages)
        old_ids = tuple(message.id for message in activity._feed.messages())
        self._emit_before(REPLACE_MIRROR, lambda: MessagesPayload(activity_id=activity.id, message_ids=old_ids,
                                                                  items=tuple((activity.id, m) for m in messages)))
        for message_id in old_ids:
            self._take_out(activity, message_id)
        for message in messages:
            self._place(activity, message, None, keep_time=True)
        new_ids = tuple(message.id for message in messages)
        self._mutations.increment()
        self._emit_after(REPLACE_MIRROR, lambda: MessagesPayload(activity_id=activity.id, message_ids=new_ids,
                                                                 items=tuple((activity.id, m) for m in messages)))
        return new_ids

    @atomic_operation('activities.replace_feed_range')
    def kernel_replace_feed_range_atomic(self, activity_id, from_message_id, to_message_id, new_messages):
        """Замена диапазона по якорным id включительно; якорь исчез или порядок обратный — отказ целиком. Элемент
        `new_messages` — новое сообщение, id сообщения куска, которое остаётся живым на своём месте (сохраняемое), либо
        пара `(id, чанки)` — сохраняемое с новыми чанками (мета и автор прежние): убираются только остальные, новые
        встают между сохранёнными в порядке списка."""
        return self._replace_range(REPLACE_RANGE, self._activity(activity_id), from_message_id, to_message_id,
                                   new_messages)

    @atomic_operation('activities.cas_replace_feed_range')
    def kernel_cas_replace_feed_range_atomic(self, expected_generation, activity_id, from_message_id, to_message_id,
                                             new_messages):
        activity = self._activity(activity_id)
        return self._cas(activity._feed, expected_generation,
                         lambda: self._replace_range(CAS_REPLACE_RANGE, activity, from_message_id, to_message_id,
                                                     new_messages))

    def _replace_range(self, pair, activity, from_message_id, to_message_id, new_messages):
        activity_id = activity.id
        start = activity._feed.index_of(from_message_id)
        end = activity._feed.index_of(to_message_id)
        if start is None or end is None:
            missing = from_message_id if start is None else to_message_id
            raise FeedRangeError(f'якорь {missing.value} исчез из ленты {activity_id.value}: замена диапазона отвергнута')
        if end < start:
            raise FeedRangeError(f'якоря диапазона в обратном порядке: {from_message_id.value} после {to_message_id.value}')
        layout = tuple(new_messages)
        if any(isinstance(item, (MessageId, tuple)) for item in layout):
            return self._replace_span_keeping(pair, activity, start, end - start + 1, layout)
        return self._replace_span(pair, activity, start, end - start + 1, layout)

    def _replace_span_keeping(self, pair, activity, start, count, layout):
        """Замена куска с сохранёнными (ТЗ `module_compress`, Я1 и Я1-бис; решения архитектора 27.10): `layout` —
        порядок результата, элемент — новое сообщение, id сообщения куска (остаётся тем же живым объектом на своём
        месте) или пара `(id, чанки)` — сохраняемое с новыми чанками: автор, id и мета прежние, меняется только
        содержимое. Убираются только прочие сообщения куска; новые встают между сохранёнными в порядке раскладки. Id,
        которого в куске нет (законно удалён или перенесён), пропускается вместе с его чанками; сохраняемые в куске в
        другом порядке, чем в раскладке, — отказ. Одна пара событий той же замены куска; правки сохраняемых — в нагрузке
        (`edited_items`), во «после» — якорь у каждой вставки (`item_anchor_ids`)."""
        old = activity._feed.messages()[start:start + count]
        in_span = {message.id: offset for offset, message in enumerate(old)}
        kept, seen, new_messages, edits = [], set(), [], {}
        for item in layout:
            if isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], MessageId):
                message_id, chunks = item[0], self._chunks_argument(item[1], 'новые чанки сохраняемого')
            elif isinstance(item, MessageId):
                message_id, chunks = item, None
            else:
                new_messages.append(self._check_new_message(item))
                continue
            if message_id in seen:
                raise FeedRangeError(f'сообщение {message_id.value} указано в раскладке замены дважды')
            seen.add(message_id)
            if message_id in in_span:
                kept.append(message_id)
                if chunks is not None:
                    edits[message_id] = chunks
        offsets = [in_span[message_id] for message_id in kept]
        if offsets != sorted(offsets):
            raise FeedRangeError(f'сохраняемые сообщения куска ленты {activity.id.value} в раскладке не в своём порядке: '
                                 f'переставлять их замена не умеет')
        kept_set = set(kept)
        removed_ids = tuple(message.id for message in old if message.id not in kept_set)
        edited = tuple((activity.id, old[in_span[message_id]]) for message_id in kept if message_id in edits)
        new_messages = tuple(new_messages)
        self._emit_before(pair, lambda: MessagesPayload(activity_id=activity.id,
                                                        items=tuple((activity.id, m) for m in new_messages),
                                                        message_ids=removed_ids, edited_items=edited))
        for message_id in removed_ids:
            self._take_out(activity, message_id)
        for _activity_id, message in edited:
            self._replace_kept_chunks(activity, message, edits[message.id])
        position, anchors = start, []
        for item in layout:
            message_id = item[0] if isinstance(item, tuple) else item
            if isinstance(message_id, MessageId):
                if message_id in kept_set:
                    position = activity._feed.index_of(message_id) + 1
                continue
            self._place(activity, item, position)
            anchors.append(self._id_before(activity, position))
            position += 1
        new_ids = tuple(message.id for message in new_messages)
        self._mutations.increment()
        self._emit_after(pair, lambda: MessagesPayload(activity_id=activity.id,
                                                       items=tuple((activity.id, m) for m in new_messages),
                                                       message_ids=new_ids, removed_ids=removed_ids,
                                                       anchor_id=self._id_before(activity, start),
                                                       item_anchor_ids=tuple(anchors), edited_items=edited))
        return new_ids

    def _replace_kept_chunks(self, activity, message, chunks):
        """Новые чанки сохраняемого сообщения внутри замены куска: имена — уникальными в ленте (как у обмена
        содержимого), места чанков и учёт имён — по разнице, журналу снимков — правка сообщения."""
        previous = message.chunks_non_atomic()
        claims = _NameClaims(activity._feed, previous)
        message._replace_chunks(tuple(self._unique_chunk(activity._feed, chunk, claims) for chunk in chunks))
        current = message.chunks_non_atomic()
        self._place_chunks(activity.id, message.id, current, previous)
        activity._feed._count_names(_name_deltas(current, previous))
        hooks = self._snapshot_hooks
        if hooks is not None:
            hooks.note_message_changed(*self._feed_address(activity), message, None, False, None)

    @atomic_operation('activities.replace_messages_by_meta')
    def kernel_replace_messages_by_meta_atomic(self, activity_id, meta_key, new_messages, stop_when_key_not_found=True,
                                               *, meta_value=None, insert_at=None):
        """Сообщения с мета-ключом (при `meta_value` — с ключом, равным значению) заменяются пачкой; позиция — место
        первого вынутого. `stop_when_key_not_found` — с начала ленты до первого несовпавшего сообщения (префикс),
        иначе по всей ленте. Не нашлось: без `insert_at` лента не меняется и событий нет; с `insert_at` пачка ложится
        по этому индексу (0 — начало, длина ленты — конец; вне ленты — `FeedRangeError`). Вернуть вынутые сообщения
        в порядке ленты (пустой кортеж — не нашлось)."""
        return self._replace_by_meta(REPLACE_BY_META, self._activity(activity_id), meta_key, new_messages,
                                     stop_when_key_not_found, meta_value, insert_at)

    @atomic_operation('activities.cas_replace_messages_by_meta')
    def kernel_cas_replace_messages_by_meta_atomic(self, expected_generation, activity_id, meta_key, new_messages,
                                                   stop_when_key_not_found=True, *, meta_value=None, insert_at=None):
        activity = self._activity(activity_id)
        return self._cas(activity._feed, expected_generation,
                         lambda: self._replace_by_meta(CAS_REPLACE_BY_META, activity, meta_key, new_messages,
                                                       stop_when_key_not_found, meta_value, insert_at))

    def _replace_by_meta(self, pair, activity, meta_key, new_messages, stop_when_key_not_found, meta_value, insert_at):
        activity_id = activity.id
        new_messages = tuple(self._check_new_message(message) for message in new_messages)
        if insert_at is not None and (not isinstance(insert_at, int) or isinstance(insert_at, bool)):
            raise TypeError(f'insert_at — целый индекс ленты или None, получено {insert_at!r}')
        matched = []
        predicate = self._meta_key_predicate(meta_key, meta_value)
        for message in activity._feed.messages():
            if predicate.matches(message):
                matched.append(message)
            elif stop_when_key_not_found:
                break
        if not matched:
            if insert_at is None:
                return ()
            length = activity._feed.length()
            if not 0 <= insert_at <= length:
                raise FeedRangeError(f'индекс вставки {insert_at} вне ленты {activity_id.value} длиной {length}')
            first = insert_at
        else:
            first = activity._feed.index_of(matched[0].id)
        matched_ids = tuple(message.id for message in matched)
        self._emit_before(pair, lambda: MessagesPayload(activity_id=activity_id, message_ids=matched_ids,
                                                                   items=tuple((activity_id, m) for m in new_messages)))
        for message in matched:
            self._take_out(activity, message.id)
        for offset, message in enumerate(new_messages):
            self._place(activity, message, first + offset)
        new_ids = tuple(message.id for message in new_messages)
        self._mutations.increment()
        self._emit_after(pair, lambda: MessagesPayload(activity_id=activity_id, message_ids=new_ids,
                                                                  items=tuple((activity_id, m) for m in new_messages),
                                                                  removed_ids=matched_ids,
                                                                  anchor_id=self._id_before(activity, first)))
        return tuple(matched)

    @atomic_operation('activities.replace_messages_by_indexes')
    def kernel_replace_messages_by_indexes_atomic(self, activity_id, start_index, count, new_messages):
        return self._replace_by_indexes(REPLACE_BY_INDEXES, self._activity(activity_id), start_index, count,
                                        new_messages)

    @atomic_operation('activities.cas_replace_messages_by_indexes')
    def kernel_cas_replace_messages_by_indexes_atomic(self, expected_generation, activity_id, start_index, count,
                                                      new_messages):
        activity = self._activity(activity_id)
        return self._cas(activity._feed, expected_generation,
                         lambda: self._replace_by_indexes(CAS_REPLACE_BY_INDEXES, activity, start_index, count,
                                                          new_messages))

    def _replace_by_indexes(self, pair, activity, start_index, count, new_messages):
        activity_id = activity.id
        length = activity._feed.length()
        if (not isinstance(start_index, int) or not isinstance(count, int) or isinstance(start_index, bool)
                or isinstance(count, bool) or start_index < 0 or count < 0 or start_index + count > length):
            raise FeedRangeError(f'диапазон {start_index!r}+{count!r} вне ленты {activity_id.value} длиной {length}')
        return self._replace_span(pair, activity, start_index, count, new_messages)

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot.update({'activities': self._registry.size(), 'created': self._created.get(), 'deleted': self._deleted.get(),
                         'mutations': self._mutations.get(), 'vetoes': self._vetoes.get(), 'epoch': self._epoch})
        return snapshot
