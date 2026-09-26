# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ошибки глобальных переменных — диагностируемые: имя переменной, причина, что делать (`general-coding` §4.6).

Модуль без зависимостей: его импортируют и тела актов `global.var.*` (поставщик ядра), и менеджер.
"""


class GlobalVariableError(Exception):
    """Корень ошибок глобальных переменных."""


class GlobalVariableNameError(GlobalVariableError, ValueError):
    """Имя переменной недопустимо: не строка, пустое, длиннее предела, не кодируется в UTF-8."""


class GlobalVariableValueError(GlobalVariableError, TypeError):
    """Значение вне набора концепта 040 или его ограничений (строка > 2¹⁶, вложенная коллекция, `bytes`, …)."""


class GlobalVariableNotFoundError(GlobalVariableError, KeyError):
    """Переменной с таким именем нет."""

    def __str__(self):
        return str(self.args[0]) if self.args else 'глобальной переменной нет'


class GlobalVariableAccessError(GlobalVariableError, PermissionError):
    """Модуль пишет или удаляет переменную с ядерным префиксом `kernel_` (регистронезависимо; арх 040 §5.1)."""


class GlobalStoreFullError(GlobalVariableError, RuntimeError):
    """Хранилище переполнено: каталог полон или номера кластеров кончились — поднять настройку."""


class GlobalStoreStateError(GlobalVariableError, RuntimeError):
    """Хранилище не подключено, закрыто или несовместимо по раскладке (сегмент другой версии)."""


class GlobalStoreCorruptedError(GlobalVariableError, RuntimeError):
    """Байты значения в сегменте не сходятся (свёртка/магия 078, имя в блоке) — порча памяти, не тихий скип."""
