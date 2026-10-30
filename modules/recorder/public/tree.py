# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Щелчок по папке записи в дереве «Файлы и настройки» (письмо сессии gui 30.10; навык `modules/gui.md` §2.14).

Своя запись — папка, у которой предпоследнее имя — папка записей, а последнее — запись из индекса. Одиночный щелчок
открывает вкладку «Перемотка» с выбранной записью, двойной — то же и сразу показ записи в окне (вкладка сама зовёт
`play_open`, ответ несёт `world_view`). Номер `open` растёт на каждом щелчке: gui помнит данные последнего «открой»,
и вкладка, смонтированная заново, по номеру видит, что этот щелчок уже исполнен. Двойному предшествует одиночный —
оба лишь выбирают запись, повтор безвреден."""
from modules.recorder import playback, state, storage

TAB = 'timeline'
CLICKS = ('click', 'double')


def _recording(entry):
    if not isinstance(entry, dict) or entry.get('kind') != 'd':
        return None
    names = entry.get('names')
    if not isinstance(names, list) or len(names) < 2 or names[-2] != storage.ROOT_FOLDER:
        return None
    index = playback.index_of(names[-1])
    return None if index is None else index.name


async def gui_files_tree_click(entry, click, context, *, action=None):
    if click not in CLICKS or action is None:
        return None
    name = _recording(entry)
    if name is None:
        return None
    action.open_custom_tab(TAB, {'recording': name, 'play': click == 'double', 'open': state.OPENS.increment() + 1})
    return None
