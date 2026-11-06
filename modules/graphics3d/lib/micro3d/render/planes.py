# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.planes — плоскости кадра и подготовки (АРХ_РЕНДЕР_МАТЕРИАЛЫ §21.4 п.1): именованные
типизированные массивы с двумя бэкендами — 'array' (один процесс) и 'shm' (общая память пула; сама
арена — `render/shared.py`, файл внешней среды, грузится только при бэкенде 'shm')."""
import array as _array

from ..core.errors import MalformedError


# ─────────────────────────────────────────────────────────────────────────────
# ПЛОСКОСТИ: одно понятие для кадра и для выходов подготовки (АРХ §21.4 п.1)
# ─────────────────────────────────────────────────────────────────────────────

# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: planes {
# ⛔ «НЕ ЛЕЗЬ СЮДА СВОИМИ ПОТНЫМИ РУЧОНКАМИ — НЕ ЛОМАЙ РАСПАРАЛЛЕЛИВАНИЕ, ЗДЕСЬ ВСЁ
# ⛔ СДЕЛАНО ПО УМУ.» Почему так и почему нельзя иначе — ПАРАЛЛЕЛЬ_НЕ_ЛОМАТЬ.md §5 `planes`.
# ⛔ Любая правка ниже валит стенд (tools/check_parallel_guard.py), пока не принята явно:
# ⛔ --accept planes --why "почему параллель цела".
# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
class Planes:
    """
    Именованные типизированные плоскости `{имя: массив}` с двумя бэкендами: 'array' (один
    процесс — обычные `array.array`) и 'shm' (одна `SharedArena`: воркеры пишут прямо в неё).
    `specs` — [(имя, код, число, заливка-кортеж)]; кортизол — до аллокации (в арене или в
    `alloc_array`). Код, работающий с плоскостями, бэкенд не различает (array и memoryview.cast
    индексируются одинаково).

    Привязка: `bind(объект, имена)` кладёт плоскости в поля объекта; смена бэкенда (`to_local`) и
    закрытие (`close_shm`) перепривязывают поля сами — у владельца не остаётся висячего вида.
    """
    __slots__ = ("planes", "specs", "_h", "_backend", "_arena", "_binds")

    def __init__(self, h, specs, backend="array"):
        specs = tuple(specs)
        names = set()
        for sp in specs:
            if sp[0] in names:
                raise MalformedError("плоскость %r объявлена дважды" % (sp[0],))
            names.add(sp[0])
        self.specs = specs
        self._h = h
        self._arena = None
        self._binds = []
        self.planes = {}
        if backend == "shm":
            self._backend = "shm"
            from .shared import SharedArena            # общая память — внешняя среда, лениво (ТЗ_ЛИНТЕР п.4)
            self._arena = SharedArena(h, [(nm, tc, cnt) for nm, tc, cnt, _f in specs])
            for nm, tc, cnt, fill in specs:
                v = self._arena.view(nm)               # записываемый вид, без копии
                if cnt and any(x != 0 for x in fill):  # shm обнулён — заливать только ненулевое
                    v[:] = _array.array(tc, fill) * (cnt // len(fill))
                self.planes[nm] = v
        elif backend == "array":
            self._backend = "array"
            for nm, tc, cnt, fill in specs:            # пик памяти — ДО аллокации (кортизол)
                if len(fill) == 1:
                    self.planes[nm] = h.alloc_array(tc, cnt, fill[0])
                else:
                    a = h.alloc_array(tc, cnt, 0)
                    a[:] = _array.array(tc, fill) * (cnt // len(fill))
                    self.planes[nm] = a
        else:
            raise MalformedError("backend: array|shm")

    def __getitem__(self, name):
        return self.planes[name]

    @property
    def shared(self):
        return self._backend == "shm"

    # ——— привязка к полям владельца ————————————————————————————————————————
    def bind(self, obj, names=None):
        names = tuple(self.planes) if names is None else tuple(names)
        self._binds.append((obj, names))
        self._rebind()
        return obj

    def _rebind(self):
        p = self.planes
        for obj, names in self._binds:
            for nm in names:
                setattr(obj, nm, p.get(nm))

    # ——— общая память: воркер, копия в процесс, освобождение ——————————————————
    def descriptor(self):
        return self._arena.descriptor()

    def attach_spec(self):
        """Как воркеру собрать такой же объект поверх присоединённой арены: (класс, аргументы)."""
        return (type(self), ())

    @classmethod
    def over_view(cls, view, *args):
        """Плоскости поверх присоединённой арены (воркер пула)."""
        obj = object.__new__(cls)
        Planes._init_view(obj, view)
        return obj

    def _init_view(self, view):
        self._h = None
        self._backend = "shm-attached"
        self._arena = view
        self._binds = []
        self.specs = ()
        self.planes = {nm: view.get(nm) for nm in view.layout}

    def to_local(self):
        """shm → обычные массивы на месте (ОДНА копия memcpy на плоскость), общая память
        освобождается, привязанные поля перепривязываются."""
        if self._backend != "shm":
            return self
        for nm, v in list(self.planes.items()):
            a = _array.array(v.format)
            a.frombytes(v.cast("B"))
            self.planes[nm] = a
        self._arena.close()
        self._arena = None
        self._backend = "array"
        self._rebind()
        return self

    def close_shm(self):
        """Освободить общую память (блок удаляет только владелец — бэкенд 'shm'); у 'array' — ничего.
        Плоскости на общей памяти после этого недоступны; привязанные поля → None."""
        arena = self._arena
        self._arena = None
        if arena is None:
            return
        if self._backend != "array":
            self.planes = {}
            self._rebind()
        arena.close()

    def release(self):
        """Плоскости больше не нужны (выходы подготовки после рендера): любой бэкенд — поля
        владельцев → None, общая память — освобождена."""
        self.close_shm()
        self.planes = {}
        self._rebind()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close_shm()
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: planes }
