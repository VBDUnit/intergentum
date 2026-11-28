# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Команды-тулы (ТЗ gui §9.3–§9.4; `protocol.md` §5, класс «Т»): действие человека, меняющее мир, — вызов тула лентой
своей GUI-активности. Ответ команде — `accepted` сразу; итог — личным уведомлением `command_result` (`request`,
`status`, `reason`, `text`, `value`) в сессию-источник, когда тул ответил.

«Контекст действия пользователя» (решение архитектора 23.10, В8): функциям договора, вызванным действием человека
(щелчок пункта меню, бросок палитры, правка вкладки), gui передаёт именованный аргумент `action`, если функция его
принимает; `await action.run_tool_async(тул, аргументы)` печатает вызов лентой GUI-активности и возвращает итог
`{status, reason, text, activity}`. Объект действителен только во время вызова функции. Это пульт (канон 060 «Пульты»,
v26.94–v26.96): метод — с постфиксом класса. Декоратора `@remote_control` в коде ядра ещё нет — гашение после вызова
gui делает сам (`ActionClosedError`); с декоратором его будет гасить ядро.

Какой тул пары зовёт GUI (обычный или `_interroom`) — настройка `[actions]`, по умолчанию межкомнатный (решение
архитектора 23.10); GUI, которая не корень своей комнаты, всегда зовёт обычный (решение 24.10: её права слабые, а
межкомнатным тулам нужно прямое сильное)."""
import asyncio

from kernel.entities.chunks import TextChunk
from kernel.notifications import SEVERITY_WARNING
from kernel.render import TextRenderOptions

from modules.gui import state
from modules.gui import texts
from modules.gui.server import channel, edits
from modules.gui.server.calls import DONE, REFUSED
from modules.gui.server.commands import TOOL, Refused
from modules.gui.server.custom_tabs import opener

#: Рендер текста агенту без задачи: шаблон выбирает язык условием по `global.kernel_language` — подстановка
#: глобальных у рендера ядра по умолчанию выключена, без неё условие всегда ложно (приветствие всегда английское).
EMPTY_TASK_RENDER = TextRenderOptions(substitute_globals=True)

INTERROOM = 'interroom'


class ActionClosedError(RuntimeError):
    """Контекст действия вызван после того, как функция договора вернула управление."""


class Action:
    """Контекст действия пользователя (пульт): печать вызовов тулов от имени этой GUI-активности и просьбы к окну, откуда
    пришло действие, — открыть вкладку модуля, которому пульт выдан (`opener` — `custom_tabs.opener`; нет — окна нет)."""

    __slots__ = ('_calls', '_open', '_opener')

    def __init__(self, calls, opener=None):
        self._calls = calls
        self._open = True
        self._opener = opener

    def close(self):
        self._open = False

    def _check(self):
        if not self._open:
            raise ActionClosedError('контекст действия пользователя закрыт: пультом можно пользоваться только во время '
                                    'вызова функции договора, в который он передан')

    def open_custom_tab(self, tab, data=None):
        """Открыть свою вкладку `.gui/custom_tabs/<tab>/` в окне, откуда пришло действие (открыта — встаёт вперёд);
        `data` — значение 078, вкладка получит его (`api.opened`, событие `open`). Вкладки нет — `LookupError`."""
        self._check()
        if self._opener is None:
            raise LookupError('у этого действия нет окна: открыть вкладку некому')
        self._opener(tab, data)

    async def run_tool_async(self, tool, arguments):
        self._check()
        outcome = await self._calls.run(tool, tuple((str(name), str(value)) for name, value in dict(arguments).items()))
        return {'status': outcome.status, 'reason': outcome.reason, 'text': outcome.text, 'activity': outcome.activity}


def chosen_tool(ctx, server, action, plain):
    """Каким тулом пары действует GUI: по настройке `[actions]`; межкомнатный — только у GUI-активности, которая корень
    своей комнаты (решение архитектора 24.10: вложенной GUI — обычные тулы)."""
    if getattr(state.SETTINGS.actions, action) == INTERROOM \
            and ctx.kernel_get_activity_info_atomic(server.activity_id).is_root:
        return plain + '_interroom'
    return plain


def outcome_value(outcome):
    return {'activity': outcome.activity} if outcome.activity else None


class ToolIntents:
    def __init__(self, ctx, server, contracts):
        self._ctx = ctx
        self._server = server
        self._contracts = contracts

    def register(self, commands):
        for name, handler in (('send_message', self.send_message), ('message_all', self.message_all),
                              ('create_agent', self.create_agent),
                              ('change_language', self.change_language), ('wait_cancel', self.wait_cancel),
                              ('palette_drop', self.palette_drop), ('edit_message', self.edit_message),
                              ('delete_message', self.delete_message)):
            commands.add(name, TOOL, handler)

    # --- общее ---

    def _accept(self, command, job):
        """Принять команду: работа — ребёнком тела тула, итог — `command_result` в сессию-источник."""
        async def run():
            status, reason, text, value = await job()
            notice = {'request': command.request_id, 'status': status, 'reason': reason, 'text': text, 'value': value}
            self._server.broadcaster.send_result(command.session, command.request_id,
                                                 channel.notice(None, 'command_result', notice))
        self._server.spawn(run(), f'gui-command:{command.request_id}')
        return None

    async def _call(self, tool, arguments):
        outcome = await self._server.calls.run(tool, tuple(arguments))
        return outcome.status, outcome.reason, outcome.text, outcome_value(outcome)

    def _tool_for(self, action, plain, target=None):
        """Тул пары (`chosen_tool`); обычный тул чужую комнату не видит — отказ до печати."""
        tool = chosen_tool(self._ctx, self._server, action, plain)
        if tool != plain:
            return tool
        if target is not None:
            room = self._ctx.kernel_get_activity_info_atomic(target).room_id
            if room != self._server.room_id:
                raise Refused('out_of_room')
        return plain

    def _parts_of(self, args, command):
        """Части сообщения окна по порядку. Загрузки проверяются до приёма команды, ожидание — в её задаче."""
        parts = []
        for chunk in args.get('chunks') or ():
            if not isinstance(chunk, dict):
                continue
            if chunk.get('kind') == 'text':
                text = str(chunk.get('text', ''))
                if text:
                    parts.append(('text', text))
            elif chunk.get('kind') == 'upload':
                upload = chunk.get('upload')
                self._server.uploads.check(upload, command.session)
                parts.append(('upload', upload))
        return tuple(parts)

    async def _message_parts(self, parts, command):
        """Первый текст можно передать аргументом `text`. Остальные части идут по порядку в `chunks`."""
        text = ''
        if parts[0][0] == 'text':
            text = parts[0][1]
            parts = parts[1:]
        chunks = []
        for kind, value in parts:
            if kind == 'text':
                chunks.append(TextChunk(value))
            else:
                chunks.append(await self._server.uploads.take(value, command.session))
        return text, tuple(chunks)

    async def _attachments(self, uploads, command):
        """Чанки загрузок (дождаться конца каждой) → кортеж чанков; отказ — `Refused`."""
        return tuple([await self._server.uploads.take(upload, command.session) for upload in uploads])

    async def _call_with(self, tool, arguments, uploads, argument, command):
        """Дождаться загрузок и вызвать тул с двоичными вложениями."""
        try:
            chunks = await self._attachments(uploads, command)
        except Refused as refusal:
            return REFUSED, refusal.reason, refusal.text or '', None
        outcome = await self._run(tool, arguments, chunks, argument)
        return outcome.status, outcome.reason, outcome.text, outcome_value(outcome)

    async def _run(self, tool, arguments, chunks, argument, *, import_chunks=False):
        if chunks:
            arguments += ((argument, chunks),)
        return await self._server.calls.run(tool, arguments, chunks, import_chunks=import_chunks)

    async def _send(self, tool, target, text, chunks):
        arguments = (('target_activity_id', target.value),)
        if text:
            arguments += (('text', text),)
        return await self._run(tool, arguments, chunks, 'chunks',
                               import_chunks=any(isinstance(chunk, TextChunk) for chunk in chunks))

    # --- намерения ---

    async def send_message(self, args, command):
        target = self._contracts.activity(args.get('activity'))
        parts = self._parts_of(args, command)
        if not parts:
            raise Refused('empty_message')
        tool = self._tool_for('send_message', 'send_message', target)

        async def job():
            try:
                text, chunks = await self._message_parts(parts, command)
            except Refused as refusal:
                return REFUSED, refusal.reason, refusal.text or '', None
            outcome = await self._send(tool, target, text, chunks)
            return outcome.status, outcome.reason, outcome.text, outcome_value(outcome)
        return self._accept(command, job)

    async def message_all(self, args, command):
        """Каждому адресату — свой тул отправки, лентой GUI-активности; каждого перепроверяет распознаватель при
        вызове. Итог — `{sent: [id], refused: {id: причина}}`."""
        parts = self._parts_of(args, command)
        if not parts:
            raise Refused('empty_message')
        targets, refused = [], {}
        for value in args.get('targets') or ():
            try:
                target = self._contracts.activity(value)
                targets.append((target, self._tool_for('send_message', 'send_message', target)))
            except Refused as refusal:
                refused[str(value)] = refusal.reason
        if not targets and not refused:
            raise Refused('no_target')

        async def job():
            try:
                text, chunks = await self._message_parts(parts, command)
            except Refused as refusal:
                return REFUSED, refusal.reason, refusal.text or '', None
            outcomes = await asyncio.gather(*(self._send(tool, target, text, chunks) for target, tool in targets))
            sent = []
            for (target, _), outcome in zip(targets, outcomes):
                if outcome.status == DONE:
                    sent.append(target.value)
                else:
                    refused[target.value] = outcome.reason or outcome.status
            return DONE, None, '', {'sent': sent, 'refused': refused}
        return self._accept(command, job)

    async def create_agent(self, args, command):
        task = str(args.get('task') or '').strip()
        uploads = tuple(value for kind, value in self._parts_of(args, command) if kind == 'upload')
        if not task:
            settings = state.SETTINGS.create_agent
            if self._server.agents_in_zone() > settings.empty_max:
                raise Refused('task_required')
            task = self._ctx.kernel_try_render_text_non_atomic(settings.empty_task, None, EMPTY_TASK_RENDER)
            if not task:
                self._ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.empty_task_invalid', None)
                raise Refused('bad_empty_task')
        role = state.SETTINGS.create_agent.role
        return self._accept(command, lambda: self._call_with('create_agent', (('role', role), ('task', task)), uploads,
                                                             'attachments', command))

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

    async def edit_message(self, args, command):
        """Правка сообщения (решение владельца 12.11; `edits.py`): вызов `edit_message(_interroom)` лентой GUI-активности
        со всеми чанками нового содержимого в аргументе `chunks`. Тул отказал своим текстом — `refused` с ним."""
        target = self._contracts.activity(args.get('activity'))
        mid = edits.message_id(args.get('message'))
        parts = edits.parts_of(args)
        if not parts:
            raise Refused('empty_message')
        for part in parts:
            if part['kind'] == edits.UPLOAD:
                self._server.uploads.check(part['upload'], command.session)
        count = args.get('count')
        count = count if isinstance(count, int) and not isinstance(count, bool) else None
        tool = self._tool_for('edit_message', 'edit_message', target)

        async def job():
            try:
                uploaded = {}
                for part in parts:
                    if part['kind'] == edits.UPLOAD:
                        uploaded[part['upload']] = await self._server.uploads.take(part['upload'], command.session)
                chunks, generation = edits.build(self._ctx, target, mid, count, parts, uploaded)
            except Refused as refusal:
                return REFUSED, refusal.reason, refusal.text or '', None
            outcome = await self._run(tool, (('activity_id', target.value), ('message_id', mid.value)), chunks, 'chunks')
            return self._edited(outcome, target, mid, generation)
        return self._accept(command, job)

    async def delete_message(self, args, command):
        """Удаление сообщения (решение владельца 12.11): вызов `delete_message(_interroom)` лентой GUI-активности."""
        target = self._contracts.activity(args.get('activity'))
        mid = edits.message_id(args.get('message'))
        tool = self._tool_for('delete_message', 'delete_message', target)

        async def job():
            try:
                generation = edits.message_of(self._ctx, target, mid).generation_atomic()
            except Refused as refusal:
                return REFUSED, refusal.reason, refusal.text or '', None
            outcome = await self._run(tool, (('activity_id', target.value), ('message_id', mid.value)), (), 'chunks')
            return self._edited(outcome, target, mid, generation)
        return self._accept(command, job)

    def _edited(self, outcome, target, mid, generation):
        """Итог правки/удаления — по состоянию сообщения: тул ответил, а сообщение то же — отказ текстом тула."""
        if outcome.status == DONE and not edits.changed(self._ctx, target, mid, generation):
            return REFUSED, 'edit_refused', outcome.text, None
        return outcome.status, outcome.reason, outcome.text, outcome_value(outcome)

    async def wait_cancel(self, args, command):
        target = self._contracts.activity(args.get('tool'))
        return self._accept(command, lambda: self._call('cancel_wait', (('target_activity_id', target.value),)))

    async def palette_drop(self, args, command):
        palette = self._contracts.palette_of(args)
        activity_id = self._contracts.activity(args.get('activity'))
        item = args.get('item')

        async def job():
            action = Action(self._server.calls, opener(self._server, command.session, palette.module))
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
