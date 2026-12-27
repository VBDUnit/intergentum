# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Фасад matplotlib над microplotlib и microimg для растра.

**Что видит модель.** `plt` и `sns` — точки входа, доступные также через
`import matplotlib.pyplot as plt` и `import seaborn as sns`. Пишет она
по памяти — `plt.subplots`, `ax.set_title`, `plt.savefig("x.png", dpi=150,
bbox_inches="tight")` — и это обязано работать.

**Кто что делает.** microplotlib строит график и отдаёт SVG-текст; файлов не пишет.
microimg растрирует SVG, когда скрипт просит PNG или JPEG. Шов — здесь: ни одна либа о
другой не знает (§1-bis регламента).

**pyplot = Session либы.** `Session` microplotlib повторяет pyplot: несколько фигур, текущая
фигура и оси, `close('all')`. Одна сессия на прогон, общая для `plt` и `sns` — иначе
`sns.histplot(...); plt.title(...); plt.savefig(...)` рисовали бы на разных фигурах.

**Общая сессия** принадлежит точкам входа прогона. Слабый индекс позволяет найти её по
среде и не продлевает жизнь прогону после освобождения объектов интерпретатором.

**Освобождение.** У самого `plt` метода освобождения нет и быть не может: `plt.close()` в
matplotlib закрывает ФИГУРУ, а освобождающий метод язык считает концом объекта — после
первого `plt.close()` весь `plt` был бы мёртв. Освобождается фигура: `fig.close()`,
`plt.close(fig)`, `plt.close('all')`; при сносе прогона — все фигуры, прошедшие в язык.
Неявная фигура (`plt.plot(...)` без `plt.figure()`) живёт до `plt.close()` или конца
прогона — как в matplotlib.

**Сетка осей.** Для нескольких осей subplots возвращает ndarray с парным индексом,
flat и ravel. Результат построения связан с исходными осями вплоть до их закрытия.
"""

import inspect
import weakref
import re

from _documents_runtime import (
    microimg as _img,
    ImageBudget as _ИмгМост,
    temporary as _temporary,
)

_ИМЕНА_КИТА = ("Facade", "FacadeRefusal", "Group", "typhon_release", "typhon_type",
               "typhon_visible", "typhon_getitem", "typhon_setitem", "typhon_iter",
               "typhon_len", "typhon_contains", "typhon_repr", "typhon_str", "typhon_exclude",
               "is_script_file", "script_file_write", "script_file_name")
try:
    from typhon_heavy import facade_kit as _кит
except ImportError:                                            # голый Python
    import facade_kit as _кит
(Facade, FacadeRefusal, Group, typhon_release, typhon_type, typhon_visible, typhon_getitem,
 typhon_setitem, typhon_iter, typhon_len, typhon_contains, typhon_repr, typhon_str,
 typhon_exclude, is_script_file, script_file_write, script_file_name) = (
    getattr(_кит, _и) for _и in _ИМЕНА_КИТА)

import microplotlib as _plot

_РАСТР = _img is not None


# ═════════════════════════ пороги по методу §10 канона ═════════════════════════
#
# В жизни: график к отчёту — несколько серий по сотням точек. Тяжёлый, но честный: плотный
# scatter в десятки тысяч точек, мелкая 3D-поверхность. Странное (×10): сотни тысяч точек в
# одной фигуре. Точку оплачивает сама либа (организм протянут); фасад платит за вызов и за
# разметку при записи — по знаку: SVG фигуры — десятки килознаков, это дёшево.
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

_ПРОГОНЫ = weakref.WeakValueDictionary()  # id среды → состояние действующего прогона


class _Прогон:
    """pyplot одного прогона: сессия либы и обёртки её фигур и осей (одна обёртка на объект,
    чтобы `plt.gca() is ax` было правдой)."""

    def __init__(self, milieu):
        self.milieu = milieu
        self.сессия = _либа(milieu.organism, _plot.Session)
        self.фигуры = {}          # id(фигуры либы) → (фигура либы, обёртка Figure)
        self.оси = {}             # id(осей либы) → (оси либы, обёртка Axes)
        self.dpi = {}             # id(фигуры либы) → dpi, с которым она создана
        self.тема = "clean"       # текущий стиль — чтобы plt.style.context вернул прежний
        self.rc = dict(_RC_УМОЛЧАНИЯ)

    def размер(self, figsize, dpi):
        """figsize и dpi новой фигуры: заданные в вызове, иначе из rcParams."""
        return (self.rc["figure.figsize"] if figsize is None else figsize,
                self.rc["figure.dpi"] if dpi is None else dpi)

    def неявная(self):
        """plt.plot(...) без фигуры: фигура заводится с размером из rcParams, как в
        matplotlib (иначе либа взяла бы свой)."""
        if getattr(self.сессия, "_figure", 1) is None:
            figsize, dpi = self.размер(None, None)
            родная = _метод(self.milieu.organism, self.сессия.figure, figsize=figsize, dpi=dpi)
            self.dpi[id(родная)] = dpi

    def стиль(self, имя_matplotlib):
        _метод(self.milieu.organism, self.сессия.set_style_profile, Style.ТЕМЫ[имя_matplotlib])
        self.тема = имя_matplotlib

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
        for ось in родная.axes_list:
            self.оси.pop(id(ось), None)
        self.фигуры.pop(id(родная), None)
        self.dpi.pop(id(родная), None)


def _прогон(milieu):
    state = _ПРОГОНЫ.get(id(milieu))
    if state is None:
        state = _Прогон(milieu)
        _ПРОГОНЫ[id(milieu)] = state
    return state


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
    файл = fname if is_script_file(fname) else None
    if файл is not None:
        fname = script_file_name(файл) or ""
    elif not isinstance(fname, str) or not fname:
        raise FacadeRefusal("type", "savefig needs a file name, such as 'plot.png', or a file "
                                    "opened with 'wb'")
    if format is not None and not isinstance(format, str):
        raise FacadeRefusal("type", "format must be text, such as 'png'")
    расш = fname.rsplit(".", 1)[-1].lower() if "." in fname.rsplit("/", 1)[-1] else ""
    вид = _ФОРМАТЫ.get((format or расш).lower())
    if вид is None:
        raise FacadeRefusal("value", "this format cannot be saved here; use a name ending "
                                     "in .png, .jpg or .svg, or format='png'")
    данные = _закодировать(прогон, родная, вид, dpi, transparent, кв)
    _в_файл(прогон.milieu, файл or fname, данные)


def _закодировать(прогон, родная, вид, dpi, transparent, кв):
    организм = прогон.milieu.organism
    if dpi is None:
        dpi = прогон.rc["savefig.dpi"]
    кв = dict(кв)
    качество = 75
    pil = кв.pop("pil_kwargs", None)
    if isinstance(pil, dict) and "quality" in pil:
        качество = pil["quality"]
    if not isinstance(качество, int) or isinstance(качество, bool) or not 1 <= качество <= 100:
        raise FacadeRefusal("value", "JPEG quality must be a whole number from 1 to 100")
    svg = _метод(организм, родная.savefig, **кв)
    _оплатить_текст(организм, svg)
    if transparent:
        svg = _ФОН.sub(r"\1none\3", svg, count=1)
    if вид == "svg":
        return svg.encode("utf-8")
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
    with _ИмгМост(организм) as мост:
        холст = _img.render_svg(_в_масштабе(svg, множитель), fit_max=None, homeostasis=мост)
        # The returned canvas is caller-owned. Keep it charged during encoding.
        with _temporary(организм, len(холст.data)):
            if вид == "png":
                with _temporary(организм, len(холст.data)):
                    данные = _img.encode_png(холст.to_frame(), homeostasis=мост)
            else:
                основа = _img.Canvas(холст.width, холст.height, "bgra8", homeostasis=мост)
                with _temporary(организм, len(основа.data)):
                    слой = основа.graphics(organism=мост)
                    слой.fill((255, 255, 255, 255))
                    слой.alpha_blit(холст, 0, 0)
                    with _temporary(организм, len(основа.data)):
                        сплошной = _img.convert(основа.to_frame(), "bgr8", homeostasis=мост)
                    with _temporary(организм, len(сплошной.data)):
                        данные = _img.encode_jpeg(сплошной, homeostasis=мост, quality=качество)
    return bytes(данные)


def _снимок_фигуры(figure, serotonin):
    serotonin.stress(1)
    data = _закодировать(figure._прогон, figure._живая(), "png", None, False, {})
    return data, "image/png", "png"


def _в_файл(milieu, куда, данные):
    if is_script_file(куда):
        script_file_write(куда, данные)
    else:
        milieu.sfs.write_bytes(куда, данные)


def _сетка(прогон, оси):
    """Оси либы из subplots → как у matplotlib (squeeze): Axes при 1×1, одномерный массив
    при 1×N и N×1, двумерный при N×M."""
    if hasattr(оси, "shape"):
        форма = оси.shape() if callable(оси.shape) else оси.shape
        строки, столбцы = форма
        ячейки = [прогон.ось(оси[i, j]) for i in range(строки) for j in range(столбцы)]
        return ndarray(прогон.milieu, ячейки, (строки, столбцы))
    if hasattr(оси, "flatten"):
        ячейки = [прогон.ось(о) for о in оси.flatten()]
        return ndarray(прогон.milieu, ячейки, (len(ячейки),))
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
           "startangle.",
    "fill_between": "Fill the area between two curves: fill_between(x, y1, y2=0); color, "
                    "alpha, label.",
    "step": "Step plot: step(x, y, where='pre'|'post'|'mid').",
    "errorbar": "Points with error bars: errorbar(x, y, yerr=None, xerr=None); fmt, capsize.",
    "stackplot": "Stacked areas: stackplot(x, y1, y2, ..., labels=[...]).",
    "boxplot": "Box plot of one or more groups of values: boxplot(data, positions=None).",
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


class _Handle:
    """A view of an artist owned by one open figure, never of the current pyplot figure."""

    def __init__(self, milieu, axes=None, item=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._axes = axes
        self._ref = weakref.ref(item) if item is not None else None

    def _live(self):
        org = self.milieu.organism
        org.stress(1)
        _метод(org, self._axes._mx_live_organism)
        obj = self._ref()
        if obj is None:
            raise FacadeRefusal("value", "this artist has been removed")
        return obj

    def _check(self, fn, *args):
        return _метод(self.milieu.organism, fn, *args)

    @typhon_visible("artists::Axes that own this result.")
    @property
    def axes(self) -> "Axes":
        self._live()
        return _прогон(self.milieu).ось(self._axes)

    @typhon_visible("artists::Whether this artist is visible.")
    def get_visible(self) -> bool:
        return self._live().visible

    @typhon_visible("artists::Show or hide this artist.")
    def set_visible(self, visible: bool) -> None:
        item = self._live()
        item.visible = self._check(self._axes._visible, visible)


@typhon_type
class Annotation(_Handle):
    TYPHON_QUALNAME = "matplotlib.text.Annotation"
    TYPHON_DESCRIPTION = "An editable bar or pie label in an open figure."

    @typhon_visible("artists::Read this label.")
    def get_text(self) -> str:
        return self._live().text

    @typhon_visible("artists::Change this label.")
    def set_text(self, text: str) -> None:
        note = self._live()
        note.text = self._check(self._axes._caption, text)


class _Paint(_Handle):
    @typhon_visible("artists::Set color: name, hex or an RGB/RGBA tuple.")
    def set_color(self, color: object) -> None:
        item = self._live()
        item.color = self._check(self._axes._colour,color)

    @typhon_visible("artists::Local color, or None for a palette color.")
    def get_color(self) -> tuple | str | None:
        return self._live().color

    @typhon_visible("artists::Set opacity from zero to one; None restores the color's alpha.")
    def set_alpha(self, alpha: float | None) -> None:
        item = self._live()
        item.alpha = self._check(self._axes._alpha,alpha)

    @typhon_visible("artists::Explicit opacity, or None.")
    def get_alpha(self) -> float | None:
        return self._live().alpha


@typhon_type
class Line2D(_Paint):
    TYPHON_DESCRIPTION = "Line in the original axes. Edit its data, style, marker or label before saving."
    TYPHON_QUALNAME = "matplotlib.lines.Line2D"

    @typhon_visible("artists::The series label.")
    def get_label(self) -> str | None:
        return self._live().label

    @typhon_visible("artists::Set the label used by legend().")
    def set_label(self, label: str) -> None:
        item = self._live()
        item.label = self._check(self._axes._label,label)

    @typhon_visible("artists::Current line width.")
    def get_linewidth(self) -> float:
        return self._live().width

    @typhon_visible("artists::Change line width.")
    def set_linewidth(self, width: float) -> None:
        item = self._live()
        item.width = self._check(self._axes._size,width,"width",False)

    @typhon_visible("artists::Set the dash pattern, e.g. '--' or ':'.")
    def set_linestyle(self, style: str) -> None:
        item = self._live()
        if item.KIND not in ("line","axline","step"):
            raise FacadeRefusal("value","dash patterns require a line or step plot")
        self._check(self._axes.set_line_style,item,style)

    @typhon_visible("artists::Current line style.")
    def get_linestyle(self) -> str:
        return self._live().linestyle

    @typhon_visible("artists::Current marker, or None.")
    def get_marker(self) -> str | None:
        return getattr(self._live(), "marker", None)

    @typhon_visible("artists::Marker 's', 'o' or None.")
    def set_marker(self, marker: str | None) -> None:
        item = self._live()
        if item.KIND not in ("line","errorbar") or marker not in ("s","o",None):
            raise FacadeRefusal("value","set_marker supports plot and errorbar, using s, o or None")
        item.marker = marker

    @typhon_visible("artists::X data, retaining category names by default.")
    def get_xdata(self, orig: bool = True) -> list:
        item = self._live()
        if item.KIND=="axline":
            return [item.value]*2 if item.vertical else [0,1]
        self.milieu.organism.stress(len(item.xs))
        return list(item.original_x if orig and getattr(item,"original_x",None) is not None else item.xs)

    @typhon_visible("artists::Return the y coordinates.")
    def get_ydata(self) -> list:
        item = self._live()
        if item.KIND=="axline":
            return [0,1] if item.vertical else [item.value]*2
        self.milieu.organism.stress(len(item.ys))
        return list(item.ys)

    @typhon_visible("artists::Return (x, y).")
    def get_data(self) -> tuple:
        return self.get_xdata(),self.get_ydata()

    @typhon_visible("artists::Replace the x and y values on this line or step.")
    def set_data(self, x: object, y: object) -> None:
        item = self._live()
        if item.KIND not in ("line","step"):
            raise FacadeRefusal("value","set_data requires a plot or step series")
        self._check(self._axes.update_line,item,x,y)

    @typhon_visible("artists::Replace x values only.")
    def set_xdata(self, x: object) -> None:
        self.set_data(x,self.get_ydata())

    @typhon_visible("artists::Replace y values only.")
    def set_ydata(self, y: object) -> None:
        self.set_data(self.get_xdata(),y)


@typhon_type
class Text(_Handle):
    TYPHON_QUALNAME = "matplotlib.text.Text"
    TYPHON_DESCRIPTION = "A live label or text annotation."

    def __init__(self, milieu, axes=None, item=None, field=None):
        super().__init__(milieu,axes,item)
        self._field = field

    @typhon_visible("artists::Get the text.")
    def get_text(self) -> str:
        return self._live().text

    @typhon_visible("artists::Set the text.")
    def set_text(self, text: str) -> None:
        item = self._live()
        item.text = self._check(self._axes._caption, text)
        if self._field and self._field != "tick":
            setattr(self._axes, self._field, item.text)

    @typhon_visible("artists::Rotate a tick label, free text or annotation in degrees.")
    def set_rotation(self, degrees: float) -> None:
        item = self._live()
        if self._field not in (None, "tick"):
            raise FacadeRefusal("value", "rotation requires a tick, free text or annotation")
        self._check(self._axes.rotate_note, item, degrees)

    @typhon_visible("artists::Get the current position of a free text or annotation.")
    def get_position(self) -> tuple:
        item = self._live()
        if self._field:
            raise FacadeRefusal("value","axis labels use automatic positioning")
        return item.x,item.y

    @typhon_visible("artists::Place a free text or annotation at (x, y).")
    def set_position(self, xy: object) -> None:
        item = self._live()
        coords = self._check(self._axes._numbers,xy,"position")
        if self._field or len(coords)!=2:
            raise FacadeRefusal("value","give a pair of coordinates for a free text or annotation")
        item.x,item.y = coords

    @typhon_visible("artists::Set the text color.")
    def set_color(self, color: object) -> None:
        item = self._live()
        item.color = self._check(self._axes._colour,color)

    @typhon_visible("artists::Set the font size.")
    def set_fontsize(self, size: float) -> None:
        item = self._live()
        item.size = self._check(self._axes._size,size,"fontsize",False)


@typhon_type
class Patch(_Paint):
    TYPHON_DESCRIPTION = "One filled area, bar, wedge or layer."

    @typhon_visible("artists::Set the fill color of this part.")
    def set_facecolor(self, color: object) -> None:
        self.set_color(color)


@typhon_type
class PathCollection(_Handle):
    TYPHON_DESCRIPTION = "Scatter points in input order."

    @typhon_visible("artists::Pairs of x and y in source order.")
    def get_offsets(self) -> list:
        item = self._live()
        self.milieu.organism.stress(len(item.xs))
        return list(zip(item.xs,item.ys))

    @typhon_visible("artists::The marker areas.")
    def get_sizes(self) -> list:
        sizes = self._live().size
        if isinstance(sizes,list):
            self.milieu.organism.stress(len(sizes))
            return list(sizes)
        return [sizes]

    @typhon_visible("artists::Replace marker areas, one or one per point.")
    def set_sizes(self, sizes: list) -> None:
        item = self._live()
        if len(sizes) not in (1,len(item.xs)):
            raise FacadeRefusal("value","give one size or one per point")
        item.size = self._check(self._axes._sizes,sizes)

    @typhon_visible("artists::Set a color or list of colors in point order.")
    def set_facecolor(self, color: object) -> None:
        item = self._live()
        item.color = self._check(self._axes._bar_colours,color,"color")

    @typhon_visible("artists::Set marker color or colors.")
    def set_color(self, color: object) -> None:
        self.set_facecolor(color)

    @typhon_visible("artists::Set marker opacity from 0 to 1.")
    def set_alpha(self, alpha: float | None) -> None:
        item = self._live()
        item.alpha = self._check(self._axes._alpha,alpha)


@typhon_type
class AxesImage(_Handle):
    TYPHON_DESCRIPTION = "Image attached to the axes."

    @typhon_visible("artists::Copy the current data.")
    def get_array(self) -> list:
        data = self._live().data
        self.milieu.organism.stress(sum(len(row)+1 for row in data))
        return [list(row) for row in data]

    @typhon_visible("artists::Replace the grid, preserving the color limits.")
    def set_data(self, data: list) -> None:
        item = self._live()
        self._check(self._axes.update_grid,item,data)

    @typhon_visible("artists::Return the lower and upper color limits.")
    def get_clim(self) -> tuple:
        item = self._live()
        return item.vmin,item.vmax


@typhon_type
class ContourSet(_Handle):
    TYPHON_DESCRIPTION = "The contour levels and visibility."

    @typhon_visible("artists::Levels used by this plot.")
    @property
    def levels(self) -> list:
        levels = self._live().levels
        self.milieu.organism.stress(len(levels))
        return list(levels)


@typhon_type
class HexCollection(_Handle):
    TYPHON_DESCRIPTION = "Occupied cells of the hexagonal grid."

    @typhon_visible("artists::Counts for the occupied cells, in drawing order.")
    def get_array(self) -> list:
        cells = self._live().binned[0]
        self.milieu.organism.stress(len(cells))
        return list(cells.values())


@typhon_type
class Quiver(_Handle):
    TYPHON_DESCRIPTION = "Vector field on its original axes."

    @typhon_visible("artists::Update the horizontal and vertical components.")
    def set_UVC(self, U: list, V: list) -> None:
        item = self._live()
        self._check(self._axes.update_vectors,item,U,V)

    @typhon_visible("artists::Horizontal components.")
    @property
    def U(self) -> list:
        data = self._live().us
        self.milieu.organism.stress(len(data))
        return list(data)

    @typhon_visible("artists::Vertical components.")
    @property
    def V(self) -> list:
        data = self._live().vs
        self.milieu.organism.stress(len(data))
        return list(data)


def _index(value, count, owner="axes grid"):
    if type(value) is not int:
        raise FacadeRefusal("type", "only integers can index the " + owner)
    if not -count <= value < count:
        raise FacadeRefusal("value", "index is out of bounds for the " + owner)
    return value % count


@typhon_type
class BarContainer(_Handle):
    TYPHON_QUALNAME = "matplotlib.container.BarContainer"
    TYPHON_DESCRIPTION = "The bars in drawing order. Index, iterate or pass to bar_label()."

    @property
    def _bars(self):
        return self._live()

    @typhon_visible("artists::Heights or widths in drawing order.")
    @property
    def datavalues(self) -> list:
        item = self._live()
        data = item._counts if item.KIND=="hist" else item.values
        self.milieu.organism.stress(len(data))
        return list(data)

    @typhon_visible("artists::One patch per bar.")
    @property
    def patches(self) -> list:
        parts = self._live().parts
        self.milieu.organism.stress(len(parts))
        return [Patch(self.milieu,self._axes,item) for item in parts]

    @typhon_len
    def __len__(self):
        return len(self._live().parts)

    @typhon_iter
    def _items(self):
        return self.patches

    @typhon_getitem
    def __getitem__(self, key):
        parts = self._live().parts
        if isinstance(key,slice):
            return self.patches[key]
        return Patch(self.milieu,self._axes,parts[_index(key, len(parts), "bar container")])


@typhon_type
class ErrorbarContainer(_Handle):
    TYPHON_DESCRIPTION = "Data line, caps and ranges, also available via .lines."

    @typhon_visible("artists::Tuple (data line or None, caps, range collections).")
    @property
    def lines(self) -> tuple:
        item = self._live()
        line = Line2D(self.milieu, self._axes, item.data_line) if item.data_line else None
        return (line,tuple(Patch(self.milieu,self._axes,c) for c in item.caps.values()),
                tuple(Patch(self.milieu,self._axes,c) for c in item.errors.values()))

    @typhon_len
    def __len__(self):
        self._live()
        return 3

    @typhon_iter
    def _items(self):
        return list(self.lines)

    @typhon_getitem
    def __getitem__(self, key):
        return self.lines[_index(key, 3, "errorbar container")]


@typhon_type
class Legend:
    TYPHON_DESCRIPTION = "The legend of an axes."

    def __init__(self, milieu, axes=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._axes = axes

    @typhon_visible("artists::Show or hide this legend.")
    def set_visible(self, visible: bool) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism,self._axes._mx_live_organism)
        self._axes.legend_on = _метод(self.milieu.organism, self._axes._visible, visible)

    @typhon_visible("artists::Whether the legend is shown.")
    def get_visible(self) -> bool:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism,self._axes._mx_live_organism)
        return self._axes.legend_on


def _tick_labels(env, axes, axis):
    positions, notes = _метод(env.organism, axes.tick_notes, axis)
    env.organism.stress(1 + len(notes))
    return positions, [Text(env, axes, note, "tick") for note in notes]


def _lines(env, axes, artists):
    env.organism.stress(len(artists)+1)
    return [Line2D(env,axes,a) for a in artists]


def _patches(env, axes, artist):
    env.organism.stress(len(artist.parts)+1)
    return [Patch(env,axes,part) for part in artist.parts]


def _bars_result(env, axes, artist):
    artist.label_mode = "off"
    return BarContainer(env,axes,artist)


def _histogram(env, axes, artist):
    bars = BarContainer(env,axes,artist)
    return bars.datavalues,list(artist._edges),bars


def _pie(env, axes, artist):
    result = (_patches(env,axes,artist),[Annotation(env, axes, note) for note in artist.labels])
    if artist.autotexts:
        result += ([Annotation(env, axes, note) for note in artist.autotexts],)
    return result


def _boxes(env, axes, artist):
    return {name:_lines(env,axes,lines) for name,lines in artist.components.items()}


def _violins(env, axes, artist):
    return dict(bodies=_patches(env,axes,artist),
                **{name:Patch(env,axes,part) for name,part in artist.extrema.items()})


def _result(name, result, wrap, description):
    return result,wrap,_РИСОВАНИЕ[name]+" Returns "+description+"."


_RESULTS = {
    name: _result(name, result, wrap, description)
    for names, result, wrap, description in (
        (("plot",), list, _lines, "a list of Line2D; line, = ax.plot(x, y)"),
        (("step",), list, lambda env,axes,a:_lines(env,axes,[a]), "a list containing one line"),
        (("axhline","axvline"), Line2D, Line2D, "one Line2D"),
        (("text",), Text, Text, "editable Text"),
        (("scatter",), PathCollection, PathCollection, "points in input order"),
        (("bar","barh"), BarContainer, _bars_result, "an indexable BarContainer"),
        (("hist",), tuple, _histogram, "(counts, edges, bars) for one series"),
        (("pie",), tuple, _pie, "(wedges, texts), plus autotexts with a numeric autopct string"),
        (("fill_between",), Patch, Patch, "an editable fill"),
        (("stackplot",), list, _patches, "a list of filled areas"),
        (("errorbar",), ErrorbarContainer, ErrorbarContainer, "an ErrorbarContainer with .lines"),
        (("boxplot",), dict, _boxes, "a dict including medians and whiskers"),
        (("violinplot",), dict, _violins, "a dict with bodies, cmins, cmaxes and cbars"),
        (("imshow",), AxesImage, AxesImage, "an editable AxesImage"),
        (("contour","contourf"), ContourSet, ContourSet, "a contour set with .levels"),
        (("hexbin",), HexCollection, HexCollection, "a collection with counts in get_array()"),
        (("quiver",), Quiver, Quiver, "a vector field with set_UVC(U, V)"),
    ) for name in names
}


def _на_осях(имя):
    result, wrap, description = _RESULTS[имя]

    @typhon_visible(description)
    def метод(self, *args, **kwargs):
        org = self.milieu.organism
        org.stress(1)
        axes = self._оси_для_рисования()
        # Cost of building the result (e.g. all histogram bars) can itself
        # exhaust the caller's budget. Commit only once the handles exist.
        with axes._series_change():
            actual = _метод(org, getattr(axes, имя), *_родное(args), **_родные_кв(kwargs))
            return wrap(self.milieu, axes, actual)
    метод.__name__ = имя
    метод.__qualname__ = имя
    метод.__annotations__ = {"return": result}
    return метод


@typhon_type
class Style:
    """`plt.style`: темы оформления либы под именами matplotlib."""

    TYPHON_MODULE = "matplotlib.style"
    TYPHON_DESCRIPTION = ("The look of figures: plt.style.use('ggplot') from now on, or "
                          "with plt.style.context('ggplot'): for one block.")

    # matplotlib → тема либы. Прочие имена matplotlib (seaborn-v0_8-…, bmh, dark_background)
    # — отказ со списком, а не тихий откат.
    ТЕМЫ = {"default": "default", "classic": "default", "ggplot": "ggplot",
            "fivethirtyeight": "fivethirtyeight", "clean": "clean"}

    def __init__(self, milieu):
        self.milieu = milieu
        self._state = _прогон(milieu)
        self._typhon_handle = None

    @typhon_visible("Use a style for figures made from now on: 'default', 'ggplot', "
                    "'fivethirtyeight' or 'clean' (this library's own, the default here).")
    def use(self, style: str) -> None:
        self.milieu.organism.stress(1)
        if not isinstance(style, str) or style not in Style.ТЕМЫ:
            raise FacadeRefusal("value", "available styles: " + ", ".join(sorted(Style.ТЕМЫ)))
        прогон = _прогон(self.milieu)
        прогон.стиль(style)
        if style == "default":
            прогон.rc.update(_RC_УМОЛЧАНИЯ)
        return None

    @typhon_visible("Use a style only inside a with block: with plt.style.context('ggplot'): "
                    "...; after_reset=True starts with default rcParams. Previous settings return on exit.")
    def context(self, style: str, after_reset: bool = False) -> "StyleContext":
        self.milieu.organism.stress(1)
        прогон = _прогон(self.milieu)
        прежний = прогон.тема
        настройки = прогон.rc.copy()
        self.use(style)
        if after_reset:
            прогон.rc.update(_RC_УМОЛЧАНИЯ)
        return StyleContext(self.milieu, прежний, настройки)

    @property
    @typhon_visible("The style names available here.")
    def available(self) -> list:
        self.milieu.organism.stress(1)
        return sorted(Style.ТЕМЫ)


@typhon_type
class StyleContext:
    """`with plt.style.context(...)`: стиль применён при создании, release возвращает прежний.
    Без with стиль остаётся до конца прогона (снос зовёт release — вернёт)."""

    TYPHON_DESCRIPTION = "A style for the duration of a with block."

    def __init__(self, milieu, прежний="clean", настройки=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._state = _прогон(milieu)
        self._настройки = настройки
        self._прежний = прежний
        self._закрыт = False

    @typhon_visible("End the block: the style before it comes back.")
    @typhon_release
    def close(self) -> None:
        if not self._закрыт:
            state = self._state
            state.сессия._mx_apply_profile(Style.ТЕМЫ[self._прежний])
            state.тема = self._прежний
            state.rc.update(self._настройки)
            self._закрыт = True
        self.milieu.organism.stress(1)


# Настройки rcParams, которые здесь действуют; прочие — отказ с рецептом, а не тихо мимо.
_RC_УМОЛЧАНИЯ = {"figure.figsize": (6.4, 4.8), "figure.dpi": 100, "savefig.dpi": "figure"}


@typhon_type
class RcParams:
    TYPHON_QUALNAME = "matplotlib.RcParams"
    TYPHON_DESCRIPTION = (
        "Defaults for new figures: plt.rcParams['figure.figsize'] = (10, 6), "
        "plt.rcParams['figure.dpi'] = 120, plt.rcParams['savefig.dpi'] = 200. Fonts, colors "
        "and lines are set by plt.style.use(...) or by the arguments of each call.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    def _ключ(self, key):
        if not isinstance(key, str):
            raise FacadeRefusal("type", "rcParams keys are text such as 'figure.figsize'")
        if key not in _RC_УМОЛЧАНИЯ:
            raise FacadeRefusal("value", "this rcParams setting is restricted here: "
                                         "'figure.figsize', 'figure.dpi' and 'savefig.dpi' "
                                         "work; for fonts and colors use plt.style.use(...) "
                                         "or fontsize=, color= in the call")
        return key

    @typhon_getitem
    def __getitem__(self, key):
        self.milieu.organism.stress(1)
        return _прогон(self.milieu).rc[self._ключ(key)]

    @typhon_setitem
    def __setitem__(self, key, value):
        self.milieu.organism.stress(1)
        ключ = self._ключ(key)
        if ключ == "figure.figsize":
            if not isinstance(value, (list, tuple)) or len(value) != 2:
                raise FacadeRefusal("type", "figure.figsize is (width, height) in inches")
            value = tuple(value)
        elif not (ключ == "savefig.dpi" and value == "figure"):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
                raise FacadeRefusal("type", "dpi is a positive number")
        _прогон(self.milieu).rc[ключ] = value

    @typhon_contains
    def __contains__(self, key):
        self.milieu.organism.stress(1)
        return key in _RC_УМОЛЧАНИЯ

    @typhon_visible("Set several at once: update({'figure.figsize': (8, 4)}).")
    def update(self, values: dict) -> None:
        self.milieu.organism.stress(1)
        if not isinstance(values, dict):
            raise FacadeRefusal("type", "update takes a dict")
        for к, з in values.items():
            self[к] = з


@typhon_type
class ndarray:
    """Сетка осей из subplots — как массив numpy объектов Axes: axes[i, j], axes[i][j],
    axes.flat, axes.flatten(), axes.shape, for ax in axes."""

    TYPHON_QUALNAME = "numpy.ndarray"
    TYPHON_DESCRIPTION = (
        "The grid of axes from plt.subplots(rows, cols): axes[0, 1] or axes[0][1], axes[-1], "
        "axes.shape, axes.flat and axes.flatten() for all of them in order, "
        "for ax in axes.")

    def __init__(self, milieu, ячейки=None, форма=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._я = list(ячейки or [])          # в порядке строк
        self._ф = tuple(форма or (len(self._я),))

    def _строка(self, i):
        строк, столбцов = self._ф
        return ndarray(self.milieu, self._я[i * столбцов:(i + 1) * столбцов], (столбцов,))

    @typhon_getitem
    def __getitem__(self, key):
        self.milieu.organism.stress(1)
        if len(self._ф) == 1:
            if isinstance(key, slice):
                return ndarray(self.milieu, self._я[key], (len(self._я[key]),))
            return self._я[_index(key, self._ф[0])]
        строк, столбцов = self._ф
        if isinstance(key, tuple):
            if len(key) != 2:
                raise FacadeRefusal("value", "the grid has two dimensions: axes[row, col]")
            i, j = key
            if isinstance(i, slice) or isinstance(j, slice):
                ряды = range(строк)[i] if isinstance(i, slice) else [_index(i, строк)]
                столб = range(столбцов)[j] if isinstance(j, slice) else [_index(j, столбцов)]
                я = [self._я[r * столбцов + c] for r in ряды for c in столб]
                if isinstance(i, slice) and isinstance(j, slice):
                    return ndarray(self.milieu, я, (len(ряды), len(столб)))
                return ndarray(self.milieu, я, (len(я),))
            return self._я[_index(i, строк) * столбцов + _index(j, столбцов)]
        if isinstance(key, slice):
            ряды = range(строк)[key]
            return ndarray(self.milieu, [self._я[r * столбцов + c] for r in ряды
                                         for c in range(столбцов)], (len(ряды), столбцов))
        return self._строка(_index(key, строк))

    @typhon_len
    def __len__(self):
        self.milieu.organism.stress(1)
        return self._ф[0]

    @typhon_iter
    def _перебор(self):
        self.milieu.organism.stress(1)
        if len(self._ф) == 1:
            return list(self._я)
        return [self._строка(i) for i in range(self._ф[0])]

    @typhon_exclude
    def __iter__(self):
        return iter(self._перебор())

    @typhon_visible("The shape of the grid: (rows, cols), or (n,) for one row or column.")
    @property
    def shape(self) -> tuple:
        self.milieu.organism.stress(1)
        return self._ф

    @typhon_visible("How many axes there are.")
    @property
    def size(self) -> int:
        self.milieu.organism.stress(1)
        return len(self._я)

    @typhon_visible("Number of dimensions: 1 or 2.")
    @property
    def ndim(self) -> int:
        self.milieu.organism.stress(1)
        return len(self._ф)

    @typhon_visible("All the axes in order, row by row: for ax in axes.flat.")
    @property
    def flat(self) -> list:
        self.milieu.organism.stress(1)
        return list(self._я)

    @typhon_visible("All the axes in order, row by row, as one row.")
    def flatten(self) -> "ndarray":
        self.milieu.organism.stress(1)
        return ndarray(self.milieu, self._я, (len(self._я),))

    @typhon_visible("Same as flatten().")
    def ravel(self) -> "ndarray":
        return self.flatten()

    @typhon_visible("The axes as nested lists.")
    def tolist(self) -> list:
        self.milieu.organism.stress(1)
        if len(self._ф) == 1:
            return list(self._я)
        return [list(self._строка(i)._я) for i in range(self._ф[0])]

    @typhon_repr
    def __repr__(self):
        self.milieu.organism.stress(1)
        return "array(%s, dtype=object)" % ("[<Axes>, ...]" if self._я else "[]")

    @typhon_str
    def __str__(self):
        return self.__repr__()


class _PlotMethods:
    """Общий набор операций. Получатель выбирает текущие либо явно заданные оси."""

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

    @typhon_visible("Tick style: axis='x', 'y' or 'both', labelsize, labelrotation, labelcolor, length, width, labelbottom, labelleft.")
    def tick_params(self, axis: str = "both", **kwargs) -> None:
        _метод(self.milieu.organism,self._оси_для_рисования().tick_params,axis,**kwargs)

    @typhon_visible("Second Y axis on the right, with shared X limits.")
    def twinx(self) -> "Axes":
        axes = _метод(self.milieu.organism,self._оси_для_рисования().twinx)
        return _прогон(self.milieu).ось(axes)

    @typhon_visible("Annotate a data point. xytext uses data or textcoords='offset points'. arrowprops supports arrowstyle and color.")
    def annotate(self, text: str, xy: object, xytext: object = None, **kwargs) -> "Text":
        axes = self._оси_для_рисования()
        note = _метод(self.milieu.organism,axes.annotate,text,xy,xytext,**kwargs)
        return Text(self.milieu,axes,note)

    @typhon_visible("Show the legend of the series that have a label=: legend(), "
                    "legend(loc='upper left'). Labels come from label= in plot, bar and the rest.")
    def legend(self, *args, **kwargs) -> "Legend":
        self.milieu.organism.stress(1)
        axes = self._оси_для_рисования()
        _легенда(self.milieu.organism, axes.legend, args, kwargs)
        return Legend(self.milieu,axes)

    @typhon_visible("Label only the passed bar series. For example ax.bar_label(bars, fmt='%.1f').")
    def bar_label(self, container: BarContainer, labels: list = None, fmt: object = None,
                  padding: float = 0, **kwargs) -> list:
        axes = self._оси_для_рисования()
        if not isinstance(container, BarContainer) or container._axes is not axes:
            raise FacadeRefusal("value", "bar_label expects the result of bar or barh on these axes")
        if kwargs:
            raise FacadeRefusal("value", "unsupported bar_label options: " + ", ".join(sorted(kwargs)))
        if isinstance(fmt, str):
            # Route numerical formats through the library's bounded formatter.
            match = re.fullmatch(r"%([.][0-9]+)?([fFeEgG])", fmt)
            if match:
                fmt = "{x:" + (match.group(1) or "") + match.group(2) + "}"
            else:
                fmt = fmt.replace("{:", "{x:").replace("{}", "{x}")
        notes = _метод(self.milieu.organism, axes.label_series, container._bars, fmt, labels, padding)
        return [Annotation(self.milieu, axes, note) for note in notes]


@typhon_type
class Pyplot(_PlotMethods):
    """`plt` — matplotlib.pyplot над Session либы."""

    TYPHON_MODULE = "matplotlib.pyplot"
    TYPHON_DESCRIPTION = (
        "Charts: draw with plt.plot(...) on the current axes, or get objects with fig, ax = "
        "plt.subplots() and draw with ax.plot(...). Save with plt.savefig('chart.png'). "
        "Figures stay in memory until closed: plt.close() after saving, plt.close('all') at "
        "the end of a loop. Edits to plot results are in section artists. `import matplotlib`, matplotlib.use('Agg') and `from "
        "mpl_toolkits.mplot3d import Axes3D` work as well.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._state = _прогон(milieu)
        self._typhon_handle = None

    @typhon_visible("matplotlib.use('Agg'): choose the backend. Figures are always drawn "
                    "off-screen. Agg is available; force=False keeps this backend if another is requested.")
    def use(self, backend: str, force: bool = True) -> None:
        self.milieu.organism.stress(1)
        if not isinstance(backend, str):
            raise FacadeRefusal("type", "the backend is a name such as 'Agg'")
        if backend.casefold() != "agg" and force:
            raise FacadeRefusal("value", "backend " + backend + " is unavailable; use Agg and savefig()")
        return None

    @typhon_visible("matplotlib.pyplot, for `import matplotlib` then matplotlib.pyplot.plot().")
    @property
    def pyplot(self) -> "Pyplot":
        self.milieu.organism.stress(1)
        return self

    @typhon_visible("Defaults for new figures: plt.rcParams['figure.figsize'] = (10, 6), "
                    "'figure.dpi', 'savefig.dpi'.")
    @property
    def rcParams(self) -> "RcParams":
        self.milieu.organism.stress(1)
        return RcParams(self.milieu)

    # ── внутреннее ──

    def _прогон(self):
        return self._state

    def _оси_для_рисования(self):
        прогон = self._прогон()
        прогон.неявная()
        return _метод(self.milieu.organism, прогон.сессия.gca)

    def _текущая(self):
        прогон = self._прогон()
        прогон.неявная()
        return _метод(self.milieu.organism, прогон.сессия.gcf)

    # ── фигуры ──

    @typhon_visible(
        "Select a figure by number or label, or create one: figure(figsize=(8, 5), dpi=100, "
        "facecolor='white'). Size is in inches. Returns the Figure.")
    def figure(self, num: object = None, figsize: object = None, dpi: object = None,
               facecolor: object = None, **kwargs) -> "Figure":
        self.milieu.organism.stress(1)
        прогон = self._прогон()
        if isinstance(num, Figure):
            num = num.number
        if kwargs.get("clear"):
            raise FacadeRefusal("value", "clear=True is unsupported; close the figure to start a new one")
        figsize, dpi = прогон.размер(figsize, dpi)
        родная = _метод(self.milieu.organism, прогон.сессия.figure, figsize=_родное(figsize),
                        dpi=dpi, facecolor=facecolor, num=num, **_родные_кв(kwargs))
        return прогон.фигура(родная, dpi)

    @typhon_visible(
        "Create a figure and a grid of axes: fig, ax = plt.subplots() gives one Axes; fig, "
        "axes = plt.subplots(1, 3) a row — axes[0]; fig, axes = plt.subplots(2, 2) a grid — "
        "axes[0, 1]; for ax in axes.flat goes through all. figsize=(w, h) in inches, dpi, "
        "projection='3d'.")
    def subplots(self, nrows: int = 1, ncols: int = 1, figsize: object = None,
                 dpi: object = None, **kwargs) -> tuple:
        self.milieu.organism.stress(1)
        прогон = self._прогон()
        figsize, dpi = прогон.размер(figsize, dpi)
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
        if isinstance(fig, Figure):
            fig.close()
        elif fig == "all":
            for native in list(прогон.сессия._figures):
                прогон.фигура(native).close()
        else:
            native = _метод(self.milieu.organism, прогон.сессия.find_figure, fig)
            if native is not None:
                прогон.фигура(native).close()

    @typhon_visible("Save the current figure: savefig('chart.png', dpi=150, "
                    "bbox_inches='tight'). The extension picks the format — .png and .jpg "
                    "are images, .svg is vector; or format='png'. transparent=True keeps the "
                    "background clear (PNG, SVG). JPEG quality: pil_kwargs={'quality': 90}.")
    def savefig(self, fname: object = None, dpi: object = None, format: object = None,
                transparent: bool = False, **kwargs) -> None:
        self.milieu.organism.stress(1)
        прогон = self._прогон()
        return _записать(прогон, self._текущая(), fname, dpi, format, transparent, kwargs)

    @typhon_visible(("Figures are drawn off-screen, so show() does nothing, as with a "
                    "non-interactive backend; save with savefig."))
    def show(self, *, block: bool = None) -> None:
        self.milieu.organism.stress(1)
        return None

    @typhon_visible("Fit margins around tick labels and titles with pad in font-size units.")
    def tight_layout(self, pad: float = 1.08, **kwargs) -> None:
        self.gcf().tight_layout(pad, **kwargs)

    # ── подписи и оформление текущих осей ──

    @typhon_visible("Label of the x axis of the current axes: xlabel('time, s').")
    def xlabel(self, xlabel: str, **kwargs) -> "Text":
        self.milieu.organism.stress(1)
        axes = self._оси_для_рисования()
        note = _метод(self.milieu.organism, axes.set_xlabel, xlabel, **kwargs)
        return Text(self.milieu,axes,note,"xlabel")

    @typhon_visible("Label of the y axis of the current axes: ylabel('value').")
    def ylabel(self, ylabel: str, **kwargs) -> "Text":
        self.milieu.organism.stress(1)
        axes = self._оси_для_рисования()
        note = _метод(self.milieu.organism, axes.set_ylabel, ylabel, **kwargs)
        return Text(self.milieu,axes,note,"ylabel")

    @typhon_visible("Title of the current axes: title('Sales'); fontsize, color. $...$ inside "
                    "is mathematics.")
    def title(self, label: str, **kwargs) -> "Text":
        self.milieu.organism.stress(1)
        axes = self._оси_для_рисования()
        note = _метод(self.milieu.organism, axes.set_title, label, **kwargs)
        return Text(self.milieu,axes,note,"title")

    @typhon_visible("Limits of the x axis: xlim(0, 10) or xlim((0, 10)); with no arguments "
                    "returns the current (left, right).")
    def xlim(self, *args, **kwargs) -> tuple:
        self.milieu.organism.stress(1)
        if len(args) == 1 and isinstance(args[0], (list, tuple)):
            args = tuple(args[0])
        return _метод(self.milieu.organism, self._прогон().сессия.xlim, *args, **kwargs)

    @typhon_visible("Limits of the y axis: ylim(0, 5) or ylim((0, 5)); with no arguments "
                    "returns the current (bottom, top).")
    def ylim(self, *args, **kwargs) -> tuple:
        self.milieu.organism.stress(1)
        if len(args) == 1 and isinstance(args[0], (list, tuple)):
            args = tuple(args[0])
        return _метод(self.milieu.organism, self._прогон().сессия.ylim, *args, **kwargs)

    @typhon_visible("Scale of the x axis: xscale('linear' | 'log').")
    def xscale(self, value: str, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._прогон().сессия.xscale, value, **kwargs)

    @typhon_visible("Scale of the y axis: yscale('linear' | 'log').")
    def yscale(self, value: str, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._прогон().сессия.yscale, value, **kwargs)

    @typhon_visible("Get or set x ticks. Returns (positions, editable labels).")
    def xticks(self, ticks: object = None, labels: object = None, **kwargs) -> tuple:
        axes = self._оси_для_рисования()
        if ticks is not None or labels is not None or kwargs:
            _метод(self.milieu.organism, self._прогон().сессия.xticks, ticks, labels, **kwargs)
        return _tick_labels(self.milieu, axes, "x")

    @typhon_visible("Get or set y ticks. Returns (positions, editable labels).")
    def yticks(self, ticks: object = None, labels: object = None, **kwargs) -> tuple:
        axes = self._оси_для_рисования()
        if ticks is not None or labels is not None or kwargs:
            _метод(self.milieu.organism, self._прогон().сессия.yticks, ticks, labels, **kwargs)
        return _tick_labels(self.milieu, axes, "y")

    @typhon_visible("Grid lines on the current axes: grid(True), grid(axis='y', alpha=0.3).")
    def grid(self, visible: object = True, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._прогон().сессия.grid, visible, **kwargs)


    # ── оформление и вспомогательное ──

    @property
    @typhon_visible("Styles: plt.style.use('ggplot'), with plt.style.context('ggplot'):.")
    def style(self) -> "Style":
        self.milieu.organism.stress(1)
        return Style(self.milieu)

    @typhon_visible("style,+::Evenly spaced numbers, as numpy.linspace: linspace(0, 10, 50). "
                    "Returns a list.")
    def linspace(self, start: float, stop: float, num: int = 50, endpoint: bool = True) -> list:
        self.milieu.organism.stress(1)
        return _метод(self.milieu.organism, self._прогон().сессия.linspace, start, stop, num,
                      endpoint)

    @typhon_visible("style,+::Numbers from start up to stop by step, as numpy.arange. Returns "
                    "a list.")
    def arange(self, start: float, stop: float = None, step: float = 1) -> list:
        self.milieu.organism.stress(1)
        return _метод(self.milieu.organism, self._прогон().сессия.arange, start, stop, step)

    @typhon_visible("style,+::How numbers on the axes are written: set_number_format('plain' "
                    "| 'thousands' | 'percent' | 'sci' | 'eng', axis='both').")
    def set_number_format(self, fmt: str, axis: str = "both") -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._прогон().сессия.set_number_format, fmt, axis)

    @typhon_visible("formula,+::Render a LaTeX formula to a standalone SVG document: "
                    "math_to_svg(r'\\frac{a}{b}', size=16).")
    def math_to_svg(self, src: str, size: float = 16, color: str = "#000000",
                    display: bool = False) -> str:
        self.milieu.organism.stress(1)
        if not isinstance(src, str):
            raise FacadeRefusal("type", "the formula must be text")
        _оплатить_текст(self.milieu.organism, src)
        return _либа(self.milieu.organism, _plot.math_to_svg, src, size=size, color=color,
                     display=display)

    @typhon_visible("formula,+::Width, height and depth of a formula in pixels, without "
                    "drawing it.")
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

    TYPHON_QUALNAME = "matplotlib.figure.Figure"
    TYPHON_DESCRIPTION = ("A figure: the drawing surface that holds axes. Save it with "
                          "fig.savefig('x.png'); close it with fig.close() or plt.close(fig) "
                          "when done, or it stays in memory to the end of the script."
        ' Use print(fig) to preview this figure or publish_result(fig) to send it as PNG at savefig.dpi.'
        ' Both keep the active figure unchanged.')
    TYPHON_RETURNABLE = staticmethod(_снимок_фигуры)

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

    @property
    @typhon_visible("Session number used by plt.figure(number) and plt.close(number).")
    def number(self) -> int:
        self.milieu.organism.stress(1)
        return self._живая().number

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

    @typhon_visible("Fit this figure's margins; pad is measured in font-size units.")
    def tight_layout(self, pad: float = 1.08, **kwargs) -> None:
        if kwargs:
            raise FacadeRefusal("value", "unsupported tight_layout options: " + ", ".join(sorted(kwargs)))
        _метод(self.milieu.organism, self._живая().tight_layout, pad)

    @typhon_visible("+::This figure as SVG text, without writing a file.")
    def to_svg(self) -> str:
        self.milieu.organism.stress(1)
        svg = _метод(self.milieu.organism, self._живая().to_svg)
        _оплатить_текст(self.milieu.organism, svg)
        return svg

    @typhon_visible("+::Notes about this figure — keywords that had no effect, formula slips.")
    def warnings(self) -> list:
        self.milieu.organism.stress(1)
        return list(self._живая().warnings)

    @typhon_visible("Close this figure and free its memory. Closing twice is harmless.")
    @typhon_release
    def close(self) -> None:
        if self._закрыта or self._родное is None:
            self.milieu.organism.stress(1)
            return None
        self._закрыта = True
        родная = self._родное
        self._прогон.забыть(родная)
        родная.close()
        return None


# ═════════════════════════ оси ═════════════════════════

@typhon_type
class Axes(_PlotMethods):
    """Оси либы: рисование и подписи, как у matplotlib Axes."""

    TYPHON_QUALNAME = "matplotlib.axes.Axes"
    TYPHON_DESCRIPTION = ("One plotting area inside a figure: "
                          "ax.plot(...), ax.set_title(...), ax.set_xlabel(...), ax.legend().")

    def __init__(self, milieu, родная=None, прогон=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._родное = родная
        self._прогон = прогон

    def _оси_для_рисования(self):
        return self._родное

    @typhon_visible("Label of the x axis: set_xlabel('time, s').")
    def set_xlabel(self, xlabel: str, **kwargs) -> "Text":
        self.milieu.organism.stress(1)
        axes = self._оси_для_рисования()
        note = _метод(self.milieu.organism, axes.set_xlabel, xlabel, **kwargs)
        return Text(self.milieu,axes,note,"xlabel")

    @typhon_visible("Label of the y axis: set_ylabel('value').")
    def set_ylabel(self, ylabel: str, **kwargs) -> "Text":
        self.milieu.organism.stress(1)
        axes = self._оси_для_рисования()
        note = _метод(self.milieu.organism, axes.set_ylabel, ylabel, **kwargs)
        return Text(self.milieu,axes,note,"ylabel")

    @typhon_visible("Title of these axes: set_title('Sales'); fontsize, color.")
    def set_title(self, label: str, **kwargs) -> "Text":
        self.milieu.organism.stress(1)
        axes = self._оси_для_рисования()
        note = _метод(self.milieu.organism, axes.set_title, label, **kwargs)
        return Text(self.milieu,axes,note,"title")

    @typhon_visible("Limits of the x axis: set_xlim(0, 10) or set_xlim((0, 10)).")
    def set_xlim(self, *args, **kwargs) -> tuple:
        self.milieu.organism.stress(1)
        if len(args) == 1 and isinstance(args[0], (list, tuple)):
            args = tuple(args[0])
        return _метод(self.milieu.organism, self._родное.set_xlim, *args, **kwargs)

    @typhon_visible("Limits of the y axis: set_ylim(0, 5) or set_ylim((0, 5)).")
    def set_ylim(self, *args, **kwargs) -> tuple:
        self.milieu.organism.stress(1)
        if len(args) == 1 and isinstance(args[0], (list, tuple)):
            args = tuple(args[0])
        return _метод(self.milieu.organism, self._родное.set_ylim, *args, **kwargs)

    @typhon_visible("Scale of the x axis: set_xscale('log').")
    def set_xscale(self, value: str, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._родное.set_xscale, value, **kwargs)

    @typhon_visible("Scale of the y axis: set_yscale('log').")
    def set_yscale(self, value: str, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._родное.set_yscale, value, **kwargs)

    @typhon_visible("Current x limits, including automatic limits.")
    def get_xlim(self) -> tuple:
        return _метод(self.milieu.organism,self._родное.get_xlim)

    @typhon_visible("Editable labels of the x ticks.")
    def get_xticklabels(self) -> list:
        return _tick_labels(self.milieu, self._оси_для_рисования(), "x")[1]

    @typhon_visible("Tick values on x.")
    def get_xticks(self) -> list:
        return _метод(self.milieu.organism,self._родное.ticks,"x")[0]

    @typhon_visible("Set x positions and optional labels, rotation, fontsize and color.")
    def set_xticks(self, ticks: object, labels: object = None, **kwargs) -> list:
        return _метод(self.milieu.organism,self._родное.set_xticks,ticks,labels,**kwargs)

    @typhon_visible("Current y limits, including automatic limits.")
    def get_ylim(self) -> tuple:
        return _метод(self.milieu.organism,self._родное.get_ylim)

    @typhon_visible("Editable labels of the y ticks.")
    def get_yticklabels(self) -> list:
        return _tick_labels(self.milieu, self._оси_для_рисования(), "y")[1]

    @typhon_visible("Tick values on y.")
    def get_yticks(self) -> list:
        return _метод(self.milieu.organism,self._родное.ticks,"y")[0]

    @typhon_visible("Set y positions and optional labels, rotation, fontsize and color.")
    def set_yticks(self, ticks: object, labels: object = None, **kwargs) -> list:
        return _метод(self.milieu.organism,self._родное.set_yticks,ticks,labels,**kwargs)

    @typhon_visible(("Set several properties at once: set(title=..., xlabel=..., "
                    "ylabel=..., xlim=(a, b), ylim=(a, b), xscale=..., yscale=...)."))
    def set(self, **kwargs) -> None:
        self.milieu.organism.stress(1)
        что = {"title": "set_title", "xlabel": "set_xlabel", "ylabel": "set_ylabel",
               "xlim": "set_xlim", "ylim": "set_ylim", "xscale": "set_xscale",
               "yscale": "set_yscale", "xticks": "set_xticks", "yticks": "set_yticks"}
        for ключ in kwargs:
            if ключ not in что:
                raise FacadeRefusal("value", "set() takes title, xlabel, ylabel, xlim, ylim, "
                                             "xscale, yscale, xticks, yticks")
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

    @typhon_visible("fields,+::A heatmap of a 2D grid of numbers with the colour scale: "
                    "heatmap(data, cmap='viridis').")
    def heatmap(self, data: list, **kwargs) -> None:
        self.milieu.organism.stress(1)
        _метод(self.milieu.organism, self._родное.heatmap, _родное(data), **kwargs)

    @typhon_visible("style,+::How numbers on these axes are written: set_number_format("
                    "'thousands' | 'percent' | 'sci' | 'eng' | 'plain', axis='both').")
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

    TYPHON_MODULE = "seaborn"
    TYPHON_DESCRIPTION = (
        "Statistical plots on the same figures as plt: sns.histplot(values, kde=True); "
        "plt.title('...'); plt.savefig('x.png'). data= takes a dict of columns, with x= and "
        "y= naming them.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._state = _прогон(milieu)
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

# Типы, которые модули отдают как в Python: plt.Figure, plt.Axes, Axes3D из mpl_toolkits.
Pyplot.TYPHON_EXPORTS = {"BarContainer": BarContainer, "Figure": Figure, "Axes": Axes, "Axes3D": Axes}

ФАСАД = Facade(
    name="Matplotlib",
    description=("matplotlib.pyplot (`plt`) and seaborn (`sns`): line, scatter, bar, pie "
                 "charts, histograms, 3D, statistics; save as PNG, JPEG or vector SVG. "
                 "Mathematics in any label with $...$. More methods live in the areas listed "
                 "below; request an area by name to see them."
                 ' Use print(fig) for a local preview or publish_result(fig) for PNG, even if another figure is active.'),
    objects=[Pyplot, Figure, Axes, BarContainer, Annotation, Line2D, Text, Patch, PathCollection,
             AxesImage, ContourSet, HexCollection, Quiver, ErrorbarContainer, Legend, Style, StyleContext, RcParams, ndarray, Seaborn],
    entries={"plt": Pyplot, "sns": Seaborn, "mpl_style": Style},
    python_modules={"matplotlib": "plt", "matplotlib.pyplot": "plt", "matplotlib.style": "mpl_style", "matplotlib.container": "plt",
                    "mpl_toolkits.mplot3d": "plt", "seaborn": "sns"},
    groups=[
        Group("artists", "Edit a plot before saving. For example line, = ax.plot(x, y), then "
                         "line.set_color('red'). Closing its figure invalidates the result."
                         ' Send the edited figure as PNG with publish_result(fig).'),
        Group("fields", "2D fields and images: imshow, contour, contourf, hexbin, quiver, "
                        "heatmap"),
        Group("mpl3d", "3D: plot_surface, plot_wireframe, plot3D, scatter3D, bar3d, "
                       "view_init — on axes made with projection='3d'"),
        Group("style", "Numbers and helpers: set_number_format, linspace, arange"),
        Group("formula", "LaTeX formulas as standalone SVG: math_to_svg, math_metrics"),
    ],
)
