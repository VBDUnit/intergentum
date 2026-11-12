# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""materials.lobes — лепестки рассеяния и их стопка (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §7).

ЕДИНСТВЕННОЕ определение модели отражения библиотеки. Растр, рейкаст и будущий паттрейс считают
одни и те же лепестки; рендерер не знает их типов — только интерфейс:

    eval(wo, wi)            → f, RGB (1/ср)
    eval_iso(nl, nv, nh, vh) → то же по косинусам (быстрый путь изотропных лепестков)
    sample(wo, u1, u2, uc)  → (wi, вес = f·|cos|/pdf, pdf, флаги события, η) или None
    pdf(wo, wi)             → плотность выборки по телесному углу
    albedo(wo)              → ∫ f·|cos| dω (направленное альбедо)
    hemi_albedo()           → 2∫ albedo(μ)·μ dμ (среднее по полусфере)
    flags, label, key()

Все направления — в локальном базисе точки (нормаль = +z), единичные, ОТ точки (wo — к
наблюдателю, wi — к источнику). Что делать с изнанкой (wo·n < 0), решает материал, не лепесток.

Формулы (математика из статей, реализация своя): GGX — Уолтер и др. 2007; маскирование Смита
height-correlated — Хайц 2014; выборка видимых нормалей — Хайц 2018; компенсация многократного
рассеяния — Кулла и Конти 2017; связь слоёв по альбедо — АРХ §7.2.
"""
import math

from ..core.errors import MalformedError, AbstractMethodError
from ..core.limits import _builder_h
from . import _lobe_tables as _CONST

REFLECT = 1
TRANSMIT = 2
DIFFUSE = 4
GLOSSY = 8
DELTA = 16

_INV_PI = 1.0 / math.pi
_TWO_PI = 2.0 * math.pi
_F0_DIELECTRIC = 0.04

#: узлы по μ = cos θ для таблиц (середины ячеек, интерполяция линейная)
_MU_NODES = 32
#: стратификация интегралов таблиц GGX на узел μ (N×N образцов)
_STRATA = 32
#: стратификация матрицы переноса нижнего слоя на узел (N×N × 2 значения uc)
_LAYER_STRATA = 16
#: узлы сетки шероховатости для таблиц GGX (интерполяция между соседними, узлы — лениво)
_R_NODES = 128
_TABLE_WORK = _MU_NODES * _STRATA * _STRATA
_LAYER_WORK = _MU_NODES * _LAYER_STRATA * _LAYER_STRATA * 2


def _mu_node(k):
    return (k + 0.5) / _MU_NODES


def _interp(tab, mu):
    x = mu * _MU_NODES - 0.5
    if x <= 0.0:
        return tab[0]
    last = _MU_NODES - 1
    if x >= last:
        return tab[last]
    i = int(x)
    return tab[i] + (tab[i + 1] - tab[i]) * (x - i)


def _iw(mu):
    """Индекс и вес линейной интерполяции по узлам μ (те же правила, что `_interp`)."""
    x = mu * _MU_NODES - 0.5
    if x <= 0.0:
        return 0, 0.0
    last = _MU_NODES - 1
    if x >= last:
        return last - 1, 1.0
    i = int(x)
    return i, x - i


def _cos_avg(tab):
    """2∫ t(μ)·μ dμ — средняя точка по узлам."""
    return 2.0 * sum(tab[k] * _mu_node(k) for k in range(_MU_NODES)) / _MU_NODES


def _smith_lambda(mu, a2):
    return 0.5 * (-1.0 + math.sqrt(1.0 + a2 * (1.0 - mu * mu) / (mu * mu)))


def _k_ms(f0, e1bar):
    """Доля многократного рассеяния, которую оставляет Френель: F̄²Ē₁ / (1 − F̄(1 − Ē₁))."""
    fa = (20.0 * f0 + 1.0) / 21.0
    return fa * fa * e1bar / (1.0 - fa * (1.0 - e1bar))


def _vndf_sample(wo, ag, u1, u2):
    """Нормаль микрограни по распределению ВИДИМЫХ нормалей GGX (изотропный α = ag)."""
    vx = ag * wo[0]; vy = ag * wo[1]; vz = wo[2]
    vl = math.sqrt(vx * vx + vy * vy + vz * vz)
    vx /= vl; vy /= vl; vz /= vl
    lensq = vx * vx + vy * vy
    if lensq > 0.0:
        il = 1.0 / math.sqrt(lensq)
        t1x = -vy * il; t1y = vx * il; t1z = 0.0
    else:
        t1x = 1.0; t1y = 0.0; t1z = 0.0
    t2x = vy * t1z - vz * t1y; t2y = vz * t1x - vx * t1z; t2z = vx * t1y - vy * t1x
    r = math.sqrt(u1)
    ph = _TWO_PI * u2
    p1 = r * math.cos(ph); p2 = r * math.sin(ph)
    s = 0.5 * (1.0 + vz)
    p2 = (1.0 - s) * math.sqrt(max(0.0, 1.0 - p1 * p1)) + s * p2
    p3 = math.sqrt(max(0.0, 1.0 - p1 * p1 - p2 * p2))
    nx = p1 * t1x + p2 * t2x + p3 * vx
    ny = p1 * t1y + p2 * t2y + p3 * vy
    nz = p1 * t1z + p2 * t2z + p3 * vz
    ex = ag * nx; ey = ag * ny; ez = nz if nz > 0.0 else 0.0
    el = math.sqrt(ex * ex + ey * ey + ez * ez)
    if el == 0.0:
        return None
    return (ex / el, ey / el, ez / el)


def _spec_tables(a2):
    """(S0[], S1[]) по узлам μ: S0 = ∫ D·V·cos dω, S1 = ∫ (1−v·h)⁵·D·V·cos dω. Альбедо GGX при
    любом F0 (Шлик линеен по F0) = F0·S0 + (1 − F0)·S1. Выборка видимых нормалей: подынтегральное
    G2/G1 ∈ [0, 1] ограничено, стратифицированная сетка сходится. α = 0 — аналитический предел."""
    s0 = []; s1 = []
    n = _STRATA
    inv = 1.0 / (n * n)
    ag = math.sqrt(a2) if a2 > 0.0 else 0.0
    for k in range(_MU_NODES):
        mu = _mu_node(k)
        if a2 <= 0.0:
            s0.append(1.0); s1.append((1.0 - mu) ** 5)
            continue
        wo = (math.sqrt(1.0 - mu * mu), 0.0, mu)
        lv = _smith_lambda(mu, a2)
        acc0 = 0.0; acc1 = 0.0
        for i in range(n):
            for j in range(n):
                hm = _vndf_sample(wo, ag, (i + 0.5) / n, (j + 0.5) / n)
                if hm is None:
                    continue
                vh = wo[0] * hm[0] + wo[2] * hm[2]
                lz = 2.0 * vh * hm[2] - mu
                if lz <= 0.0:
                    continue
                w = (1.0 + lv) / (1.0 + lv + _smith_lambda(lz, a2))
                t = 1.0 - vh
                acc0 += w
                acc1 += w * (t * t) * (t * t) * t
        s0.append(acc0 * inv); s1.append(acc1 * inv)
    return s0, s1


class EnvTables:
    """
    Кеш таблиц ОДНОГО процесса (живёт в его объекте, не в модуле — правило 9): таблицы GGX по α²
    и интегралы связи слоёв по ключам лепестков. Каждая новая таблица — пол + вес ДО интегрирования
    (§5, §22) + упорство по их числу (§10: типично 1–10 разных шероховатостей, тяжело-честно ~100,
    ×10 → ~1000 — экспонента 1.004^k почти ноль до сотен, кусает к ~1000, гасит ≈1800).
    """
    __slots__ = ("ggx", "transfer", "cores")

    #: ядер слоя в кеше (вытеснение старейшего): постоянная память при любой текстуре
    #: шероховатости; типично ядро одно на материал
    CORES = 256

    def __init__(self):
        self.ggx = {}          # номер узла шероховатости → (S0[], S1[])
        self.transfer = {}     # ключ формы нижнего лепестка → матрица переноса W
        self.cores = {}        # (ключ верха, ключ формы низа) → ядро слоя (T, W·T, альбедо верха)
        # постоянные таблицы (tools/gen_lobe_tables.py — из ЭТИХ ЖЕ функций; гейт сверяет): кеш
        # процесса предзаполнен ими. Параметры генерации не совпали — считаем сами, как прежде.
        if self._const_ok():
            w = Diffuse((1.0, 1.0, 1.0))
            self.transfer[w.key()] = [[(x, x, x) for x in row] for row in _CONST.DIFFUSE_TRANSFER]

    # ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    # ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: pickle-envtables {
    # ⛔ «НЕ ЛЕЗЬ СЮДА СВОИМИ ПОТНЫМИ РУЧОНКАМИ — НЕ ЛОМАЙ РАСПАРАЛЛЕЛИВАНИЕ, ЗДЕСЬ ВСЁ
    # ⛔ СДЕЛАНО ПО УМУ.» Почему так и почему нельзя иначе — ПАРАЛЛЕЛЬ_НЕ_ЛОМАТЬ.md §5 `pickle-envtables`.
    # ⛔ Любая правка ниже валит стенд (tools/check_parallel_guard.py), пока не принята явно:
    # ⛔ --accept pickle-envtables --why "почему параллель цела".
    # ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    def __getstate__(self):
        """Передача воркеру рендера (АРХ §21): таблицы из постоянного модуля не сериализуются —
        у воркера тот же модуль; уходит только то, что этот процесс досчитал сам."""
        if not self._const_ok():
            return (self.ggx, self.transfer)
        w = Diffuse((1.0, 1.0, 1.0)).key()
        ggx = {k: t for k, t in self.ggx.items() if t[0] is not _CONST.GGX_S0[k]}
        tr = {k: m for k, m in self.transfer.items() if k != w}
        return (ggx, tr)

    def __setstate__(self, state):
        self.__init__()
        ggx, tr = state
        self.ggx.update(ggx)
        self.transfer.update(tr)
    # ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: pickle-envtables }

    @staticmethod
    def _const_ok():
        return (_CONST.MU_NODES == _MU_NODES and _CONST.R_NODES == _R_NODES
                and _CONST.STRATA == _STRATA and _CONST.LAYER_STRATA == _LAYER_STRATA)

    def _fear(self, h, work):
        h.stress()
        h.stress_amount(work / 256.0)
        h.stress_amount(work / 256.0 * (1.004 ** (len(self.ggx) + len(self.transfer)) - 1.0))

    def _node(self, k, h):
        t = self.ggx.get(k)
        if t is None and self._const_ok():
            t = (_CONST.GGX_S0[k], _CONST.GGX_S1[k])        # постоянная таблица — работы нет
            self.ggx[k] = t
        if t is None:
            self._fear(h, _TABLE_WORK)
            r = k / float(_R_NODES - 1)
            a = r * r
            t = _spec_tables(a * a)
            self.ggx[k] = t
        return t

    def ggx_tables(self, roughness, h):
        """(S0[], S1[]) для шероховатости — линейно между соседними узлами сетки (узлы лениво).
        Шероховатость из текстуры не рождает таблицу на каждый пиксель: узлов не больше 128."""
        x = roughness * (_R_NODES - 1)
        k = int(x)
        if k >= _R_NODES - 1:
            return self._node(_R_NODES - 1, h)
        t = x - k
        a = self._node(k, h)
        if t == 0.0:
            return a
        b = self._node(k + 1, h)
        return ([p + (q - p) * t for p, q in zip(a[0], b[0])],
                [p + (q - p) * t for p, q in zip(a[1], b[1])])

    def layer_core(self, top, unit_lobe, h):
        """Ядро слоя (АРХ §7.2) — всё, что зависит от верха и ФОРМЫ низа, но не от множителя низа:
        T(μ) по узлам, W·T по каналам (X = W·T × множитель — линейно), полусферическое альбедо
        верха. Текстурный цвет низа не пересчитывает ядро на каждом сэмпле (ТЗ Э18а)."""
        key = (top.key(), unit_lobe.key())
        core = self.cores.get(key)
        if core is not None:
            return core
        self._fear(h, _MU_NODES * _MU_NODES / 4.0)
        W = self.transfer_matrix(unit_lobe, h)
        T = []
        for k in range(_MU_NODES):
            e = top.albedo_mu(_mu_node(k))
            T.append((1.0 - e[0], 1.0 - e[1], 1.0 - e[2]))
        WT = []
        for row in W:
            a0 = a1 = a2 = 0.0
            for wj, tj in zip(row, T):
                a0 += wj[0] * tj[0]; a1 += wj[1] * tj[1]; a2 += wj[2] * tj[2]
            WT.append((a0, a1, a2))
        core = (T, WT, top.hemi_albedo())
        if len(self.cores) >= self.CORES:
            del self.cores[next(iter(self.cores))]      # старейшее (порядок вставки)
        self.cores[key] = core
        return core

    def transfer_matrix(self, unit_lobe, h):
        """Матрица переноса формы нижнего лепестка: W[k][j] — вклад узла μi=j в ∫ f·g(μi)·cos dωi
        при μo = узел k (с теми же весами линейной интерполяции, что у таблиц). Для любой функции
        g по узлам μ: ∫ f·g·cos ≈ W·g. Считается выборкой лепестка ОДИН раз на форму."""
        key = unit_lobe.key()
        W = self.transfer.get(key)
        if W is None:
            self._fear(h, _LAYER_WORK)
            W = _transfer(unit_lobe)
            self.transfer[key] = W
        return W


def _transfer(lobe):
    """W[k] = список (по узлам j) RGB-весов: оценка ∫ f(wo_k, wi)·g(μi)·cos как Σ_j W[k][j]·g_j."""
    n = _LAYER_STRATA
    inv = 1.0 / (n * n * 2)
    out = []
    last = _MU_NODES - 1
    for k in range(_MU_NODES):
        mu = _mu_node(k)
        wo = (math.sqrt(1.0 - mu * mu), 0.0, mu)
        row = [[0.0, 0.0, 0.0] for _ in range(_MU_NODES)]
        for i in range(n):
            for j in range(n):
                for uc in (0.25, 0.75):
                    s = lobe.sample(wo, (i + 0.5) / n, (j + 0.5) / n, uc)
                    if s is None:
                        continue
                    wi, w, _p, _fl, _e = s
                    if wi[2] <= 0.0:
                        continue
                    x = wi[2] * _MU_NODES - 0.5        # те же веса, что у _interp
                    if x <= 0.0:
                        parts = ((0, 1.0),)
                    elif x >= last:
                        parts = ((last, 1.0),)
                    else:
                        b = int(x); t = x - b
                        parts = ((b, 1.0 - t), (b + 1, t))
                    for (jj, wt) in parts:
                        r = row[jj]
                        r[0] += w[0] * wt * inv; r[1] += w[1] * wt * inv; r[2] += w[2] * wt * inv
        out.append(row)
    return out


def _sum_sample(parts, wo, u1, u2, uc, eval_full, pdf_full):
    """
    Выборка из суммы f = Σ cᵢ·fᵢ: часть выбирается с вероятностью pᵢ (по uc), её выборка даёт
    направление. Дельта-часть: вес = cᵢ·весᵢ/pᵢ. Иначе — вес = f(всей суммы)·cos / Σ pⱼ·pdfⱼ
    (однократная выборка из смеси — несмещённо). parts: [(лепесток, cᵢ, pᵢ)].
    """
    acc = 0.0
    for idx, (lobe, c, p) in enumerate(parts):
        if p <= 0.0:
            continue
        last = idx == len(parts) - 1
        if uc < acc + p or last:
            ucc = min(max((uc - acc) / p, 0.0), 1.0 - 1e-12)
            s = lobe.sample(wo, u1, u2, ucc)
            if s is None:
                return None
            wi, w, pdf, flags, eta = s
            if flags & DELTA:
                cc = c if isinstance(c, tuple) else (c, c, c)
                return (wi, (cc[0] * w[0] / p, cc[1] * w[1] / p, cc[2] * w[2] / p), pdf * p, flags, eta)
            pm = pdf_full(wo, wi)
            if pm <= 0.0:
                return None
            f = eval_full(wo, wi)
            cs = abs(wi[2]) / pm
            return (wi, (f[0] * cs, f[1] * cs, f[2] * cs), pm, flags, eta)
        acc += p
    return None


#: нулевой вклад (неизменяемые кортежи — общие для всех лепестков)
_Z3 = (0.0, 0.0, 0.0)
_Z6 = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)


def _check_rgb(name, v):
    try:
        t = tuple(float(c) for c in tuple(v)[:3])
    except (TypeError, ValueError, OverflowError):
        raise MalformedError("%s: three numbers" % name)
    if len(t) != 3:
        raise MalformedError("%s: three components" % name)
    for x in t:
        if x != x or x in (float("inf"), float("-inf")) or x < 0.0:
            raise MalformedError("%s: finite non-negative numbers" % name)
    return t


class Lobe:
    """База лепестка. Наследник реализует eval_iso, sample, pdf, albedo_mu, hemi_albedo, key."""
    __slots__ = ()
    flags = 0
    label = ""

    def eval(self, wo, wi):
        nv = wo[2]; nl = wi[2]
        if nl <= 0.0 or nv <= 0.0:
            return (0.0, 0.0, 0.0)
        hx = wo[0] + wi[0]; hy = wo[1] + wi[1]; hz = wo[2] + wi[2]
        hl = math.sqrt(hx * hx + hy * hy + hz * hz)
        if hl == 0.0:
            return (0.0, 0.0, 0.0)
        return self.eval_iso(nl, nv, hz / hl, (wo[0] * hx + wo[1] * hy + wo[2] * hz) / hl)

    def albedo(self, wo):
        return self.albedo_mu(wo[2])

    def eval_iso(self, nl, nv, nh, vh):
        raise AbstractMethodError()

    def eval_iso_parts(self, nl, nv, nh, vh):
        """Вклад по классам лепестков для световых элементов (АРХ §10.4а п.5): плоский кортеж
        (диффуз R, G, B, глянец R, G, B) — один кортеж, а не пара, ради горячего цикла. Лист
        относит весь свой вклад к своему классу (флаг DIFFUSE — диффуз, иначе глянец);
        составные лепестки складывают части детей — тем же способом, что целое."""
        v = self.eval_iso(nl, nv, nh, vh)
        return (v[0], v[1], v[2], 0.0, 0.0, 0.0) if self.flags & DIFFUSE else (0.0, 0.0, 0.0) + tuple(v)

    def sample(self, wo, u1, u2, uc):
        raise AbstractMethodError()

    def pdf(self, wo, wi):
        raise AbstractMethodError()

    def albedo_mu(self, mu):
        raise AbstractMethodError()

    def hemi_albedo(self):
        raise AbstractMethodError()

    def key(self):
        raise AbstractMethodError()

    def factor(self):
        """(форма, RGB-множитель): лепесток = множитель × форма. По умолчанию — сам себе форма."""
        return self, (1.0, 1.0, 1.0)

    def transmit_mu(self, mu):
        """RGB-доля ПОТОКА, ушедшего насквозь при падении μ (АРХ_РЕНДЕРЕРЫ §5.1). Непрозрачный — 0."""
        return _Z3

    def env_parts(self, mu):
        """Альбедо при μ, разложенное по тому, КАК лепесток видит окружение (АРХ_ОКРУЖЕНИЕ §4):
        [(шероховатость или None, RGB)]: число — отражение по отражённому взгляду из цепочки этой
        шероховатости; None — рассеянно (средняя окружения). Сумма частей = `albedo_mu(μ)` (энергия
        растра прежняя). Лист без своего отражения — рассеянный целиком."""
        return [(None, self.albedo_mu(mu))]

    def mirror_mu(self, mu):
        """RGB-вес ДЕЛЬТА-отражения в зеркальном направлении при μ (АРХ_РЕНДЕРЕРЫ §5.2): растр
        добавляет яркость ламп и неба по отражённому лучу (у дельты выборка ламп — ноль). Не дельта — 0."""
        return _Z3

    def delta_branches(self, wo):
        """Все ДЕЛЬТА-ветви рассеяния из wo (Уиттед, АРХ_РЕНДЕРЕРЫ §2.2): [(wi, вес RGB = ожидаемый
        вклад ветви, флаги, η)]. Отражающие в сумме — `mirror_mu`. Не дельта — пусто."""
        return []


class Diffuse(Lobe):
    """Ламберт: f = color/π. Выборка — по косинусу."""
    __slots__ = ("color", "_c", "_p")
    flags = REFLECT | DIFFUSE
    label = "diffuse"

    def __init__(self, color=(0.8, 0.8, 0.8)):
        self.color = _check_rgb("Diffuse.color", color)
        self._c = tuple(c * _INV_PI for c in self.color)
        self._p = self._c + (0.0, 0.0, 0.0)

    def eval_iso(self, nl, nv, nh, vh):
        if nl <= 0.0 or nv <= 0.0:
            return (0.0, 0.0, 0.0)
        return self._c

    def eval_iso_parts(self, nl, nv, nh, vh):
        return self._p if nl > 0.0 and nv > 0.0 else _Z6

    def sample(self, wo, u1, u2, uc):
        if wo[2] <= 0.0:
            return None
        r = math.sqrt(u1); ph = _TWO_PI * u2
        z = math.sqrt(max(0.0, 1.0 - u1))
        if z <= 0.0:
            return None
        return ((r * math.cos(ph), r * math.sin(ph), z), self.color, z * _INV_PI,
                REFLECT | DIFFUSE, 1.0)

    def pdf(self, wo, wi):
        if wo[2] <= 0.0 or wi[2] <= 0.0:
            return 0.0
        return wi[2] * _INV_PI

    def albedo_mu(self, mu):
        return self.color if mu > 0.0 else (0.0, 0.0, 0.0)

    def hemi_albedo(self):
        return self.color

    def key(self):
        return ("diffuse", self.color)

    def factor(self):
        """Ламберт линеен по цвету: Diffuse(c) = c × Diffuse(белый)."""
        return Diffuse((1.0, 1.0, 1.0)), self.color


class GGXReflect(Lobe):
    """
    Отражение от микрограней GGX с Френелем Шлика (F0 по каналам) и компенсацией многократного
    рассеяния: f = F·D·V + K_ms·(1 − E₁(μo))(1 − E₁(μi)) / (π(1 − Ē₁)). Белый (F0 = 1) — альбедо 1
    при любой шероховатости. roughness = 0 — дельта-зеркало (предел, не особый случай).
    """
    __slots__ = ("f0", "roughness", "a2", "ag", "s0", "s1", "e1bar", "kms", "_cm", "_hemi")
    label = "specular"

    def __init__(self, f0=(0.04, 0.04, 0.04), roughness=0.5, h=None, tables=None):
        # без пола-за-операцию: при готовых таблицах работа O(1) — атом сэмпла, оплаченный батчем
        # строки (канон §22, §24); новая таблица боится сама (EnvTables._fear), ТЗ Э18а
        h = _builder_h(h)
        self.f0 = _check_rgb("GGXReflect.f0", f0)
        try:
            r = float(roughness)
        except (TypeError, ValueError, OverflowError):
            raise MalformedError("GGXReflect.roughness: a number in [0, 1]")
        if not (0.0 <= r <= 1.0):
            raise MalformedError("GGXReflect.roughness: a number in [0, 1]")
        if max(self.f0) > 1.0:
            raise MalformedError("GGXReflect.f0: components in [0, 1]")
        self.roughness = r
        alpha = r * r
        self.a2 = alpha * alpha
        self.ag = alpha
        tb = tables if tables is not None else EnvTables()
        self.s0, self.s1 = tb.ggx_tables(r, h)
        self.e1bar = _cos_avg(self.s0)
        self.kms = tuple(_k_ms(c, self.e1bar) for c in self.f0)
        n1 = math.pi * (1.0 - self.e1bar)
        self._cm = tuple(k / n1 for k in self.kms) if n1 > 0.0 else (0.0, 0.0, 0.0)
        # полусферическое альбедо линейно по F0 и S-таблицам: F0·H0 + (1−F0)·H1 + K_ms·(1 − Ē₁)
        h0 = self.e1bar; h1 = _cos_avg(self.s1)
        self._hemi = tuple(f * h0 + (1.0 - f) * h1 + k * (1.0 - h0) for f, k in zip(self.f0, self.kms))

    @property
    def flags(self):
        return REFLECT | (DELTA if self.a2 <= 0.0 else GLOSSY)

    def _fresnel(self, vh):
        t = 1.0 - vh
        if t < 0.0:
            t = 0.0
        s = (t * t) * (t * t) * t
        f = self.f0
        return (f[0] + (1.0 - f[0]) * s, f[1] + (1.0 - f[1]) * s, f[2] + (1.0 - f[2]) * s)

    def _dv(self, nl, nv, nh):
        a2 = self.a2
        den = nh * nh * (a2 - 1.0) + 1.0
        one_m = 1.0 - a2
        return (a2 / (math.pi * den * den)) * 0.5 / (
            nl * math.sqrt(nv * nv * one_m + a2) + nv * math.sqrt(nl * nl * one_m + a2))

    def eval_iso(self, nl, nv, nh, vh):
        p = self.eval_iso_parts(nl, nv, nh, vh)
        return (p[3], p[4], p[5])

    def eval_iso_parts(self, nl, nv, nh, vh):
        """Весь вклад GGX — глянец (первичное определение; `eval_iso` — его глянцевая часть)."""
        if nl <= 0.0 or nv <= 0.0 or self.a2 <= 0.0:
            return _Z6
        sp = self._dv(nl, nv, nh)
        F = self._fresnel(vh)
        s0 = self.s0
        mk = (1.0 - _interp(s0, nv)) * (1.0 - _interp(s0, nl))
        cm = self._cm
        return (0.0, 0.0, 0.0, F[0] * sp + cm[0] * mk, F[1] * sp + cm[1] * mk, F[2] * sp + cm[2] * mk)

    def _ms_share(self, mu):
        """Доля многократного члена в альбедо при μ — вероятность выбрать косинусную выборку."""
        a = self.albedo_mu(mu)
        tot = a[0] + a[1] + a[2]
        if tot <= 0.0:
            return 0.0
        mk = 1.0 - _interp(self.s0, mu)
        return (self.kms[0] + self.kms[1] + self.kms[2]) * mk / tot

    def _pdf_vndf(self, wo, wi):
        hx = wo[0] + wi[0]; hy = wo[1] + wi[1]; hz = wo[2] + wi[2]
        hl = math.sqrt(hx * hx + hy * hy + hz * hz)
        if hl == 0.0:
            return 0.0
        nh = hz / hl
        a2 = self.a2
        den = nh * nh * (a2 - 1.0) + 1.0
        d = a2 / (math.pi * den * den)
        g1 = 1.0 / (1.0 + _smith_lambda(wo[2], a2))
        return g1 * d / (4.0 * wo[2])

    def pdf(self, wo, wi):
        if wo[2] <= 0.0 or wi[2] <= 0.0 or self.a2 <= 0.0:
            return 0.0
        q = self._ms_share(wo[2])
        return (1.0 - q) * self._pdf_vndf(wo, wi) + q * wi[2] * _INV_PI

    def sample(self, wo, u1, u2, uc):
        mu = wo[2]
        if mu <= 0.0:
            return None
        if self.a2 <= 0.0:                                 # дельта-зеркало
            return ((-wo[0], -wo[1], mu), self._fresnel(mu), 1.0, REFLECT | DELTA, 1.0)
        q = self._ms_share(mu)
        if uc < q:                                         # многократный член — по косинусу
            r = math.sqrt(u1); ph = _TWO_PI * u2
            z = math.sqrt(max(0.0, 1.0 - u1))
            wi = (r * math.cos(ph), r * math.sin(ph), z)
        else:
            hm = _vndf_sample(wo, self.ag, u1, u2)
            if hm is None:
                return None
            vh = wo[0] * hm[0] + wo[1] * hm[1] + wo[2] * hm[2]
            wi = (2.0 * vh * hm[0] - wo[0], 2.0 * vh * hm[1] - wo[1], 2.0 * vh * hm[2] - wo[2])
        if wi[2] <= 0.0:
            return None
        p = self.pdf(wo, wi)
        if p <= 0.0:
            return None
        f = self.eval(wo, wi)
        cs = wi[2] / p
        return (wi, (f[0] * cs, f[1] * cs, f[2] * cs), p, REFLECT | GLOSSY, 1.0)

    def albedo_mu(self, mu):
        if mu <= 0.0:
            return (0.0, 0.0, 0.0)
        a = _interp(self.s0, mu); b = _interp(self.s1, mu)
        mk = 1.0 - a
        f = self.f0; k = self.kms
        return (f[0] * a + (1.0 - f[0]) * b + k[0] * mk,
                f[1] * a + (1.0 - f[1]) * b + k[1] * mk,
                f[2] * a + (1.0 - f[2]) * b + k[2] * mk)

    def hemi_albedo(self):
        return self._hemi

    def env_parts(self, mu):
        return [(self.roughness, self.albedo_mu(mu))]

    def key(self):
        return ("ggx", self.f0, self.a2)

    def mirror_mu(self, mu):
        return self._fresnel(mu) if self.a2 <= 0.0 and mu > 0.0 else _Z3

    def delta_branches(self, wo):
        if self.a2 > 0.0 or wo[2] <= 0.0:
            return []
        return [((-wo[0], -wo[1], wo[2]), self._fresnel(wo[2]), REFLECT | DELTA, 1.0)]


def fresnel_dielectric(ci, eta):
    """Френель диэлектрика (неполяризованный свет, среднее s и p): ci — косинус падения на стороне
    с показателем n₁, eta = n₂/n₁. Полное внутреннее отражение — 1."""
    ci = min(abs(ci), 1.0)
    s2 = (1.0 - ci * ci) / (eta * eta)
    if s2 >= 1.0:
        return 1.0
    ct = math.sqrt(1.0 - s2)
    rs = (ci - eta * ct) / (ci + eta * ct)
    rp = (eta * ci - ct) / (eta * ci + ct)
    return 0.5 * (rs * rs + rp * rp)


def _lum(c):
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


class Dielectric(Lobe):
    """
    Граница диэлектрика (АРХ_РЕНДЕРЕРЫ §5, §5.1): отражение и преломление по ТОЧНОМУ Френелю.
    roughness = 0 — гладкая (DELTA: зеркало или преломление по Снеллиусу, выбор по F); иначе —
    микрограни GGX (Уолтер и др. 2007: обобщённая полувекторная нормаль; выборка видимых нормалей,
    Смит height-correlated). Снаружи (z > 0) показатель 1, внутри — `ior`; wo внутри — базис и η
    переворачиваются здесь же. Вес пропускания — tint·(n_o/n_i)² (инвариант L/n²); отражение
    бесцветно. Многократное рассеяние микрограней не компенсируется (АРХ §5.1).
    """
    __slots__ = ("ior", "roughness", "tint", "a2", "ag", "f0", "s0", "s1", "_hemi")
    label = "dielectric"

    def __init__(self, ior=1.5, roughness=0.0, tint=(1.0, 1.0, 1.0), h=None, tables=None):
        h = _builder_h(h)
        try:
            ior = float(ior); r = float(roughness)
        except (TypeError, ValueError, OverflowError):
            raise MalformedError("Dielectric: ior and roughness are numbers")
        if not (ior > 0.0) or ior == float("inf"):
            raise MalformedError("Dielectric.ior: a positive finite number")
        if not (0.0 <= r <= 1.0):
            raise MalformedError("Dielectric.roughness: a number in [0, 1]")
        self.ior = ior
        self.roughness = r
        self.tint = _check_rgb("Dielectric.tint", tint)
        if max(self.tint) > 1.0:
            raise MalformedError("Dielectric.tint: components in [0, 1]")
        alpha = r * r
        self.a2 = alpha * alpha
        self.ag = alpha
        self.f0 = ((ior - 1.0) / (ior + 1.0)) ** 2
        if self.a2 > 0.0:
            tb = tables if tables is not None else EnvTables()
            self.s0, self.s1 = tb.ggx_tables(r, h)
        else:
            self.s0 = self.s1 = None
        self._hemi = None

    @property
    def flags(self):
        return REFLECT | TRANSMIT | (DELTA if self.a2 <= 0.0 else GLOSSY)

    def key(self):
        return ("dielectric", self.ior, self.a2, self.tint)

    # ——— стороны ————————————————————————————————————————————————————————————————
    def _side(self, wo):
        """→ (wo в базисе своей стороны, знак, n_o, n_i)."""
        if wo[2] >= 0.0:
            return wo, 1.0, 1.0, self.ior
        return (wo[0], wo[1], -wo[2]), -1.0, self.ior, 1.0

    def _d(self, hz):
        a2 = self.a2
        den = hz * hz * (a2 - 1.0) + 1.0
        return a2 / (math.pi * den * den)

    def _lam(self, mu):
        mu = abs(mu)
        if mu >= 1.0:
            return 0.0
        return _smith_lambda(mu, self.a2)

    def _refract(self, w, hm, eta):
        """Преломление w (от точки, сторона +) относительно нормали hm при eta = n_i/n_o; None — ПВО."""
        c = w[0] * hm[0] + w[1] * hm[1] + w[2] * hm[2]
        s2 = (1.0 - c * c) / (eta * eta)
        if s2 >= 1.0:
            return None
        ct = math.sqrt(1.0 - s2)
        k = c / eta - ct
        return (-w[0] / eta + k * hm[0], -w[1] / eta + k * hm[1], -w[2] / eta + k * hm[2])

    # ——— растр: только отражённая часть ———————————————————————————————————————
    def eval_iso(self, nl, nv, nh, vh):
        if nl <= 0.0 or nv <= 0.0 or self.a2 <= 0.0:
            return _Z3
        a2 = self.a2
        den = nh * nh * (a2 - 1.0) + 1.0
        one_m = 1.0 - a2
        dv = (a2 / (math.pi * den * den)) * 0.5 / (
            nl * math.sqrt(nv * nv * one_m + a2) + nv * math.sqrt(nl * nl * one_m + a2))
        f = fresnel_dielectric(vh, self.ior) * dv
        return (f, f, f)

    def eval_iso_parts(self, nl, nv, nh, vh):
        v = self.eval_iso(nl, nv, nh, vh)
        return (0.0, 0.0, 0.0) + tuple(v)

    # ——— полный BSDF ——————————————————————————————————————————————————————————————
    def eval(self, wo, wi):
        if self.a2 <= 0.0:
            return _Z3
        w, sg, no, ni = self._side(wo)
        v = (wi[0], wi[1], sg * wi[2])
        if w[2] <= 0.0 or v[2] == 0.0:
            return _Z3
        if v[2] > 0.0:                                     # отражение
            hx = w[0] + v[0]; hy = w[1] + v[1]; hz = w[2] + v[2]
            hl = math.sqrt(hx * hx + hy * hy + hz * hz)
            if hl == 0.0:
                return _Z3
            hx /= hl; hy /= hl; hz /= hl
            c = w[0] * hx + w[1] * hy + w[2] * hz
            F = fresnel_dielectric(c, ni / no)
            g2 = 1.0 / (1.0 + self._lam(w[2]) + self._lam(v[2]))
            f = F * self._d(hz) * g2 / (4.0 * w[2] * v[2])
            return (f, f, f)
        hm = self._half_t(w, v, no, ni)
        if hm is None:
            return _Z3
        c = w[0] * hm[0] + w[1] * hm[1] + w[2] * hm[2]
        ci = v[0] * hm[0] + v[1] * hm[1] + v[2] * hm[2]
        F = fresnel_dielectric(c, ni / no)
        den = no * c + ni * ci
        g2 = 1.0 / (1.0 + self._lam(w[2]) + self._lam(v[2]))
        f = (1.0 - F) * self._d(hm[2]) * g2 * no * no * c * abs(ci) / (w[2] * abs(v[2]) * den * den)
        t = self.tint
        return (f * t[0], f * t[1], f * t[2])

    def _half_t(self, w, v, no, ni):
        """Обобщённая нормаль преломления: −(n_o·w + n_i·v), к +z; None — не физическая пара."""
        hx = -(no * w[0] + ni * v[0]); hy = -(no * w[1] + ni * v[1]); hz = -(no * w[2] + ni * v[2])
        hl = math.sqrt(hx * hx + hy * hy + hz * hz)
        if hl == 0.0:
            return None
        if hz < 0.0:
            hx = -hx; hy = -hy; hz = -hz
        hx /= hl; hy /= hl; hz /= hl
        if w[0] * hx + w[1] * hy + w[2] * hz <= 0.0 or v[0] * hx + v[1] * hy + v[2] * hz >= 0.0:
            return None
        return (hx, hy, hz)

    def pdf(self, wo, wi):
        if self.a2 <= 0.0:
            return 0.0
        w, sg, no, ni = self._side(wo)
        v = (wi[0], wi[1], sg * wi[2])
        if w[2] <= 0.0 or v[2] == 0.0:
            return 0.0
        g1 = 1.0 / (1.0 + self._lam(w[2]))
        if v[2] > 0.0:
            hx = w[0] + v[0]; hy = w[1] + v[1]; hz = w[2] + v[2]
            hl = math.sqrt(hx * hx + hy * hy + hz * hz)
            if hl == 0.0:
                return 0.0
            hx /= hl; hy /= hl; hz /= hl
            c = w[0] * hx + w[1] * hy + w[2] * hz
            if c <= 0.0:
                return 0.0
            F = fresnel_dielectric(c, ni / no)
            return F * g1 * self._d(hz) / (4.0 * w[2])
        hm = self._half_t(w, v, no, ni)
        if hm is None:
            return 0.0
        c = w[0] * hm[0] + w[1] * hm[1] + w[2] * hm[2]
        ci = v[0] * hm[0] + v[1] * hm[1] + v[2] * hm[2]
        F = fresnel_dielectric(c, ni / no)
        den = no * c + ni * ci
        return (1.0 - F) * g1 * c * self._d(hm[2]) / w[2] * ni * ni * abs(ci) / (den * den)

    def sample(self, wo, u1, u2, uc):
        w, sg, no, ni = self._side(wo)
        if w[2] <= 0.0:
            return None
        eta = ni / no
        if self.a2 <= 0.0:                                 # гладкая граница
            F = fresnel_dielectric(w[2], eta)
            if uc < F:
                return ((-wo[0], -wo[1], wo[2]), (1.0, 1.0, 1.0), F, REFLECT | DELTA, 1.0)
            t = self._refract(w, (0.0, 0.0, 1.0), eta)
            k = 1.0 / (eta * eta)
            tn = self.tint
            return ((t[0], t[1], sg * t[2]), (tn[0] * k, tn[1] * k, tn[2] * k), 1.0 - F,
                    TRANSMIT | DELTA, eta)
        hm = _vndf_sample(w, self.ag, u1, u2)
        if hm is None:
            return None
        c = w[0] * hm[0] + w[1] * hm[1] + w[2] * hm[2]
        if c <= 0.0:
            return None
        F = fresnel_dielectric(c, eta)
        lw = self._lam(w[2])
        g1 = 1.0 / (1.0 + lw)
        if uc < F:
            v = (2.0 * c * hm[0] - w[0], 2.0 * c * hm[1] - w[1], 2.0 * c * hm[2] - w[2])
            if v[2] <= 0.0:
                return None
            g2 = 1.0 / (1.0 + lw + self._lam(v[2]))
            p = F * g1 * self._d(hm[2]) / (4.0 * w[2])
            r = g2 / g1
            return ((v[0], v[1], sg * v[2]), (r, r, r), p, REFLECT | GLOSSY, 1.0)
        v = self._refract(w, hm, eta)
        if v is None or v[2] >= 0.0:
            return None
        ci = v[0] * hm[0] + v[1] * hm[1] + v[2] * hm[2]
        den = no * c + ni * ci
        if den == 0.0:
            return None
        g2 = 1.0 / (1.0 + lw + self._lam(v[2]))
        p = (1.0 - F) * g1 * c * self._d(hm[2]) / w[2] * ni * ni * abs(ci) / (den * den)
        r = g2 / g1 / (eta * eta)
        tn = self.tint
        return ((v[0], v[1], sg * v[2]), (tn[0] * r, tn[1] * r, tn[2] * r), p, TRANSMIT | GLOSSY, eta)

    # ——— интегральные ————————————————————————————————————————————————————————————
    def albedo_mu(self, mu):
        """Отражённая часть (АРХ §5.1). Гладкая — точный Френель; шероховатая — таблицы GGX с F0
        диэлектрика (Шлик-линейное приближение точного Френеля)."""
        if mu <= 0.0:
            return _Z3
        if self.a2 <= 0.0:
            f = fresnel_dielectric(mu, self.ior)
        else:
            f = self.f0 * _interp(self.s0, mu) + (1.0 - self.f0) * _interp(self.s1, mu)
        return (f, f, f)

    def hemi_albedo(self):
        if self._hemi is None:
            tab = [self.albedo_mu(_mu_node(k))[0] for k in range(_MU_NODES)]
            a = _cos_avg(tab)
            self._hemi = (a, a, a)
        return self._hemi

    def env_parts(self, mu):
        return [(self.roughness, self.albedo_mu(mu))]   # отражённая часть границы; пропускание — не здесь

    def mirror_mu(self, mu):
        if self.a2 > 0.0 or mu <= 0.0:
            return _Z3
        f = fresnel_dielectric(mu, self.ior)
        return (f, f, f)

    def delta_branches(self, wo):
        """Гладкая граница: отражение F и преломление (1 − F)·tint/η² (как `sample`, но обе ветви
        сразу); ПВО — одно отражение с весом 1. Изнутри (wo_z < 0) — те же правила с η наоборот."""
        if self.a2 > 0.0:
            return []
        w, sg, no, ni = self._side(wo)
        if w[2] <= 0.0:
            return []
        eta = ni / no
        F = fresnel_dielectric(w[2], eta)
        out = [((-wo[0], -wo[1], wo[2]), (F, F, F), REFLECT | DELTA, 1.0)]
        if F < 1.0:
            t = self._refract(w, (0.0, 0.0, 1.0), eta)
            k = (1.0 - F) / (eta * eta)
            tn = self.tint
            out.append(((t[0], t[1], sg * t[2]), (tn[0] * k, tn[1] * k, tn[2] * k), TRANSMIT | DELTA, eta))
        return out

    def transmit_mu(self, mu):
        """(1 − отражённая часть)·tint — поток насквозь при падении снаружи (|μ|)."""
        a = self.albedo_mu(abs(mu) if mu != 0.0 else 1e-6)[0]
        t = self.tint
        return ((1.0 - a) * t[0], (1.0 - a) * t[1], (1.0 - a) * t[2])


class _Composite(Lobe):
    """Составной лепесток: части — первичны (`eval_iso_parts` наследника), целое — их сумма.
    Одно определение вклада, а не два параллельных (АРХ §10.4а п.5)."""
    __slots__ = ()

    def eval_iso(self, nl, nv, nh, vh):
        p = self.eval_iso_parts(nl, nv, nh, vh)
        return (p[0] + p[3], p[1] + p[4], p[2] + p[5])


class Mix(_Composite):
    """Горизонтальное смешение: f = (1 − w)·a + w·b, w ∈ [0, 1] (скаляр)."""
    __slots__ = ("a", "b", "w")
    label = "mix"

    def __init__(self, a, b, w):
        if not isinstance(a, Lobe) or not isinstance(b, Lobe):
            raise MalformedError("Mix: both terms are lobes")
        try:
            w = float(w)
        except (TypeError, ValueError, OverflowError):
            raise MalformedError("Mix.w: a number in [0, 1]")
        if not (0.0 <= w <= 1.0):
            raise MalformedError("Mix.w: a number in [0, 1]")
        self.a = a; self.b = b; self.w = w

    @property
    def flags(self):
        return self.a.flags | self.b.flags

    def eval_iso_parts(self, nl, nv, nh, vh):
        w = self.w; u = 1 - w
        x = self.a.eval_iso_parts(nl, nv, nh, vh)
        y = self.b.eval_iso_parts(nl, nv, nh, vh)
        return (u * x[0] + w * y[0], u * x[1] + w * y[1], u * x[2] + w * y[2],
                u * x[3] + w * y[3], u * x[4] + w * y[4], u * x[5] + w * y[5])

    def eval(self, wo, wi):
        w = self.w
        x = self.a.eval(wo, wi); y = self.b.eval(wo, wi)
        return ((1 - w) * x[0] + w * y[0], (1 - w) * x[1] + w * y[1], (1 - w) * x[2] + w * y[2])

    def pdf(self, wo, wi):
        w = self.w
        return (1 - w) * self.a.pdf(wo, wi) + w * self.b.pdf(wo, wi)

    def sample(self, wo, u1, u2, uc):
        w = self.w
        return _sum_sample([(self.a, 1.0 - w, 1.0 - w), (self.b, w, w)], wo, u1, u2, uc,
                           self.eval, self.pdf)

    def albedo_mu(self, mu):
        w = self.w
        x = self.a.albedo_mu(mu); y = self.b.albedo_mu(mu)
        return ((1 - w) * x[0] + w * y[0], (1 - w) * x[1] + w * y[1], (1 - w) * x[2] + w * y[2])

    def hemi_albedo(self):
        w = self.w
        x = self.a.hemi_albedo(); y = self.b.hemi_albedo()
        return ((1 - w) * x[0] + w * y[0], (1 - w) * x[1] + w * y[1], (1 - w) * x[2] + w * y[2])

    def env_parts(self, mu):
        w = self.w; u = 1.0 - w
        return ([(r, (u * p[0], u * p[1], u * p[2])) for r, p in self.a.env_parts(mu)]
                + [(r, (w * p[0], w * p[1], w * p[2])) for r, p in self.b.env_parts(mu)])

    def key(self):
        return ("mix", self.a.key(), self.b.key(), self.w)

    def transmit_mu(self, mu):
        w = self.w
        x = self.a.transmit_mu(mu); y = self.b.transmit_mu(mu)
        return ((1 - w) * x[0] + w * y[0], (1 - w) * x[1] + w * y[1], (1 - w) * x[2] + w * y[2])

    def mirror_mu(self, mu):
        w = self.w
        x = self.a.mirror_mu(mu); y = self.b.mirror_mu(mu)
        return ((1 - w) * x[0] + w * y[0], (1 - w) * x[1] + w * y[1], (1 - w) * x[2] + w * y[2])

    def delta_branches(self, wo):
        w = self.w
        return _scaled(self.a.delta_branches(wo), (1 - w,) * 3) + _scaled(self.b.delta_branches(wo), (w,) * 3)


class Layer(_Composite):
    """
    Вертикальная укладка (АРХ §7.2): f = f_top + K·T(μo)·T(μi)·f_bottom, T = 1 − E_top,
    K = min(1/(1 − Ē_top·Ā_bottom), 1/max X) по каналам, X(μo) = ∫ f_bottom·T(μi)·cos dωi.
    X = W·T: W — матрица переноса ФОРМЫ нижнего лепестка (выборкой через его интерфейс, один раз на
    форму, кеш процесса), масштабированная его множителем (интеграл линеен по f_bottom). Новый верх
    (другая шероховатость) — одно умножение матрицы на вектор, не новая интеграция.
    Взаимна; не рождает энергию при любом низе; для диффузного низа — точный ряд переотражений.
    """
    __slots__ = ("top", "bottom", "K", "X", "_T", "_hemi", "_T0", "_T1", "_T2", "_X0", "_X1", "_X2")
    label = "layer"

    def __init__(self, top, bottom, h=None, tables=None):
        if not isinstance(top, Lobe) or not isinstance(bottom, Lobe):
            raise MalformedError("Layer: top and bottom are lobes")
        # без пола-за-операцию (как GGXReflect): ядро слоя из кеша процесса — O(узлов); новое ядро
        # боится само (EnvTables.layer_core), ТЗ Э18а
        h = _builder_h(h)
        self.top = top; self.bottom = bottom
        tb = tables if tables is not None else EnvTables()
        unit, fac = bottom.factor()
        T, WT, et = tb.layer_core(top, unit, h)       # пропускание верха и W·T — от формы низа
        self._T = T
        X = [(a0 * fac[0], a1 * fac[1], a2 * fac[2]) for a0, a1, a2 in WT]
        self.X = X
        # те же таблицы по каналам — интерполяция без пересборки списков на каждом вызове
        self._T0 = [t[0] for t in T]; self._T1 = [t[1] for t in T]; self._T2 = [t[2] for t in T]
        self._X0 = [x[0] for x in X]; self._X1 = [x[1] for x in X]; self._X2 = [x[2] for x in X]
        ab = bottom.hemi_albedo()
        K = []
        for c in range(3):
            k0 = 1.0 / (1.0 - et[c] * ab[c]) if et[c] * ab[c] < 1.0 else float("inf")
            xm = max(x[c] for x in X)
            k1 = 1.0 / xm if xm > 0.0 else float("inf")
            kk = min(k0, k1)
            K.append(kk if kk != float("inf") else 0.0)
        self.K = tuple(K)
        self._hemi = None

    def _Tmu(self, mu):
        i, w = _iw(mu)
        a = self._T0; b = self._T1; c = self._T2
        return (a[i] + (a[i + 1] - a[i]) * w, b[i] + (b[i + 1] - b[i]) * w,
                c[i] + (c[i + 1] - c[i]) * w)

    @property
    def flags(self):
        return self.top.flags | self.bottom.flags

    def _couple(self, nv, nl):
        to = self._Tmu(nv); ti = self._Tmu(nl); K = self.K
        return (K[0] * to[0] * ti[0], K[1] * to[1] * ti[1], K[2] * to[2] * ti[2])

    def eval_iso_parts(self, nl, nv, nh, vh):
        if nl <= 0.0 or nv <= 0.0:
            return _Z6
        x = self.top.eval_iso_parts(nl, nv, nh, vh)
        y = self.bottom.eval_iso_parts(nl, nv, nh, vh)
        c0, c1, c2 = self._couple(nv, nl)
        return (x[0] + c0 * y[0], x[1] + c1 * y[1], x[2] + c2 * y[2],
                x[3] + c0 * y[3], x[4] + c1 * y[4], x[5] + c2 * y[5])

    def eval(self, wo, wi):
        if wo[2] <= 0.0 or wi[2] <= 0.0:
            return (0.0, 0.0, 0.0)
        x = self.top.eval(wo, wi)
        y = self.bottom.eval(wo, wi)
        c = self._couple(wo[2], wi[2])
        return (x[0] + c[0] * y[0], x[1] + c[1] * y[1], x[2] + c[2] * y[2])

    def _q_top(self, mu):
        e = self.top.albedo_mu(mu); a = self.albedo_mu(mu)
        ta = a[0] + a[1] + a[2]
        if ta <= 0.0:
            return 0.5
        return min(1.0, max(0.0, (e[0] + e[1] + e[2]) / ta))

    def pdf(self, wo, wi):
        if wo[2] <= 0.0 or wi[2] <= 0.0:
            return 0.0
        q = self._q_top(wo[2])
        return q * self.top.pdf(wo, wi) + (1.0 - q) * self.bottom.pdf(wo, wi)

    def sample(self, wo, u1, u2, uc):
        if wo[2] <= 0.0:
            return None
        q = self._q_top(wo[2])
        return _sum_sample([(self.top, 1.0, q), (self.bottom, self._couple(wo[2], wo[2]), 1.0 - q)],
                           wo, u1, u2, uc, self.eval, self.pdf)

    def albedo_mu(self, mu):
        if mu <= 0.0:
            return (0.0, 0.0, 0.0)
        e = self.top.albedo_mu(mu)
        to = (1.0 - e[0], 1.0 - e[1], 1.0 - e[2])
        i, w = _iw(mu)
        a = self._X0; b = self._X1; c = self._X2
        xm = (a[i] + (a[i + 1] - a[i]) * w, b[i] + (b[i + 1] - b[i]) * w, c[i] + (c[i + 1] - c[i]) * w)
        K = self.K
        return (e[0] + K[0] * to[0] * xm[0], e[1] + K[1] * to[1] * xm[1], e[2] + K[2] * to[2] * xm[2])

    def hemi_albedo(self):
        if self._hemi is None:
            tabs = [self.albedo_mu(_mu_node(k)) for k in range(_MU_NODES)]
            self._hemi = tuple(_cos_avg([t[c] for t in tabs]) for c in range(3))
        return self._hemi

    def env_parts(self, mu):
        """Верх — своими частями; доля низа (альбедо слоя − альбедо верха: прошло верх, отразилось
        низом, вышло обратно) — делится между частями низа пропорционально их альбедо."""
        if mu <= 0.0:
            return [(None, _Z3)]
        top = self.top.env_parts(mu)
        e = self.top.albedo_mu(mu)
        a = self.albedo_mu(mu)
        bot = self.bottom.env_parts(mu)
        tot = [sum(p[k] for _r, p in bot) for k in range(3)]
        k_ = [(a[c] - e[c]) / tot[c] if tot[c] > 0.0 else 0.0 for c in range(3)]
        out = top + [(r, (p[0] * k_[0], p[1] * k_[1], p[2] * k_[2])) for r, p in bot]
        rest = [a[c] - e[c] if tot[c] <= 0.0 else 0.0 for c in range(3)]
        if rest[0] or rest[1] or rest[2]:                # низ без альбедо по каналу — рассеянно
            out.append((None, tuple(rest)))
        return out

    def key(self):
        return ("layer", self.top.key(), self.bottom.key())

    def mirror_mu(self, mu):
        """Верх как есть; низ — через связь по пропусканию верха (дельта низа под лаком)."""
        x = self.top.mirror_mu(mu)
        y = self.bottom.mirror_mu(mu)
        if y == _Z3:
            return x
        c = self._couple(mu, mu)
        return (x[0] + c[0] * y[0], x[1] + c[1] * y[1], x[2] + c[2] * y[2])

    def delta_branches(self, wo):
        """Верх как есть; низ — через связь по пропусканию верха (как `mirror_mu`)."""
        if wo[2] <= 0.0:
            return []
        top = self.top.delta_branches(wo)
        bot = self.bottom.delta_branches(wo)
        if not bot:
            return top
        return top + _scaled(bot, self._couple(wo[2], wo[2]))


def _scaled(branches, k):
    """Дельта-ветви с весом × k (RGB); ветви с нулевым весом отбрасываются."""
    out = []
    for wi, w, fl, eta in branches:
        q = (w[0] * k[0], w[1] * k[1], w[2] * k[2])
        if q[0] or q[1] or q[2]:
            out.append((wi, q, fl, eta))
    return out


def standard_stack(base_color, metallic, roughness, h=None, tables=None, transmission=0.0, ior=1.5):
    """
    Стопка StandardMaterial (АРХ §7.3): mix(layer(GGX-диэлектрик F0=0.04, диффуз base),
    GGX-металл F0=base, metallic). Входы — те, что обязан выдавать любой материал.
    `transmission` > 0 (АРХ_РЕНДЕРЕРЫ §5): mix(стопка, Dielectric(ior, roughness, base),
    transmission) — пропускание окрашено base_color; 0 — стопка прежняя.
    """
    try:
        tr = float(transmission)
    except (TypeError, ValueError, OverflowError):
        raise MalformedError("transmission: a number in [0, 1]")
    if not (0.0 <= tr <= 1.0):
        raise MalformedError("transmission: a number in [0, 1]")
    if tr > 0.0:
        glass = Dielectric(ior, roughness, _check_rgb("base_color", base_color), h=h, tables=tables)
        if tr >= 1.0:
            return glass
        return Mix(standard_stack(base_color, metallic, roughness, h, tables), glass, tr)
    h = _builder_h(h)
    base = _check_rgb("base_color", base_color)
    try:
        met = float(metallic)
    except (TypeError, ValueError, OverflowError):
        raise MalformedError("metallic: a number in [0, 1]")
    if not (0.0 <= met <= 1.0):
        raise MalformedError("metallic: a number in [0, 1]")
    if max(base) > 1.0:
        raise MalformedError("base_color: components in [0, 1]")
    tb = tables if tables is not None else EnvTables()
    f0d = (_F0_DIELECTRIC,) * 3
    dielectric = Layer(GGXReflect(f0d, roughness, h=h, tables=tb), Diffuse(base), h=h, tables=tb)
    if met <= 0.0:
        return dielectric
    metal = GGXReflect(base, roughness, h=h, tables=tb)
    if met >= 1.0:
        return metal
    return Mix(dielectric, metal, met)


class Medium:
    """Среда внутри тела (АРХ §8): показатель преломления, поглощение и рассеяние (1/м, по
    каналам), асимметрия фазовой функции Хеньи — Гринстейна g ∈ (−1, 1). Пока только данные:
    её используют трассировщики (подсистема «рендереры»)."""
    __slots__ = ("ior", "sigma_a", "sigma_s", "g")

    def __init__(self, ior=1.5, sigma_a=(0.0, 0.0, 0.0), sigma_s=(0.0, 0.0, 0.0), g=0.0):
        try:
            ior = float(ior); g = float(g)
        except (TypeError, ValueError, OverflowError):
            raise MalformedError("Medium: ior and g are numbers")
        if not (ior > 0.0) or ior == float("inf"):
            raise MalformedError("Medium.ior: a positive finite number")
        if not (-1.0 < g < 1.0):
            raise MalformedError("Medium.g: a number in (−1, 1)")
        self.ior = ior
        self.g = g
        self.sigma_a = _check_rgb("Medium.sigma_a", sigma_a)
        self.sigma_s = _check_rgb("Medium.sigma_s", sigma_s)

    def __repr__(self):
        return "Medium(ior=%g, g=%g)" % (self.ior, self.g)
