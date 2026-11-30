# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.cutout — существование фрагмента по прозрачности материала (АРХ_РЕНДЕРЕРЫ §5.1, §6.1).

Одно место решения «есть ли фрагмент» для всех ядер попадания (сканлайн, рейкаст) и луча тени:
OPAQUE — всегда; MASK — `opacity ≥ alpha_cutoff` (точный вырез); BLEND — стохастически,
`hash32(зерно, tri + соль) / 2³² < opacity` (вероятность существования = непрозрачность, сходится
сэмплами). Константная непрозрачность решается заранее, на материал; поле — графом в точке.
Пропускание поверхности (стекло, `transmission`) — второй, независимый стохастический тест:
фрагмент есть с вероятностью `presence(лепесток, μ)` = 1 − lum(transmit_mu(μ)), своя соль хеша.
"""
from ..core.errors import MalformedError
from ..materials.lobes import DELTA
from .hit import Hit
from ..scene.lights import hash32

#: режимы стекла пакета (АРХ_РЕНДЕРЕРЫ §2.1, §2.2): растр — существование с вероятностью p; путь —
#: граница (лепесток преломляет); Уиттед — граница у дельта-пропускания, остальное — существование
GLASS_MODES = ("presence", "boundary", "delta")


def glass_mode(glass, default):
    """Параметр прохода `glass=` → режим стекла пакета (ДО работы): None — умолчание рендерера
    `default` (растр — "presence", путь — "boundary", Уиттед — "delta"); иначе — из `GLASS_MODES`.
    Разметки и пресеты-данные просят "boundary": разметка — данные ПЕРВОГО попадания, стекло в ней —
    граница, а не стохастическое существование (ТЗ_СЦЕНАРИИ, S3)."""
    if glass is None:
        return default
    if glass not in GLASS_MODES:
        raise MalformedError("glass: None|%s" % "|".join(GLASS_MODES))
    return glass


def boundary(mode, lobe):
    """Граница ли стекло лепестка `lobe` в режиме пакета (а не стохастическое существование) — одно
    правило для теста фрагмента и деления выжившего на p в растровом интеграторе."""
    if mode == "boundary":
        return True
    if mode == "delta":
        return bool(lobe.flags & DELTA)
    return False

#: роды материала: всегда / никогда (треугольник пропускается целиком) / MASK поля / BLEND
ALWAYS = 0
NEVER = 1
MASK_FIELD = 2
BLEND_CONST = 3
BLEND_FIELD = 4
#: материал с пропусканием — проверка в точке (альфа и/или стекло)
TEST = 5

_INV32 = 1.0 / 4294967296.0
#: соль решения BLEND: зерно сэмпла общее с выборками ламп и линзы (`r2_shift(seed, 1…)`) — номер
#: треугольника со смещением не совпадает с их номерами
_SALT = 0x5BD1E995
#: соль теста стекла — независима от теста BLEND того же фрагмента
_SALT_GLASS = 0x27D4EB2F


def presence(lobe, mu):
    """Вероятность существования фрагмента с пропускающим лепестком при падении μ (АРХ §5.1):
    1 − яркость доли потока насквозь. Одно определение — ядру (тест) и затенению (деление на p)."""
    t = lobe.transmit_mu(mu)
    return 1.0 - (0.2126 * t[0] + 0.7152 * t[1] + 0.0722 * t[2])


def _kind(cm):
    """Род скомпилированного материала и его константа (opacity или None)."""
    mode = cm.alpha_mode
    if mode == "OPAQUE":
        return ALWAYS, None
    c = cm.opacity_const
    if mode == "MASK":
        if c is None:
            return MASK_FIELD, None
        return (ALWAYS if c >= cm.alpha_cutoff else NEVER), None
    if c is None:
        return BLEND_FIELD, None
    if c >= 1.0:
        return ALWAYS, None
    if c <= 0.0:
        return NEVER, None
    return BLEND_CONST, c


class Cutout:
    """Таблица прозрачности пакета: род материала (ALWAYS / NEVER / проверка), род альфы и её
    константа, пропускание поверхности (None — нет, иначе константный ли лепесток); род на материал
    треугольника. Picklable (уходит воркерам с пакетом); записи попаданий — свои у процесса."""
    __slots__ = ("pkg", "kinds", "akinds", "consts", "glass", "stochastic", "mode", "_hit", "_shit")

    @staticmethod
    def of(pkg, mode="presence"):
        """→ Cutout или None (все материалы фактически непрозрачны — ядра идут прежним путём).
        `mode` — режим стекла (`GLASS_MODES`): "boundary" — пропускание не решается существованием
        вовсе (путь преломляет лепестком, АРХ_РЕНДЕРЕРЫ §2.1), только альфа MASK/BLEND; "delta" —
        первичные лучи и продолжения не решают существованием дельта-стекло, лучи тени — любое
        (АРХ §2.2)."""
        kc = [_kind(cm) for cm in pkg.materials]
        want = mode != "boundary"
        glass = tuple(("const" if cm.surface_const is not None else "field")
                      if (want and cm.may_transmit) else None for cm in pkg.materials)
        kinds = []
        for (k, _c), g in zip(kc, glass):
            kinds.append(k if g is None or k == NEVER else TEST)
        if all(k == ALWAYS for k in kinds):
            return None
        cut = Cutout()
        cut.pkg = pkg
        cut.kinds = tuple(kinds)
        cut.akinds = tuple(k for k, _c in kc)
        cut.consts = tuple(c for _k, c in kc)
        cut.glass = glass
        cut.mode = mode
        cut.stochastic = (any(k in (BLEND_CONST, BLEND_FIELD) for k in cut.akinds)
                          or any(g is not None for g in glass))
        cut._hit = None
        cut._shit = None
        return cut

    def __getstate__(self):
        return (self.pkg, self.kinds, self.akinds, self.consts, self.glass, self.stochastic, self.mode)

    def __setstate__(self, st):
        self.pkg, self.kinds, self.akinds, self.consts, self.glass, self.stochastic, self.mode = st
        self._hit = None
        self._shit = None

    def kind(self, tri):
        """Род треугольника пакета (ALWAYS — проверка не нужна, NEVER — не растеризовать)."""
        return self.kinds[self.pkg.tri_mat[tri]]

    def bind(self, h, frame):
        """Процесс тайла: существо — материалам, запись попадания первичного — с кадром камеры
        (след фильтра поля — тот же, что у затенения)."""
        for cm in self.pkg.materials:
            cm.bind(h)
        if self._hit is None or self._hit.frame is not frame:
            self._hit = Hit(self.pkg, frame)

    def exists(self, tri, b1, b2, seed):
        """Существует ли фрагмент треугольника `tri` в точке (b1, b2) первичного луча; `seed` —
        зерно сэмпла (BLEND, стекло). Падение для стекла — по лучу из камеры (как у затенения)."""
        return self._test(self._hit, tri, b1, b2, seed, None)

    def exists_shadow(self, tri, b1, b2, seed, dx=0.0, dy=0.0, dz=1.0):
        """То же для луча тени направления d (точка без кадра камеры: следа нет)."""
        if self._shit is None:
            self._shit = Hit(self.pkg, None)
        return self._test(self._shit, tri, b1, b2, seed, (dx, dy, dz))

    def _test(self, hit, tri, b1, b2, seed, d):
        mi = self.pkg.tri_mat[tri]
        k = self.kinds[mi]
        if k == ALWAYS:
            return True
        if k == NEVER:
            return False
        cm = self.pkg.materials[mi]
        ak = self.akinds[mi]
        pt = None
        if ak == BLEND_CONST:
            if hash32(seed, tri + _SALT) * _INV32 >= self.consts[mi]:
                return False
        elif ak in (MASK_FIELD, BLEND_FIELD):
            pt = hit.set(tri, b1, b2)
            op = cm.opacity_at(pt)
            if ak == MASK_FIELD:
                if op < cm.alpha_cutoff:
                    return False
            elif hash32(seed, tri + _SALT) * _INV32 >= op:
                return False
        g = self.glass[mi]
        if g is None:
            return True
        if pt is None:
            pt = hit.set(tri, b1, b2)
        lobe = cm.surface_const if g == "const" else cm.surface_at(pt)
        if d is None:
            if self.mode == "delta" and lobe.flags & DELTA:
                return True                    # Уиттед: дельта-стекло — граница (ветви преломления)
            d = pt.view_dir()
        mu = abs(pt.gx * d[0] + pt.gy * d[1] + pt.gz * d[2])
        return hash32(seed, tri + _SALT_GLASS) * _INV32 < presence(lobe, mu)


#: Максимальное зерно трассировки, совместимое с настройкой Cycles.
MAX_RENDER_SEED = (1 << 31) - 1
#: соль зерна прохода прогрессивного режима (АРХ_РЕНДЕРЕРЫ §4.1)
_PASS_SALT = 0x3C6EF35F


def check_render_seed(seed):
    if type(seed) is not int or not 0 <= seed <= MAX_RENDER_SEED:
        raise MalformedError("seed must be an integer from 0 to %d" % MAX_RENDER_SEED)
    return seed


def sampling_salt(pass_index, seed):
    """Соль кадра и прохода. При seed=0 остаётся прежняя последовательность всех проходов."""
    if seed:
        return hash32(seed, _PASS_SALT + pass_index)
    return _PASS_SALT + pass_index if pass_index else None


def pass_seed(pkg, s):
    """Зерно `s` с учётом настройки выборок текущего прохода."""
    salt = pkg.sample_salt
    return s if salt is None else hash32(s, salt)


def sample_seed(pkg, x, y):
    """Зерно глобального сэмпла (x, y) текущего прохода — одно правило для затенения,
    прозрачности и линзы во всех ядрах."""
    s = hash32(x, y)
    salt = pkg.sample_salt
    return s if salt is None else hash32(s, salt)


def shadow_seed(seed, light, ray):
    """Зерно луча тени (АРХ_РЕНДЕРЕРЫ §6.1): зерно точки затенения, номер лампы, номер луча."""
    return hash32(hash32(seed, light), ray + 1)
