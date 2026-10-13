# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`KernelSubsystem` — тонкий базовый класс подсистем ядра (арх 040 §1.1; навык `kernel` §3).

Даёт то, что нужно каждой подсистеме и не является поведением: непубличная ссылка на `Kernel`, имя,
`_notify` с подставленным источником, `debug_snapshot()`, хуки `_start()`/`_shutdown()`. Никаких общих
операций над реестрами — класс сервисный.

Второй рубеж после линтера (навык `kernel-lock` §3): при создании класса подсистемы каждый метод с именем
`*_atomic` обязан нести `@atomic_operation`, `*_long_atomic` — `@long_atomic_operation`; иначе класс не
создаётся (импорт падает). Линтер можно не запустить — импорт нельзя.
"""
#: MECHANISM: Каркас подсистем
from kernel.atomic import ATOMIC_MARKER, LONG_ATOMIC_MARKER, AtomicPostfixError


class KernelSubsystem:
    """Базовый класс подсистем; конструктор наследника делает только своё — связи в `_start()`."""

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        for name, member in cls.__dict__.items():
            if not callable(member):
                continue
            marker = getattr(member, '__fmaos_operation__', None)
            if name.endswith('_long_atomic') and marker != LONG_ATOMIC_MARKER:
                raise AtomicPostfixError(f'{cls.__name__}.{name}: имя обещает _long_atomic, а @long_atomic_operation нет')
            if (name.endswith('_atomic') and not name.endswith(('_long_atomic', '_non_atomic'))
                    and marker != ATOMIC_MARKER):
                raise AtomicPostfixError(f'{cls.__name__}.{name}: имя обещает _atomic, а @atomic_operation нет')

    def __init__(self, kernel, name):
        if not isinstance(name, str) or not name:
            raise ValueError('имя подсистемы — непустая строка')
        self._kernel = kernel
        self._name = name

    @property
    def name(self):
        return self._name

    def _notify(self, severity, code, payload=None):
        """Оповещение ядра от имени подсистемы (источник подставляется)."""
        self._kernel.notifications.kernel_notify_atomic(severity, code, payload, source=self._name)

    def _notify_from_any_thread(self, severity, code, payload=None):
        """Оповещение из любого потока, не беря `KernelLock` в чужом потоке (ТЗ 1.15ж, пакет 3.3: X-13г): в потоке
        цикла ядра — сразу; из потоков читателей и писателей каналов — отсоединённой задачей цикла (поток читателя
        замок не берёт никогда: во время «замри» он вис бы до самоотпуска). Ядро мертво — молчать некому слушать."""
        from kernel.tasks import schedule_or_defer_detached_kernel_task
        from sync.base import running_loop_or_none
        from sync.tasks import TaskHandle
        kernel = self._kernel
        if not kernel.is_alive():
            return
        loop = running_loop_or_none()
        if loop is not None and loop is kernel.event_loop:
            self._notify(severity, code, payload)
            return
        schedule_or_defer_detached_kernel_task(kernel, TaskHandle(f'{self._name}.notify:{code}'), self._notify_later,
                                               (severity, code, payload), reason=f'оповещении «{code}» из потока')

    async def _notify_later(self, severity, code, payload):
        if self._kernel.is_alive():
            self._notify(severity, code, payload)

    def debug_snapshot(self):
        """Состояние для отладочной панели; наследники расширяют."""
        return {'name': self._name, 'kind': type(self).__name__}

    def _start(self):
        """Фаза 2: связи через `Kernel`, регистрации. По умолчанию — ничего."""

    def _shutdown(self):
        """Обратный порядок при завершении. По умолчанию — ничего."""

    def _apply_config(self, changes):
        """Крючок применения `live`-настроек (ТЗ 1.15е-0 §3): `Kernel.settings` уже новый, `changes` — `{имя: значение}`
        применённого сразу; подсистема-владелец перечитывает своё. По умолчанию — ничего."""

    async def _shutdown_async(self):
        """Асинхронная финализация при штатном завершении (`kernel_shutdown_async`, 070 §6): в обратном порядке
        старта, после выгрузки модулей и до синхронного `_shutdown()`; владельцы пулов воркеров гасят их здесь.
        По умолчанию — ничего."""

    def _on_event_loop_attached(self, loop):
        """Сигнал «цикл запущен» от `Kernel` (070 §2 шаг 7): подсистема стравливает накопленное до цикла.

        Возвращает число задач, поставленных в цикл при стравливании (для отчёта `Kernel`). По умолчанию — 0.
        """
        return 0
