# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Снятие кадра (записка `design_snapshots_and_world_lock.md` §5.1, §5.3–§5.5): две фазы.

**Атомарная фаза** (под `KernelLock`, `manager.py`) снимает мир лёгкими снимками: `CapturedMessage` — пары меты
сообщения и каждого чанка (`all_pairs_raw`) плюс ссылки на неизменяемые чанки; `CapturedActivity` — неизменяемые
поля активности, пары меты, лента снимками сообщений; записи журнала схлопываются в план P-кадра (`coalesce`);
состояния модулей и тулов опрашиваются с замером. Ничего тяжёлого: ни укладки, ни актов, ни рождения
идентификаторов.

**Укладка** (вне замка, `context.py`) превращает план в записи кадра укладчиком структурного слоя с политикой тел
(`SnapshotPackContext`): постулат снимков держится по построению — живых объектов, кроме неизменяемых чанков, в
плане нет; холодные тела при асинхронной укладке читаются окнами, при синхронной — уходят отложенными (`cold`).
Событие «кадр снят» с готовыми записями — отдельная короткая атомарная операция менеджера.
"""
import collections

from kernel.blocks.model import PLACEMENT_FOREIGN_FILE, PLACEMENT_IN_MEMORY, PLACEMENT_OWN_FILE, PLACEMENT_REMOTE
from kernel.entities.activity import RoomActivity, ToolActivity
from kernel.entities.chunks import TextChunk
from kernel.entities.meta import CARRIER_ACTIVITY, CARRIER_MESSAGE, CARRIER_CHUNK, identical_value
from kernel.notifications import SEVERITY_ERROR, SEVERITY_INFO, SEVERITY_WARNING
from kernel.serialization import IncompatibleValueError, kernel_serialize_value_non_atomic
from kernel.serialization.structural.context import BodyPlan, PackContext
from kernel.serialization.structural.kinds import (FILE_FOREIGN, FileReference, pack_chunk_with_meta,
                                                   pack_chunk_with_meta_async, pack_message_captured,
                                                   pack_message_captured_async, pack_meta_pairs)
from kernel.serialization.structural.modes import BODY_BYTES, BODY_FILE_REF, META_ALL, RECIPIENT_DURABLE_STORAGE, PackModes
from kernel.snapshots import records as fr
from kernel.snapshots.journal import (is_shell, ENTRY_ACTIVITY_CREATED, ENTRY_ACTIVITY_REMOVED, ENTRY_CHILD_FRAME, ENTRY_GLOBAL, ENTRY_META,
                                      ENTRY_MESSAGE_ADDED, ENTRY_MESSAGE_CHANGED, ENTRY_MESSAGE_INSERTED,
                                      ENTRY_MESSAGE_REMOVED, ENTRY_NOTIFICATION, ENTRY_PROCESS_APPEARED,
                                      ENTRY_PROCESS_DISAPPEARED)
from kernel.snapshots.model import (BODIES_HOT_ONLY, BODIES_LIMIT, BODIES_SKIP, DEFERRED_COLD, DEFERRED_KNOWN,
                                    DEFERRED_POLICY, FRAME_I, FRAME_P, PROCESSES_NONE)

#: Вид состояния модуля в записи: I-состояние / P-состояние.
STATE_I = 'i'
STATE_P = 'p'

#: Отложенное тело в кадре: знак, размер, причина, чанк (владелец читает тело через него), расположение.
DeferredBody = collections.namedtuple('DeferredBody', 'token size reason chunk location')

#: Снимки под замком (постулат снимков): сообщение, лента, активность.
CapturedMessage = collections.namedtuple('CapturedMessage', 'identifier author time change_counter meta_pairs chunks')
CapturedFeed = collections.namedtuple('CapturedFeed', 'generation messages')
CapturedActivity = collections.namedtuple(
    'CapturedActivity', 'identifier kind emitter room tool_name tool_owner arguments launch_checked created lineage '
                        'is_root meta_pairs feed root_id isolation shell_state')

#: Элемент плана кадра: что уложить (`kind` — метка записи либо `None` для готовой записи) и аргументы.
Planned = collections.namedtuple('Planned', 'kind payload')


def body_token_text(chunk):
    """Знак тела в кадре — текст ключа блока (стабилен между кадрами одного процесса)."""
    return str(chunk.body_token[1])


# --- снимки под замком ---------------------------------------------------------------------------------------------

def meta_pairs(meta):
    """Все пары меты плоскими кортежами `(область, имя, владелец, значение)` — форма записи меты."""
    return tuple((key.area, key.name, key.owner, value) for key, value in meta.all_pairs_raw())


def capture_message(message):
    """Снимок сообщения: идентификатор, автор, время, поколение, все пары меты, чанки с их парами меты."""
    return CapturedMessage(message.id, message.author, message.time, message.change_counter, meta_pairs(message.meta),
                           tuple((chunk, meta_pairs(chunk.meta)) for chunk in message.chunks_non_atomic()))


def capture_chunks(message, start):
    """Снимок хвоста чанков сообщения (добавка в конец) с парами меты каждого."""
    return tuple((chunk, meta_pairs(chunk.meta)) for chunk in message.chunks_non_atomic()[start:])


def _id_text(identifier):
    return identifier.value if identifier is not None else None


def capture_activity(activity, activities, nested_feed=False):
    """Снимок активности: неизменяемые поля, пары меты, лента снимками сообщений. Лента в снимке — ровно одна копия
    (ТЗ 1.15 §1 п.33): у локальной комнаты с корневой — `None` (лента комнаты есть лента корневой, едет у неё); у
    процессной комнаты — `None`, если её лента едет вложенным кадром ребёнка (`nested_feed`: сквозной контекст,
    комната в выборке), иначе лента-зеркало родителя."""
    lineage = tuple((card.kind, card.activity_id.value, _id_text(card.room_id), getattr(card, 'tool_name', None))
                    for card in activity.lineage)
    tool_name = tool_owner = None
    arguments = ()
    launch_checked = False
    root_id = isolation = shell_state = None
    if isinstance(activity, ToolActivity):
        tool_name, tool_owner = activity.tool_name, activity.tool_owner
        arguments = tuple(activity.arguments)
        launch_checked = activity.launch_checked
    if isinstance(activity, RoomActivity):
        root_id, isolation, shell_state = _id_text(activity.root_id), activity.isolation, activity.shell_state
    feed = None
    if root_id is None or (shell_state is not None and not nested_feed):
        counter, messages = activities.kernel_get_feed_state_atomic(activity)
        feed = CapturedFeed(counter, tuple(capture_message(message) for message in messages))
    return CapturedActivity(activity.id.value, activity.kind, _id_text(activity.emitter_id), _id_text(activity.room_id),
                            tool_name, tool_owner, arguments, launch_checked, activity.created, lineage, activity.is_root,
                            meta_pairs(activity.meta), feed, root_id, isolation, shell_state)


def feed_is_nested(settings, activity):
    """Лента процессной комнаты едет вложенным кадром ребёнка: контекст сквозной (выборку проверил вызывающий)."""
    return bool(settings.through) and is_shell(activity)


def child_frame_record(data, context_id):
    """Запись «вложенный кадр» из записи журнала — только для контекста, который его заказал (записка §9.2);
    кадры освобождённого или чужого контекста отбрасываются."""
    owner, room, kind, number, base, frame_bytes, _token = data
    if owner != context_id:
        return None
    return fr.child_frame(room, kind, number, base, frame_bytes)


def notification_record(entry):
    payload = entry.payload
    try:
        kernel_serialize_value_non_atomic(payload)
    except IncompatibleValueError:
        payload = str(payload)
    return fr.notification(entry.time, entry.severity, entry.code, entry.source, payload,
                           tuple(repr(frame) for frame in entry.context))


def _process_record(builder, mode, info, *extra):
    return builder(mode, info.pid, info.name, info.start, info.parent, info.path, *extra)


# --- укладчик (вне замка) -------------------------------------------------------------------------------------------

class SnapshotPackContext(PackContext):
    """Укладчик кадра: режимы долговременного хранения, политика тел контекста захвата, отложенные тела со скоупами.

    `policy(chunk, location) → None | причина` решает контекст; холодное тело при синхронной укладке — отложено с
    причиной `cold`, при асинхронной — читается окнами (`pack_*_async`), не поднимаясь в ОЗУ целиком блоком.
    """

    def __init__(self, kernel, policy, async_mode, head_size=None):
        modes = PackModes(recipient=RECIPIENT_DURABLE_STORAGE, own_file_body=BODY_BYTES, foreign_file_body=BODY_FILE_REF,
                          dedup_bodies=True, meta_areas=META_ALL, keep_ids=True, file_ref_threshold=0, generate_ids=False)
        super().__init__(modes, kernel)
        self._policy = policy
        self._async_mode = async_mode
        self._head_size = head_size             # байт шапки у отложенного тела; None — шапку не возить
        self._deferred = []

    @property
    def deferred(self):
        return tuple(self._deferred)

    def plan_body(self, chunk):
        token = chunk.body_token
        plan = self._plans.get(token)
        if plan is not None:
            return plan
        hold = chunk.hold_body()
        keep_hold = False
        try:
            location = hold.location                     # той же операции, что скоуп: охлаждение между ними не разводит
            reason = self._policy(chunk, location)
            if reason is None:
                if location.placement == PLACEMENT_IN_MEMORY:
                    plan = BodyPlan(None)
                elif location.placement == PLACEMENT_FOREIGN_FILE:
                    size, mtime_ns = location.fingerprint
                    plan = BodyPlan(FileReference(FILE_FOREIGN, location.path, size, mtime_ns, location.hashes,
                                                  location.hash_chunk_size))
                    keep_hold = True
                elif location.placement in (PLACEMENT_OWN_FILE, PLACEMENT_REMOTE):
                    # Тело у другого мира (1.15е §2.8) укладывается как из собственного файла: асинхронно — окнами
                    # через чтение чанка (окна едут от владельца), синхронно — отложенным телом.
                    if self._async_mode:
                        plan = BodyPlan(None)            # асинхронная укладка читает тело окнами
                        keep_hold = True                 # файл не исчезнет, пока читаем; закроется с кадром
                    else:
                        reason = DEFERRED_COLD
                else:
                    raise ValueError(f'расположение тела {location.placement!r} неизвестно')
            if reason is not None:
                text = body_token_text(chunk)
                payload = fr.deferred_payload(text, location.size, location.placement, location.path,
                                              location.fingerprint, location.hashes, location.hash_chunk_size,
                                              chunk.temperature, reason, self._head_of(chunk, location.size))
                plan = BodyPlan(None, payload)
                keep_hold = True
                self._deferred.append(DeferredBody(text, location.size, reason, chunk, location))
        finally:
            if not keep_hold:
                hold.release()
        if keep_hold:
            self._holds.append(hold)
        self._plans[token] = plan
        return plan


    def _head_of(self, chunk, size):
        """Шапка тела (`bodies_head`): первые байты в размер шапки блока — у блока любой температуры они в ОЗУ, чтение
        синхронное и без нагрева; `None` — опция выключена либо байтов в ОЗУ не оказалось (шапка блока меньше заказанной)."""
        if self._head_size is None:
            return None
        view = chunk.try_read(0, min(size, self._head_size))
        return None if view is None else bytes(view)


def make_policy(settings, known):
    """Политика тел контекста (записка §5.4) как функция `(chunk, location) → None | причина`; `known` — знаки тел
    (текст, как в записи тела), уже отданных владельцу контекста."""
    policy = settings.bodies
    limit = settings.bodies_limit

    def decide(chunk, location):
        if policy == BODIES_SKIP:
            return DEFERRED_POLICY
        if body_token_text(chunk) in known:
            return DEFERRED_KNOWN
        if policy == BODIES_LIMIT and location.size > limit:
            return DEFERRED_POLICY
        if policy == BODIES_HOT_ONLY and location.placement != PLACEMENT_IN_MEMORY:
            return DEFERRED_POLICY
        return None
    return decide


# --- выборка --------------------------------------------------------------------------------------------------------

class Selection:
    """Принадлежность активностей выборке контекста: весь мир либо комнаты (с содержимым и вложенными)."""

    __slots__ = ('_rooms', '_activities')

    def __init__(self, rooms, activities):
        """`activities` — менеджер активностей: выборка ходит его дверями (`kernel_find_activity_atomic`), не в его
        приватный реестр (ТЗ 1.15ж, пакет 4.7: X-08, snap-12)."""
        self._rooms = None if rooms is None else frozenset(rooms)
        self._activities = activities

    @property
    def activities(self):
        return self._activities

    @property
    def is_world(self):
        return self._rooms is None

    def lookup(self, activity_id):
        """Живая активность по идентификатору или `None` (ушла)."""
        return self._activities.kernel_find_activity_atomic(activity_id)

    def contains(self, activity_id, room_id, departed=None):
        """Активность в выборке: сама комната выборки, её жилец или жилец вложенной комнаты (по цепочке комнат).
        `departed` — «ушедшая активность → её комната» из записей об уходе того же окна журнала: комната, снесённая
        между кадрами, из реестра уже ушла, и подъём по цепочке идёт через её запись (письмо сессии GUI 09.11)."""
        rooms = self._rooms
        if rooms is None:
            return True
        if activity_id in rooms:
            return True
        current = room_id
        seen = set()
        while current is not None and current not in seen:
            if current in rooms:
                return True
            seen.add(current)
            room = self._activities.kernel_find_activity_atomic(current)
            if room is not None:
                current = room.room_id
            else:
                current = departed.get(current) if departed else None
        return False


# --- опрос модулей и тулов ---------------------------------------------------------------------------------------------

class StateRecorder:
    """Память опроса состояний одного контекста: `prev_i` и список P-состояний по модулям и по тул-активностям."""

    __slots__ = ('module_i', 'module_p', 'tool_i', 'tool_p', 'absent_warned')

    def __init__(self):
        self.module_i = {}
        self.module_p = {}
        self.tool_i = {}
        self.tool_p = {}
        self.absent_warned = set()

    def reset(self):
        self.module_i.clear()
        self.module_p.clear()
        self.tool_i.clear()
        self.tool_p.clear()


class StateCollector:
    """Опрос функций состояния модулей и тулов под замком: замер, ошибки, записи; проверка значения — при укладке."""

    def __init__(self, kernel, notify, warning_seconds):
        self._kernel = kernel
        self._modules = kernel.modules
        self._notify = notify
        self._warning = warning_seconds

    def report(self, what, name, seconds, error):
        """Итог вызова функции состояния (снятие и восстановление): падение уже доложено воронкой ошибок классом
        `module_state_error` (080; заход 1.16) — у ядра без воронки ERROR `snapshots.module_state_failed`; медленно —
        WARNING `snapshots.slow_module_state`; вернуть, удалось ли."""
        if error is not None:
            if self._kernel.errors_or_none is None:
                self._notify(SEVERITY_ERROR, 'snapshots.module_state_failed',
                             f'{what} «{name}»: функция состояния упала: {error}')
            return False
        if self._warning and seconds > self._warning:
            self._notify(SEVERITY_WARNING, 'snapshots.slow_module_state',
                         f'{what} «{name}»: функция состояния держала замок {seconds * 1000:.1f} мс (порог '
                         f'{self._warning * 1000:.1f} мс)')
        return True

    def module_records(self, kind, recorder, tools_of, capture):
        """Записи состояний модулей: `tools_of(имя)` — кортеж тул-активностей выборки этого модуля (лениво); `capture` —
        описание захвата (`CaptureInfo`), второй аргумент каждой функции состояния после контекста модуля."""
        out = []
        if kind == FRAME_I:
            outcomes = self._modules.collect_states('get_i_state', lambda name: (capture, lambda: tools_of(name)))
        else:
            outcomes = self._modules.collect_states(
                'get_p_state', lambda name: (capture, lambda: tools_of(name), recorder.module_i.get(name),
                                             tuple(recorder.module_p.get(name, ()))))
        for name, result, seconds, error in outcomes:
            if not self.report('модуль', name, seconds, error):
                continue
            if kind == FRAME_P and result is None:
                continue
            out.append(fr.module_state(name, STATE_I if kind == FRAME_I else STATE_P, result))
            if kind == FRAME_I:
                recorder.module_i[name] = result
                recorder.module_p[name] = []
            else:
                recorder.module_p.setdefault(name, []).append(result)
        return out

    def tool_records(self, kind, recorder, tool_activities, capture):
        out = []
        for activity in tool_activities:
            owner = activity.tool_owner
            key = activity.id
            if kind == FRAME_I:
                outcome = self._modules.call_state(owner, 'get_tool_i_state', capture, activity)
            else:
                outcome = self._modules.call_state(owner, 'get_tool_p_state', capture, activity,
                                                   recorder.tool_i.get(key), tuple(recorder.tool_p.get(key, ())))
            if outcome is None:
                if key not in recorder.absent_warned:
                    recorder.absent_warned.add(key)
                    self._notify(SEVERITY_INFO, 'snapshots.tool_owner_absent',
                                 f'тул-активность {key.value}: модуль-владелец «{owner}» не загружен — состояния тула нет')
                continue
            result, seconds, error = outcome
            if not self.report(f'тул {activity.tool_name} модуля', owner, seconds, error):
                continue
            if kind == FRAME_P and result is None:
                continue
            out.append(fr.tool_state(key.value, owner, STATE_I if kind == FRAME_I else STATE_P, result))
            if kind == FRAME_I:
                recorder.tool_i[key] = result
                recorder.tool_p[key] = []
            else:
                recorder.tool_p.setdefault(key, []).append(result)
        return out

    def check_value(self, record):
        """Значение состояния — значение 078; чужой тип — ERROR и запись выбрасывается (укладка, вне замка)."""
        label = record.label
        value = record.fields[3] if label == fr.LABEL_MODULE_STATE else record.fields[3]
        try:
            kernel_serialize_value_non_atomic(value)
        except IncompatibleValueError as error:
            who = f'модуль «{record.fields[1]}»' if label == fr.LABEL_MODULE_STATE else \
                f'тул-активность {record.fields[1]} модуля «{record.fields[4]}»'
            self._notify(SEVERITY_ERROR, 'snapshots.module_state_invalid',
                         f'{who}: значение состояния не сериализуемо (078): {error}')
            return False
        return True


# --- схлопывание P (записка §5.4) ----------------------------------------------------------------------------------------

class _MessageState:
    __slots__ = ('first_seq', 'born', 'position', 'message', 'removed_seq', 'append_from', 'extend', 'changed_other', 'steps')

    def __init__(self, first_seq):
        self.first_seq = first_seq
        self.born = None            # ENTRY_MESSAGE_ADDED / ENTRY_MESSAGE_INSERTED / None (было до окна)
        self.position = None
        self.message = None
        self.removed_seq = None
        self.append_from = None
        self.extend = None          # (позиция дописанного текстового чанка, длина его текста на начало окна) — 1.15г
        self.changed_other = False
        self.steps = []

    def note_change(self, append_from, meta_changed, extended, seq):
        """Запись «сообщение изменилось» в окне (записка §8а.2): добавка чанков с позиции, дописывание хвоста чанка,
        иное — конечный вид. Дописанный чанк, сам добавленный в окне, — часть добавок."""
        if meta_changed or (append_from is None and extended is None):
            self.changed_other = True
            return
        if extended is not None:
            position, length, source, target, end = extended
            if self.append_from is not None and position >= self.append_from:
                return
            if self.extend is None and (self.append_from is None or self.append_from == position + 1):
                self.extend = (position, length)
            elif self.extend is None or self.extend[0] != position:
                self.changed_other = True
            self.steps.append((seq, source, target, end))
            return
        if self.extend is not None and append_from < self.extend[0] + 1:
            self.changed_other = True
        elif self.append_from is None or append_from < self.append_from:
            self.append_from = append_from


def _extension_holds(state):
    """Дописанный чанк на выдаче всё ещё текстовый и не короче прежней длины (иначе — конечный вид целиком)."""
    position, length = state.extend
    chunks = state.message.chunks_non_atomic()
    return position < len(chunks) and isinstance(chunks[position], TextChunk) and len(chunks[position].text) >= length


def coalesce(entries, selection, settings, context_id=None):
    """Записи журнала окна → план P-кадра по канону 090 §1.3 (кортеж `Planned`), в порядке номера первой записи-
    источника; сообщения и активности — снимками под замком, записи из них строит укладка."""
    out = []                    # (seq, Planned)
    born_activities = set()
    messages = {}               # (id активности, id сообщения) → _MessageState
    metas = {}                  # (носитель, область, имя, владелец) → [seq, had, old, keep, new]
    globals_ = {}               # имя → [seq, has_previous, previous, deleted, value]
    nested_mirrors = {}         # id оболочки → её лента едет вложенным кадром ребёнка (записи о зеркале — лишние)
    # Ушедшие в этом окне — в реестре их уже нет: факты о них (комната, оболочка ли) — из записей об уходе, снятых в
    # момент ухода (`Departure`). Без них снос вложенной комнаты терял записи её жильцов, а записи зеркала снесённой
    # оболочки уезжали в P родителя (письмо сессии GUI 09.11).
    departed = {entry.data.activity_id: entry.data for entry in entries if entry.kind == ENTRY_ACTIVITY_REMOVED}
    departed_rooms = {activity_id: departure.room_id for activity_id, departure in departed.items()}

    def mirror_is_nested(activity_id):
        """Сквозной контекст с комнатой в выборке: копия ленты оболочки одна — во вложенном кадре ребёнка (ТЗ 1.15
        §1 п.33), записи журнала о зеркале у родителя в P не идут (ТЗ 1.15ж, пакет 1.6: snap-01)."""
        nested = nested_mirrors.get(activity_id)
        if nested is None:
            nested = False
            if settings.through:
                activity = selection.lookup(activity_id)
                if activity is not None:
                    nested = feed_is_nested(settings, activity)
                elif activity_id in departed:
                    nested = departed[activity_id].shell     # ушла в этом окне: факт на момент ухода
            nested_mirrors[activity_id] = nested
        return nested

    def contains(activity_id, room_id):
        return selection.contains(activity_id, room_id, departed_rooms)

    # Чтение при склейке отделяет изменения до копирования от последующих.
    reads = {}
    touched = set()
    for entry in entries:
        kind, data = entry.kind, entry.data
        if kind == ENTRY_ACTIVITY_CREATED:
            activity = data
            if not contains(activity.id, activity.room_id):
                continue
            born_activities.add(activity.id)
            out.append((entry.seq, Planned(fr.LABEL_ACTIVITY_CREATED,
                                           capture_activity(activity, selection.activities,
                                                            feed_is_nested(settings, activity)))))
        elif kind == ENTRY_ACTIVITY_REMOVED:
            activity_id, activity_kind, room_id = data.activity_id, data.kind, data.room_id
            if not contains(activity_id, room_id):
                continue
            out.append((entry.seq, Planned(None, fr.activity_removed(activity_id.value, activity_kind, _id_text(room_id)))))
        elif kind in (ENTRY_MESSAGE_ADDED, ENTRY_MESSAGE_INSERTED):
            activity_id, room_id, message, index = data
            if activity_id in born_activities or not contains(activity_id, room_id) or mirror_is_nested(activity_id):
                continue
            key = (activity_id, message.id)
            state = messages.get(key)
            if state is None:
                state = messages[key] = _MessageState(entry.seq)
            state.born, state.position, state.message, state.removed_seq = kind, index, message, None
        elif kind == ENTRY_MESSAGE_REMOVED:
            activity_id, room_id, message_id = data
            if activity_id in born_activities or not contains(activity_id, room_id) or mirror_is_nested(activity_id):
                continue
            key = (activity_id, message_id)
            state = messages.get(key)
            if state is None:
                state = messages[key] = _MessageState(entry.seq)
            state.removed_seq = entry.seq
        elif kind == ENTRY_MESSAGE_CHANGED:
            activity_id, room_id, message, append_from, meta_changed, extended = data
            if activity_id in born_activities or not contains(activity_id, room_id) or mirror_is_nested(activity_id):
                continue
            key = (activity_id, message.id)
            state = messages.get(key)
            if state is None:
                state = messages[key] = _MessageState(entry.seq)
            state.message = message
            state.note_change(append_from, meta_changed, extended, entry.seq)
            if extended is not None:
                reads[extended[2]] = entry.seq
        elif kind == ENTRY_META:
            carrier_kind, carrier_id, area, name, owner, found, old, keep, new, addresses = data
            if addresses is not None and not selection.is_world and not any(
                    contains(aid, room) and not mirror_is_nested(aid) for aid, room in addresses):
                continue
            if carrier_kind == CARRIER_CHUNK:
                touched.add(carrier_id)
            key = (carrier_kind, carrier_id, area, name, owner, reads.get(carrier_id))
            state = metas.get(key)
            if state is None:
                metas[key] = [entry.seq, found, old, keep, new]
            else:
                state[3], state[4] = keep, new
        elif kind == ENTRY_GLOBAL:
            name, value, deleted, has_previous, previous = data
            state = globals_.get(name)
            if state is None:
                globals_[name] = [entry.seq, has_previous, previous, deleted, value]
            else:
                state[3], state[4] = deleted, value
        elif kind == ENTRY_NOTIFICATION:
            if settings.notifications:
                out.append((entry.seq, Planned(None, notification_record(data))))
        elif kind == ENTRY_CHILD_FRAME:
            record = child_frame_record(data, context_id)
            if record is not None:
                out.append((entry.seq, Planned(None, record)))
        elif kind in (ENTRY_PROCESS_APPEARED, ENTRY_PROCESS_DISAPPEARED):
            mode, info, time = data
            if mode == settings.processes and mode != PROCESSES_NONE:
                builder = fr.process_appeared if kind == ENTRY_PROCESS_APPEARED else fr.process_disappeared
                out.append((entry.seq, Planned(None, _process_record(builder, mode, info, time))))
    born_messages = set()
    for (activity_id, message_id), state in messages.items():
        if state.born is not None:
            born_messages.add(message_id.value)
            captured = capture_message(state.message)
            if state.born == ENTRY_MESSAGE_ADDED:
                out.append((state.first_seq, Planned(fr.LABEL_MESSAGE_ADDED, (activity_id.value, captured))))
            else:
                out.append((state.first_seq, Planned(fr.LABEL_MESSAGE_INSERTED, (activity_id.value, state.position, captured))))
            if state.removed_seq is not None:
                out.append((state.removed_seq, Planned(None, fr.message_removed(activity_id.value, message_id.value))))
        elif state.removed_seq is not None:
            out.append((state.removed_seq, Planned(None, fr.message_removed(activity_id.value, message_id.value))))
        elif state.extend is not None and not state.changed_other and _extension_holds(state):
            position, length = state.extend
            chunk = state.message.chunks_non_atomic()[position]
            # В журнале только границы и ID, подстроки берём из единственного конечного текста.
            # Сотни обычных порций дают одну запись. Промежуточный адресат меты обязан родиться.
            first = None
            for index, (seq, source, target, end) in enumerate(state.steps):
                if first is None:
                    first = seq
                last = index == len(state.steps) - 1
                if last or target in touched:
                    after = capture_chunks(state.message, position + 1) if last else ()
                    out.append((first, Planned(fr.LABEL_MESSAGE_TEXT_EXTENDED, (
                        activity_id.value, message_id.value, position, target, chunk.text[length:end], after))))
                    first, length = None, end
        elif state.append_from is not None and not state.changed_other and state.extend is None:
            chunks = capture_chunks(state.message, state.append_from)
            out.append((state.first_seq, Planned(fr.LABEL_MESSAGE_APPENDED, (activity_id.value, message_id.value, chunks))))
        else:
            born_messages.add(message_id.value)        # конечный вид несёт мету: записи меты — лишние
            out.append((state.first_seq, Planned(fr.LABEL_MESSAGE_CHANGED, (activity_id.value, capture_message(state.message)))))
    born_activity_texts = {activity_id.value for activity_id in born_activities}
    for (carrier_kind, carrier_id, area, name, owner, _read), (seq, had, old, keep, new) in metas.items():
        if carrier_kind == CARRIER_ACTIVITY and carrier_id in born_activity_texts:
            continue
        if carrier_kind == CARRIER_MESSAGE and carrier_id in born_messages:
            continue
        if keep:
            if had and identical_value(old, new):
                continue
            out.append((seq, Planned(None, fr.meta_set(carrier_kind, carrier_id, area, name, owner, new))))
        elif had:
            out.append((seq, Planned(None, fr.meta_deleted(carrier_kind, carrier_id, area, name, owner))))
    for name, (seq, has_previous, previous, deleted, value) in globals_.items():
        # Прежнее значение известно только при включённой настройке `globals_old_value_in_event`; без него переход
        # считается изменением (записка §5.4) — удаление пишется всегда.
        if deleted:
            out.append((seq, Planned(None, fr.global_deleted(name))))
        elif not (has_previous and identical_value(previous, value)):
            out.append((seq, Planned(None, fr.global_set(name, value))))
    out.sort(key=lambda item: item[0])
    return tuple(planned for _seq, planned in out)


# --- укладка плана (вне замка) -------------------------------------------------------------------------------------------

def _activity_record(captured, pack, feed_record):
    lineage = tuple(fr.lineage_card(*card) for card in captured.lineage)
    arguments = pack.pack_value_non_atomic(captured.arguments) if captured.arguments else ()
    return fr.activity(captured.identifier, captured.kind, captured.emitter, captured.room, captured.tool_name,
                       captured.tool_owner, arguments, captured.launch_checked, captured.created, lineage,
                       captured.is_root, pack_meta_pairs(captured.meta_pairs), feed_record, captured.root_id,
                       captured.isolation, captured.shell_state)


def build_activity(captured, pack):
    feed = None
    if captured.feed is not None:
        feed = fr.feed(captured.feed.generation, tuple(pack_message_captured(m, pack) for m in captured.feed.messages))
    return _activity_record(captured, pack, feed)


async def build_activity_async(captured, pack):
    feed = None
    if captured.feed is not None:
        messages = []
        for message in captured.feed.messages:
            messages.append(await pack_message_captured_async(message, pack))
        feed = fr.feed(captured.feed.generation, tuple(messages))
    return _activity_record(captured, pack, feed)


def build_planned(planned, pack):
    """Элемент плана → запись кадра (синхронно)."""
    kind, payload = planned
    if kind is None:
        return payload
    if kind == fr.LABEL_ACTIVITY:
        return build_activity(payload, pack)
    if kind == fr.LABEL_ACTIVITY_CREATED:
        return fr.activity_created(build_activity(payload, pack))
    if kind == fr.LABEL_MESSAGE_ADDED:
        return fr.message_added(payload[0], pack_message_captured(payload[1], pack))
    if kind == fr.LABEL_MESSAGE_INSERTED:
        return fr.message_inserted(payload[0], payload[1], pack_message_captured(payload[2], pack))
    if kind == fr.LABEL_MESSAGE_CHANGED:
        return fr.message_changed(payload[0], pack_message_captured(payload[1], pack))
    if kind == fr.LABEL_MESSAGE_APPENDED:
        return fr.message_appended(payload[0], payload[1],
                                   tuple(pack_chunk_with_meta(chunk, pairs, pack) for chunk, pairs in payload[2]))
    if kind == fr.LABEL_MESSAGE_TEXT_EXTENDED:
        return fr.message_text_extended(*payload[:3], payload[3] if pack.modes.keep_ids else None, payload[4], None,
                                        tuple(pack_chunk_with_meta(chunk, pairs, pack) for chunk, pairs in payload[5]))
    raise ValueError(f'элемент плана кадра вида 0x{kind:04X} не укладывается')


async def build_planned_async(planned, pack):
    kind, payload = planned
    if kind is None:
        return payload
    if kind == fr.LABEL_ACTIVITY:
        return await build_activity_async(payload, pack)
    if kind == fr.LABEL_ACTIVITY_CREATED:
        return fr.activity_created(await build_activity_async(payload, pack))
    if kind == fr.LABEL_MESSAGE_ADDED:
        return fr.message_added(payload[0], await pack_message_captured_async(payload[1], pack))
    if kind == fr.LABEL_MESSAGE_INSERTED:
        return fr.message_inserted(payload[0], payload[1], await pack_message_captured_async(payload[2], pack))
    if kind == fr.LABEL_MESSAGE_CHANGED:
        return fr.message_changed(payload[0], await pack_message_captured_async(payload[1], pack))
    if kind == fr.LABEL_MESSAGE_APPENDED:
        chunks = []
        for chunk, pairs in payload[2]:
            chunks.append(await pack_chunk_with_meta_async(chunk, pairs, pack))
        return fr.message_appended(payload[0], payload[1], tuple(chunks))
    if kind == fr.LABEL_MESSAGE_TEXT_EXTENDED:
        chunks = []
        for chunk, pairs in payload[5]:
            chunks.append(await pack_chunk_with_meta_async(chunk, pairs, pack))
        return fr.message_text_extended(*payload[:3], payload[3] if pack.modes.keep_ids else None, payload[4], None, tuple(chunks))
    raise ValueError(f'элемент плана кадра вида 0x{kind:04X} не укладывается')


__all__ = ['SnapshotPackContext', 'DeferredBody', 'CapturedMessage', 'CapturedFeed', 'CapturedActivity', 'Planned',
           'feed_is_nested', 'child_frame_record',
           'Selection', 'StateRecorder', 'StateCollector', 'meta_pairs', 'capture_message', 'capture_chunks', 'capture_activity',
           'notification_record', 'coalesce', 'make_policy', 'body_token_text', 'build_planned', 'build_planned_async',
           'STATE_I', 'STATE_P']
