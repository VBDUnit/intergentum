# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настройки ядра — неизменяемый объект; значения даёт до-ядерный `main` (чтение файлов — до ядра, 070 §2)."""


class KernelSettings:
    """Настройки процесса ядра. Ядро файлов не читает: объект собирает `main` из `global_settings.toml`."""

    __slots__ = ('lock_quantum', 'long_hold_threshold', 'notification_ring', 'bootlog_whole_run')

    def __init__(self, *, lock_quantum=0.1, long_hold_threshold=0.15, notification_ring=256,
                 bootlog_whole_run=False):
        #: Квант ожидания `KernelLock` (навык `kernel-lock` §2: по умолчанию 100 мс — межпоточный коридор 006).
        if not isinstance(lock_quantum, (int, float)) or lock_quantum <= 0:
            raise ValueError(f'lock_quantum — положительные секунды, получено {lock_quantum!r}')
        #: Порог сторожа долгого удержания замка (навык `kernel-lock` §6: 50 мс — на два порядка больше
        #: микросекундной атомарной операции, но меньше заметной глазу задержки).
        if not isinstance(long_hold_threshold, (int, float)) or long_hold_threshold <= 0:
            raise ValueError(f'long_hold_threshold — положительные секунды, получено {long_hold_threshold!r}')
        #: Кольцо оповещений: 256 последних — хватает на дамп агонии и на кадр снимка между тактами.
        if not isinstance(notification_ring, int) or notification_ring < 1:
            raise ValueError(f'notification_ring — целое ≥ 1, получено {notification_ring!r}')
        object.__setattr__(self, 'lock_quantum', float(lock_quantum))
        object.__setattr__(self, 'long_hold_threshold', float(long_hold_threshold))
        object.__setattr__(self, 'notification_ring', notification_ring)
        object.__setattr__(self, 'bootlog_whole_run', bool(bootlog_whole_run))

    def __setattr__(self, name, value):
        raise AttributeError('KernelSettings неизменяем')

    def __repr__(self):
        return (f'KernelSettings(lock_quantum={self.lock_quantum}, long_hold_threshold={self.long_hold_threshold}, '
                f'notification_ring={self.notification_ring}, bootlog_whole_run={self.bootlog_whole_run})')
