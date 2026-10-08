# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Boot-логгер ядра — один класс на все записи вех сборки и дублей оповещений (арх 040 §1.1 `KernelNotifications`;
арх 070 §2 п.4; вердикт архитектора по A-02 второго ревью).

Ядро получает ПУТЬ файла. Запись идёт через одну «лямбду записи» (`_sink`), и логгер подменяет её атомарно под
своим замком, когда меняется мир вокруг:

- пока менеджера актов нет (сборка до его старта, завершение после его остановки) — прямая запись в файл;
  это единственная тропа ядра к файлу мимо актов, и она в белом списке канона (правит архитектор);
- сразу после старта менеджера актов (`rebind_to_acts`) — строка ложится в очередь слоя, а пишет её актом
  `fs.file.append` поток-писарь вне всяких замков: оповещение рождается под `KernelLock`, а акт не атомарной
  ступени из-под замка не зовётся (арх 041 §2). `flush()` на контрольных точках сборки дожидается писаря.

Один писарь — один потребитель очереди: порядок строк — порядок рождения. Закрытый или не заданный лог — тихо
ничего (это дубль, не летопись).
"""
from kernel import system_acts
from kernel.acts import scope as acts_scope
from sync.atomic import Atomic
from sync.base import SpinWait, holders_alive_sanity
from sync.errors import WaitExhaustedError
from sync.locks import Lock
from sync.collections_concurrent import ConcurrentQueue
from sync.queues import BlockingQueue
from sync.threads import spawn_thread

#: Потолок ожидания писаря на контрольной точке: строки — микросекунды, акт — миллисекунды, 5 с — с запасом на CI.
FLUSH_DEADLINE = 5.0


def _deadline_sanity(seconds):
    """`sanity` «ждать осмысленно, пока не вышел потолок»; до старта актов часов нет — ждём без потолка (его и нечего ждать)."""
    started = system_acts.monotonic_or_none()
    if started is None:
        return lambda: True
    stop_at = started + seconds

    def sanity():
        now = system_acts.monotonic_or_none()
        return now is not None and now < stop_at
    return sanity


class BootLogger:
    """Boot-лог по пути файла: прямая запись до актов, запись актом после; подмена лямбды записи — атомарна."""

    __slots__ = ('_path', '_lock', '_sanity', '_sink', '_handle', '_append', '_queue', '_writer', '_stopping', '_busy', '_closed',
                 '_remembered', '_remembering')

    def __init__(self, path):
        if path is not None and (not isinstance(path, str) or not path):
            raise TypeError('boot-лог — путь файла (строка) или None')
        self._path = path
        #: Замок подмены лямбды записи: `write` зовётся под `KernelLock`, подмена — вне его; под этим замком —
        #: только своя очередь и свой файл.
        self._lock = Lock('bootlog', floor_check=False)
        self._sanity = holders_alive_sanity(self._lock)
        self._handle = None
        self._append = None
        self._queue = BlockingQueue('bootlog.lines')
        self._writer = None
        self._stopping = False
        self._busy = Atomic(0)                 # строк, принятых и ещё не уложенных в файл
        self._closed = path is None
        self._sink = self._write_direct
        #: Строки до «boot complete» запоминаются в ОЗУ — они входят в запись сборки (070 §2 п.4).
        self._remembered = ConcurrentQueue('bootlog.remembered')
        self._remembering = True

    @property
    def path(self):
        """Путь файла, пока лог открыт; `None` — лога нет или он закрыт."""
        return None if self._closed else self._path

    def stop_remembering(self):
        """Веха «boot complete» записана: дальше строки в запись сборки не идут; → запомненные строки кортежем."""
        self._remembering = False
        return self._remembered.drain()

    # --- запись (единственная дверь для всех строк boot-лога) ---

    def write(self, source, severity, code, text):
        if self._closed:
            return
        line = f'{system_acts.wall_clock_text_or_dash()} | {source} | {severity} | {code} | {text}\n'
        if self._remembering:
            self._remembered.enqueue(line.rstrip('\n'))
        with self._lock.held(self._sanity):
            self._sink(line)

    def _write_direct(self, line):
        # Тропа без актов (белый список): сборка до старта менеджера актов, завершение после его остановки.
        if self._handle is None:
            self._handle = open(self._path, 'a', encoding='utf-8')
        self._handle.write(line)
        self._handle.flush()

    def _write_by_queue(self, line):
        self._busy.increment()
        self._queue.enqueue(line)

    # --- атомарная подмена лямбды записи ---

    def rebind_to_acts(self, append_act):
        """Менеджер актов стартовал: под замком закрыть прямой файл, поднять писаря и переключить запись на очередь."""
        if self._closed:
            return
        with self._lock.held(self._sanity):
            self._close_handle()
            self._append = append_act
            self._stopping = False
            self._writer = spawn_thread(self._pump, sanity=lambda: not self._stopping, name='bootlog-writer')
            self._sink = self._write_by_queue

    def rebind_direct(self):
        """Менеджер актов останавливается: дописать очередь актом, остановить писаря и вернуться к прямой записи."""
        if self._append is None:
            return
        with self._lock.held(self._sanity):
            self._sink = self._write_direct
        self._stop_writer()
        for line in self._queue.drain():
            self._append_by_act(line)
            self._busy.add(-1)
        self._append = None

    def flush(self):
        """Дождаться, пока писарь уложит всё накопленное (контрольная точка сборки; зовётся вне замка ядра)."""
        if self._append is None or self._busy.get() == 0:
            return
        spin = SpinWait()
        sanity = _deadline_sanity(FLUSH_DEADLINE)
        while self._busy.get() > 0 and sanity():
            spin.spin_once()

    def close(self):
        """Закрыть лог: дописать очередь, остановить писаря, закрыть файл; дальнейшие строки — в никуда."""
        if self._closed:
            return
        self.rebind_direct()
        with self._lock.held(self._sanity):
            self._close_handle()
            self._closed = True

    # --- писарь ---

    def _pump(self):
        while True:
            try:
                line = self._queue.dequeue(lambda: not self._stopping)
            except WaitExhaustedError:
                return                                 # остановка: остаток очереди дописывает `rebind_direct`
            try:
                self._append_by_act(line)
            finally:
                self._busy.add(-1)

    def _append_by_act(self, line):
        with acts_scope.unrestricted_acts_scope():
            self._append.run(self._path, line.encode('utf-8'))

    def _stop_writer(self):
        writer, self._writer = self._writer, None
        if writer is None:
            return
        self._stopping = True
        writer.join(_deadline_sanity(FLUSH_DEADLINE))

    def _close_handle(self):
        handle, self._handle = self._handle, None
        if handle is not None:
            handle.close()
