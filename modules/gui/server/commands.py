# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Команды браузера (ТЗ gui §9; `protocol.md` §4–§5, §7): `POST /api/command` — тело одна запись `COMMAND`, ответ —
одна запись `REPLY`. Ошибки транспорта — коды HTTP (401, 413), ошибки команды — внутри `REPLY`.

Критерий канона: мутирует мир от имени человека → тул лентой своей GUI-активности (класс «Т», ответ `accepted`, итог —
уведомлением `command_result`); читает для отрисовки или управляет временем → функция (класс «Ф», ответ сразу).
Намерение известно, но его этап ещё не сделан, или механика отложена каноном — `refused/unavailable`; неизвестно —
`refused/unknown_intent`; запись не разобралась — `error/bad_command`; сессии нет (бекенд перезапущен) —
`refused/no_session`. Каждый обработчик получает аргументы и контекст команды: сессию, пользователя, язык окна."""
import dataclasses

from modules.gui.server import channel

HEADER_SESSION = 'x-session'

DONE = 'done'
ACCEPTED = 'accepted'
REFUSED = 'refused'
ERROR = 'error'

FUNCTION = 'function'
TOOL = 'tool'

#: Намерения, которые знает протокол, но которые ещё не сделаны (этап по ТЗ §18) или отложены каноном (§19).
NOT_YET = frozenset((
    'activity_tabs', 'activity_menu_groups', 'palette_list', 'about', 'announcements',
    'activity_settings_get', 'activity_settings_set', 'activity_menu_state', 'activity_menu_click', 'palette_items',
    'palette_targets', 'palette_drop', 'send_message', 'create_agent', 'change_language', 'wait_cancel',
    'message_targets', 'message_reach', 'message_all', 'upload_start', 'upload_part', 'upload_discard',
    'settings_list', 'read_settings', 'write_settings',
    'link_targets', 'link_add', 'link_remove', 'fs_list', 'fs_read', 'fs_read_text', 'fs_write_text',
    'set_default_provider', 'timeline_preview', 'timeline_commit', 'timeline_cancel', 'world_pause', 'world_resume',
))


class Refused(Exception):
    """Отказ команды по делу: код (`protocol.md` §7) и, по желанию, текст на языке окна."""

    def __init__(self, reason, text=None):
        super().__init__(reason)
        self.reason = reason
        self.text = text


@dataclasses.dataclass(frozen=True)
class CommandContext:
    session: object
    user: str | None
    language: str | None


@dataclasses.dataclass(frozen=True)
class Intent:
    name: str
    kind: str
    handler: object


class Commands:
    """Диспетчер намерений: таблица «имя → класс и обработчик». Этапы прибавляют свои намерения `add`."""

    def __init__(self, transport, broadcaster, write_timeout):
        self._transport = transport
        self._broadcaster = broadcaster
        self._timeout = write_timeout
        self._intents = {}

    def add(self, name, kind, handler):
        """`handler(args, context) → value` (async); отказ — `Refused`."""
        self._intents[name] = Intent(name, kind, handler)

    def register(self, routes):
        routes.api[('POST', '/api/command')] = self.command

    async def _reply(self, request, block):
        request.started = True
        await self._transport.send(request.session, 200, {'content-type': 'application/octet-stream',
                                                          'cache-control': 'no-store'}, block, False, self._timeout)

    async def command(self, request, user, body):
        try:
            request_id, name, args = channel.read_command(body)
        except channel.BadRecord as error:
            return await self._reply(request, channel.reply(-1, ERROR, 'bad_command', str(error)))
        found, session = self._broadcaster.sessions.try_get(request.headers.get(HEADER_SESSION, ''))
        if not found:
            return await self._reply(request, channel.reply(request_id, REFUSED, 'no_session'))
        intent = self._intents.get(name)
        if intent is None:
            reason = 'unavailable' if name in NOT_YET else 'unknown_intent'
            return await self._reply(request, channel.reply(request_id, REFUSED, reason))
        language = args.get('language') if isinstance(args.get('language'), str) else None
        context = CommandContext(session, session.user, language)
        try:
            value = await intent.handler(args, context)
        except Refused as refusal:
            return await self._reply(request, channel.reply(request_id, REFUSED, refusal.reason, refusal.text))
        status = ACCEPTED if intent.kind == TOOL else DONE
        return await self._reply(request, channel.reply(request_id, status, None, None, value))
