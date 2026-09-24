# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настройки ядра — неизменяемый объект; значения даёт до-ядерный `main` (чтение файлов — до ядра, 070 §2)."""
from sync.settings import DEBUG_MINIMAL, DEBUG_MODES, DEBUG_OFF


class KernelSettings:
    """Настройки процесса ядра. Ядро файлов не читает: объект собирает `main` из `global_settings.toml`."""

    __slots__ = ('lock_quantum', 'long_hold_threshold', 'notification_ring', 'bootlog_whole_run', 'event_cascade_limit',
                 'atomic_act_threshold', 'atomic_act_lies_count', 'atomic_act_lies_window', 'act_max_objects',
                 'act_max_bytes', 'debug')

    def __init__(self, *, lock_quantum=0.1, long_hold_threshold=0.15, notification_ring=256,
                 bootlog_whole_run=False, event_cascade_limit=16, atomic_act_threshold=0.3, atomic_act_lies_count=3,
                 atomic_act_lies_window=60.0, act_max_objects=10**6, act_max_bytes=10**12, debug=DEBUG_MINIMAL):
        #: Режим отладки ядра (арх 040 §2): те же три режима, что у слоя примитивов; `off` — рабочий. От режима
        #: зависят сторожа, которые измеряют время актами: удержание замка и честность атомарных актов.
        if debug not in DEBUG_MODES:
            raise ValueError(f'debug — одно из {DEBUG_MODES}, получено {debug!r}')
        object.__setattr__(self, 'debug', debug)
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
        #: Порог каскада «атомарная операция → синхронные обработчики → атомарная…» (концепт 050: 16 —
        #: глубже честная реакция не уходит, а кольцо через 16 разных модулей уже не случайность).
        if not isinstance(event_cascade_limit, int) or isinstance(event_cascade_limit, bool) or event_cascade_limit < 1:
            raise ValueError(f'event_cascade_limit — целое ≥ 1, получено {event_cascade_limit!r}')
        #: Сторож честности атомарных актов (арх 041 §2): порог 300 мс с запасом на лаги машины, N превышений
        #: за окно → WARNING `acts.atomic_lies`; единичное превышение — не событие.
        if not isinstance(atomic_act_threshold, (int, float)) or atomic_act_threshold <= 0:
            raise ValueError(f'atomic_act_threshold — положительные секунды, получено {atomic_act_threshold!r}')
        if (not isinstance(atomic_act_lies_count, int) or isinstance(atomic_act_lies_count, bool)
                or atomic_act_lies_count < 1):
            raise ValueError(f'atomic_act_lies_count — целое ≥ 1, получено {atomic_act_lies_count!r}')
        if not isinstance(atomic_act_lies_window, (int, float)) or atomic_act_lies_window <= 0:
            raise ValueError(f'atomic_act_lies_window — положительные секунды, получено {atomic_act_lies_window!r}')
        #: Лимиты границы актов (арх 041 §4): ≤ 10⁶ объектов и ≤ 10¹² байт на вызов, проверяются ДО клона.
        for label, value in (('act_max_objects', act_max_objects), ('act_max_bytes', act_max_bytes)):
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise ValueError(f'{label} — целое ≥ 1, получено {value!r}')
        object.__setattr__(self, 'atomic_act_threshold', float(atomic_act_threshold))
        object.__setattr__(self, 'atomic_act_lies_count', atomic_act_lies_count)
        object.__setattr__(self, 'atomic_act_lies_window', float(atomic_act_lies_window))
        object.__setattr__(self, 'act_max_objects', act_max_objects)
        object.__setattr__(self, 'act_max_bytes', act_max_bytes)
        object.__setattr__(self, 'lock_quantum', float(lock_quantum))
        object.__setattr__(self, 'long_hold_threshold', float(long_hold_threshold))
        object.__setattr__(self, 'notification_ring', notification_ring)
        object.__setattr__(self, 'bootlog_whole_run', bool(bootlog_whole_run))
        object.__setattr__(self, 'event_cascade_limit', event_cascade_limit)

    def __setattr__(self, name, value):
        raise AttributeError('KernelSettings неизменяем')

    def __repr__(self):
        return (f'KernelSettings(lock_quantum={self.lock_quantum}, long_hold_threshold={self.long_hold_threshold}, '
                f'notification_ring={self.notification_ring}, bootlog_whole_run={self.bootlog_whole_run}, '
                f'event_cascade_limit={self.event_cascade_limit}, atomic_act_threshold={self.atomic_act_threshold}, '
                f'atomic_act_lies_count={self.atomic_act_lies_count}, atomic_act_lies_window={self.atomic_act_lies_window}, '
                f'act_max_objects={self.act_max_objects}, act_max_bytes={self.act_max_bytes}, debug={self.debug!r})')

    @property
    def guards_measure(self):
        """Меряют ли сторожа время (удержание замка, честность атомарных актов): в `off` — нет."""
        return self.debug != DEBUG_OFF
