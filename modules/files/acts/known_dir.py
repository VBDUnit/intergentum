# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Акт `fs.known_dir.get` — путь известной папки ОС по её виду (концепт files «Глобальная рабочая папка»; арх §8
`get_known_dir`): штатным способом каждой ОС. Windows — известные папки оболочки (`SHGetKnownFolderPath` через
ctypes), Linux — XDG `user-dirs.dirs`, macOS — стандартные `~/…`, временная — `tempfile.gettempdir()`.

Тело только спрашивает ОС и отвечает: путь, если папка ОС известна и существует, иначе `None`. Редирект в
«Документы» и создание папки — решение модуля (публичная функция `get_known_dir`), не тела акта."""
import os
import sys
import tempfile

NAME = 'fs.known_dir.get'
#: Виды папок (арх §8): вид → (имя XDG, имя папки macOS, GUID известной папки Windows).
KINDS = {
    'documents': ('DOCUMENTS', 'Documents', '{FDD39AD0-238F-46AF-ADB4-6C85480369C7}'),
    'videos': ('VIDEOS', 'Movies', '{18989B1D-99B5-455B-841C-AB7C74E4DDFC}'),
    'pictures': ('PICTURES', 'Pictures', '{33E28130-4E1E-4676-835A-98395C3BC3BB}'),
    'music': ('MUSIC', 'Music', '{4BD8D571-6D19-48D3-BE97-422220080E43}'),
    'downloads': ('DOWNLOAD', 'Downloads', '{374DE290-123F-4565-9164-39C4925E467B}'),
    'desktop': ('DESKTOP', 'Desktop', '{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}'),
}
HOME = 'user_home'
TEMP = 'temp'


def _windows_known_folder(guid_text):
    import ctypes
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [('Data1', wintypes.DWORD), ('Data2', wintypes.WORD), ('Data3', wintypes.WORD),
                    ('Data4', ctypes.c_ubyte * 8)]

    parts = guid_text.strip('{}').split('-')
    tail = bytes.fromhex(parts[3] + parts[4])
    guid = GUID(int(parts[0], 16), int(parts[1], 16), int(parts[2], 16), (ctypes.c_ubyte * 8)(*tail))
    pointer = ctypes.c_wchar_p()
    result = ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(pointer))
    try:
        return pointer.value if result == 0 else None
    finally:
        ctypes.windll.ole32.CoTaskMemFree(pointer)


def _xdg_dir(home, xdg_name):
    config = os.environ.get('XDG_CONFIG_HOME') or os.path.join(home, '.config')
    try:
        with open(os.path.join(config, 'user-dirs.dirs'), encoding='utf-8') as handle:
            lines = handle.read().splitlines()
    except OSError:
        return None
    key = f'XDG_{xdg_name}_DIR='
    for line in lines:
        line = line.strip()
        if line.startswith(key):
            value = line[len(key):].strip().strip('"')
            return os.path.join(home, value[len('$HOME/'):]) if value.startswith('$HOME/') else value
    return None


def known_dir(kind):
    """Путь известной папки вида `kind` либо `None` (вида у ОС нет, папки нет на диске)."""
    if kind == TEMP:
        path = tempfile.gettempdir()
    else:
        home = os.path.expanduser('~')
        if kind == HOME:
            path = home
        elif kind not in KINDS:
            return None
        else:
            xdg_name, mac_name, guid = KINDS[kind]
            if sys.platform == 'win32':
                path = _windows_known_folder(guid)
            elif sys.platform == 'darwin':
                path = os.path.join(home, mac_name)
            else:
                path = _xdg_dir(home, xdg_name)
    if path and os.path.isdir(path):
        return path
    return None


ACTS = ((NAME, known_dir, ('filesystem', 'local', 'system'), 'путь известной папки ОС по виду или None'),)
