# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Кто кому может писать и какие кнопки у окна (арх gui, «Связи»; ТЗ gui §12; `protocol.md` §5, §6). Фронтенд прав не
разбирает — он просит намерения, а бекенд спрашивает распознаватель по обязательной процедуре.

- **`message_targets {activities}`** / **`message_reach {from}`** — к кому из жителей зоны активность может писать: по
  всем тулам, чей смысл `message` и у которых адресат — аргумент (`get_tool_link_semantics` их модулей), —
  `recognizer_tool_targets(активность, тул, аргумент-адресат, кандидаты)`, объединение; адресаты своей комнаты —
  `targets`, других комнат зоны — `cross`. Подсказка интерфейсу, не защита: вызов всё равно проверяет распознаватель.
- **Возможности** (`caps`): `cancel_waits` / `create_agent` / `send_message` — право GUI-активности на `cancel_wait` /
  `create_agent` / тул отправки, которым она действует (`[actions]`), и тул есть (`recognizer_is_tool_allowed`);
  `send_message` выключает и поле ввода, и «написать всем»; `draw_links` / `erase_links` — то же по `graph_add_edge` /
  `graph_remove_edge` или их `_interroom`-парам (модуля графов нет — нет и кнопок); `empty_task` — живых агентов в
  зоне не больше `[create_agent].empty_max`; `note_one` / `note_two` — описание связи по умолчанию (`texts.py`).
  Права спрашиваются не тактом (решение архитектора 26.10): полный набор — в `hello` при подключении окна, дальше — по событиям «права изменились» (своей
  GUI), «агент родился / умер» (зона), смена `[actions]`; изменившиеся ключи — уведомлением `caps`.

Распознавателя или функции нет — никому и ничего (кнопки выключены), без заплаток."""
from kernel.activities.errors import ActivityNotFoundError
from kernel.entities.activity import AGENT, ISOLATION_CONTAINER, ISOLATION_PROCESS
from kernel.entities.identifiers import Identifier, IdentifierError
from kernel.modules import FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC, remote_control
from kernel.modules.errors import ModuleNotLoadedError, ModuleUnloadingError, PublicFunctionNotFoundError
from sync.threads import run_blocking

from modules.gui import state, texts
from modules.gui.handlers import links
from modules.gui.server import actions
from modules.gui.server.commands import FUNCTION, Refused

RECOGNIZER = 'recognizer'
IS_ALLOWED = 'recognizer_is_tool_allowed'
TARGETS = 'recognizer_tool_targets'
HISTORICAL_TARGETS = 'recognizer_historical_tool_targets'
#: Читатель формата I/P одинаков для кадров любого поставщика.
POSITION_READER = 'recorder'
PREPARE_POSITION = 'recorder_prepare_position_frames'
#: Возможность → тул, право на который её даёт.
#: Связи — тулы парами (письмо сессии графов 02.11): обычный (своя комната) и `_interroom` (между комнатами); кнопка есть,
#: если есть право хотя бы на один из пары. Кого с кем можно соединить — по ограничениям права (`link_targets`).
TOOL_CAPS = (('cancel_waits', ('cancel_wait',)), ('draw_links', ('graph_add_edge', 'graph_add_edge_interroom')),
             ('erase_links', ('graph_remove_edge', 'graph_remove_edge_interroom')))
CREATE_AGENT = 'create_agent'


@remote_control
class PositionProgress:
    """Проверка актуальности между кадрами и запросами одного пакета распознавателя."""

    def __init__(self, check):
        self._check = check

    def check_non_atomic(self):
        self._check()


def call_sync(ctx, module, name, *args):
    """Синхронная публичная функция модуля по обязательной процедуре (загружен? есть? класс?) → ответ; нет модуля или
    функции (или она асинхронная) — `None`."""
    if not ctx.kernel_module_exists_atomic(module):
        return None
    function_class = next((info.function_class for info in ctx.kernel_get_module_public_functions_atomic(module)
                           if info.name == name), None)
    if function_class == FUNCTION_ATOMIC:
        return ctx.kernel_call_module_function_atomic(module, name, *args)
    if function_class == FUNCTION_NON_ATOMIC:
        return ctx.kernel_call_module_function_non_atomic(module, name, *args)
    return None


class Reach:
    def __init__(self, ctx, server, contracts):
        self._ctx = ctx
        self._server = server
        self._contracts = contracts
        self._caps = None

    def register(self, commands):
        commands.add('message_targets', FUNCTION, self.message_targets)
        commands.add('message_reach', FUNCTION, self.message_reach)

    # --- обязательная процедура ---

    def recognizer(self, name, *args):
        """Функция распознавателя по процедуре → ответ; нет модуля или функции — `None`."""
        return call_sync(self._ctx, RECOGNIZER, name, *args)

    # --- адресаты ---

    def _message_tools(self):
        """Тулы смысла `message` с адресатом в аргументе: (имя, аргумент-адресат, модуль)."""
        watch = links.watch()
        out = []
        for info in self._ctx.kernel_get_tools_atomic():
            meaning = watch.semantics(info.name, info.owner)
            if meaning is not None and meaning['kind'] == links.MESSAGE and meaning['target_argument']:
                out.append((info.name, meaning['target_argument'], info.owner))
        return out

    def _candidates(self):
        return self._server.zone.candidates()            # вся зона, со вложенными комнатами (кеш `zone.py`)

    def _reach_of(self, activity_id, tools, candidates):
        """К кому активность может писать → `{targets: [...], cross: [...]}` (своя комната / другие комнаты зоны)."""
        allowed = set()
        for tool, argument, _owner in tools:
            answer = self.recognizer(TARGETS, activity_id, tool, argument, candidates)
            if isinstance(answer, (list, tuple)):
                allowed.update(str(item.value if hasattr(item, 'value') else item) for item in answer)
        allowed.discard(activity_id.value)
        own_room = self._ctx.kernel_get_activity_info_atomic(activity_id).room_id
        same, cross = [], []
        for value in sorted(allowed):
            try:
                room = self._ctx.kernel_get_activity_info_atomic(self._contracts.activity(value)).room_id
            except (Refused, ActivityNotFoundError):
                continue                                     # адресат ушёл или вне зоны — не показываем
            (same if room == own_room else cross).append(value)
        return {'targets': same, 'cross': cross}

    def _recorded_rights(self, world, activities, current):
        """Проверить адресатов и комнаты по одному записанному миру, вне цикла событий GUI."""
        ctx = self._ctx
        if not ctx.kernel_module_exists_atomic(RECOGNIZER) or not any(
                info.name == HISTORICAL_TARGETS and info.function_class == FUNCTION_NON_ATOMIC
                for info in ctx.kernel_get_module_public_functions_atomic(RECOGNIZER)):
            raise Refused('unavailable')
        catalog = world.get('recognizer')
        if not isinstance(catalog, dict) or not isinstance(catalog.get('tools'), dict):
            raise Refused('unavailable')
        recorded_hashes = world['module_hashes']
        current_hashes = ctx.kernel_get_module_hashes_atomic()
        residents = {identifier: record for identifier, record in world['activities'].items() if record['alive']}
        incomplete = world['selection'] is not None or any(
            record['isolation'] in (ISOLATION_PROCESS, ISOLATION_CONTAINER) for record in residents.values())
        tools = []
        for name, argument, owner in self._message_tools():
            if name not in catalog['tools']:
                continue
            if recorded_hashes.get(owner) is None or recorded_hashes[owner] != current_hashes.get(owner):
                incomplete = True
                continue
            tools.append((name, argument))
        candidates = tuple(residents)
        senders = {}
        for value in residents if activities is None else activities:
            if not isinstance(value, str) or value in senders:
                continue
            sender = residents.get(value)
            if sender is None or sender['kind'] != AGENT:
                continue
            try:
                senders[value] = Identifier.parse(value)
            except IdentifierError:
                continue
        allowed_by_id = {value: set() for value in senders}
        queries = tuple((activity_id, tool, argument) for activity_id in senders.values() for tool, argument in tools)
        if queries:
            current()
            try:
                answers = ctx.kernel_call_module_function_non_atomic(
                    RECOGNIZER, HISTORICAL_TARGETS, queries, candidates, world=world, progress=PositionProgress(current))
            except (ModuleNotLoadedError, ModuleUnloadingError, PublicFunctionNotFoundError):
                raise Refused('unavailable') from None
            current()
            for (sender, _, _), result in zip(queries, answers):
                if result['status'] != 'ok':
                    incomplete = True
                    continue
                allowed_by_id[sender.value].update(str(getattr(item, 'value', item)) for item in result['targets'])
        rights = {}
        for value, allowed in allowed_by_id.items():
            allowed.discard(value)
            same, cross = [], []
            room = residents[value]['room']
            for target in sorted(allowed & residents.keys()):
                (same if residents[target]['room'] == room else cross).append(target)
            rights[value] = {'targets': same, 'cross': cross}
        return {'rights': rights, 'incomplete': incomplete}

    def _archive_targets(self, frames, activities, current):
        """Читать факты только для уже показанной позиции, которая запросила связи."""
        current()
        ctx = self._ctx
        if not ctx.kernel_module_exists_atomic(POSITION_READER) or not any(
                info.name == PREPARE_POSITION and info.function_class == FUNCTION_NON_ATOMIC
                for info in ctx.kernel_get_module_public_functions_atomic(POSITION_READER)):
            raise Refused('unavailable')
        try:
            world = ctx.kernel_call_module_function_non_atomic(
                POSITION_READER, PREPARE_POSITION, frames, progress=PositionProgress(current))
        except (ModuleNotLoadedError, ModuleUnloadingError, PublicFunctionNotFoundError):
            raise Refused('unavailable') from None
        current()
        if world is None:
            raise Refused('unavailable')
        return self._recorded_rights(world, activities, current)

    async def message_targets(self, args, command):
        windows = self._server.windows
        if 'world_view_shown' in args:
            proof = args['world_view_shown']
            entry = windows.shown_view(command, proof)
            frames = entry.archive_frames
            if not frames:
                raise Refused('unavailable')
            activities = args.get('activities')
            if activities is not None and not isinstance(activities, (list, tuple)):
                raise Refused('bad_command')

            def current():
                if windows.shown_view(command, proof).archive_frames is not frames:
                    raise Refused('stale_world_view')

            result = await run_blocking(self._archive_targets, frames, activities, current,
                                        sanity=self._server.is_alive)
            current()
            return result
        if windows.has_view(command.session.id):
            raise Refused('stale_world_view')
        tools, candidates = self._message_tools(), self._candidates()
        rights = {}
        for value in args.get('activities') or ():
            activity_id = self._contracts.activity(value)
            try:
                rights[activity_id.value] = self._reach_of(activity_id, tools, candidates)
            except ActivityNotFoundError:
                continue
        return {'rights': rights}

    async def message_reach(self, args, command):
        activity_id = self._contracts.activity(args.get('from'))
        reach = self._reach_of(activity_id, self._message_tools(), self._candidates())
        return {'targets': reach['targets'] + reach['cross']}

    # --- возможности ---

    def _rights(self):
        """Возможности по правам GUI-активности: право на тул (`recognizer_is_tool_allowed`) и тул есть."""
        gui = self._server.activity_id
        tools = dict(TOOL_CAPS)
        tools['create_agent'] = (CREATE_AGENT,)
        tools['send_message'] = (actions.chosen_tool(self._ctx, self._server, 'send_message', 'send_message'),)
        out = {}
        for key, names in tools.items():
            out[key] = any(self._allowed(gui, tool) for tool in names)
        return out

    def _allowed(self, gui, tool):
        verdict = self.recognizer(IS_ALLOWED, gui, tool) if self._ctx.kernel_tool_exists_atomic(tool) else None
        return bool(isinstance(verdict, dict) and verdict.get('allowed'))

    def _empty_task(self):
        return {'empty_task': self._server.agents_in_zone() <= state.SETTINGS.create_agent.empty_max}

    def _publish(self, part):
        """Свежие значения части ключей → изменившиеся — общим уведомлением `caps` (окна знают прежние из `hello`)."""
        if self._caps is None:
            return                                           # окон ещё не было: всё уйдёт в `hello`
        changed = {key: value for key, value in part.items() if self._caps.get(key) != value}
        if changed:
            self._caps.update(changed)
            self._server.broadcaster.queue_notice('caps', changed)

    def rights_changed(self):
        """Права GUI-активности изменились (событие модуля ролей) или выбор тула пары (`[actions]`) — переспросить."""
        self._publish(self._rights())

    def agents_changed(self):
        """В зоне родился или умер агент — «создать без задачи» могло измениться."""
        self._publish(self._empty_task())

    def snapshot(self):
        """Полный набор для `hello`: права спрашиваются один раз — при подключении окна; дальше — только по событиям
        («права изменились», рождение и смерть агентов, смена `[actions]`). Свежий набор отличается от того, что знают
        прежние окна, — им изменившиеся ключи тем же уведомлением `caps`."""
        current = {**self._rights(), **self._empty_task(), 'note_one': texts.LINK_NOTE_ONE,
                   'note_two': texts.LINK_NOTE_TWO}
        if self._caps is None:
            self._caps = dict(current)
        else:
            self._publish(current)
        return dict(current)
