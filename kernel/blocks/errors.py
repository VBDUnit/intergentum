# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ошибки менеджера блоков — диагностируемые, с ключом блока и причиной (`general-coding` §4.6; арх 010 §5)."""


class BlockError(Exception):
    """Корень ошибок менеджера блоков."""


class BlockRangeError(BlockError, ValueError):
    """Диапазон чтения вне блока или больше предела разового чтения."""


class BlockCorruptedError(BlockError):
    """Блок помечен ошибочным, реакция `raise`: содержимое недостоверно, чтение невозможно."""

    def __init__(self, key, reason):
        self.key = key
        self.reason = reason
        super().__init__(f'блок {key} ошибочный: {reason}; байты недостоверны, чтение запрещено (реакция raise)')


class BlockCategoryError(BlockError, ValueError):
    """Недопустимая температура или её смена для категории блока (проверка аргумента, не отказ менеджера)."""


class BlockSourceError(BlockError, ValueError):
    """Источник блока недопустим: своп-файл ядра, выключенный своп, файл изменился во время создания."""


class BlockFingerprintError(BlockSourceError):
    """Файл-источник не тот, что ожидал вызывающий: отпечаток `(размер, mtime_ns)` из записи тела разошёлся с
    файлом до чтения (ТЗ 1.15ж, пакет 4.4) — получатель отличает подмену от прочих отказов источника."""


class BlockStateError(BlockError, RuntimeError):
    """Порванное состояние блока — нарушен инвариант (холодный без файла, чужое хранилище)."""


class BlockReadError(BlockError, OSError):
    """Чтение из файла дало меньше байт, чем обещал отпечаток: файл усечён — усечённая выдача запрещена."""


class BlockSwapFileError(BlockError, PermissionError):
    """Публичный файловый акт обратился к своп-файлу ядра: своп закрыт для `fs.*` (концепт 010)."""


class BlockLinkedFileError(BlockError, PermissionError):
    """Публичный файловый акт меняет файл под блоком-ссылкой при настройке `refuse`."""


class BlockWatchLimitError(BlockError, RuntimeError):
    """Потолок наблюдений ОС исчерпан, вытеснить нечего, реакция `raise`: блок-ссылка не создан."""
