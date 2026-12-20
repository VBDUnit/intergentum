# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.scene — модуль пакета micro3d (см. ARCHITECTURE.md)."""
import math
import array as _array
import contextlib as _contextlib
import warnings as _warnings
import abc as _abc
import enum as _enum
from fractions import Fraction as _Fraction
import zlib as _zlib
import struct as _struct
import base64 as _b64
import lzma as _lzma

from ..core.errors import (MalformedError, MemoryExceededError, Micro3DError)
from ..core.limits import (DEFAULT, Homeostasis)
from ..image.font import FontLibrary
from ..materials.environment import (Environment)
from ..materials.material import (DEFAULT_MATERIAL)
from ..mesh.geometry import (Mesh, PolyMesh, _KernelGeometry)
from ..mesh.sets import (LineSet, PointSet)
from ..core.axes import (Axes)
from ..core.linalg import (Vec3, as_quat, as_vec3)
from .proximity import PairCache, world_sources
from .cameras import (Camera, PerspectiveCamera, view_rotation)
from .lights import (Light, PointLight)
from .entity import (Constraint, Empty, LookAtConstraint, _shadow_flags, Node, SceneObject, _NODE_BYTES, _scene_op, is_geometry)
from .factory import (_geom_bytes)
from .names import (NameRegistry)
from .track import (track as _track)
from .check import (CheckSettings, SceneCheck, emit as _emit_findings)
from .measure import contacts as _contacts, gap as _gap, is_solid as _is_solid, measure as _measure
from .sense import settle as _settle
from ..mesh.surfaces import (SurfaceSettings, ensure_surfaces as _ensure_surfaces)
from .modify import (boolean as _boolean, modify as _modify)


class Scene:
    """
    Сцена — главная дверь агента: узлы (геометрия, CAD, камеры, свет) создаются и правятся ЕЁ
    методами (`add_*`, `set_transform`, `set_material`, `modify`, `boolean`, …); обратная связь —
    `track()`, `to_text()`, `check_scene()`; `Scene(limits=Limits(multiplier=…), unit=метров)`.

    Корень сцены + ЕДИНЫЙ API ПРАВОК. Сцена — ОБЪЕКТ (состояние), у неё СВОЕГО
    существа НЕТ (канон §8): существо живёт у ПРОЦЕССА (правка/рендер/декод/энкод).
    Сцена хранит лишь `_live_bytes` — честный размер живой геометрии (§16), который
    каждый новый процесс подхватывает на старте своим кортизолом.

    Процессы:
      - `with scene.edit() as e:` / `begin_editing()`+`end_editing()` — сессия правок,
        одно существо на всю пачку (флуд правок топится упорством, §8.1);
      - разовый публичный вызов вне сессии (`scene.add_box()`) — микро-процесс со
        своим разовым существом (§8.1: берёт пол-в-единицу и умирает);
      - рендер/декод/энкод — свои процессы (заводят существо внутри).
    """

    __slots__ = ("__weakref__", "_axes", "_active_h", "_live_bytes", "_limits", "root", "_next_id", "_next_salt",
                 "node_count", "_active_camera", "unit", "_environment", "_fonts", "_names", "_check",
                 "_check_sig", "_pairs", "_prepared", "_last_check", "_surfaces", "auto_exposure", "exposure_compensation", "_postprocess")

    def __init__(self, limits=None, unit=1.0, up="Y", *, _h=None):
        """unit — метров в одной единице сцены (1.0 — метры, как glTF; 0.001 — мм). Читает его
        физика света: закон 1/d² считается в метрах, поэтому освещённость от лампы не зависит
        от того, в чём моделили (ШАГ1_ФИЗИКА_МАТЕРИАЛА.md §3).

        up — вертикаль сцены (АРХ_ОСИ): «Y» (по умолчанию) или «Z» (как 3ds Max: пол XY, верх +Z, вид `top`
        смотрит по −Z, `front` — вдоль +Y). Имена-НАПРАВЛЕНИЯ (`top`/`bottom`, «вверх», вид сверху, лампы над
        сценой, генераторы «стоят») идут за вертикалью; имена-КООРДИНАТЫ (`XY`, ось `x`) — буквально."""
        self._axes = Axes.of(up)
        try:
            u = float(unit)
        except (TypeError, ValueError, OverflowError):
            raise MalformedError("unit: a positive finite number (meters per scene unit)")
        if not (u > 0.0) or u == float("inf"):
            raise MalformedError("unit: a positive finite number (meters per scene unit)")
        self.auto_exposure = True
        self.exposure_compensation = 0.0
        self._postprocess = ()
        self.unit = u
        self._limits = limits if limits is not None else DEFAULT
        self._active_h = None                  # существо ТЕКУЩЕГО процесса (или None)
        self._live_bytes = 0                   # §16: живая память сцены — состояние объекта
        self._next_id = 0
        self._next_salt = 1                    # соль палитры узлов (ТЗ_ДИАГНОСТИКА Д4): с 1, не переиспользуется
        self.node_count = 0
        self._active_camera = None             # id узла активной камеры (TD-4.5) или None
        self._environment = None               # окружение сцены (АРХ §22.6) или None
        self._fonts = FontLibrary()            # шрифты сцены (АРХ §24): лениво пустая, одна на сцену
        self._names = NameRegistry()           # короткие имена граней и журнал дельты (АРХ §23)
        self._check = CheckSettings()          # механическая проверка (ТЗ_MVP М2): по умолчанию ВКЛ
        self._prepared = None
        self._last_check = None
        self._pairs = PairCache()
        self._check_sig = None                 # подпись сцены последней проверки рендера
        self._surfaces = SurfaceSettings()     # поверхности (ТЗ_MVP М3): угол — вкл, 30°
        # построение корня — тоже процесс (разовый)
        with self._process(shared=_h):
            self.root = self._mk_node("<root>", Empty("<root>"))
            self.root.parent = None

    @property
    def postprocess(self):
        """Native effects authored for the scene's shaded renders, in execution order."""
        return self._postprocess

    def set_postprocess(self, effects):
        """Replace the saved effects. Frame size and render sampling are request settings."""
        from ..render.scene_post import MAX_SCENE_POST_EFFECTS, SCENE_POST_NAMES

        with self._process() as h:
            if not isinstance(effects, (list, tuple)) or len(effects) > MAX_SCENE_POST_EFFECTS:
                raise MalformedError(f"scene postprocess: expected up to {MAX_SCENE_POST_EFFECTS} native effects")
            h.stress()
            h.stress_amount(len(effects))
            h.charge(len(effects) * 8)
            for effect in effects:
                if type(effect) not in SCENE_POST_NAMES:
                    raise MalformedError("scene postprocess: %s is not a saved effect" % type(effect).__name__)
            self._postprocess = tuple(effects)

    @property
    def fonts(self):
        """Библиотека встроенных шрифтов сцены (`image/font.py`): 3D-текст и подписи рендера берут
        глифы отсюда — распаковка и разбор один раз на сцену."""
        return self._fonts

    @property
    def names(self):
        """Реестр коротких имён граней (АРХ §23.2): сверяется со сценой при обращении — только узлы
        со сменившейся начинкой или материалом."""
        with self._process() as h:
            return self._names.sync(self, h)

    def mark(self):
        """Отметка журнала изменений (АРХ §23.5): обёртка зовёт ДО своей операции. Отношения и контракты
        прежних действий проверяются ДО отметки — в отчёт нового действия они не попадают."""
        with self._process() as h:
            _settle(self, h)
            return self._names.mark()

    def track(self):
        """Отчёт действия (ТЗ_MVP М1): `with scene.track() as rep: …` → `rep.text()` — дельта имён,
        предупреждения, находки механической проверки (М2, если `check.enabled`), ошибка."""
        return _track(self, check=lambda s: s.check_scene())

    def modify(self, node, op, faces=None, edges=None, vertices=None):
        """Poly-операция над узлом по КОРОТКИМ ИМЕНАМ граней из разметки и отчёта (ТЗ_MVP М4):
        `faces=["K"]`, `edges=[("K", "M")]` (общее ребро), `vertices=[("K", "M", "N")]` (общая
        вершина). Генератор/Mesh — схлопывается в PolyMesh (событие `collapsed`); CAD — отказ."""
        return _modify(self, node, op, faces=faces, edges=edges, vertices=vertices)

    def boolean(self, a, b, op="union", *, as_mesh=False):
        """Булеан узлов в мире (ТЗ_MVP М4): результат в `a`, `b` убран; as_mesh=True явно снимает историю CAD."""
        return _boolean(self, a, b, op, as_mesh=as_mesh)

    @property
    def surfaces(self):
        """Настройки поверхностей (`mesh.surfaces.SurfaceSettings`): деление граней без групп
        сглаживания по углу — `enabled`, `angle`; у узла — `set(узел, enabled=, angle=)`."""
        return self._surfaces

    def _ensure_surfaces(self):
        """Основатели поверхностей — в таблицы граней мешей рендера узлов (перед кадром разметки
        уровня `surface`); пересчёт — только при смене порога узла."""
        with self._process() as h:
            for nd in self.iter_nodes():
                if nd.payload is not None and is_geometry(nd.payload):
                    _ensure_surfaces(nd.payload.render_mesh(h), self._surfaces.angle_for(nd), h)

    @property
    def check(self):
        """Настройки механической проверки (`scene.check.CheckSettings`): `enabled`, `on_render`,
        `tol_rel`, `rule(код).enabled` и пороги, `ignore(узел, код)`. Хранятся в `.m3d`."""
        return self._check

    @_contextlib.contextmanager
    def _diagnostic_pass(self):
        """Share transient world geometry only across adjacent read-only operations."""
        with self._process() as h:
            previous = self._prepared
            if previous is None:
                self._prepared = {}
            try:
                yield h
            finally:
                self._prepared = previous

    def check_scene(self, camera=None, aspect=None):
        """Механическая проверка сцены сейчас (ТЗ_MVP М2) → [Finding]; находки важности `warning` —
        предупреждения (`CheckWarning`). Выключена (`check.enabled = False`) — пусто."""
        with self._process() as h:
            return _emit_findings(SceneCheck(self, camera, aspect).run(h))

    def is_solid(self, node):
        """Проверить построения и замкнутость ориентированного тела без интегрирования."""
        with self._process() as h:
            return _is_solid(self, node, h)

    def measure(self, node):
        """Меры тела узла в мире (АРХ_МЕРЫ_И_СМЫСЛ §5) → `Measures`: замкнуто ли (и сколько открытых рёбер),
        объём (у замкнутого), площадь, габарит, треугольники, грани, вырожденные грани, вывернутость.
        `str(m)` — строка отчёта (по-английски)."""
        with self._process() as h:
            return _measure(self, node, h)

    def gap(self, a, b, volume="sample"):
        """Отношение двух тел → `Contact`: наименьшее расстояние, ближайшие точки и их места (грань /
        ребро / вершина — короткие имена и цвета), вид — separate / touching (point / edge / face) /
        intersecting (глубина, объём: `volume="sample"` выборкой, `"exact"` — точным булеаном) / inside.
        Полоса касания — `check.rule("TOUCHING")`: rel, min_abs, max_abs (м)."""
        with self._process() as h:
            return _gap(self, a, b, h, volume=volume)

    def contacts(self, volume="sample", *, nodes=None):
        """Все касания, пересечения и вложения тел сцены → [`Contact`] (какие детали стыкуются)."""
        with self._process() as h:
            return _contacts(self, h, volume=volume, nodes=nodes)

    def _render_check(self, camera_node, aspect):
        """Проверка перед кадром (`Renderer.render`): правила геометрии — раз на ревизию сцены
        (учитываются буферы сетки, мировые матрицы, иерархия и настройки), правила вида — раз на камеру/аспект
        (`_Rule.view`, по габаритам — дёшево). Смена одной камеры не гонит мировые треугольники."""
        st = self._check
        if not (st.enabled and st.on_render):
            self._check_sig = None
            return None
        with self._diagnostic_pass() as h:
            sources = world_sources(self, h)
            h.charge(8192 + len(st._ignored) * 256)
            geo = (self._pairs.revision, self.unit, st.as_dict(),
                   tuple((n.id, n.name, n.color_salt, n.parent.id, n.parent.name, n.parent.color_salt)
                         for n, *_ in sources))
            return self._check_frame(geo, camera_node, aspect)

    def _check_frame(self, geo, camera_node, aspect):
        optical = getattr(camera_node, "payload", None)
        if not isinstance(optical, Camera):
            view = None
        else:
            projection = optical.projection_matrix(aspect) if optical.linear else None
            view = (camera_node.id, camera_node.world_matrix().m, type(optical), projection,
                    optical.near, optical.far)
        last = self._check_sig or (None, None)
        if geo == last[0] and view == last[1]:
            return None
        scope = "all" if geo != last[0] else "view"
        with self._process() as h:
            findings = SceneCheck(self, camera_node, aspect).run(h, scope)
        self._check_sig = (geo, view)
        return _emit_findings(findings)

    def changes(self, since=0):
        """События после отметки: node_created/node_deleted, created/deleted/modified, split
        (родитель → дети), material_assigned — словари с узлом, локальным id и коротким именем."""
        with self._process() as h:
            _settle(self, h)                           # осмысленность: отношения и контракты операций
            return self._names.events(since)

    @property
    def axes(self):
        """Оси сцены (`core.axes.Axes`): поворот канон («Y вверх») → сцена; `axes.up` — вертикаль."""
        return self._axes

    @property
    def up(self):
        """Имя вертикали сцены: «Y» или «Z»."""
        return self._axes.name

    def set_up(self, up):
        """Сменить вертикаль сцены (АРХ_ОСИ §2, §6 п.5): генераторы переобуваются («стоят» по новой вертикали),
        позы узлов и CAD — координаты, они остаются как есть."""
        with self._process():
            ax = Axes.of(up)
            if ax == self._axes:
                return
            self._axes = ax
            for nd in self.iter_nodes():
                hook = getattr(nd.payload, "on_axes", None)
                if hook is not None:
                    hook(ax, True)                     # смена осей самой сценой (не чужая рамка)

    @property
    def environment(self):
        """Окружение сцены (АРХ §22.6): `Environment` или None (рендер берёт `ambient=` или 0.08)."""
        return self._environment

    @environment.setter
    def environment(self, value):
        """Окружение: `Environment`, число/RGB (константная яркость), текстура (по направлению) или
        None."""
        self._environment = Environment.of(value)

    # ——— процессы и существо ———————————————————————————————————————————————————

    @property
    def h(self):
        """Существо активного процесса. Вне процесса — ошибка (объект существа не имеет)."""
        if self._active_h is None:
            raise Micro3DError(
                "no active process: wrap edits in with scene.edit() or call through the public API (it opens a "
                "micro-process)")
        return self._active_h

    def _new_creature(self, log_px=None):
        """Свежее существо процесса. Подхватывает живую память сцены (§16). log_px →
        лог-резерв буфер-холста (§4.0½), для рендер-процессов."""
        L = self._limits
        h = Homeostasis.for_buffer(L, log_px) if log_px is not None else Homeostasis(L)
        h._cortisol_live = self._live_bytes    # боимся от текущей занятости объекта
        return h

    @_contextlib.contextmanager
    def _process(self, log_px=None, *, shared=None):
        """Контекст процесса: заводит существо (если ещё не открыт), хоронит на выходе.
        Реентрантно: вложенный вызов переиспользует существо внешнего процесса.
        `shared` — существо группы кадров этой сцены, временно присоединяемое на расчёт кадра."""
        own = self._active_h is None
        if own:
            self._active_h = shared if shared is not None else self._new_creature(log_px)
        try:
            yield self._active_h
        finally:
            if own:
                self._active_h = None

    def begin_editing(self):
        """Открыть сессию правок (§8.1): рождается ОДНО существо на всю пачку правок.
        Верни его вызывающему; закрой end_editing(). Или используй `with scene.edit()`."""
        if self._active_h is not None:
            raise Micro3DError("a process is already open")
        self._active_h = self._new_creature()
        return self._active_h

    def end_editing(self):
        """Закрыть сессию правок: существо умирает (§8.1)."""
        self._active_h = None

    @_contextlib.contextmanager
    def edit(self):
        """Сессия правок как контекст-менеджер (§8.1): `with scene.edit() as e: ...`.
        Одно существо на всю пачку; умирает на выходе даже при исключении."""
        # Context-managed child commands join the enclosing edit. The
        # explicit begin/end API still requires an exclusive pair.
        with self._process():
            yield self

    # ——— внутреннее ———————————————————————————————————————————————————————————

    def _mk_node(self, name, payload, translation=None, rotation=None, scale=None):
        # поза — кортежем или объектом, приведение и проверка ЗДЕСЬ (АРХ_СЦЕНА_API §3)
        translation = None if translation is None else as_vec3(translation, "translation")
        rotation = None if rotation is None else as_quat(rotation, "rotation")
        scale = None if scale is None else as_vec3(scale, "scale")
        self.h.stress()
        self.h.stress_amount(1)   # создание узла — операция, под серотонином
        self.h.charge(_NODE_BYTES)             # память самого узла — под кортизолом
        self._live_bytes += _NODE_BYTES        # §16: живая память объекта выросла
        nid = self._next_id
        self._next_id += 1
        self.node_count += 1
        nd = Node(self, nid, name, payload, translation, rotation, scale)
        nd.color_salt = self._next_salt        # постоянная: имя, порядок, родитель на неё не влияют
        self._next_salt += 1
        return nd

    def _adopt(self, typecode, seq, components, vertex_count, what):
        """Скопировать последовательность в array под существом (заряд ДО аллокации)."""
        n = len(seq)
        if n != components * vertex_count:
            raise MalformedError("%s: length %d != %d*%d" %
                                 (what, n, components, vertex_count))
        self.h.bits_cost(n, 30)
        isz = Homeostasis._ITEMSIZE[typecode]
        self.h.charge(n * isz)                 # пик памяти — ДО создания буфера
        self._live_bytes += n * isz            # §16: живая память объекта выросла
        self.h.stress()
        self.h.stress_amount(n / 1024.0)   # работа на копирование (батч)
        try:
            return _array.array(typecode, seq)
        except (ValueError, TypeError, OverflowError):
            raise MalformedError("%s: invalid values" % what)
        except MemoryError:
            raise MemoryExceededError("%s: allocation failed" % what)

    @_contextlib.contextmanager
    def appending(self, parent):
        """Guard an append-only import. Only new branches may be edited in this block."""
        if getattr(parent, "_scene", None) is not self:
            raise MalformedError("append: parent belongs to another scene")
        start = len(parent.children)
        saved = (self._next_id, self._next_salt, self.node_count, self._live_bytes - self._pairs.size,
                 self._active_camera, self._last_check)
        done = False
        try:
            with self._process() as h, h.transaction():
                yield
            done = True
        finally:
            if not done:
                # The process may already be out of budget. Roll back without evaluating geometry.
                del parent.children[start:]
                self._next_id, self._next_salt, self.node_count, base, self._active_camera, self._last_check = saved
                self._live_bytes = base + self._pairs.size

    def _attach(self, node, parent):
        parent = parent if parent is not None else self.root
        residency = getattr(node.payload, "_residency", None)
        if residency is not None:
            residency.link(self, self.h, 1)
        node.parent = parent
        parent.children.append(node)
        return node

    # ——— создание объектов ————————————————————————————————————————————————————

    @_scene_op
    def add(self, obj, parent=None, name=None, material=None, translation=None, rotation=None,
            scale=None, view=None, target=None, cast_shadows=True, receive_shadows=True):
        """Положить ЛЮБОЙ объект сцены в новый узел (АРХ_СЦЕНА_API §1): генератор, меш, облако,
        сплайн, форму, стек, CAD-тело, камеру, лампу, пустышку — и будущие классы. `name` — по
        умолчанию `obj.type_name`; `material` — только объекту с поверхностью; поворот — одно из
        `rotation` / `view` (пресет вида) / `target` (узел или точка: наведение сущностью
        `LookAtConstraint`). Подготовку объект делает сам (`on_added`): камера — активная, если
        первой нет; сырой меш — номера граней; стек и CAD — вычисление. → узел."""
        if not isinstance(obj, SceneObject):
            raise MalformedError("add: needs a scene object (SceneObject), given %s" % type(obj).__name__)
        if material is not None and not obj.accepts_material:
            raise MalformedError("add: %s does not take a material (no surface)" % type(obj).__name__)
        if sum(x is not None for x in (rotation, view, target)) > 1:
            raise MalformedError("add: rotation — one of rotation, view, target")
        if view is not None:
            rotation = view_rotation(view, self._axes)
        tnode = self._target_node(target)
        with self.appending(parent or self.root):
            n = self._mk_node(name if name is not None else obj.type_name, obj, translation, rotation, scale)
            _shadow_flags(n, cast_shadows, receive_shadows)
            if material is not None:
                n.material = material
            self._attach(n, parent)
            self._aim(n, tnode, target)
            obj.on_added(self, n)
            return n

    @_scene_op
    def add_mesh_buffers(self, positions, vertex_count, indices, triangle_count,
                         channels=None, smoothing=None, parent=None, name="mesh",
                         material=None, translation=None, rotation=None, scale=None,
                         material_id=None, cast_shadows=True, receive_shadows=True):
        """
        Принять УЖЕ выделенные (под кортизолом) буферы — для декодеров и построителей,
        без копии. `smoothing` — маски групп сглаживания (третий элемент, который
        возвращают extrude/revolve/sweep). Без масок и заданных нормалей грани плоские.
        `material_id` — номер под-материала на треугольник (для MultiMaterial, P0).
        """
        mesh = Mesh(positions, vertex_count, indices, triangle_count,
                    channels if channels is not None else {}, smoothing=smoothing,
                    material_id=material_id)
        mesh.validate(self.h)
        return self.add(mesh, parent, name, material if material is not None else DEFAULT_MATERIAL,
                        translation, rotation, scale, cast_shadows=cast_shadows, receive_shadows=receive_shadows)

    @_scene_op
    def add_empty(self, name="empty", parent=None, translation=None,
                  rotation=None, scale=None):
        """Пустой узел — контейнер группы (детали — `parent=` этого узла) или опорная точка."""
        return self.add(Empty(name), parent, name, None, translation, rotation, scale)

    @_scene_op
    def add_mesh(self, positions, indices, parent=None, name="mesh",
                 normals=None, uvs=None, material=None,
                 translation=None, rotation=None, scale=None, cast_shadows=True, receive_shadows=True):
        """
        Единая точка создания меша. positions — плоский seq float (3*vcount),
        indices — плоский seq int (3*tcount). Всё под серотонином/кортизолом,
        валидация диапазонов индексов и согласованности каналов.
        """
        h = self.h
        np = len(positions)
        if np % 3 != 0:
            raise MalformedError("positions: length is not a multiple of 3")
        vcount = np // 3
        ni = len(indices)
        if ni % 3 != 0:
            raise MalformedError("indices: length is not a multiple of 3")
        tcount = ni // 3
        h.bits_cost(vcount, 30); h.bits_cost(tcount, 30)

        pos = self._adopt("f", positions, 3, vcount, "positions")
        idx = self._adopt("I", indices, 3, tcount, "indices")
        channels = {}
        if normals is not None:
            channels["normal"] = (3, self._adopt("f", normals, 3, vcount, "normals"))
        if uvs is not None:
            channels["uv"] = (2, self._adopt("f", uvs, 2, vcount, "uvs"))

        mesh = Mesh(pos, vcount, idx, tcount, channels)
        mesh.validate(h)
        return self.add(mesh, parent, name, material if material is not None else DEFAULT_MATERIAL,
                        translation, rotation, scale, cast_shadows=cast_shadows, receive_shadows=receive_shadows)

    @_scene_op
    def add_body(self, body, parent=None, name="body", material=None,
                 translation=None, rotation=None, scale=None, cast_shadows=True, receive_shadows=True):
        """Положить в сцену геометрический объект (CAD-тело, Mesh, PolyMesh, стек…) целиком — не
        разбирая на буферы; материал по умолчанию — `DEFAULT_MATERIAL`. Стек тела вычисляется здесь
        же (`on_added`), диагностика — `body.stack_report()`. Общий путь — `add`."""
        if not isinstance(body, SceneObject) or not is_geometry(body):
            raise MalformedError("add_body: needs a geometric object (CADBody, Mesh, …)")
        return self.add(body, parent, name, material if material is not None else DEFAULT_MATERIAL,
                        translation, rotation, scale, cast_shadows=cast_shadows, receive_shadows=receive_shadows)

    @_scene_op
    def add_lines(self, positions, segments, parent=None, name="lines",
                  translation=None, rotation=None, scale=None):
        """Набор отрезков (`LineSet`): `positions` — плоский список xyz, `segments` — пары индексов."""
        h = self.h
        if len(positions) % 3 != 0:
            raise MalformedError("positions: length is not a multiple of 3")
        vcount = len(positions) // 3
        if len(segments) % 2 != 0:
            raise MalformedError("segments: length is not a multiple of 2")
        scount = len(segments) // 2
        h.bits_cost(vcount, 30); h.bits_cost(scount, 30)
        pos = self._adopt("f", positions, 3, vcount, "positions")
        seg = self._adopt("I", segments, 2, scount, "segments")
        ls = LineSet(pos, vcount, seg, scount)
        ls.validate(h)
        return self.add(ls, parent, name, None, translation, rotation, scale)

    @_scene_op
    def add_points(self, positions, parent=None, name="points", colors=None,
                   translation=None, rotation=None, scale=None):
        """Облако точек (`PointSet`): `positions` — плоский список xyz, по желанию `colors` на точку."""
        h = self.h
        if len(positions) % 3 != 0:
            raise MalformedError("positions: length is not a multiple of 3")
        vcount = len(positions) // 3
        h.bits_cost(vcount, 30)
        pos = self._adopt("f", positions, 3, vcount, "positions")
        channels = {}
        if colors is not None:
            channels["color"] = (3, self._adopt("f", colors, 3, vcount, "colors"))
        ps = PointSet(pos, vcount, channels)
        ps.validate(h)
        return self.add(ps, parent, name, None, translation, rotation, scale)

    @_scene_op
    def add_camera(self, camera=None, parent=None, name="camera",
                   translation=None, rotation=None, scale=None, view=None, target=None):
        """Камера в сцену (по умолчанию — `PerspectiveCamera()`). `view` — пресет вида
        (`scene.cameras.view_rotation`: front/back/left/right/top/bottom, iso, iso_ppp…): ставит
        ПОВОРОТ узла; `target` — узел или точка: наведение СУЩНОСТЬЮ (`LookAtConstraint`; точка →
        `Empty` «<имя>.target»), Target Camera Макса. Поворот задаётся одним из rotation/view/target
        (АРХ_СВЕТ_КАМЕРЫ §4, §5). Первая камера сцены — активная. Общий путь — `add`."""
        cam = camera if camera is not None else PerspectiveCamera()
        if not isinstance(cam, Camera):
            raise MalformedError("add_camera: needs a camera (Camera and subclasses)")
        return self.add(cam, parent, name, None, translation, rotation, scale, view=view, target=target)

    def _target_node(self, target):
        """Цель наведения → узел этой сцены, точка (создать `Empty` позже — имя от узла) или None."""
        if target is None or isinstance(target, Node):
            if target is not None and target._scene is not self:
                raise MalformedError("target: a node of another scene")
            return target
        try:
            p = Vec3(*target) if not isinstance(target, Vec3) else target
            p = Vec3(float(p.x), float(p.y), float(p.z))
        except (TypeError, ValueError):
            raise MalformedError("target: a scene node or a point (x, y, z)") from None
        return p

    def _aim(self, node, tnode, target):
        """Навесить наведение (АРХ §5): точка — `Empty` «<имя узла>.target» в ней (двигать цель — им)."""
        if tnode is None:
            return
        if isinstance(tnode, Vec3):
            tnode = self.add_empty(name="%s.target" % node.name, translation=tnode)
        self.set_constraint(node, LookAtConstraint(tnode, up=self._axes.up))     # верх — вертикаль сцены (АРХ_ОСИ)

    @_scene_op
    def add_light(self, light=None, parent=None, name="light",
                  translation=None, rotation=None, scale=None, target=None):
        """Лампа в сцену (по умолчанию — `PointLight()`); светит вдоль −Z узла. `target` — узел или
        точка: наведение сущностью (Target Spot/Direct Макса, АРХ_СВЕТ_КАМЕРЫ §5). Общий путь — `add`."""
        lt = light if light is not None else PointLight()
        if not isinstance(lt, Light):
            raise MalformedError("add_light: needs a light (Light and subclasses)")
        if rotation is not None and target is not None:
            raise MalformedError("add_light: rotation OR target, not both")
        return self.add(lt, parent, name, None, translation, rotation, scale, target=target)

    # ——— правки структуры/трансформа ——————————————————————————————————————————

    @_scene_op
    def set_transform(self, node, translation=None, rotation=None, scale=None):
        """O(1): меняем TRS, бампим версию. Дети узнают лениво через версию."""
        self.h.stress()
        self.h.stress_amount(1)
        if translation is not None:
            node._t = as_vec3(translation, "translation")
        if rotation is not None:
            node._r = as_quat(rotation, "rotation")
        if scale is not None:
            node._s = as_vec3(scale, "scale")
        node._touch_local()
        return node

    @_scene_op
    def set_material(self, node, material):
        """Назначить материал узлу (None — материал по умолчанию). Материал — на весь узел; разные
        материалы по граням — `MultiMaterial` (по `material_id` граней). Геометрия не меняется."""
        self.h.stress()
        node.material = material if material is not None else DEFAULT_MATERIAL
        return node

    @_scene_op
    def set_constraint(self, node, constraint):
        """
        Навесить решатель ориентации на узел (TD-4.6). Констрейнт пересчитывается
        на каждый запрос мировой матрицы (он зависит от чужих узлов), поэтому кэш
        локали узла помечается недействительным.
        """
        self.h.stress()
        if constraint is not None and not isinstance(constraint, Constraint):
            raise MalformedError("set_constraint: not a Constraint")
        node._constraint = constraint
        node._touch_local()
        return node

    def clear_constraint(self, node):
        """Снять решатель (узел вернётся к собственному TRS-повороту)."""
        return self.set_constraint(node, None)

    def look_at(self, node, target, up=None):
        """Удобство: заставить узел смотреть на target-узел (Target Camera/Spot); верх кадра — `up`, по умолчанию
        вертикаль сцены (АРХ_ОСИ)."""
        return self.set_constraint(node, LookAtConstraint(target, up=up if up is not None else self._axes.up))

    @_scene_op
    def set_parent(self, node, new_parent):
        """Сменить родителя с ПРОВЕРКОЙ ЦИКЛА (§15): new_parent не должен быть
        самим node или его потомком. Подъём по цепочке — под экспонентой глубины."""
        h = self.h
        h.stress()
        h.stress_amount(1)
        if node is self.root:
            raise MalformedError("the root cannot be re-parented")
        tgt = new_parent if new_parent is not None else self.root
        # цикл? climb от tgt вверх; если встретим node — цикл.
        # Заряд ВНУТРИ климба (§20): пред-существующее кольцо горит серотонином и
        # дохнет, а не виснет. Явная проверка «встретил node» — для понятной ошибки
        # в штатном случае; самовооружение — на случай, что проверка кем-то пробита.
        cur = tgt
        while cur is not None:
            h.stress()
            if cur is node:
                raise MalformedError("cycle in the graph: new_parent is a descendant of node")
            cur = cur.parent
        # отвязать от старого
        if node.parent is not None:
            try:
                node.parent.children.remove(node)
            except ValueError:
                pass
        node.parent = tgt
        tgt.children.append(node)
        node._touch_local()            # мировая матрица протухла
        node._world = None
        return node

    @_scene_op
    def remove_node(self, node):
        """Удалить узел и его поддерево. Под серотонином (по числу узлов)."""
        with self._prepare_node_removal(node) as nodes:
            return self._remove_prepared_nodes(nodes)

    @_contextlib.contextmanager
    def _prepare_node_removal(self, node):
        """Account for the subtree before unlinking anything."""
        if node is self.root:
            raise MalformedError("the root cannot be removed")
        h = self.h
        reserved = h.charge(128)
        try:
            pending = [node]
            nodes = []
            while pending:
                h.stress()
                current = pending.pop()
                reserved += h.charge(16 + len(current.children) * 16)
                pending.extend(current.children)
                nodes.append(current)
            yield nodes
        finally:
            h.release(reserved)

    def _remove_prepared_nodes(self, nodes):
        node = nodes[0]
        if node.parent is not None:
            try:
                node.parent.children.remove(node)
            except ValueError:
                pass
        # The traversal was paid for before editing the scene.
        geom_freed = 0
        for nd in nodes:
            if isinstance(nd.payload, SceneObject):
                nd.payload.on_removed(self, nd)
                residency = getattr(nd.payload, "_residency", None)
                if residency is not None:
                    residency.link(self, self.h, -1)          # протокол размещения (АРХ_СЦЕНА_API §2)
            if isinstance(nd.payload, _KernelGeometry):
                geom_freed += _geom_bytes(nd.payload)   # буферы умерли → кортизол вниз
            nd.parent = None
            nd._scene = self
        removed = len(nodes)
        self.node_count -= removed
        freed_total = removed * _NODE_BYTES + geom_freed
        self.h.release(removed * _NODE_BYTES)
        self.h.release(geom_freed)                       # §16: кортизол в обе стороны
        self._live_bytes -= freed_total                  # §16: живая память объекта упала
        if self._live_bytes < 0:
            self._live_bytes = 0
        return removed

    @_scene_op
    def group(self, nodes, name="group", parent=None):
        """Сгруппировать узлы под новой пустышкой (простая версия: локали сохраняем)."""
        g = self.add_empty(name, parent)
        for n in nodes:
            self.set_parent(n, g)
        return g

    # ——— камеры и лампы сцены (умолчания — неявные, сцену не пачкают: АРХ_СВЕТ_КАМЕРЫ §2, §4) ———

    @_scene_op
    def cameras(self):
        """Узлы камер сцены (список)."""
        return [n for n in self.iter_nodes() if isinstance(n.payload, Camera)]

    def active_camera(self):
        """
        Узел активной камеры (TD-4.5). Если активная задана и жива — она; иначе
        первая камера сцены (и она запоминается активной); нет камер — None.
        Рендер без явного camera_node берёт именно активную.
        """
        cams = self.cameras()
        if not cams:
            self._active_camera = None
            return None
        if self._active_camera is not None:
            for n in cams:
                if n.id == self._active_camera:
                    return n
        # активная не задана или удалена — берём первую и запоминаем
        self._active_camera = cams[0].id
        return cams[0]

    @_scene_op
    def set_active_camera(self, node):
        """Сделать камеру активной (как выбрать вид в 3ds Max). node — узел камеры."""
        self.h.stress()
        if not isinstance(node.payload, Camera):
            raise MalformedError("set_active_camera: the node is not a camera")
        self._active_camera = node.id
        return node

    @_scene_op
    def lights(self):
        """Узлы ламп сцены (список; включённые и выключенные)."""
        return [n for n in self.iter_nodes() if isinstance(n.payload, Light)]

    # ——— обход и запросы ——————————————————————————————————————————————————————

    def iter_nodes(self, start=None):
        """Обход поддерева (по умолчанию всей сцены). Под экспонентой глубины.
        Генератор: берёт существо активного процесса, а вне процесса заводит своё
        локальное (живёт, пока жив генератор) — это тоже процесс обхода (§8)."""
        h = self._active_h if self._active_h is not None else self._new_creature()
        start = start if start is not None else self.root
        stack = [(start, 0)]
        while stack:
            nd, d = stack.pop()
            h.stress()
            yield nd
            if nd.children:
                for c in nd.children:
                    stack.append((c, d + 1))

    @_scene_op
    def world_aabb(self, node=None, include_children=True):
        """
        Мировой AABB узла (+ поддерева). Возвращает (min3, max3) или None.
        Трансформирует 8 углов локального AABB геометрии мировой матрицей.
        """
        node = node if node is not None else self.root
        h = self.h
        acc = [float("inf")] * 3 + [float("-inf")] * 3

        def accume(nd, depth):
            geom = nd.payload
            # утиная типизация: габариты умеет отдавать всё, у чего есть bounds_local
            # (меш, генератор, сплайн, фигура, CAD) — а не заранее известный список типов
            if hasattr(geom, "bounds_local"):
                lb = geom.bounds_local(h)
                if lb is not None:
                    W = nd.world_matrix()
                    xs = (lb[0], lb[3]); ys = (lb[1], lb[4]); zs = (lb[2], lb[5])
                    for cx in xs:
                        for cy in ys:
                            for cz in zs:
                                wx, wy, wz = W.transform_point(cx, cy, cz)
                                if wx < acc[0]: acc[0] = wx
                                if wy < acc[1]: acc[1] = wy
                                if wz < acc[2]: acc[2] = wz
                                if wx > acc[3]: acc[3] = wx
                                if wy > acc[4]: acc[4] = wy
                                if wz > acc[5]: acc[5] = wz

        if include_children:
            stack = [node]
            while stack:
                nd = stack.pop()
                h.stress()
                accume(nd, 0)
                stack.extend(nd.children)
        else:
            accume(node, 0)

        if acc[0] == float("inf"):
            return None
        return ((acc[0], acc[1], acc[2]), (acc[3], acc[4], acc[5]))

    def __repr__(self):
        return "Scene(nodes=%d, live=%d B)" % (self.node_count, self._live_bytes)
