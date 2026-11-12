# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.framebuffer — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ..core import host as _host
from ..core.colorspace import (linear_to_srgb8, unit_to_byte)
from ..image.png import (encode_png, png_chunk)
from ..core.errors import (MalformedError, MemoryExceededError, Micro3DError)
from ..core.limits import (Homeostasis, _builder_h)
from .planes import (Planes)
from .post import (fxaa_rect)


#: прежнее имя — то же определение из ядра (DRY)
_linear_to_srgb8 = linear_to_srgb8
_unit_to_byte = unit_to_byte


# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: frame {
# ⛔ «НЕ ЛЕЗЬ СЮДА СВОИМИ ПОТНЫМИ РУЧОНКАМИ — НЕ ЛОМАЙ РАСПАРАЛЛЕЛИВАНИЕ, ЗДЕСЬ ВСЁ
# ⛔ СДЕЛАНО ПО УМУ.» Почему так и почему нельзя иначе — ПАРАЛЛЕЛЬ_НЕ_ЛОМАТЬ.md §5 `frame`.
# ⛔ Любая правка ниже валит стенд (tools/check_parallel_guard.py), пока не принята явно:
# ⛔ --accept frame --why "почему параллель цела".
# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
class Framebuffer(Planes):
    """
    Линейный fp32 RGBA + depth (ndc_z, меньше = ближе) + normal (по запросу). Аллокация под кортизолом.

    Кадр — это плоскости (`render/shared.Planes`, АРХ §21.4 п.1) + размеры + псевдонимы
    color/depth/normal. Два бэкенда: 'array' (workers=1) и 'shm' — плоскости в ОДНОЙ арене общей
    памяти для параллельного рендера: воркеры пишут свои тайлы прямо в неё. Растеризатор НЕ различает
    бэкенды. normal-канал есть у обоих — запрос буфера не выключает параллель.
    """
    __slots__ = ("width", "height", "color", "depth", "normal", "elements", "context", "chain",
                 "_limits")

    def __init__(self, h, width, height, backend="array", want_normal=False, planes=()):
        """`planes` — дополнительные плоскости [(имя, код, число, заливка-кортеж)] (элементы
        рендера, АРХ §10); color (RGBA) и depth есть всегда, normal — по `want_normal` или если
        он среди `planes`. Плоскость с тем же именем объявляется один раз."""
        if width <= 0 or height <= 0:
            raise MalformedError("frame sizes must be > 0")
        h.bits_cost(width, 30); h.bits_cost(height, 30)
        n = width * height
        h.bits_cost(n, 30)
        self.width = width
        self.height = height
        self._limits = h._lim              # калибровка процесса-создателя (для FXAA-процесса)
        self.elements = {}
        self.context = None                            # грани пакета для GLOBAL-звеньев и манифеста
        self.chain = None                              # план цепочки постпроцессоров кадра
        specs = [("color", "f", 4 * n, (0.0,)), ("depth", "f", n, (float("inf"),))]
        if want_normal:
            specs.append(("normal", "f", 3 * n, (0.0,)))
        names = {sp[0] for sp in specs}
        for sp in planes:
            if sp[0] not in names:
                specs.append(sp)
                names.add(sp[0])
        Planes.__init__(self, h, specs, backend)       # кортизол всего кадра — ДО аллокации
        self.bind(self, ("color", "depth", "normal"))

    def _alias(self):
        """Прежние имена — виды плоскостей (не копии); после правки `planes` снаружи."""
        self._rebind()

    # ——— shm: дескриптор для воркеров, присоединение, освобождение (§21) ———————————

    def shm_names(self):
        """(имя блока, раскладка плоскостей, width, height) — чтобы воркер присоединился."""
        if self._backend != "shm":
            raise Micro3DError("the frame is not in shared_memory")
        name, lay = self._arena.descriptor()
        return (name, lay, self.width, self.height)

    @classmethod
    def attach_shm(cls, name, layout, width, height):
        """
        Присоединиться к УЖЕ выделенному shm-кадру из ВОРКЕРА. Память выделил главный процесс →
        кортизол здесь НЕ заряжается. Лёгкий Framebuffer без существа (_h=None): воркер пишет свой
        непересекающийся тайл прямо в плоскости, работу тайла заряжает СУБЗВЕРЬ отдельно.
        """
        from .shared import ArenaView                  # общая память — внешняя среда, лениво (ТЗ_ЛИНТЕР п.4)
        return cls.over_view(ArenaView.attach((name, layout), readonly=False), width, height)

    def attach_spec(self):
        return (type(self), (self.width, self.height))

    @classmethod
    def over_view(cls, view, width, height):
        """Кадр поверх присоединённой арены (воркер пула): плоскости color/depth/(normal)."""
        fb = object.__new__(cls)
        Planes._init_view(fb, view)
        fb.width = width
        fb.height = height
        fb._limits = None
        fb.elements = {}
        fb.context = None
        fb.chain = None
        fb.bind(fb, ("color", "depth", "normal"))
        return fb

    def close_shm(self, unlink=None):
        """
        Освободить shm: отпустить виды плоскостей, закрыть; удалить блок — только владелец
        (главный процесс, бэкенд 'shm'). Аргумент `unlink` сохранён ради прежних вызовов: владелец
        определяется бэкендом.
        """
        Planes.close_shm(self)

    def clear(self, r=0.0, g=0.0, b=0.0, a=0.0):
        n = self.width * self.height
        self._h.stress()
        self._h.stress_amount(n / 4096.0)
        self.color[:] = _array.array("f", [r, g, b, a]) * n       # заливка байтами, не циклом
        self.depth[:] = _array.array("f", [float("inf")]) * n
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: frame }

    def to_rgba8(self):
        """→ bytes RGBA8 (sRGB). Для PNG."""
        col = self.color
        n = self.width * self.height
        self._h.stress()
        self._h.stress_amount(n / 2048.0)
        out = bytearray(4 * n)
        for i in range(n):
            j = i * 4
            out[j] = _linear_to_srgb8(col[j])
            out[j + 1] = _linear_to_srgb8(col[j + 1])
            out[j + 2] = _linear_to_srgb8(col[j + 2])
            a = col[j + 3]
            out[j + 3] = _unit_to_byte(a)
        return bytes(out)

    def to_bgra8(self):
        """→ bytes BGRA8 (sRGB). Нативный порядок для бинарного чанка агента."""
        col = self.color
        n = self.width * self.height
        self._h.stress()
        self._h.stress_amount(n / 2048.0)
        out = bytearray(4 * n)
        for i in range(n):
            j = i * 4
            out[j] = _linear_to_srgb8(col[j + 2])     # B
            out[j + 1] = _linear_to_srgb8(col[j + 1])  # G
            out[j + 2] = _linear_to_srgb8(col[j])      # R
            a = col[j + 3]
            out[j + 3] = _unit_to_byte(a)
        return bytes(out)

    def to_ascii(self, ramp=" .:-=+*#%@", invert=False):
        """
        ASCII-арт по яркости — ПОЛНОЦЕННЫЙ текстовый выход рендера (кодирование
        фреймбуфера, как PNG/BGRA). Для агентной системы: показать 3D другой
        модели текстом, не тратя картиночные токены. Ненарисованное → пробел.
        `invert` — для светлого фона (тёмный символ = ярко).
        """
        return ascii_of(self.color, self.depth, self.width, self.height, ramp, invert, self._h)



def ascii_of(col, dep, w, h, ramp=" .:-=+*#%@", invert=False, hh=None):
    """ASCII-арт кадра по плоскостям цвета (RGBA, линейный) и глубины: символ на пиксель по яркости
    sRGB, ненарисованное (глубина ∞) — пробел. Одна функция для `Framebuffer.to_ascii` и
    промежуточного кадра `render_ascii(on_progress=…)` (ТЗ_ПРОГРЕСС)."""
    hh.stress()
    hh.stress_amount((w * h) / 2048.0)
    levels = len(ramp) - 1
    lines = []
    for y in range(h):
        row = []
        base = y * w
        for x in range(w):
            pix = base + x
            if dep[pix] == float("inf"):
                row.append(" ")
                continue
            j = pix * 4
            r = _linear_to_srgb8(col[j]); g = _linear_to_srgb8(col[j + 1])
            b = _linear_to_srgb8(col[j + 2])
            luma = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0
            lvl = int(luma * levels + 0.5)
            if lvl < 0: lvl = 0
            elif lvl > levels: lvl = levels
            if invert:
                lvl = levels - lvl
            row.append(ramp[lvl])
        lines.append("".join(row))
    return "\n".join(lines)

#: прежнее имя — то же определение (image.png, DRY)
_png_chunk = png_chunk


def write_png(path, width, height=None, rgba8=None):
    """RGBA8 кадра → файл PNG (кодер — `image.png.encode_png`). Короче: `write_png(путь, буфер)` —
    всё, что умеет `to_rgba8()` и знает `width`/`height` (кадр `Framebuffer`, элемент `ElementBuffer`)."""
    if height is None and rgba8 is None and hasattr(width, "to_rgba8"):
        buf = width
        width, height, rgba8 = buf.width, buf.height, buf.to_rgba8()
    if height is None or rgba8 is None:
        raise MalformedError("write_png: (path, width, height, rgba8) or (path, buffer)")
    if len(rgba8) != 4 * width * height:
        raise MalformedError("rgba8: size does not match width*height*4")
    data = encode_png(width, height, 4, rgba8, _builder_h(None))
    return _host.write_file(path, data)                # через дверь хоста (письмо канона К12)


def apply_fxaa(fb, edge_threshold=0.125, edge_threshold_min=0.0312,
               reduce_mul=1.0 / 8.0, reduce_min=1.0 / 128.0, span_max=8.0):
    """
    FXAA — пост-фильтр антиалиасинга (§10⅘), корректная console-версия (FXAA3):
    по угловым соседям определяем направление ВДОЛЬ края, затем берём билинейные
    субпиксельные сэмплы вдоль него и усредняем — сглаживание ступеньки, а не
    размытие границы поперёк. Рендерер-агностичен. Возвращает НОВЫЙ Framebuffer.

    FXAA — ОТДЕЛЬНЫЙ процесс (§8): своё существо с лог-резервом под буфер (§4.0½).
    Замечание: FXAA по природе мылит ТОНКИЕ структуры (линии 1px) — он для силуэтов
    заливок, не для линий (линии сглаживаются Wu/толстым-DDA, см. §10¾).
    """
    w = fb.width; ht = fb.height
    h = Homeostasis.for_buffer(fb._limits, max(1, w * ht))
    out_fb = Framebuffer(h, w, ht)
    out_fb.depth[:] = fb.depth
    fxaa_rect(fb.color, out_fb.color, w, ht, (0, 0, w, ht), h, edge_threshold, edge_threshold_min,
              reduce_mul, reduce_min, span_max)
    return out_fb


# ─────────────────────────────────────────────────────────────────────────────
# 12. АВТО-КАДРИРОВАНИЕ (PLAN §10½.4): камера «весь объект в кадре» через
#     ограничивающую сферу. Сохраняем ориентацию камеры, отодвигаем.
# ─────────────────────────────────────────────────────────────────────────────

