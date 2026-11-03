# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Виды нод тулов (решение владельца 28.10; вклад `.gui/tool_views/<имя>/` — скан в `contributions/scan.py`).

Вид — модуль скрипта `view.js` с `mount(host, api)`: страница, которая читает ленту своего тула и рисует по ней что
хочет; действие человека — сообщение в ленту этого тула (намерение `send_message` окна). Бекенд-части у вида нет:
данные ленты уже едут в браузер кадрами.

Доверие (настройка `[views].trusted`): вид доверенного модуля окно поднимает прямо в своей странице, остальные — в
песочнице. Решает бекенд (поле `native` реестра), фронтенд только следует.

- реестр для фронтенда — в `hello` (`tool_views`) и уведомлением `tool_views` после скана и при правке доверия;
- `GET /api/tool_view/<id>/source` — текст `view.js` (под токеном, как всё в `/api/`); у вкладок модулей ещё
  `GET /api/custom_tab/<id>/badge` — текст `badge.js`, если он у вкладки есть;
- `GET /api/tool_view/<id>/static/<файл>` — прочее из `assets/` вида."""
import os

from modules.gui import state

PREFIX = '/api/tool_view/'
SOURCE = 'source'
STATIC = 'static'
ASSETS = 'assets'
VIEW_FILE = 'view.js'
#: Скрипт вида кнопки вкладки модуля (`badge.js`, решение владельца 03.11) — только у вкладок, где он есть.
BADGE = 'badge'
BADGE_FILE = 'badge.js'
TEXT = 'text/plain; charset=utf-8'
SOURCE_HEADERS = {'content-type': 'text/javascript; charset=utf-8', 'cache-control': 'no-cache',
                  'x-content-type-options': 'nosniff'}
READ_ACT = 'fs.file.read_async'


def registry_value():
    """Реестр видов для фронтенда: `[{id, module, tools, title, wants_wheel, native}]`."""
    found = state.CONTRIBUTIONS
    if found is None:
        return []
    trusted = set(state.SETTINGS.views.trusted) if state.SETTINGS is not None else set()
    return [{'id': view.id, 'module': view.module, 'tools': list(view.tools), 'title': view.title,
             'wants_wheel': view.wants_wheel, 'native': view.module in trusted} for view in found.tool_views]


def announce():
    value = {'views': registry_value()}
    for server in state.SERVERS.values_snapshot():
        server.broadcaster.queue_notice('tool_views', value)


def view_by_id(view_id):
    found = state.CONTRIBUTIONS
    if found is None:
        return None
    return next((view for view in found.tool_views if view.id == view_id), None)


class ViewSourceRoutes:
    """Исходник `view.js` и файлы `assets/` вклада со своим кодом в окне: вида ноды тула (`/api/tool_view/`) и вкладки
    модуля (`/api/custom_tab/`, `server/custom_tabs.py`). `find(id)` — вклад с полем `folder` или `None`."""

    def __init__(self, ctx, transport, static, write_timeout, prefix=PREFIX, find=None):
        self._ctx = ctx
        self._transport = transport
        self._static = static
        self._timeout = write_timeout
        self._prefix = prefix
        self._find = find or view_by_id

    def register(self, routes):
        routes.api_prefixes.append(('GET', self._prefix, self.get))

    async def _answer(self, request, status, data, headers):
        request.started = True
        await self._transport.send(request.session, status, headers, data, False, self._timeout)

    async def _text(self, request, status, text):
        await self._answer(request, status, text.encode('utf-8'), {'content-type': TEXT,
                                                                    'x-content-type-options': 'nosniff'})

    async def get(self, request, user, body):
        view_id, _, tail = request.path[len(self._prefix):].partition('/')
        view = self._find(view_id)
        if view is None:
            return await self._text(request, 404, 'no such view')
        section, _, relative = tail.partition('/')
        script = VIEW_FILE if section == SOURCE else BADGE_FILE if section == BADGE and getattr(view, 'badge', False) \
            else None
        if script is not None and not relative:
            try:
                data = (await self._ctx.kernel_get_act_atomic(READ_ACT).run_async(
                    os.path.join(view.folder, script))).value
            except OSError as error:                        # файл пропал или не читается — ответ мира
                return await self._text(request, 404, f'{script}: {type(error).__name__}')
            return await self._answer(request, 200, bytes(data), dict(SOURCE_HEADERS))
        if section == STATIC and relative:
            if not await self._static.serve_from(request, os.path.join(view.folder, ASSETS), relative):
                await self._text(request, 404, 'not found')
            return None
        return await self._text(request, 404, 'not found')
