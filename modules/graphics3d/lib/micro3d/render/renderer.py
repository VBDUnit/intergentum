# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.renderer — модуль пакета micro3d (см. ARCHITECTURE.md)."""
import math
_INF = float("inf")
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

from ..core.errors import (MalformedError, UnsupportedError, AbstractMethodError)
from ..core.limits import _builder_h
from .elements import (Element, ElementBuffer, raster_support)
from .modes import (mode as resolve_mode)
from .ids import (RenderResult, build_manifest)
from .projection import (_render_projection_impl)
from .raster import (_GBUFFER_CHANNELS, _make_mask)
from .raycast import (_render_raycast_impl)
from .pathtrace import (_render_pathtrace_impl, check_path_params)
from .camera import (resolve_camera)
from .progress import (ProgressWatch, check_every, surfacing)
from .cube import (needs_overlays, render_cube, render_dof_stack)


class Renderer:
    """
    Базовый рендерер (PLAN §10⅐, АРХ §15). Общий интерфейс + элементы рендера. Наследники
    реализуют `_render_frame` (кадр) и `element_support` (что умеют выдать). `render()` открывает
    процесс (лог-резерв §4.0½ по числу пикселей) и отдаёт:
      * `elements=[имена]` → {имя: ElementBuffer} (АРХ §10; неподдержанное — исключение ДО работы);
        `post=[постпроцессоры]` — цепочка (АРХ §11), её выходы — в том же словаре;
        `overlays=[генераторы]` (АРХ §12); `mode=` — режим или имя пресета (АРХ §13);
      * `channels=[...]` — прежний G-buffer (color → Framebuffer, depth, normal, mask) — сахар.
    """
    name = "base"
    default_samples = 1
    #: затеняет ли рендерер поверхности (физика кадра — гейт Э5 для каждого затеняющего)
    shades = False
    #: отражают ли поверхности окружение (ТЗ_ОКРУЖЕНИЕ E0; класс — умолчание для наследников без __init__)
    reflect_environment = True

    def __init__(self, reflect_environment=True):
        """`reflect_environment` — блестящие поверхности отражают окружение сцены с учётом матовости
        (АРХ_ОКРУЖЕНИЕ §0 п.5); False — зеркальной части окружения нет, кадр как до неё."""
        if not isinstance(reflect_environment, bool):
            raise MalformedError("%s: reflect_environment — True or False" % type(self).__name__)
        self.reflect_environment = reflect_environment

    def element_support(self, name):
        """(статус, причина): "exact" | "approx" | "unsupported" (АРХ §10.5)."""
        return "unsupported", "renderer %r does not produce render elements" % self.name

    def batch(self):
        """Scope of one multi-frame operation; no retained state in ordinary renderers.

        A backend may remember an unavailable device within this scope, never across operations.
        A renderer instance, like its scene, is not shared between simultaneous operations.
        """
        return _contextlib.nullcontext(self)

    def render(self, scene, camera_node=None, width=400, height=300, channels=None, elements=None,
               mode=None, **kw):
        """Кадр сцены камерой `camera_node` (None — активная) размером `width`×`height`.

        Что выдать:
          * `elements=["color", "depth", "normal", "face", "face.surface_color", …]` → `RenderResult`
            ({имя: ElementBuffer}); у буфера `value(x, y)`, `data`, `to_rgba8()`; `write_png(путь, буфер)`;
          * `mode=` — режим (`face_markup(level="surface"|"polygon"|"node")`, `material_markup()`,
            `RenderMode`) или имя пресета: элементы, постпроцесс, фон и главный выход — данными режима;
            у разметки — `result.manifest` {id кадра: имя, короткое имя, цвет, его название, теги};
          * `channels=["color", …]` — прежний G-buffer (`color` — Framebuffer), `render_projection` — сахар;
          * `post=[…]` — цепочка постпроцесса, `overlays=[…]` — оверлеи, `keep=` — версии буферов.
        Ход (ТЗ_ПРОГРЕСС): `on_progress(доля, ход)` — наблюдатель в процессе вызывающего, `ход` —
        `RenderProgress` (`done`/`total` тайлов, `frame()` — промежуточный кадр по запросу: готовые
        тайлы на месте, прочие — фон); `progress_every=` — раз в N тайлов (целое) или в долю кадра
        (0 < f ≤ 1). По умолчанию выключено (None — ни объектов, ни копий). Исключение наблюдателя
        прерывает рендер и выходит наружу им же (пул закрывается чисто). Кадр бит-в-бит не зависит
        от наблюдателя и числа процессов.
        Качество: `samples=` (сэмплов по СТОРОНЕ пикселя: 2 → 4 на пиксель), `workers=` (процессы;
        параллель — инвариант). Свет и тени прохода: `shadows=` (None — как у ламп, False — без теней,
        "hard" — жёсткие, число — выборок мягких), `lighting=` ("scene" | "default" — стандартный свет,
        у разметки), `glass=` ("presence" | "boundary" | "delta"; у разметки — граница); выборок
        площадной лампы — `AreaLight(shadow_samples=…)`, по умолчанию 6.

        Перед кадром — механическая проверка сцены (`Scene.check`, ТЗ_MVP М2), раз на ревизию сцены:
        находки важности warning — предупреждениями `CheckWarning` (хост доводит их до агента вместе с
        кадром); выключить — `scene.check.on_render = False`. Отчёт ДЕЙСТВИЯ (дельта граней, находки)
        — не здесь, а `with scene.track() as rep:` вокруг правки.
        Неподдержанный элемент — исключение ДО работы (`element_support`)."""
        if elements is not None and channels is not None:
            raise MalformedError("render: either elements= or the old channels=")
        # канон §1, §14: пол-в-единицу до всего, разрядность размеров — до любой арифметики над ними
        # (int(inf), w / float(ht) у гигантского int — не наши исключения; кадр 2⁴⁰⁰⁰ — бомба учёта)
        g = _builder_h(None)
        g.stress()
        for v in (width, height):
            if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or v in (_INF, -_INF):
                raise MalformedError("render: width, height — finite numbers")
            if isinstance(v, int):
                g.bits_cost(v, 24)
        w = max(1, int(width)); ht = max(1, int(height))
        g.bits_cost(w, 24)
        g.bits_cost(ht, 24)
        # механическая проверка сцены перед кадром (ТЗ_MVP М2): раз на ревизию, вне процесса кадра;
        # находки — предупреждениями (агент видит их вместе с кадром); `scene.check.on_render=False`
        scene._render_check(camera_node if camera_node is not None else scene.active_camera(),
                            kw.get("aspect") or w / float(ht))
        if kw.pop("scene_postprocess", kw.get("scene_exposure", False)) and scene.postprocess:
            kw["post"] = [*scene.postprocess, *(kw.get("post") or ())]
        if kw.pop("scene_exposure", False):
            from .post import Display, expand_chain
            from .display import resolve_exposure
            from .post_grade import AutoExposure, SceneExposureDisplay
            camera = camera_node if camera_node is not None else scene.active_camera()
            base = resolve_exposure(ev100=camera.payload.ev100() if camera is not None else None)
            kw["exposure"] = base * 2.0 ** scene.exposure_compensation
            chain = list(kw.get("post") or ())
            if scene.auto_exposure and not any(isinstance(step, AutoExposure) for step in chain):
                display = (kw["exposure"], kw.get("tonemap", "neutral"), kw.get("luma", False))
                chain = expand_chain(chain)
                meter = SceneExposureDisplay(base, display)
                for i in range(len(chain) - 1, -1, -1):
                    step = chain[i]
                    if isinstance(step, Display) and step.source == "beauty.surface" and step.output == "color":
                        chain[i] = meter
                        break
                else:
                    chain.insert(0, meter)
                kw["post"] = chain
        wanted = list(elements or ()) + list(kw.get("elements") or ())
        if mode is not None:                       # режим — данные: слить с аргументами вызова
            md = resolve_mode(mode)
            kw = md.apply(kw, frame=channels is not None)
            if channels is None:
                elements = list(elements or ()) + ["color"] + [n for n in md.elements]
            else:
                kw["elements"] = tuple(md.elements) + tuple(kw.get("elements") or ())
        wanted += list(elements or ()) + list(kw.get("elements") or ())
        if any(n.startswith("face.surface") for n in wanted):
            scene._ensure_surfaces()               # основатели поверхностей — в меши рендера (ТЗ_MVP М3)
        keep = list(kw.pop("keep", ()) or ())             # версии буферов графа (АРХ_ПОСТПРОЦЕСС §1)
        on_progress = kw.pop("on_progress", None)          # наблюдатель хода (ТЗ_ПРОГРЕСС)
        every = kw.pop("progress_every", None)
        if on_progress is None and every is not None:
            check_every(every)
        if keep and elements is None:
            raise MalformedError("keep=: only together with elements=")
        if elements is not None:
            names = list(dict.fromkeys(elements))
            bad = ["%s — %s" % (n, why) for n in names
                   for st, why in (self.element_support(n),) if st == "unsupported"]
            if bad:
                raise UnsupportedError("renderer %r: elements not supported: %s"
                                       % (self.name, "; ".join(bad)))
            if on_progress is not None:
                kw["progress"] = ProgressWatch(on_progress, every, names)
            kw.setdefault("reflect_environment", self.reflect_environment)
            with scene._process(log_px=w * ht), surfacing():
                fb, render_engine = self._render_frame_and_engine(scene, camera_node, w, ht,
                                                                 elements=tuple(names), **kw)
                # запрошенные элементы + выходы цепочки постпроцессоров (их объявления без источника)
                out = [n for n in names] + [n for n, e in fb.elements.items()
                                            if e.source is None and n not in names]
                w, ht = fb.width, fb.height                  # ступень графа меняет сетку (АРХ_ПОСТПРОЦЕСС §1.1)
                res = RenderResult((n, ElementBuffer(fb.elements[n], w, ht, fb.planes)) for n in out)
                res.render_engine = render_engine
                vers = getattr(fb.chain, "kept", None) or {} if fb.chain is not None else {}
                tx = getattr(fb.chain, "texts", None) if fb.chain is not None else None
                if tx:
                    res.ascii = tx[-1]                       # последний текст графа
                res.post = list(getattr(fb.chain, "notes", None) or []) if fb.chain is not None else []
                for k in keep:
                    el = vers.get(k)
                    if el is None or k not in fb.planes:
                        raise MalformedError("keep=: version %r is not in the graph (there are: %s)"
                                             % (k, ", ".join(sorted(v for v in vers if v in fb.planes)) or "—"))
                    ve = Element(k, el.typecode, el.comps, el.filter, el.clear, el.referred, None)
                    res[k] = ElementBuffer(ve, w, ht, fb.planes)
                reports = [st.pp.report for ph in (fb.chain.phases if fb.chain else ())
                           for st in ph.steps if hasattr(st.pp, "report")]
                src = next((s_ for s_ in ("face.node_id", "face.surface_id") if s_ + "#id" in fb.planes),
                           "face.debug_id")           # уровень разметки — по её id (ТЗ_MVP М3)
                res.manifest = build_manifest(fb, fb.context, reports, h=scene.h, source=src)
                res.materials = build_manifest(fb, fb.context, reports, h=scene.h, source="material")
                return res
        req = ("color",) if channels is None else tuple(channels)
        for ch in req:
            if ch not in _GBUFFER_CHANNELS:
                raise UnsupportedError("G-buffer channel: %r (there are: %s)"
                                       % (ch, ", ".join(_GBUFFER_CHANNELS)))
        want_normal = "normal" in req
        if on_progress is not None:
            kw["progress"] = ProgressWatch(on_progress, every,      # кадр G-buffer: цвет и глубина
                                           ["color", "depth"] + (["normal"] if want_normal else []))
        kw.setdefault("reflect_environment", self.reflect_environment)
        with scene._process(log_px=w * ht), surfacing():
            fb = self._render_frame(scene, camera_node, w, ht, want_normal=want_normal, **kw)
            out = {}
            for ch in req:
                if ch == "color":
                    out["color"] = fb
                elif ch == "depth":
                    out["depth"] = fb.depth
                elif ch == "mask":
                    out["mask"] = _make_mask(fb)
                elif ch == "normal":
                    nrm = getattr(fb, "normal", None)
                    if nrm is None:
                        raise UnsupportedError("renderer %r does not give a normal channel" % self.name)
                    out["normal"] = nrm
            return out

    def _render_frame_and_engine(self, scene, camera_node, width, height, **kw):
        return self._render_frame(scene, camera_node, width, height, **kw), self.name

    def _render_frame(self, scene, camera_node, width, height, want_normal=False, **kw):
        raise AbstractMethodError()


class RasterRenderer(Renderer):
    """Растровые рендереры с общим конвейером (ядро попадания → элементы → сведение, АРХ §10):
    одна таблица возможностей на всех — её даёт растровый интегратор. Сам кадров не делает
    (`shades` объявляет конкретный рендерер; `_impl` — его проход).

    Маршрут кадра (АРХ_СВЕТ_КАМЕРЫ §4.1) — здесь, один на растровые рендереры: нелинейная камера
    идёт кубом (`render/cube.py`), если рендерер не умеет её нативно (`native_nonlinear`) или есть
    что рисовать оверлеями; глубина резкости — накоплением проходов, если рендерер не умеет линзу
    нативно (`native_dof`). Иначе — обычный проход."""
    native_nonlinear = False
    native_dof = False

    def element_support(self, name):
        return raster_support(name)

    def _render_frame(self, scene, camera_node, width, height, want_normal=False, **kw):
        cam_node = resolve_camera(scene, camera_node, kw.get("aspect") or width / float(height))
        cam = cam_node.payload
        impl = self._impl                  # staticmethod у растров, метод — у паттрейса (параметры пути)
        if not cam.linear and (not self.native_nonlinear or needs_overlays(scene, kw)):
            return render_cube(impl, scene, cam_node, width, height, want_normal, kw)
        if getattr(cam, "dof", False) and not self.native_dof:
            return render_dof_stack(impl, scene, cam_node, width, height, want_normal, kw)
        return impl(scene, cam_node, width, height, want_normal=want_normal, **kw)


class ProjectionRenderer(RasterRenderer):
    """Сканлайн-рендерер (z-буфер, flat/gouraud/phong). PLAN §10, §10⅗. Нелинейные камеры —
    кубом, глубина резкости — накоплением проходов (с предупреждением)."""
    name = "projection"
    shades = True
    _impl = staticmethod(_render_projection_impl)


class RaycastRenderer(RasterRenderer):
    """Рейкастер (первичные лучи через BVH). PLAN §10, §11. Нелинейные камеры и глубина резкости —
    нативно (луч из кадра камеры, точка линзы на сэмпл); с оверлеями нелинейная — кубом."""
    name = "raycast"
    shades = True
    native_nonlinear = True
    native_dof = True
    _impl = staticmethod(_render_raycast_impl)


class PathtraceRenderer(RasterRenderer):
    """Трассировщик путей (АРХ_РЕНДЕРЕРЫ §2–§4): конвейер рейкаста, вектор света — интегратор пути
    (NEE + MIS, рулетка, стекло со средами, светящиеся меши). Параметры пути — у рендерера,
    кадра — у `render()` (`samples` — сэмплов на ось пикселя, по умолчанию 4: 16 путей на пиксель).
    `seed` — целое от 0 до 2147483647, по умолчанию 0. Меняет последовательность выборок кадра
    и сочетается с номером прохода в `render_progressive`.
    Элементы непрямого света и пропускания — даёт."""
    name = "pathtrace"
    default_samples = 4
    shades = True
    native_nonlinear = True
    native_dof = True

    def __init__(self, max_depth=8, rr_depth=3, clamp=None, strategy="mis", reflect_environment=True):
        Renderer.__init__(self, reflect_environment)
        check_path_params(max_depth, rr_depth, clamp, strategy)
        self.max_depth = max_depth; self.rr_depth = rr_depth; self.clamp = clamp; self.strategy = strategy

    def element_support(self, name):
        return raster_support(name, path=True)

    def _impl(self, scene, cam_node, width, height, **kw):
        kw.setdefault("samples", self.default_samples)
        return _render_pathtrace_impl(scene, cam_node, width, height, max_depth=self.max_depth,
                                      rr_depth=self.rr_depth, clamp=self.clamp, strategy=self.strategy, **kw)


class RaytraceRenderer(PathtraceRenderer):
    """Рейтрейс Уиттеда (АРХ_РЕНДЕРЕРЫ §2.2): тот же трассировщик с политикой «только дельта-ветви»:
    зеркала и гладкое стекло — точно (отражения объектов, преломление по Снеллиусу), остальное —
    растровый прямой свет с тенями. Без шума (кроме выборок площадных ламп растра). `samples` по
    умолчанию 1. Непрямого диффуза не даёт."""
    name = "raytrace"
    default_samples = 1

    def __init__(self, max_depth=8, reflect_environment=True):
        Renderer.__init__(self, reflect_environment)
        check_path_params(max_depth, 1, None, "mis")
        self.max_depth = max_depth

    def element_support(self, name):
        if name == "diffuse.indirect":
            return "unsupported", "Whitted does not compute indirect diffuse — use path tracing (PathtraceRenderer)"
        return raster_support(name, path=True)

    def _impl(self, scene, cam_node, width, height, **kw):
        kw.setdefault("samples", self.default_samples)
        return _render_pathtrace_impl(scene, cam_node, width, height, max_depth=self.max_depth,
                                      policy="whitted", **kw)
