# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Кто кому может писать и какие кнопки у окна (арх gui, «Связи»; ТЗ gui §12; `protocol.md` §5, §6). Фронтенд прав не
разбирает — он просит намерения, а бекенд спрашивает распознаватель по обязательной процедуре.

- **`message_targets {activities}`** / **`message_reach {from}`** — к кому из жителей зоны активность может писать: по
  всем тулам, чей смысл `message` и у которых адресат — аргумент (`get_tool_link_semantics` их модулей), —
  `recognizer_tool_targets(активность, тул, аргумент-адресат, кандидаты)`, объединение; адресаты своей комнаты —
  `targets`, других комнат зоны — `cross`. Подсказка интерфейсу, не защита: вызов всё равно проверяет распознаватель.
- **Возможности** (`caps`): `cancel_waits` — право GUI-активности на `cancel_wait` (`recognizer_is_tool_allowed`) и
  тул есть; `draw_links` / `erase_links` — то же по `graph_add_edge` / `graph_remove_edge` (модуля графов нет — нет и
  кнопок); `empty_task` — живых агентов в зоне не больше `[create_agent].empty_max`; `note_one` / `note_two` — после
  графов (ложь). Полный набор — в `hello`; дальше каждым тактом пересчёт, изменившиеся ключи — уведомлением `caps`.

Распознавателя или функции нет — никому и ничего (кнопки выключены), без заплаток."""
from kernel.activities.errors import ActivityNotFoundError
from kernel.modules import FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC

from modules.gui import state
from modules.gui.handlers import links
from modules.gui.server.commands import FUNCTION, Refused

RECOGNIZER = 'recognizer'
IS_ALLOWED = 'recognizer_is_tool_allowed'
TARGETS = 'recognizer_tool_targets'
#: Возможность → тул, право на который её даёт.
TOOL_CAPS = (('cancel_waits', 'cancel_wait'), ('draw_links', 'graph_add_edge'), ('erase_links', 'graph_remove_edge'))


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

    def _recognizer(self, name, *args):
        """Функция распознавателя по процедуре → ответ; нет модуля или функции — `None`."""
        ctx = self._ctx
        if not ctx.kernel_module_exists_atomic(RECOGNIZER):
            return None
        function_class = next((info.function_class for info in ctx.kernel_get_module_public_functions_atomic(RECOGNIZER)
                               if info.name == name), None)
        if function_class == FUNCTION_ATOMIC:
            return ctx.kernel_call_module_function_atomic(RECOGNIZER, name, *args)
        if function_class == FUNCTION_NON_ATOMIC:
            return ctx.kernel_call_module_function_non_atomic(RECOGNIZER, name, *args)
        return None

    # --- адресаты ---

    def _message_tools(self):
        """Тулы смысла `message` с адресатом в аргументе: (имя, аргумент-адресат)."""
        watch = links.watch()
        out = []
        for info in self._ctx.kernel_get_tools_atomic():
            meaning = watch.semantics(info.name, info.owner)
            if meaning is not None and meaning['kind'] == links.MESSAGE and meaning['target_argument']:
                out.append((info.name, meaning['target_argument']))
        return out

    def _candidates(self):
        return tuple(activity_id.value for activity_id in self._ctx.kernel_get_descendants_atomic(self._server.room_id))

    def _reach_of(self, activity_id, tools, candidates):
        """К кому активность может писать → `{targets: [...], cross: [...]}` (своя комната / другие комнаты зоны)."""
        allowed = set()
        for tool, argument in tools:
            answer = self._recognizer(TARGETS, activity_id, tool, argument, candidates)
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

    async def message_targets(self, args, command):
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

    def caps(self):
        gui = self._server.activity_id
        out = {}
        for key, tool in TOOL_CAPS:
            verdict = self._recognizer(IS_ALLOWED, gui, tool) if self._ctx.kernel_tool_exists_atomic(tool) else None
            out[key] = bool(isinstance(verdict, dict) and verdict.get('allowed'))
        out['empty_task'] = self._server.agents_in_zone() <= state.SETTINGS.create_agent.empty_max
        out['note_one'] = False
        out['note_two'] = False
        return out

    def tick(self):
        """Такт: пересчёт возможностей; изменилось — уведомление `caps` с изменившимися ключами."""
        if not self._server.broadcaster.has_streams():
            return
        current = self.caps()
        previous, self._caps = self._caps, current
        if previous is None:
            return
        changed = {key: value for key, value in current.items() if previous.get(key) != value}
        if changed:
            self._server.broadcaster.queue_notice('caps', changed)

    def snapshot(self):
        """Полный набор для `hello` — свежий. База пересчёта (что уже знают прежние окна) ставится только первой: иначе
        прежние окна пропустили бы изменение; лишний повтор ключа новому окну безвреден."""
        current = self.caps()
        if self._caps is None:
            self._caps = current
        return dict(current)
