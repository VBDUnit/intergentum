# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Вкладки модулей (решение владельца 29.10; вклад `.gui/custom_tabs/<имя>/` — скан в `contributions/scan.py`).

Модуль кладёт в `.gui/custom_tabs/<имя>/` описание `tab.toml` и `view.js` — модуль скрипта с `mount(host, api)`. Окно
ставит кнопку вкладки рядом с кнопками палитр; по нажатию вкладка открывается в правой панели.

- **Состояние вниз.** Модель вкладки — состояние модуля в кадрах снимков: полное — `get_i_state`, изменения —
  `get_p_state`; кадры уже едут в окно. gui состояние модуля не разбирает: `view.js` получает I и список P своего
  модуля и сам складывает итог. Мета для этого не используется — мета не канал передачи данных.
- **Действия вверх.** Намерение `custom_tab_call {module, tab, op, args}` (класс «Ф», ответ сразу) → публичная функция
  модуля `gui_custom_tab_call(tab, op, args, context, *, action)` обязательной процедурой. `context` — как у прочих
  функций договора (сессия окна, GUI-активность, пользователь, язык); `action` — пульт: печать вызовов тулов лентой
  GUI-активности, действителен только во время вызова. Ответ модуля — значение 078, оно уходит окну `value`.
  Модель модуль меняет у себя — изменение приедет следующим кадром во все окна.
- **Открыть свою вкладку** (решение владельца 30.10) — пульт любого действия человека (вызов вкладки, пункт меню,
  палитра, щелчок в дереве файлов): `action.open_custom_tab(tab, data)` → окну, откуда пришло действие, личное
  уведомление `custom_tab_open {id, data}`. Только вкладки модуля, которому выдан пульт.
- **Доверие** — как у видов нод тулов (`[views].trusted`): вкладка доверенного модуля — в странице окна, прочие — в
  песочнице. Решает бекенд (поле `native`).

- **Файл на скачивание** (письмо рекордера 02.11) — намерение `custom_tab_download` (как `custom_tab_call`): ответ
  модуля описывает файл, байты окно тянет одноразовой ссылкой, gui — у модуля окнами (`server/tab_downloads.py`).

Реестр для фронтенда — в `hello` (`custom_tabs`) и уведомлением `custom_tabs` после скана и при правке доверия;
`GET /api/custom_tab/<id>/source` — `view.js`, `GET /api/custom_tab/<id>/badge` — `badge.js` (вид кнопки вкладки по
состоянию модуля, решение владельца 03.11; исполняет окно, только у доверенных), `GET /api/custom_tab/<id>/static/<файл>`
— прочее из `assets/`."""
from kernel.notifications import SEVERITY_WARNING

from modules.gui import state
from modules.gui.server import channel
from modules.gui.server.commands import FUNCTION, Refused
from modules.gui.server.windows import RESERVED

PREFIX = '/api/custom_tab/'
CALL = 'gui_custom_tab_call'
INTENT_CALL = 'custom_tab_call'
INTENT_DOWNLOAD = 'custom_tab_download'
OPEN_NOTICE = 'custom_tab_open'


def opener(server, session, module):
    """Просьба пульта «открой мою вкладку» — окну `session`, вкладки только модуля `module`."""
    def open_tab(tab, data=None):
        found = state.CONTRIBUTIONS
        item = found.custom_tab(module, tab) if found is not None else None
        if item is None:
            raise LookupError(f'у модуля {module} нет вкладки {tab!r} (.gui/custom_tabs/{tab}/)')
        server.broadcaster.send_personal(session, channel.notice(None, OPEN_NOTICE, {'id': item.id, 'data': data}))
    return open_tab


def registry_value():
    """Реестр вкладок для фронтенда: `[{id, module, tab, title, help, icon, icon_type, order, color, native, icons,
    badge}]`; тексты — банками языков (окно берёт свой язык само и не переспрашивает при смене). `icons` — запасные
    значки `[{name, icon, icon_type}]`, `badge` — есть ли `badge.js` (вид кнопки выбирает он; только у доверенных)."""
    found = state.CONTRIBUTIONS
    if found is None:
        return []
    trusted = set(state.SETTINGS.views.trusted) if state.SETTINGS is not None else set()
    return [{'id': tab.id, 'module': tab.module, 'tab': tab.name, 'title': dict(tab.title), 'help': dict(tab.help),
             'icon': tab.icon, 'icon_type': tab.icon_type, 'order': tab.order, 'color': tab.color,
             'native': tab.module in trusted,
             'icons': [{'name': key, 'icon': data, 'icon_type': kind} for key, data, kind in tab.icons],
             'badge': tab.badge and tab.module in trusted} for tab in found.custom_tabs]


def announce():
    value = {'tabs': registry_value()}
    for server in state.SERVERS.values_snapshot():
        server.broadcaster.queue_notice('custom_tabs', value)


def tab_by_id(tab_id):
    found = state.CONTRIBUTIONS
    if found is None:
        return None
    return next((tab for tab in found.custom_tabs if tab.id == tab_id), None)


class CustomTabIntents:
    def __init__(self, ctx, server, contracts):
        self._ctx = ctx
        self._server = server
        self._contracts = contracts

    def register(self, commands):
        commands.add(INTENT_CALL, FUNCTION, self.call)
        commands.add(INTENT_DOWNLOAD, FUNCTION, self.download)

    async def call(self, args, command):
        tab, value = await self._call_module(args, command)
        return {'value': value}

    async def download(self, args, command):
        """Вкладка просит файл (`api.download`): тот же вызов `gui_custom_tab_call`, но ответ модуля — описание файла
        `{'download': {ref, name, size, type}}`; окну — одноразовая ссылка на поток байтов (`tab_downloads.py`)."""
        tab, value = await self._call_module(args, command)
        described = value.get('download') if isinstance(value, dict) else None
        if not isinstance(described, dict):
            raise Refused('failed', f'{CALL}: на op загрузки ждали {{download: {{ref, name, size, type}}}}')
        return self._server.downloads.issue(tab, described, command, self._contracts.context(command))

    async def _call_module(self, args, command):
        """Вызов `gui_custom_tab_call` модуля вкладки по намерению окна → (вкладка, ответ модуля)."""
        found = state.CONTRIBUTIONS
        tab = found.custom_tab(args.get('module'), args.get('tab')) if found is not None else None
        if tab is None:
            raise Refused('no_tab')
        op = args.get('op')
        if not isinstance(op, str) or not op:
            raise Refused('bad_command', 'op — непустая строка')
        if op.startswith(RESERVED):
            raise Refused('bad_command', f'op с «{RESERVED}» шлёт только сам gui (события вкладки и окна)')
        from modules.gui.server.actions import Action
        intent = args.get('world_view_intent')
        intent = 0 if intent is None else intent
        if not isinstance(intent, int) or isinstance(intent, bool) or intent < 0:
            raise Refused('bad_command', 'world_view_intent — неотрицательное целое')
        ticket = self._server.windows.ticket(command.session.id, intent)   # до вызова: ответы приходят не по порядку вызовов
        if args.get('world_view_intent') is None:
            intent = self._server.windows.intent_of(command.session.id)
        elif intent and intent < self._server.windows.intent_of(command.session.id):
            raise Refused('stale_world_view')
        action = Action(self._server.calls, opener(self._server, command.session, tab.module))
        try:
            context = self._contracts.context(command)
            context['world_view_active'] = self._server.windows.has_view(command.session.id)
            context['world_view_intent'] = intent
            if args.get('world_view_live') is not None:
                if args['world_view_live'] is not True or args.get('world_view_shown') is not None:
                    raise Refused('bad_command', 'world_view_live — true без подтверждения кадра записи')
                self._server.windows.require_live_view(command)
                context['world_view_live'] = True
            if args.get('world_view_shown') is not None:
                context['world_view_shown'] = self._server.windows.shown_context(command, args['world_view_shown'], tab.module)
            value = await self._contracts.call(tab.module, CALL, tab.name, op, args.get('args'),
                                               context, action=action)
        except Refused as refusal:
            if refusal.reason == 'failed':
                self._ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.custom_tab_call_failed',
                                               {'module': tab.module, 'tab': tab.name, 'op': op})
            raise
        finally:
            action.close()
        self._server.windows.touch(command.session.id, tab.module, tab.name)
        self._server.windows.apply_answer(tab.module, tab.name, value, command, ticket, intent)
        return tab, value
