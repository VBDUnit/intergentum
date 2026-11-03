# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Меню записи дерева «Файлы и настройки» (решение владельца 30.10): правый щелчок по файлу или папке модуля файлов
(не по файлу настроек).

Та же механика, что у меню активности (`contributions/contracts.py`, `.gui/activity_menu/`), с записью дерева вместо
активности. Модуль кладёт `.gui/files_menu/<группа>.toml`: пункты `[[item]]` с `id`, `title`, `for` (`file`, `dir`,
`workdir` — корень рабочей папки, `disk` — корень тома), разделители, подменю. Функции модуля:

    gui_files_menu_state(entry, items, context) -> {items: {id: {visible, enabled, note}}} | {tree: [...]}
    gui_files_menu_click(entry, item, context, *, action) -> None | текст ошибки

`entry` — запись, как у щелчков в дереве (`server/files_tree.py`): `{id, kind, name, sealed, cut, names, path}`.
Меню открывается сразу, пункты модуля выключены, пока он не ответил (срок — `[menu].state_timeout_s`); ответ —
личным уведомлением `files_menu_state`.

Свои пункты gui — у окна, не файлом: «Копировать как путь» (путь у модуля файлов — команда `fs_path`; в буфер кладёт
окно) и «Показать в проводнике» (`fs_reveal`, `server/reveal.py`; виден, только если бекенд может — поле `files_reveal`
в `hello`)."""
from kernel.notifications import SEVERITY_WARNING
from sync.async_floor import AsyncManualResetEvent

from modules.gui import journal, state
from modules.gui.server import channel, files_tree, reveal
from modules.gui.server.commands import FUNCTION, Refused
from modules.gui.server.custom_tabs import opener

MENU_STATE = 'gui_files_menu_state'
MENU_CLICK = 'gui_files_menu_click'
NOTICE = 'files_menu_state'


def native_path(ctx, path):
    """Путь модуля файлов (целиком с `/`) — в родном для человека виде: на Windows — с `\\` (письмо модуля файлов 02.11:
    путь одной правды для машины — с `/`, вид для человека — забота окна)."""
    return path.replace('/', '\\') if reveal.system(ctx) == 'Windows' else path


class FilesMenuIntents:
    def __init__(self, ctx, server, contracts):
        self._ctx = ctx
        self._server = server
        self._contracts = contracts

    def register(self, commands):
        for name, handler in (('files_menu_groups', self.groups), ('files_menu_state', self.state_of),
                              ('files_menu_click', self.click), ('fs_path', self.path),
                              ('fs_reveal', self.reveal)):
            commands.add(name, FUNCTION, handler)

    async def groups(self, args, command):
        await self._contracts.scanned()
        found = state.CONTRIBUTIONS
        return {'groups': [{'module': group.module, 'group': group.group, 'order': group.order,
                            'items': list(group.items)} for group in (found.files_menus if found is not None else ())]}

    async def state_of(self, args, command):
        entry = files_tree.entry_of(self._ctx, args)
        for asked in args.get('modules') or ():
            module, items = asked.get('module'), list(asked.get('items') or ())
            self._server.spawn(self._state_of(command, entry, module, items), f'gui-files-menu-state:{module}')
        return {}

    async def _state_of(self, command, entry, module, items):
        """Ответ одного модуля — уведомлением сессии по готовности; не успел за срок — `timeout`."""
        done = AsyncManualResetEvent(name=f'gui-files-menu-state:{module}')
        answer = {}

        async def ask():
            try:
                answer['value'] = await self._contracts.call(module, MENU_STATE, dict(entry), items,
                                                             self._contracts.context(command))
            except Refused as refusal:
                answer['error'], answer['text'] = refusal.reason, refusal.text
            finally:
                done.set()
        self._server.spawn(ask(), f'gui-files-menu-ask:{module}')
        base = {'entry': entry['id'], 'module': module}
        if not await done.try_wait_for(float(state.SETTINGS.menu.state_timeout_s)):
            value = dict(base, error='timeout')
        elif 'error' in answer:
            value = dict(base, error=answer['error'], text=answer.get('text'))
        else:
            value = dict(base, **(answer['value'] or {}))
        self._server.broadcaster.send_personal(command.session, channel.notice(None, NOTICE, value))

    async def click(self, args, command):
        entry = files_tree.entry_of(self._ctx, args)
        module, item_id = args.get('module'), args.get('item')
        found = state.CONTRIBUTIONS
        if found is None or found.menu_item(module, item_id, files=True) is None:
            raise Refused('no_function')
        from modules.gui.server.actions import Action
        action = Action(self._server.calls, opener(self._server, command.session, module))
        error = None
        try:
            error = await self._contracts.call(module, MENU_CLICK, dict(entry), item_id,
                                               self._contracts.context(command), action=action)
        except Refused as refusal:
            error = refusal.text or refusal.reason
            if refusal.reason == 'failed':
                self._ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.files_menu_click_failed',
                                               {'module': module, 'item': item_id})
            raise
        finally:
            action.close()
            self._journal(command, module, item_id, entry, error)
        if error is not None:
            self._ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.files_menu_click_failed',
                                           {'module': module, 'item': item_id})
        return {'error': error}

    def _journal(self, command, module, item, entry, error):
        """Нажатие — в журнал действий (`journal.py`): трасса видит, что жал человек."""
        journal.record(journal.FILES_MENU, command, self._server.activity_id, module=module, item=item, error=error,
                       entry=entry.get('id'), path=entry.get('path'))

    async def path(self, args, command):
        """Путь записи дерева для человека → `{path}` («Копировать как путь»): путь модуля файлов, на Windows — с `\\`."""
        entry_id = args.get('id')
        if not isinstance(entry_id, int) or isinstance(entry_id, bool):
            raise Refused('bad_command', 'id — номер записи дерева')
        found = files_tree.entry_path(self._ctx, entry_id)
        self._journal(command, 'gui', 'copy_path', {'id': entry_id, 'path': found and found['path']},
                      None if found else 'not_found')
        if found is None:
            raise Refused('not_found')
        return {'path': native_path(self._ctx, found['path'])}

    async def reveal(self, args, command):
        """Показать запись в проводнике машины бекенда (только окну на этой же машине)."""
        entry_id = args.get('id')
        if not isinstance(entry_id, int) or isinstance(entry_id, bool):
            raise Refused('bad_command', 'id — номер записи дерева')
        refused = await reveal.reveal(self._ctx, command.address, entry_id)
        found = files_tree.entry_path(self._ctx, entry_id)
        self._journal(command, 'gui', 'reveal', {'id': entry_id, 'path': found and found['path']}, refused)
        if refused is not None:
            raise Refused(refused)
        return {}
