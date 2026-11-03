# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Связи окна (арх gui «Связи», v26.164: тулы парами; `protocol.md` §5): фронтенд просит намерения, о тулах и правах он
не знает.

- **`link_targets`** (Ф) — с кем можно: `{mode: 'one', from: X}` — к кому от X натянуть стрелку; `{mode: 'two'}` — кто
  может быть концом двусторонней; `{mode: 'erase'}` — концы, связь которых окно вправе стереть, и ожидания, которые
  вправе прервать. Ответ — цели `{activities: [id]}`. Нода B подходит X, если (1) GUI-активность вправе позвать тул пары
  с X и B (`recognizer_tool_targets` по `to_activity_id` при известном `from_activity_id`; оба конца в комнате окна —
  тул без `_interroom`, иначе — с ним), (2) модуль ролей подтверждает, что право X можно расширить на B
  (`roles_check_extend_tool_argument_limit` на тул отправки, который выбрал бы граф). Кандидаты — жители зоны окна.
- **`link_add`** (Т) — «X пишет Y» (`forward`) или «X и Y общаются» (`both`): уже можно — ничего не зовёт; иначе один
  вызов тула пары лентой GUI-активности с недостающим направлением и описанием (текст человека или умолчание на языке
  системы); после успеха — письма обоим агентам: сверху текст человека, ниже — кто кому и каким тулом.
- **`link_remove`** (Т) — связь целиком: тул пары с `direction = both` и письма обоим, если было что снимать.

Результат на экране приходит штатно: права изменились → фронтенд переспрашивает `message_targets` → линия."""
from kernel.activities.errors import ActivityNotFoundError

from modules.gui import texts
from modules.gui.server.calls import DONE
from modules.gui.server.commands import FUNCTION, TOOL, Refused
from modules.gui.server.reach import RECOGNIZER, call_sync

ROLES = 'roles'
ADD, REMOVE = 'graph_add_edge', 'graph_remove_edge'
INTERROOM = '_interroom'
SEND, SEND_INTERROOM = 'send_message', 'send_message_interroom'
TARGET_ARGUMENT = 'target_activity_id'
FROM_ARGUMENT, TO_ARGUMENT = 'from_activity_id', 'to_activity_id'
CANCEL_WAIT = 'cancel_wait'
FORWARD, BOTH = 'forward', 'both'

class LinkIntents:
    def __init__(self, ctx, server, contracts, tool_intents):
        self._ctx = ctx
        self._server = server
        self._contracts = contracts
        self._tools = tool_intents

    def register(self, commands):
        commands.add('link_targets', FUNCTION, self.targets)
        commands.add('link_add', TOOL, self.add)
        commands.add('link_remove', TOOL, self.remove)

    # --- общее ---

    def _info(self, activity_id):
        return self._ctx.kernel_get_activity_info_atomic(activity_id)

    def _pair_tool(self, plain, x, y):
        """Тул пары под концы: оба в комнате окна — без `_interroom`, иначе — с ним."""
        room = self._server.room_id
        same = self._info(x).room_id == room and self._info(y).room_id == room
        return plain if same else plain + INTERROOM

    @staticmethod
    def _send_tool(x, y, info):
        return SEND if info(x).room_id == info(y).room_id else SEND_INTERROOM

    def _candidates(self):
        """Жители зоны окна — агенты и тулы (id текстом)."""
        out = []
        for activity_id in self._ctx.kernel_get_descendants_atomic(self._server.room_id):
            if activity_id != self._server.activity_id:
                out.append(activity_id)
        return out

    def _allowed_targets(self, tool, argument, candidates, known=None):
        """Кандидаты, которых GUI-активность может подставить в аргумент тула (тула нет — никто)."""
        if not candidates or not self._ctx.kernel_tool_exists_atomic(tool):
            return set()
        answer = call_sync(self._ctx, RECOGNIZER, 'recognizer_tool_targets', self._server.activity_id, tool, argument,
                           tuple(item.value for item in candidates), known)
        return {str(item.value if hasattr(item, 'value') else item) for item in answer or ()}

    def _can_write(self, x, y):
        """Может ли X уже писать Y (тул отправки, который выбрал бы граф)."""
        tool = self._send_tool(x, y, self._info)
        verdict = call_sync(self._ctx, RECOGNIZER, 'recognizer_check_tool_call', x, tool, {TARGET_ARGUMENT: y.value})
        return bool(isinstance(verdict, dict) and verdict.get('checked') and verdict.get('allowed'))

    def _extendable(self, x, y):
        """Модуль ролей подтверждает, что право X можно расширить на Y (нет модуля ролей — нельзя)."""
        if not self._ctx.kernel_module_exists_atomic(ROLES):
            return False
        reason = call_sync(self._ctx, ROLES, 'roles_check_extend_tool_argument_limit', x,
                           self._send_tool(x, y, self._info), TARGET_ARGUMENT, y.value)
        return reason is None

    def _who(self, activity_id, case):
        kind = 'tool' if self._info(activity_id).kind == 'tool' else 'agent'
        return texts.text(f'kind_{kind}_{case}', id=activity_id.value)

    # --- с кем можно ---

    async def targets(self, args, command):
        mode = args.get('mode')
        candidates = self._candidates()
        if mode == 'one':
            x = self._contracts.activity(args.get('from'))
            others = [c for c in candidates if c != x]
            plain = [c for c in others if self._pair_tool(ADD, x, c) == ADD]
            cross = [c for c in others if self._pair_tool(ADD, x, c) != ADD]
            known = {FROM_ARGUMENT: x.value}
            allowed = (self._allowed_targets(ADD, TO_ARGUMENT, plain, known)
                       | self._allowed_targets(ADD + INTERROOM, TO_ARGUMENT, cross, known))
            ok = [c.value for c in others if c.value in allowed and self._extendable(x, c)]
            return {'links': {'activities': sorted(ok)}}
        if mode in ('two', 'erase'):
            plain = ADD if mode == 'two' else REMOVE
            ends = set()
            for tool in (plain, plain + INTERROOM):
                ends |= (self._allowed_targets(tool, FROM_ARGUMENT, candidates)
                         & self._allowed_targets(tool, TO_ARGUMENT, candidates))
            out = {'links': {'activities': sorted(ends)}}
            if mode == 'erase':
                out['waits'] = {'activities': sorted(self._allowed_targets(CANCEL_WAIT, TARGET_ARGUMENT, candidates))}
            return out
        raise Refused('bad_command', 'mode — one, two или erase')

    # --- нарисовать / стереть ---

    def _ends(self, args):
        x, y = self._contracts.activity(args.get('from')), self._contracts.activity(args.get('to'))
        if x == y:
            raise Refused('bad_pair')
        return x, y

    async def add(self, args, command):
        x, y = self._ends(args)
        direction = args.get('direction') or FORWARD
        if direction not in (FORWARD, BOTH):
            raise Refused('bad_command', 'direction — forward или both')
        note = str(args.get('note') or '').strip()

        async def job():
            try:
                need_xy, need_yx = not self._can_write(x, y), direction == BOTH and not self._can_write(y, x)
            except ActivityNotFoundError:
                return 'refused', 'activity_gone', '', None
            if not need_xy and not need_yx:
                return DONE, None, '', {'added': []}           # уже можно — ничего не зовём
            ends = (x, y) if need_xy else (y, x)
            way = BOTH if need_xy and need_yx else FORWARD
            description = note or (texts.text('link_default_two') if way == BOTH else
                                   texts.text('link_default_one', to=self._who(ends[1], 'dat')))
            tool = self._pair_tool(ADD, x, y)
            outcome = await self._server.calls.run(tool, ((FROM_ARGUMENT, ends[0].value), (TO_ARGUMENT, ends[1].value),
                                                          ('description', description), ('direction', way)))
            if outcome.status != DONE:
                return outcome.status, outcome.reason, outcome.text, None
            if way == BOTH:
                letters = [(x, texts.text('link_dialog', other=self._who(y, 'ins'), tool=self._send_tool(x, y, self._info))),
                           (y, texts.text('link_dialog', other=self._who(x, 'ins'), tool=self._send_tool(y, x, self._info)))]
            else:
                s, t = ends
                letters = [(s, texts.text('link_can_write', to=self._who(t, 'dat'), tool=self._send_tool(s, t, self._info))),
                           (t, texts.text('link_can_be_written', who=self._who(s, 'nom')))]
            # текст человека — сверху; получателю односторонней — только факт
            await self._letters([(who, (note + '\n\n' + line) if note and (way == BOTH or who == ends[0]) else line)
                                 for who, line in letters])
            added = ([f'{x.value}>{y.value}'] if need_xy else []) + ([f'{y.value}>{x.value}'] if need_yx else [])
            return DONE, None, '', {'added': added}
        return self._tools._accept(command, job)

    async def remove(self, args, command):
        x, y = self._ends(args)

        async def job():
            try:
                had_xy, had_yx = self._can_write(x, y), self._can_write(y, x)
            except ActivityNotFoundError:
                return 'refused', 'activity_gone', '', None
            if not had_xy and not had_yx:
                return DONE, None, '', {'removed': []}
            outcome = await self._server.calls.run(self._pair_tool(REMOVE, x, y), (
                (FROM_ARGUMENT, x.value), (TO_ARGUMENT, y.value), ('direction', BOTH)))
            if outcome.status != DONE:
                return outcome.status, outcome.reason, outcome.text, None
            if had_xy and had_yx:
                letters = [(x, texts.text('link_no_more_dialog', other=self._who(y, 'ins'))),
                           (y, texts.text('link_no_more_dialog', other=self._who(x, 'ins')))]
            else:
                s, t = (x, y) if had_xy else (y, x)
                who = self._who(s, 'nom')
                letters = [(s, texts.text('link_no_more_write', to=self._who(t, 'dat'))),
                           (t, texts.text('link_no_more_written', who=who[:1].upper() + who[1:]))]
            await self._letters(letters)
            removed = ([f'{x.value}>{y.value}'] if had_xy else []) + ([f'{y.value}>{x.value}'] if had_yx else [])
            return DONE, None, '', {'removed': removed}
        return self._tools._accept(command, job)

    async def _letters(self, letters):
        """Письма агентам от GUI-активности тулом отправки окна (`[actions]`); не дошло — не повод отменять связь."""
        for target, line in letters:
            try:
                tool = self._tools._tool_for('send_message', 'send_message', target)
            except (Refused, ActivityNotFoundError):
                continue
            await self._server.calls.run(tool, ((TARGET_ARGUMENT, target.value), ('text', line)))
