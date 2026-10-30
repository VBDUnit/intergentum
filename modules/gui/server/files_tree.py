# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Щелчки в дереве файлов — модулям, которые на них подписаны (решение владельца 30.10).

Модуль объявляет подписку файлом `.gui/files_tree.toml` (`[clicks] enabled = true`, скан — `contributions/scan.py`).
Окно на каждый щелчок по записи дерева модуля файлов шлёт намерение `files_tree_click` (Ф) и своё действие делает
само, ответа не ждёт. gui зовёт у каждого подписанного модуля публичную функцию

    gui_files_tree_click(entry, click, context, *, action)

обязательной процедурой, каждого — отдельной задачей (медленный модуль не держит остальных). `click` — `click`
(одиночный) или `double`; `entry` — `{id, kind, name, sealed, cut, names, path}` (`id` — номер записи дерева модуля
файлов; `names` — имена от корня до записи, как в дереве; `cut` — имя записи обрезано; `path` — путь, который принимают
тулы модуля файлов, по его публичной функции `get_tree_entry_path`, или `None`: модуля нет, запись ушла). Пути gui не
строит: путь знает модуль файлов. `action` — пульт действия человека: тулы от имени человека и `open_custom_tab`.
Ответ модуля не нужен; упал или функции нет — WARNING `gui.files_tree_click_failed`."""
from kernel.modules import FUNCTION_ATOMIC
from kernel.notifications import SEVERITY_WARNING

from modules.gui import state
from modules.gui.server.commands import FUNCTION, Refused
from modules.gui.server.custom_tabs import opener

INTENT = 'files_tree_click'
CLICK = 'gui_files_tree_click'
CLICKS = ('click', 'double')
KINDS = ('d', 'f', 'l', 'w', 'v')
NAMES_MAX = 256
FILES = 'files'
PATH_FUNCTION = 'get_tree_entry_path'


def entry_path(ctx, entry_id):
    """Путь записи дерева у модуля файлов обязательной процедурой (модуль загружен, функция есть и атомарная) →
    `{path, kind}` или `None` (модуля или функции нет, записи нет)."""
    if not ctx.kernel_module_exists_atomic(FILES):
        return None
    if not any(info.name == PATH_FUNCTION and info.function_class == FUNCTION_ATOMIC
               for info in ctx.kernel_get_module_public_functions_atomic(FILES)):
        return None
    found = ctx.kernel_call_module_function_atomic(FILES, PATH_FUNCTION, entry_id)
    return found if isinstance(found, dict) and isinstance(found.get('path'), str) else None


def entry_of(ctx, args):
    """Запись из аргументов окна с путём от модуля файлов."""
    entry = _entry(args)
    found = entry_path(ctx, entry['id'])
    entry['path'] = found['path'] if found is not None else None
    return entry


def _entry(args):
    """Запись из аргументов окна → словарь для модуля; не по форме — `bad_command`."""
    entry_id, kind, name = args.get('id'), args.get('kind'), args.get('name')
    names = args.get('names', ())
    if not isinstance(entry_id, int) or isinstance(entry_id, bool) or entry_id < 0:
        raise Refused('bad_command', 'id — номер записи дерева')
    if kind not in KINDS:
        raise Refused('bad_command', f'kind — одно из {list(KINDS)}')
    if not isinstance(name, str):
        raise Refused('bad_command', 'name — строка')
    if not isinstance(names, (list, tuple)) or len(names) > NAMES_MAX or not all(isinstance(n, str) for n in names):
        raise Refused('bad_command', f'names — список строк (не больше {NAMES_MAX})')
    return {'id': entry_id, 'kind': kind, 'name': name, 'sealed': bool(args.get('sealed')),
            'cut': bool(args.get('cut')), 'names': list(names)}


class FilesTreeIntents:
    def __init__(self, ctx, server, contracts):
        self._ctx = ctx
        self._server = server
        self._contracts = contracts

    def register(self, commands):
        commands.add(INTENT, FUNCTION, self.click)

    async def click(self, args, command):
        click = args.get('click')
        if click not in CLICKS:
            raise Refused('bad_command', f'click — одно из {list(CLICKS)}')
        entry = entry_of(self._ctx, args)
        found = state.CONTRIBUTIONS
        for module in (found.tree_clicks if found is not None else ()):
            self._server.spawn(self._tell(module, entry, click, command), f'gui-tree-click:{module}')
        return {}

    async def _tell(self, module, entry, click, command):
        from modules.gui.server.actions import Action
        action = Action(self._server.calls, opener(self._server, command.session, module))
        try:
            await self._contracts.call(module, CLICK, dict(entry, names=list(entry['names'])), click,
                                       self._contracts.context(command), action=action)
        except Refused as refusal:
            # упала или подписка без функции — оператору видно; окну ответ не нужен
            self._ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.files_tree_click_failed',
                                           {'module': module, 'click': click,
                                            'reason': refusal.text if refusal.reason == 'failed' else refusal.reason})
        finally:
            action.close()
