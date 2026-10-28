# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Фасад matplotlib над microplotlib 1.0.0 (+ microimg для растра). TyphonHeavy 0.7.1.

**Что видит модель.** `plt` и `sns` — как после `import matplotlib.pyplot as plt` и
`import seaborn as sns`: импорта в языке нет, имена готовы заранее (точки входа). Пишет она
по памяти — `plt.subplots`, `ax.set_title`, `plt.savefig("x.png", dpi=150,
bbox_inches="tight")` — и это обязано работать.

**Кто что делает.** microplotlib строит график и отдаёт SVG-текст; файлов не пишет.
microimg растрирует SVG, когда скрипт просит PNG или JPEG. Шов — здесь: ни одна либа о
другой не знает (§1-bis регламента).

**pyplot = Session либы.** `Session` microplotlib повторяет pyplot: несколько фигур, текущая
фигура и оси, `close('all')`. Одна сессия на прогон, общая для `plt` и `sns` — иначе
`sns.histplot(...); plt.title(...); plt.savefig(...)` рисовали бы на разных фигурах.

⚠ **Общая сессия хранится в реестре модуля по прогону** (`_ПРОГОНЫ`): у точек входа нет
общего поля, а `Milieu` — со `__slots__`. Ключ — id среды, и сама среда держится в записи,
чтобы id не переиспользовался, пока запись жива. Реестр короткий (`_ПРОГОНОВ_ПОМНИТЬ`).

**Освобождение.** У самого `plt` метода освобождения нет и быть не может: `plt.close()` в
matplotlib закрывает ФИГУРУ, а освобождающий метод язык считает концом объекта — после
первого `plt.close()` весь `plt` был бы мёртв. Освобождается фигура: `fig.close()`,
`plt.close(fig)`, `plt.close('all')`; при сносе прогона — все фигуры, прошедшие в язык.
Неявная фигура (`plt.plot(...)` без `plt.figure()`) живёт до `plt.close()` или конца
прогона — как в matplotlib.

**Сетка осей — обычные значения.** Язык не даёт объектам фасада служебных имён, поэтому
`axes[0, 0]` по объекту не сделать. `subplots` отдаёт как numpy по форме: одну ось при 1×1,
список при 1×N и N×1, список строк при N×M — `axes[i][j]`. Описание это говорит прямо.
"""

import inspect
import re

try:
    from typhon_heavy.facade_kit import (
        Facade, FacadeRefusal, Group, typhon_release, typhon_type, typhon_visible)
except ImportError:                                            # голый Python
    from facade_kit import (
        Facade, FacadeRefusal, Group, typhon_release, typhon_type, typhon_visible)

import microplotlib as _plot

try:
    import microimg as _img           # растр: render_svg, encode_png, encode_jpeg
    _РАСТР = True
except ImportError:
    # Сборка без microimg: PNG и JPEG отказывают с рецептом «сохраните .svg».
    _img = None
    _РАСТР = False

if _img is not None:
    # Песочница не должна знать, что стоит на хозяине, а картинка — зависеть от машины.
    _img.set_system_fonts(False)


# ═════════════════════════ пороги по методу §10 канона ═════════════════════════
#
# В жизни: график к отчёту — несколько серий по сотням точек. Тяжёлый, но честный: плотный
# scatter в десятки тысяч точек, мелкая 3D-поверхность. Странное (×10): сотни тысяч точек в
# одной фигуре. Точку оплачивает сама либа (организм протянут); фасад платит за вызов и за
# разметку при записи — по знаку: SVG фигуры — десятки килознаков, это дёшево.
_ПРОГОНОВ_ПОМНИТЬ = 4
БИТ_ДЛИНЫ = 32                 # длина текста: формулы, разметки SVG


def _оплатить_текст(организм, текст):
    """Работа пропорциональна длине текста: страх величины длины, затем сама длина — каждый
    компонент отдельно (правило 3 канона)."""
    длина = len(текст)
    организм.stress_magnitude(длина, БИТ_ДЛИНЫ)
    организм.stress(длина)


# ═════════════════════════ дверь в microplotlib ═════════════════════════

_ИМЕНА_ОРГАНИЗМА = ("organism", "homeostasis", "org")


def _имя_организма(функция):
    """Как функция зовёт параметр организма — по настоящей сигнатуре, не по таблице."""
    цель = функция
    while hasattr(цель, "__wrapped__"):
        цель = цель.__wrapped__
    try:
        параметры = inspect.signature(цель).parameters
    except (TypeError, ValueError):
        параметры = {}
    for имя in _ИМЕНА_ОРГАНИЗМА:
        if имя in параметры:
            return имя
    return None


# Ошибки microplotlib, которые — про аргументы скрипта: их текст и есть рецепт.
_ОТКАЗЫ_ЛИБЫ = tuple(к for к in (getattr(_plot, "InputError", None),
                                 getattr(_plot, "StateError", None)) if к is not None)


def _текст_либы(беда):
    """Текст отказа либы для скрипта. Данные скрипта в отказ не вписываются (канон): хвост
    «, got …» и цитаты присланного срезаются — остаётся, ЧТО не так и что допустимо."""
    текст = str(беда).strip() or "the call was refused"
    текст = re.split(r",? got ", текст, maxsplit=1)[0]
    return текст.rstrip(" :;,")


def _либа(организм, функция, *арг, **кв):
    """Вызов microplotlib. Организм прогона — под тем именем, что у функции; отказ либы про
    аргументы — отказом скрипту, а не «сбоем внутри пакета»."""
    имя = _имя_организма(функция)
    if имя is not None:
        кв[имя] = организм
    try:
        return функция(*арг, **кв)
    except _ОТКАЗЫ_ЛИБЫ as беда:
        raise FacadeRefusal("value", _текст_либы(беда))


def _метод(организм, функция, *арг, **кв):
    """Вызов метода объекта либы (фигура, оси, сессия): организм у них уже внутри."""
    try:
        return функция(*арг, **кв)
    except _ОТКАЗЫ_ЛИБЫ as беда:
        raise FacadeRefusal("value", _текст_либы(беда))


# ═════════════════════════ дверь в microimg ═════════════════════════

if _img is not None:
    class _Мост(_img.Homeostasis):
        """Организм для microimg, тратящий из общего организма TyphonHeavy (как в фасаде
        Pillow). Кортизол перехвачен свойством: выход из scope() правит поле напрямую."""

        def __init__(self, организм):
            self._общий = организм
            self._живое = 0
            super().__init__(_img.Limits())

        def stress(self, n=1):
            super().stress(n)
            self._общий.stress(n)

        @property
        def cortisol(self):
            return self._живое

        @cortisol.setter
        def cortisol(self, значение):
            старое = self._живое
            if значение > старое:
                self._общий.charge(значение - старое)
            elif значение < старое:
                self._общий.release(старое - значение)
            self._живое = значение


def _растр(организм, функция, *арг, **кв):
    """Единственная дверь в microimg: организм — здесь и только здесь."""
    кв[_имя_организма(функция) or "homeostasis"] = _Мост(организм)
    return функция(*арг, **кв)


# ═════════════════════════ состояние прогона: одна сессия на plt и sns ═════════════════════════

_ПРОГОНЫ = []          # [(milieu, _Прогон)] — последние несколько прогонов воркера


class _Прогон:
    """pyplot одного прогона: сессия либы и обёртки её фигур и осей (одна обёртка на объект,
    чтобы `plt.gca() is ax` было правдой)."""

    def __init__(self, milieu):
        self.milieu = milieu
        self.сессия = _либа(milieu.organism, _plot.Session)
        self.фигуры = {}          # id(фигуры либы) → (фигура либы, обёртка Figure)
        self.оси = {}             # id(осей либы) → (оси либы, обёртка Axes)
        self.dpi = {}             # id(фигуры либы) → dpi, с которым она создана
        # Оси, где скрипт сам попросил подписи столбцов (bar_label). Либа подписывает
        # столбцы и без просьбы (до 15 штук); matplotlib — только по bar_label().
        self.подписи = set()

    def фигура(self, родная, dpi=None):
        запись = self.фигуры.get(id(родная))
        if запись is None or запись[0] is not родная:
            запись = (родная, Figure(self.milieu, родная, self))
            self.фигуры[id(родная)] = запись
            self.dpi.setdefault(id(родная), dpi or 100)
        return запись[1]

    def ось(self, родная):
        запись = self.оси.get(id(родная))
        if запись is None or запись[0] is not родная:
            запись = (родная, Axes(self.milieu, родная, self))
            self.оси[id(родная)] = запись
        return запись[1]

    def забыть(self, родная):
        self.фигуры.pop(id(родная), None)
        self.dpi.pop(id(родная), None)


def _прогон(milieu):
    for среда, прогон in _ПРОГОНЫ:
        if среда is milieu:
            return прогон
    прогон = _Прогон(milieu)
    _ПРОГОНЫ.append((milieu, прогон))
    del _ПРОГОНЫ[:-_ПРОГОНОВ_ПОМНИТЬ]
    return прогон


def _родное(значение):
    """Обёртки фасада в аргументах → объекты либы; списки и кортежи — поэлементно."""
    if isinstance(значение, (Axes, Figure)):
        return значение._родное
    if isinstance(значение, list):
        return [_родное(з) for з in значение]
    if isinstance(значение, tuple):
        return tuple(_родное(з) for з in значение)
    return значение


def _родные_кв(кв):
    return {к: _родное(з) for к, з in кв.items()}


# ═════════════════════════ запись: SVG, PNG, JPEG ═════════════════════════

_ФОРМАТЫ = {"png": "png", "jpg": "jpeg", "jpeg": "jpeg", "svg": "svg"}
_ФОН = re.compile(r'(<rect x="0" y="0" width="[^"]+" height="[^"]+" fill=")([^"]+)(")')
_КОРЕНЬ = re.compile(r'<svg([^>]*?) width="([0-9.]+)" height="([0-9.]+)"')


def _в_масштабе(svg, множитель):
    """Растр в другом dpi: у корня SVG меняются width/height, viewBox остаётся — рисунок тот
    же, пикселей больше. (multiplier у render_svg — запас вегетативки, а не масштаб.)"""
    if множитель == 1.0:
        return svg

    def заменить(м):
        return '<svg%s width="%s" height="%s"' % (
            м.group(1), "%g" % (float(м.group(2)) * множитель),
            "%g" % (float(м.group(3)) * множитель))
    return _КОРЕНЬ.sub(заменить, svg, count=1)


def _записать(прогон, родная, fname, dpi, format, transparent, кв):
    """savefig: формат — по format= или расширению; растр — через microimg."""
    организм = прогон.milieu.organism
    if not isinstance(fname, str) or not fname:
        raise FacadeRefusal("type", "savefig needs a file name, such as 'plot.png'")
    if format is not None and not isinstance(format, str):
        raise FacadeRefusal("type", "format must be text, such as 'png'")
    расш = fname.rsplit(".", 1)[-1].lower() if "." in fname.rsplit("/", 1)[-1] else ""
    вид = _ФОРМАТЫ.get((format or расш).lower())
    if вид is None:
        raise FacadeRefusal("value", "this format cannot be saved here; use a name ending "
                                     "in .png, .jpg or .svg, or format='png'")
    кв = dict(кв)
    качество = 75
    pil = кв.pop("pil_kwargs", None)
    if isinstance(pil, dict) and "quality" in pil:
        качество = pil["quality"]
    if not isinstance(качество, int) or isinstance(качество, bool) or not 1 <= качество <= 100:
        raise FacadeRefusal("value", "JPEG quality must be a whole number from 1 to 100")
    svg = _метод(организм, родная.savefig, fname, **кв)
    _оплатить_текст(организм, svg)
    if transparent:
        svg = _ФОН.sub(r"\1none\3", svg, count=1)
    if вид == "svg":
        прогон.milieu.sfs.write_bytes(fname, svg.encode("utf-8"))
        return None
    if not _РАСТР:
        raise FacadeRefusal("value", "raster output is not available here; save to a "
                                     "'.svg' name, which writes the vector directly")
    исходный = прогон.dpi.get(id(родная), 100)
    if dpi is None or dpi == "figure":
        множитель = 1.0
    else:
        if isinstance(dpi, bool) or not isinstance(dpi, (int, float)) or not dpi > 0:
            raise FacadeRefusal("value", "dpi must be a positive number, such as 150")
        точек = int(dpi)
        организм.stress_magnitude(точек, 17)
        организм.stress(точек)
        множитель = float(dpi) / float(исходный)
    # fit_max=None: размер — как заказан. По умолчанию microimg ужимает всё, что больше 2048
    # по стороне, и savefig(dpi=300) молча выходил меньше.
    холст = _растр(организм, _img.render_svg, _в_масштабе(svg, множитель), fit_max=None)
    кадр = холст.to_frame() if hasattr(холст, "to_frame") else холст
    if вид == "png":
        данные = _растр(организм, _img.encode_png, кадр)
    else:
        # JPEG без прозрачности: на белое, как matplotlib (фон фигуры уже нарисован в SVG).
        основа = _img.Canvas(кадр.width, кадр.height, "bgra8")
        _растр(организм, основа.graphics).fill((255, 255, 255, 255))
        _растр(организм, основа.graphics).alpha_blit(_img.Canvas.from_frame(кадр), 0, 0)
        сплошной = _растр(организм, _img.convert, основа.to_frame(), "bgr8")
        данные = _растр(организм, _img.encode_jpeg, сплошной, quality=качество)
    прогон.milieu.sfs.write_bytes(fname, bytes(данные))
    return None


def _сетка(прогон, оси):
    """Оси либы из subplots → значения языка: Axes, список или список строк."""
    if hasattr(оси, "shape"):
        форма = оси.shape() if callable(оси.shape) else оси.shape
        строки, столбцы = форма
        return [[прогон.ось(оси[i, j]) for j in range(столбцы)] for i in range(строки)]
    if hasattr(оси, "flatten"):
        return [прогон.ось(о) for о in оси.flatten()]
    return прогон.ось(оси)


# Методы рисования: одинаковы у plt (на текущих осях) и у Axes. Имя → описание.
_РИСОВАНИЕ = {
    "plot": "Draw lines and/or markers: plot(y), plot(x, y), plot(x, y, 'r--o'); several "
            "series as plot(x1, y1, x2, y2). Keywords: color, linewidth/lw, linestyle/ls, "
            "marker, markersize/ms, alpha, label.",
    "scatter": "Scatter plot of points at x, y. s is marker size, c colour; marker, alpha, "
               "edgecolors, label.",
    "bar": "Vertical bars: bar(x, height, width=0.8, bottom=None); x may be category names. "
           "color, edgecolor, linewidth, alpha, label, align.",
    "barh": "Horizontal bars: barh(y, width, height=0.8, left=None).",
    "hist": "Histogram of values: hist(x, bins=10); density, color, edgecolor, alpha, label.",
    "pie": "Pie chart of values: pie(x, labels=None, colors=None); autopct='%1.1f%%', "
           "startangle, explode.",
    "fill_between": "Fill the area between two curves: fill_between(x, y1, y2=0); color, "
                    "alpha, label.",
    "step": "Step plot: step(x, y, where='pre'|'post'|'mid').",
    "errorbar": "Points with error bars: errorbar(x, y, yerr=None, xerr=None); fmt, capsize.",
    "stackplot": "Stacked areas: stackplot(x, y1, y2, ..., labels=[...]).",
    "boxplot": "Box plot of one or more groups of values: boxplot(data, positions=None); "
               "labels.",
    "violinplot": "Violin plot of one or more groups: violinplot(dataset, positions=None).",
    "imshow": "fields::Show a 2D grid of numbers as an image: imshow(X, cmap='viridis').",
    "contour": "fields::Contour lines of a 2D grid of numbers: contour(Z, levels=8).",
    "contourf": "fields::Filled contours of a 2D grid of numbers: contourf(Z, levels=8).",
    "hexbin": "fields::Hexagonal binning of points: hexbin(x, y, gridsize=20).",
    "quiver": "fields::Arrows at points: quiver(x, y, u, v).",
    "axhline": "Horizontal line across the axes: axhline(y=0, color=..., linestyle=...).",
    "axvline": "Vertical line across the axes: axvline(x=0, color=..., linestyle=...).",
    "text": "Write text at data coordinates: text(x, y, s); fontsize, color, ha. $...$ "
            "inside is mathematics.",
}


def _один_цвет(значение):
    """Один цвет: имя, '#hex' или кортеж из 3–4 чисел."""
    if isinstance(значение, str):
        return True
    return (isinstance(значение, (list, tuple)) and len(значение) in (3, 4)
            and all(isinstance(ч, (int, float)) and not isinstance(ч, bool) for ч in значение))


def _цвета_списком(значение, n):
    """Список цветов по элементу (столбцу, точке): n штук, каждый — один цвет. Кортеж из 3–4
    чисел — это ОДИН цвет, даже если элементов тоже 3 (как и решает matplotlib для color=)."""
    if not isinstance(значение, (list, tuple)) or len(значение) != n or n == 0:
        return False
    if _один_цвет(значение) and not any(isinstance(ч, (list, tuple, str)) for ч in значение):
        return False
    return all(_один_цвет(ч) for ч in значение)


def _рисовать(организм, оси, имя, args, kwargs, прогон=None):
    _рисовать_как_есть(организм, оси, имя, args, kwargs)
    if имя in ("bar", "barh") and прогон is not None and id(оси) not in прогон.подписи:
        # Как matplotlib: значения над столбцами — только по bar_label().
        _метод(организм, оси.bar_label, False)
    return None


def _рисовать_как_есть(организм, оси, имя, args, kwargs):
    """Вызов метода рисования либы, с тем, чего она сама не умеет, а matplotlib — да:

    * `bar`/`barh` с цветом на каждый столбец (`color=[...]`) — раскладывается на вызовы по
      одному цвету: каждый раз все категории, а высоты, кроме своей, — нули. Так подписи
      категорий остаются на месте, а столбец рисуется своим цветом;
    * `scatter` с цветом на каждую точку (`c=[...]` или `color=[...]`) — точки
      группируются по цвету, по вызову на группу;
    * `scatter` с числами в `c` (раскраска по шкале) — честный отказ с рецептом: либа
      прочла бы три числа как ОДИН цвет RGB и молча раскрасила всё им."""
    args = _родное(args)
    kwargs = _родные_кв(kwargs)
    функция = getattr(оси, имя)
    if имя in ("bar", "barh") and len(args) >= 2 and isinstance(args[1], (list, tuple)):
        n = len(args[1])
        ключи = [к for к in ("color", "edgecolor") if _цвета_списком(kwargs.get(к), n)]
        if ключи:
            подпись = kwargs.pop("label", None)
            места = args[0] if isinstance(args[0], (list, tuple)) else None
            категории = (места is not None and len(места) == n
                         and all(isinstance(м, str) for м in места))
            for i in range(n):
                организм.stress(1)
                свои = dict(kwargs)
                for к in ключи:
                    свои[к] = kwargs[к][i]
                if i == 0 and подпись is not None:
                    свои["label"] = подпись
                if имя == "bar" and места is not None and len(места) == n:
                    # Вертикальные: каждый столбец на своём месте; категории — подписями тиков.
                    _метод(организм, функция, [i if категории else места[i]], [args[1][i]],
                           *args[2:], **свои)
                else:
                    высоты = [в if j == i else 0 for j, в in enumerate(args[1])]
                    _метод(организм, функция, args[0], высоты, *args[2:], **свои)
            if имя == "bar" and категории:
                _метод(организм, оси.set_xticks, list(range(n)), list(места))
            return None
    if имя == "scatter" and len(args) >= 2 and isinstance(args[0], (list, tuple)):
        n = len(args[0])
        ключ = "c" if "c" in kwargs else ("color" if "color" in kwargs else None)
        if ключ is None and len(args) >= 4:
            ключ, kwargs = "c", dict(kwargs, c=args[3])
            args = args[:3]
        значение = kwargs.get(ключ) if ключ else None
        if (isinstance(значение, (list, tuple)) and len(значение) == n and n > 0
                and all(isinstance(ч, (int, float)) and not isinstance(ч, bool) for ч in значение)
                and not (n in (3, 4) and _один_цвет(значение) and "cmap" not in kwargs)):
            raise FacadeRefusal("value", "c= with one number per point (colouring by value) is "
                                         "not available here; give a colour per point instead, "
                                         "such as c=['red', 'blue', ...], or one colour")
        if _цвета_списком(значение, n):
            группы = {}
            for i, ц in enumerate(значение):
                организм.stress(1)
                группы.setdefault(ц if isinstance(ц, str) else tuple(ц), []).append(i)
            подпись = kwargs.pop("label", None)
            размеры = kwargs.pop("s", args[2] if len(args) >= 3 else None)
            первая = True
            for цвет, номера in группы.items():
                свои = dict(kwargs)
                свои[ключ] = цвет
                if isinstance(размеры, (list, tuple)) and len(размеры) == n:
                    свои["s"] = [размеры[i] for i in номера]
                elif размеры is not None:
                    свои["s"] = размеры
                if первая and подпись is not None:
                    свои["label"] = подпись
                первая = False
                _метод(организм, функция, [args[0][i] for i in номера],
                       [args[1][i] for i in номера], **свои)
            return None
    _метод(организм, функция, *args, **kwargs)
    return None


def _на_осях(имя):
    """Метод рисования: у Axes — на себе, у plt — на текущих осях."""
    описание = _РИСОВАНИЕ[имя]

    @typhon_visible(описание)
    def метод(self, *args, **kwargs):
        self.milieu.organism.stress(1)
        _рисовать(self.milieu.organism, self._оси_для_рисования(), имя, args, kwargs,
                  _прогон(self.milieu))
        return None
    метод.__name__ = имя
    метод.__qualname__ = имя
    метод.__annotations__ = {"return": None}
    return метод


# ═════════════════════════ plt ═════════════════════════

@typhon_type
class Style:
    """`plt.style`: темы оформления либы под именами matplotlib."""

    TYPHON_DESCRIPTION = ("plt.style: choose the look of figures made from now on, as "
                          "plt.style.use('ggplot').")

    # matplotlib → тема либы. Прочие имена matplotlib (seaborn-v0_8-…, bmh, dark_background)
    # — отказ со списком, а не тихий откат.
    ТЕМЫ = {"default": "default", "classic": "default", "ggplot": "ggplot",
            "fivethirtyeight": "fivethirtyeight", "clean": "clean"}

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("Use a style for figures made from now on: 'default', 'ggplot', "
                    "'fivethirtyeight' or 'clean' (this library's own, the default here).")
    def use(self, style: str) -> None:
        self.milieu.organism.stress(1)
        if not isinstance(style, str) or style not in Style.ТЕМЫ:
            raise FacadeRefusal("value", "style must be one of 'default', 'ggplot', "
                                         "'fivethirtyeight', 'clean'")
        прогон = _прогон(self.milieu)
        _метод(self.milieu.organism, прогон.сессия.set_style_profile, Style.ТЕМЫ[style])
        return None

    @typhon_visible("The style names available here.")
    def available(self) -> list:
        self.milieu.organism.stress(1)
        return sorted(Style.ТЕМЫ)


@typhon_type
class Pyplot:
    """`plt` — matplotlib.pyplot над Session либы."""

    TYPHON_DESCRIPTION = (
        "matplotlib.pyplot, ready as plt (no import needed). Draw with plt.plot(...) on the "
        "current axes, or get objects with fig, ax = plt.subplots() and draw with ax.plot(...). "
        "Save with plt.savefig('chart.png'). Figures stay in memory until closed: "
        "plt.close() after saving, plt.close('all') at the end of a loop.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    # ── внутреннее ──

    def _прогон(self):
        return _прогон(self.milieu)

    def _оси_для_рисования(self):
        return _метод(self.milieu.organism, self._прогон().сессия.gca)

    def _текущая(self):
        return _метод(self.milieu.organism, self._прогон().сессия.gcf)

    # ── фигуры ──

    @typhon_visible(
        "Create a new figure and make it current: figure(figsize=(8, 5), dpi=100, "
        "facecolor='white'). Size is in inches. Returns the Figure.")
    def figure(self, num: object = None, figsize: object = None, dpi: object = 100,
               facecolor: object = None, **kwargs) -> "Figure":
        self.milieu.organism.stress(1)
        прогон = self._прогон()
        родная = _метод(self.milieu.organism, прогон.сессия.figure, figsize=_родное(figsize),
                        dpi=dpi, facecolor=facecolor, **_родные_кв(kwargs))
        return прогон.фигура(родная, dpi)

    @typhon_visible(
        "Create a figure and a grid of axes, like matplotlib: fig, ax = plt.subplots() gives "
        "one Axes; fig, axes = plt.subplots(1, 3) a list; fig, axes = plt.subplots(2, 2) a "
        "list of rows — write axes[i][j] (NOT axes[i, j]); for all of them in order use "
        "fig.get_axes(). figsize=(w, h) in inches, dpi, projection='3d'.")
    def subplots(self, nrows: int = 1, ncols: int = 1, figsize: object = None,
                 dpi: object = 100, **kwargs) -> tuple:
        self.milieu.organism.stress(1)
        прогон = self._прогон()
        if "subplot_kw" in kwargs and isinstance(kwargs["subplot_kw"], dict):
            kwargs = dict(kwargs)
            kwargs.update(kwargs.pop("subplot_kw"))
        if kwargs.get("projection") == "3d":
            kwargs["projection"] = "threed"
        родная, оси = _метод(self.milieu.organism, прогон.сессия.subplots, nrows, ncols,
                             figsize=_родное(figsize), dpi=dpi, **_родные_кв(kwargs))
        return (прогон.фигура(родная, dpi), _сетка(прогон, оси))

    @typhon_visible(
        "Add one cell of a grid to the current figure and make it current: subplot(2, 2, 1) "
        "or subplot(221). projection='3d' or 'polar'. Returns the Axes.")
    def subplot(self, *args, projection: str = None) -> "Axes":
        self.milieu.organism.stress(1)
        if len(args) == 1 and isinstance(args[0], int) and 111 <= args[0] <= 999:
            args = (args[0] // 100, args[0] // 10 % 10, args[0] % 10)
        прогон = self._прогон()
        проекция = {"3d": "threed", None: "rectilinear"}.get(projection, projection)
        родная = _метод(self.milieu.organism, прогон.сессия.subplot, *args, projection=проекция)
        return прогон.ось(родная)

    @typhon_visible("The current Figure, creating one if there is none.")
    def gcf(self) -> "Figure":
        self.milieu.organism.stress(1)
        return self._прогон().фигура(self._текущая())

    @typhon_visible("The current Axes, creating them if there are none.")
    def gca(self) -> "Axes":
        self.milieu.organism.stress(1)
        return self._прогон().ось(self._оси_для_рисования())

    @typhon_visible("Make these Axes (and their figure) current: sca(ax).")
    def sca(self, ax: "Axes") -> None:
        self.milieu.organism.stress(1)
        if not isinstance(ax, Axes):
            raise FacadeRefusal("type", "sca expects Axes, such as one from plt.subplots()")
        _метод(self.milieu.organism, self._прогон().сессия.sca, ax._родное)
        return None

    @typhon_visible(
        "Close a figure and free its memory: close() the current one, close(fig) that one, "
        "close('all') every figure.")
    def close(self, fig: object = None) -> None:
        self.milieu.organism.stress(1)
        прогон = self._прогон()
        if fig is not None and not isinstance(fig, (str, Figure)):
            raise FacadeRefusal("type", "close takes nothing, a Figure, or 'all'")
        if isinstance(fig, Figure):
            fig.close()
            return None
        цели = (list(прогон.фигуры.values()) if fig == "all" else [])
        _метод(self.milieu.organism, прогон.сессия.close, fig)
        for родная, обёртка in цели:
            обёртка._закрыта = True
            прогон.забыть(родная)
        return None

    @typhon_visible("Save the current figure: savefig('chart.png', dpi=150, "
                    "bbox_inches='tight'). The extension picks the format — .png and .jpg "
                    "are images, .svg is vector; or format='png'. transparent=True keeps the "
                    "background clear (PNG, SVG). JPEG quality: pil_kwargs={'quality': 90}.")
    def savefig(self, fname: object = None, dpi: object = None, format: object = None,
                transparent: bool = False, **kwargs) -> None:
        self.milieu.organism.stress(1)
        прогон = self._прогон()
        return _записать(прогон, self._текущая(), fname, dpi, format, transparent, kwargs)

    @typhon_visible("Nothing to display here: there is no screen. Save with savefig instead. "
                    "Returns None, as matplotlib does with a non-interactive backend.")
    def show(self, **kwargs) -> None:
        self.milieu.organism.stress(1)
        return None

    @typhon_visible("Margins are always fitted to the labels here, so this changes nothing; "
                    "it is accepted so that scripts written for matplotlib run as they are.")
    def tight_layout(self, **kwargs) -> None:
        self.milieu.organism.stress(1)
        return None

    # ── рисование на текущих осях ──

    plot = _на_осях("plot")
    scatter = _на_осях("scatter")
    bar = _на_осях("bar")
    barh = _на_осях("barh")
    hist = _на_осях("hist")
    pie = _на_осях("pie")
    fill_between = _на_осях("fill_between")
    step = _на_осях("step")
    errorbar = _на_осях("errorbar")
    stackplot = _на_осях("stackplot")
    boxplot = _на_осях("boxplot")
    violinplot = _на_осях("violinplot")
    imshow = _на_осях("imshow")
    contour = _на_осях("contour")
    contourf = _на_осях("contourf")
    hexbin = _на_осях("hexbin")
    quiver = _на_осях("quiver")
    axhline = _на_осях("axhline")
    axvline = _на_осях("axvline")
    text = _на_осях("text")

    # ── подписи и оформление текущих осей ──

    @typhon_visible("Label of the x axis of the current axes: xlabel('time, s').")
    def xlabel(self, xlabel: str, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._прогон().сессия.xlabel, xlabel, **kwargs)

    @typhon_visible("Label of the y axis of the current axes: ylabel('value').")
    def ylabel(self, ylabel: str, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._прогон().сессия.ylabel, ylabel, **kwargs)

    @typhon_visible("Title of the current axes: title('Sales'); fontsize, color. $...$ inside "
                    "is mathematics.")
    def title(self, label: str, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._прогон().сессия.title, label, **kwargs)

    @typhon_visible("Limits of the x axis: xlim(0, 10) or xlim((0, 10)); with no arguments "
                    "returns the current (left, right).")
    def xlim(self, *args, **kwargs) -> object:
        self.milieu.organism.stress(1)
        if len(args) == 1 and isinstance(args[0], (list, tuple)):
            args = tuple(args[0])
        return _метод(self.milieu.organism, self._прогон().сессия.xlim, *args, **kwargs)

    @typhon_visible("Limits of the y axis: ylim(0, 5) or ylim((0, 5)); with no arguments "
                    "returns the current (bottom, top).")
    def ylim(self, *args, **kwargs) -> object:
        self.milieu.organism.stress(1)
        if len(args) == 1 and isinstance(args[0], (list, tuple)):
            args = tuple(args[0])
        return _метод(self.milieu.organism, self._прогон().сессия.ylim, *args, **kwargs)

    @typhon_visible("Scale of the x axis: xscale('linear' | 'log' | 'symlog' | 'logit').")
    def xscale(self, value: str, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._прогон().сессия.xscale, value, **kwargs)

    @typhon_visible("Scale of the y axis: yscale('linear' | 'log' | 'symlog' | 'logit').")
    def yscale(self, value: str, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._прогон().сессия.yscale, value, **kwargs)

    @typhon_visible("Tick positions and optional labels on the x axis: xticks([0, 1, 2], "
                    "['a', 'b', 'c'], rotation=45).")
    def xticks(self, ticks: object = None, labels: object = None, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._прогон().сессия.xticks, ticks, labels, **kwargs)

    @typhon_visible("Grid lines on the current axes: grid(True), grid(axis='y', alpha=0.3).")
    def grid(self, visible: object = True, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._прогон().сессия.grid, visible, **kwargs)

    @typhon_visible("Show the legend of the series that have a label=: legend(), "
                    "legend(loc='upper left'). Labels come from label= in plot, bar and the rest.")
    def legend(self, *args, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _легенда(self.milieu.organism, self._прогон().сессия.legend, args, kwargs)

    @typhon_visible("Write each bar's value above it: bar_label(bars) or bar_label(fmt='%.1f') "
                    "after bar() on the current axes.")
    def bar_label(self, container: object = None, fmt: object = None, **kwargs) -> None:
        self.milieu.organism.stress(1)
        прогон = self._прогон()
        прогон.подписи.add(id(self._оси_для_рисования()))
        _метод(self.milieu.organism, прогон.сессия.bar_label, True, fmt=fmt, **kwargs)

    # ── оформление и вспомогательное ──

    @property
    @typhon_visible("Styles, as in matplotlib: plt.style.use('ggplot').")
    def style(self) -> "Style":
        self.milieu.organism.stress(1)
        return Style(self.milieu)

    @typhon_visible("style::Evenly spaced numbers, a stand-in for numpy.linspace: "
                    "linspace(0, 10, 50). Returns a list.")
    def linspace(self, start: float, stop: float, num: int = 50, endpoint: bool = True) -> list:
        self.milieu.organism.stress(1)
        return _метод(self.milieu.organism, self._прогон().сессия.linspace, start, stop, num,
                      endpoint)

    @typhon_visible("style::Numbers from start up to stop by step, a stand-in for "
                    "numpy.arange. Returns a list.")
    def arange(self, start: float, stop: float = None, step: float = 1) -> list:
        self.milieu.organism.stress(1)
        return _метод(self.milieu.organism, self._прогон().сессия.arange, start, stop, step)

    @typhon_visible("style::How numbers on the axes are written: set_number_format('plain' "
                    "| 'thousands' | 'percent' | 'sci' | 'eng', axis='both'). NOT part of "
                    "matplotlib.")
    def set_number_format(self, fmt: str, axis: str = "both") -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._прогон().сессия.set_number_format, fmt, axis)

    @typhon_visible("formula::Render a LaTeX formula to a standalone SVG document: "
                    "math_to_svg(r'\\frac{a}{b}', size=16). NOT part of matplotlib.")
    def math_to_svg(self, src: str, size: float = 16, color: str = "#000000",
                    display: bool = False) -> str:
        self.milieu.organism.stress(1)
        if not isinstance(src, str):
            raise FacadeRefusal("type", "the formula must be text")
        _оплатить_текст(self.milieu.organism, src)
        return _либа(self.milieu.organism, _plot.math_to_svg, src, size=size, color=color,
                     display=display)

    @typhon_visible("formula::Width, height and depth of a formula in pixels, without "
                    "drawing it. NOT part of matplotlib.")
    def math_metrics(self, src: str, size: float = 16) -> tuple:
        self.milieu.organism.stress(1)
        if not isinstance(src, str):
            raise FacadeRefusal("type", "the formula must be text")
        _оплатить_текст(self.milieu.organism, src)
        return tuple(_либа(self.milieu.organism, _plot.math_metrics, src, size=size))


def _легенда(организм, функция, args, kwargs):
    """legend(): подписи — из label= серий. legend(['a', 'b']) задним числом либа не умеет —
    отказ с рецептом, а не молча."""
    if args and isinstance(args[0], (list, tuple)):
        raise FacadeRefusal("value", "give each series its label when drawing it — "
                                     "plot(x, y, label='a') — then call legend()")
    if args and isinstance(args[0], str) and "loc" not in kwargs:
        kwargs = dict(kwargs, loc=args[0])
    _метод(организм, функция, **kwargs)


# ═════════════════════════ фигура ═════════════════════════

@typhon_type
class Figure:
    """Фигура либы. Живёт до закрытия: её дерево SVG занимает память, и это заряжено либой
    в организм прогона; `close` — освобождение."""

    TYPHON_DESCRIPTION = ("A figure: the drawing surface that holds axes. Save it with "
                          "fig.savefig('x.png'); close it with fig.close() or plt.close(fig) "
                          "when done, or it stays in memory to the end of the script.")

    def __init__(self, milieu, родная=None, прогон=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._родное = родная
        self._прогон = прогон
        self._закрыта = False

    def _живая(self):
        if self._закрыта or self._родное is None:
            raise FacadeRefusal("value", "this figure is closed; make a new one with "
                                         "plt.figure() or plt.subplots()")
        return self._родное

    @typhon_visible("Add axes to this figure: add_subplot(111), add_subplot(2, 2, 1), "
                    "add_subplot(projection='3d'). Returns the Axes.")
    def add_subplot(self, *args, projection: str = None, **kwargs) -> "Axes":
        self.milieu.organism.stress(1)
        if len(args) == 1 and isinstance(args[0], int) and 111 <= args[0] <= 999:
            args = (args[0] // 100, args[0] // 10 % 10, args[0] % 10)
        проекция = {"3d": "threed", None: "rectilinear"}.get(projection, projection)
        родная = _метод(self.milieu.organism, self._живая().add_subplot, *args,
                        projection=проекция, **kwargs)
        return self._прогон.ось(родная)

    @typhon_visible("Add axes at a rectangle given as fractions of the figure: "
                    "add_axes([left, bottom, width, height]). Returns the Axes.")
    def add_axes(self, rect: list, projection: str = None) -> "Axes":
        self.milieu.organism.stress(1)
        проекция = {"3d": "threed", None: "rectilinear"}.get(projection, projection)
        родная = _метод(self.milieu.organism, self._живая().add_axes, _родное(rect),
                        projection=проекция)
        return self._прогон.ось(родная)

    @typhon_visible("All the axes of this figure, in order, as a list.")
    def get_axes(self) -> list:
        self.milieu.organism.stress(1)
        return [self._прогон.ось(о) for о in _метод(self.milieu.organism, self._живая().get_axes)]

    @property
    @typhon_visible("All the axes of this figure, in order, as a list: fig.axes.")
    def axes(self) -> list:
        self.milieu.organism.stress(1)
        return [self._прогон.ось(о) for о in _метод(self.milieu.organism, self._живая().get_axes)]

    @typhon_visible("Save this figure: savefig('chart.png', dpi=150, bbox_inches='tight'). "
                    "The extension picks the format: .png, .jpg, .svg; or format='png'.")
    def savefig(self, fname: object = None, dpi: object = None, format: object = None,
                transparent: bool = False, **kwargs) -> None:
        self.milieu.organism.stress(1)
        return _записать(self._прогон, self._живая(), fname, dpi, format, transparent, kwargs)

    @typhon_visible("Margins are always fitted to the labels here, so this changes nothing; "
                    "accepted so that matplotlib scripts run as they are.")
    def tight_layout(self, **kwargs) -> None:
        self.milieu.organism.stress(1)
        return None

    @typhon_visible("This figure as SVG text, without writing a file. NOT part of matplotlib.")
    def to_svg(self) -> str:
        self.milieu.organism.stress(1)
        svg = _метод(self.milieu.organism, self._живая().to_svg)
        _оплатить_текст(self.milieu.organism, svg)
        return svg

    @typhon_visible("Lines the library wrote about this figure — keywords it ignored, "
                    "formula slips. NOT part of matplotlib.")
    def warnings(self) -> list:
        self.milieu.organism.stress(1)
        return list(self._живая().warnings)

    @typhon_visible("Close this figure and free its memory. Closing twice is harmless.")
    @typhon_release
    def close(self) -> None:
        self.milieu.organism.stress(1)
        if self._закрыта or self._родное is None:
            return None
        self._закрыта = True
        родная = self._родное
        self._прогон.забыть(родная)
        родная.close()
        return None


# ═════════════════════════ оси ═════════════════════════

@typhon_type
class Axes:
    """Оси либы: рисование и подписи, как у matplotlib Axes."""

    TYPHON_DESCRIPTION = ("One plotting area inside a figure, as matplotlib Axes: "
                          "ax.plot(...), ax.set_title(...), ax.set_xlabel(...), ax.legend().")

    def __init__(self, milieu, родная=None, прогон=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._родное = родная
        self._прогон = прогон

    def _оси_для_рисования(self):
        return self._родное

    plot = _на_осях("plot")
    scatter = _на_осях("scatter")
    bar = _на_осях("bar")
    barh = _на_осях("barh")
    hist = _на_осях("hist")
    pie = _на_осях("pie")
    fill_between = _на_осях("fill_between")
    step = _на_осях("step")
    errorbar = _на_осях("errorbar")
    stackplot = _на_осях("stackplot")
    boxplot = _на_осях("boxplot")
    violinplot = _на_осях("violinplot")
    imshow = _на_осях("imshow")
    contour = _на_осях("contour")
    contourf = _на_осях("contourf")
    hexbin = _на_осях("hexbin")
    quiver = _на_осях("quiver")
    axhline = _на_осях("axhline")
    axvline = _на_осях("axvline")
    text = _на_осях("text")

    @typhon_visible("Label of the x axis: set_xlabel('time, s').")
    def set_xlabel(self, xlabel: str, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._родное.set_xlabel, xlabel, **kwargs)

    @typhon_visible("Label of the y axis: set_ylabel('value').")
    def set_ylabel(self, ylabel: str, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._родное.set_ylabel, ylabel, **kwargs)

    @typhon_visible("Title of these axes: set_title('Sales'); fontsize, color.")
    def set_title(self, label: str, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._родное.set_title, label, **kwargs)

    @typhon_visible("Limits of the x axis: set_xlim(0, 10) or set_xlim((0, 10)).")
    def set_xlim(self, *args, **kwargs) -> None:
        self.milieu.organism.stress(1)
        if len(args) == 1 and isinstance(args[0], (list, tuple)):
            args = tuple(args[0])
        _метод(self.milieu.organism, self._родное.set_xlim, *args, **kwargs)

    @typhon_visible("Limits of the y axis: set_ylim(0, 5) or set_ylim((0, 5)).")
    def set_ylim(self, *args, **kwargs) -> None:
        self.milieu.organism.stress(1)
        if len(args) == 1 and isinstance(args[0], (list, tuple)):
            args = tuple(args[0])
        _метод(self.milieu.organism, self._родное.set_ylim, *args, **kwargs)

    @typhon_visible("Scale of the x axis: set_xscale('log').")
    def set_xscale(self, value: str, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._родное.set_xscale, value, **kwargs)

    @typhon_visible("Scale of the y axis: set_yscale('log').")
    def set_yscale(self, value: str, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._родное.set_yscale, value, **kwargs)

    @typhon_visible("Tick positions on the x axis, with optional labels: set_xticks([0, 1, 2], "
                    "labels=['a', 'b', 'c']).")
    def set_xticks(self, ticks: object, labels: object = None, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._родное.set_xticks, ticks, labels, **kwargs)

    @typhon_visible("Set several properties at once, as matplotlib ax.set(): "
                    "set(title=..., xlabel=..., ylabel=..., xlim=(a, b), ylim=(a, b), "
                    "xscale=..., yscale=...).")
    def set(self, **kwargs) -> None:
        self.milieu.organism.stress(1)
        что = {"title": "set_title", "xlabel": "set_xlabel", "ylabel": "set_ylabel",
               "xlim": "set_xlim", "ylim": "set_ylim", "xscale": "set_xscale",
               "yscale": "set_yscale", "xticks": "set_xticks"}
        for ключ in kwargs:
            if ключ not in что:
                raise FacadeRefusal("value", "set() takes title, xlabel, ylabel, xlim, ylim, "
                                             "xscale, yscale, xticks")
        for ключ, значение in kwargs.items():
            self.milieu.organism.stress(1)
            if ключ in ("xlim", "ylim") and isinstance(значение, (list, tuple)):
                _метод(self.milieu.organism, getattr(self._родное, что[ключ]), *значение)
            else:
                _метод(self.milieu.organism, getattr(self._родное, что[ключ]), значение)
        return None

    @typhon_visible("Grid lines: grid(True), grid(axis='y', alpha=0.3).")
    def grid(self, visible: object = True, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._родное.grid, visible, **kwargs)

    @typhon_visible("Show the legend of the series drawn with label=: legend(), "
                    "legend(loc='upper left').")
    def legend(self, *args, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _легенда(self.milieu.organism, self._родное.legend, args, kwargs)

    @typhon_visible("Write each bar's value above it: ax.bar_label(bars) or "
                    "ax.bar_label(fmt='%.1f') after ax.bar().")
    def bar_label(self, container: object = None, fmt: object = None, **kwargs) -> None:
        self.milieu.organism.stress(1)
        self._прогон.подписи.add(id(self._родное))
        _метод(self.milieu.organism, self._родное.bar_label, True, fmt=fmt, **kwargs)

    @typhon_visible("The figure these axes belong to: ax.get_figure().")
    def get_figure(self) -> "Figure":
        self.milieu.organism.stress(1)
        return self._прогон.фигура(self._родное.figure)

    # ── 3D ──

    @typhon_visible("mpl3d::3D surface of a 2D grid of heights: plot_surface(Z, cmap='viridis'). "
                    "Axes made with projection='3d'.")
    def plot_surface(self, data: list, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._родное.plot_surface, _родное(data), **kwargs)

    @typhon_visible("mpl3d::3D wireframe of a 2D grid of heights: plot_wireframe(Z).")
    def plot_wireframe(self, data: list, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._родное.plot_wireframe, _родное(data), **kwargs)

    @typhon_visible("mpl3d::A 3D line through points: plot3D(xs, ys, zs).")
    def plot3D(self, xs: list, ys: list, zs: list, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._родное.plot3D, xs, ys, zs, **kwargs)

    @typhon_visible("mpl3d::3D scatter of points: scatter3D(xs, ys, zs).")
    def scatter3D(self, xs: list, ys: list, zs: list, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._родное.scatter3D, xs, ys, zs, **kwargs)

    @typhon_visible("mpl3d::3D bars: bar3d(xs, ys, zs, dx=0.8, dy=0.8, dz=heights).")
    def bar3d(self, xs: list, ys: list, zs: list, dx: object = 0.8, dy: object = 0.8,
              dz: object = None, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._родное.bar3d, xs, ys, zs, dx, dy, dz, **kwargs)

    @typhon_visible("mpl3d::Camera angle of 3D axes: view_init(elev=30, azim=-60).")
    def view_init(self, elev: float = 30.0, azim: float = -60.0) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._родное.view_init, elev, azim)

    # ── расширения либы ──

    @typhon_visible("fields::A heatmap of a 2D grid of numbers with the colour scale: "
                    "heatmap(data, cmap='viridis'). NOT part of matplotlib (seaborn has one).")
    def heatmap(self, data: list, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._родное.heatmap, _родное(data), **kwargs)

    @typhon_visible("style::How numbers on these axes are written: set_number_format("
                    "'thousands' | 'percent' | 'sci' | 'eng' | 'plain', axis='both'). NOT part "
                    "of matplotlib.")
    def set_number_format(self, fmt: str, axis: str = "both") -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._родное.set_number_format, fmt, axis)


# ═════════════════════════ sns ═════════════════════════

def _sns(milieu):
    return _прогон(milieu).сессия.sns


_SNS = {
    "lineplot": "A line through the mean of repeated y at each x, with a confidence band: "
                "lineplot(x=[...], y=[...]) or lineplot(data={'x': [...], 'y': [...]}, x='x', "
                "y='y', hue=...).",
    "scatterplot": "Points at x, y: scatterplot(x=..., y=..., hue=..., data=...).",
    "barplot": "Bars of the group mean with an error bar: barplot(x=..., y=..., data=...).",
    "histplot": "Histogram with seaborn's automatic bins: histplot(x or data, bins='auto', "
                "kde=True for a density curve).",
    "kdeplot": "Smooth density curve of values: kdeplot(x, fill=True).",
    "heatmap": "Heatmap of a 2D grid of numbers: heatmap(data, annot=True, cmap='viridis').",
    "boxplot": "Box plot: boxplot(x=..., y=..., data=...).",
    "violinplot": "Violin plot: violinplot(x=..., y=..., data=...).",
}


def _sns_метод(имя):
    @typhon_visible(_SNS[имя] + " Draws on the current plt axes, or on ax=; returns the Axes.")
    def метод(self, *args, **kwargs):
        self.milieu.organism.stress(1)
        прогон = _прогон(self.milieu)
        args, kwargs = _родное(args), _родные_кв(kwargs)
        if имя in ("boxplot", "violinplot"):
            # seaborn: boxplot(x=[числа]) — одна коробка. Либа ждёт список групп.
            args, kwargs = _одна_группа(args, kwargs)
        оси = _метод(self.milieu.organism, getattr(_sns(self.milieu), имя), *args, **kwargs)
        if оси is None:
            оси = _метод(self.milieu.organism, прогон.сессия.gca)
        return прогон.ось(оси)
    метод.__name__ = имя
    метод.__qualname__ = имя
    метод.__annotations__ = {"return": "Axes"}
    return метод


def _числа(значение):
    return (isinstance(значение, (list, tuple)) and len(значение) > 0
            and all(isinstance(ч, (int, float)) and not isinstance(ч, bool) for ч in значение))


def _одна_группа(args, kwargs):
    """seaborn пишет boxplot(x=[числа]) или boxplot(data=[числа]) — одна коробка; либа берёт
    только data= со списком групп. Ряд чисел → data=[[ряд]]; список групп — как есть."""
    kwargs = dict(kwargs)
    if args:
        kwargs.setdefault("data", args[0])
        args = tuple(args[1:])
    for ключ in ("x", "y"):
        if "data" not in kwargs and isinstance(kwargs.get(ключ), (list, tuple)):
            kwargs["data"] = kwargs.pop(ключ)
    if _числа(kwargs.get("data")):
        kwargs["data"] = [list(kwargs["data"])]
    return args, kwargs


@typhon_type
class Seaborn:
    """`sns` — seaborn поверх той же сессии, что и plt."""

    TYPHON_DESCRIPTION = (
        "seaborn, ready as sns (no import needed). Statistical plots on the same figures as "
        "plt: sns.histplot(values, kde=True); plt.title('...'); plt.savefig('x.png'). data= "
        "takes a dict of columns, with x= and y= naming them.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    lineplot = _sns_метод("lineplot")
    scatterplot = _sns_метод("scatterplot")
    barplot = _sns_метод("barplot")
    histplot = _sns_метод("histplot")
    kdeplot = _sns_метод("kdeplot")
    heatmap = _sns_метод("heatmap")
    boxplot = _sns_метод("boxplot")
    violinplot = _sns_метод("violinplot")

    @typhon_visible("Theme for figures made from now on: set_theme(style='whitegrid', "
                    "palette='deep'); styles darkgrid, whitegrid, dark, white, ticks.")
    def set_theme(self, *args, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, _sns(self.milieu).set_theme, *args, **kwargs)

    @typhon_visible("Same as set_theme(style=...), the older seaborn name: set_style('whitegrid').")
    def set_style(self, style: str = "darkgrid", **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, _sns(self.milieu).set_theme, style=style, **kwargs)


# ═════════════════════════ регистрация ═════════════════════════

ФАСАД = Facade(
    name="Matplotlib",
    description=("matplotlib.pyplot as plt and seaborn as sns, ready without import: line, "
                 "scatter, bar, pie charts, histograms, 3D, statistics; save as PNG, JPEG or "
                 "vector SVG. Mathematics in any label with $...$. More methods live in the "
                 "areas listed below; request an area by name to see them."),
    objects=[Pyplot, Figure, Axes, Style, Seaborn],
    entries={"plt": Pyplot, "sns": Seaborn},
    groups=[
        Group("fields", "2D fields and images: imshow, contour, contourf, hexbin, quiver, "
                        "heatmap"),
        Group("mpl3d", "3D: plot_surface, plot_wireframe, plot3D, scatter3D, bar3d, "
                       "view_init — on axes made with projection='3d'"),
        Group("style", "Numbers and helpers: set_number_format, linspace, arange"),
        Group("formula", "LaTeX formulas as standalone SVG: math_to_svg, math_metrics. An "
                         "extension, not part of matplotlib"),
    ],
)
