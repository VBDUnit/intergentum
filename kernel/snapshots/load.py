# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Вливание снимка — фаза 2 загрузки (концепт 090 «Загрузка снимка»; арх 090 §3, §6; арх 060 «восстановление»;
ТЗ 1.15 §1 п.16–20, §2.5; записка `design_snapshots_and_world_lock.md` §8.3–§8.4). Под замком ядра, в долгой
операции менеджера снимков с кадром контекста `snapshot_load` на всю операцию.

Шаги по порядку (арх 090 §6): проверки до первой записи → событие «загрузка началась» → предочистка (замещение) →
вливание структур внутренними операциями менеджера активностей с штатными событиями создания (`restored=True`) →
глобальные (кроме префикса `kernel_` и множества «не трогать» — вердикт В-7) → `restore_state` модулей по режиму →
накат хвоста P штатными операциями с событиями → воскрешение тел (пер-туловая тройка модуля, спец-корутина ядра
для тула без владельца, функция-проверка через подмену события, джиттер) → эпоха и сброс баз контекстов (замещение)
→ событие «загрузка кончилась». Комната из снимка — тот же вливатель с перепривязкой единственной корневой комнаты
кадра под нового эмиттера, без предочистки, глобальных, состояний модулей, эпохи.

Перебор состояний — записка §8.9: всё, что может отказать, проверяется до первой записи; воскрешённые тела
стартуют задачами из отсоединённого контекста без кадра вливания — первая строка исполнится после снятия замка.

Матрёшка (1.15д; ТЗ §1 п.33, п.35–36; записка §9.4): оболочка удалённой комнаты (процесс, контейнер) вливается
«заказанной» с лентой-зеркалом из записи, корневая у родителя не рождается; заказ ребёнку собирается здесь — есть
линия вложенных кадров → снимок при старте (`ApplySnapshot`, тел нет: вложены), нет линии → комната от комнатного
тула стартует свежим миром по записи с WARNING `snapshots.child_line_missing`, комната от программной двери — тело-
обрыв с текстом; контейнерная комната при политике `refuse` — отказ до первой записи, при `stub` — оболочка с
телом-обрывом и WARNING `snapshots.container_stubbed`. Комната из снимка в режиме процесса/контейнера — оболочка с
id из снимка под живым эмиттером и заказ со всем снимком (байты кадров и коллекция тел материализации).
"""
import contextlib
import dataclasses
import inspect

from kernel.activities.errors import IsolationNotSupportedError
from kernel.atomic import check_deadline
from kernel.entities.activity import (ISOLATION_CONTAINER, ISOLATION_LOCAL, ROOM, AgentActivityParams, RemoteRoomActivity,
                                      RoomActivity, ToolActivity, ToolLaunchParams)
from kernel.entities.identifiers import RoomId
from kernel.entities.meta import CARRIER_ACTIVITY, CARRIER_CHUNK, CARRIER_MESSAGE, CARRIER_MODULE, MetaMutation, OP_TRY_DELETE
from kernel.entities.random import process_random_bytes
from kernel.lib.names import KERNEL_PREFIX
from kernel.modules.model import STATE_MISSING
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from kernel.snapshots import records as fr
from kernel.snapshots.capture import Selection
from kernel.snapshots.model import (CONTAINER_BODIES_REFUSE, CONTAINER_BODIES_STUB, LOAD_ADD, LOAD_REPLACE,
                                    MERGE_SKIP, MODULE_STATE_LOAD, SNAPSHOT_LOADED, SNAPSHOT_LOADING, TOOL_ACTIVITY_RESTORING,
                                    LoadParamsError, MaterializedConsumedError, SnapshotCollisionError,
                                    SnapshotContainerBodiesError, SnapshotLoadedPayload, SnapshotLoadingPayload,
                                    SnapshotMergeRulesError, SnapshotReferenceError, SnapshotRoomSelectionError,
                                    ToolRestoringPayload)
from kernel.snapshots.materialize import TAIL_MESSAGE_LABELS, MaterializedWorld
from kernel.snapshots.settings import LoadParams
from kernel.snapshots.transport import ApplySnapshot
from kernel.tools import texts
from kernel.tools.errors import RestoredBodyError
from sync.async_floor import AsyncManualResetEvent

#: Оси классификации активности снимка относительно живого мира (арх 090 §6; вердикт В-1).
CLASS_ADDED = 'added'
CLASS_CHANGED = 'changed'
#: Разброс джиттера: случайная доля `[0, 1)` из четырёх байт генератора ядра — против ступенек-волн (арх 060).
_RANDOM_BYTES = 4
_RANDOM_SPAN = float(1 << (8 * _RANDOM_BYTES))


@dataclasses.dataclass(frozen=True, slots=True)
class LoadOutcome:
    """Итог вливания: режим, эпоха мира после загрузки, число влитых активностей и воскрешённых тел, карта
    переименования `{старый текст: новый идентификатор}`, пропущенные глобальные `((имя, в снимке, живое), …)`;
    у комнаты из снимка — её идентификатор."""

    mode: str
    epoch: str
    activities: int
    bodies: int
    renames: dict
    skipped_globals: tuple
    room_id: RoomId | None = None


def _aborting_body(text):
    """Спец-корутина ядра: замечание в ленту и штатный финал исходом «ошибка» через `RestoredBodyError`; именованные
    аргументы записи исполнения (`room_id` у оболочки комнаты) ей не нужны."""
    async def body(**_arguments):
        raise RestoredBodyError(text)
    return body


def _jittered_body(body, delay):
    async def jittered():
        await AsyncManualResetEvent(name='snapshots.restore_jitter').try_wait_for(delay)
        return await body()
    return jittered


class SnapshotLoader:
    """Одно вливание: состояние шагов, доступ к подсистемам через ядро, оповещения менеджера снимков."""

    def __init__(self, manager, materialized, params):
        if not isinstance(materialized, MaterializedWorld):
            raise TypeError(f'вливается MaterializedWorld, получено {type(materialized).__name__}')
        if params is None:
            params = materialized.params
        if not isinstance(params, LoadParams):
            raise TypeError(f'параметры загрузки — LoadParams, получено {type(params).__name__}')
        if params.mode != materialized.params.mode:
            raise LoadParamsError(f'режим вливания «{params.mode}» не совпадает с режимом материализации '
                                  f'«{materialized.params.mode}»: карта переименования строилась под него')
        self.params = params
        self._manager = manager
        self._kernel = manager.kernel
        self._notify = manager.notify
        self._world = materialized
        self._params = params
        self._activities = self._kernel.activities
        self._events = self._kernel.events
        self._classes = {}
        self._poured = []
        self._poured_set = set()
        self._skipped_globals = []
        self._bodies = 0

    # --- вход -----------------------------------------------------------------------------------------------------

    def run_world(self):
        """Замещение или добавление (записка §8.3)."""
        world, params = self._world, self._params
        self._check_common()
        self._check_remote(world.activities, world.tail)
        replace = params.mode == LOAD_REPLACE
        if not replace:
            if self._activities.kernel_get_all_activities_atomic():
                if params.merge is None:
                    raise SnapshotMergeRulesError('добавление в непустой мир без правил слияния: задай '
                                                  'LoadParams(merge=MergeRules(...))')
                self._notify(SEVERITY_WARNING, 'snapshots.combinatorial_load',
                             f'комбинаторная загрузка: снимок мира {world.header.world} (эпоха {world.header.epoch}) '
                             f'добавляется в непустой мир по правилам {params.merge}')
            self._classify(world.activities, allow_identity=True)
        else:
            self._classify(world.activities, allow_identity=False, free_after_clear=True)
        main_room = self._main_room_after_load() if replace else None
        self._emit_loading()
        if replace:
            self._activities.kernel_clear_world_long_atomic()
        else:
            self._delete_removed()
        check_deadline()
        self._pour_structures(world.activities)
        check_deadline()
        self._pour_globals(world.globals)
        self._restore_module_states()
        check_deadline()
        self._replay_tail()
        check_deadline()
        if replace:
            self._activities.kernel_set_main_room_atomic(main_room)
        self._resurrect()
        if replace:
            epoch = self._activities.kernel_advance_world_epoch_atomic()
            self._manager.reset_capture_bases()
        else:
            epoch = self._activities.world_epoch
        return self._finish(epoch, None)

    def run_room(self, emitter_activity_id, isolation):
        """Комната из снимка под живым эмиттером (записка §8.3, вердикт В-2; §9.4): локальная — весь кадр в этом
        процессе; процесс или контейнер — у родителя одна оболочка с id из снимка и лентой-зеркалом корневой, весь
        снимок (те самые байты, что проверила фаза 1, и коллекция тел) едет ребёнку заказом."""
        world = self._world
        self._check_common()
        top = [activity for activity in world.activities if activity.room_id is None]
        if len(top) != 1 or top[0].kind != ROOM:
            kinds = ', '.join(f'{activity.kind} {activity.identifier.value}' for activity in top) or 'ничего'
            raise SnapshotRoomSelectionError(f'комната из снимка: в кадре должна быть ровно одна корневая комната, '
                                             f'на верхнем уровне — {kinds}')
        room = top[0]
        if room.isolation != ISOLATION_LOCAL:
            raise SnapshotRoomSelectionError(f'комната из снимка: корневая комната кадра {room.identifier.value} — '
                                             f'оболочка режима «{room.isolation}», её мир в кадре не лежит')
        emitter = self._activities.kernel_get_activity_atomic(emitter_activity_id)
        if isolation == ISOLATION_LOCAL:
            self._classify(world.activities, allow_identity=False)
            self._emit_loading()
            self._pour_structures(world.activities, {room.identifier: emitter.id})
            check_deadline()
            self._replay_tail()
            check_deadline()
            self._resurrect()
            return self._finish(self._activities.world_epoch, room.identifier)
        from kernel.channels.kinds import LaunchParams            # виды канала импортируют настройки снимков: цикл
        shell = dataclasses.replace(room, isolation=isolation)
        root = next(activity for activity in world.activities if activity.identifier == room.root_id)
        self._check_remote((shell,), ())
        self._classify((shell,), allow_identity=False)
        self._emit_loading()
        launch = LaunchParams(shell.identifier, root.identifier, self._activities.restored_params(root), (),
                              ApplySnapshot(world.frames[0], world.frames[1:], world.bodies_collection,
                                            self._child_params()))
        self._activities.kernel_pour_room_atomic(shell, root, emitter_id=emitter.id, launch=launch)
        self._note_poured(shell.identifier)
        self._replay_mirror_tail(shell.identifier, root.identifier)
        check_deadline()
        self._resurrect()
        return self._finish(self._activities.world_epoch, shell.identifier)

    def run_mirror(self, shell_id):
        """Зеркало оболочки по снимку, который её ребёнок применил (вердикт 1(в) разбора bootstrap; записка
        `design_bootstrap_and_run.md` §3): лента-зеркало целиком заменяется лентой главной комнаты снимка (по правилу
        замещения) — запись I и накат хвоста P тем же кодом, что у вливания; комнат без эмиттера нет — зеркало пусто.
        Мир родителя, кроме этой ленты, не трогается; живые сообщения материализации ложатся в зеркало — второй раз
        мир не вливается."""
        self._check_common()
        owner, messages = self._main_feed()
        self._activities.kernel_replace_mirror_feed_atomic(shell_id, messages)
        if owner is not None:
            self._replay_mirror_tail(shell_id, owner)
        self._world.consume()

    def _main_feed(self):
        """Чья лента в снимке — лента главной комнаты по правилу замещения (`_main_room_after_load`; корневой у
        локальной, самой оболочки у удалённой) и её сообщения в I (`()`, если её запись родится в хвосте); комнат без
        эмиттера нет — `(None, ())`."""
        main = self._main_room_after_load()
        if main is None:
            return None, ()
        records = {activity.identifier: activity for activity in self._world.activities}
        for frame in self._world.tail:
            for entry in frame:
                if entry.label == fr.LABEL_ACTIVITY_CREATED:
                    records.setdefault(entry.fields[0].identifier, entry.fields[0])
        room = records[main]
        owner = room.root_id if room.isolation == ISOLATION_LOCAL else room.identifier
        record = next((activity for activity in self._world.activities if activity.identifier == owner), None)
        return owner, tuple(record.messages or ()) if record is not None else ()

    def _replay_mirror_tail(self, shell_id, owner):
        """Хвост P ленты `owner` — на ленту-зеркало оболочки: запись о рождении владельца ленты в хвосте даёт её
        начало, записи о сообщениях и мете сообщений и чанков этой ленты — те же операции, что у вливания. Под флагом
        проекции оболочки: ребёнок эти сообщения уже имеет — вниз они не уходят."""
        room = self._kernel.rooms.remote_room_of(shell_id)
        with room.projection.pumping_scope() if room is not None else contextlib.nullcontext():
            self._replay_feed_tail(shell_id, owner)

    def _replay_feed_tail(self, shell_id, owner):
        activities = self._activities

        def in_mirror(activity_id):
            return activity_id == shell_id
        for frame in self._world.tail:
            for entry in frame:
                label, fields = entry.label, entry.fields
                if label == fr.LABEL_ACTIVITY_CREATED:
                    if fields[0].identifier == owner:
                        if entry.returning:
                            activities.kernel_pour_returning_chunks_atomic(entry.returning)
                        activities.kernel_replace_mirror_feed_atomic(shell_id, tuple(fields[0].messages or ()))
                elif label in TAIL_MESSAGE_LABELS:
                    if fields[0] == owner:
                        if entry.returning:
                            activities.kernel_pour_returning_chunks_atomic(entry.returning)
                        self._replay_message(shell_id, label, fields)
                elif label in (fr.LABEL_META_SET, fr.LABEL_META_DELETED) and fields[0] in (CARRIER_MESSAGE,
                                                                                         CARRIER_CHUNK):
                    self._replay_meta(label == fr.LABEL_META_DELETED, *fields, applies=in_mirror)
            check_deadline()

    def _child_params(self):
        """Параметры загрузки ребёнку: его мир пуст — замещение без правил слияния, остальное — как у родителя."""
        return dataclasses.replace(self._params, mode=LOAD_REPLACE, merge=None)

    # --- проверки до первой записи ---------------------------------------------------------------------------------

    def _main_room_after_load(self):
        """Главная комната после замещения (записка `design_bootstrap_and_run.md` §2.3; вердикт к разбору 4(а)) — до
        первой мутации, по комнатам без эмиттера, которые останутся после вливания и наката хвоста: названная кадром,
        если она среди них; иначе (кадр снят с выборкой без главной, главной в мире снимка не было) — первая из них.
        Совпадения id с чужой комнатой при замещении не бывает: мир очищен, все комнаты — из одного мира-источника,
        где идентификаторы уникальны. Комнат нет — `None` (удержание закроется — Run кончится)."""
        rooms = {activity.identifier.value: activity.identifier for activity in self._world.activities
                 if activity.kind == ROOM and activity.emitter_id is None and activity.room_id is None}
        for frame in self._world.tail:
            for entry in frame:
                if entry.label == fr.LABEL_ACTIVITY_CREATED:
                    created = entry.fields[0]
                    if created.kind == ROOM and created.emitter_id is None and created.room_id is None:
                        rooms[created.identifier.value] = created.identifier
                elif entry.label == fr.LABEL_ACTIVITY_REMOVED:
                    removed = entry.fields[0]
                    rooms.pop(removed if isinstance(removed, str) else removed.value, None)
        named = self._world.main_room
        if named in rooms:
            return rooms[named]
        return next(iter(rooms.values()), None)

    def _check_common(self):
        if self._world.consumed:
            raise MaterializedConsumedError('этот материализованный мир уже влит: его живые сообщения и мета второй '
                                            'раз не укладываются — материализуй кадры заново')

    @staticmethod
    def _remote_rooms(activities, tail):
        for activity in activities:
            if activity.kind == ROOM and activity.isolation != ISOLATION_LOCAL:
                yield activity
        for frame in tail:
            for entry in frame:
                if entry.label == fr.LABEL_ACTIVITY_CREATED:
                    created = entry.fields[0]
                    if created.kind == ROOM and created.isolation != ISOLATION_LOCAL:
                        yield created

    def _check_remote(self, activities, tail):
        """Удалённые оболочки кадра — до первой записи (ТЗ 1.15 §1 п.35–36): среда умеет режим (кроме контейнеров при
        `stub` — их не поднимают), контейнер при политике `refuse` — отказ операции целиком."""
        rooms = self._kernel.rooms
        policy = self._kernel.settings.snapshot_container_bodies
        for room in self._remote_rooms(activities, tail):
            if room.isolation == ISOLATION_CONTAINER:
                if policy == CONTAINER_BODIES_REFUSE:
                    raise SnapshotContainerBodiesError(
                        f'в снимке контейнерная комната {room.identifier.value}, а настройка snapshot_container_bodies = '
                        f'{CONTAINER_BODIES_REFUSE}: загрузка не начинается, мир не тронут')
                if policy == CONTAINER_BODIES_STUB:
                    continue
            rooms.check_isolation_available(room.isolation)

    def _classify(self, activities, *, allow_identity, free_after_clear=False):
        """Каждая активность снимка — «добавленная» (в мире нет) либо «изменённая» (тождественная живая: вид и время
        создания совпали); занятый идентификатор без тождества — коллизия, не разрешённая картой переименования,
        отказ с перечнем. При замещении занятость не помеха: предочистка освободит все."""
        collisions = []
        for activity in activities:
            live = self._activities.kernel_find_activity_atomic(activity.identifier)
            if live is None or free_after_clear:
                self._classes[activity.identifier] = CLASS_ADDED
                continue
            if allow_identity and live.kind == activity.kind and live.created == activity.created:
                self._classes[activity.identifier] = CLASS_CHANGED
                continue
            collisions.append(activity.identifier.value)
        for frame in self._world.tail:
            for entry in frame:
                if entry.label == fr.LABEL_ACTIVITY_CREATED:
                    created = entry.fields[0]
                    live = self._activities.kernel_find_activity_atomic(created.identifier)
                    if live is not None and not free_after_clear and not (
                            allow_identity and live.kind == created.kind and live.created == created.created):
                        collisions.append(created.identifier.value)
        if collisions:
            raise SnapshotCollisionError(f'идентификаторы снимка заняты в мире другими активностями, а карты '
                                         f'переименования для них нет (коллизия между фазами): {", ".join(collisions)} '
                                         f'— материализуй заново')

    def _emit_loading(self):
        world = self._world
        self._events.kernel_emit_atomic(SNAPSHOT_LOADING, SnapshotLoadingPayload(
            mode=self._params.mode, world=tuple(world.header.world), snapshot_epoch=world.header.epoch,
            activities=len(world.activities), tail_frames=world.tail_frames))

    # --- структуры -------------------------------------------------------------------------------------------------

    def _delete_removed(self):
        """Ось «удалённые» (добавление): живые активности внутри охвата снимка, которых в снимке нет."""
        merge = self._params.merge
        if merge is None or merge.removed != 'delete':
            return
        snapshot_ids = {activity.identifier for activity in self._world.activities}
        selection = self._world.header.selection
        rooms = None if selection is None else tuple(RoomId(text) for text in selection)
        scope = Selection(rooms, self._activities)
        for activity in self._activities.kernel_get_all_activities_atomic():
            if activity.id in snapshot_ids or not scope.contains(activity.id, activity.room_id):
                continue
            if self._activities.kernel_activity_exists_atomic(activity.id):
                self._activities.kernel_finish_activity_atomic(activity.id)

    def _pour_structures(self, activities, rebinding=None):
        """Вливание в порядке кадра (родители раньше детей): комната — парой с корневой, остальные — поодиночке;
        правила слияния по осям «изменённые» и «добавленные», пропуск — вместе с потомками."""
        by_id = {activity.identifier: activity for activity in activities}
        merge = self._params.merge
        done, skipped = set(), set()
        for activity in activities:
            if activity.identifier in done or activity.identifier in skipped:
                continue
            if activity.room_id in skipped or activity.emitter_id in skipped:
                skipped.add(activity.identifier)
                continue
            kind_class = self._classes.get(activity.identifier, CLASS_ADDED)
            if kind_class == CLASS_CHANGED:
                if merge is None or merge.changed == 'old':
                    done.add(activity.identifier)
                    if activity.kind == ROOM:
                        done.add(activity.root_id)
                    continue
                self._activities.kernel_finish_activity_atomic(activity.identifier)
            elif merge is not None and merge.added == MERGE_SKIP:
                skipped.add(activity.identifier)
                if activity.kind == ROOM:
                    skipped.add(activity.root_id)
                continue
            if activity.kind == ROOM and activity.isolation != ISOLATION_LOCAL:
                self._activities.kernel_pour_room_atomic(activity, None, emitter_id=(rebinding or {}).get(activity.identifier),
                                                         launch=self._launch_for(activity))
                done.add(activity.identifier)
                self._note_poured(activity.identifier)
            elif activity.kind == ROOM:
                root = by_id[activity.root_id]
                self._activities.kernel_pour_room_atomic(activity, root,
                                                         emitter_id=(rebinding or {}).get(activity.identifier))
                done.update((activity.identifier, root.identifier))
                self._note_poured(activity.identifier)
                self._note_poured(root.identifier)
            elif activity.emitter_id == activity.room_id and activity.room_id in by_id:
                room = by_id[activity.room_id]
                if room.identifier in done or room.identifier in skipped:
                    continue
                self._activities.kernel_pour_room_atomic(room, activity)
                done.update((room.identifier, activity.identifier))
                self._note_poured(room.identifier)
                self._note_poured(activity.identifier)
            else:
                self._activities.kernel_pour_activity_atomic(activity)
                done.add(activity.identifier)
                self._note_poured(activity.identifier)

    def _note_poured(self, identifier):
        self._poured.append(identifier)
        self._poured_set.add(identifier)

    def _launch_for(self, shell):
        """Заказ ребёнку оболочки из снимка (ТЗ 1.15 §1 п.35–36; записка §9.4): линия вложенных кадров → снимок при
        старте (тела — только вложенные), без линии — свежий мир по записи у комнаты от комнатного тула (WARNING),
        `None` у комнаты от программной двери (тело-обрыв) и у контейнерной комнаты при `stub` (WARNING)."""
        from kernel.channels.kinds import LaunchParams            # виды канала импортируют настройки снимков: цикл
        room = shell.identifier.value
        if shell.isolation == ISOLATION_CONTAINER and self._kernel.settings.snapshot_container_bodies == CONTAINER_BODIES_STUB:
            self._notify(SEVERITY_WARNING, 'snapshots.container_stubbed',
                         f'контейнерная комната {room} из снимка не поднимается (настройка snapshot_container_bodies = '
                         f'{CONTAINER_BODIES_STUB}): оболочка влита с телом-обрывом')
            return None
        request = ToolLaunchParams(shell.tool_name, shell.arguments) if shell.tool_name is not None else None
        line = self._world.child_lines.get(room)
        if line is not None:
            i_frame, p_frames = line
            return LaunchParams(shell.identifier, shell.root_id, request, (),
                                ApplySnapshot(i_frame, p_frames, None, self._child_params()))
        if request is None:
            self._notify(SEVERITY_WARNING, 'snapshots.child_line_missing',
                         f'у оболочки {room} из снимка нет линии кадров дочернего мира, а параметры корня жили в '
                         f'ребёнке (комната от программной двери): оболочка влита с телом-обрывом')
            return None
        self._notify(SEVERITY_WARNING, 'snapshots.child_line_missing',
                     f'у оболочки {room} из снимка нет линии кадров дочернего мира: ребёнок стартует свежим миром по '
                     f'записи — комнатный тул «{shell.tool_name}» с аргументами из снимка')
        return LaunchParams(shell.identifier, shell.root_id, request, ())

    def _shell_body(self, shell):
        """Тело оболочки удалённой комнаты: тело удалённой комнаты подсистемы комнат при заказе, иначе обрыв с текстом
        причины (линии нет / контейнеры не поднимаются)."""
        rooms = self._kernel.rooms
        if rooms.planned_launch(shell.id) is not None:
            return rooms.remote_room_body_async
        language = self._kernel.language
        if shell.isolation == ISOLATION_CONTAINER and self._kernel.settings.snapshot_container_bodies == CONTAINER_BODIES_STUB:
            return _aborting_body(texts.pick(texts.RESTORE_CONTAINER_STUBBED, language).format(
                room=shell.id.value, policy=CONTAINER_BODIES_STUB))
        return _aborting_body(texts.pick(texts.RESTORE_CHILD_LINE_MISSING, language).format(room=shell.id.value))

    # --- глобальные ------------------------------------------------------------------------------------------------

    def _global_skipped(self, name):
        return name.casefold().startswith(KERNEL_PREFIX) or name.casefold() in self._params.untouched_globals

    def _pour_global(self, name, value, *, delete=False):
        globals_ = self._kernel.globals
        if self._global_skipped(name):
            found, live = globals_.kernel_global_try_get_atomic(name)
            if (not found and not delete) or (found and (delete or live != value)):
                self._skipped_globals.append((name, None if delete else value, live if found else None))
            return
        if delete:
            if globals_.kernel_global_exists_atomic(name):
                globals_.kernel_global_delete_atomic(name)
            return
        globals_.kernel_set_global_variable_atomic(name, value)

    def _pour_globals(self, pairs):
        for name, value in pairs:
            self._pour_global(name, value)

    # --- состояния модулей ------------------------------------------------------------------------------------------

    def _restore_module_states(self):
        if self._params.module_state != MODULE_STATE_LOAD:
            return
        modules = self._kernel.modules
        for name in modules.kernel_get_module_names_atomic():
            i_state, p_states = self._world.module_states.get(name, (None, ()))
            outcome = modules.call_state(name, 'restore_state', i_state, tuple(p_states), self._params)
            if outcome is not None:
                self._manager.report_state_call('модуль', name, outcome[1], outcome[2])

    # --- хвост -----------------------------------------------------------------------------------------------------

    def _tail_applies(self, activity_id):
        """Запись о живой тождественной активности при добавлении — по оси «изменённые» (`old` — пропуск)."""
        if activity_id in self._poured_set:
            return True
        merge = self._params.merge
        if merge is not None and merge.changed == 'old' and self._activities.kernel_activity_exists_atomic(activity_id):
            return False
        return True

    def _replay_tail(self):
        activities = self._activities
        for frame in self._world.tail:
            for entry in frame:
                label, fields = entry.label, entry.fields
                if label == fr.LABEL_ACTIVITY_CREATED:
                    created = fields[0]
                    if created.identifier in self._poured_set:
                        continue                     # корневая локальной комнаты влита парой с комнатой — её запись за ней
                    if entry.returning:
                        activities.kernel_pour_returning_chunks_atomic(entry.returning)
                    self._classify((created,), allow_identity=self._params.mode == LOAD_ADD,
                                   free_after_clear=self._params.mode == LOAD_REPLACE)
                    if created.kind == ROOM and created.isolation == ISOLATION_LOCAL:
                        structures = self._with_root(created)
                    else:                            # оболочка удалённой комнаты — одна, корневая живёт в ребёнке
                        structures = (created,)
                    self._pour_structures(structures)
                elif label == fr.LABEL_ACTIVITY_REMOVED:
                    if self._tail_applies(fields[0]):
                        activities.kernel_finish_activity_atomic(fields[0])
                elif label in TAIL_MESSAGE_LABELS:
                    if self._tail_applies(fields[0]):
                        if entry.returning:
                            activities.kernel_pour_returning_chunks_atomic(entry.returning)
                        self._replay_message(fields[0], label, fields)
                elif label in (fr.LABEL_META_SET, fr.LABEL_META_DELETED):
                    self._replay_meta(label == fr.LABEL_META_DELETED, *fields)
                elif label == fr.LABEL_GLOBAL_SET:
                    self._pour_global(fields[0], fields[1])
                elif label == fr.LABEL_GLOBAL_DELETED:
                    self._pour_global(fields[0], None, delete=True)
            check_deadline()

    def _replay_message(self, target_id, label, fields):
        """Запись хвоста о сообщениях ленты (`fields[0]` — чья лента в снимке) — штатной операцией над лентой
        `target_id`: при вливании это та же активность, при перестройке зеркала — оболочка, чей ребёнок применил снимок."""
        activities = self._activities
        if label == fr.LABEL_MESSAGE_ADDED:
            activities.kernel_pour_message_atomic(target_id, fields[1])
        elif label == fr.LABEL_MESSAGE_INSERTED:
            activities.kernel_pour_message_atomic(target_id, fields[2], fields[1])
        elif label == fr.LABEL_MESSAGE_REMOVED:
            activities.kernel_remove_message_atomic(target_id, fields[1])
        elif label == fr.LABEL_MESSAGE_CHANGED:
            activities.kernel_pour_message_content_atomic(target_id, fields[1])
        elif label == fr.LABEL_MESSAGE_APPENDED:
            for chunk in fields[2]:
                activities.kernel_append_chunk_atomic(target_id, fields[1], chunk)
        elif label == fr.LABEL_MESSAGE_TEXT_EXTENDED:
            activities.kernel_pour_text_extension_atomic(target_id, fields[1], fields[2], fields[3], fields[4], fields[6],
                                                        alias=self._world.chunk_aliases.get(fields[3].value))

    def _with_root(self, room):
        """Локальная комната из хвоста: её корневая рождена тем же окном, хвост несёт обе записи — пара вливается
        при встрече комнаты (`_pour_structures` ждёт комнату и корневую в одном списке), запись корневой за ней —
        пропуск. Корневой нет — невозможное: материализация это отвергла на фазе 1."""
        for frame in self._world.tail:
            for entry in frame:
                if entry.label == fr.LABEL_ACTIVITY_CREATED and entry.fields[0].identifier == room.root_id:
                    return (room, entry.fields[0])
        raise SnapshotReferenceError(f'локальная комната {room.identifier.value} хвоста без корневой {room.root_id}: '
                                     f'материализация обязана была это отвергнуть')

    def _replay_meta(self, delete, carrier_kind, carrier, area, name, owner, *rest, applies=None):
        """Переход меты из хвоста; `applies(id активности)` — касается ли запись того, во что вливаем (по умолчанию —
        ось «изменённые» при добавлении; у перестройки зеркала — лента оболочки)."""
        value = rest[0] if rest else None
        activities = self._activities
        if applies is None:
            applies = self._tail_applies
        if carrier_kind == CARRIER_ACTIVITY:
            if applies(carrier) and activities.kernel_activity_exists_atomic(carrier):
                activities.kernel_pour_meta_atomic(carrier, None, area, name, owner, value, delete=delete)
        elif carrier_kind == CARRIER_MESSAGE:
            found = activities.kernel_find_message_anywhere_long_atomic(carrier)
            if found is not None and applies(found[0]):
                activities.kernel_pour_meta_atomic(found[0], carrier, area, name, owner, value, delete=delete)
        elif carrier_kind == CARRIER_CHUNK:
            found = activities.kernel_find_chunk_anywhere_long_atomic(carrier)
            if found is not None and applies(found[0]):
                meta = found[2].meta
                if delete:
                    meta.apply_raw(MetaMutation(OP_TRY_DELETE, area, name, owner))
                else:
                    meta.restore_pairs_raw(((area, name, owner, value),))
        elif carrier_kind == CARRIER_MODULE:
            modules = self._kernel.modules
            if modules.kernel_module_exists_atomic(carrier):
                meta = modules.kernel_get_module_meta_atomic(carrier)
                if delete:
                    meta.apply_raw(MetaMutation(OP_TRY_DELETE, area, name, owner))
                else:
                    meta.restore_pairs_raw(((area, name, owner, value),))

    # --- воскрешение тел (записка §8.4) ------------------------------------------------------------------------------

    def _restoring(self, activity, body):
        """Синхронное событие «восстанавливается инструментальная активность» с подменой тела и функции-проверки →
        `(тело, проверка, можно ли запускать)`. Тело — подменённое подписчиками или данное владельцем (`None` у
        комнаты). Запуск шёл с функцией-проверкой, а её никто не вернул — предупреждение, исполнение обрывается."""
        result = self._events.kernel_emit_atomic(TOOL_ACTIVITY_RESTORING, ToolRestoringPayload(
            activity_id=activity.id, tool_name=activity.tool_name or '', owner=activity.tool_owner,
            arguments=tuple(activity.arguments), launch_checked=bool(activity.launch_checked), body=body))
        payload = result.payload
        if payload is not None and body is not None and payload.body is not body:
            if not inspect.iscoroutinefunction(payload.body):
                raise TypeError(f'подмена тела воскрешения тула «{activity.tool_name}»: нужна функция-корутина без '
                                f'аргументов, получено {type(payload.body).__name__}')
            body = payload.body
        if not activity.launch_checked:
            return body, None, True
        check = payload.launch_check if payload is not None else None
        if check is not None and inspect.iscoroutinefunction(check):
            return body, check, True
        self._notify(SEVERITY_WARNING, 'snapshots.restore_check_missing',
                     f'активность {activity.id.value} тула «{activity.tool_name}» запускалась с функцией-проверкой; '
                     f'после загрузки снимка её никто не вернул — исполнение обрывается')
        return body, None, False

    def _body_for(self, activity, index):
        """Тело воскрешения `(тело, функция-проверка, тело ли ядра)`: пер-туловая тройка владельца (через событие
        «восстанавливается» — подписчик вправе обернуть) либо спец-корутина ядра (обрыв — тело ядра: на паузе мира его
        запуск не держится, ТЗ 1.15з, вердикт 8)."""
        language = self._kernel.language
        name = activity.tool_name
        owner = activity.tool_owner
        modules = self._kernel.modules
        _owner, i_state, p_states = self._world.tool_states.get(activity.id.value, (owner, None, ()))
        outcome = modules.call_state(owner, 'restore_tool_state', activity, i_state, tuple(p_states), self._params) \
            if owner is not None else None
        if outcome is None:
            self._notify(SEVERITY_WARNING, 'snapshots.restore_owner_missing',
                         f'тул «{name}» (активность {activity.id.value}) принадлежал модулю «{owner}»; модуль '
                         f'«{owner}» не загружен — исполнение завершается с ошибкой')
            _body, check, _allowed = self._restoring(activity, None)
            return (_aborting_body(texts.pick(texts.RESTORE_OWNER_MISSING, language).format(name=name, owner=owner)),
                    check, True)
        body, seconds, error = outcome
        self._manager.report_state_call('тул', f'{owner}:{name}', seconds, error)
        if body is STATE_MISSING or not inspect.iscoroutinefunction(body):
            detail = error if error is not None else f'вернул {type(body).__name__}, нужна функция-корутина без аргументов'
            self._notify(SEVERITY_ERROR, 'snapshots.restore_body_invalid',
                         f'модуль «{owner}» не дал тела для восстановления тула «{name}» (активность '
                         f'{activity.id.value}): {detail}')
            _body, check, _allowed = self._restoring(activity, None)
            return _aborting_body(texts.pick(texts.RESTORE_BODY_INVALID, language).format(
                name=name, owner=owner, error=detail)), check, True
        body, check, allowed = self._restoring(activity, body)
        if not allowed:
            return _aborting_body(texts.pick(texts.RESTORE_CHECK_MISSING, language).format(name=name)), None, True
        return body, check, False

    def _resurrect(self):
        params = self._params
        settings = self._kernel.settings
        threshold = params.jitter_threshold if params.jitter_threshold is not None else settings.snapshot_restore_jitter_threshold
        factor = params.jitter_factor if params.jitter_factor is not None else settings.snapshot_restore_jitter_factor
        tools = self._kernel.tools
        index = 0
        for identifier in self._poured:
            activity = self._activities.kernel_find_activity_atomic(identifier)
            if not isinstance(activity, ToolActivity):
                continue
            ticks = self._world.timeout_ticks.get(activity.id.value, 0)
            if isinstance(activity, RoomActivity):
                _body, check, _allowed = self._restoring(activity, None)
                body = self._shell_body(activity) if isinstance(activity, RemoteRoomActivity) else None
                tools.kernel_restore_execution_atomic(activity, body, check, ticks)
                continue
            body, check, kernel_body = self._body_for(activity, index)
            if index >= threshold and factor > 0:
                share = int.from_bytes(process_random_bytes(_RANDOM_BYTES), 'big') / _RANDOM_SPAN
                body = _jittered_body(body, share * factor * index)
            tools.kernel_restore_execution_atomic(activity, body, check, ticks, kernel_body=kernel_body)
            self._bodies += 1
            index += 1

    # --- финал ---------------------------------------------------------------------------------------------------------

    def _finish(self, epoch, room_id):
        world = self._world
        world.consume()
        skipped = tuple(self._skipped_globals)
        self._events.kernel_emit_atomic(SNAPSHOT_LOADED, SnapshotLoadedPayload(
            mode=self._params.mode, epoch=epoch, world=tuple(self._kernel.globals.store_identity),
            snapshot_world=tuple(world.header.world), snapshot_epoch=world.header.epoch,
            activities=len(self._poured), bodies=self._bodies, renames=dict(world.renames), skipped_globals=skipped))
        return LoadOutcome(self._params.mode, epoch, len(self._poured), self._bodies, dict(world.renames), skipped,
                           room_id)


__all__ = ['SnapshotLoader', 'LoadOutcome', 'CLASS_ADDED', 'CLASS_CHANGED']
