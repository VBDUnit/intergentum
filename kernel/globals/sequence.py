# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Порядок волн зеркала у получателя (ТЗ 1.15ж, пакет 6.6; вердикт 6.2; остаток CH-02).

Каждая волна несёт поколение зеркала хранилища-источника после изменения; поколение растёт в той же критической
секции, что и изменение, поэтому порядок поколений одного имени — порядок самих изменений. Писателей у хранилища
много (процессы машины), их волны идут разными каналами и приходят в любом порядке. Отсюда правила получателя:

- изменение имени применяется, только если оно новее уже применённого для этого имени из этого источника (поздняя
  старая волна не перетирает новую; волны разных имён друг друга не ждут);
- слепок источника несёт пары и поколение `G` одним захватом: после него волны источника не новее `G` отбрасываются
  (они уже в слепке), имя из слепка применяется, если новее применённого, а имя источника, которого в слепке нет,
  удаляется (его удаление у источника могло потеряться);
- контейнер до своего начального слепка волны копит, после — переигрывает их по правилам выше (волна об уже
  удалённом не оживит имя);
- нумерация ведётся по источнику: дыра (пришло `g`, нет `g − 1`), не закрывшаяся за срок, — признак потерянной
  волны; менеджер просит у корня источника слепок (`due_requests`).

Решения принимаются под замком упорядочивателя, применение — вне его: решения в порядке очереди применяет один
поток за раз (кто первым взял флаг применения — тот и разбирает очередь), так что порядок применения равен порядку
решений, а замки актов и хранилища под замком упорядочивателя не берутся. Состояние источников — простые словари и
множества, но трогают их только под этим замком (как поля структуры под мьютексом).

Поток цикла событий этот поточный замок не ждёт (находка 3.13t отчёта 1.15з; вердикт архитектора — (б)): замок держит и
поток читателя канала, и ждать его в цикле — нарушение этажей слоя. Поэтому покрытие (`covered`) и признак «ждёт
начальный слепок» (`awaiting`) публикуются неизменяемыми значениями в конце каждого участка под замком и читаются
без него; устаревшее покрытие — не больше нового (оно обещает меньше, а не лишнее), поэтому чтение без замка
безопасно. Остальные двери менеджер зовёт из цикла только через пул потоков (`run_blocking`)."""
import collections
import dataclasses

from kernel.globals.values import is_store_local_name
from sync.atomic import Atomic
from sync.base import holders_alive_sanity
from sync.locks import Lock


@dataclasses.dataclass(frozen=True, slots=True)
class MirrorChange:
    """Решение «применить»: имя, значение или удаление; источник (идентичность хранилища-автора) и номер изменения у
    него — они лягут в запись имени, а слепок этого мира понесёт их дальше (решение к отчёту 1.15ж, вопрос 3)."""

    name: str
    value: object
    deleted: bool
    source: tuple = ()
    generation: int = 0


class _Source:
    """Состояние одного источника (только под замком упорядочивателя)."""

    __slots__ = ('baseline', 'last', 'frontier', 'above', 'hole_since', 'asked')

    def __init__(self):
        #: Поколение последнего применённого слепка источника (`None` — слепка не было).
        self.baseline = None
        #: Имя → поколение последнего применённого изменения имени (из волны или слепка).
        self.last = {}
        #: Все поколения не больше `frontier` учтены; `None` — волн ещё не было.
        self.frontier = None
        #: Пришедшие поколения выше `frontier` (дыра между ними).
        self.above = set()
        #: Когда открылась дыра (монотонные секунды) или `None`.
        self.hole_since = None
        #: Слепок уже запрошен, ответа ещё нет.
        self.asked = False

    def account(self, generation, now):
        """Учесть поколение в нумерации; вернуть, новое ли оно (повтор — `False`)."""
        if self.frontier is None:
            self.frontier = generation - 1
        if generation <= self.frontier or generation in self.above:
            return False
        self.above.add(generation)
        self._advance()
        if self.above and self.hole_since is None:
            self.hole_since = now
        return True

    def cover(self, generation):
        """Всё не новее `generation` покрыто слепком."""
        self.frontier = generation if self.frontier is None else max(self.frontier, generation)
        self.above = {value for value in self.above if value > self.frontier}
        self._advance()

    def _advance(self):
        while self.frontier + 1 in self.above:
            self.frontier += 1
            self.above.remove(self.frontier)
        if not self.above:
            self.hole_since = None


#: Элемент `due_requests` «спросить родителя»: начальный слепок контейнера не пришёл за срок (источник — хранилище
#: родителя; его идентичность знает менеджер по докладу родителя).
PARENT = None


class MirrorSequencer:
    """Упорядочиватель волн зеркала одного мира. `apply(change)` — применить решение (внутренний путь менеджера);
    `awaiting_since` — мир ждёт начальный слепок от родителя (контейнер) с этого момента: до слепка волны копятся."""

    def __init__(self, apply, *, awaiting_since=None, own=None):
        self._apply = apply
        #: Своё хранилище: свои записи в чужом слепке не применяются — о своём этот мир знает лучше (сбой А).
        self._own = None if own is None else tuple(own)
        #: Решено, но ещё не применено: источник → {поколение: сколько} — вектор слепка не обещает непримененного.
        self._pending = {}
        self._lock = Lock('globals.mirror_order')
        self._sanity = holders_alive_sanity(self._lock)
        self._sources = {}
        self._awaiting_since = awaiting_since
        self._awaiting_asked = False
        self._buffered = []
        self._queue = collections.deque()
        self._applying = Atomic(0)
        #: Опубликованное (под замком, в конце участка) — читается без него: покрытие и «ждёт слепок».
        self._covered = ()
        self._awaiting_published = awaiting_since is not None

    @property
    def awaiting(self):
        """Ждёт ли мир начальный слепок — опубликованное значение, без замка (читается и из потока цикла)."""
        return self._awaiting_published

    def _publish(self):
        """Под замком упорядочивателя, в конце участка: опубликовать покрытие и «ждёт слепок» неизменяемыми значениями
        (присваивание ссылки — одна операция; читатель видит старое или новое целиком)."""
        out = []
        for store, source in self._sources.items():
            if source.frontier is None or store == self._own:
                continue
            frontier = source.frontier
            held = self._pending.get(store)
            if held:
                frontier = min(frontier, min(held) - 1)
            if frontier >= 0:
                out.append((store, frontier))
        self._covered = tuple(out)
        self._awaiting_published = self._awaiting_since is not None

    def _source(self, store):
        source = self._sources.get(store)
        if source is None:
            source = self._sources[store] = _Source()
        return source

    def since(self, store):
        """Последнее поколение источника, покрытое без дыр, или `None`."""
        with self._lock.held(self._sanity):
            source = self._sources.get(tuple(store))
            return None if source is None else source.frontier

    # --- приём ---

    def on_wave(self, store, name, value, deleted, generation, now):
        """Волна источника `store`: решить и применить (или отложить до начального слепка)."""
        store = tuple(store)
        with self._lock.held(self._sanity):
            if self._awaiting_since is not None:
                self._buffered.append((store, name, value, deleted, generation, now))
                return
            self._decide_wave(store, name, value, deleted, generation, now)
            self._publish()
        self._drain()

    def _decide_wave(self, store, name, value, deleted, generation, now):
        source = self._source(store)
        source.account(generation, now)
        if source.baseline is not None and generation <= source.baseline:
            return                                         # уже в слепке
        if generation <= source.last.get(name, -1):
            return                                         # новее этого уже применено
        source.last[name] = generation
        self._enqueue(MirrorChange(name, value, deleted, store, generation))

    def _enqueue(self, change):
        """Под замком упорядочивателя: решение в очередь и в учёт непримененного."""
        held = self._pending.setdefault(change.source, {})
        held[change.generation] = held.get(change.generation, 0) + 1
        self._queue.append(change)

    def _applied(self, change):
        with self._lock.held(self._sanity):
            held = self._pending.get(change.source)
            if held is None:
                return
            left = held.get(change.generation, 0) - 1
            if left > 0:
                held[change.generation] = left
            else:
                held.pop(change.generation, None)
                if not held:
                    del self._pending[change.source]
            self._publish()

    def covered(self):
        """`((источник, поколение), …)`: волны каждого чужого источника не новее поколения уже лежат в хранилище этого
        мира. Читается ДО слепка хранилища — слепок видит всё обещанное (и, может быть, больше). Опубликованное
        значение, без замка: зовут его и из потока цикла, и из-под замка ядра."""
        return self._covered

    def on_snapshot(self, store, generation, pairs, frontiers=()):
        """Слепок источника (`pairs=None` — у источника с запрошенного поколения ничего нового). Вернуть, применён ли
        слепок (старый и пустой ответ — нет).

        Запись — `(имя, значение)` (автор — сам источник, номер — поколение слепка) либо `(имя, значение, автор,
        номер)`: имя применяется по порядку своего автора; записи этого мира не применяются (сбой А). Покрытие —
        источник слепка до его поколения плюс `frontiers` (что отправитель уже применил от чужих): имя каждого
        покрытого источника, которого в слепке нет, удаляется — его удаление могло потеряться (сбой Б)."""
        store = tuple(store)
        with self._lock.held(self._sanity):
            source = self._source(store)
            source.asked = False
            if self._awaiting_since is not None:
                self._awaiting_asked = False
            if pairs is None or (source.baseline is not None and generation <= source.baseline):
                return False
            coverage = {store: generation}
            for covered, frontier in frontiers:
                covered = tuple(covered)
                if covered != self._own:
                    coverage[covered] = max(coverage.get(covered, -1), frontier)
            present = set()
            for entry in pairs:
                name, value = entry[0], entry[1]
                origin, written = (entry[2], entry[3]) if len(entry) == 4 else (None, generation)
                if is_store_local_name(name):
                    continue                               # значения хранилища родителя получателю не принадлежат
                present.add(name)
                author = store if origin is None else tuple(origin)
                if author == self._own:
                    continue
                known = self._source(author)
                if known.last.get(name, -1) < written:
                    known.last[name] = written
                    self._enqueue(MirrorChange(name, value, False, author, written))
            for author, frontier in coverage.items():
                known = self._source(author)
                for name, last in tuple(known.last.items()):
                    if name not in present and last <= frontier:
                        known.last[name] = frontier
                        self._enqueue(MirrorChange(name, None, True, author, frontier))
                known.baseline = frontier if known.baseline is None else max(known.baseline, frontier)
                known.cover(frontier)
            if self._awaiting_since is not None:              # первый слепок — от родителя
                self._awaiting_since = None
                buffered, self._buffered = self._buffered, []
                for wave in buffered:
                    self._decide_wave(*wave)
            self._publish()
        self._drain()
        return True

    def request_failed(self, store):
        """Запрос слепка не удался — следующий срок дыры спросит снова."""
        with self._lock.held(self._sanity):
            if store is PARENT:
                self._awaiting_asked = False
                return
            source = self._sources.get(tuple(store))
            if source is not None:
                source.asked = False

    def due_requests(self, now, timeout):
        """Источники, чья дыра старше `timeout` и чей слепок ещё не запрошен: `((источник, since), …)`; каждый
        отмечается запрошенным. Начальный слепок не пришёл за срок — `(PARENT, None)`."""
        out = []
        with self._lock.held(self._sanity):
            if (self._awaiting_since is not None and not self._awaiting_asked
                    and now - self._awaiting_since >= timeout):
                self._awaiting_asked = True
                self._awaiting_since = now
                out.append((PARENT, None))
            for store, source in self._sources.items():
                if source.asked or source.hole_since is None or now - source.hole_since < timeout:
                    continue
                source.asked = True
                source.hole_since = now                    # следующий срок — от запроса
                out.append((store, source.frontier))
            self._publish()
        return tuple(out)

    def mark_asked(self, store):
        """Запрос слепка ушёл вне срока дыры (страховка контейнера после старта)."""
        with self._lock.held(self._sanity):
            if store is PARENT:
                self._awaiting_asked = True
            else:
                self._source(tuple(store)).asked = True

    # --- применение ---

    def _drain(self):
        """Решения — по очереди, одним потоком за раз; занят флаг — разберёт тот, кто его держит."""
        queue = self._queue
        while queue:
            if self._applying.compare_exchange(0, 1) != 0:
                return
            try:
                while True:
                    try:
                        change = queue.popleft()
                    except IndexError:
                        break
                    try:
                        self._apply(change)
                    finally:
                        self._applied(change)
            finally:
                self._applying.set(0)
