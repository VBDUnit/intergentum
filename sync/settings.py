# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настройки слоя примитивов (арх 006 §3 «Slim», §6 «отладочный режим»; навык §4, §7).

Простой объект, читается при старте. Слой файлов не читает: значения задаёт вызывающий — ядро из
своих настроек, тесты — `verbose` с малым квантом. Сборка Python влияет ТОЛЬКО на дефолт `spin`
(и на одну строку boot-лога, которую пишет ядро) — на поведение примитивов она не влияет: примитивы
всегда настоящие (арх 006 §1).

Многопоточность: объект настроек неизменяем после создания; `configure()` подменяет ссылку целиком —
чтение `current()` в любом потоке видит либо старый объект целиком, либо новый целиком.
"""
import sys

#: Три уровня отладочного режима (арх 006 §6): `off` — ноль накладных; `minimal` — кто последний
#: захватил + сторож иерархии; `verbose` — плюс откуда и когда, история захватов, граф ожидания.
DEBUG_OFF = 'off'
DEBUG_MINIMAL = 'minimal'
DEBUG_VERBOSE = 'verbose'
DEBUG_MODES = (DEBUG_OFF, DEBUG_MINIMAL, DEBUG_VERBOSE)

#: Итераций `SpinWait` перед kernel-ожиданием на свободно-поточной сборке: 10 — ровно чистые повторы
#: попытки без уступки процессора (как первые десять итераций `SpinWait` в C#): единицы микросекунд,
#: длительность короткой критической секции, которую Slim и хочет переждать без ухода в ядро ОС.
#: Дальше лестница уступает процессор (`sched_yield`), а при тысяче готовых к запуску потоков один
#: yield стоит десятки миллисекунд — CI `3.13t` показал это на тесте пула; поэтому по умолчанию до
#: уступок не доходим.
FREE_THREADED_SPIN = 10
#: Квант межпоточного ожидания по умолчанию: 100 мс — середина коридора канона 50–200 мс (арх 006 §2).
DEFAULT_QUANTUM = 0.1
#: Квант тяжёлых ожиданий (межпроцессных, пула потоков): 1 с (арх 006 §2).
DEFAULT_HEAVY_QUANTUM = 1.0
#: Потолок пула потоков слоя: потоки пула стоят в блокирующих ожиданиях (внешний мир), а не считают,
#: поэтому потолок — про дескрипторы и стеки (64 × 8 МБ виртуального стека), а не про ядра процессора.
DEFAULT_THREAD_POOL_MAX = 64
#: Длина истории захватов в `verbose`: 16 последних — хватает увидеть, кто ходил перед зависанием, и
#: мало, чтобы история не стала утечкой на горячем замке.
DEFAULT_HISTORY = 16


def gil_enabled():
    """Включён ли GIL в этой сборке; на версиях без `sys._is_gil_enabled` — «включён»."""
    return bool(getattr(sys, '_is_gil_enabled', lambda: True)())


def default_spin():
    """Дефолт `spin` по сборке: 0 под GIL (крутящийся поток держит GIL и мешает тому, кого ждёт)."""
    return 0 if gil_enabled() else FREE_THREADED_SPIN


class SyncSettings:
    """Неизменяемый набор настроек слоя."""

    __slots__ = ('spin', 'quantum', 'heavy_quantum', 'debug', 'thread_pool_max', 'history')

    def __init__(self, *, spin=None, quantum=DEFAULT_QUANTUM, heavy_quantum=DEFAULT_HEAVY_QUANTUM,
                 debug=DEBUG_MINIMAL, thread_pool_max=DEFAULT_THREAD_POOL_MAX, history=DEFAULT_HISTORY):
        if spin is None:
            spin = default_spin()
        if not isinstance(spin, int) or spin < 0:
            raise ValueError(f'spin — неотрицательное целое число итераций, получено {spin!r}')
        for label, value in (('quantum', quantum), ('heavy_quantum', heavy_quantum)):
            if not isinstance(value, (int, float)) or value <= 0:
                raise ValueError(f'{label} — положительное число секунд, получено {value!r}')
        if debug not in DEBUG_MODES:
            raise ValueError(f'режим отладки {debug!r} не существует; допустимые: {DEBUG_MODES}')
        if not isinstance(thread_pool_max, int) or thread_pool_max < 1:
            raise ValueError(f'thread_pool_max — целое ≥ 1, получено {thread_pool_max!r}')
        if not isinstance(history, int) or history < 1:
            raise ValueError(f'history — целое ≥ 1, получено {history!r}')
        object.__setattr__(self, 'spin', spin)
        object.__setattr__(self, 'quantum', float(quantum))
        object.__setattr__(self, 'heavy_quantum', float(heavy_quantum))
        object.__setattr__(self, 'debug', debug)
        object.__setattr__(self, 'thread_pool_max', thread_pool_max)
        object.__setattr__(self, 'history', history)

    def __setattr__(self, name, value):
        raise AttributeError('SyncSettings неизменяем: создай новый объект и передай в configure()')

    def __repr__(self):
        return (f'SyncSettings(spin={self.spin}, quantum={self.quantum}, heavy_quantum={self.heavy_quantum}, '
                f'debug={self.debug!r}, thread_pool_max={self.thread_pool_max}, history={self.history})')


#: Действующие настройки процесса. Единственное изменяемое имя уровня модуля в слое — и это не «кеш на
#: всякий случай», а сама «глобальная настройка слоя, читается при старте» из канона (арх 006 §6):
#: одна ссылка, подменяемая целиком.
_current = SyncSettings()


def configure(settings):
    """Задать настройки слоя (ядро — при старте; тесты — в `setUp`). Возвращает прежние."""
    global _current
    if not isinstance(settings, SyncSettings):
        raise TypeError(f'configure ждёт SyncSettings, получено {type(settings).__name__}')
    previous = _current
    _current = settings
    return previous


def current():
    """Действующие настройки слоя."""
    return _current


def debug_mode():
    """Действующий режим отладки слоя (`DEBUG_OFF` / `DEBUG_MINIMAL` / `DEBUG_VERBOSE`) — одно место чтения."""
    return _current.debug
