# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""render.shared — общая память параллельного рендера (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §21).

Арена — один блок `multiprocessing.shared_memory` с именованными типизированными плоскостями.
Два употребления, один механизм:

  * АРЕНА КАДРА — плоскости буферов (цвет, глубина, нормали, элементы): воркеры пишут свои тайлы
    прямо в них, главный не копирует их, пока рендер идёт;
  * АРЕНА СЦЕНЫ — числовые массивы задания. `pack_job` сериализует задание `pickle`'ом с
    `persistent_id`: КАЖДЫЙ числовой `array.array`, где бы он ни лежал (пакет, рендер-меши, BVH,
    текстуры), уходит в арену, в заголовке остаётся ссылка. Покрытие эмерджентно — новых полей
    никто не перечисляет. Воркер получает массивы как `memoryview` ТОЛЬКО ДЛЯ ЧТЕНИЯ: запись
    падает громко, а не портит данные соседей.

Заголовок задания уходит воркеру один раз за рендер, массивы не копируются ни при fork, ни при spawn.

Файл ВНЕШНЕЙ СРЕДЫ (ТЗ_ЛИНТЕР п.4: общая память и `pickle` — временное исключение до двери пула,
решение владельца 03.11); обычные файлы либы импортируют его только внутри функций. Плоскости
(`Planes`) — чистый модуль `render/planes.py`.
"""
import array as _array
import io as _io
import pickle as _pickle

from ..core.errors import MalformedError, MemoryExceededError

#: числовые коды `array`, которые идут в арену (у всех есть формат memoryview)
NUMERIC_TYPECODES = frozenset("bBhHiIlLqQfd")
_ALIGN = 8


# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: arena {
# ⛔ «НЕ ЛЕЗЬ СЮДА СВОИМИ ПОТНЫМИ РУЧОНКАМИ — НЕ ЛОМАЙ РАСПАРАЛЛЕЛИВАНИЕ, ЗДЕСЬ ВСЁ
# ⛔ СДЕЛАНО ПО УМУ.» Почему так и почему нельзя иначе — ПАРАЛЛЕЛЬ_НЕ_ЛОМАТЬ.md §5 `arena`.
# ⛔ Любая правка ниже валит стенд (tools/check_parallel_guard.py), пока не принята явно:
# ⛔ --accept arena --why "почему параллель цела".
# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def _open_shm(name=None, size=0):
    """Создать (name=None) или присоединиться к блоку. Присоединение не регистрирует блок у
    трекера ресурсов процесса (владелец — главный; иначе трекер воркера удалил бы чужой блок)."""
    from multiprocessing import shared_memory as _shm
    if name is None:
        return _shm.SharedMemory(create=True, size=max(size, 1))
    try:
        return _shm.SharedMemory(name=name, track=False)
    except TypeError:                                   # Python < 3.13: параметра track нет
        return _shm.SharedMemory(name=name)


def _layout(planes):
    """[(имя, код, число)] → ({имя: (код, смещение, число)}, всего байт); смещения выровнены."""
    lay = {}
    off = 0
    for name, tc, count in planes:
        if tc not in NUMERIC_TYPECODES:
            raise MalformedError("arena: code %r is not numeric" % (tc,))
        if name in lay:
            raise MalformedError("arena: plane %r twice" % (name,))
        count = int(count)
        if count < 0:
            raise MalformedError("arena: negative size of plane %r" % (name,))
        lay[name] = (tc, off, count)
        off += count * _array.array(tc).itemsize
        off = (off + _ALIGN - 1) // _ALIGN * _ALIGN
    return lay, off


class SharedArena:
    """
    Владелец блока общей памяти (главный процесс). `planes` — [(имя, код array, число элементов)].
    Кортизол на весь блок — ДО аллокации (правило 10, §16). `view(имя)` — записываемый вид плоскости;
    `descriptor()` — то, что уходит воркеру (имя блока и раскладка, сотни байт); `close()` —
    отпустить виды, закрыть и удалить блок.
    """
    __slots__ = ("layout", "nbytes", "_shm", "_views", "_h")

    #: живые записываемые виды всех арен процесса: id(вид) → (арена, плоскость). По нему
    #: `pack_job` узнаёт массив, уже лежащий в общей памяти, и кладёт в задание ССЫЛКУ (АРХ §21.4 п.2)
    _LIVE = {}

    def __init__(self, h, planes):
        lay, total = _layout(planes)
        h.stress()
        h.bits_cost(total, 40)
        h.charge(total)                                  # пик памяти — до аллокации
        h.stress_amount(total / 65536.0)
        self._h = h
        self.layout = lay
        self.nbytes = total
        self._views = {}
        try:
            self._shm = _open_shm(size=total)
        except (OSError, MemoryError):
            h.release(total)
            raise MemoryExceededError("shared memory arena (%d B) was not allocated" % total)

    @property
    def name(self):
        return self._shm.name if self._shm is not None else None

    def descriptor(self):
        return (self._shm.name, tuple(sorted(self.layout.items())))

    def view(self, name):
        v = self._views.get(name)
        if v is None:
            tc, off, count = self.layout[name]
            size = count * _array.array(tc).itemsize
            v = memoryview(self._shm.buf)[off:off + size].cast(tc)
            self._views[name] = v
            SharedArena._LIVE[id(v)] = (self, name)
        return v

    def fill(self, name, value):
        """Залить плоскость значением — копированием байтов, не поэлементным циклом."""
        tc, off, count = self.layout[name]
        if count:
            v = self.view(name)
            v[:] = _array.array(tc, [value]) * count

    def close(self):
        """Отпустить виды (иначе BufferError), закрыть и удалить блок. Повторный вызов безопасен."""
        for v in self._views.values():
            SharedArena._LIVE.pop(id(v), None)
            try:
                v.release()
            except ValueError:
                pass
        self._views = {}
        shm = self._shm
        self._shm = None
        if shm is not None:
            try:
                shm.close()
            finally:
                try:
                    shm.unlink()
                except FileNotFoundError:
                    pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class ArenaView:
    """Присоединение к чужой арене (воркер). `readonly=True` — виды только для чтения."""
    __slots__ = ("layout", "_shm", "_views", "_readonly")

    def __init__(self):
        self._shm = None
        self._views = {}

    @classmethod
    def attach(cls, descriptor, readonly=True):
        name, lay = descriptor
        av = cls()
        av.layout = dict(lay)
        av._readonly = readonly
        av._shm = _open_shm(name=name)
        return av

    def get(self, name):
        v = self._views.get(name)
        if v is None:
            tc, off, count = self.layout[name]
            size = count * _array.array(tc).itemsize
            base = memoryview(self._shm.buf)[off:off + size]
            if self._readonly:
                base = base.toreadonly()
            v = base.cast(tc)
            self._views[name] = v
        return v

    def try_close(self):
        """Отпустить виды и закрыть присоединение. False — кто-то ещё держит вид (BufferError):
        присоединение остаётся, можно повторить после сборки мусора."""
        for v in self._views.values():
            try:
                v.release()
            except (ValueError, BufferError):
                pass
        self._views = {}
        shm = self._shm
        if shm is None:
            return True
        try:
            shm.close()
        except BufferError:
            return False
        self._shm = None
        return True

    def close(self):
        """Отпустить виды и закрыть присоединение (блок удаляет владелец). Если кто-то ещё держит
        вид (BufferError) — блок остаётся отображённым до конца процесса: память владельцем уже
        освобождена (unlink), это не утечка блока, а лишь отображение."""
        if not self.try_close():
            self._shm = None
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: arena }


# ─────────────────────────────────────────────────────────────────────────────
# ЗАДАНИЕ: заголовок (pickle) + арена сцены (числовые массивы)
# ─────────────────────────────────────────────────────────────────────────────

# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: job {
# ⛔ «НЕ ЛЕЗЬ СЮДА СВОИМИ ПОТНЫМИ РУЧОНКАМИ — НЕ ЛОМАЙ РАСПАРАЛЛЕЛИВАНИЕ, ЗДЕСЬ ВСЁ
# ⛔ СДЕЛАНО ПО УМУ.» Почему так и почему нельзя иначе — ПАРАЛЛЕЛЬ_НЕ_ЛОМАТЬ.md §5 `job`.
# ⛔ Любая правка ниже валит стенд (tools/check_parallel_guard.py), пока не принята явно:
# ⛔ --accept job --why "почему параллель цела".
# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
class _Collector(_pickle.Pickler):
    """Pickler, уводящий каждый числовой array.array в список арены (по идентичности: один массив,
    на который ссылаются дважды, кладётся один раз)."""

    def __init__(self, f):
        super().__init__(f, protocol=_pickle.HIGHEST_PROTOCOL)
        self.arrays = []
        self._ids = {}

    def persistent_id(self, obj):
        if type(obj) is memoryview:
            live = SharedArena._LIVE.get(id(obj))
            if live is not None and live[0]._views.get(live[1]) is obj:
                return ("ext", live[0].descriptor(), live[1])     # уже в общей памяти: ссылка
            return None
        if type(obj) is _array.array and obj.typecode in NUMERIC_TYPECODES:
            key = self._ids.get(id(obj))
            if key is None:
                key = "a%d" % len(self.arrays)
                self._ids[id(obj)] = key
                self.arrays.append((key, obj))
            return key
        return None


class _Resolver(_pickle.Unpickler):
    def __init__(self, f, view, extra):
        super().__init__(f)
        self._view = view
        self._extra = extra                  # присоединённые внешние арены (закрывает владелец)
        self._ext = {}

    def persistent_load(self, key):
        if type(key) is tuple:               # ("ext", дескриптор, плоскость): чужая живая арена
            _tag, desc, plane = key
            av = self._ext.get(desc[0])
            if av is None:
                av = ArenaView.attach(desc, readonly=True)
                self._ext[desc[0]] = av
                self._extra.append(av)
            return av.get(plane)
        if self._view is None:
            raise MalformedError("the job refers to an arena, but there is no arena")
        return self._view.get(key)


def pack_job(h, job):
    """Задание → (заголовок: bytes, арена сцены: SharedArena). Массивы копируются в арену ОДИН раз
    за рендер (memcpy); дальше их читают все воркеры из одной памяти. Массив, уже лежащий в живой
    арене (плоскость подготовки, §21.4), не копируется: в заголовке — ссылка на его арену."""
    buf = _io.BytesIO()
    pk = _Collector(buf)
    pk.dump(job)
    header = buf.getvalue()
    arena = SharedArena(h, [(k, a.typecode, len(a)) for k, a in pk.arrays])
    try:
        for k, a in pk.arrays:
            if len(a):
                arena.view(k)[:] = a
    except BaseException:
        arena.close()
        raise
    return header, arena


def unpack_job(header, view, extra=None):
    """Заголовок + присоединённая арена → задание (массивы — виды арены только для чтения).
    `extra` — список, куда кладутся присоединённые внешние арены (их закрывает владелец задания)."""
    return _Resolver(_io.BytesIO(header), view, extra if extra is not None else []).load()
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: job }


from .planes import Planes  # noqa: E402,F401 — прежнее место имени (плоскости — чистый модуль)
