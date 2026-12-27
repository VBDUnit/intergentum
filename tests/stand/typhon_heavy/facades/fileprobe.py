# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тестовый фасад стенда TyphonHeavy: щуп файловой системы песочницы (исполняется в воркере).

Нужен потому, что у языка своих файлов нет: файловый путь «ядро ФС песочницы → канал → обработчик модуля → акты»
можно пройти только из фасада, через `milieu.sfs`. Стенд кладёт папку щупа в доп-каталоги фасадов копии модуля
(`[facades].extra_dirs`), и скрипт получает его точкой входа `probe` через настоящий тул `run_python`.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import sys

# Разметку фасадов загрузчик библиотеки кладёт в `sys.modules` под коротким именем до исполнения файла фасада.
_kit = sys.modules['facade_kit']
Facade, typhon_type, typhon_visible = _kit.Facade, _kit.typhon_type, _kit.typhon_visible


@typhon_type
class FileProbe:
    TYPHON_DESCRIPTION = 'Test probe that reads and writes files through the sandbox file system.'

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible('Evaluate a calculation using an input number.')
    def calculate(self, source: str) -> int:
        self.milieu.organism.stress(1)
        return self.milieu.eval(source, {"n": 6})

    @typhon_visible('Execute a program with one output variable.')
    def generate(self, source: str) -> int:
        self.milieu.organism.stress(1)
        data = {"out": 0}
        self.milieu.exec(source, data)
        return data["out"]

    @typhon_visible('Read a whole file and return its bytes.')
    def read(self, path: str) -> bytes:
        self.milieu.organism.stress(1)
        return self.milieu.sfs.read_bytes(path)

    @typhon_visible('Write bytes to a file, replacing it.')
    def write(self, path: str, data: bytes) -> int:
        self.milieu.organism.stress(1)
        return self.milieu.sfs.write_bytes(path, data)

    @typhon_visible('List the names in a folder.')
    def names(self, path: str) -> list:
        self.milieu.organism.stress(1)
        return sorted(self.milieu.sfs.listdir(path))


def _snapshot(obj, serotonin):
    if obj.mode == 'unpaid':
        return b'bad'
    serotonin.stress(1)
    if obj.mode.startswith('model:'):
        serotonin.stress(len(obj.mode))
        return obj.milieu.eval(obj.mode[6:])
    if obj.mode == 'refuse':
        raise _kit.FacadeRefusal('value', 'choose another format')
    if obj.mode == 'fail':
        raise RuntimeError('private detail')
    if obj.mode == 'invalid':
        return b'bad', 'image/png', '../unsafe'
    if obj.mode == 'mapping':
        return {'size': 7}
    return b'PNGDATA', 'image/png', 'png'


@typhon_type
class Image:
    """Класс с тем же именем, что у класса пакета Pillow: прогон с обоими пакетами проверяет, что тело тула называет
    тип парой «пакет/класс» (библиотека 0.11), а не голым именем класса."""
    TYPHON_DESCRIPTION = 'Test stamp whose class name repeats a class of another package.'

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

        self.mode = 'image'

    TYPHON_RETURNABLE = staticmethod(_snapshot)

    @typhon_visible('Select an export scenario.')
    def as_mode(self, mode: str) -> None:
        self.milieu.organism.stress(1)
        self.mode = mode

    @typhon_visible('Return a fixed word.')
    def word(self) -> str:
        self.milieu.organism.stress(1)
        return 'stamp'

    @_kit.typhon_operator('@')
    def __matmul__(self, other):
        self.milieu.organism.stress(1)
        if type(other) is int:
            return 2 * other
        return _kit.NOT_MINE


FACADE = Facade(name='FileProbe', description='FileProbe: a test probe for the sandbox file system.',
                objects=[FileProbe, Image], entries={'probe': FileProbe, 'stamp': Image})
