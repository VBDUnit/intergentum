# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Меню записи дерева файлов в окне GUI (навык modules/gui.md, «Меню записи дерева»; решение владельца 02.11):
«Запечатать папку» и «Распечатать папку». Состояние — по записи (`sealed`); нажатие меняет мир — потому тулом
`write_file` лентой GUI-активности от имени человека (права — `.gui/rights/files.yaml`), не прямой записью.

Описание папки `.folder.toml` (`tree_scan`): меняется только `sealed`."""
import tomllib

from kernel.lib.toml_update import update_values
from modules.files import tree_scan
from modules.files.tools import textfile

SEAL, UNSEAL = 'seal', 'unseal'
TEXTS = {
    'no_path': {'ru': 'путь папки неизвестен — обновите дерево', 'en': 'the folder path is unknown — refresh the tree'},
    'unknown': {'ru': 'неизвестный пункт меню', 'en': 'unknown menu item'},
    'descriptor_error': {'ru': 'не удалось обновить .folder.toml — {reason}',
                         'en': 'could not update .folder.toml — {reason}'},
    'descriptor_size': {'ru': 'описание должно быть обычным файлом до {limit} байт',
                        'en': 'the descriptor must be a regular file up to {limit} bytes'},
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
    target = tree_scan.child_path(path, tree_scan.DESCRIPTOR)
    sealed = item == SEAL
    limit = tree_scan.DESCRIPTOR_MAX
    try:
        found = await textfile.info(target)
        original = '[folder]\n'
        if found is not None:
            if not found.is_file or found.size > limit:
                return _text('descriptor_size', context).format(limit=limit)
            data = await textfile.read_window(target, 0, limit + 1)
            if len(data) > limit:
                return _text('descriptor_size', context).format(limit=limit)
            original = data.decode('utf-8')
        folder = tomllib.loads(original).get('folder', {})
        if isinstance(folder, dict) and folder.get('sealed', False) is sealed:
            return None
        updated = update_values(original, {('folder', 'sealed'): sealed})
        if len(updated.encode('utf-8')) > limit:
            return _text('descriptor_size', context).format(limit=limit)
        arguments = {'path': target, 'text': updated, 'encoding': 'utf8'}
        if found is not None:
            arguments['expect'] = textfile.stamp(found, target)
    except (OSError, ValueError) as error:
        return _text('descriptor_error', context).format(reason=error)
    outcome = await action.run_tool_async('write_file', arguments)
    return None if outcome['status'] in ('done', 'already') else (outcome.get('text') or outcome.get('reason'))


FUNCTIONS = (
    ('gui_files_menu_state', gui_files_menu_state, 'состояние пунктов меню записи дерева «запечатать / распечатать»'),
    ('gui_files_menu_click', gui_files_menu_click, 'нажат пункт меню записи дерева: описание папки тулом write_file'),
)
