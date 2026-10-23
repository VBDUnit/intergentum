# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Команды-тулы (ТЗ gui §9.3–§9.4; `protocol.md` §5, класс «Т»): действие человека, меняющее мир, — вызов тула лентой
своей GUI-активности. Ответ команде — `accepted` сразу; итог — личным уведомлением `command_result` (`request`,
`status`, `reason`, `text`, `value`) в сессию-источник, когда тул ответил.

«Контекст действия пользователя» (решение архитектора 23.10, В8): функциям договора, вызванным действием человека
(щелчок пункта меню, бросок палитры, правка вкладки), gui передаёт именованный аргумент `action`, если функция его
принимает; `await action.run_tool(тул, аргументы)` печатает вызов лентой GUI-активности и возвращает итог
`{status, reason, text, activity}`. Объект действителен только во время вызова функции.

Какой тул пары зовёт GUI (обычный или `_interroom`) — настройка `[actions]`, по умолчанию межкомнатный (решение
архитектора 23.10)."""
from kernel.notifications import SEVERITY_WARNING

from modules.gui import state
from modules.gui import texts
from modules.gui.server import channel
from modules.gui.server.calls import DONE, REFUSED
from modules.gui.server.commands import TOOL, Refused

INTERROOM = 'interroom'


class ActionClosedError(RuntimeError):
    """Контекст действия вызван после того, как функция договора вернула управление."""


class Action:
    """Контекст действия пользователя: печать вызовов тулов от имени этой GUI-активности."""

    __slots__ = ('_calls', '_open')

    def __init__(self, calls):
        self._calls = calls
        self._open = True

    def close(self):
        self._open = False

    async def run_tool(self, tool, arguments):
        if not self._open:
            raise ActionClosedError('контекст действия пользователя закрыт: печатать вызовы можно только во время '
                                    'вызова функции договора, в который он передан')
        outcome = await self._calls.run(tool, tuple((str(name), str(value)) for name, value in dict(arguments).items()))
        return {'status': outcome.status, 'reason': outcome.reason, 'text': outcome.text, 'activity': outcome.activity}


def outcome_value(outcome):
    return {'activity': outcome.activity} if outcome.activity else None


class ToolIntents:
    def __init__(self, ctx, server, contracts):
        self._ctx = ctx
        self._server = server
        self._contracts = contracts

    def register(self, commands):
        for name, handler in (('send_message', self.send_message), ('create_agent', self.create_agent),
                              ('change_language', self.change_language), ('wait_cancel', self.wait_cancel),
                              ('palette_drop', self.palette_drop)):
            commands.add(name, TOOL, handler)

    # --- общее ---

    def _accept(self, command, job):
        """Принять команду: работа — ребёнком тела тула, итог — `command_result` в сессию-источник."""
        async def run():
            status, reason, text, value = await job()
            notice = {'request': command.request_id, 'status': status, 'reason': reason, 'text': text, 'value': value}
            self._server.broadcaster.send_personal(command.session, channel.notice(None, 'command_result', notice))
        self._server.spawn(run(), f'gui-command:{command.request_id}')
        return None

    async def _call(self, tool, arguments):
        outcome = await self._server.calls.run(tool, tuple(arguments))
        return outcome.status, outcome.reason, outcome.text, outcome_value(outcome)

    def _tool_for(self, action, plain, target=None):
        """Тул пары по настройке `[actions]`; обычный тул чужую комнату не видит — отказ до печати."""
        if getattr(state.SETTINGS.actions, action) == INTERROOM:
            return plain + '_interroom'
        if target is not None:
            room = self._ctx.kernel_get_activity_info_atomic(target).room_id
            if room != self._server.room_id:
                raise Refused('out_of_room')
        return plain

    @staticmethod
    def _text_of(args):
        parts = []
        for chunk in args.get('chunks') or ():
            if not isinstance(chunk, dict):
                continue
            if chunk.get('kind') == 'text':
                parts.append(str(chunk.get('text', '')))
            elif chunk.get('kind') == 'upload':
                raise Refused('unavailable')                     # мешок загрузок — Э6
        return '\n'.join(part for part in parts if part)

    # --- намерения ---

    async def send_message(self, args, command):
        target = self._contracts.activity(args.get('activity'))
        text = self._text_of(args)
        if not text:
            raise Refused('empty_message')
        tool = self._tool_for('send_message', 'send_message', target)
        return self._accept(command, lambda: self._call(tool, (('target_activity_id', target.value), ('text', text))))

    def _agents_in_zone(self):
        count = 0
        for activity_id in self._ctx.kernel_get_descendants_atomic(self._server.room_id):
            if self._ctx.kernel_get_activity_info_atomic(activity_id).kind == 'agent':
                count += 1
        return count

    async def create_agent(self, args, command):
        task = str(args.get('task') or '').strip()
        if not task:
            settings = state.SETTINGS.create_agent
            if self._agents_in_zone() > settings.empty_max:
                raise Refused('task_required')
            task = self._ctx.kernel_try_render_text_non_atomic(settings.empty_task)
            if not task:
                self._ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.empty_task_invalid', None)
                raise Refused('bad_empty_task')
        role = state.SETTINGS.create_agent.role
        return self._accept(command, lambda: self._call('create_agent', (('role', role), ('task', task))))

    async def change_language(self, args, command):
        language = str(args.get('language') or '')
        if language not in texts.LANGUAGES + ('auto',):
            raise Refused('language_unsupported')

        async def job():
            result = await self._call('change_language', (('language', language),))
            pending = self._ctx.kernel_config_pending_atomic()
            for server in state.SERVERS.values_snapshot():
                server.broadcaster.queue_notice('system', {'kernel_language': texts.language(),
                                                           'languages': list(texts.LANGUAGES),
                                                           'language_next': pending.get('kernel_language')})
            return result
        return self._accept(command, job)

    async def wait_cancel(self, args, command):
        target = self._contracts.activity(args.get('tool'))
        return self._accept(command, lambda: self._call('cancel_wait', (('target_activity_id', target.value),)))

    async def palette_drop(self, args, command):
        palette = self._contracts.palette_of(args)
        activity_id = self._contracts.activity(args.get('activity'))
        item = args.get('item')

        async def job():
            action = Action(self._server.calls)
            try:
                answer = await self._contracts.call(palette.module, 'gui_palette_drop', palette.palette, item, activity_id,
                                                    self._contracts.context(command), action=action)
            except Refused as refusal:
                return REFUSED, refusal.reason, refusal.text, None
            finally:
                action.close()
            answer = answer or {}
            if 'error' in answer:
                return REFUSED, 'denied', str(answer['error']), None
            return await self.chain(answer.get('calls') or ())
        return self._accept(command, job)

    async def chain(self, calls):
        """Цепочка `calls` (канон палитр): по очереди, следующий — после итога предыдущего; отказ — стоп, итог цепочки —
        итог упавшего; `"$N"` в аргументах — id активности, рождённой N-м вызовом."""
        born = []
        last = (DONE, None, '', None)
        for entry in calls:
            arguments = []
            for name, value in dict(entry.get('args') or {}).items():
                text = str(value)
                if text.startswith('$') and text[1:].isdigit():
                    index = int(text[1:]) - 1
                    if index < 0 or index >= len(born) or born[index] is None:
                        return REFUSED, 'no_target', text, None
                    text = born[index]
                arguments.append((str(name), text))
            outcome = await self._server.calls.run(str(entry.get('tool')), tuple(arguments))
            born.append(outcome.activity)
            last = (outcome.status, outcome.reason, outcome.text, outcome_value(outcome))
            if outcome.status != DONE:
                return last
        return last
