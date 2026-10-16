# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Объекты транспорта каналов миров — виды структурного слоя, зона меток 0x0400 (записка `design_process_rooms.md`
§9; ТЗ 1.14 §1 п.5; матрёшка — ТЗ 1.15 §2.7, записка §9.2, §9.4).

Закрытый перечень, на котором стоит разделение потоков канала по построению:
- **ядерные** (`KERNEL_KINDS`) — волна `Wave`, команда каскада `CaptureCommand` и кадр ребёнка `ChildFrame`: их
  разбирает ядро, к владельцу канала не попадают;
- **владельческие** (`OWNER_KINDS`) — заказ комнаты `LaunchParams`, просьба завершиться `Finish` и горячая загрузка
  снимка `ApplySnapshot`: их смысл — у того, кто захватил канал (бутстрап), ядро их только доставляет;
- `GlobalsSnapshot` — начальный слепок глобальных контейнерному ребёнку: ядерный;
- **слой запросов** (ТЗ 1.15е §2.2): запрос `WorldRequest`, ответ `WorldReply`, доклад о поддереве `SubtreeReport` —
  адресные ядерные объекты (путь однозначен: дедуп волн им не нужен);
- **объекты ленты** (`FEED_KINDS`, ТЗ 1.15и) — изменение ленты `FeedChange` (правка, удаление, вставка с якорем):
  второй уровень зеркала ленты; идут цепочкой достройки в одном порядке с сообщениями (правка не обгоняет добавление
  того же сообщения с телом в достройке) и в один ящик с ними; разбирает владелец канала через проекцию ленты.
Всё, что не из перечня, — «незнакомый объект»: оповещение и сброс, лазейки «по умолчанию к владельцу» нет.
Раскладка каждого вида — одна текущая версия (ТЗ 1.15 §1 п.32: совместимости форматов нет).
"""
import dataclasses

from kernel.channels.identity import WorldIdentity, check_world_identity
from kernel.channels.scopes import REQUEST_ID_BYTES, SCOPE_ROOT, SCOPE_TREE, SCOPE_WORLD, SCOPES
from kernel.activities.model import FEED_CHANGE_KINDS, FeedChange
from kernel.entities.activity import AgentActivityParams, ToolLaunchParams
from kernel.entities.identifiers import AgentActivityId, Identifier, MessageId, RoomId, ToolActivityId
from kernel.serialization.record import Record
from kernel.serialization.structural import (StructureError, StructureKind,
                                             kernel_register_structure_kind_non_atomic)
from kernel.snapshots.settings import CaptureSettings, LoadParams, MergeRules
from kernel.snapshots.transport import (ACTION_CAPTURE, ACTION_CREATE, ACTION_RELEASE, ACTION_UPDATE, ACTIONS,
                                        COHERENCE_AFTER_TIMEOUT, FREEZE_TOKEN_BYTES, REQUEST_ANY, REQUEST_FULL, REQUESTS,
                                        ApplySnapshot, CaptureCommand, ChildFrame)

LABEL_WAVE = 0x0400
LABEL_LAUNCH_PARAMS = 0x0401
LABEL_FINISH = 0x0402
LABEL_GLOBALS_SNAPSHOT = 0x0403
LABEL_CAPTURE_COMMAND = 0x0404
LABEL_CHILD_FRAME_OBJECT = 0x0405
LABEL_WORLD_REQUEST = 0x0406
LABEL_APPLY_SNAPSHOT = 0x0407
LABEL_WORLD_REPLY = 0x0408
LABEL_SUBTREE_REPORT = 0x0409
LABEL_FEED_CHANGE = 0x040A
VERSION = 1
#: Объекты каскада (`ApplySnapshot`, `CaptureCommand`, `ChildFrame`) и их словарь (`ACTION_*`, `REQUEST_*`) живут в
#: `kernel/snapshots/transport.py` (их смысл — у подсистемы снимков); здесь — раскладка в записи и регистрация видов.
#: Длина номера волны: 16 случайных байт — вероятность совпадения двух волн дерева пренебрежима (2⁻¹²⁸).
WAVE_ID_BYTES = 16
#: Виды заказа корневой у ребёнка: корень-тул (или комнатный тул) — параметры запуска тула; корень-агент.
REQUEST_TOOL = 'tool'
REQUEST_AGENT = 'agent'
#: Охваты запроса (`SCOPE_*`) и длина номера запроса (`REQUEST_ID_BYTES`) — в `scopes.py`: подсистема снимков берёт
#: их оттуда, через этот модуль — кольцо импортов.
#: События доклада о поддереве.
REPORT_ATTACHED = 'attached'
REPORT_DETACHED = 'detached'
REPORT_EVENTS = (REPORT_ATTACHED, REPORT_DETACHED)




@dataclasses.dataclass(frozen=True, slots=True)
class Wave:
    """Волна рассылки (040 §5а): номер, тип-строка, нагрузка (значение 078)."""

    wave_id: bytes
    kind: str
    payload: object = None

    def __post_init__(self):
        if type(self.wave_id) is not bytes or len(self.wave_id) != WAVE_ID_BYTES:
            raise ValueError(f'номер волны — {WAVE_ID_BYTES} байт, получено {self.wave_id!r:.40}')
        if not isinstance(self.kind, str) or not self.kind:
            raise ValueError(f'тип волны — непустая строка, получено {self.kind!r}')


@dataclasses.dataclass(frozen=True, slots=True)
class LaunchParams:
    """Заказ комнаты ребёнку (030 §4.2 шаг 3): идентификаторы комнаты и корневой от родителя; что заказано —
    `ToolLaunchParams` (корень-тул или вызов комнатного тула с аргументами) или `AgentActivityParams`; мета комнаты;
    снимок при старте (`ApplySnapshot`; 090 §6, 1.15д) — ребёнок поднимает мир из него, корневая — из снимка. Со
    снимком заказ вправе быть пустым (`None`): параметры корня жили в ребёнке и едут в его же кадрах (ТЗ п.35)."""

    room_id: RoomId
    root_id: Identifier
    request: object
    meta: tuple = ()
    snapshot: ApplySnapshot | None = None

    def __post_init__(self):
        if not isinstance(self.room_id, RoomId):
            raise TypeError(f'room_id — RoomId, получено {type(self.room_id).__name__}')
        if not isinstance(self.root_id, (ToolActivityId, AgentActivityId)):
            raise TypeError(f'root_id — идентификатор активности, получено {type(self.root_id).__name__}')
        if self.snapshot is not None and not isinstance(self.snapshot, ApplySnapshot):
            raise TypeError(f'снимок при старте — ApplySnapshot или None, получено {type(self.snapshot).__name__}')
        if self.request is None:
            if self.snapshot is None:
                raise TypeError('заказ без параметров корня — только со снимком при старте')
        elif not isinstance(self.request, (ToolLaunchParams, AgentActivityParams)):
            raise TypeError(f'заказ — ToolLaunchParams или AgentActivityParams, получено {type(self.request).__name__}')
        if isinstance(self.request, ToolLaunchParams) and self.request.launch_check is not None:
            raise ValueError('функция-проверка через границу процесса не едет: она исполняется у родителя')


@dataclasses.dataclass(frozen=True, slots=True)
class Finish:
    """Просьба родителя завершиться (030 §4.2 «снос снаружи»): ребёнок сносит свою корневую комнату."""

    reason: str | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class GlobalsSnapshot:
    """Начальный слепок глобальных контейнерному ребёнку одним объектом (бутстрап §18): записи, идентичность пары
    хранилищ-источника и её поколение зеркала на момент слепка (ТЗ 1.15ж, пакет 6.6) — записи и поколение сняты
    одним захватом. Запись — `(имя, значение)` либо `(имя, значение, автор, поколение)`: автор — хранилище, чьё
    изменение легло в запись (`None` — само хранилище-источник), поколение — номер того изменения у автора.
    `frontiers` — `((хранилище, поколение), …)`: волны каких чужих источников до какого номера отправитель уже
    применил к своему хранилищу до слепка (решение к отчёту 1.15ж, вопрос 3) — по ним получатель удаляет имена этих
    источников, которых в слепке нет, и не ждёт уже покрытого."""

    pairs: tuple = ()
    store: tuple = ()
    generation: int = 0
    frontiers: tuple = ()

    def __post_init__(self):
        # Только кортеж (ТЗ 1.15ж, пакет 4.5: SER-06): список при восстановлении — пустая заготовка до конца обхода,
        # слепок из него вышел бы пустым молча.
        if type(self.pairs) is not tuple:
            raise TypeError(f'GlobalsSnapshot: pairs — кортеж пар, получено {type(self.pairs).__name__}')
        if type(self.store) is not tuple:
            raise TypeError(f'GlobalsSnapshot: store — кортеж идентичности хранилища, получено '
                            f'{type(self.store).__name__}')
        if isinstance(self.generation, bool) or not isinstance(self.generation, int) or self.generation < 0:
            raise TypeError(f'GlobalsSnapshot: generation — неотрицательное целое, получено {self.generation!r:.40}')
        if type(self.frontiers) is not tuple:
            raise TypeError(f'GlobalsSnapshot: frontiers — кортеж пар (хранилище, поколение), получено '
                            f'{type(self.frontiers).__name__}')


@dataclasses.dataclass(frozen=True, slots=True)
class WorldRequest:
    """Запрос с ответом (ТЗ 1.15е §2.2): номер, инициатор (идентичность мира), охват, адресат (при `world`), вид,
    нагрузка (значение 078), дедлайн — длительность в секундах (у получателя — потолок работы обработчика), ждут ли
    ответа (`reply=False` — получатель не отвечает, ящика у инициатора нет)."""

    request_id: bytes
    initiator: WorldIdentity
    scope: str
    target: WorldIdentity | None
    kind: str
    payload: object = None
    deadline: float = 0.0
    reply: bool = True

    def __post_init__(self):
        if type(self.request_id) is not bytes or len(self.request_id) != REQUEST_ID_BYTES:
            raise ValueError(f'номер запроса — {REQUEST_ID_BYTES} байт, получено {self.request_id!r:.40}')
        object.__setattr__(self, 'initiator', check_world_identity(self.initiator, 'инициатор запроса'))
        if self.scope not in SCOPES:
            raise ValueError(f'охват запроса — один из {SCOPES}, получено {self.scope!r}')
        if self.scope == SCOPE_WORLD:
            object.__setattr__(self, 'target', check_world_identity(self.target, 'адресат запроса'))
        elif self.target is not None:
            raise ValueError(f'адресат — только у охвата «{SCOPE_WORLD}», не у «{self.scope}»')
        if not isinstance(self.kind, str) or not self.kind:
            raise ValueError(f'вид запроса — непустая строка, получено {self.kind!r}')
        if isinstance(self.deadline, bool) or not isinstance(self.deadline, (int, float)) or self.deadline < 0:
            raise ValueError(f'дедлайн запроса — неотрицательные секунды, получено {self.deadline!r}')
        object.__setattr__(self, 'deadline', float(self.deadline))
        if not isinstance(self.reply, bool):
            raise TypeError(f'reply — булево, получено {type(self.reply).__name__}')


@dataclasses.dataclass(frozen=True, slots=True)
class WorldReply:
    """Ответ мира `world` инициатору `initiator` на запрос `request_id`: `forwarded` — скольким каналам узел переслал
    запрос (доклад для переписи), ровно одно из `result` / `error` (текст класса и причины)."""

    request_id: bytes
    initiator: WorldIdentity
    world: WorldIdentity
    forwarded: int = 0
    result: object = None
    error: str | None = None

    def __post_init__(self):
        if type(self.request_id) is not bytes or len(self.request_id) != REQUEST_ID_BYTES:
            raise ValueError(f'номер запроса — {REQUEST_ID_BYTES} байт, получено {self.request_id!r:.40}')
        object.__setattr__(self, 'initiator', check_world_identity(self.initiator, 'инициатор запроса'))
        object.__setattr__(self, 'world', check_world_identity(self.world, 'отвечающий мир'))
        if isinstance(self.forwarded, bool) or not isinstance(self.forwarded, int) or self.forwarded < 0:
            raise ValueError(f'forwarded — неотрицательное целое, получено {self.forwarded!r}')
        if self.error is not None:
            if not isinstance(self.error, str) or not self.error:
                raise ValueError(f'ошибка ответа — непустой текст, получено {self.error!r}')
            if self.result is not None:
                raise ValueError('ответ несёт либо результат, либо ошибку, не оба')


@dataclasses.dataclass(frozen=True, slots=True)
class SubtreeReport:
    """Доклад о поддереве (ТЗ 1.15е §2.5): кто докладывает, миры его поддерева (включая его самого; у доклада родителя
    ребёнку — только он сам), событие, сосед на этой машине (`None` — докладчик не знает)."""

    world: WorldIdentity
    worlds: tuple
    event: str
    same_machine: bool | None = None

    def __post_init__(self):
        object.__setattr__(self, 'world', check_world_identity(self.world, 'докладчик'))
        if not isinstance(self.worlds, (tuple, list)) or not self.worlds:
            raise ValueError('перечень миров поддерева — непустой кортеж идентичностей')
        object.__setattr__(self, 'worlds', tuple(check_world_identity(item, 'мир поддерева') for item in self.worlds))
        if self.event not in REPORT_EVENTS:
            raise ValueError(f'событие доклада — одно из {REPORT_EVENTS}, получено {self.event!r}')
        if self.same_machine is not None and not isinstance(self.same_machine, bool):
            raise TypeError(f'same_machine — булево или None, получено {type(self.same_machine).__name__}')


KERNEL_KINDS = (Wave, GlobalsSnapshot, CaptureCommand, ChildFrame, WorldRequest, WorldReply, SubtreeReport)
OWNER_KINDS = (LaunchParams, Finish, ApplySnapshot)
FEED_KINDS = (FeedChange,)


def _fields(record, count, what):
    if not isinstance(record, Record) or len(record.fields) != count:
        raise StructureError(f'запись {what}: ожидается {count} полей, получено {getattr(record, "fields", record)!r:.80}')
    if record.fields[0] != VERSION:
        raise StructureError(f'запись {what}: версия раскладки {record.fields[0]!r}, ожидается {VERSION}')
    return record.fields


def _pack_wave(wave, context):
    return Record(LABEL_WAVE, (VERSION, wave.wave_id, wave.kind, context.pack_value_non_atomic(wave.payload)))


def _unpack_wave(record, context):
    _version, wave_id, kind, payload = _fields(record, 4, 'волны')
    return Wave(wave_id, kind, context.unpack_value_non_atomic(payload))


def _request_from(request):
    # Заказ едет видами структурного слоя (0x0107 / 0x0108, заход 1.15в): здесь — только проверка класса; пустой —
    # допустим со снимком (проверяет `LaunchParams`).
    if request is not None and not isinstance(request, (ToolLaunchParams, AgentActivityParams)):
        raise StructureError(f'заказ комнаты: ожидались параметры запуска, получено {type(request).__name__}')
    return request


def _launch_record(launch, packed, snapshot):
    root_kind = REQUEST_TOOL if isinstance(launch.root_id, ToolActivityId) else REQUEST_AGENT
    return Record(LABEL_LAUNCH_PARAMS, (VERSION, launch.room_id.value, root_kind, launch.root_id.value, packed, snapshot))


def _pack_launch(launch, context):
    snapshot = None if launch.snapshot is None else _pack_apply(launch.snapshot, context)
    return _launch_record(launch, context.pack_value_non_atomic((launch.request, launch.meta)), snapshot)


async def _pack_launch_async(launch, context):
    snapshot = None if launch.snapshot is None else _pack_apply(launch.snapshot, context)
    return _launch_record(launch, await context.pack_value_async((launch.request, launch.meta)), snapshot)


def _launch_from(room, root_kind, root, snapshot, request, meta):
    # Вид корневой — отдельным полем: у вызова комнатного тула с корнем-агентом заказ — параметры тула, а корень — агент.
    root_type = ToolActivityId if root_kind == REQUEST_TOOL else AgentActivityId
    try:
        return LaunchParams(RoomId(room), root_type(root), _request_from(request), tuple(meta),
                            None if snapshot is None else _unpack_apply(snapshot, None))
    except TypeError as error:
        raise StructureError(f'заказ комнаты не по форме: {error}') from None


def _unpack_launch(record, context):
    _version, room, root_kind, root, packed, snapshot = _fields(record, 6, 'заказа комнаты')
    return _launch_from(room, root_kind, root, snapshot, *context.unpack_value_non_atomic(packed))


async def _unpack_launch_async(record, context):
    _version, room, root_kind, root, packed, snapshot = _fields(record, 6, 'заказа комнаты')
    return _launch_from(room, root_kind, root, snapshot, *(await context.unpack_value_async(packed)))


# --- снимок ребёнку (0x0407), команда каскада (0x0404), кадр ребёнка (0x0405): значения 078 без вложенных сущностей ---

def _settings_fields(settings):
    out = {field.name: getattr(settings, field.name) for field in dataclasses.fields(settings)}
    if out['rooms'] is not None:
        out['rooms'] = tuple(room.value for room in out['rooms'])
    return out


def _settings_from(fields):
    if not isinstance(fields, dict):
        raise StructureError('настройки контекста захвата — словарь полей')
    values = dict(fields)
    if values.get('rooms') is not None:
        values['rooms'] = tuple(RoomId(room) for room in values['rooms'])
    try:
        return CaptureSettings(**values)
    except (TypeError, ValueError) as error:
        raise StructureError(f'настройки контекста захвата не по форме: {error}') from None


def _params_fields(params):
    out = {field.name: getattr(params, field.name) for field in dataclasses.fields(params)}
    out['untouched_globals'] = tuple(sorted(out['untouched_globals']))
    if out['merge'] is not None:
        out['merge'] = {field.name: getattr(params.merge, field.name) for field in dataclasses.fields(params.merge)}
    return out


def _params_from(fields):
    if not isinstance(fields, dict):
        raise StructureError('параметры загрузки — словарь полей')
    values = dict(fields)
    values['untouched_globals'] = frozenset(values.get('untouched_globals') or ())
    try:
        if values.get('merge') is not None:
            values['merge'] = MergeRules(**values['merge'])
        return LoadParams(**values)
    except (TypeError, ValueError) as error:
        raise StructureError(f'параметры загрузки не по форме: {error}') from None


def _pack_apply(snapshot, context):
    bodies = None if snapshot.bodies is None else dict(snapshot.bodies)
    initiator = None if snapshot.initiator is None else snapshot.initiator.text
    return Record(LABEL_APPLY_SNAPSHOT, (VERSION, snapshot.i_frame, tuple(snapshot.p_frames), bodies,
                                         _params_fields(snapshot.params), snapshot.request_id, initiator))


def _unpack_apply(record, context):
    _version, i_frame, p_frames, bodies, params, request_id, initiator = _fields(record, 7, 'снимка ребёнку')
    try:
        return ApplySnapshot(bytes(i_frame), tuple(bytes(frame) for frame in p_frames),
                             None if bodies is None else {token: (bytes(value) if not isinstance(value, str) else value)
                                                          for token, value in dict(bodies).items()},
                             _params_from(params), None if request_id is None else bytes(request_id), initiator)
    except (TypeError, ValueError) as error:
        raise StructureError(f'снимок ребёнку не по форме: {error}') from None


def _pack_command(command, context):
    settings = None if command.settings is None else _settings_fields(command.settings)
    return Record(LABEL_CAPTURE_COMMAND, (VERSION, command.context_id, command.action, settings, command.request,
                                          command.changes, command.coherence))


def _unpack_command(record, context):
    _version, context_id, action, settings, request, changes, coherence = _fields(record, 7, 'команды каскада')
    try:
        return CaptureCommand(context_id, action, None if settings is None else _settings_from(settings), request,
                              None if changes is None else dict(changes), coherence)
    except (TypeError, ValueError) as error:
        raise StructureError(f'команда каскада не по форме: {error}') from None


def _pack_child_frame(frame, context):
    return Record(LABEL_CHILD_FRAME_OBJECT, (VERSION, frame.context_id, frame.kind, frame.number, frame.base, frame.data,
                                             frame.token))


def _unpack_child_frame(record, context):
    _version, context_id, kind, number, base, data, token = _fields(record, 7, 'кадра ребёнка')
    try:
        return ChildFrame(context_id, kind, number, base, bytes(data), None if token is None else bytes(token))
    except (TypeError, ValueError) as error:
        raise StructureError(f'кадр ребёнка не по форме: {error}') from None


# --- слой запросов (0x0406, 0x0408, 0x0409) ---

def _pack_request(request, context):
    target = None if request.target is None else request.target.text
    return Record(LABEL_WORLD_REQUEST, (VERSION, request.request_id, request.initiator.text, request.scope, target,
                                        request.kind, context.pack_value_non_atomic(request.payload), request.deadline,
                                        request.reply))


def _unpack_request(record, context):
    _version, request_id, initiator, scope, target, kind, payload, deadline, reply = _fields(record, 9, 'запроса')
    try:
        return WorldRequest(bytes(request_id), initiator, scope, target, kind,
                            context.unpack_value_non_atomic(payload), deadline, reply)
    except (TypeError, ValueError) as error:
        raise StructureError(f'запрос не по форме: {error}') from None


def _pack_reply(reply, context):
    return Record(LABEL_WORLD_REPLY, (VERSION, reply.request_id, reply.initiator.text, reply.world.text, reply.forwarded,
                                      context.pack_value_non_atomic(reply.result), reply.error))


def _unpack_reply(record, context):
    _version, request_id, initiator, world, forwarded, result, error = _fields(record, 7, 'ответа')
    try:
        return WorldReply(bytes(request_id), initiator, world, forwarded, context.unpack_value_non_atomic(result), error)
    except (TypeError, ValueError) as error:
        raise StructureError(f'ответ не по форме: {error}') from None


def _pack_report(report, context):
    return Record(LABEL_SUBTREE_REPORT, (VERSION, report.world.text, tuple(world.text for world in report.worlds),
                                         report.event, report.same_machine))


def _unpack_report(record, context):
    _version, world, worlds, event, same_machine = _fields(record, 5, 'доклада о поддереве')
    try:
        return SubtreeReport(world, tuple(worlds), event, same_machine)
    except (TypeError, ValueError) as error:
        raise StructureError(f'доклад о поддереве не по форме: {error}') from None


def _pack_finish(finish, context):
    return Record(LABEL_FINISH, (VERSION, finish.reason))


def _unpack_finish(record, context):
    _version, reason = _fields(record, 2, 'просьбы завершиться')
    return Finish(reason)


def _pack_snapshot(snapshot, context):
    return Record(LABEL_GLOBALS_SNAPSHOT, (VERSION, context.pack_value_non_atomic(snapshot.pairs),
                                           context.pack_value_non_atomic(snapshot.store), snapshot.generation,
                                           context.pack_value_non_atomic(snapshot.frontiers)))


def _unpack_snapshot(record, context):
    _version, pairs, store, generation, frontiers = _fields(record, 5, 'слепка глобальных')
    # Не кортеж в записи — TypeError, не тишина.
    return GlobalsSnapshot(context.unpack_value_non_atomic(pairs), context.unpack_value_non_atomic(store), generation,
                           context.unpack_value_non_atomic(frontiers))


# --- изменение ленты (0x040A): сообщение — записью структурного слоя; тела — режимами укладки протокола канала ---

def _feed_change_record(change, packed):
    anchor = None if change.anchor_id is None else change.anchor_id.value
    return Record(LABEL_FEED_CHANGE, (VERSION, change.kind, change.message_id.value, packed, anchor))


def _pack_feed_change(change, context):
    packed = None if change.message is None else context.pack_value_non_atomic(change.message)
    return _feed_change_record(change, packed)


async def _pack_feed_change_async(change, context):
    packed = None if change.message is None else await context.pack_value_async(change.message)
    return _feed_change_record(change, packed)


def _feed_change_from(kind, message_id, message, anchor):
    if kind not in FEED_CHANGE_KINDS:
        raise StructureError(f'изменение ленты: вид {kind!r} не из {FEED_CHANGE_KINDS}')
    try:
        return FeedChange(kind, MessageId(message_id), message, None if anchor is None else MessageId(anchor))
    except (TypeError, ValueError) as error:
        raise StructureError(f'изменение ленты не по форме: {error}') from None


def _unpack_feed_change(record, context):
    _version, kind, message_id, packed, anchor = _fields(record, 5, 'изменения ленты')
    message = None if packed is None else context.unpack_value_non_atomic(packed)
    return _feed_change_from(kind, message_id, message, anchor)


async def _unpack_feed_change_async(record, context):
    _version, kind, message_id, packed, anchor = _fields(record, 5, 'изменения ленты')
    message = None if packed is None else await context.unpack_value_async(packed)
    return _feed_change_from(kind, message_id, message, anchor)


KINDS = (
    StructureKind(LABEL_WAVE, VERSION, _pack_wave, _unpack_wave, entity_types=(Wave,),
                  children=lambda wave: (wave.payload,)),
    StructureKind(LABEL_LAUNCH_PARAMS, VERSION, _pack_launch, _unpack_launch, _pack_launch_async, _unpack_launch_async,
                  entity_types=(LaunchParams,)),
    StructureKind(LABEL_FINISH, VERSION, _pack_finish, _unpack_finish, entity_types=(Finish,)),
    StructureKind(LABEL_GLOBALS_SNAPSHOT, VERSION, _pack_snapshot, _unpack_snapshot, entity_types=(GlobalsSnapshot,),
                  children=lambda snapshot: (snapshot.pairs, snapshot.store, snapshot.frontiers)),
    StructureKind(LABEL_APPLY_SNAPSHOT, VERSION, _pack_apply, _unpack_apply, entity_types=(ApplySnapshot,)),
    StructureKind(LABEL_CAPTURE_COMMAND, VERSION, _pack_command, _unpack_command, entity_types=(CaptureCommand,)),
    StructureKind(LABEL_CHILD_FRAME_OBJECT, VERSION, _pack_child_frame, _unpack_child_frame, entity_types=(ChildFrame,)),
    StructureKind(LABEL_WORLD_REQUEST, VERSION, _pack_request, _unpack_request, entity_types=(WorldRequest,),
                  children=lambda request: (request.payload,)),
    StructureKind(LABEL_WORLD_REPLY, VERSION, _pack_reply, _unpack_reply, entity_types=(WorldReply,),
                  children=lambda reply: (reply.result,)),
    StructureKind(LABEL_SUBTREE_REPORT, VERSION, _pack_report, _unpack_report, entity_types=(SubtreeReport,)),
    StructureKind(LABEL_FEED_CHANGE, VERSION, _pack_feed_change, _unpack_feed_change, _pack_feed_change_async,
                  _unpack_feed_change_async, entity_types=(FeedChange,)),
)

for _kind in KINDS:
    kernel_register_structure_kind_non_atomic(_kind)
del _kind
