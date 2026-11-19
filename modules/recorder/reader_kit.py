# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Автономная читалка для архивов рекордера, с декодером 078 из текущей сборки."""
import os

from kernel import serialization

from modules.recorder import storage

READER = 'reader'
KIT_FOLDER = os.path.join(os.path.dirname(__file__), 'external_environment', 'trace_kit')
KIT_FILES = ('README.md', 'README.en.md', 'frames.py', 'labels.py', 'world.py', 'feed.py', 'stats.py')
SERIALIZATION_PACKAGE = 'serialization078'
SERIALIZATION_FILES = ('__init__.py', 'format.py', 'errors.py', 'record.py', 'reader.py', 'writer.py')


async def members():
    """Вернуть пары (имя в архиве, байты), заменив импорты ядра в автономном декодере."""
    out = []
    for name in KIT_FILES:
        data = await storage.run_act(storage.READ_ACT, os.path.join(KIT_FOLDER, name))
        out.append((f'{READER}/{name}', bytes(data)))
    folder = os.path.dirname(serialization.__file__)
    for name in SERIALIZATION_FILES:
        data = await storage.run_act(storage.READ_ACT, os.path.join(folder, name))
        out.append((f'{READER}/{SERIALIZATION_PACKAGE}/{name}',
                    bytes(data).replace(b'kernel.serialization', SERIALIZATION_PACKAGE.encode('ascii'))))
    return out


async def stage(folder):
    """Разложить читалку во временной папке, вернуть пути и имена для потоковой записи ZIP."""
    await storage.run_act(storage.CREATE_ACT, os.path.join(folder, READER, SERIALIZATION_PACKAGE), True)
    files = []
    for name, data in await members():
        path = os.path.join(folder, *name.split('/'))
        await storage.run_act(storage.WRITE_ACT, path, data)
        files.append((path, name))
    return files
