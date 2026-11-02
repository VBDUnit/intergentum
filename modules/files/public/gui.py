# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Меню записи дерева файлов в окне GUI (навык modules/gui.md, «Меню записи дерева»; решение владельца 02.11):
«Запечатать папку» и «Распечатать папку». Состояние — по записи (`sealed`); нажатие меняет мир — потому тулом
`write_file` лентой GUI-активности от имени человека (права — `.gui/rights/files.yaml`), не прямой записью.

Описание папки `.folder.toml` (`tree_scan`): значок, если был, сохраняется; меняется только `sealed`."""
import tomllib

from kernel.acts import names as act_names
from modules.files import state, tree_scan

SEAL, UNSEAL = 'seal', 'unseal'
TEXTS = {
    'no_path': {'ru': 'путь папки неизвестен — обновите дерево', 'en': 'the folder path is unknown — refresh the tree'},
    'unknown': {'ru': 'неизвестный пункт меню', 'en': 'unknown menu item'},
}


def _text(key, context):
    language = (context or {}).get('language') or 'en'
    return TEXTS[key].get(language, TEXTS[key]['en'])


async def gui_files_menu_state(entry, items, context):
    """Видим пункт, который сменит состояние: у запечатанной — «распечатать», у обычной — «запечатать»."""
    sealed = bool(entry.get('sealed'))
    usable = entry.get('kind') == 'd' and bool(entry.get('path'))
    return {'items': {SEAL: {'visible': usable and not sealed, 'enabled': usable, 'note': ''},
                      UNSEAL: {'visible': usable and sealed, 'enabled': usable, 'note': ''}}}


async def gui_files_menu_click(entry, item, context, *, action=None):
    if item not in (SEAL, UNSEAL):
        return _text('unknown', context)
    path = entry.get('path')
    if not path:
        return _text('no_path', context)
    icon = await _icon(path)
    lines = ['[folder]']
    if icon:
        lines.append('icon = ' + _quoted(icon))
    if item == SEAL:
        lines.append('sealed = true')
    outcome = await action.run_tool_async('write_file', {
        'path': tree_scan.child_path(path, tree_scan.DESCRIPTOR), 'text': '\n'.join(lines) + '\n'})
    return None if outcome['status'] in ('done', 'already') else (outcome.get('text') or outcome.get('reason'))


async def _icon(path):
    """Значок из нынешнего описания (читается актом — это чтение, не правка); нет или битое — `None`."""
    act = state.CTX.kernel_get_act_atomic(act_names.async_twin(act_names.FS_FILE_READ_ACT_NAME))
    try:
        data = (await act.run_async(tree_scan.child_path(path, tree_scan.DESCRIPTOR))).value
        icon = tomllib.loads(bytes(data).decode('utf-8')).get('folder', {}).get('icon')
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, AttributeError):
        return None
    return icon if isinstance(icon, str) and icon else None


def _quoted(value):
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'


FUNCTIONS = (
    ('gui_files_menu_state', gui_files_menu_state, 'состояние пунктов меню записи дерева «запечатать / распечатать»'),
    ('gui_files_menu_click', gui_files_menu_click, 'нажат пункт меню записи дерева: описание папки тулом write_file'),
)
