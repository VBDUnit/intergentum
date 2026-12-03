# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.shading — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ..core.errors import (MalformedError, UnsupportedError)
from ..core.ident import (UniqueNames)
from ..core.linalg import (Vec3)
from .hit import (Hit, Miss)
from .cutout import (boundary, pass_seed, presence, sample_seed, shadow_seed)
from .elements import (Request, TileSamples, element, resolve_derived)
from .post import (expand_chain, plan_chain, run_chain)
from .trace import (AOTest, check_ao)
from .post_output import (_ResampleJob, _resample_tile, rule_of)
from .overlay import (draw_overlays, prepare_overlays)
from .ids import (MarkupContext)
from .display import (REC709, check_tonemap, resolve_exposure)
from .framebuffer import (Framebuffer)
from .parallel import (_tiles)
from ..materials.environment import (Environment)
from ..materials.lobes import (DELTA, GLOSSY, TRANSMIT)
from .background import (environment_mean)
from ..scene.lights import (LK_DIR, LK_SPOT, R2_A1, R2_A2, LightBake, SkyLight, counts_as_light,
                                  default_records, hash32, r2_shift, _basis)


# ─────────────────────────────────────────────────────────────────────────────
# ЗАТЕНЕНИЕ ТОЧКИ — одно на сканлайн и рейкаст (ШАГ1_ФИЗИКА_МАТЕРИАЛА.md).
#   Модель отражения — стопка лепестков материала (materials/lobes.py), одно определение.
#   Свет — физические величины: dir → освещённость E (лк); omni/spot → сила света I (кд)
#   с законом 1/d², d в МЕТРАХ (Scene.unit — метров в единице сцены); spot — угловой профиль.
#   Окружение (прежний ambient) — равномерная яркость L: отклик L·∫f·cos dω (albedo стопки).
#   Стороны: thin_walled — двусторонняя поверхность; иначе изнанка — внутренность тела.
# ─────────────────────────────────────────────────────────────────────────────

_INF = float("inf")
_Z3 = (0.0, 0.0, 0.0)
_LR, _LG, _LB = REC709                                 # вес вклада в элементе `shadow` — яркость


def bake_lights(scene, nodes, env, h, *, default_lighting=True):
    """
    Свет сцены → (записи пакета, уникальные имена, средняя неявного неба RGB) — АРХ_СВЕТ_КАМЕРЫ
    §2.1. Лампы запекают себя сами (`Light.bake`). Нет ни одной ВКЛЮЧЁННОЙ лампы (небо не
    считается) → дефолтная расстановка (`scene.lights.default_records`), сцену НЕ пачкаем.
    Неявное небо (окружение × альбедо) — если явного включённого `SkyLight` нет. `nodes` — узлы
    геометрии пакета по номерам (связи include/exclude). Имя лампы — имя узла (повторы — «имя#k»):
    ключ элемента `light.<имя>` (АРХ_РЕНДЕР §10.3).
    """
    h.stress()                                         # запекание света — операция (§1)
    env = Environment.of(env)                          # число (прежний `ambient`) — константа
    ctx = LightBake(scene.unit, env, h, nodes, scene.axes)
    names = UniqueNames()
    lamps = [n for n in scene.lights() if n.payload.enabled]
    recs = []
    out_names = []
    if default_lighting and not any(counts_as_light(n.payload) for n in lamps):
        recs, out_names = _default_lights(names, scene.axes)
    sky = False
    for n in lamps:
        h.stress()
        rec = n.payload.bake(n.world_matrix(), ctx)
        if not rec.delta:
            h.bits_cost(rec.samples, 16)               # число выборок — вход вызывающего (§14)
        sky = sky or isinstance(n.payload, SkyLight)
        recs.append(rec)
        out_names.append(names.take(getattr(n, "name", None) or "light")[0])
    return recs, out_names, (_Z3 if sky else environment_mean(env))


#: второе слово зерна flat/gouraud (+ номер вершины): (треугольник, вершина) — своё пространство
_FLAT_SEED = 0x40000000


#: соль зерна выборок лепестка (MIS): не совпадает с номерами ламп в `r2_shift(seed, li)`
_MIS_SALT = 0x3C6EF372
#: третья координата выборки лепестка (выбор части смеси) — сдвиг золотым сечением
_PHI1 = 0.6180339887498949


def ao_sample_cost(pkg):
    """Работа лучей AO на сэмпл (АРХ_ПОСТПРОЦЕСС §5): луч — 2 единицы, как у теней."""
    return 2 * pkg.ao.samples if getattr(pkg, "ao", None) is not None else 0


def wants(name, elements, chain):
    """Нужен ли элемент кадру: запрошен или читается звеном цепочки (сборки раскрываются)."""
    if name in elements:
        return True
    return any(name in pp.inputs() for pp in expand_chain(list(chain)))


def attach_ao(pkg, h, bvh_of, elements, chain, ao_radius, ao_samples, n_samples):
    """Лучи AO пакета, если элемент нужен кадру: параметры — до работы, заряд — до прохода
    (сэмплы кадра × лучи), BVH — вызывающего (`bvh_of()` — готовый или построенный по нужде)."""
    if not wants("ao", elements, chain):
        return None
    radius, samples = check_ao(ao_radius, ao_samples)
    h.bits_cost(samples, 16)
    h.stress()
    h.stress_amount(n_samples * 2 * samples / 1024.0)
    pkg.ao = AOTest(bvh_of(), pkg.bbox, radius, samples, pkg.cut)
    return pkg.ao


def light_sample_cost(lights):
    """Работа на точку затенения СВЕРХ единицы (вес работы сэмпла, АРХ_СВЕТ_КАМЕРЫ §3.1, §8):
    выборки площадных и неба + лучи теней (луч — 2 единицы: обход BVH дороже лепестков). Одна
    величина — для строки тайла, честной цены тайла и заряда до прохода."""
    c = 0
    for L in lights:
        # не-дельта: выборки лампы и (MIS у глянца, АРХ_РЕНДЕРЕРЫ §5.3) столько же выборок лепестка
        if not L.delta:
            c += 2 * L.samples
        if L.shadows:
            if L.hard or (L.delta and L.spread == 0.0):
                rays = 1
            else:
                rays = L.samples if L.delta else 2 * L.samples
            c += 2 * rays
    return c


SHADOW_MODES = (None, True, False, "hard")


def _default_lights(names, axes=None):
    """Стандартная расстановка (`scene.lights.default_records`) в осях сцены и её имена «default…» — ОДНО место
    для сцены без ламп и для прохода `lighting="default"`."""
    recs = list(default_records(axes))
    return recs, [names.take("default")[0] for _ in recs]


#: свет прохода (параметр `lighting=`): лампы сцены | стандартная расстановка (разметка — данные:
#: от света ей нужна только подсветка формы, лампы сцены — площадные выборки — ей не нужны)
LIGHTINGS = ("scene", "default")


def check_lighting(lighting):
    """Параметр рендера `lighting=` ДО работы: None — "scene"."""
    if lighting is None:
        return "scene"
    if lighting not in LIGHTINGS:
        raise MalformedError("lighting: None|%s" % "|".join(LIGHTINGS))
    return lighting


def apply_lighting(pkg, lighting, env, h):
    """`lighting="default"` → лампы пакета — стандартная расстановка (как у сцены без ламп), средняя
    окружения — от окружения сцены `env` (явное небо снято вместе с лампами). В главном, до раздачи
    и до светящихся мешей. → берутся ли лампы сцены (светящиеся меши — тоже лампы сцены)."""
    if lighting != "default":
        return True
    h.stress()                                         # подмена света — операция (§1)
    pkg.lights, pkg.light_names = _default_lights(UniqueNames(), pkg.axes)
    pkg.env = environment_mean(Environment.of(env))
    return False


def check_shadows(shadows):
    """Параметр рендера `shadows=` ДО работы: None/True — пожелания ламп, False — без теней,
    "hard" — мягкие одним лучом к центру, целое ≥ 1 — число выборок мягких."""
    if isinstance(shadows, bool) or shadows is None or shadows == "hard":
        return shadows
    if isinstance(shadows, int) and shadows >= 1:
        return shadows
    raise MalformedError("shadows: None|False|'hard'|an integer ≥ 1 (number of soft shadow samples)")


def apply_shadow_mode(pkg, shadows, h):
    """Параметр рендера `shadows=` → записи ламп пакета (в главном, до раздачи; АРХ §3.1).
    → нужна ли видимость хоть одной лампе (BVH для теней)."""
    h.stress()                                         # применение режима — операция (§1)
    if shadows is False:
        for L in pkg.lights:
            L.shadows = False
    elif shadows == "hard":
        for L in pkg.lights:
            L.hard = True
    elif isinstance(shadows, int) and not isinstance(shadows, bool):
        h.bits_cost(shadows, 16)                       # вход вызывающего (§14)
        for L in pkg.lights:
            if not L.delta or L.spread > 0.0:
                L.samples = shadows
    return any(L.shadows for L in pkg.lights)


def charge_light_samples(h, pkg, n_samples):
    """Заряд выборок ламп ДО прохода (АРХ_СВЕТ_КАМЕРЫ §8): сэмплы кадра × выборки на точку —
    абсурдное `shadow_samples` выгорает в главном, не в первом тайле."""
    lc = light_sample_cost(pkg.lights)
    if lc:
        h.stress()
        h.stress_amount(n_samples * lc / 1024.0)


# ─────────────────────────────────────────────────────────────────────────────
# ИНТЕГРАТОР РАСТРА И ОБЩИЙ ПРОХОД ЗАТЕНЕНИЯ (АРХ §4, §12; ТЗ Э5).
#   Ядро рендерера пишет буфер видимости тайла: треугольник пакета и барицентрики на пиксель.
#   Затенение — один код для сканлайна и рейкаста, один раз на видимый пиксель.
# ─────────────────────────────────────────────────────────────────────────────

def _light_vector(hit, res, pkg, layout, seed=0, shadow=None, view=None):
    """
    ИНТЕГРАТОР РАСТРА (АРХ §10.3, §10.4а п.5): в точке записи — части яркости к камере:
    прямой свет по классам лепестков (`eval_iso_parts` стопки — точно для точечных/направленных),
    равномерное окружение (`L·albedo`), излучение; по источникам — если раскладка их просит.
    Площадные и небо — выборкой по тем же лепесткам (АРХ_СВЕТ_КАМЕРЫ §2.1): номер выборки → R2 со
    сдвигом от хеша (`seed` — зерно ТОЧКИ затенения, номер лампы). Связи include/exclude — по
    номеру узла пакета (`hit.object`). Тени (АРХ_СВЕТ_КАМЕРЫ §3): `shadow` — `ShadowTest` задания
    (None — без теней); видимость — только у ненулевого вклада; доля видимого вклада — слот `shadow`.
    Изнанка: thin_walled — затеняется как лицо; иначе — внутренность тела, только излучение.
    `view` — единичное направление к наблюдателю (вершина Уиттеда за первой, АРХ_РЕНДЕРЕРЫ §2.2);
    None — к камере.
    → вектор по раскладке `layout` (только то, что нужно запрошенным элементам).
    """
    em = res.emission
    alpha = 1.0 if res.cut else res.opacity    # MASK/BLEND: прозрачность — в покрытии (АРХ_РЕНДЕРЕРЫ §6.1)
    nl_ = len(pkg.lights) if layout.want_lights else 0
    tw = pkg.toward if view is None else view     # ортография — постоянное направление к камере
    if tw is not None:
        vx, vy, vz = tw
        vl = 1.0
    else:
        c = pkg.cam_pos
        vx = c[0] - hit.px; vy = c[1] - hit.py; vz = c[2] - hit.pz
        vl = math.sqrt(vx * vx + vy * vy + vz * vz)
    rn = res.normal                       # выход материала `normal` (карта нормалей, §22.7)
    nx, ny, nz = rn if rn is not None else (hit.nx, hit.ny, hit.nz)
    gx = hit.gx; gy = hit.gy; gz = hit.gz
    dark = vl == 0.0
    if not dark:
        vx /= vl; vy /= vl; vz /= vl
        if not hit.front:
            # изнанка стекла в растре — как лицо (АРХ_РЕНДЕРЕРЫ §5.1: среда — у трассировщиков)
            if res.thin_walled or res.surface.flags & TRANSMIT:
                nx = -nx; ny = -ny; nz = -nz; gx = -gx; gy = -gy; gz = -gz
            else:
                dark = True
    if not dark:
        nv = nx * vx + ny * vy + nz * vz
        if nv <= 0.0:
            # интерполированная нормаль у силуэта смотрит от зрителя — затеняющая нормаль обязана
            # лежать в полусфере взгляда; берём геометрическую (она лицом к зрителю по построению)
            nx, ny, nz = gx, gy, gz
            nv = nx * vx + ny * vy + nz * vz
            dark = nv <= 0.0
    if dark:
        return layout.pack(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, em[0], em[1], em[2], alpha,
                           _Z3, [_Z3] * nl_, 1.0)
    surf = res.surface
    wx = hit.px; wy = hit.py; wz = hit.pz
    dr = dg = db = 0.0
    sr = sg = sb = 0.0
    per = [] if nl_ else None
    obj = hit.object
    occ = shadow if (shadow is not None and shadow.receives(obj)) else None
    swt = svs = 0.0                                    # вес вкладов ламп с тенями: всего / видимого
    # зеркальная (дельта) часть лепестков — видит площадные лампы и небо по отражённому лучу
    mw = None
    if surf.flags & DELTA:
        mw = surf.mirror_mu(nv)
        if mw[0] == 0.0 and mw[1] == 0.0 and mw[2] == 0.0:
            mw = None
        else:
            t2 = 2.0 * nv
            rx = t2 * nx - vx; ry = t2 * ny - vy; rz = t2 * nz - vz
    # MIS (АРХ_РЕНДЕРЕРЫ §5.3): у глянца к выборкам не-дельта ламп — выборки лепестка; базис
    # затеняющей нормали — для pdf/sample лепестка в локальных координатах
    mis = bool(surf.flags & GLOSSY)
    if mis:
        (tx_, ty_, tz_), (bx_, by_, bz_) = _basis(nx, ny, nz)
        wo_l = (vx * tx_ + vy * ty_ + vz * tz_, vx * bx_ + vy * by_ + vz * bz_, nv)
    li = -1
    for L in pkg.lights:
        li += 1
        if (L.only is not None or L.skip is not None) and not L.affects(obj):
            if nl_:
                per.append(_Z3)
            continue
        tst = occ if L.shadows else None
        sto = tst is not None and tst.stochastic       # BLEND в тенях: у луча своё зерно (§6.1)
        if not L.delta:                                # площадные и небо — выборкой
            r1, r2 = r2_shift(seed, li)
            ar = ag = ab = br = bg = bb = 0.0
            hv = None
            if tst is not None and L.hard:             # мягкий источник — одним лучом к центру
                c = L.center_ray(wx, wy, wz, nx, ny, nz)
                hv = tst.visible(wx, wy, wz, gx, gy, gz, c[0], c[1], c[2], c[3], L,
                                 shadow_seed(seed, li, 0) if sto else 0)
            ns = L.samples
            for i in range(ns):
                smp = L.sample(wx, wy, wz, nx, ny, nz, (r1 + i * R2_A1) % 1.0, (r2 + i * R2_A2) % 1.0)
                if smp is None:
                    continue
                lx = smp[0]; ly = smp[1]; lz = smp[2]
                nl = nx * lx + ny * ly + nz * lz
                hx = vx + lx; hy = vy + ly; hz = vz + lz
                hl = math.sqrt(hx * hx + hy * hy + hz * hz)
                if nl <= 0.0 or hl == 0.0:
                    continue
                f = surf.eval_iso_parts(nl, nv, (nx * hx + ny * hy + nz * hz) / hl,
                                        (vx * hx + vy * hy + vz * hz) / hl)
                kr = smp[4] * nl; kg = smp[5] * nl; kb = smp[6] * nl
                if mis:                                # вес balance: n·p_л / (n·p_л + n·p_леп)
                    pl = L.pdf_dir(wx, wy, wz, nx, ny, nz, lx, ly, lz)
                    pb = surf.pdf(wo_l, (lx * tx_ + ly * ty_ + lz * tz_, lx * bx_ + ly * by_ + lz * bz_, nl))
                    if pl > 0.0:
                        q = pl / (pl + pb)
                        kr *= q; kg *= q; kb *= q
                if tst is not None:
                    w = (_LR * abs((f[0] + f[3]) * kr) + _LG * abs((f[1] + f[4]) * kg)
                         + _LB * abs((f[2] + f[5]) * kb))
                    swt += w
                    if not (hv if hv is not None else
                            tst.visible(wx, wy, wz, gx, gy, gz, lx, ly, lz, smp[3], L,
                                        shadow_seed(seed, li, i) if sto else 0)):
                        continue
                    svs += w
                ar += f[0] * kr; ag += f[1] * kg; ab += f[2] * kb
                br += f[3] * kr; bg += f[4] * kg; bb += f[5] * kb
            if mis:                                    # выборки лепестка (MIS, АРХ §5.3)
                q1, q2 = r2_shift(seed, li + _MIS_SALT)
                qc = hash32(seed, li + _MIS_SALT) / 4294967296.0
                for i in range(ns):
                    bs = surf.sample(wo_l, (q1 + i * R2_A1) % 1.0, (q2 + i * R2_A2) % 1.0, (qc + i * _PHI1) % 1.0)
                    if bs is None or bs[3] & DELTA:    # дельта — зеркальной частью (§5.2)
                        continue
                    wl = bs[0]
                    if wl[2] <= 0.0:                   # пропускание растр не видит
                        continue
                    lx = wl[0] * tx_ + wl[1] * bx_ + wl[2] * nx
                    ly = wl[0] * ty_ + wl[1] * by_ + wl[2] * ny
                    lz = wl[0] * tz_ + wl[1] * bz_ + wl[2] * nz
                    rad = L.radiance(wx, wy, wz, lx, ly, lz)
                    if rad is None:
                        continue
                    pl = L.pdf_dir(wx, wy, wz, nx, ny, nz, lx, ly, lz)
                    pb = bs[2]
                    nl = wl[2]
                    hx = vx + lx; hy = vy + ly; hz = vz + lz
                    hl = math.sqrt(hx * hx + hy * hy + hz * hz)
                    if hl == 0.0 or pb <= 0.0:
                        continue
                    f = surf.eval_iso_parts(nl, nv, (nx * hx + ny * hy + nz * hz) / hl,
                                            (vx * hx + vy * hy + vz * hz) / hl)
                    k = nl / (ns * (pl + pb))
                    kr = rad[0] * k; kg = rad[1] * k; kb = rad[2] * k
                    if tst is not None:
                        w = (_LR * abs((f[0] + f[3]) * kr) + _LG * abs((f[1] + f[4]) * kg)
                             + _LB * abs((f[2] + f[5]) * kb))
                        swt += w
                        if not (hv if hv is not None else
                                tst.visible(wx, wy, wz, gx, gy, gz, lx, ly, lz, rad[3], L,
                                            shadow_seed(seed, li, ns + 1 + i) if sto else 0)):
                            continue
                        svs += w
                    ar += f[0] * kr; ag += f[1] * kg; ab += f[2] * kb
                    br += f[3] * kr; bg += f[4] * kg; bb += f[5] * kb
            if mw is not None:                         # зеркальная часть видит источник (АРХ §5.2)
                rad = L.radiance(wx, wy, wz, rx, ry, rz)
                if rad is not None:
                    kr = mw[0] * rad[0]; kg = mw[1] * rad[1]; kb = mw[2] * rad[2]
                    vis = 1.0
                    if tst is not None:
                        w = _LR * abs(kr) + _LG * abs(kg) + _LB * abs(kb)
                        swt += w
                        if tst.visible(wx, wy, wz, gx, gy, gz, rx, ry, rz, rad[3], L,
                                       shadow_seed(seed, li, L.samples) if sto else 0):
                            svs += w
                        else:
                            vis = 0.0
                    br += kr * vis; bg += kg * vis; bb += kb * vis
            dr += ar; dg += ag; db += ab
            sr += br; sg += bg; sb += bb
            if nl_:
                per.append((ar + br, ag + bg, ab + bb))
            continue
        if L.kind == LK_DIR:
            lx = L.x; ly = L.y; lz = L.z; e = 1.0
            if L.beam_r2 != _INF:                      # цилиндр пучка вокруг оси узла
                ox = wx - L.ox; oy = wy - L.oy; oz = wz - L.oz
                t = ox * lx + oy * ly + oz * lz
                if ox * ox + oy * oy + oz * oz - t * t > L.beam_r2:
                    if nl_:
                        per.append(_Z3)
                    continue
        else:
            dx = L.x - wx; dy = L.y - wy; dz = L.z - wz
            d2 = dx * dx + dy * dy + dz * dz
            if d2 == 0.0:
                if nl_:
                    per.append(_Z3)
                continue
            il = 1.0 / math.sqrt(d2)
            lx = dx * il; ly = dy * il; lz = dz * il; e = 1.0 / d2
            if L.kind == LK_SPOT:
                cd = -(lx * L.ax + ly * L.ay + lz * L.az)
                if cd <= L.cos_outer:
                    if nl_:
                        per.append(_Z3)
                    continue
                if L.inv_soft > 0.0:
                    t = (cd - L.cos_outer) * L.inv_soft
                    if t < 1.0:
                        e *= t * t
        nl = nx * lx + ny * ly + nz * lz
        hx = vx + lx; hy = vy + ly; hz = vz + lz
        hl = math.sqrt(hx * hx + hy * hy + hz * hz)
        if nl <= 0.0 or hl == 0.0:
            if nl_:
                per.append(_Z3)
            continue
        f = surf.eval_iso_parts(nl, nv, (nx * hx + ny * hy + nz * hz) / hl,
                                (vx * hx + vy * hy + vz * hz) / hl)
        k = e * nl
        if tst is not None:                            # видимость дельта-источника
            if L.kind != LK_DIR:
                vis = 1.0 if tst.visible(wx, wy, wz, gx, gy, gz, lx, ly, lz, 1.0 / il, L,
                                         shadow_seed(seed, li, 0) if sto else 0) else 0.0
            elif L.spread > 0.0 and not L.hard:        # диск солнца — доля видимых направлений
                r1, r2 = r2_shift(seed, li)
                hit_n = 0
                for i in range(L.samples):
                    sx_, sy_, sz_ = L.spread_dir((r1 + i * R2_A1) % 1.0, (r2 + i * R2_A2) % 1.0)
                    if tst.visible(wx, wy, wz, gx, gy, gz, sx_, sy_, sz_, _INF, L,
                                   shadow_seed(seed, li, i) if sto else 0):
                        hit_n += 1
                vis = hit_n / float(L.samples)
            else:
                vis = 1.0 if tst.visible(wx, wy, wz, gx, gy, gz, lx, ly, lz, _INF, L,
                                         shadow_seed(seed, li, 0) if sto else 0) else 0.0
            w = (_LR * abs((f[0] + f[3]) * L.r) + _LG * abs((f[1] + f[4]) * L.g)
                 + _LB * abs((f[2] + f[5]) * L.b)) * abs(k)
            swt += w
            svs += w * vis
            if vis != 1.0:
                k *= vis
        kr = L.r * k; kg = L.g * k; kb = L.b * k
        ar = f[0] * kr; ag = f[1] * kg; ab = f[2] * kb
        br = f[3] * kr; bg = f[4] * kg; bb = f[5] * kb
        dr += ar; dg += ag; db += ab
        sr += br; sg += bg; sb += bb
        if nl_:
            per.append((ar + br, ag + bg, ab + bb))
    er, eg, eb = pkg.env                  # средняя яркость окружения, RGB (АРХ §22.6, §7.4)
    # окружение участвует при НЕНУЛЕВОЙ средней (отрицательная — пасхалка, АРХ_СВЕТ_КАМЕРЫ §2)
    alb = surf.albedo_mu(nv) if (er != 0.0 or eg != 0.0 or eb != 0.0 or layout.want_albedo) else _Z3
    ch = pkg.envchain
    if ch is None or (er == 0.0 and eg == 0.0 and eb == 0.0):
        ar = er * alb[0]; ag = eg * alb[1]; ab = eb * alb[2]
    else:
        # направленное окружение (АРХ_ОКРУЖЕНИЕ §4, §9): части альбедо по лепесткам — рассеянная видит
        # уровень r = 1.0 по нормали (нормированная облучённость E/π: ламбертов интеграл, не приближение),
        # отражающая — цепочку своей шероховатости по отражённому взгляду
        k2 = 2.0 * nv
        rd = (k2 * nx - vx, k2 * ny - vy, k2 * nz - vz)
        ar = ag = ab = 0.0
        Ld = None
        for rough, p in surf.env_parts(nv):
            if rough is None:
                if Ld is None:
                    Ld = ch.sample((nx, ny, nz), 1.0)
                ar += Ld[0] * p[0]; ag += Ld[1] * p[1]; ab += Ld[2] * p[2]
            else:
                L = ch.sample(rd, rough)
                ar += L[0] * p[0]; ag += L[1] * p[1]; ab += L[2] * p[2]
    if surf.flags & TRANSMIT and not boundary(pkg.glass, surf):
        # стекло в растре (АРХ_РЕНДЕРЕРЫ §5.1): фрагмент существует с вероятностью p (Cutout) —
        # выживший несёт свет / p, несмещённо; p — по геометрической нормали и лучу камеры
        p = presence(surf, abs(gx * vx + gy * vy + gz * vz))
        if 0.0 < p < 1.0:
            k = 1.0 / p
            dr *= k; dg *= k; db *= k; sr *= k; sg *= k; sb *= k; ar *= k; ag *= k; ab *= k
            if nl_:
                per = [(q[0] * k, q[1] * k, q[2] * k) for q in per]
    sh = svs / swt if swt > 0.0 else 1.0
    if res.matte:
        # Matte/Shadow (АРХ_РЕНДЕРЕРЫ §6а.1): диффуза и излучения нет; блики — отражённая часть ×
        # matte_reflect (прямая — в specular, окружения — в environment); альфа-слот — доля тени в
        # кадр, matte.shadow — доля тени всегда; по лампам — ноль
        a_raw = (1.0 - sh) if res.matte_shadows else 0.0
        k = res.matte_reflect
        return layout.pack(0.0, 0.0, 0.0, sr * k, sg * k, sb * k, ar * k, ag * k, ab * k, 0.0, 0.0, 0.0,
                           a_raw if res.matte_shadow_alpha else 0.0, alb, [_Z3] * nl_ if nl_ else per, sh,
                           a_raw)
    return layout.pack(dr, dg, db, sr, sg, sb, ar, ag, ab,
                       em[0], em[1], em[2], alpha, alb, per, sh)


class _Sample:
    """Контекст сэмпла для пишущих функций элементов (переиспользуется в тайле); `res` — выходы
    материала matte-сэмпла (АРХ_РЕНДЕРЕРЫ §6а.1)."""
    __slots__ = ("hit", "tri", "depth", "vec", "res", "seed")


class _MissSample:
    """Контекст сэмпла-промаха: фон (display RGBA) и видимое окружение (scene RGB), АРХ §22.6."""
    __slots__ = ("bg", "env", "explicit_bg")


def _rgba(v):
    """Значение поля фона → RGBA (серый — на три канала, без альфы — непрозрачный)."""
    if not isinstance(v, (tuple, list)):
        v = (v,)
    if len(v) == 1:
        return (v[0], v[0], v[0], 1.0)
    if len(v) == 2:
        return (v[0], v[0], v[0], v[1])
    if len(v) == 3:
        return (v[0], v[1], v[2], 1.0)
    return (v[0], v[1], v[2], v[3])


def _rgb3(v):
    if not isinstance(v, (tuple, list)):
        return (v, v, v)
    return (v[0], v[0], v[0]) if len(v) < 3 else (v[0], v[1], v[2])


# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: tile {
# ⛔ «НЕ ЛЕЗЬ СЮДА СВОИМИ ПОТНЫМИ РУЧОНКАМИ — НЕ ЛОМАЙ РАСПАРАЛЛЕЛИВАНИЕ, ЗДЕСЬ ВСЁ
# ⛔ СДЕЛАНО ПО УМУ.» Почему так и почему нельзя иначе — ПАРАЛЛЕЛЬ_НЕ_ЛОМАТЬ.md §5 `tile`.
# ⛔ Любая правка ниже валит стенд (tools/check_parallel_guard.py), пока не принята явно:
# ⛔ --accept tile --why "почему параллель цела".
# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
class RenderJob:
    """Задание растрового рендера (АРХ §1, §21): пакет, размеры кадра, число сэмплов на ось,
    запрос элементов и ЯДРО попадания `kernel(job, TileSamples, h) → (tri, b1, b2, depth)` —
    функция уровня модуля (воркеру передаётся по ссылке). `shadow` — видимость ламп
    (`render.trace.ShadowTest`, None — без теней); `view` — кадр камеры в пространстве СЭМПЛОВ
    (`ScreenFrame` или `NonlinearFrame`: первичный луч, след сэмпла, промахи). Наследники добавляют
    данные ядра."""
    __slots__ = ("pkg", "width", "height", "samples", "request", "kernel", "tile", "overlay", "shadow",
                 "view")

    def prepare(self, h, tile, runner=None):
        """Подготовка ядра ОДИН раз на рендер, до раздачи тайлов (размер тайла уже известен):
        работа O(треугольников) — фазами раннера (АРХ §21.4), результат — плоскости раннера:
        тайлы читают их по ссылке на общую память."""
        self.tile = tile

    def tile_cost(self, rect):
        """ЧЕСТНАЯ цена тайла в серотонине (§11.5): строки сэмплов (ядро, проход элементов,
        сведение) + корзины ядра и оверлеев. По ней — аванс главного и предохранитель воркера."""
        S = self.samples
        rows = (rect[3] - rect[1]) * S
        TW = (rect[2] - rect[0]) * S
        c = rows * (6.0 + TW / 32.0) + 16.0
        # выборки площадных ламп и неба и лучи AO — тот же вес, что списывает проход тайла
        # (АРХ_СВЕТ_КАМЕРЫ §8, АРХ_ПОСТПРОЦЕСС §9)
        lc = light_sample_cost(self.pkg.lights)
        integrator = getattr(self, "integrator", None)
        if integrator is not None:
            lc = integrator.work(lc)
        c += rows * TW * (lc + ao_sample_cost(self.pkg)) / 128.0
        ov = self.overlay
        if ov is not None:
            c += ov.tile_cost(rect)
        return c + self.hit_cost(rect)

    def hit_cost(self, rect):
        """Цена ядра сверх строк (наследник: корзина треугольников тайла)."""
        return 0.0

    @property
    def pv(self):
        return self.pkg.pv

    @property
    def cam_pos(self):
        return self.pkg.cam_vec


def _render_tile(job, fb, phase, rect, h):
    """ФУНКЦИЯ ТАЙЛА ДЛЯ ВСЕХ РАСТРОВЫХ РЕНДЕРЕРОВ (пул и однопроцессный путь, АРХ §21.1 п.6):
    ядро рендерера → буфер видимости сэмплов → общий проход элементов → сведение в кадр.
    Буферы тайла — транзитная память: заряжены и отпущены в скоупе тайла."""
    ts = TileSamples(rect, job.samples)
    with h.scope():
        vis = job.kernel(job, ts, h)
        _shade_samples(fb, job, vis, ts, h)
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: tile }


def _no_visibility(job, ts, h):
    """Ядро «мешей нет» (mesh_pass="off", каркас): ни одного попадания — тайлы рисуют только
    оверлеи."""
    return _vis_buffers(h, ts)


def _vis_buffers(h, ts):
    """Буфер видимости сэмплов тайла: треугольник (−1 — промах), b1, b2, глубина (inf)."""
    n = ts.n
    return (h.alloc_array("i", n, -1), h.alloc_array("f", n, 0.0), h.alloc_array("f", n, 0.0),
            h.alloc_array("f", n, _INF))


def _shade_samples(fb, job, vis, ts, h):
    """
    Общий проход тайла (одинаковый для всех рендереров): на каждый попавший сэмпл — пишущие
    функции запрошенных элементов; вектор света материала — с частотой `freq` ("phong" — в
    сэмпле; "gouraud" — в вершинах треугольника, интерполяция барицентриками сэмпла; "flat" —
    раз на треугольник, в центре); затем сведение сэмплов в пиксели кадра по фильтрам элементов.
    """
    pkg = job.pkg; req = job.request
    vis_tri, vis_b1, vis_b2, vis_d = vis
    els = req.sampled
    writers = req.writers(pkg)
    comps = [e.comps for e in els]
    layout = req.layout; freq = req.freq
    need_mat = req.need_material
    rehit = req.need_hit and not (need_mat and freq == "phong")
    with h.scope():
        stores = [e.filter.new_store(h, e, ts.n) for e in els]
        work = [w for w in zip(writers, comps, stores) if w[0] is not None]
        mtwork = [w for w in zip(req.matte_writers(pkg), comps, stores) if w[0] is not None]
        S = job.samples
        hit = Hit(pkg, job.view)                       # кадр камеры — в сэмплах (АРХ_СВЕТ_КАМЕРЫ §4.1)
        cover = None if job.view.linear else job.view.covers   # нелинейная: точки вне кадра
        sc = _Sample()
        sc.hit = hit
        if need_mat:
            for cm in pkg.materials:
                cm.bind(h)
            for L in pkg.lights:                       # поля неба — существо процесса тайла
                L.bind(h)
        mats = pkg.materials; tmat = pkg.tri_mat
        per_tri = {}
        TW = ts.TW
        # промахи (АРХ §22.6): поле фона и видимое окружение — тем же графом над точкой-промахом
        prog = pkg.miss
        mwork = None
        if prog is not None:
            mwork = [(w, c, st) for w, c, st in zip(req.miss_writers(pkg), comps, stores)
                     if w is not None]
        if mwork:
            prog.bind(h)
            miss = Miss(hit.frame, pkg.axes)
            ms = _MissSample()
            ms.explicit_bg = prog.explicit_bg
            bgf = prog.background; envf = prog.environment
            mx0 = ts.x0 * S + 0.5; my0 = ts.y0 * S + 0.5
        # выборочные лампы (площадные, небо): работа сэмпла ×(1 + выборок); зерно — от ТОЧКИ
        # затенения, не от тайла (АРХ_СВЕТ_КАМЕРЫ §2.1): phong — глобальные координаты сэмпла,
        # flat/gouraud — (треугольник, вершина): кэш на треугольник не зависит от раскладки
        lc = light_sample_cost(pkg.lights) if need_mat else 0
        # интегратор задания (АРХ_РЕНДЕРЕРЫ §2.1): у паттрейса — путь, иначе растровый; работа
        # сэмпла — его же мерой (та же, что у честной цены тайла `hit_cost` задания)
        integ = getattr(job, "integrator", None)
        lv = _light_vector
        if integ is not None:
            lv = integ
            if need_mat:
                integ.bind(h)
                lc = integ.work(lc)
        occ = job.shadow                               # видимость ламп (тени) — None: без теней
        aot = pkg.ao is not None and any(e.name == "ao" for e in els)
        if aot:
            lc += ao_sample_cost(pkg)
        # зерно точки — и для лучей тени сквозь BLEND (АРХ_РЕНДЕРЕРЫ §6.1)
        sd = lc or (occ is not None and occ.stochastic)
        gx0 = ts.x0 * S; gy0 = ts.y0 * S
        for row in range(ts.th * ts.s):
            h.stress()
            h.stress_amount(TW * (1 + lc) / 128.0)     # §22: батч по строке сэмплов тайла
            for k in range(row * TW, (row + 1) * TW):
                tri = vis_tri[k]
                if tri < 0:
                    if mwork:
                        if cover is not None and not cover(mx0 + (k - row * TW), my0 + row):
                            continue                   # вне круга рыбьего глаза — фон `clear`
                        miss.set(mx0 + (k - row * TW), my0 + row)
                        ms.bg = _rgba(bgf.evaluate(miss)) if bgf is not None else None
                        ms.env = _rgb3(envf.evaluate(miss)) if envf is not None else None
                        for wr, c, st in mwork:
                            wr(st, k * c, ms)
                    continue
                b1 = vis_b1[k]; b2 = vis_b2[k]
                sc.tri = tri; sc.depth = vis_d[k]
                if aot:                                    # лучи AO — зерно сэмпла (АРХ_ПОСТПРОЦЕСС §5)
                    sc.seed = sample_seed(pkg, gx0 + k - row * TW, gy0 + row)
                if need_mat:
                    cm = mats[tmat[tri]]
                    if freq == "phong":
                        seed = sample_seed(pkg, gx0 + k - row * TW, gy0 + row) if sd else 0
                        res = cm.evaluate(hit.set(tri, b1, b2))
                        sc.vec = lv(hit, res, pkg, layout, seed, occ)
                    else:
                        got = per_tri.get(tri)
                        if got is None:
                            if freq == "flat":
                                res = cm.evaluate(hit.set(tri, 1.0 / 3.0, 1.0 / 3.0))
                                got = (lv(hit, res, pkg, layout, pass_seed(pkg, hash32(tri, _FLAT_SEED)) if sd else 0, occ),
                                       res)
                            else:
                                vs = []
                                for j, (u, v) in enumerate(((0.0, 0.0), (1.0, 0.0), (0.0, 1.0))):
                                    res = cm.evaluate(hit.set(tri, u, v))
                                    vs.append(lv(hit, res, pkg, layout, pass_seed(pkg, hash32(tri, _FLAT_SEED + j)) if sd else 0,
                                                    occ))
                                got = (vs, res)
                            per_tri[tri] = got
                        res = got[1]
                        if freq == "flat":
                            sc.vec = got[0]
                        else:
                            w0 = 1.0 - b1 - b2
                            c0, c1, c2 = got[0]
                            sc.vec = [w0 * p + b1 * q + b2 * r for p, q, r in zip(c0, c1, c2)]
                    if res.matte:
                        # Matte/Shadow (АРХ_РЕНДЕРЕРЫ §6а.1): сперва промах в этой точке (фон,
                        # окружение), потом пишущие matte — поверх; данные — как у попадания
                        sc.res = res
                        if mwork:
                            miss.set(mx0 + (k - row * TW), my0 + row)
                            ms.bg = _rgba(bgf.evaluate(miss)) if bgf is not None else None
                            ms.env = _rgb3(envf.evaluate(miss)) if envf is not None else None
                            for wr, c, st in mwork:
                                wr(st, k * c, ms)
                        if rehit:
                            hit.set(tri, b1, b2)
                        for wr, c, st in mtwork:
                            wr(st, k * c, sc)
                        continue
                if rehit:
                    hit.set(tri, b1, b2)
                for wr, c, st in work:
                    wr(st, k * c, sc)
        ov = job.overlay
        if ov is not None:                             # оверлеи — в сэмплах, до сведения (АРХ §12)
            by = {e.name: st for e, st in zip(els, stores)}
            draw_overlays(ov, ts, {t: by[t] for t in ov.targets}, by["depth"], h)
        for e, st in zip(els, stores):
            e.filter.resolve(e, st, vis_tri, ts, fb)
        resolve_derived(req, pkg, ts, fb, h)


def _check_pass(shading, mesh_pass, edges, image_edges):
    """Проверка параметров растрового рендера ДО работы (общая для сканлайна и рейкаста)."""
    if shading not in ("flat", "gouraud", "phong"):
        raise MalformedError("shading: flat|gouraud|phong")
    if mesh_pass not in ("shaded", "depth", "off"):
        raise MalformedError("mesh_pass: shaded|depth|off")
    if edges is not None and edges not in ("all", "hard", "silhouette", "feature"):
        raise MalformedError("edges: all|hard|silhouette|feature (or None)")
    if image_edges is not None and image_edges not in ("depth", "depth+normal"):
        raise MalformedError("image_edges: depth|depth+normal (or None)")


# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: mesh-pass {
# ⛔ «НЕ ЛЕЗЬ СЮДА СВОИМИ ПОТНЫМИ РУЧОНКАМИ — НЕ ЛОМАЙ РАСПАРАЛЛЕЛИВАНИЕ, ЗДЕСЬ ВСЁ
# ⛔ СДЕЛАНО ПО УМУ.» Почему так и почему нельзя иначе — ПАРАЛЛЕЛЬ_НЕ_ЛОМАТЬ.md §5 `mesh-pass`.
# ⛔ Любая правка ниже валит стенд (tools/check_parallel_guard.py), пока не принята явно:
# ⛔ --accept mesh-pass --why "почему параллель цела".
# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def _mesh_pass(h, job, runner, mesh_pass, width, height, background, tile, want_normal, elements,
               exposure, ev100, tonemap, luma, freq, post=(), overlays=(), scene=None,
               camera_node=None, progress=None):
    """
    ПРОХОД МЕШЕЙ И ОВЕРЛЕЕВ — общий для растровых рендереров (АРХ §10, §12, §21): запрос
    элементов (depth — всегда; color — всегда, при mesh_pass="depth" — без записи мешей;
    normal — по запросу; `elements`; входы цепочки; слои оверлеев), разрешённый против пакета ДО
    работы; план цепочки `post` (постпроцессоры генераторов — первыми; плоскости выходов — в том
    же кадре); кадр — раннером (страх до подготовки ядра); подготовка ядра и оверлеев; тайлы —
    одна функция `_render_tile`. mesh_pass="off" — ядро без попаданий, тайлы рисуют оверлеи.
    `progress` — `ProgressWatch` (ТЗ_ПРОГРЕСС): наблюдатель готовых тайлов этого прохода, в главном.
    → (кадр — возможно ещё на общей памяти, план цепочки).
    """
    check_tonemap(tonemap)
    ex = resolve_exposure(exposure, ev100)
    names = ["depth", "color"]
    if want_normal:
        names.append("normal")
    names.extend(elements)
    chain = [pp for g in overlays for pp in g.post()] + list(post)
    for g in overlays:
        names.extend(n for n in g.layers() if n not in names)
    for pp in chain:                               # входы цепочки — тоже элементы рендера
        for n in pp.inputs():
            if n not in names and _is_element_name(n, job.pkg):
                names.append(n)
    req = Request(names, job.pkg, background, ex, tonemap, luma, freq, h=h,
                  passive=("color",) if mesh_pass == "depth" else ())
    job.request = req
    if mesh_pass == "off":
        job.kernel = _no_visibility
    els = {e.name: e for e in req.elements}
    plan = plan_chain(chain, els, width * height, h=h)
    planes = req.planes(width * height) + plan.planes
    fb = runner.frame(h, width, height, background, planes, job.samples)
    fb.elements = els
    fb.context = MarkupContext(job.pkg, scene)        # только в главном (АРХ §21.4 п.8)
    try:
        job.prepare(h, tile, runner)               # подготовка ядра — после страха за кадр
        job.overlay = (prepare_overlays(overlays, scene, camera_node, job.pkg.pv, width, height,
                                        job.samples, tile, h, runner) if overlays else None)
        if mesh_pass != "off" or job.overlay is not None:
            tiles = list(_tiles(width, height, tile))
            fb, _ = runner.run(h, _render_tile, job, tiles, fb,
                               on_tile=progress.bind(h, fb, tiles, tile) if progress is not None else None)
    except BaseException:
        fb.close_shm()
        raise
    return fb, plan
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: mesh-pass }


def _is_element_name(name, pkg):
    """Имя — элемент рендера (а не выход звена цепочки)?"""
    try:
        element(name, pkg.columns, pkg.light_names)
        return True
    except UnsupportedError:
        return False


def _stage(h, runner, fb, plan, rsm, tile):
    """Ступень графа (АРХ_ПОСТПРОЦЕСС §1.1): кадр новой сетки — все буферы текущей ступени
    пересчитаны своим правилом (`post_output.rule_of`), исходные плоскости — копией в кадре ступени
    (тайлы читают их по общей памяти); план остатка графа — на новой сетке. → (кадр, план)."""
    sw, sh = fb.width, fb.height
    dw, dh = rsm.size_for(sw, sh)
    h.bits_cost(dw, 30); h.bits_cost(dh, 30)
    h.stress()
    h.stress_amount(dw * dh / 256.0)                   # площадь ступени — до её кадра (§9)
    cur = {n: n for n in fb.elements}
    cur.update(plan.final)
    els = {n: plan.elements.get(n) or fb.elements[n] for n in cur}
    sub = plan_chain(plan.rest[1:], els, dw * dh, h=h)       # rest[0] — сама ступень
    specs = []
    items = []
    for n, el in els.items():
        meth, pm, cl = rule_of(el, rsm.method)
        specs.extend(el.planes(dw * dh))
        pn = cur[n]
        topn = el.filter.name == "topn"
        for suf in (("#id", "#w") if topn else ("",)):
            src = fb.planes[pn + suf]
            tc = getattr(src, "typecode", None) or src.format   # массив или memoryview общей памяти
            specs.append(("≈" + n + suf, tc, len(src), (0,)))
        items.append((n, "≈" + n, el.comps, meth, pm, cl, topn))
    fb2 = runner.frame(h, dw, dh, (0.0, 0.0, 0.0, 0.0), specs + sub.planes)
    try:
        for n, el in els.items():
            pn = cur[n]
            for suf in (("#id", "#w") if el.filter.name == "topn" else ("",)):
                fb2.planes["≈" + n + suf][:] = fb.planes[pn + suf]
        fb2.elements = dict(els)
        fb2.context = fb.context
        job = _ResampleJob()
        job.items = items; job.sw = sw; job.sh = sh; job.dw = dw; job.dh = dh
        fb2, _ = runner.run(h, _resample_tile, job, list(_tiles(dw, dh, tile)), fb2)
        fb2 = run_chain(runner, h, fb2, sub, list(_tiles(dw, dh, tile)))
    except BaseException:
        fb2.close_shm()
        raise
    fb.close_shm()
    return fb2, sub


def _texts(plan):
    """Тексты звеньев ступени (ASCII, АРХ_ПОСТПРОЦЕСС §3.2) — GLOBAL-звенья исполнились в главном."""
    return [st.pp.text for ph in plan.phases for st in ph.steps if getattr(st.pp, "text", None) is not None]


def _notes(plan):
    """Отчёты звеньев ступени (АРХ_ПОСТПРОЦЕСС §2.6): `note` звено выставляет в главном (свёртка,
    GLOBAL)."""
    return [dict(st.pp.note) for ph in plan.phases for st in ph.steps if getattr(st.pp, "note", None)]


def _post_pass(h, runner, fb, plan, width, height, tile):
    """Цепочка постпроцессоров (АРХ §11.1а) тем же раннером; ступени (АРХ_ПОСТПРОЦЕСС §1.1) — новые
    кадры своей сетки; итоговые имена выходов → плоскости последних версий. → кадр в памяти
    процесса."""
    texts = []
    notes = []
    try:
        fb = run_chain(runner, h, fb, plan, list(_tiles(width, height, tile)))
        texts.extend(_texts(plan)); notes.extend(_notes(plan))
        while plan.rest:
            fb, plan = _stage(h, runner, fb, plan, plan.rest[0], tile)
            texts.extend(_texts(plan)); notes.extend(_notes(plan))
        fb = runner.finish(fb)
        plan.texts = texts
        plan.notes = notes
    except BaseException:
        fb.close_shm()
        raise
    fb.chain = plan
    # версии буферов (АРХ_ПОСТПРОЦЕСС §1): «имя~0» — исходная плоскость имени, перекрытая звеном;
    # «имя~k» — k-я версия; отдаются по `keep=` (Renderer.render)
    vers = {}
    for pname, el in plan.versions.items():
        if "~" in pname and el.filter.name != "topn":
            vers[pname] = el
    for name, pname in plan.final.items():
        if pname != name and name in fb.planes:
            old = fb.elements.get(name) or plan.versions.get(name)
            if old is not None and old.filter.name != "topn":
                fb.planes[name + "~0"] = fb.planes[name]
                vers[name + "~0"] = old
    plan.kept = vers                                   # кадр несёт план: fb.chain
    for name, pname in plan.final.items():
        el = plan.elements[name]
        fb.elements[name] = el
        if pname != name:
            fb.planes[name] = fb.planes[pname]
    fb._alias()
    return fb
