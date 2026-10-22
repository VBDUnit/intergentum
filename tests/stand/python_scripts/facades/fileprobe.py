# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тестовый фасад стенда модуля запуска Python: щуп `sfs` (исполняется в процессе скрипта).

Стенд кладёт папку щупа в доп-каталоги фасадов копии модуля (`[facades].extra_dirs`), и скрипт получает его точкой
входа `probe` и модулем `FileProbe` через настоящий тул `run_python_full`. Разметку фасадов процесс скрипта
кладёт в `sys.modules` под коротким именем до первого фасада (как загрузчик TyphonHeavy).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import sys

_kit = sys.modules['facade_kit']
Facade, typhon_type, typhon_visible = _kit.Facade, _kit.typhon_type, _kit.typhon_visible


@typhon_type
class FileProbe:
    TYPHON_DESCRIPTION = 'Test probe that reads and writes files through the script file system.'

    def __init__(self, milieu):
        self.milieu = milieu

    @typhon_visible('Read a whole file and return its bytes.')
    def read(self, path: str) -> bytes:
        self.milieu.organism.stress(1)
        return self.milieu.sfs.read_bytes(path)

    @typhon_visible('Write bytes to a file, replacing it.')
    def write(self, path: str, data: bytes) -> int:
        self.milieu.organism.stress(1)
        return self.milieu.sfs.write_bytes(path, data)

    @typhon_visible('Leave a note in the package trace.')
    def note(self, text: str) -> None:
        self.milieu.trace(text, detail='probe')


FACADE = Facade(name='FileProbe', description='FileProbe: a test probe for the script file system.',
                objects=[FileProbe], entries={'probe': FileProbe})
