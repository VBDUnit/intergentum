# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Мир слоя примитивов — поставщик сведений о внешнем мире (вердикт архитектора по вопросу 6 второго ревью).

Примитив сам наружу не лезет: всё, что он хочет знать о мире, он спрашивает у вызываемых, которые ему дали при
создании. Таких вопросов четыре, и они — весь «внешний мир» межпроцессного этажа:

- `pid()` — кто я (pid текущего процесса; пишется в слоты держателей и намерений);
- `monotonic()` — монотонные секунды: heartbeat держателей и метки намерений (вердикт по вопросу 3: часы
  heartbeat — монотонные; на одной машине они общие для всех процессов, в отличие от стенных, которые
  прыгают при переводе времени);
- `process_alive(pid)` — существует ли процесс (зомби — мёртв);
- `process_start_token(pid)` — жетон старта процесса (целое в единицах ОС) или `None`: процесса нет или ОС
  жетона не отдаёт.

Кто даёт вызываемые — решает создатель примитива: ядро после старта менеджера актов даёт вызовы актов
(`kernel/system_acts.py::world()`); тела встроенных актов и сборка ядра до старта актов — прямые вызовы ОС
(`sync/os_world.py`, единственная реализация на ОС в слое; белый список канона). Поверх четырёх вопросов —
чистая логика личности процесса, одна на всех: `identity`, `current`, `is_same` (смерть держателя признаётся
только по ДОКАЗАТЕЛЬСТВУ — pid не жив или жетон старта не совпал; вердикт по вопросу 9 отчёта 1.8: ОС
переиспользует номера, и новый процесс с тем же pid выглядел бы «живым держателем»; так же решают PostgreSQL,
Qt `QLockFile`, py-filelock).

Что миром НЕ является: физика ожидания примитива (сон, уступка процессора, дедлайн кванта) и его субстрат
(`multiprocessing`-примитивы, сегмент разделяемой памяти, байтовый замок файла) — это сам примитив, как таймер
внутри `Lock.acquire(timeout)`; они не пишутся в общее состояние и не служат суждениям о других процессах.

Многопоточность: мир — неизменяемый набор вызываемых; единственное изменяемое поле — кеш личности своего
процесса, перезаписываемый целиком одним присваиванием (гонка двух потоков даёт одинаковое значение).
"""
import dataclasses


@dataclasses.dataclass(frozen=True, slots=True)
class ProcessIdentity:
    """Личность процесса: pid + жетон старта (0 — ОС жетона не отдаёт, личность держится на одном pid)."""

    pid: int
    start_token: int = 0


class World:
    """Четыре вызываемых о внешнем мире и чистая логика личности процесса поверх них."""

    __slots__ = ('_pid', '_monotonic', '_process_alive', '_process_start_token', '_current')

    def __init__(self, *, pid, monotonic, process_alive, process_start_token):
        for label, question in (('pid', pid), ('monotonic', monotonic), ('process_alive', process_alive),
                                ('process_start_token', process_start_token)):
            if not callable(question):
                raise TypeError(f'World: {label} — вызываемый, получено {type(question).__name__}')
        self._pid = pid
        self._monotonic = monotonic
        self._process_alive = process_alive
        self._process_start_token = process_start_token
        self._current = None

    # --- четыре вопроса ---

    def pid(self):
        """pid текущего процесса."""
        return self._pid()

    def monotonic(self):
        """Монотонные секунды для heartbeat и меток."""
        return self._monotonic()

    def process_alive(self, pid):
        """Существует ли процесс `pid` (зомби — мёртв)."""
        return self._process_alive(pid)

    def process_start_token(self, pid):
        """Жетон старта процесса `pid` или `None`."""
        return self._process_start_token(pid)

    # --- личность процесса (чистая логика, одна на всех) ---

    def identity(self, pid):
        """`ProcessIdentity` живого процесса или `None`, если его нет."""
        if not self.process_alive(pid):
            return None
        return ProcessIdentity(pid, self.process_start_token(pid) or 0)

    def current(self):
        """Личность текущего процесса (кешируется: жетон своего процесса не меняется)."""
        identity = self._current
        me = self.pid()
        if identity is None or identity.pid != me:
            identity = self._current = ProcessIdentity(me, self.process_start_token(me) or 0)
        return identity

    def is_same(self, pid, token):
        """Тот же ли это процесс, что записан как `(pid, token)`: pid жив И жетон совпал.

        Жетон `0` (не записан) или жетон, который мир сейчас не отдал, — личность держится на одном pid: лучше
        считать держателя живым, чем отобрать замок у живого по незнанию."""
        if pid <= 0 or not self.process_alive(pid):
            return False
        if not token:
            return True
        actual = self.process_start_token(pid)
        return actual is None or actual == token

    def __repr__(self):
        return f'World(pid={self._pid!r}, monotonic={self._monotonic!r})'
