# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.pathtrace — трассировщик путей (АРХ_РЕНДЕРЕРЫ §2, §2.1, §3, §4; ТЗ Р4).

Тот же растровый конвейер, что у рейкаста (первичный луч — ядро рейкаста, тайлы, элементы,
сведение), но вектор света точки считает ИНТЕГРАТОР ПУТИ задания (`job.integrator` — тот же
контракт, что у растрового `_light_vector`). На вершине: выборка каждой лампы (NEE; не-дельта —
MIS степени 2 против BSDF), продолжение — выборкой лепестка (дельта, глянец, пропускание);
попадание продолжения в светящийся треугольник, площадную лампу или небо — вклад с MIS-весом BSDF;
промах — неявное окружение. Рулетка с отскока `rr_depth`; стек сред со всасыванием по Беру.
Слоты: прямой (diffuse/specular.direct) — первая вершина; непрямой — по классу ПЕРВОГО рассеяния
(diffuse/specular.indirect), всё, что прошло первое рассеяние пропусканием, — `transmission`.
Случайные числа — хеш зерна сэмпла, номера вершины и измерения: кадр бит-в-бит при любом разбиении.
"""
import math

from ..core.errors import MalformedError
from ..materials.envchain import env_distribution
from ..materials.environment import Environment
from ..materials.lobes import DELTA, DIFFUSE, GLOSSY, REFLECT, TRANSMIT
from .hit import Hit
from .cutout import check_render_seed, glass_mode, shadow_seed
from .trace import SHADOW_EPS, SHADOW_FAR, _raycast_bvh
from .emissive import EmissiveRecord
from .elements import SlotLayout
from .shading import (_check_pass, _light_vector, attach_ao, _mesh_pass, _post_pass, apply_shadow_mode,
                                    apply_lighting, charge_light_samples, check_lighting,
                                    check_shadows, light_sample_cost)
from .raycast import (_RaycastJob, _bake_raycast, _bvh_build)
from .emissive import attach_emission_lights
from .trace import ShadowTest
from .background import MissProgram, clear_of, reflection_chain, resolve as _resolve_env_bg
from .camera import resolve_camera
from .parallel import TileRunner
from .overlay import legacy_overlays
from .post import legacy_chain
from ..scene.lights import (LK_DIR, LK_SPOT, LightBake, SkyLight, SkyRecord, _basis, hash32)

_INF = float("inf")
_INV32 = 1.0 / 4294967296.0
_Z3 = (0.0, 0.0, 0.0)
#: соль зерна вершины пути — своё пространство относительно выборок растра
_PATH_SALT = 0x2545F491
#: измерения вершины: 0..2 — выборка лепестка, 3 — рулетка, 4 — зерно луча продолжения,
#: _DIM_LIGHT + 2·li (+1) — выборка лампы li
_DIM_LIGHT = 8
STRATEGIES = ("mis", "light", "bsdf")
#: политики трассировщика (АРХ_РЕНДЕРЕРЫ §2, §2.2): полный перенос / Уиттед
POLICIES = ("path", "whitted")
#: отрезки слотов в аккумуляторе вершины: прямой диффуз/глянец, окружение, непрямой диффуз/глянец,
#: пропускание
_D, _S, _E, _ID, _IS, _TR = 0, 3, 6, 9, 12, 15
_DIRECT_OF = (_D, _S, _TR)
_INDIRECT_OF = (_ID, _IS, _TR)


class PathHit(Hit):
    """Вершина пути за первой: сторона грани и направление взгляда — по ВХОДЯЩЕМУ лучу (а не по
    камере). Кадра камеры нет — следа сэмпла нет (проекции текстур — без фильтра)."""
    __slots__ = ("wox", "woy", "woz")

    def set_ray(self, tri, b1, b2, wox, woy, woz):
        self.set(tri, b1, b2)
        self.wox = wox; self.woy = woy; self.woz = woz
        self.front = self.gx * wox + self.gy * woy + self.gz * woz >= 0.0
        return self

    def view_dir(self):
        return (-self.wox, -self.woy, -self.woz)


#: окружение-текстура в паттрейсе — лампой с выборкой по важности и MIS (ТЗ_ОКРУЖЕНИЕ E4); выключатель —
#: для гейта «шум ниже при том же числе сэмплов» (сравнение с прежним «только промахом»)
ENV_IMPORTANCE = True


def env_light(scene, pkg, env, h):
    """Окружение-текстура (не константа, явного `SkyLight` нет) → лампа неба с выборкой по важности в
    лампах пакета (NEE + MIS в общем цикле пути). Средняя пакета — ноль, как при явном небе (небо
    светит само). → добавлена ли."""
    if not ENV_IMPORTANCE or any(isinstance(L, SkyRecord) for L in pkg.lights):
        return False
    env = Environment.of(env)
    dist = env_distribution(env, h)
    if dist is None:
        return False
    rec = SkyLight().bake(None, LightBake(scene.unit, env, h, [], scene.axes))
    if rec.field is None:
        return False
    rec.dist = dist
    rec.shadows = True
    pkg.lights = list(pkg.lights) + [rec]
    nm = "environment"
    k = 0
    while nm in pkg.light_names:                       # то же правило имён, что у ламп: «имя#k»
        k += 1
        nm = "environment#%d" % k
    pkg.light_names = list(pkg.light_names) + [nm]
    pkg.env = (0.0, 0.0, 0.0)
    return True


def implicit_sky(scene, pkg, env, h):
    """Неявное окружение рендера (нет явного включённого `SkyLight`) — запись неба ТОЛЬКО для
    промахов пути (АРХ_РЕНДЕРЕРЫ §2.1: без NEE). None — явное небо есть или окружение чёрное."""
    if any(isinstance(L, SkyRecord) for L in pkg.lights):
        return None
    env = Environment.of(env)
    if env is None:
        return None
    rec = SkyLight().bake(None, LightBake(scene.unit, env, h, [], scene.axes))
    if rec.field is None and rec.r == 0.0 and rec.g == 0.0 and rec.b == 0.0:
        return None
    return rec


class PathIntegrator:
    """Интегратор пути задания (picklable: BVH — по своим правилам, неявное небо — запись лампы).
    Вызов — контракт растрового интегратора: `(hit, res, pkg, layout, seed, shadow) → вектор`."""
    __slots__ = ("bvh", "eps", "far", "max_depth", "rr_depth", "clamp", "strategy", "sky", "emis",
                 "nlights", "shadow_lights", "may_matte", "_hit", "_hpkg")

    def __init__(self, bvh, pkg, max_depth, rr_depth, clamp, strategy, sky):
        self.bvh = bvh
        bb = pkg.bbox
        diag = 1.0
        if bb is not None and all(abs(c) != _INF for c in bb):
            diag = math.sqrt(sum((bb[k + 3] - bb[k]) ** 2 for k in range(3))) or 1.0
        self.eps = SHADOW_EPS * diag
        self.far = SHADOW_FAR * diag
        self.max_depth = max_depth
        self.rr_depth = rr_depth
        self.clamp = clamp
        self.strategy = strategy
        self.sky = sky
        self.emis = -1
        self.nlights = len(pkg.lights)
        self.shadow_lights = 0
        self.may_matte = any(material.may_matte for material in pkg.materials)
        for i, L in enumerate(pkg.lights):
            if L.shadows:
                self.shadow_lights += 1
            if isinstance(L, EmissiveRecord):
                self.emis = i
        self._hit = None
        self._hpkg = None

    def __getstate__(self):
        return {k: getattr(self, k) for k in self.__slots__ if k not in ("_hit", "_hpkg")}

    def __setstate__(self, st):
        for k, v in st.items():
            setattr(self, k, v)
        self._hit = None
        self._hpkg = None

    def bind(self, h):
        """Процесс тайла: поле неявного неба — существо процесса."""
        if self.sky is not None:
            self.sky.bind(h)

    def depth_estimate(self):
        """Ожидаемое число вершин пути для цены (рулетка режет хвост за `rr_depth`)."""
        return min(self.max_depth, self.rr_depth + 2)

    def work(self, lc):
        """Работа сэмпла СВЕРХ единицы в единицах `light_sample_cost` (АРХ_СВЕТ_КАМЕРЫ §8): на
        вершину — выборка лампы, MIS, возможный теневой луч, продолжение пути и материал."""
        path = self.depth_estimate() * (2 * self.nlights + 2 * self.shadow_lights + 6)
        # A primary matte hit uses the raster light loop instead of the path loop.
        return max(path, lc) if self.may_matte else path

    # ——— вспомогательное ————————————————————————————————————————————————————————
    def _point(self, pkg):
        if self._hit is None or self._hpkg is not pkg:
            self._hit = PathHit(pkg, None)
            self._hpkg = pkg
        return self._hit

    def __call__(self, hit, res, pkg, layout, seed=0, shadow=None):
        if res.matte:                                  # Matte/Shadow — ловец растра (АРХ §2.1)
            return _light_vector(hit, res, pkg, layout, seed, shadow)
        em = res.emission
        alpha = 1.0 if res.cut else res.opacity
        nl_ = len(pkg.lights) if layout.want_lights else 0
        tw = pkg.toward
        if tw is not None:
            wox, woy, woz = tw
        else:
            c = pkg.cam_pos
            wox = c[0] - hit.px; woy = c[1] - hit.py; woz = c[2] - hit.pz
            vl = math.sqrt(wox * wox + woy * woy + woz * woz)
            if vl == 0.0:
                return layout.pack(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, em[0], em[1], em[2], alpha,
                                   _Z3, [_Z3] * nl_, 1.0)
            wox /= vl; woy /= vl; woz /= vl
        acc = [0.0] * 18
        per = [[0.0, 0.0, 0.0] for _ in range(nl_)] if nl_ else None
        sw = [0.0, 0.0]                                # вес вкладов ламп с тенями: всего / видимого
        alb = _Z3
        if layout.want_albedo:
            nv0 = hit.nx * wox + hit.ny * woy + hit.nz * woz
            alb = res.surface.albedo_mu(abs(nv0))
        self._trace(hit, res, pkg, seed, shadow, wox, woy, woz, acc, per, sw)
        sh = sw[1] / sw[0] if sw[0] > 0.0 else 1.0
        return layout.pack(acc[0], acc[1], acc[2], acc[3], acc[4], acc[5], acc[6], acc[7], acc[8],
                           em[0], em[1], em[2], alpha, alb,
                           [tuple(q) for q in per] if nl_ else per, sh, 0.0, tuple(acc[9:18]))

    # ——— путь ——————————————————————————————————————————————————————————————————
    def _trace(self, hit, res, pkg, seed, shadow, wox, woy, woz, acc, per, sw):
        lights = pkg.lights
        strategy = self.strategy
        bvh = self.bvh
        cut = pkg.cut
        eps = self.eps
        clamp = self.clamp
        emis = self.emis
        tr = tg = tb = 1.0                             # пропускная способность пути
        cls = -1                                       # класс первого рассеяния: 0 диффуз, 1 глянец, 2 пропускание
        media = []                                     # стек сред: (узел, σa)
        ph = self._point(pkg)
        for depth in range(self.max_depth):
            surf = res.surface
            obj = hit.object
            fr = vertex_frame(hit, res, wox, woy, woz)
            if fr is None:
                return
            nx, ny, nz, gx, gy, gz, nv, gv, thin = fr
            (tx, ty, tz), (bx, by, bz) = _basis(nx, ny, nz)
            wo_l = (wox * tx + woy * ty + woz * tz, wox * bx + woy * by + woz * bz, nv)
            px = hit.px; py = hit.py; pz = hit.pz
            sd = hash32(seed, depth + _PATH_SALT)
            occ = shadow if (shadow is not None and shadow.receives(obj)) else None
            first = depth == 0
            # ── NEE: каждая лампа — одна выборка ──
            if surf.flags & (DIFFUSE | GLOSSY):
                li = -1
                for L in lights:
                    li += 1
                    if (L.only is not None or L.skip is not None) and not L.affects(obj):
                        continue
                    tst = occ if L.shadows else None
                    u1 = hash32(sd, _DIM_LIGHT + 2 * li) * _INV32
                    u2 = hash32(sd, _DIM_LIGHT + 2 * li + 1) * _INV32
                    if L.delta:
                        got = _delta_light(L, px, py, pz, u1, u2)
                        if got is None:
                            continue
                        lx, ly, lz, dist, kr, kg, kb = got
                        wgt = 1.0
                    else:
                        if strategy == "bsdf":
                            continue
                        smp = L.sample(px, py, pz, nx, ny, nz, u1, u2)
                        if smp is None:
                            continue
                        lx, ly, lz, dist = smp[0], smp[1], smp[2], smp[3]
                        k = L.samples
                        kr = smp[4] * k; kg = smp[5] * k; kb = smp[6] * k
                        wgt = 1.0
                    wi_l = (lx * tx + ly * ty + lz * tz, lx * bx + ly * by + lz * bz, lx * nx + ly * ny + lz * nz)
                    parts, kind = _eval(surf, wo_l, wi_l)
                    if parts is None:
                        continue
                    if not L.delta and strategy == "mis":
                        pl = L.pdf_dir(px, py, pz, nx, ny, nz, lx, ly, lz)
                        pb = surf.pdf(wo_l, wi_l)
                        if pl > 0.0:
                            wgt = pl * pl / (pl * pl + pb * pb)
                    cs = abs(wi_l[2]) * wgt
                    fr = (parts[0] + parts[3]) * kr * cs
                    fg = (parts[1] + parts[4]) * kg * cs
                    fb = (parts[2] + parts[5]) * kb * cs
                    if fr == 0.0 and fg == 0.0 and fb == 0.0:
                        continue
                    if tst is not None:
                        w = abs(0.2126 * fr + 0.7152 * fg + 0.0722 * fb)
                        if first:
                            sw[0] += w
                        if not tst.visible(px, py, pz, gx, gy, gz, lx, ly, lz, dist, L,
                                           shadow_seed(sd, li, 0) if tst.stochastic else 0):
                            continue
                        if first:
                            sw[1] += w
                    if first:
                        if kind == 0:                  # отражение: по классам лепестков
                            c = cs * tr
                            dr = parts[0] * kr * c; dg = parts[1] * kg * c; db = parts[2] * kb * c
                            s_r = parts[3] * kr * c; s_g = parts[4] * kg * c; s_b = parts[5] * kb * c
                            acc[0] += dr; acc[1] += dg; acc[2] += db
                            acc[3] += s_r; acc[4] += s_g; acc[5] += s_b
                            if per is not None:
                                q = per[li]
                                q[0] += dr + s_r; q[1] += dg + s_g; q[2] += db + s_b
                        else:
                            base = _TR if kind == 2 else _S
                            acc[base] += fr; acc[base + 1] += fg; acc[base + 2] += fb
                            if per is not None:
                                q = per[li]
                                q[0] += fr; q[1] += fg; q[2] += fb
                    else:
                        _add(acc, _INDIRECT_OF[cls], fr * tr, fg * tg, fb * tb, clamp)
            # ── продолжение: выборка лепестка ──
            bs = surf.sample(wo_l, hash32(sd, 0) * _INV32, hash32(sd, 1) * _INV32, hash32(sd, 2) * _INV32)
            if bs is None:
                return
            wi_l, bw, bpdf, bflags, _eta = bs
            dx = wi_l[0] * tx + wi_l[1] * bx + wi_l[2] * nx
            dy = wi_l[0] * ty + wi_l[1] * by + wi_l[2] * ny
            dz = wi_l[0] * tz + wi_l[1] * bz + wi_l[2] * nz
            through = bool(bflags & TRANSMIT)
            if through and thin:
                # тонкая стенка (АРХ_РЕНДЕРЕРЫ §2.1): насквозь без излома и без смены среды —
                # радиансная поправка 1/η² входа снимается выходом
                dx = -wox; dy = -woy; dz = -woz
                bw = (bw[0] * _eta * _eta, bw[1] * _eta * _eta, bw[2] * _eta * _eta)
            gd = gx * dx + gy * dy + gz * dz
            if (gd > 0.0) != (gv > 0.0) ^ through or gd == 0.0:
                return                                 # направление по «не ту» сторону грани — утечка
            tr *= bw[0]; tg *= bw[1]; tb *= bw[2]
            if tr == 0.0 and tg == 0.0 and tb == 0.0:
                return
            if first:
                cls = 2 if through else (0 if bflags & DIFFUSE else 1)
            delta = bool(bflags & DELTA)
            if through and not thin and res.medium is not None:
                if gv > 0.0:                           # вход в тело
                    media.append((obj, res.medium.sigma_a))
                else:                                  # выход: снять своё тело со стека
                    for i in range(len(media) - 1, -1, -1):
                        if media[i][0] == obj:
                            del media[i]
                            break
            e = eps if gd > 0.0 else -eps
            ox = px + gx * e; oy = py + gy * e; oz = pz + gz * e
            r = (_raycast_bvh(bvh, ox, oy, oz, dx, dy, dz, 1e30) if cut is None else
                 _raycast_bvh(bvh, ox, oy, oz, dx, dy, dz, 1e30, cut, hash32(sd, 4)))
            if r is not None:
                _t, tri, u, v = r
                cm = pkg.materials[pkg.tri_mat[tri]]
                hit = ph.set_ray(tri, u, v, -dx, -dy, -dz)
                res = cm.evaluate(hit)
                if res.matte:
                    # Matte/Shadow для вторичных лучей — держатель ФОНА (АРХ §2.1): луч видит то, что
                    # видел бы промах (небо, окружение), а не чёрное
                    r = None
            t_hit = r[0] if r is not None else _INF
            if media and r is not None:                # Бер: отрезок внутри верхней среды стека
                sa = media[-1][1]
                if sa[0] or sa[1] or sa[2]:
                    tr *= math.exp(-sa[0] * t_hit); tg *= math.exp(-sa[1] * t_hit)
                    tb *= math.exp(-sa[2] * t_hit)
            seg_base = _DIRECT_OF[cls] if first else _INDIRECT_OF[cls]
            seg_clamp = None if first else clamp
            # ── продолжение видит площадные лампы и небо (MIS-вес BSDF) ──
            li = -1
            for L in lights:
                li += 1
                if L.delta or li == emis:
                    continue
                if (L.only is not None or L.skip is not None) and not L.affects(obj):
                    continue
                rad = L.radiance(px, py, pz, dx, dy, dz)
                if rad is None or (L.shadows and r is not None and rad[3] >= t_hit):
                    continue
                w = 1.0
                if not delta:
                    if strategy == "light":
                        continue
                    if strategy == "mis":
                        pl = L.pdf_dir(px, py, pz, nx, ny, nz, dx, dy, dz)
                        w = bpdf * bpdf / (bpdf * bpdf + pl * pl)
                cr = rad[0] * tr * w; cg = rad[1] * tg * w; cb = rad[2] * tb * w
                _add(acc, seg_base, cr, cg, cb, seg_clamp)
                if first and per is not None:
                    q = per[li]
                    q[0] += cr; q[1] += cg; q[2] += cb
            if r is None:
                sky = self.sky                         # неявное окружение — только промахом
                if sky is not None:
                    rad = sky.radiance(px, py, pz, dx, dy, dz)
                    _add(acc, _E if (first and cls != 2) else seg_base, rad[0] * tr, rad[1] * tg,
                         rad[2] * tb, seg_clamp)
                return
            me = res.emission
            if (me[0] or me[1] or me[2]) and (hit.front or res.thin_walled):
                w = 1.0
                if not delta and emis >= 0:
                    if strategy == "light":
                        w = 0.0
                    elif strategy == "mis":
                        pl = lights[emis].pdf_dir(px, py, pz, nx, ny, nz, dx, dy, dz)
                        w = bpdf * bpdf / (bpdf * bpdf + pl * pl)
                if w > 0.0:
                    cr = me[0] * tr * w; cg = me[1] * tg * w; cb = me[2] * tb * w
                    _add(acc, seg_base, cr, cg, cb, seg_clamp)
                    if first and per is not None and emis >= 0:
                        q = per[emis]
                        q[0] += cr; q[1] += cg; q[2] += cb
            # рулетка — до следующей вершины
            if depth + 1 >= self.rr_depth:
                q = max(tr, tg, tb)
                q = 0.05 if q < 0.05 else (0.95 if q > 0.95 else q)
                if hash32(sd, 3) * _INV32 >= q:
                    return
                tr /= q; tg /= q; tb /= q
            wox = -dx; woy = -dy; woz = -dz


# ─────────────────────────────────────────────────────────────────────────────
# УИТТЕД — политика того же трассировщика (АРХ_РЕНДЕРЕРЫ §2.2)
# ─────────────────────────────────────────────────────────────────────────────

#: соль зерна вершин Уиттеда (выборки площадных ламп растрового интегратора в вершине)
_WHITTED_SALT = 0x6A09E667
#: ветвь с весом ниже этого (максимум канала) не трассируется: вклад ≤ доли 10⁻⁴ кадра (Холл —
#: Гринберг: адаптивная глубина дерева); две встречные полные зеркала — глубина `max_depth`
_BRANCH_CUTOFF = 1e-4


def may_delta(pkg):
    """Может ли в пакете встретиться дельта-лепесток (поле поверхности — может)."""
    for cm in pkg.materials:
        sc = cm.surface_const
        if sc is None or sc.flags & DELTA:
            return True
    return False


class WhittedIntegrator:
    """Интегратор Уиттеда (picklable): прямой свет вершины — растровый `_light_vector` (у первой —
    тем же вызовом, что растр: без дельта-лепестка вектор бит-в-бит растровый); дельта-ветви —
    все, детерминированно, до `max_depth`; вклад ветвей — в `specular.indirect` (первая ветвь —
    отражение) и `transmission` (пропускание) и в `beauty`."""
    __slots__ = ("bvh", "eps", "max_depth", "sky", "delta", "nlights", "_hit", "_hpkg", "_lay")

    def __init__(self, bvh, pkg, max_depth, sky):
        self.bvh = bvh
        bb = pkg.bbox
        diag = 1.0
        if bb is not None and all(abs(c) != _INF for c in bb):
            diag = math.sqrt(sum((bb[k + 3] - bb[k]) ** 2 for k in range(3))) or 1.0
        self.eps = SHADOW_EPS * diag
        self.max_depth = max_depth
        self.sky = sky
        self.delta = may_delta(pkg)
        self.nlights = len(pkg.lights)
        self._hit = None; self._hpkg = None; self._lay = None

    def __getstate__(self):
        return {k: getattr(self, k) for k in self.__slots__ if k not in ("_hit", "_hpkg", "_lay")}

    def __setstate__(self, st):
        for k, v in st.items():
            setattr(self, k, v)
        self._hit = None; self._hpkg = None; self._lay = None

    def bind(self, h):
        if self.sky is not None:
            self.sky.bind(h)

    def work(self, lc):
        """Работа сэмпла сверх единицы: без дельта-материалов — растровая; иначе — до двух ветвей на
        уровень глубины, каждая — луч и растровый интегратор вершины."""
        if not self.delta:
            return lc
        return lc + 2 * self.max_depth * (lc + 6)

    def _prep(self, pkg):
        if self._hit is None or self._hpkg is not pkg:
            self._hit = PathHit(pkg, None)
            self._hpkg = pkg
            self._lay = SlotLayout(["beauty"], pkg.light_names)
        return self._hit

    def __call__(self, hit, res, pkg, layout, seed=0, shadow=None):
        vec = _light_vector(hit, res, pkg, layout, seed, shadow)
        surf = res.surface
        if res.matte or not surf.flags & DELTA:
            return vec
        wo = pkg.to_camera(hit.px, hit.py, hit.pz)
        ix = [0.0] * 9
        self._tree(hit, res, pkg, seed, shadow, wo, ix)
        if not any(ix):
            return vec
        v = list(vec)
        off = layout.offsets
        tr = (ix[0] + ix[3] + ix[6], ix[1] + ix[4] + ix[7], ix[2] + ix[5] + ix[8])
        for name, add in (("beauty", tr), ("specular.indirect", ix[3:6]), ("transmission", ix[6:9])):
            o = off.get(name)
            if o is not None:
                v[o] += add[0]; v[o + 1] += add[1]; v[o + 2] += add[2]
        return tuple(v)

    def _push(self, stack, hit, res, wo, wgt, depth, cls, media):
        """Дельта-ветви вершины → задания стека: (точка, g, направление, вес, глубина, класс, среды,
        узел, отражение ли)."""
        fr = vertex_frame(hit, res, wo[0], wo[1], wo[2])
        if fr is None:
            return
        nx, ny, nz, gx, gy, gz, nv, gv, thin = fr
        surf = res.surface
        (tx, ty, tz), (bx, by, bz) = _basis(nx, ny, nz)
        wo_l = (wo[0] * tx + wo[1] * ty + wo[2] * tz, wo[0] * bx + wo[1] * by + wo[2] * bz, nv)
        obj = hit.object
        for wi_l, bw, fl, eta in surf.delta_branches(wo_l):
            through = bool(fl & TRANSMIT)
            dx = wi_l[0] * tx + wi_l[1] * bx + wi_l[2] * nx
            dy = wi_l[0] * ty + wi_l[1] * by + wi_l[2] * ny
            dz = wi_l[0] * tz + wi_l[1] * bz + wi_l[2] * nz
            if through and thin:
                dx = -wo[0]; dy = -wo[1]; dz = -wo[2]
                bw = (bw[0] * eta * eta, bw[1] * eta * eta, bw[2] * eta * eta)
            gd = gx * dx + gy * dy + gz * dz
            if (gd > 0.0) != (gv > 0.0) ^ through or gd == 0.0:
                continue
            w = (wgt[0] * bw[0], wgt[1] * bw[1], wgt[2] * bw[2])
            if max(w) < _BRANCH_CUTOFF:
                continue
            md = media
            if through and not thin and res.medium is not None:
                if gv > 0.0:
                    md = media + ((obj, res.medium.sigma_a),)
                else:
                    lst = list(media)
                    for i in range(len(lst) - 1, -1, -1):
                        if lst[i][0] == obj:
                            del lst[i]
                            break
                    md = tuple(lst)
            c = cls if cls >= 0 else (2 if through else 1)
            stack.append((hit.px, hit.py, hit.pz, gx, gy, gz, dx, dy, dz, w, depth, c, md, obj, not through))

    def _tree(self, hit, res, pkg, seed, shadow, wo, ix):
        ph = self._prep(pkg)
        lay = self._lay
        bvh = self.bvh
        cut = pkg.cut
        eps = self.eps
        env = pkg.env
        lights = pkg.lights
        emis = any(isinstance(L, EmissiveRecord) for L in lights)
        stack = []
        self._push(stack, hit, res, wo, (1.0, 1.0, 1.0), 0, -1, ())
        k = 0
        while stack:
            px, py, pz, gx, gy, gz, dx, dy, dz, w, depth, cls, md, obj, refl = stack.pop()
            k += 1
            sd = hash32(seed, _WHITTED_SALT + k)
            e = eps if gx * dx + gy * dy + gz * dz > 0.0 else -eps
            ox = px + gx * e; oy = py + gy * e; oz = pz + gz * e
            r = (_raycast_bvh(bvh, ox, oy, oz, dx, dy, dz, 1e30) if cut is None else
                 _raycast_bvh(bvh, ox, oy, oz, dx, dy, dz, 1e30, cut, hash32(sd, 4)))
            res2 = None
            t_matte = None
            if r is not None:
                _t, tri, u, v = r
                ph.set_ray(tri, u, v, -dx, -dy, -dz)
                res2 = pkg.materials[pkg.tri_mat[tri]].evaluate(ph)
                if res2.matte:
                    t_matte = r[0]
                    r = None; res2 = None              # ловец — держатель фона (АРХ §2.1)
            t_hit = r[0] if r is not None else _INF
            if md and r is not None:
                sa = md[-1][1]
                if sa[0] or sa[1] or sa[2]:
                    w = (w[0] * math.exp(-sa[0] * t_hit), w[1] * math.exp(-sa[1] * t_hit),
                         w[2] * math.exp(-sa[2] * t_hit))
            xr = xg = xb = 0.0
            if not refl or t_matte is not None:
                # пропускание растром не учтено: площадные лампы и небо по лучу — ближе попадания;
                # отражение в ловец: растр видел лампы до ловца, за ним — нет (он их заслонил),
                # а ловец — держатель фона: лампы ЗА ним (дальше t_matte) добавляет ветвь
                li = -1
                for L in lights:
                    li += 1
                    if L.delta or isinstance(L, EmissiveRecord):
                        continue
                    if (L.only is not None or L.skip is not None) and not L.affects(obj):
                        continue
                    rad = L.radiance(px, py, pz, dx, dy, dz)
                    if rad is None or (L.shadows and r is not None and rad[3] >= t_hit):
                        continue
                    if refl and (not L.shadows or rad[3] < t_matte):
                        continue                       # это растр уже учёл зеркальной частью
                    xr += rad[0]; xg += rad[1]; xb += rad[2]
            if r is None:
                if self.sky is not None:
                    rad = self.sky.radiance(px, py, pz, dx, dy, dz)
                    xr += rad[0]; xg += rad[1]; xb += rad[2]
            else:
                b = _light_vector(ph, res2, pkg, lay, sd, shadow, (-dx, -dy, -dz))
                xr += b[0]; xg += b[1]; xb += b[2]
                if refl and emis and (ph.front or res2.thin_walled):
                    # свечение попадания — лампа «свечение»: зеркальная часть растра его уже видела
                    me = res2.emission
                    xr -= me[0]; xg -= me[1]; xb -= me[2]
            if refl:                                   # растр положил env × дельта-альбедо (АРХ §2.2)
                ch = pkg.envchain                      # с отражением (E3) — цепочку по этому лучу
                sub = ch.sample((dx, dy, dz), 0.0) if ch is not None and any(env) else env
                xr -= sub[0]; xg -= sub[1]; xb -= sub[2]
            base = 3 if cls == 1 else 6
            ix[base] += w[0] * xr; ix[base + 1] += w[1] * xg; ix[base + 2] += w[2] * xb
            if r is not None and depth + 1 < self.max_depth and res2.surface.flags & DELTA:
                self._push(stack, ph, res2, (-dx, -dy, -dz), w, depth + 1, cls, md)


def vertex_frame(hit, res, wox, woy, woz):
    """Нормали вершины трассировщика по взгляду wo (ОДНО правило путей и Уиттеда, АРХ §2.1):
    → (n, g, n·wo, g·wo, тонкая стенка) или None — вершина не рассеивает (изнанка непрозрачного
    замкнутого тела, взгляд по касательной). Тонкая стенка — нормали к взгляду; пропускающий
    лепесток — изнанка как есть (wo внутри); затеняющая нормаль по другую сторону, чем
    геометрическая, — берётся геометрическая."""
    surf = res.surface
    rn = res.normal
    nx, ny, nz = rn if rn is not None else (hit.nx, hit.ny, hit.nz)
    gx = hit.gx; gy = hit.gy; gz = hit.gz
    transmits = bool(surf.flags & TRANSMIT)
    thin = bool(res.thin_walled)
    if not hit.front:
        if thin:
            nx = -nx; ny = -ny; nz = -nz; gx = -gx; gy = -gy; gz = -gz
        elif not transmits:
            return None
    gv = gx * wox + gy * woy + gz * woz
    nv = nx * wox + ny * woy + nz * woz
    if (nv > 0.0) != (gv > 0.0) or nv == 0.0:
        nx, ny, nz = gx, gy, gz
        nv = gv
        if nv == 0.0:
            return None
    if not transmits and nv < 0.0:
        return None
    return nx, ny, nz, gx, gy, gz, nv, gv, thin


def _add(acc, base, r, g, b, clamp):
    if clamp is not None:
        y = abs(0.2126 * r + 0.7152 * g + 0.0722 * b)
        if y > clamp:
            k = clamp / y
            r *= k; g *= k; b *= k
    acc[base] += r; acc[base + 1] += g; acc[base + 2] += b


def _eval(surf, wo_l, wi_l):
    """BSDF в паре направлений: (плоские части (диффуз RGB, глянец RGB), род: 0 — отражение снаружи
    по классам, 1 — прочее отражение, 2 — пропускание) или (None, _) — ноль."""
    nv = wo_l[2]; nl = wi_l[2]
    if nv > 0.0 and nl > 0.0:
        hx = wo_l[0] + wi_l[0]; hy = wo_l[1] + wi_l[1]; hz = nv + nl
        hl = math.sqrt(hx * hx + hy * hy + hz * hz)
        if hl == 0.0:
            return None, 0
        return surf.eval_iso_parts(nl, nv, hz / hl, (wo_l[0] * hx + wo_l[1] * hy + nv * hz) / hl), 0
    if not surf.flags & TRANSMIT:
        return None, 0
    f = surf.eval(wo_l, wi_l)
    if f[0] == 0.0 and f[1] == 0.0 and f[2] == 0.0:
        return None, 0
    return (0.0, 0.0, 0.0, f[0], f[1], f[2]), (2 if (nv > 0.0) != (nl > 0.0) else 1)


def _delta_light(L, wx, wy, wz, u1, u2):
    """Дельта-лампа из точки: (l, расстояние, вклад RGB на n·l = 1) или None — те же формулы, что
    у растра (АРХ_СВЕТ_КАМЕРЫ §2); мягкая направленная — направление выборкой диска."""
    if L.kind == LK_DIR:
        lx = L.x; ly = L.y; lz = L.z
        if L.beam_r2 != _INF:
            ox = wx - L.ox; oy = wy - L.oy; oz = wz - L.oz
            t = ox * lx + oy * ly + oz * lz
            if ox * ox + oy * oy + oz * oz - t * t > L.beam_r2:
                return None
        if L.spread > 0.0 and not L.hard:
            lx, ly, lz = L.spread_dir(u1, u2)
        return (lx, ly, lz, _INF, L.r, L.g, L.b)
    dx = L.x - wx; dy = L.y - wy; dz = L.z - wz
    d2 = dx * dx + dy * dy + dz * dz
    if d2 == 0.0:
        return None
    d = math.sqrt(d2)
    lx = dx / d; ly = dy / d; lz = dz / d; e = 1.0 / d2
    if L.kind == LK_SPOT:
        cd = -(lx * L.ax + ly * L.ay + lz * L.az)
        if cd <= L.cos_outer:
            return None
        if L.inv_soft > 0.0:
            t = (cd - L.cos_outer) * L.inv_soft
            if t < 1.0:
                e *= t * t
    return (lx, ly, lz, d, L.r * e, L.g * e, L.b * e)


def auto_tile(width, height, workers):
    """Размер тайла пути по умолчанию (ТЗ Р4.1): наибольший из 64/32/16, при котором тайлов ≥
    8 × процессов — работа пути по кадру неровная (стекло, каустики — длинные пути, промахи —
    ничего), крупные тайлы оставляют хвост из одного тяжёлого. Кадр от разбиения не зависит."""
    want = 8 * max(1, int(workers or 1))
    for t in (64, 32):
        if -(-width // t) * -(-height // t) >= want:
            return t
    return 16


def check_path_params(max_depth, rr_depth, clamp, strategy):
    """Параметры паттрейса — ДО работы (абсурдная величина выгорает гормоном у рендера)."""
    for name, v in (("max_depth", max_depth), ("rr_depth", rr_depth)):
        if isinstance(v, bool) or not isinstance(v, int) or v < 1:
            raise MalformedError("%s: an integer ≥ 1" % name)
    if clamp is not None:
        try:
            c = float(clamp)
        except (TypeError, ValueError, OverflowError):
            raise MalformedError("clamp: a positive number or None")
        if not (c > 0.0) or c == _INF:
            raise MalformedError("clamp: a positive number or None")
    if strategy not in STRATEGIES:
        raise MalformedError("strategy: %s" % "|".join(STRATEGIES))


# ─────────────────────────────────────────────────────────────────────────────
# ЗАДАНИЕ И ПРОХОД ПАТТРЕЙСА — конвейер рейкаста с интегратором пути (АРХ_РЕНДЕРЕРЫ §2.1)
# ─────────────────────────────────────────────────────────────────────────────

class _PathJob(_RaycastJob):
    """Задание рейкаста с интегратором пути или Уиттеда для расчёта освещения и цены тайла."""
    __slots__ = ("integrator",)


def _render_pathtrace_impl(scene, camera_node=None, width=400, height=300, bvh=None, background=None,
                           ambient=None, tile=None, workers=1,
                           line_mode="adaptive", line_width=1.0, line_z_test=True,
                           edges=None, edge_color=(0.0, 0.0, 0.0), edge_width=1.0,
                           edge_z_test=True, edge_bias_px=0.75, edge_hard_angle=30.0,
                           mesh_pass="shaded", want_normal=False,
                           image_edges=None, image_edge_color=(0.0, 0.0, 0.0),
                           image_depth_rel=0.02, image_normal_cos=0.6, edge_vis_filter=False,
                           exposure=None, ev100=None, tonemap="neutral", overrides=None,
                           shading="phong", luma=False, pool=None, elements=(), samples=4, post=(),
                           overlays=(), shadows=None, emission_lights=True,
                           max_depth=8, rr_depth=3, clamp=None, strategy="mis", policy="path", pass_index=0,
                           ao_radius=None, ao_samples=16, glass=None, lighting=None, progress=None,
                           reflect_environment=True, seed=0):
    """Кадр паттрейса: пакет и BVH — как у рейкаста (пакет с флагом пути: стекло — граница, не
    стохастическое существование), светящиеся меши — лампой, тени — тем же BVH, интегратор пути —
    в задании. Параметры пути — до работы; абсурдные `samples` и глубина без рулетки выгорают
    зарядом до прохода. Оверлеи, `mesh_pass`, цепочка и прежние параметры линий — общие растровые
    (тот же набор, что у рейкаста)."""
    if shading != "phong":
        raise MalformedError("tracer: shading='phong' (the path is computed in every sample)")
    if policy not in POLICIES:
        raise MalformedError("policy: %s" % "|".join(POLICIES))
    check_path_params(max_depth, rr_depth, clamp, strategy)
    seed = check_render_seed(seed)
    _check_pass(shading, mesh_pass, edges, image_edges)
    check_shadows(shadows)
    lighting = check_lighting(lighting)
    glass = glass_mode(glass, "boundary" if policy == "path" else "delta")   # режим стекла — до работы
    h = scene.h
    if tile is None:                                   # зернистость по работе пути (ТЗ Р4.1)
        tile = auto_tile(width, height, getattr(pool, "workers", None) or workers)
    h.bits_cost(max_depth, 16)                         # глубина пути — вход вызывающего (§14)
    chain = legacy_chain(image_edges, image_edge_color, image_depth_rel, image_normal_cos)
    chain.extend(post)
    gens = legacy_overlays(line_mode=line_mode, line_width=line_width, line_z_test=line_z_test, edges=edges,
                           edge_color=edge_color, edge_width=edge_width, edge_z_test=edge_z_test,
                           edge_bias_px=edge_bias_px, edge_hard_angle=edge_hard_angle,
                           edge_vis_filter=edge_vis_filter, image_depth_rel=image_depth_rel) + list(overlays)
    env, bg = _resolve_env_bg(scene, ambient, background)
    cam_node = resolve_camera(scene, camera_node, width / float(height))
    if not cam_node.payload.linear:
        gens = []
    if exposure is None and ev100 is None:
        ev100 = cam_node.payload.ev100()
    with TileRunner(workers, pool) as runner:
        job = _bake_raycast(scene, cam_node, width, height, bvh, clear_of(bg), env, overrides,
                            samples, runner, job_cls=_PathJob, path=True,
                            glass=glass)
        pkg = job.pkg
        pkg.set_sampling(pass_index, seed)
        pkg.miss = MissProgram.of(env, bg, h)
        attach_emission_lights(pkg, h, _bvh_build, runner, apply_lighting(pkg, lighting, env, h) and emission_lights)
        if policy != "path":                           # Уиттед: шероховатое — растровой частью (E3), зеркало — лучом
            pkg.envchain = reflection_chain(env, pkg, reflect_environment, lighting, h)
        if apply_shadow_mode(pkg, shadows, h):
            job.shadow = ShadowTest(job.bvh, pkg.bbox, pkg.no_cast, pkg.no_receive, pkg.cut)
        attach_ao(pkg, h, lambda: job.bvh, elements, chain, ao_radius, ao_samples,
                  width * height * samples * samples)          # элемент ao (АРХ_ПОСТПРОЦЕСС §5)
        if policy == "path":
            env_light(scene, pkg, env, h)              # окружение-текстура — лампой по важности (E4)
        sky = implicit_sky(scene, pkg, env, h)
        if policy == "path":
            h.stress()
            h.stress_amount((len(pkg.lights) + len(pkg.materials)) / 16.0)
        job.integrator = (PathIntegrator(job.bvh, pkg, max_depth, rr_depth, clamp, strategy, sky)
                          if policy == "path" else WhittedIntegrator(job.bvh, pkg, max_depth, sky))
        n = width * height * samples * samples
        if policy != "path":
            charge_light_samples(h, pkg, n)
        h.stress()
        h.stress_amount(n * job.integrator.work(light_sample_cost(pkg.lights)) / 1024.0)   # работа — до прохода
        result, plan = _mesh_pass(h, job, runner, mesh_pass, width, height, clear_of(bg), tile, want_normal,
                                  elements, exposure, ev100, tonemap, luma, shading, chain, gens, scene,
                                  cam_node, progress)
        return _post_pass(h, runner, result, plan, width, height, tile)
