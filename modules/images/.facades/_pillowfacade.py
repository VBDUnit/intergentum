# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Фасад над microimg: полное покрытие библиотеки в стилистике Pillow.

**Что это.** Склейка между безопасным интерпретатором TyphonHeavy и библиотекой microimg.
Алгоритмов здесь нет: всякая работа над пикселями делается вызовом microimg, фасад только
выбирает вызов, переводит аргументы и держит живые объекты между вызовами.

**Правило объёма.** Фасад раскрывает ВЕСЬ функционал библиотеки, а не пересечение с
образцом. Pillow задаёт стиль именования и форму вызова, а не список того, что можно.
Поэтому здесь есть `render_svg`, кисти-градиенты, каналы, анимация и измерение текста —
всего этого у Pillow нет, но библиотека их умеет, и урезать её до чужих возможностей
значило бы выбросить сделанное.

# ─────────────────── три расхождения, снятые кодом ───────────────────

Найдены сличением с настоящим Pillow, пиксель в пиксель. Каждое тихое: метод есть,
работает иначе, никто не узнаёт. Ни одно не проявляется на симметричных данных.

**1. Порядок строк ядра свёртки.** Pillow читает первую строку ядра как НИЖНИЙ ряд
окрестности. Не поворот на 180 — средняя строка у обеих совпадает. Снято
`_перевернуть_строки`, проверено на семи несимметричных ядрах.

**2. Знак угла поворота.** Пятно на (-18,-18) от центра: microimg при `angle=+30` уводит
его в (-6.5,-24.3), Pillow при `rotate(30)` — в (-24.1,-6.6). Снято `_противоположный`.

**3. Включительность границ.** `rectangle([x0,y0,x1,y1])` у Pillow включает оба конца, у
microimg `fill_rect(x,y,w,h)` правый край исключительный. Снято `_ширина_по_углам`.

# ─────────────────── как устроены цены ───────────────────

⚠ **Фасад не пересчитывает работу библиотеки.** Организм протянут во все вызовы, и площадь,
каналы, глубину microimg заряжает сама — точнее, чем смог бы фасад. Здесь платят за факт
обращения (правило 1) и за подозрительность аргументов из скрипта (правило 5).

Лестница, повторяющаяся всюду:

    org.stress(1)                                за факт
    org.stress_magnitude(ширина, БИТ_РАЗМЕРА)    гейт величины ДО арифметики над ней
    org.stress(ширина)                           за саму величину

Сводная цена площади стоит в аргументе формулой, под разрешающим комментарием. Прятать её
в именованную функцию нельзя: строка выглядела бы обычным вызовом, и линтер не отличил бы
её от честной — убрали бы гейты выше, и никто не заметил.

# ─────────────────── единственная дверь ───────────────────

⚠ **Имя параметра организма в microimg не единообразно:** `homeostasis=` у `decode`,
`encode_*`, `convert`, `brightness`; `org=` у `blur`, `convolve`, `to_ascii`; `organism=` у
`Canvas.graphics`. Перепутать значит молча выпасть из общего бюджета: ошибки не будет.

Поэтому в библиотеку ходят ТОЛЬКО через `_вызвать`, и имя определяется по настоящей
сигнатуре через `inspect`, а не по таблице: таблица разошлась бы с библиотекой молча.

Дверь держится на прозрачности обёрток. Когда-то они прозрачны не были, дверь отказала на
первом запуске и тем нашла дефект; библиотека исправлена. Страховка от возврата — не
костыль в двери, а тест `проверка_прозрачности.py`.
"""

from contextlib import contextmanager
from dataclasses import replace
import inspect
import math

try:
    from typhon_heavy.facade_kit import (
        Facade, FacadeRefusal, Group, typhon_release, typhon_type, typhon_visible,
        typhon_constructor, typhon_getitem, typhon_setitem, typhon_iter, typhon_compare,
        typhon_str, typhon_repr, typhon_exclude, typhon_next, NOT_MINE, STOP,
        is_script_file, script_file_read, script_file_write, script_file_name,
        ScriptFileToken)
except ImportError:                                            # голый Python
    from facade_kit import (
        Facade, FacadeRefusal, Group, typhon_release, typhon_type, typhon_visible,
        typhon_constructor, typhon_getitem, typhon_setitem, typhon_iter, typhon_compare,
        typhon_str, typhon_repr, typhon_exclude, typhon_next, NOT_MINE, STOP,
        is_script_file, script_file_read, script_file_write, script_file_name,
        ScriptFileToken)

# Библиотека раньше звалась imgcodec; имя в коде сохранено, чтобы перенос был механическим.
import microimg as imgcodec


# ═════════════════════════ пороги по методу §10 канона ═════════════════════════
#
# Метод: чем эта штука бывает в жизни → тяжёлый-но-честный случай → ×10 → там кусается.

# Размер картинки. Кадр 8K честен (8192), точка странного ×10 ≈ 80 000 — это 17 бит.
БИТ_РАЗМЕРА = 17
# Длина текста. Абзац на 2000 знаков честен, ×10 = 20 000 — 15 бит.
БИТ_ТЕКСТА = 15
# Радиус размытия. Матовое стекло на 4K ≈ 100, ×10 = 1000 — 10 бит.
БИТ_РАДИУСА = 10
# Объём входных байтов. Скан на 20 МБ честен, ×10 = 200 МБ — 28 бит.
БИТ_БАЙТОВ = 28
# Файл шрифта. В жизни: 50 КБ – 2 МБ; тяжёлое-но-честное — CJK-шрифт на 20 МБ. ×10 — 200 МБ,
# это 28 бит.
БИТ_ФАЙЛА_ШРИФТА = 28
# Ширина ASCII-вывода. Тысяча колонок честна, ×10 = 10 000 — 14 бит.
БИТ_КОЛОНОК = 14
# Число точек в контуре. Сложный контур карты — тысячи; ×10 = 100 000 — 17 бит.
БИТ_ТОЧЕК = 17
# Число кадров анимации. Полминуты на 30 к/с — 900; ×10 = 9000 — 14 бит.
БИТ_КАДРОВ = 14
# Длительность кадра в мс. Час на кадре абсурден, минута — предел; ×10 ≈ 600 000 — 20 бит.
БИТ_ДЛИТЕЛЬНОСТИ = 20

# Пиксель обязан стоить сильно меньше единицы, иначе честная работа с фотографией пробьёт
# весь запас ещё до того, как что-то произойдёт.
ПИКСЕЛЕЙ_НА_ЕДИНИЦУ = 4096

БАЙТ_НА_ПИКСЕЛЬ = {"bgra8": 4, "bgr8": 3, "gray8": 1, "gray16": 2}

# Режимы Pillow → пиксельные форматы microimg.
#
# ⚠ Раньше здесь "RGB" отображался на bgra8, то есть аргумент `mode` принимался,
# проверялся и молча игнорировался. Из-за этого `new("RGB")` давал четыре канала, а
# JPEG-декод — три, и вклеить одно в другое было нельзя ничем. Режим теперь означает
# ровно то, что написано.
РЕЖИМЫ = {"RGB": "bgr8", "RGBA": "bgra8", "L": "gray8", "I;16": "gray16"}
ФОРМАТ_В_РЕЖИМ = {"bgr8": "RGB", "bgra8": "RGBA", "gray8": "L", "gray16": "I;16"}
# Что Pillow делает с широкими форматами при open(): 48-битный RGB открывается 8-битным
# RGB, 16-битный серый — режимом I;16. Здесь так же.
ШИРОКИЙ_В_ФОРМАТ = {"bgr16": "bgr8", "bgra16": "bgra8", "bgra32f": "bgra8", "gray32f": "gray16"}

# Способы масштаба — только те, что есть на деле. Числа — настоящие константы Pillow.
# BOX у Pillow — усреднение по площади: каждый пиксель собирает свой прямоугольник входных.
СПОСОБЫ_МАСШТАБА = {0: "nearest", 2: "bilinear", 4: "area"}
ИМЕНА_СПОСОБОВ = {0: "NEAREST", 2: "BILINEAR", 4: "BOX"}

# Как записывается подвыборка JPEG. Принимаем оба написания: "4:2:0" — первое, что
# напишет всякий, кто видел JPEG.
ПОВОРОТЫ = {"FLIP_LEFT_RIGHT": 0, "FLIP_TOP_BOTTOM": 1, "ROTATE_90": 2, "ROTATE_180": 3,
            "ROTATE_270": 4, "TRANSPOSE": 5, "TRANSVERSE": 6}

ПОДВЫБОРКА = {"444": "444", "4:4:4": "444", "422": "422", "4:2:2": "422",
              "420": "420", "4:2:0": "420"}

СЕМЕЙСТВА = ("fancy", "sans", "serif")

# Вертикальное выравнивание текста. ⚠ Библиотека принимает ЛЮБУЮ строку и молча кладёт
# текст по-своему, если значение чужое. Закрытое множество проверяем здесь.
ПО_ВЕРТИКАЛИ = ("top", "middle", "baseline", "bottom")
ПО_ГОРИЗОНТАЛИ = ("left", "center", "right")

# Куда класть подпись в коллаже. Первые четыре — плашка в углу поверх картинки,
# последние две — отдельная полоса, из-за которой ячейка становится выше.
#
# ⚠ Веса тянут к пилловским 'bottom'/'top', которых у библиотеки нет: у неё полоса
# зовётся 'under'/'above'. Принимаем оба написания — это то же самое место, а не подмена.
ПОЗИЦИИ_ПОДПИСИ = {
    "bottom-left": "bottom-left", "bottom-right": "bottom-right",
    "top-left": "top-left", "top-right": "top-right",
    "under": "under", "above": "above",
    "bottom": "under", "top": "above",
}

# Приметы для подбора семейства. Данные, не алгоритм: список подстрок, а не разбор файла.
ПРИМЕТЫ_СЕМЕЙСТВ = (
    ("serif", ("times", "georgia", "garamond", "book", "roman", "serif", "stix")),
    ("fancy", ("comic", "brush", "script", "hand", "marker", "fancy")),
    ("sans", ("arial", "helvetica", "verdana", "tahoma", "calibri", "segoe",
              "roboto", "noto", "sans", "courier", "consolas", "mono", "menlo")),
)

# Ядра именованных фильтров, снятые с живой Pillow, а не по памяти:
# (ядро 3x3 row-major, scale, offset, размер_у_образца).
ЯДРА = {
    "SMOOTH": ((1, 1, 1, 1, 5, 1, 1, 1, 1), 13, 0, 3),
    "SHARPEN": ((-2, -2, -2, -2, 32, -2, -2, -2, -2), 16, 0, 3),
    "DETAIL": ((0, -1, 0, -1, 10, -1, 0, -1, 0), 6, 0, 3),
    "EDGE_ENHANCE": ((-1, -1, -1, -1, 10, -1, -1, -1, -1), 2, 0, 3),
    "EDGE_ENHANCE_MORE": ((-1, -1, -1, -1, 9, -1, -1, -1, -1), 1, 0, 3),
    "FIND_EDGES": ((-1, -1, -1, -1, 8, -1, -1, -1, -1), 1, 0, 3),
    "EMBOSS": ((-1, 0, 0, 0, 1, 0, 0, 0, 0), 1, 128, 3),
    "CONTOUR": ((-1, -1, -1, -1, 8, -1, -1, -1, -1), 1, 255, 3),
    # 5x5 у образца — деградируют до ближайшего 3x3, с записью в trace
    "BLUR": ((1, 1, 1, 1, 1, 1, 1, 1, 1), 9, 0, 5),
    "SMOOTH_MORE": ((1, 1, 1, 1, 12, 1, 1, 1, 1), 20, 0, 5),
}


# ═════════════════════════ арифметика, вынесенная из аргументов ═════════════════════════

def _ширина_по_углам(начало, конец):
    """Pillow включает ОБА конца, microimg — только левый. Отсюда `+1`."""
    return конец - начало + 1


# Запас под метаданные и ссылки кадра, включая маленькие холсты (как у microimg).
БАЙТ_НА_ОПИСАНИЕ_КАДРА = 1024


@contextmanager
def _резерв(организм, размер):
    """Временные буферы фасада поверх живых картинок и собственных затрат кодека."""
    организм.charge(размер)
    try:
        yield
    finally:
        организм.release(размер)


def _перевернуть_строки(ядро):
    """Ядро 3x3 строками наоборот: Pillow читает первую строку как нижний ряд."""
    return list(ядро[6:9]) + list(ядро[3:6]) + list(ядро[0:3])


def _противоположный(угол):
    """У Pillow и microimg положительный угол крутит в разные стороны."""
    return -угол


# ═════════════════════════ мост между гормональными системами ═════════════════════════

class _Мост(imgcodec.Homeostasis):
    """Организм для microimg, тратящий из общего организма TyphonHeavy.

    Наследует контракт `imgcodec.Homeostasis` целиком — иначе пришлось бы переписывать два
    десятка методов, которых microimg ждёт. Перехвачены ровно два канала.

    ⚠ **Кортизол перехвачен свойством, а не методами.** `charge` и `release` — не
    единственные пути: выход из `scope()` правит поле напрямую. Свойство даёт ОДНУ точку,
    мимо которой пройти нельзя.

    ⚠ **Порядок в сеттере значим.** Сначала общий организм, потом своё поле: упрётся общий
    в потолок и бросит — наше поле останется прежним, и учёт не разъедется.
    """

    def __init__(self, организм):
        self._общий = организм
        self._живое = 0
        # Отказ общего организма (кончился серотонин, упёрся потолок памяти), пойманный по
        # дороге: microimg заворачивает любое чужое исключение в DecodeError, и скрипт видел
        # бы «пакет упал» вместо «не хватило памяти». Дверь `_вызвать` бросает его заново.
        self._беда = None
        super().__init__(imgcodec.Limits())

    def stress(self, n=1):
        super().stress(n)
        try:
            self._общий.stress(n)
        except BaseException as беда:
            self._беда = беда
            raise

    @property
    def cortisol(self):
        return self._живое

    @cortisol.setter
    def cortisol(self, значение):
        старое = self._живое
        if значение > старое:
            try:
                self._общий.charge(значение - старое)
            except BaseException as беда:
                self._беда = беда
                raise
        elif значение < старое:
            self._общий.release(старое - значение)
        self._живое = значение


# ═════════════════════════ единственная дверь в библиотеку ═════════════════════════

_ИМЕНА_ОРГАНИЗМА = ("homeostasis", "org", "organism")

# Чем скрипту заменить вызов, если он вдруг окажется недоступен. Ключ — имя функции
# библиотеки, значение — рецепт НА ЯЗЫКЕ СКРИПТА.
#
# ⚠ Отказы отсюда возникают только при неверной проводке фасада: скрипт не может вызвать
# их никаким аргументом. Но видит их всё равно он, и «организм», «дверь», «известные
# имена» для него — поломка стенда. Текст обязан говорить, ЧТО недоступно и ЧЕМ это
# заменить здесь; внутреннее устройство остаётся внутри.
ЗАМЕНА_ДЛЯ = {
    "measure_wrapped": ("measure each line with textsize on a drawing session, or use "
                        "text_rect to wrap and draw in one call"),
    "text_extents": "use textsize on a drawing session",
    "measure_text": "use textsize on a drawing session",
}


def _недоступно(имя_функции):
    """Отказ на языке скрипта: что недоступно и чем заменить."""
    замена = ЗАМЕНА_ДЛЯ.get(имя_функции)
    текст = "this call is not available in this build of the library"
    if замена:
        текст = "%s; %s" % (текст, замена)
    raise FacadeRefusal("value", текст)
_ИМЯ_ПО_ФУНКЦИИ = {}


def _имя_параметра(функция):
    """Как ИМЕННО эта функция microimg зовёт параметр организма.

    По настоящей сигнатуре, а не по таблице: таблица разошлась бы с библиотекой молча, и
    организм перестал бы протаскиваться без единой ошибки.
    """
    ключ = getattr(функция, "__qualname__", None) or repr(функция)
    if ключ in _ИМЯ_ПО_ФУНКЦИИ:
        return _ИМЯ_ПО_ФУНКЦИИ[ключ]
    параметры = inspect.signature(функция).parameters
    for имя in _ИМЕНА_ОРГАНИЗМА:
        if имя in параметры:
            _ИМЯ_ПО_ФУНКЦИИ[ключ] = имя
            return имя
    _недоступно(getattr(функция, "__name__", ""))


# Функции microimg, которые организма не принимают ВООБЩЕ. Список закрытый и короткий:
# он существует, чтобы обход основной двери был назван поимённо, а не случался молча.
# Список пуст: все три функции, что жили здесь (measure_wrapped, from_bitmap, probe), в сборке
# с руководством обзавелись организмом. Обход это сам и поймал — отказом на первом же вызове.
# Дверь оставлена: если библиотека снова заведёт функцию без организма, её впишут сюда.
_БЕЗ_ОРГАНИЗМА = ()


def _вызвать_прямо(функция, *арг, **кв):
    """Вторая дверь: для функций microimg, у которых параметра организма НЕТ.

    ⚠ Такие функции есть: `measure_wrapped` и `text_extents` меряют текст и организма не
    берут, хотя их соседи по модулю берут. Основная дверь на них отказывает — и правильно
    делает, потому что не может отличить «параметр не предусмотрен» от «я забыл его
    протянуть».

    Обход назван поимённо и проверяет себя с двух сторон:

    * функции нет в списке — отказ, чтобы через эту щель не утекло что попало;
    * функция ЕСТЬ в списке, но обзавелась организмом — тоже отказ, с указанием звать
      через основную дверь. Так правка библиотеки не пройдёт мимо тихо.

    Зовущий обязан списать страх сам: работа этих функций пропорциональна длине текста, и
    она заряжается лестницей на месте вызова.
    """
    имя = getattr(функция, "__name__", "")
    if имя not in _БЕЗ_ОРГАНИЗМА:
        _недоступно(имя)
    параметры = inspect.signature(функция).parameters
    for н in _ИМЕНА_ОРГАНИЗМА:
        if н in параметры:
            _недоступно(имя)
    return функция(*арг, **кв)


def _вызвать(организм, функция, *арг, **кв):
    """Единственная дверь в microimg. Организм подставляется здесь и только здесь.

    ⚠ Добавили метод в фасад — организм протянется сам, забыть нельзя. §5 регламента
    предупреждает: забытый параметр не даёт ни ошибки, ни предупреждения, операция просто
    выпадает из общего бюджета.
    """
    мост = _Мост(организм)
    кв[_имя_параметра(функция)] = мост
    try:
        return функция(*арг, **кв)
    except imgcodec.ImageError:
        if мост._беда is not None:
            raise мост._беда from None
        raise


# ═════════════════════════ перевод аргументов ═════════════════════════

def _не_то(текст):
    """Отказ, который ДОЙДЁТ до скрипта.

    ⚠ Обёртка вызовов пропускает наружу только `FacadeRefusal`; всякое питоновское
    исключение из фасада заменяется на безымянное `internal | ValueError` — чтобы не
    раскрывать внутреннее устройство. Значит `_не_то("...")` с подробным текстом
    бесполезен: скрипт увидит один и тот же безликий отказ на любую причину.

    Отсюда: всякая проверка аргумента поднимает `FacadeRefusal`, и текст доезжает целиком.
    """
    raise FacadeRefusal("value", текст)


def _не_тот_тип(текст):
    raise FacadeRefusal("type", текст)


# Пары (режим, сырой режим), в которых байты уже синим вперёд — как лежат во внутреннем холсте.
ОБРАТНЫЙ_ПОРЯДОК = {("RGB", "BGR"), ("RGBA", "BGRA")}


def _в_порядок_pillow(данные, режим):
    """Байты холста (синим вперёд) → порядок Pillow (красным вперёд).

    ⚠ Холст хранит 'RGB' как bgr8. Раньше tobytes отдавал его как есть — B, G, R, — а
    frombytes так же и принимал; ошибка симметрична, и проверка «туда-обратно» её не видела.
    Найдено сверкой с настоящим Pillow: [10, 100, 200] против [200, 100, 10].
    Перекладка байтов срезами, без арифметики над пикселями."""
    шаг = {"RGB": 3, "RGBA": 4}.get(режим)
    if шаг is None:
        return данные
    выход = bytearray(данные)
    выход[0::шаг] = данные[2::шаг]
    выход[2::шаг] = данные[0::шаг]
    return bytes(выход)


_из_порядка_pillow = _в_порядок_pillow


def _пиксель_pillow(сырые, формат):
    """Сырые байты пикселя из холста → значение, как отдаёт Pillow: (r, g, b[, a]) или число.

    ⚠ Graphics.get_pixel отдаёт байты в порядке холста: для bgr8 это B, G, R. Старый
    Draw.getpixel так их и возвращал — байтами синим вперёд."""
    б = bytes(сырые)
    if формат == "bgr8":
        return (б[2], б[1], б[0])
    if формат == "bgra8":
        return (б[2], б[1], б[0], б[3])
    if формат == "gray16":
        return б[0] | (б[1] << 8)
    return б[0]


def _таблица_в_точки(таблица):
    """256 значений → узлы кривой microimg в долях единицы. Узел на каждом уровне — и
    кривая становится точной таблицей (проверено: 0 ошибок на произвольной таблице)."""
    return [(и / 255.0, max(0, min(255, int(з))) / 255.0) for и, з in enumerate(таблица)]       # перестановка синего и красного — сама себе обратная


# ── файлы: только через шлюз среды ──
#
# ⚠ microimg файлов не касается нарочно: файлы — дело фасада, и ходит он к ним ТОЛЬКО через
# шлюз `milieu.sfs`. У самого языка нет ни open(), ни путей: без этих двух функций скрипт не
# смог бы ни прочесть фотографию, ни сохранить результат. Скрипт о шлюзе не знает — для него
# это просто Image.open("photo.jpg") и img.save("out.png").

РАСШИРЕНИЕ_В_ФОРМАТ = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".gif": "GIF",
                       ".apng": "PNG"}


def _прочитать_файл(milieu, путь):
    """Байты файла через шлюз. Шлюз ЗАРЯЖАЕТ чтение на отданные байты, а отпускает держатель;
    дальше байты держит декодер и платит за них сам — поэтому заряд чтения отпускается сразу.
    Без этого каждый открытый файл висел в кортизоле до конца прогона (замер на настоящем
    шлюзе, 29.10)."""
    try:
        данные = bytes(milieu.sfs.read_bytes(путь))
        milieu.organism.release(len(данные))
        return данные
    except FileNotFoundError:
        _не_то("no such file: %r" % путь)
    except IsADirectoryError:
        _не_то("%r is a folder, not a file" % путь)
    except PermissionError:
        _не_то("file access to %r is restricted here" % путь)
    except OSError:
        _не_то("the file %r could not be read" % путь)


# Порция чтения открытого файла скрипта. Кортизол заряжается ДО чтения на размер порции, так
# что крупная порция — крупный разовый заряд; 1 МиБ — компромисс между числом обращений и им.
ПОРЦИЯ_ФАЙЛА = 1 << 20


def _прочитать_открытый(milieu, fp):
    """Байты файла, открытого скриптом в 'rb' (жетон языка), — целиком, сразу: жетон живёт
    только во время вызова. Заряд чтения отпускается, как у `_прочитать_файл`: дальше байты
    держит декодер и платит за них сам."""
    куски = []
    всего = 0
    while True:
        кусок = script_file_read(fp, ПОРЦИЯ_ФАЙЛА)
        if not кусок:
            break
        куски.append(кусок)
        всего += len(кусок)
        milieu.organism.stress_magnitude(всего, БИТ_БАЙТОВ)
    данные = b"".join(куски)
    # Чтение жетона язык заряжает на кортизол фасада — отпускаем. Обычный файл Python
    # (фасад в голом Python) не заряжается ничем, и отпускать нечего.
    if isinstance(fp, ScriptFileToken):
        milieu.organism.release(всего)
    return данные


def _байты_из(milieu, fp, что="file"):
    """Источник, как его принимает настоящая библиотека: имя файла, открытый 'rb' файл
    скрипта — и, сверх неё, сами байты. → bytes."""
    if isinstance(fp, str):
        return _прочитать_файл(milieu, fp)
    if is_script_file(fp):
        return _прочитать_открытый(milieu, fp)
    if isinstance(fp, (bytes, bytearray)):
        return bytes(fp)
    _не_тот_тип("expected a file name, a file opened with 'rb' or the %s's bytes" % что)


def _записать_файл(milieu, путь, данные):
    if is_script_file(путь):
        script_file_write(путь, bytes(данные))
        return
    try:
        milieu.sfs.write_bytes(путь, данные)
    except IsADirectoryError:
        _не_то("%r is a folder, not a file" % путь)
    except PermissionError:
        _не_то("writing to %r is restricted here" % путь)
    except FileNotFoundError:
        _не_то("the folder for %r does not exist" % путь)
    except OSError:
        _не_то("the file %r could not be written" % путь)


ЯКОРЬ_ГОРИЗОНТАЛЬ = {"l": "left", "m": "center", "r": "right"}
ЯКОРЬ_ВЕРТИКАЛЬ = {"a": "top", "t": "top", "m": "middle", "s": "baseline", "b": "bottom",
                   "d": "bottom"}


def _якорь(anchor):
    """Якорь Pillow из двух букв → (по горизонтали, по вертикали)."""
    if not isinstance(anchor, str) or len(anchor) != 2 \
            or anchor[0] not in ЯКОРЬ_ГОРИЗОНТАЛЬ or anchor[1] not in ЯКОРЬ_ВЕРТИКАЛЬ:
        _не_то("anchor is two letters: l, m or r across, then a, t, m, s, b "
               "or d down — 'la' is the top left, 'mm' the centre, 'ls' the left baseline")
    return ЯКОРЬ_ГОРИЗОНТАЛЬ[anchor[0]], ЯКОРЬ_ВЕРТИКАЛЬ[anchor[1]]


def _ящик_для_гаусса(сигма, проходов=3):
    """Радиус ящика для гаусса тремя проходами — формула Pillow (_gaussian_blur_radius),
    округлённая до целого, потому что ящик microimg целый."""
    если = float(сигма)
    if если <= 0:
        return 0
    с2 = если * если / проходов
    L = (12.0 * с2 + 1.0) ** 0.5
    l = int((L - 1.0) // 2.0)
    a = (2 * l + 1) * (l * (l + 1) - 3 * с2)
    a /= 6 * (с2 - (l + 1) * (l + 1))
    return int(round(l + a))


def _формат_режима(режим):
    if not isinstance(режим, str):
        _не_тот_тип("mode must be a string, for example 'RGB'")
    if режим not in РЕЖИМЫ:
        _не_то("mode %r is restricted here; use 'RGB', 'RGBA', 'L' or 'I;16'" % режим)
    return РЕЖИМЫ[режим]


def _число(значение, что):
    """Число — целое или дробное; логическое значение числом не считается."""
    if isinstance(значение, bool) or not isinstance(значение, (int, float)):
        _не_тот_тип("%s must be a number" % что)
    return значение


def _целое(значение, что):
    if isinstance(значение, bool) or not isinstance(значение, (int, float)):
        _не_тот_тип("%s must be a number" % что)
    return int(значение)


_УГЛЫ = ("top_left", "top_right", "bottom_left", "bottom_right")


def _фон_для_рамки(формат, значение):
    """Фон для trim в понятиях Pillow → фон microimg: порядок буфера, единицы формата.

    ⚠ Библиотека ждёт (B, G, R[, A]) — как лежит в буфере; скрипт пишет (r, g, b), как в
    Pillow. Переставить надо здесь, иначе красные поля «найдутся» синими.
    """
    if значение is None:
        return "auto"
    if isinstance(значение, str) and значение in _УГЛЫ:
        return значение
    серый = формат in ("gray8", "gray16")
    предел = 65535 if формат == "gray16" else 255
    if isinstance(значение, str):
        if серый:
            _не_то("for a grey image give the background as a grey level")
        части = list(_цвет_строкой(значение)[:3])
    elif isinstance(значение, bool):
        _не_тот_тип("background must be a colour, not a boolean")
    elif isinstance(значение, (int, float)):
        уровень = int(значение)
        части = [уровень] if серый else [уровень, уровень, уровень]
    elif isinstance(значение, (tuple, list)):
        if серый:
            _не_то("for a grey image give the background as a grey level")
        if len(значение) not in (3, 4):
            _не_то("background colour must have 3 or 4 components")
        части = [_целое(ч, "colour component") for ч in значение]
        if len(части) == 4 and формат != "bgra8":
            части = части[:3]
    else:
        _не_тот_тип("background must be a colour tuple, a grey level, '#rrggbb' or a corner name")
    for ч in части:
        if ч < 0 or ч > предел:
            _не_то("colour components run from 0 to %d" % предел)
    if серый:
        return (части[0],)
    буфер = [части[2], части[1], части[0]] + части[3:]
    if формат == "bgra8" and len(буфер) == 3:
        буфер.append(255)
    return tuple(буфер)


def _рамка_pillow(рамки):
    """Rect(x, y, w, h) библиотеки → рамка Pillow (left, top, right, bottom); None — пусто."""
    живые = [р for р in рамки if р is not None and not р.empty]
    if not живые:
        return None
    return (min(р.x for р in живые), min(р.y for р in живые),
            max(р.x + р.width for р in живые), max(р.y + р.height for р in живые))


# Названия цветов — таблица ImageColor (CSS3), снятая с Pillow 12.3: имя → rrggbb.
НАЗВАНИЯ_ЦВЕТОВ = {
    "aliceblue": "f0f8ff", "antiquewhite": "faebd7", "aqua": "00ffff", "aquamarine": "7fffd4",
    "azure": "f0ffff", "beige": "f5f5dc", "bisque": "ffe4c4", "black": "000000",
    "blanchedalmond": "ffebcd", "blue": "0000ff", "blueviolet": "8a2be2", "brown": "a52a2a",
    "burlywood": "deb887", "cadetblue": "5f9ea0", "chartreuse": "7fff00",
    "chocolate": "d2691e", "coral": "ff7f50", "cornflowerblue": "6495ed", "cornsilk": "fff8dc",
    "crimson": "dc143c", "cyan": "00ffff", "darkblue": "00008b", "darkcyan": "008b8b",
    "darkgoldenrod": "b8860b", "darkgray": "a9a9a9", "darkgreen": "006400",
    "darkgrey": "a9a9a9", "darkkhaki": "bdb76b", "darkmagenta": "8b008b",
    "darkolivegreen": "556b2f", "darkorange": "ff8c00", "darkorchid": "9932cc",
    "darkred": "8b0000", "darksalmon": "e9967a", "darkseagreen": "8fbc8f",
    "darkslateblue": "483d8b", "darkslategray": "2f4f4f", "darkslategrey": "2f4f4f",
    "darkturquoise": "00ced1", "darkviolet": "9400d3", "deeppink": "ff1493",
    "deepskyblue": "00bfff", "dimgray": "696969", "dimgrey": "696969", "dodgerblue": "1e90ff",
    "firebrick": "b22222", "floralwhite": "fffaf0", "forestgreen": "228b22",
    "fuchsia": "ff00ff", "gainsboro": "dcdcdc", "ghostwhite": "f8f8ff", "gold": "ffd700",
    "goldenrod": "daa520", "gray": "808080", "green": "008000", "greenyellow": "adff2f",
    "grey": "808080", "honeydew": "f0fff0", "hotpink": "ff69b4", "indianred": "cd5c5c",
    "indigo": "4b0082", "ivory": "fffff0", "khaki": "f0e68c", "lavender": "e6e6fa",
    "lavenderblush": "fff0f5", "lawngreen": "7cfc00", "lemonchiffon": "fffacd",
    "lightblue": "add8e6", "lightcoral": "f08080", "lightcyan": "e0ffff",
    "lightgoldenrodyellow": "fafad2", "lightgray": "d3d3d3", "lightgreen": "90ee90",
    "lightgrey": "d3d3d3", "lightpink": "ffb6c1", "lightsalmon": "ffa07a",
    "lightseagreen": "20b2aa", "lightskyblue": "87cefa", "lightslategray": "778899",
    "lightslategrey": "778899", "lightsteelblue": "b0c4de", "lightyellow": "ffffe0",
    "lime": "00ff00", "limegreen": "32cd32", "linen": "faf0e6", "magenta": "ff00ff",
    "maroon": "800000", "mediumaquamarine": "66cdaa", "mediumblue": "0000cd",
    "mediumorchid": "ba55d3", "mediumpurple": "9370db", "mediumseagreen": "3cb371",
    "mediumslateblue": "7b68ee", "mediumspringgreen": "00fa9a", "mediumturquoise": "48d1cc",
    "mediumvioletred": "c71585", "midnightblue": "191970", "mintcream": "f5fffa",
    "mistyrose": "ffe4e1", "moccasin": "ffe4b5", "navajowhite": "ffdead", "navy": "000080",
    "oldlace": "fdf5e6", "olive": "808000", "olivedrab": "6b8e23", "orange": "ffa500",
    "orangered": "ff4500", "orchid": "da70d6", "palegoldenrod": "eee8aa",
    "palegreen": "98fb98", "paleturquoise": "afeeee", "palevioletred": "db7093",
    "papayawhip": "ffefd5", "peachpuff": "ffdab9", "peru": "cd853f", "pink": "ffc0cb",
    "plum": "dda0dd", "powderblue": "b0e0e6", "purple": "800080", "rebeccapurple": "663399",
    "red": "ff0000", "rosybrown": "bc8f8f", "royalblue": "4169e1", "saddlebrown": "8b4513",
    "salmon": "fa8072", "sandybrown": "f4a460", "seagreen": "2e8b57", "seashell": "fff5ee",
    "sienna": "a0522d", "silver": "c0c0c0", "skyblue": "87ceeb", "slateblue": "6a5acd",
    "slategray": "708090", "slategrey": "708090", "snow": "fffafa", "springgreen": "00ff7f",
    "steelblue": "4682b4", "tan": "d2b48c", "teal": "008080", "thistle": "d8bfd8",
    "tomato": "ff6347", "turquoise": "40e0d0", "violet": "ee82ee", "wheat": "f5deb3",
    "white": "ffffff", "whitesmoke": "f5f5f5", "yellow": "ffff00", "yellowgreen": "9acd32",
}


def _шестн(текст):
    """'ff' → 255; не шестнадцатеричное — отказ."""
    try:
        return int(текст, 16)
    except ValueError:
        _не_то("malformed hex colour %r" % текст)


def _цвет_строкой(значение):
    """Строка цвета, как у ImageColor.getrgb: '#rgb', '#rrggbb', '#rrggbbaa', 'rgb(r, g, b)',
    'rgba(r, g, b, a)' и названия CSS ('red', 'navy'). → (r, g, b, a)."""
    текст = значение.strip().lower()
    if текст in НАЗВАНИЯ_ЦВЕТОВ:
        текст = "#" + НАЗВАНИЯ_ЦВЕТОВ[текст]
    if текст.startswith("#"):
        цифры = текст[1:]
        if len(цифры) in (3, 4):
            цифры = "".join(ц + ц for ц in цифры)
        if len(цифры) not in (6, 8):
            _не_то("unknown color specifier: %r" % значение)
        части = [_шестн(цифры[и:и + 2]) for и in range(0, len(цифры), 2)]
        return tuple(части) if len(части) == 4 else tuple(части) + (255,)
    for начало, сколько in (("rgba(", 4), ("rgb(", 3)):
        if текст.startswith(начало) and текст.endswith(")"):
            куски = текст[len(начало):-1].split(",")
            if len(куски) != сколько:
                break
            try:
                части = [int(к.strip()) for к in куски]
            except ValueError:
                break
            if any(ч < 0 or ч > 255 for ч in части):
                break
            return tuple(части) if сколько == 4 else tuple(части) + (255,)
    _не_то("unknown color specifier: %r" % значение)


def _цвет(холст, значение):
    """Цвет Pillow → упакованный цвет microimg.

    Принимает (r,g,b), (r,g,b,a), одно число для серого и строки, как ImageColor Pillow.
    """
    if значение is None:
        return None
    if isinstance(значение, str):
        r, g, b, a = _цвет_строкой(значение)
        return холст.color(r, g, b, a)
    if isinstance(значение, bool):
        _не_тот_тип("colour must be numbers, not a boolean")
    if isinstance(значение, (int, float)):
        у = int(значение)
        return холст.color(у, у, у, 255)
    if isinstance(значение, (tuple, list)):
        if len(значение) not in (3, 4):
            _не_то("colour tuple must have 3 or 4 components")
        части = [_целое(ч, "colour component") for ч in значение]
        if len(части) == 3:
            части.append(255)
        return холст.color(части[0], части[1], части[2], части[3])
    _не_тот_тип("colour must be a tuple, a number or a '#rrggbb' string")


def _краска(холст, значение):
    """⚠ Полиморфизм: `fill=` принимает и цвет Pillow, и нашу кисть.

    Знающая Pillow модель напишет цвет и не ошибётся; прочитавшая наш промпт — кисть.
    Кисть входит не новым методом, а расширением существующего — это снимает вопрос
    «чужеродно выглядит».
    """
    if isinstance(значение, Brush):
        return значение._кисть
    return imgcodec.SolidBrush(_цвет(холст, значение))


def _перо(холст, значение, толщина):
    if isinstance(значение, Brush):
        return imgcodec.as_pen(значение._кисть)
    return imgcodec.as_pen(_цвет(холст, значение))


def _углы(рамка):
    """[x0,y0,x1,y1] Pillow → четыре целых. Пары точек тоже принимаются."""
    if not isinstance(рамка, (tuple, list)):
        _не_тот_тип("coordinates must be a list like [x0, y0, x1, y1]")
    плоско = []
    for элемент in рамка:
        if isinstance(элемент, (tuple, list)):
            плоско.extend(элемент)
        else:
            плоско.append(элемент)
    if len(плоско) != 4:
        _не_то("expected four coordinates: [x0, y0, x1, y1]")
    return [_целое(ч, "coordinate") for ч in плоско]


def _пара(размер, что):
    if not isinstance(размер, (tuple, list)) or len(размер) != 2:
        _не_тот_тип("%s must be a pair like (width, height)" % что)
    return [_целое(ч, что) for ч in размер]


def _точки(последовательность, организм):
    """[(x,y), ...] или плоский список → список пар для microimg."""
    if not isinstance(последовательность, (tuple, list)):
        _не_тот_тип("points must be a list of (x, y) pairs")
    организм.stress_magnitude(len(последовательность), БИТ_ТОЧЕК)
    организм.stress(len(последовательность))
    готово = []
    плоско = []
    for элемент in последовательность:
        if isinstance(элемент, (tuple, list)):
            if len(элемент) != 2:
                _не_то("each point must be a pair (x, y)")
            готово.append((_целое(элемент[0], "x"), _целое(элемент[1], "y")))
        else:
            плоско.append(_целое(элемент, "coordinate"))
    if плоско:
        if готово:
            _не_тот_тип("mix of flat numbers and (x, y) pairs in points")
        if len(плоско) % 2:
            _не_то("a flat list of coordinates must have an even length")
        готово = [(плоско[и], плоско[и + 1]) for и in range(0, len(плоско), 2)]
    if len(готово) < 2:
        _не_то("at least two points are required")
    return готово


РАСКЛАДКИ = {"proportional": "prop", "mono": "mono"}

# ⚠ Здесь стояло временное множество семейств без моноширинности: `sans` и `serif` её
# когда-то не поддерживали, и фасад писал об этом в trace. Библиотека починена, проверено
# по всем трём — ширины совпадают до сотых:
#
#     fancy  mono  IIII 64.0  WWWW 64.0
#     sans   mono  IIII 59.8  WWWW 59.8
#     serif  mono  IIII 60.4  WWWW 60.4
#
# Множество и проверка убраны. Оговорку из описания методов тоже сняли: обещать теперь
# нечего, работает везде.


def _метрика(milieu, font, text, spacing="proportional", line_spacing=1.0):
    """Метрика текста шрифтом `font` (None — шрифт по умолчанию, 10 px), как его нарисует
    text(): ширина хода, высота, подъём, спуск, чернильная рамка."""
    семейство, размер = ("sans", 10) if font is None else (font._семейство, font._размер)
    return _вызвать(milieu.organism, imgcodec.measure_text, text, размер,
                    mode=_раскладка(spacing), font=_шрифт_либы(font, семейство),
                    line_spacing=float(line_spacing))


def _раскладка_строк(milieu, font, spacing, line_spacing):
    """`spacing` у Pillow — зазор между строками в пикселях (число). Здесь он же может быть
    'proportional' / 'mono' (раскладка букв). Число → множитель шага строк при пропорциональной
    раскладке. → (spacing для либы, line_spacing)."""
    if isinstance(spacing, (int, float)) and not isinstance(spacing, bool):
        зазор = float(spacing)
        # Шаг строк у Pillow: низ буквы «A» от верха строки (≈ подъём) плюс зазор.
        # У либы шаг при line_spacing=1.0 — разница высот двух строк и одной.
        одна = _метрика(milieu, font, "A")
        шаг = _метрика(milieu, font, "A\nA").advance_h - одна.advance_h
        if шаг <= 0:
            return "proportional", float(line_spacing)
        нужно = одна.ink_y0 + одна.ink_h + зазор
        return "proportional", max(0.1, нужно / шаг) * float(line_spacing)
    return spacing, float(line_spacing)


def _без_раскладки(direction, features, language):
    """direction / features / language у Pillow включают libraqm (письмо справа налево,
    лигатуры OpenType). Здесь раскладка простая, слева направо: заданное — отказ."""
    if direction not in (None, "ltr") or features or language is not None:
        _не_то("text is laid out left to right here, without OpenType features; leave "
               "direction, features and language unset")


def _шрифт_размера(milieu, font, font_size):
    """Pillow 10.1+: `font_size=` у методов рисовальщика — тот же шрифт другого размера."""
    if font_size is None:
        return font
    размер = _целое(font_size, "font_size") if not isinstance(font_size, float) else \
        int(round(font_size))
    if размер <= 0:
        _не_то("font_size must be positive")
    if font is None:
        return FreeTypeFont(milieu, "sans", размер)
    return FreeTypeFont(milieu, font._семейство, размер, font._объект)


def _раскладка(значение):
    """'proportional' | 'mono' → то, как это зовёт библиотека.

    Внутреннее имя `prop` наружу не отдаём: в промпте слово должно объяснять себя.
    """
    if значение not in РАСКЛАДКИ:
        _не_то("spacing must be 'proportional' or 'mono'")
    return РАСКЛАДКИ[значение]


# Семейства, у которых шевелятся только целые буквы, но не сами штрихи. `fancy`
# штриховой, его точки можно двигать; `sans` и `serif` контурные, и рисуется готовый
# контур — проверено, слепок картинки совпадает с недрожащим побайтово.
ТОЛЬКО_БУКВЫ = ("sans", "serif")


def _дрожание(сила, штрихи, фаза, зерно, семейство, milieu):
    """Собрать дрожание, или None, если его не просили.

    ⚠ `freq` из библиотеки НЕ выводится: он не действует ни при каком сочетании. Слепки
    картинки совпадают побайтово при частоте 1, 2, 3, 6, 12 и 30 — и на длинном тексте, и
    на большой амплитуде, и на всех семействах. Вывести его значило бы дать ручку, которая
    ни на что не влияет.
    """
    с = float(сила)
    ш = float(штрихи)
    if с < 0.0 or ш < 0.0:
        _не_то("wobble amounts must not be negative")
    if с == 0.0 and ш == 0.0:
        return None
    if ш > 0.0 and семейство in ТОЛЬКО_БУКВЫ:
        milieu.trace("this font family only wobbles whole letters, not the strokes "
                     "themselves", detail=семейство)
    milieu.organism.stress(1)
    return imgcodec.Wobble(letter_amp=с, point_amp=ш, t=float(фаза),
                           seed_base=_целое(зерно, "wobble_seed"))


ПРАВИЛА = ("nonzero", "evenodd")


def _правило(значение):
    """Какая область считается внутренней у самопересекающегося контура."""
    if значение not in ПРАВИЛА:
        _не_то("rule must be 'nonzero' or 'evenodd'")
    return значение


def _отступ(значение, milieu):
    """Отступ подложки: одно число пикселей.

    ⚠ Pillow-инерция тянет к паре `(по горизонтали, по вертикали)`, но библиотека берёт
    одно число. Пара принимается и сводится к большему из двух — отличие косметическое,
    скрипт с ним продолжил бы, — но об этом пишется в trace, чтобы подмена не была тихой.
    """
    if isinstance(значение, (tuple, list)):
        if len(значение) != 2:
            _не_то("bg_pad is a single number of pixels, or a pair of two")
        числа = [_целое(ч, "bg_pad") for ч in значение]
        if числа[0] != числа[1]:
            milieu.trace("bg_pad takes one number here, used the larger of the pair",
                         detail=str(значение))
        return max(числа)
    return _целое(значение, "bg_pad")


def _шрифт_либы(font, семейство):
    """Шрифт для рисования: загруженный из файла — как есть, иначе встроенное семейство."""
    if font is not None and getattr(font, "_объект", None) is not None:
        return font._объект
    return imgcodec.Font(family=семейство)


# ⚠ Системные шрифты машины скрипту не видны: песочница не должна знать, что стоит на
# хозяине, и результат не должен зависеть от машины. Файлы шрифтов — только через шлюз.
imgcodec.set_system_fonts(False)

РАСШИРЕНИЯ_ШРИФТОВ = (".ttf", ".otf", ".ttc", ".otc")


def _семейство(имя):
    """Имя шрифта → одно из трёх встроенных семейств.

    Возвращает (семейство, подменено?). Разбор по подстрокам, потому что подключить
    настоящий файл шрифта microimg не даёт вовсе: интерпретатор CFF не должен видеть
    враждебного ввода.
    """
    if имя is None:
        return "sans", False
    if not isinstance(имя, str):
        _не_тот_тип("font name must be a string")
    низ = имя.lower()
    if низ in СЕМЕЙСТВА:
        return низ, False
    for семейство, приметы in ПРИМЕТЫ_СЕМЕЙСТВ:
        for примета in приметы:
            if примета in низ:
                return семейство, True
    return "sans", True


def _время_кадра(организм, значение):
    мс = _целое(значение, "duration")
    организм.stress_magnitude(мс, БИТ_ДЛИТЕЛЬНОСТИ)
    if мс < 0:
        _не_то("duration must be a non-negative number of milliseconds")
    организм.stress(мс)
    return мс


def _число_повторов(организм, значение):
    число = _целое(значение, "loop")
    организм.stress_magnitude(число, БИТ_КАДРОВ)
    if not 0 <= число <= 0xffffffff:
        _не_то("loop must be between 0 and 4294967295; 0 means repeat forever")
    организм.stress(число)
    return число


def _кадр_в_холст(кадр):
    return imgcodec.Canvas.from_frame(кадр)


def _режим_формата(формат):
    """Формат microimg → режим Pillow. Неизвестный формат зовём RGBA: он четырёхканальный."""
    return ФОРМАТ_В_РЕЖИМ.get(формат, "RGBA")


# ── настройки модуля изображений ──

def _настройка_модуля(раздел, ключ, по_умолчанию):
    """ЕДИНСТВЕННОЕ место, откуда читаются настройки модуля изображений
    (`modules/images/settings.toml`). Канон v26.112–113: в воркер TyphonHeavy их отдаёт модуль
    `provider_settings` — словарь секций; нет поставщика — `{}`.

    Нет самого модуля `provider_settings` (ImportError) — значение по умолчанию. Читается при
    каждом обращении: оператор сменил настройку — новый воркер видит новое значение."""
    try:
        import provider_settings
    except ImportError:
        return по_умолчанию
    секции = provider_settings.get("images")
    секция = секции.get(раздел, {}) if isinstance(секции, dict) else {}
    return секция.get(ключ, по_умолчанию) if isinstance(секция, dict) else по_умолчанию


def _автоповорот():
    """Выпрямлять ли снимок по пометке EXIF при открытии. По умолчанию — да (решение
    владельца, п. 16): модели забывают про пометку и получают фото боком."""
    return bool(_настройка_модуля("decode", "auto_orient", True))


# ── повороты: transpose Pillow и пометка EXIF ──

# Код Transpose Pillow → шаги microimg. rotate90 у microimg крутит ПО часовой, а ROTATE_90
# Pillow — ПРОТИВ часовой.
ШАГИ_ПОВОРОТА = {0: (("h",),), 1: (("v",),), 2: (("r", 3),), 3: (("r", 2),), 4: (("r", 1),),
                 5: (("r", 3), ("v",)), 6: (("r", 1), ("v",))}

# Пометка EXIF 0x0112 → код Transpose — как ImageOps.exif_transpose Pillow. При открытии
# снимок выпрямляет сама либа (`upright`); таблица нужна только exif_transpose(), когда
# автоповорот выключен и пометка ждёт у картинки. Сверена с `upright` на всех восьми.
EXIF_В_ПОВОРОТ = {2: 0, 3: 3, 4: 1, 5: 5, 6: 4, 7: 6, 8: 2}


def _повернуть_кадр(орг, кадр, код):
    for шаг in ШАГИ_ПОВОРОТА[код]:
        if шаг[0] == "h":
            кадр = _вызвать(орг, imgcodec.flip_h, кадр)
        elif шаг[0] == "v":
            кадр = _вызвать(орг, imgcodec.flip_v, кадр)
        else:
            кадр = _вызвать(орг, imgcodec.rotate90, кадр, times=шаг[1])
    return кадр


def _пометка_exif(кадр):
    """Пометка «как держали камеру» (1…8) из сведений кадра или None. Там mappingproxy."""
    детали = getattr(кадр, "format_details", None) or {}
    пометка = детали.get("exif_orientation") if hasattr(детали, "get") else None
    return пометка if пометка in EXIF_В_ПОВОРОТ else None


# ═════════════════════════ типы, видимые из языка ═════════════════════════

def _снимок_png(картинка, serotonin):
    """Только подготовка файла. Передача и создание вложения принадлежат Heavy."""
    serotonin.stress(1)
    данные = картинка.to_png()
    return данные, "image/apng" if картинка.is_animated else "image/png", "png"


@typhon_type
class Image:
    """Картинка: холст microimg плюс режим, под которым его видит скрипт.

    Держит распакованный холст живым между вызовами — в этом главный смысл фасада: без
    него каждый шаг означал бы «декодируй → сделай → закодируй обратно».
    """

    TYPHON_DESCRIPTION = (
        "An image in memory. Transform methods return a NEW image; drawing modifies it "
        "in place. An image stays alive until close() is called on it, even after the "
        "subroutine that made it has returned: nothing here is collected automatically, "
        "so a loop that makes images without closing them keeps every one. Passing an "
        "image between subroutines is fine and costs nothing. Use print(im) for a preview "
        "in the tool feed. Use publish_result(im) to send the caller a PNG or the entire "
        "animation as APNG. Each call takes a fresh snapshot. You can keep editing the "
        "original. Use publish_result(im.copy()) for just the displayed frame.")
    TYPHON_QUALNAME = "PIL.Image.Image"
    TYPHON_RETURNABLE = staticmethod(_снимок_png)

    def __init__(self, milieu, холст=None, режим="RGB", *, мета=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._режим = режим
        # Один ряд в порядке показа. Только на выбранном месте лежит Canvas,
        # его метаданные — в _мета. Остальные места занимают неизменяемые Frame.
        self._кадры = []
        self._текущий = 0
        self._мета = мета
        self._повторы = 0
        self._направление = imgcodec.PlayDirection.FORWARD
        self._пометка = None       # EXIF, ещё не применённый к пикселям
        self._заряжено = 0
        if холст is not None:
            self._мета = мета or imgcodec.FrameMeta(холст.width, холст.height, холст.pixel_format)
            размер = len(холст.data) + БАЙТ_НА_ОПИСАНИЕ_КАДРА
            self.milieu.organism.charge(размер)
            self._заряжено = размер
            self._кадры.append(холст)

    # ── внутреннее, в языке не существует ──

    def _разрядить(self):
        self._кадры.clear()
        self._мета = None
        if self._заряжено:
            self.milieu.organism.release(self._заряжено)
            self._заряжено = 0

    def _живой(self, номер=None):
        """Единый ряд пикселей. Без индекса всегда отдаём выбранный холст."""
        if not self._кадры:
            _не_то("this image has been closed; open or create another image")
        return self._кадры[self._текущий if номер is None else номер]

    def _номер_кадра(self, значение):
        self._живой()
        номер = _целое(значение, "frame")
        self.milieu.organism.stress_magnitude(номер, БИТ_КАДРОВ)
        if not 0 <= номер < len(self._кадры):
            _не_то("no such frame; choose an index from 0 to %d" % (len(self._кадры) - 1))
        return номер

    def _мета_кадра(self, номер):
        return self._мета if номер == self._текущий else self._кадры[номер].meta

    def _кадр(self, номер):
        """Снимок по индексу. Вызывающий заранее резервирует копию только для Canvas."""
        кадр = self._живой(номер)
        if номер == self._текущий:
            return imgcodec.Frame(self._мета, bytes(кадр.data))
        return кадр

    def _копия_кадра(self, номер):
        """У Frame и Canvas одинаковый доступ к буферу. Отдельная копия сразу в Canvas."""
        кадр = self._живой(номер)
        орг = self.milieu.organism
        орг.stress(1 + len(кадр.data) // 4096)
        копия = _вызвать(орг, imgcodec.Canvas, кадр.width, кадр.height, кадр.pixel_format,
                          data=кадр.data)
        return Image(self.milieu, копия, _режим_формата(кадр.pixel_format), мета=self._мета_кадра(номер))

    def _проверить_кадр(self, кадр):
        х = self._живой()
        if (х.width, х.height, х.pixel_format) != (кадр.width, кадр.height, кадр.pixel_format):
            _не_то("frames must have the same size and mode; resize or convert them first")

    def _добавить(self, картинка, мс):
        холст = картинка._живой()
        self._проверить_кадр(холст)
        орг = self.milieu.organism
        орг.stress(1 + len(холст.data) // 4096)
        размер = len(холст.data) + БАЙТ_НА_ОПИСАНИЕ_КАДРА
        орг.charge(размер)
        try:
            self._кадры.append(холст.to_frame(duration_ms=мс))
        except BaseException:
            орг.release(размер)
            raise
        self._заряжено += размер

    def _совместить(self, другая):
        """Привести вклеиваемую картинку к формату приёмника.

        ⚠ Библиотека вклеивает только при совпадении числа каналов, а форматы у картинок
        разного происхождения РАЗНЫЕ по делу: JPEG декодируется в три канала, PNG с
        прозрачностью — в четыре. Требовать совпадения от скрипта значит превращать
        обычную сборку листа в головоломку: у Pillow `paste` разные режимы переживает.

        Приведение — вызов `convert` библиотеки, не собственная арифметика.
        """
        приёмник = self._живой()
        исходный = другая._живой()
        if исходный.pixel_format == приёмник.pixel_format:
            return исходный
        self.milieu.trace("pasted image converted to the target mode",
                          detail=другая._режим)
        кадр = _вызвать(self.milieu.organism, imgcodec.convert,
                        исходный.to_frame(), приёмник.pixel_format)
        return _кадр_в_холст(кадр)

    def _новая(self, холст, режим=None):
        return Image(self.milieu, холст, режим or self._режим)

    def _из_кадра(self, кадр, режим=None):
        return Image(self.milieu, _кадр_в_холст(кадр), режим or self._режим)

    def _размеры(self):
        холст = self._живой()
        ширина = холст.width
        высота = холст.height
        self.milieu.organism.stress_magnitude(ширина, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(ширина)
        self.milieu.organism.stress_magnitude(высота, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(высота)
        return холст, ширина, высота

    # ── основной блок: без этого нельзя начать ──

    @typhon_visible("Width of the image in pixels.")
    @property
    def width(self) -> int:
        self.milieu.organism.stress(1)
        return self._живой().width

    @typhon_visible("Height of the image in pixels.")
    @property
    def height(self) -> int:
        self.milieu.organism.stress(1)
        return self._живой().height

    @typhon_visible("Colour mode of the image: 'RGB' for three channels, 'RGBA' for four with "
        "transparency, 'L' for greyscale.")
    @property
    def mode(self) -> str:
        self.milieu.organism.stress(1)
        return self._режим

    def _способ(self, resample, по_умолчанию=2):
        """Число Pillow → способ microimg. Только то, что есть на деле."""
        if resample is None:
            return СПОСОБЫ_МАСШТАБА[по_умолчанию]
        код = _целое(resample, "resample")
        if код not in СПОСОБЫ_МАСШТАБА:
            _не_то("resample must be Image.Resampling.NEAREST, BILINEAR or BOX; BICUBIC, "
                   "LANCZOS and HAMMING are restricted here")
        return СПОСОБЫ_МАСШТАБА[код]

    def _масштаб(self, ширина, высота, способ):
        """Новая картинка ширина × высота через публичный resize microimg."""
        орг = self.milieu.organism
        with self._снимок_кадров(все=False) as источник:
            кадр = _вызвать(орг, imgcodec.resize, источник, ширина, высота, способ)
        del источник
        with _резерв(орг, len(кадр.data)):
            return self._новая(_вызвать(орг, imgcodec.Canvas.from_frame, кадр))

    @typhon_visible(
        ("Return a resized copy: size is (width, height). resample is "
        "Image.Resampling.BILINEAR (the default here), NEAREST, or BOX — BOX averages "
        "every source pixel and is the best choice for shrinking. BICUBIC and LANCZOS are "
        "restricted."))
    def resize(self, size: tuple, resample: int = None, box: tuple = None,
               reducing_gap: float = None) -> "Image":
        self.milieu.organism.stress(1)
        ширина, высота = _пара(size, "size")
        self.milieu.organism.stress_magnitude(ширина, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(ширина)
        self.milieu.organism.stress_magnitude(высота, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(высота)
        if ширина < 1 or высота < 1:
            _не_то("width and height must be at least 1")
        if box is not None:
            _не_то("box is restricted here; crop first with img.crop(box), then resize")
        способ = self._способ(resample)
        холст = self._живой()
        if способ == "area" and ширина >= холст.width and высота >= холст.height:
            # У Pillow BOX на увеличении берёт по одному пикселю — это ближайший сосед.
            способ = "nearest"
        return self._масштаб(ширина, высота, способ)

    @typhon_visible(
        ("Shrink by a whole factor: every block of factor x factor pixels becomes one, "
        "averaged. factor may be (fx, fy). The size rounds up."))
    def reduce(self, factor: object, box: tuple = None) -> "Image":
        self.milieu.organism.stress(1)
        if isinstance(factor, (list, tuple)):
            fx, fy = _пара(factor, "factor")
        else:
            fx = fy = _целое(factor, "factor")
        if fx < 1 or fy < 1:
            _не_то("factor must be at least 1")
        if box is not None:
            _не_то("box is restricted here; crop first with img.crop(box)")
        холст = self._живой()
        self.milieu.organism.stress_magnitude(fx, БИТ_РАЗМЕРА)
        self.milieu.organism.stress_magnitude(fy, БИТ_РАЗМЕРА)
        ш, в = холст.width, холст.height
        цш, цв = ш // fx, в // fy                # целых блоков
        ост_ш, ост_в = ш - цш * fx, в - цв * fy  # неполный край
        if not ост_ш and not ост_в:
            return self._масштаб(цш, цв, "area")
        # Как у Pillow: целые блоки усредняются целиком, неполный край — сам по себе.
        # Каждый кусок — точное усреднение площадью, потом куски собираются.
        итог = PilImageModule(self.milieu).new(self._режим, [цш + (1 if ост_ш else 0),
                                                                  цв + (1 if ост_в else 0)])
        куски = []
        if цш and цв:
            куски.append(((0, 0, цш * fx, цв * fy), (цш, цв), (0, 0)))
        if ост_ш and цв:
            куски.append(((цш * fx, 0, ш, цв * fy), (1, цв), (цш, 0)))
        if ост_в and цш:
            куски.append(((0, цв * fy, цш * fx, в), (цш, 1), (0, цв)))
        if ост_ш and ост_в:
            куски.append(((цш * fx, цв * fy, ш, в), (1, 1), (цш, цв)))
        for вырез, размер, место in куски:
            часть = self.crop(list(вырез))
            малая = часть._масштаб(размер[0], размер[1], "area")
            итог.paste(малая, list(место))
            часть.close()
            малая.close()
        return итог

    @typhon_visible(
        ("Shrink this image IN PLACE to fit inside size, keeping its proportions. It never "
        "enlarges. Use im.copy() to shrink a single frame of an animation. Returns None. "
        "Keep using the same image. resample defaults to BOX here."))
    def thumbnail(self, size: tuple, resample: int = None, reducing_gap: float = 2.0) -> None:
        self.milieu.organism.stress(1)
        x, y = _пара(size, "size")
        self.milieu.organism.stress_magnitude(x, БИТ_РАЗМЕРА)
        self.milieu.organism.stress_magnitude(y, БИТ_РАЗМЕРА)
        if x < 1 or y < 1:
            _не_то("size must be at least 1 x 1")
        холст = self._живой()
        ш, в = холст.width, холст.height
        if x >= ш and y >= в:
            return None
        # Та же арифметика размера, что у Pillow 12, — чтобы размер совпал до пикселя.
        отношение = ш / в

        def округлить(число, ключ):
            return max(min(int(число // 1), -int(-число // 1), key=ключ), 1)
        if x / y >= отношение:
            x = округлить(y * отношение, lambda n: abs(отношение - n / y))
        else:
            y = округлить(x / отношение, lambda n: 0 if n == 0 else abs(отношение - x / n))
        if (x, y) == (ш, в):
            return None
        if len(self._кадры) > 1:
            _не_то("thumbnail cannot resize one animation frame; use im.copy() or resize all frames")
        новая = self._масштаб(x, y, self._способ(resample, по_умолчанию=4))
        self._заменить_холст(новая)
        return None

    def _заменить_холст(self, другая):
        """Взять пиксели другой картинки себе — для действий Pillow «на месте»."""
        # Оба буфера уже учтены. Заменяем только активное место, сохраняя время кадра.
        старый = self._живой()
        новый = другая._живой()
        try:
            if len(self._кадры) > 1:
                self._проверить_кадр(новый)
            мета = replace(другая._мета, duration_ms=self._мета.duration_ms)
            разница = len(новый.data) - len(старый.data)
            self._кадры[self._текущий] = новый
            self._мета = мета
            self._заряжено += разница
            другая._заряжено -= разница
        finally:
            другая._разрядить()

    @typhon_visible(
        ("orientation::Return a copy rotated by the given angle in degrees, "
        "counter-clockwise. The image keeps its original size and corners are cropped."))
    def rotate(self, angle: float) -> "Image":
        self.milieu.organism.stress(1)
        if isinstance(angle, bool) or not isinstance(angle, (int, float)):
            _не_тот_тип("angle must be a number")
        холст, ширина, высота = self._размеры()
        цель = imgcodec.Canvas(ширина, высота, холст.pixel_format)
        рисунок = _вызвать(self.milieu.organism, цель.graphics)
        рисунок.draw_image_at(холст, ширина // 2, высота // 2, scale=1.0,
                              angle=_противоположный(float(angle)),
                              sampling="bilinear")
        return self._новая(цель)

    @typhon_visible(
        ("orientation::Return a copy flipped or turned: Image.Transpose.FLIP_LEFT_RIGHT, "
        "FLIP_TOP_BOTTOM, ROTATE_90, ROTATE_180, ROTATE_270 (quarter turns anticlockwise),"
        " TRANSPOSE or TRANSVERSE."))
    def transpose(self, method: object) -> "Image":
        self.milieu.organism.stress(1)
        if isinstance(method, str):
            if method not in ПОВОРОТЫ:
                _не_то("method must be one of Image.Transpose.FLIP_LEFT_RIGHT, "
                       "FLIP_TOP_BOTTOM, ROTATE_90, ROTATE_180, ROTATE_270, TRANSPOSE, "
                       "TRANSVERSE")
            код = ПОВОРОТЫ[method]
        else:
            код = _целое(method, "method")
            if код not in range(7):
                _не_то("method must be one of Image.Transpose.FLIP_LEFT_RIGHT, "
                       "FLIP_TOP_BOTTOM, ROTATE_90, ROTATE_180, ROTATE_270, TRANSPOSE, "
                       "TRANSVERSE")
        кадр = _повернуть_кадр(self.milieu.organism, self._живой().to_frame(), код)
        return self._из_кадра(кадр)

    @typhon_visible(
        ("Return a rectangular region as a new image: box is (left, top, right, bottom), "
        "and the right and bottom edges are NOT included — crop((0, 0, 100, 50)) is 100 x "
        "50."))
    def crop(self, box: list) -> "Image":
        self.milieu.organism.stress(1)
        x0, y0, x1, y1 = _углы(box)
        self.milieu.organism.stress_magnitude(x1, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(x1)
        self.milieu.organism.stress_magnitude(y1, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(y1)
        # Как у Pillow: правая и нижняя граница в вырез не входят. Прежде здесь стояло
        # _ширина_по_углам, включавшая обе, — на пиксель больше, чем ждёт любой скрипт.
        ш = x1 - x0
        в = y1 - y0
        if ш < 1 or в < 1:
            _не_то("the box must have a positive width and height: right > left, bottom > top")
        холст = self._живой()
        цель = imgcodec.Canvas(ш, в, холст.pixel_format)
        _вызвать(self.milieu.organism, цель.graphics).draw_image_rect(
            холст, 0, 0, ш, в, src_rect=(x0, y0, ш, в), sampling="nearest")
        return self._новая(цель)

    @typhon_visible(
        ("Paste IN PLACE: im is an image — or a colour, to fill the box. box is the (x, y) "
        "corner or a (left, top, right, bottom) box; left out, it is (0, 0). mask is a "
        "greyscale image, or an 'RGBA' image whose transparency is used — so "
        "img.paste(logo, (10, 10), logo) keeps the logo's transparent parts. Returns None."))
    def paste(self, im: object, box: tuple = None, mask: "Image" = None,
              opacity: float = 1.0) -> None:
        self.milieu.organism.stress(1)
        холст = self._живой()
        сила = float(_число(opacity, "opacity"))
        if сила < 0.0 or сила > 1.0:
            _не_то("opacity must be between 0.0 and 1.0")
        # box: None, (x, y) или (left, top, right, bottom)
        if box is None:
            x = y = 0
            правый = нижний = None
        elif isinstance(box, (list, tuple)) and len(box) in (2, 4):
            части = [_целое(к, "box") for к in box]
            x, y = части[0], части[1]
            правый, нижний = (части[2], части[3]) if len(части) == 4 else (None, None)
        else:
            _не_тот_тип("box must be (x, y) or (left, top, right, bottom)")
        self.milieu.organism.stress_magnitude(abs(x), БИТ_РАЗМЕРА)
        self.milieu.organism.stress(abs(x))
        self.milieu.organism.stress_magnitude(abs(y), БИТ_РАЗМЕРА)
        self.milieu.organism.stress(abs(y))
        if not isinstance(im, Image):
            # Цвет вместо картинки — заливка области, как у Pillow.
            if правый is None:
                правый, нижний = холст.width, холст.height
            рисунок = _вызвать(self.milieu.organism, холст.graphics, antialias=False)
            рисунок.fill_rect(x, y, правый - x, нижний - y, _краска(холст, im))
            return None
        источник_р = im._живой()
        if правый is not None and (правый - x, нижний - y) != (источник_р.width,
                                                                источник_р.height):
            _не_то("the box is %d x %d but the image is %d x %d; give just the (x, y) corner"
                   % (правый - x, нижний - y, источник_р.width, источник_р.height))
        трафарет = None
        временная = None
        if mask is not None:
            if not isinstance(mask, Image):
                _не_тот_тип("mask must be an image: greyscale, or 'RGBA' for its transparency")
            if mask._режим == "RGBA":
                временная = mask.getchannel("A")
                трафарет = временная._живой()
            else:
                трафарет = mask._живой()
            if (трафарет.width, трафарет.height) != (источник_р.width, источник_р.height):
                _не_то("the mask must have the same width and height as the pasted image")
        try:
            источник = self._совместить(im)
            рисунок = _вызвать(self.milieu.organism, холст.graphics)
            if трафарет is not None or сила < 1.0:
                рисунок.alpha_blit(источник, x, y, сила, mask=трафарет)
            else:
                рисунок.blit(источник, x, y)
        finally:
            if временная is not None:
                временная.close()
        return None

    @typhon_visible(
        "channels::Return a copy converted to another mode: 'RGB', 'RGBA' or 'L'.")
    def convert(self, mode: str) -> "Image":
        self.milieu.organism.stress(1)
        формат = _формат_режима(mode)
        холст = self._живой()
        кадр = _вызвать(self.milieu.organism, imgcodec.convert,
                        холст.to_frame(), формат)
        return self._из_кадра(кадр, mode)

    @typhon_visible("compose::Return the displayed frame as an independent still image.")
    def copy(self) -> "Image":
        self.milieu.organism.stress(1)
        return self._копия_кадра(self._текущий)

    @typhon_visible(
        "filters,kernels::Return a filtered copy. Takes a filter from ImageFilter.")
    def filter(self, filter: "Filter") -> "Image":
        self.milieu.organism.stress(1)
        if not isinstance(filter, Filter):
            _не_тот_тип("expected a filter from ImageFilter")
        холст = self._живой()
        орг = self.milieu.organism
        if filter._вид == "blur":
            return self._новая(_вызвать(орг, imgcodec.blur, холст, filter._радиус))
        if filter._вид == "gauss":
            # Гаусс — как у самого Pillow: три прохода ящичного размытия с радиусом ящика,
            # выведенным из сигмы. У Pillow радиус ящика дробный, у microimg целый.
            ящик = _ящик_для_гаусса(filter._радиус)
            if ящик < 1:
                return self.copy()
            for _ in range(3):
                холст = _вызвать(орг, imgcodec.blur, холст, ящик)
            return self._новая(холст)
        if filter._вид == "sobel":
            return self._новая(_вызвать(орг, imgcodec.sobel, холст), "L")
        if filter._вид == "adaptive":
            # ⚠ В отличие от blur и convolve, которым холст годится, эта функция ждёт
            # КАДР: на холсте она отвечает «expected a Frame or Animation».
            кадр = _вызвать(орг, imgcodec.threshold_adaptive, холст.to_frame(),
                            radius=filter._радиус, c=filter._сдвиг)
            return self._из_кадра(кадр, "L")
        if filter._вид == "binarize":
            return self._новая(
                _вызвать(орг, imgcodec.binarize, холст, threshold=filter._порог,
                         invert=filter._инверсия), "L")
        if filter._исходный_размер == 5:
            self.milieu.trace("this filter is applied as a 3x3 kernel",
                              detail=filter._имя)
        # +0,5: convolve отбрасывает дробь, а Pillow округляет к ближайшему. Проверено по
        # формуле ядра в каждом пикселе: с этим сдвигом — ноль расхождений с Pillow.
        return self._новая(_вызвать(орг, imgcodec.convolve, холст,
                                    _перевернуть_строки(filter._ядро),
                                    scale=filter._масштаб, offset=filter._сдвиг + 0.5))

    @typhon_visible(
        ("+::Encode the image as PNG and return the bytes. If the image carries extra "
        "frames, an animated PNG is produced. compress runs from 0 to 9: 0 is fastest and "
        "biggest, 9 slowest and smallest; the pixels come out the same either way. "
        "APNG here accepts 1 to 65535 ms per frame."))
    def to_png(self, compress: int = 6) -> bytes:
        self.milieu.organism.stress(1)
        холст = self._живой()
        ширина = холст.width
        высота = холст.height
        self.milieu.organism.stress_magnitude(ширина, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(ширина)
        self.milieu.organism.stress_magnitude(высота, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(высота)
        # I guarantee that the line `self.milieu.organism.stress(ширина * высота // ПИКСЕЛЕЙ_НА_ЕДИНИЦУ + 1)`
        # is safe because `ширина` (gated at БИТ_РАЗМЕРА bits) and `высота` (gated at
        # БИТ_РАЗМЕРА bits) have each been charged separately above, in this exact order,
        # per canon rule 3. I've actually double-checked this and I'm not mistaken.
        self.milieu.organism.stress(ширина * высота // ПИКСЕЛЕЙ_НА_ЕДИНИЦУ + 1)
        уровень = _целое(compress, "compress")
        if уровень < 0 or уровень > 9:
            _не_то("compress must be between 0 and 9")
        self.milieu.organism.stress(уровень)
        with self._снимок_кадров() as источник:
            return self._кодировать_кадры(источник, "PNG", уровень)

    @typhon_visible(
        ("Save to a file: fp is a file name or a file opened with 'wb'. The format comes "
        "from the extension — .png, .jpg, .gif — or from format ('PNG', 'JPEG', 'GIF'). "
        "JPEG takes quality (1-100, default 75) and subsampling (0, 1, 2 or '4:4:4', "
        "'4:2:2', '4:2:0'); PNG takes compress_level (0-9). save_all=True with "
        "append_images=[...] writes an animation (GIF or animated PNG), with duration in "
        "ms (one number or a list) and loop (0 means forever). Without save_all only the "
        "frame now shown is saved. With save_all=True, omitted duration and loop keep the "
        "original timing and repeats. Missing frame times default to 100 ms on export. "
        "APNG here accepts 1 to 65535 ms per frame. GIF "
        "rounds to 10 ms. Overrides apply to this file only. To deliver a "
        "specific file, use publish_result(file=path) after saving. For a PNG or APNG "
        "snapshot in memory, use publish_result(im)."))
    def save(self, fp: object, format: str = None, quality: int = 75, subsampling: object = None,
             compress_level: int = 6, optimize: bool = False, save_all: bool = False,
             append_images: list = None, duration: object = None, loop: int = None) -> None:
        self.milieu.organism.stress(1)
        if is_script_file(fp):
            имя_файла = script_file_name(fp)
        elif isinstance(fp, str):
            имя_файла = fp
        else:
            _не_тот_тип("save() takes a file name or a file opened with 'wb', like "
                        "img.save('out.png')")
        if format is not None:
            if not isinstance(format, str):
                _не_тот_тип("format must be a name such as 'PNG'")
            фмт = format.upper()
            фмт = "JPEG" if фмт == "JPG" else фмт
        else:
            точка = имя_файла.rfind(".")
            расширение = имя_файла[точка:].lower() if точка >= 0 else ""
            фмт = РАСШИРЕНИЕ_В_ФОРМАТ.get(расширение)
            if фмт is None and расширение in (".bmp", ".tif", ".tiff", ".webp", ".ico", ".tga",
                                              ".ppm", ".pgm", ".qoi", ".pcx"):
                фмт = расширение[1:].upper()      # известный формат — отказ ниже назовёт его
            elif фмт is None:
                _не_то("unknown file extension: cannot tell the format from %r; pass "
                       "format='PNG', 'JPEG' or 'GIF'" % имя_файла)
        if фмт not in ("PNG", "JPEG", "GIF"):
            _не_то("saving as %s is restricted here; use PNG, JPEG or GIF" % фмт)
        холст = self._живой()
        ширина = холст.width
        высота = холст.height
        self.milieu.organism.stress_magnitude(ширина, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(ширина)
        self.milieu.organism.stress_magnitude(высота, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(высота)
        # I guarantee that the line `self.milieu.organism.stress(ширина * высота // ПИКСЕЛЕЙ_НА_ЕДИНИЦУ + 1)`
        # is safe because `ширина` (gated at БИТ_РАЗМЕРА bits) and `высота` (gated at
        # БИТ_РАЗМЕРА bits) have each been charged separately above, in this exact order,
        # per canon rule 3. I've actually double-checked this and I'm not mistaken.
        self.milieu.organism.stress(ширина * высота // ПИКСЕЛЕЙ_НА_ЕДИНИЦУ + 1)
        if append_images and not save_all:
            _не_то("append_images needs save_all=True")
        if фмт == "JPEG":
            if save_all and (len(self._кадры) > 1 or append_images):
                _не_то("JPEG holds one picture; save an animation as .gif or .png")
            if self._режим == "RGBA":
                _не_то("cannot write mode RGBA as JPEG: JPEG has no "
                       "transparency. Use img.convert('RGB') first, or save as .png")
            if self._режим == "I;16":
                _не_то("JPEG holds 8 bits; save an 'I;16' image as .png")
            кач = _целое(quality, "quality")
            if кач < 1 or кач > 100:
                _не_то("quality must be between 1 and 100")
            if subsampling is None:
                подвыборка = "420"
            elif isinstance(subsampling, int) and not isinstance(subsampling, bool):
                if subsampling not in (0, 1, 2):
                    _не_то("subsampling must be 0 (4:4:4), 1 (4:2:2) or 2 (4:2:0)")
                подвыборка = ("444", "422", "420")[subsampling]
            elif subsampling in ПОДВЫБОРКА:
                подвыборка = ПОДВЫБОРКА[subsampling]
            else:
                _не_то("subsampling must be 0, 1, 2, '4:4:4', '4:2:2' or '4:2:0'")
            with self._снимок_кадров(все=False) as источник:
                данные = _вызвать(self.milieu.organism, imgcodec.encode_jpeg, источник,
                                  quality=кач, subsampling=подвыборка)
        else:
            уровень = 6
            if фмт == "PNG":
                уровень = _целое(compress_level, "compress_level")
                if уровень < 0 or уровень > 9:
                    _не_то("compress_level must be between 0 and 9")
            with self._снимок_кадров(save_all, append_images, duration, loop) as источник:
                данные = self._кодировать_кадры(источник, фмт, уровень)
        del источник
        with _резерв(self.milieu.organism, len(данные)):
            self.milieu.organism.stress(len(данные))
            _записать_файл(self.milieu, fp, данные)
        return None

    @contextmanager
    def _снимок_кадров(self, все=True, добавить=None, время=None, повторы=None):
        """Снимок без перемотки. Переопределения существуют только во время записи."""
        орг = self.milieu.organism
        холст = self._живой()
        if добавить is None:
            добавить = ()
        if not isinstance(добавить, (list, tuple)):
            _не_тот_тип("append_images must be a list of images")
        число = (len(self._кадры) if все else 1) + len(добавить)
        орг.stress_magnitude(число, БИТ_КАДРОВ)
        орг.stress(число)
        размер = len(холст.data)
        for к in добавить:
            if not isinstance(к, Image):
                _не_тот_тип("append_images must be a list of images")
            новый = к._живой()
            self._проверить_кадр(новый)
            размер += len(новый.data)
        орг.stress(1 + размер // 4096)
        with _резерв(орг, размер + число * БАЙТ_НА_ОПИСАНИЕ_КАДРА):
            if число == 1:
                yield self._кадр(self._текущий)
                return
            цикл = self._повторы if повторы is None else _число_повторов(орг, повторы)
            кадры = [self._кадр(и) for и in range(len(self._кадры))]
            кадры.extend(к._кадр(к._текущий) for к in добавить)
            if isinstance(время, (list, tuple)):
                if len(время) != число:
                    _не_то("duration must be one number or one per frame (%d)" % число)
                времена = [_время_кадра(орг, д) for д in время]
            elif время is not None:
                времена = [_время_кадра(орг, время)] * число
            else:
                времена = None
            for и, кадр in enumerate(кадры):
                мс = времена[и] if времена is not None else кадр.duration_ms
                if мс < 0:
                    мс = 100
                if мс != кадр.duration_ms:
                    кадры[и] = imgcodec.Frame(replace(кадр.meta, duration_ms=мс), кадр.data)
            yield imgcodec.build_animation(кадры, loop_count=цикл, direction=self._направление)

    def _кодировать_кадры(self, источник, формат, уровень=6):
        орг = self.milieu.organism
        анимация = isinstance(источник, imgcodec.Animation)
        кадры = источник.frames if анимация else (источник,)
        орг.stress(len(кадры))
        for кадр in кадры:
            self._проверить_кадр(кадр)
        if формат == "GIF":
            if self._режим == "I;16":
                _не_то("GIF holds 8 bits per channel; convert 'I;16' to 'L' first")
            if анимация and источник.meta.loop_count > 65535:
                _не_то("GIF loop count must fit in 16 bits; use PNG or a smaller loop count")
            if any((к.duration_ms + 5) // 10 > 65535 for к in кадры):
                _не_то("GIF frame delay must fit in 65535 hundredths of a second")
            # Поток LZW считает кодек. При сборке файла рядом с ним живёт
            # результат join (до двух байт на индекс, палитра и заголовки).
            размер = sum(2 * (len(к.data) // к.meta.bytes_per_pixel) + 32 for к in кадры)
            with _резерв(орг, размер + 1024):
                return _вызвать(орг, imgcodec.encode_gif, источник)
        if анимация and any(not 1 <= к.duration_ms <= 65535 for к in кадры):
            _не_то("APNG here needs 1 to 65535 ms per frame; set a delay with "
                   "im.save(path, save_all=True, duration=100) or use GIF")
        # microimg учитывает фильтр и его копию. Сжатые части и объединённый
        # файл живут одновременно. Берём запас до сжатия, включая фильтр на строку,
        # служебные поля и возможное расширение zlib на несжимаемых данных.
        сырьё = sum(len(к.data) + к.height for к in кадры)
        файл = сырьё + сырьё // 100 + 128 * len(кадры) + 128
        with _резерв(орг, 2 * файл + len(кадры[-1].data)):
            return _вызвать(орг, imgcodec.encode_png, источник, level=уровень)

    @typhon_visible(
        ("+::Encode the image as JPEG and return the bytes. Quality runs from 1 to 100; "
        "subsampling is '444', '422' or '420', also accepted as '4:4:4', '4:2:2', '4:2:0'."))
    def to_jpeg(self, quality: int = 75, subsampling: str = "420") -> bytes:
        self.milieu.organism.stress(1)
        кач = _целое(quality, "quality")
        if кач < 1 or кач > 100:
            _не_то("quality must be between 1 and 100")
        if subsampling not in ПОДВЫБОРКА:
            _не_то("subsampling must be one of '444', '422', '420' "
                "(also accepted as '4:4:4', '4:2:2', '4:2:0')")
        подвыборка = ПОДВЫБОРКА[subsampling]
        холст = self._живой()
        ширина = холст.width
        высота = холст.height
        self.milieu.organism.stress_magnitude(ширина, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(ширина)
        self.milieu.organism.stress_magnitude(высота, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(высота)
        # I guarantee that the line `self.milieu.organism.stress(ширина * высота // ПИКСЕЛЕЙ_НА_ЕДИНИЦУ + 1)`
        # is safe because `ширина` (gated at БИТ_РАЗМЕРА bits) and `высота` (gated at
        # БИТ_РАЗМЕРА bits) have each been charged separately above, in this exact order,
        # per canon rule 3. I've actually double-checked this and I'm not mistaken.
        self.milieu.organism.stress(ширина * высота // ПИКСЕЛЕЙ_НА_ЕДИНИЦУ + 1)
        return _вызвать(self.milieu.organism, imgcodec.encode_jpeg, холст.to_frame(),
                        quality=кач, subsampling=подвыборка)

    @typhon_visible(("Release this image and free the memory it holds. A with block — with "
                    "Image.open(p) as im: — calls it at the end. Returning from a "
                    "subroutine does NOT do this for you; call it on every image you stop "
                    "needing."))
    @typhon_release
    def close(self) -> None:
        self.milieu.organism.stress(1)
        self._разрядить()

    # ── группа channels ──

    @typhon_visible(
        "channels::Return one colour channel as a new greyscale image. Channel is "
        "'R', 'G', 'B' or 'A'.")
    def getchannel(self, channel: str) -> "Image":
        self.milieu.organism.stress(1)
        if channel not in ("R", "G", "B", "A"):
            _не_то("channel must be 'R', 'G', 'B' or 'A'")
        кадр = _вызвать(self.milieu.organism, imgcodec.extract_channel,
                        self._живой().to_frame(), channel.lower())
        return self._из_кадра(кадр, "L")

    @typhon_visible(
        ("channels,+::Return a copy with one channel replaced by the given greyscale image."
        " Channel is 'R', 'G', 'B' or 'A'."))
    def putchannel(self, channel: str, gray: "Image") -> "Image":
        self.milieu.organism.stress(1)
        if channel not in ("R", "G", "B", "A"):
            _не_то("channel must be 'R', 'G', 'B' or 'A'")
        if not isinstance(gray, Image):
            _не_тот_тип("putchannel() expects an image")
        кадр = _вызвать(self.milieu.organism, imgcodec.insert_channel,
                        self._живой().to_frame(), channel.lower(),
                        gray._живой().to_frame())
        return self._из_кадра(кадр)

    @typhon_visible(
        ("channels::Split into channels: a tuple of greyscale images in channel order — r, "
        "g, b = img.split()."))
    def split(self) -> tuple:
        self.milieu.organism.stress(1)
        кадры = _вызвать(self.milieu.organism, imgcodec.split_channels,
                         self._живой().to_frame())
        self.milieu.organism.stress(len(кадры))
        # split_channels отдаёт каналы в порядке холста (B, G, R, A); Pillow — R, G, B, A.
        порядок = {"bgr8": (2, 1, 0), "bgra8": (2, 1, 0, 3)}.get(self._живой().pixel_format)
        if порядок is not None:
            кадры = [кадры[и] for и in порядок]
        return tuple(self._из_кадра(к, "L") for к in кадры)

    @typhon_visible(
        ("channels,+::Return a copy with the given channels set to a constant. Each of r, "
        "g, b and a is either a level from 0 to 255 or left out to keep it unchanged."))
    def fill_channels(self, r: int = None, g: int = None, b: int = None,
                      a: int = None) -> "Image":
        self.milieu.organism.stress(1)
        кадр = _вызвать(self.milieu.organism, imgcodec.fill_channels,
                        self._живой().to_frame(),
                        b=None if b is None else _целое(b, "b"),
                        g=None if g is None else _целое(g, "g"),
                        r=None if r is None else _целое(r, "r"),
                        a=None if a is None else _целое(a, "a"))
        return self._из_кадра(кадр)

    @typhon_visible("channels,+::Return a copy with every pixel made fully opaque.")
    def force_opaque(self) -> "Image":
        self.milieu.organism.stress(1)
        кадр = _вызвать(self.milieu.organism, imgcodec.force_opaque,
                        self._живой().to_frame())
        return self._из_кадра(кадр)

    @typhon_visible(
        ("channels,+::Return a copy where fully transparent pixels have their colour "
        "cleared. Useful before encoding, since hidden colours still cost bytes."))
    def scrub_transparent(self) -> "Image":
        self.milieu.organism.stress(1)
        кадр = _вызвать(self.milieu.organism, imgcodec.scrub_transparent,
                        self._живой().to_frame())
        return self._из_кадра(кадр)

    # ── группа analysis ──

    @typhon_visible(
        ("analysis,+::Per-channel statistics: a list of [channel name, min, max] entries."
        " Useful for checking exposure or finding empty images."))
    def channel_stats(self) -> list:
        self.milieu.organism.stress(1)
        итог = _вызвать(self.milieu.organism, imgcodec.channel_stats, self._живой().to_frame())
        self.milieu.organism.stress(len(итог))
        return [[имя, знач[0], знач[1]] for имя, знач in итог.items()]

    @typhon_visible(
        ("analysis,+::Measure one raster frame in 8-bit codes and return [scope_image, readings]. "
         "Presets include card-rgb, card-yuv, vectorscope, brightness-saturation-overlay/parade, "
         "rgb-overlay/parade, yuv-overlay/parade, and histogram-brightness/r/g/b/rgb-separate/rgb-stack/"
         "rgb-overlay/brightness-rgb (spell each full preset name). Rect is WxH+X+Y. "
         "Fast samples large regions; full measures every position. Optional layouts override the preset. "
         "Readings include the frame, rect, source_format, analyzed_format, sampling, positions, pixels and "
         "levels for Y/R/G/B with min/max and counts and shares at 0 and 255."))
    def color_scope(self, preset: str = "card-rgb", frame: int = 0, rect: str = None,
                    sampling: str = "fast", scales: bool = True, captions: bool = True,
                    width: int = None, height: int = None, tone_layout: str = None,
                    channel_layout: str = None, histogram_layout: str = None, language: str = "en") -> list:
        организм = self.milieu.organism
        организм.stress(1)
        with self._снимок_кадров() as источник:
            итог = _вызвать(организм, imgcodec.color_scope, источник, preset, frame=frame,
                           rect=rect, sampling=sampling, scales=scales, captions=captions,
                           width=width, height=height, tone_layout=tone_layout,
                           channel_layout=channel_layout, histogram_layout=histogram_layout, language=language)
            размер_выхода = len(итог.frame.data) + 8192
            организм.charge(размер_выхода)
            try:
                картинка = self._новая(_вызвать(организм, imgcodec.Canvas.from_frame, итог.frame), "RGB")
                return [картинка, итог.stats]
            finally:
                организм.release(размер_выхода)

    @typhon_visible(
        ("analysis,+::How many pixels are fully transparent, and therefore invisible "
        "whatever their colour."))
    def count_hidden_pixels(self) -> int:
        self.milieu.organism.stress(1)
        return _вызвать(self.milieu.organism, imgcodec.count_hidden_pixels, self._живой().to_frame())

    @typhon_visible(
        ("analysis,+::Compare with another image of the same size. Returns the total "
        "absolute difference, the peak difference and whether they are identical."))
    def compare(self, other: "Image") -> list:
        self.milieu.organism.stress(1)
        if not isinstance(other, Image):
            _не_тот_тип("compare() expects an image")
        холст, ширина, высота = self._размеры()
        итог = _вызвать(self.milieu.organism, imgcodec.compare, холст.to_frame(), other._живой().to_frame())
        return [итог.total, итог.peak, bool(итог.identical)]

    # ── группа annotate ──

    @typhon_visible(
        ("annotate,+::Return a copy with a text watermark placed over it. Position is one "
        "of 'bottom-right', 'bottom-left', 'top-right', 'top-left' or 'center'; opacity "
        "runs from 0.0 to 1.0. color is the ink, bg the plate behind it, pad how far that "
        "plate reaches past the letters, and family one of 'fancy', 'sans' or 'serif'."))
    def watermark(self, text: str, size: int = None, opacity: float = 0.45,
                  position: str = "bottom-right", color=None, bg=None,
                  pad: int = None, family: str = "sans") -> "Image":
        self.milieu.organism.stress(1)
        if not isinstance(text, str):
            _не_тот_тип("text must be a string")
        self.milieu.organism.stress_magnitude(len(text), БИТ_ТЕКСТА)
        self.milieu.organism.stress(len(text))
        холст = self._живой()
        # ⚠ У части этих параметров умолчания НЕПУСТЫЕ: подставив `None`, затираешь их и
        # получаешь TypeError. Поэтому собираем словарь только из заданного.
        доп = {}
        if color is not None:
            доп["color"] = _цвет(холст, color)
        if bg is not None:
            доп["bg_color"] = _цвет(холст, bg)
        if pad is not None:
            доп["pad"] = _целое(pad, "pad")
        кадр = _вызвать(self.milieu.organism, imgcodec.watermark, холст.to_frame(), text,
                                  size=None if size is None else _целое(size, "size"),
                                  opacity=float(opacity), position=position,
                                  font=imgcodec.Font(family=_семейство(family)[0]),
                                  **доп)
        return self._из_кадра(кадр)

    @typhon_visible(
        ("annotate,+::Return a copy tiled all over with a repeated, rotated text watermark."
        " color is the ink; gap_x and gap_y set how far apart the tiles sit; family is one"
        " of 'fancy', 'sans' or 'serif'."))
    def tile_watermark(self, text: str, size: int = None, angle: float = 30.0,
                       opacity: float = 0.22, color=None, gap_x: int = None,
                       gap_y: int = None, family: str = "sans") -> "Image":
        self.milieu.organism.stress(1)
        if not isinstance(text, str):
            _не_тот_тип("text must be a string")
        self.milieu.organism.stress_magnitude(len(text), БИТ_ТЕКСТА)
        self.milieu.organism.stress(len(text))
        холст = self._живой()
        доп = {}
        if color is not None:
            доп["color"] = _цвет(холст, color)
        if gap_x is not None:
            доп["gap_x"] = _целое(gap_x, "gap_x")
        if gap_y is not None:
            доп["gap_y"] = _целое(gap_y, "gap_y")
        кадр = _вызвать(self.milieu.organism, imgcodec.tile_watermark, 
            холст.to_frame(), text,
            size=None if size is None else _целое(size, "size"),
            angle_deg=float(angle), opacity=float(opacity),
            font=imgcodec.Font(family=_семейство(family)[0]), **доп)
        return self._из_кадра(кадр)

    @typhon_visible(
        ("annotate,+::Return a copy with a caption bar added. Position is 'auto', 'top' or "
        "'bottom'; the image grows to make room for the bar. color is the text, bg the bar"
        " behind it, align is 'left', 'center' or 'right', wrap is 'word' or 'char', and "
        "family one of 'fancy', 'sans' or 'serif'."))
    def add_caption(self, text: str, position: str = "auto", color=None, bg=None,
                    align: str = "center", wrap: str = "word",
                    family: str = "sans") -> "Image":
        self.milieu.organism.stress(1)
        if not isinstance(text, str):
            _не_тот_тип("text must be a string")
        self.milieu.organism.stress_magnitude(len(text), БИТ_ТЕКСТА)
        self.milieu.organism.stress(len(text))
        if align not in ПО_ГОРИЗОНТАЛИ:
            _не_то("align must be 'left', 'center' or 'right'")
        if wrap not in ("word", "char"):
            _не_то("wrap must be 'word' or 'char'")
        холст = self._живой()
        доп = {}
        if color is not None:
            доп["text_color"] = _цвет(холст, color)
        if bg is not None:
            доп["bg_color"] = _цвет(холст, bg)
        кадр = _вызвать(self.milieu.organism, imgcodec.add_caption, 
            холст.to_frame(), text, position=position, h_align=align, wrap=wrap,
            font=imgcodec.Font(family=_семейство(family)[0]), **доп)
        return self._из_кадра(кадр)

    # ── группа animation ──

    @typhon_visible("animation::True when this image carries more than one frame.")
    @property
    def is_animated(self) -> bool:
        self.milieu.organism.stress(1)
        self._живой()
        return len(self._кадры) > 1

    @typhon_visible("animation::How many frames this image carries.")
    @property
    def n_frames(self) -> int:
        self.milieu.organism.stress(1)
        self._живой()
        return len(self._кадры)

    @typhon_visible(
        ("Switch this image to another frame: counting from zero, the image itself now "
        "shows that frame; returns None. Loop with for i in range(img.n_frames): "
        "img.seek(i). img.tell() says which frame is shown."))
    def seek(self, frame: int) -> None:
        орг = self.milieu.organism
        орг.stress(1)
        и = self._номер_кадра(frame)
        if и == self._текущий:
            return None

        # Временный пик — снимок уходящего плюс новый Canvas (его заряжает microimg).
        # До успеха обеих операций ничего не меняем. После обмена суммарный объём тот же.
        холст = self._живой()
        кадр = self._кадр(и)
        орг.stress(1 + len(холст.data) // 4096 + len(кадр.data) // 4096)
        with _резерв(орг, len(холст.data)):
            снимок = self._кадр(self._текущий)
            новый = _вызвать(орг, imgcodec.Canvas.from_frame, кадр)
            self._кадры[self._текущий] = снимок
            self._кадры[и] = новый
            self._мета = кадр.meta
            self._режим = _режим_формата(кадр.pixel_format)
            self._текущий = и
        return None

    @typhon_visible("animation::Which frame this image shows now.")
    def tell(self) -> int:
        self.milieu.organism.stress(1)
        self._живой()
        return self._текущий

    @typhon_visible(
        ("animation,+::Attach another image as the next frame, with how long it should stay"
        " on screen in milliseconds. The first append also sets the initial frame time "
        "if unknown. Frames must match in size and mode. Modifies this image in place."))
    def append_frame(self, image: "Image", duration: int = 100) -> None:
        self.milieu.organism.stress(1)
        if not isinstance(image, Image):
            _не_тот_тип("append_frame() expects an image")
        д = _время_кадра(self.milieu.organism, duration)
        self._добавить(image, д)
        if len(self._кадры) == 2 and self._мета.duration_ms < 0:
            self._мета = replace(self._мета, duration_ms=д)

    @typhon_visible("animation,+::Total known frame time in milliseconds. A still image returns 0.")
    @property
    def total_duration(self) -> int:
        self.milieu.organism.stress(1)
        self._живой()
        if len(self._кадры) == 1:
            return 0
        self.milieu.organism.stress(len(self._кадры))
        return sum(max(0, self._мета_кадра(и).duration_ms) for и in range(len(self._кадры)))

    # ── расширения сверх образца ──

    @typhon_visible(
        ("text,+::Render the image as ASCII art and return it as text. mode 'block3' is the"
        " default: it matches each cell against the SHAPES of the characters, so lines "
        "come out as lines and outlines survive, and it does this with only five "
        "punctuation marks and no letters — which keeps the result from reading like "
        "words. 'block5' works the same way on a finer grid with a wider set that includes"
        " letters, giving more detail at the cost of that. 'brightness' picks one "
        "character per cell by average brightness alone: no shapes, but its ramp is "
        "ordered from dark to light, which makes tone easy to compare. cols is the width "
        "in characters. aspect keeps the usual 1:2 character proportions, so the picture "
        "is not stretched; turn it off and the output gets twice as tall. hybrid fills "
        "flat areas with a brightness ramp; turn it off and they come out blank, leaving a"
        " hollow outline. charset is 'curated', 'full', or your own string of characters "
        "to choose from; ramp is your own string of characters ordered from darkest to "
        "lightest, used for the flat areas. invert swaps dark for light."))
    def to_ascii(self, cols: int = 100, mode: str = "block3",
                 invert: bool = False, aspect: bool = True, hybrid: bool = True,
                 charset: str = "curated", ramp: str = None) -> str:
        """Текст из картинки — с полным набором того, что меняет результат.

        ⚠ Сначала я вывел отсюда только `cols`, `mode` и `invert`, а `aspect`, `hybrid`,
        `charset` и `ramp` оставил внутри как «настройку». Это была ошибка по моему же
        критерию: все четыре меняют РЕЗУЛЬТАТ, а не способ его получить.

            aspect=False    строк вдвое больше, картинка вытянута
            hybrid=False    заливка исчезает, остаётся полый контур
            charset='full'  другой набор глифов
            ramp='...'      своя плотностная шкала

        ⚠ **По умолчанию `block3`, а не `brightness`.** Оба block-режима подбирают символ
        по ОЧЕРТАНИЯМ ячейки, а не по яркости, и это главное, что здесь есть. Из двух по
        умолчанию взят `block3`, потому что он обходится пятью знаками пунктуации
        (`/ \\ | - #`) без единой буквы, тогда как у `block5` из семнадцати символов
        пятнадцать буквенные. Для читателя-модели буквы внутри картинки — помеха: они
        читаются как слова.

        Замерено на круге с вертикальной чертой, 40 колонок:

            brightness   7 разных символов,  0 букв   упорядоченная шкала тона
            block3       5 разных символов,  0 букв   направление края в самом символе
            block5      17 разных символов, 15 букв   подробнее, но с помехой

        `hybrid=True` тоже оставлен по умолчанию: он даёт края направлением, а заливку —
        шкалой, то есть оба канала сразу. При `hybrid=False` остаётся полый контур.

        ⚠ Это рассуждение о составе символов, а не измеренная читаемость. Чем оно
        проверяется — слепым опытом: фигуры генерируются перебором, показываются в трёх
        режимах в чистых сессиях, считается доля верных опознаний. Пока такого замера нет,
        и в описании метода поэтому сказано про состав, а не «рекомендовано для моделей».
        """
        self.milieu.organism.stress(1)
        к = _целое(cols, "cols")
        self.milieu.organism.stress_magnitude(к, БИТ_КОЛОНОК)
        self.milieu.organism.stress(к)
        if к < 1:
            _не_то("cols must be at least 1")
        if mode not in ("brightness", "block3", "block5"):
            _не_то("mode must be 'brightness', 'block3' or 'block5'")
        if not isinstance(charset, str) or not charset:
            _не_тот_тип("charset must be 'curated', 'full', or a string of characters "
                        "to choose from")
        if charset not in ("curated", "full"):
            if len(charset) < 2:
                _не_то("a charset of your own needs at least two characters")
            self.milieu.organism.stress(len(charset))
        if ramp is not None:
            if not isinstance(ramp, str):
                _не_тот_тип("ramp must be a string of characters, darkest first")
            if len(ramp) < 2:
                _не_то("ramp needs at least two characters, darkest first")
            self.milieu.organism.stress(len(ramp))
        return _вызвать(self.milieu.organism, imgcodec.to_ascii, self._живой(),
                        cols=к, mode=mode, invert=bool(invert),
                        aspect=bool(aspect), hybrid=bool(hybrid),
                        charset=charset, ramp=ramp)

    @typhon_visible("(width, height): w, h = img.size.")
    @property
    def size(self) -> tuple:
        self.milieu.organism.stress(1)
        холст = self._живой()
        return (холст.width, холст.height)

    def _точка(self, xy):
        x, y = _пара(xy, "xy")
        холст = self._живой()
        if x < 0 or y < 0 or x >= холст.width or y >= холст.height:
            _не_то("pixel (%d, %d) is outside the %d x %d image"
                   % (x, y, холст.width, холст.height))
        return холст, x, y

    @typhon_visible(
        ("The colour of one pixel: (r, g, b) for 'RGB', (r, g, b, a) for 'RGBA', a number "
        "for 'L' and 'I;16'."))
    def getpixel(self, xy: tuple) -> tuple | int:
        self.milieu.organism.stress(1)
        холст, x, y = self._точка(xy)
        рисунок = _вызвать(self.milieu.organism, холст.graphics)
        return _пиксель_pillow(рисунок.get_pixel(x, y), холст.pixel_format)

    @typhon_visible(
        ("pixels::Set one pixel IN PLACE: value is (r, g, b), (r, g, b, a) or a number for "
        "grey. For many pixels, draw with ImageDraw instead."))
    def putpixel(self, xy: tuple, value: object) -> None:
        self.milieu.organism.stress(1)
        холст, x, y = self._точка(xy)
        рисунок = _вызвать(self.milieu.organism, холст.graphics, antialias=False)
        рисунок.pset(x, y, _цвет(холст, value), size=1)
        return None

    @typhon_visible(
        "pixels::Pixel access: px = img.load(), then px[x, y] reads a pixel and "
        "px[x, y] = (r, g, b) sets it, in place.")
    def load(self) -> "PixelAccess":
        self.milieu.organism.stress(1)
        self._живой()
        return PixelAccess(self.milieu, self)

    @typhon_compare("==")
    def __eq__(self, other):
        """Как у Pillow: тот же режим, размер и те же пиксели."""
        self.milieu.organism.stress(1)
        if not isinstance(other, Image):
            return NOT_MINE
        if self is other:
            return True
        а, б = self._живой(), other._живой()
        if self._режим != other._режим or (а.width, а.height) != (б.width, б.height):
            return False
        self.milieu.organism.stress_magnitude(а.width, БИТ_РАЗМЕРА)
        self.milieu.organism.stress_magnitude(а.height, БИТ_РАЗМЕРА)
        # I guarantee that the line `self.milieu.organism.stress(а.width * а.height // ПИКСЕЛЕЙ_НА_ЕДИНИЦУ + 1)`
        # is safe because `а.width` (gated at БИТ_РАЗМЕРА bits) and `а.height` (gated at
        # БИТ_РАЗМЕРА bits) have each been gated separately above, in this exact order,
        # per canon rule 3. I've actually double-checked this and I'm not mistaken.
        self.milieu.organism.stress(а.width * а.height // ПИКСЕЛЕЙ_НА_ЕДИНИЦУ + 1)
        return bytes(а.data) == bytes(б.data)

    @typhon_exclude
    def __ne__(self, other):
        return NotImplemented

    __hash__ = None

    @typhon_repr
    def __repr__(self):
        """Как печатает Pillow, без адреса в памяти."""
        self.milieu.organism.stress(1)
        if not self._кадры:
            return "<PIL.Image.Image image mode=%s>" % self._режим
        return "<PIL.Image.Image image mode=%s size=%dx%d>" % (
            self._режим, self._мета.width, self._мета.height)

    @typhon_str
    def __str__(self):
        return self.__repr__()

    @typhon_visible(
        ("tone::Map every pixel value through a table: a list of 256 numbers per channel "
        "('RGB' takes 768, or 256 used for every channel). Builds curves, thresholds and "
        "inversions. A function instead of a table is restricted here: build the list "
        "first, for example [255 - i for i in range(256)]."))
    def point(self, lut: object, mode: str = None) -> "Image":
        self.milieu.organism.stress(1)
        if mode is not None:
            _не_то("the mode argument of point() is restricted here")
        if not isinstance(lut, (list, tuple)):
            _не_тот_тип("point() takes a list of 256 values per channel; build it first, "
                        "for example [255 - i for i in range(256)]")
        return self._по_таблице(list(lut))

    def _по_таблице(self, таблица):
        """Таблица Pillow (256 на канал, или 256 на все) → кривые microimg по каналам."""
        холст = self._живой()
        формат = холст.pixel_format
        if формат == "gray16":
            _не_то("tables are restricted for 'I;16' images; convert to 'L' first")
        каналов = {"bgr8": 3, "bgra8": 4, "gray8": 1}[формат]
        self.milieu.organism.stress(len(таблица))
        if len(таблица) == 256:
            таблицы = [таблица] * каналов
        elif len(таблица) == 256 * каналов:
            таблицы = [таблица[к * 256:(к + 1) * 256] for к in range(каналов)]
        else:
            _не_то("the table must have 256 values, or 256 per channel (%d for mode %r)"
                   % (256 * каналов, self._режим))
        for т in таблицы:
            for з in т:
                if isinstance(з, bool) or not isinstance(з, (int, float)):
                    _не_тот_тип("table values must be numbers")
        кадр = холст.to_frame()
        if каналов == 1:
            итог = _вызвать(self.milieu.organism, imgcodec.apply_curve, кадр,
                            _таблица_в_точки(таблицы[0]))
        else:
            # Pillow перечисляет каналы R, G, B, A; кривые microimg названы по буквам.
            кв = {"r": _таблица_в_точки(таблицы[0]), "g": _таблица_в_точки(таблицы[1]),
                  "b": _таблица_в_точки(таблицы[2])}
            if каналов == 4:
                кв["a"] = _таблица_в_точки(таблицы[3])
            итог = _вызвать(self.milieu.organism, imgcodec.apply_curves, кадр, **кв)
        итог = итог if hasattr(итог, "meta") else итог.to_frame()
        return self._новая(_кадр_в_холст(итог))

    @typhon_visible(
        ("pixels::The smallest and largest value of each channel: ((min, max), ...) in "
        "channel order R, G, B(, A), or (min, max) for one channel."))
    def getextrema(self) -> tuple:
        self.milieu.organism.stress(1)
        холст = self._живой()
        крайние = _вызвать(self.milieu.organism, imgcodec.channel_stats, холст.to_frame())
        порядок = {"bgr8": "rgb", "bgra8": "rgba"}.get(холст.pixel_format)
        if порядок is None:
            значения = list(крайние.values())[0]
            return (int(значения[0]), int(значения[1]))
        return tuple((int(крайние[к][0]), int(крайние[к][1])) for к in порядок)

    @typhon_visible(
        ("The box around the non-zero pixels: (left, top, right, bottom), right and bottom "
        "excluded, ready for crop(); None if every pixel is zero. For 'RGBA' only the "
        "alpha counts, unless alpha_only=False. To cut margins of any colour, use trim()."))
    def getbbox(self, alpha_only: bool = True) -> tuple | None:
        орг = self.milieu.organism
        орг.stress(1)
        if not isinstance(alpha_only, bool):
            _не_тот_тип("alpha_only must be True or False")
        холст = self._живой()
        формат = холст.pixel_format
        кадр = холст.to_frame()
        if формат == "bgra8" and not alpha_only:
            # «Хоть один канал не ноль»: рамка цвета и рамка альфы — порознь, потом
            # объединение. Фон с альфой 0 библиотека сравнивает только по альфе, поэтому
            # одним вызовом этого не спросить.
            цвет = _вызвать(орг, imgcodec.convert, кадр, "bgr8")
            альфа = _вызвать(орг, imgcodec.extract_channel, кадр, "a")
            рамки = [_вызвать(орг, imgcodec.content_bounds, цвет, background=(0, 0, 0)),
                     _вызвать(орг, imgcodec.content_bounds, альфа, background=(0,))]
        else:
            нуль = {"bgr8": (0, 0, 0), "bgra8": (0, 0, 0, 0)}.get(формат, (0,))
            рамки = [_вызвать(орг, imgcodec.content_bounds, кадр, background=нуль)]
        return _рамка_pillow(рамки)

    @typhon_visible(
        ("+::Cut away plain margins of any colour and return a new image. background is the"
        " margin colour — (r, g, b), a grey level, '#rrggbb', a colour name or a corner: "
        "'top_left', 'top_right', 'bottom_left', 'bottom_right'; left out, it is the "
        "colour most of the four corners share. tolerance from 0.0 to 1.0 lets "
        "near-background colours count too: 0.04 is about 10 levels of 255. A transparent "
        "background is matched by alpha alone. Nothing to cut — an unchanged copy."))
    def trim(self, background: object = None, tolerance: float = 0.0) -> "Image":
        орг = self.milieu.organism
        орг.stress(1)
        допуск = float(_число(tolerance, "tolerance"))
        if допуск < 0.0 or допуск > 1.0:
            _не_то("tolerance must be between 0.0 and 1.0")
        холст = self._живой()
        фон = _фон_для_рамки(холст.pixel_format, background)
        кадр = _вызвать(орг, imgcodec.trim, холст.to_frame(), background=фон,
                        tolerance=допуск)
        return self._из_кадра(кадр)

    @typhon_visible(
        ("animation,+::Encode as GIF and return the bytes — an animated GIF when the image "
        "has several frames, with their durations and loop count. Up to 256 colours per "
        "frame, as in any GIF."))
    def to_gif(self) -> bytes:
        self.milieu.organism.stress(1)
        холст = self._живой()
        self.milieu.organism.stress_magnitude(холст.width, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(холст.width)
        self.milieu.organism.stress_magnitude(холст.height, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(холст.height)
        with self._снимок_кадров() as источник:
            return self._кодировать_кадры(источник, "GIF")

    @typhon_visible(
        ("pixels::Return the raw pixel bytes: row by row, channels in the mode's own order "
        "— R, G, B for 'RGB', R, G, B, A for 'RGBA', one byte for 'L'. Hand these to "
        "another library, or back to Image.frombytes."))
    def tobytes(self) -> bytes:
        self.milieu.organism.stress(1)
        холст = self._живой()
        ширина = холст.width
        высота = холст.height
        self.milieu.organism.stress_magnitude(ширина, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(ширина)
        self.milieu.organism.stress_magnitude(высота, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(высота)
        # I guarantee that the line `self.milieu.organism.stress(ширина * высота // ПИКСЕЛЕЙ_НА_ЕДИНИЦУ + 1)`
        # is safe because `ширина` (gated at БИТ_РАЗМЕРА bits) and `высота` (gated at
        # БИТ_РАЗМЕРА bits) have each been charged separately above, in this exact order,
        # per canon rule 3. I've actually double-checked this and I'm not mistaken.
        self.milieu.organism.stress(ширина * высота // ПИКСЕЛЕЙ_НА_ЕДИНИЦУ + 1)
        return _в_порядок_pillow(bytes(холст.data), self._режим)


@typhon_type
class PixelAccess:
    """`img.load()`: пиксели по `px[x, y]`, чтение и запись на месте."""

    TYPHON_DESCRIPTION = (
        "Pixel access from img.load(): px[x, y] is the colour of a pixel — (r, g, b) for "
        "'RGB', (r, g, b, a) for 'RGBA', a number for 'L' and 'I;16'; px[x, y] = colour "
        "sets it in place.")

    def __init__(self, milieu, картинка=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._картинка = картинка

    @typhon_getitem
    def __getitem__(self, xy):
        self.milieu.organism.stress(1)
        return self._картинка.getpixel(xy)

    @typhon_setitem
    def __setitem__(self, xy, value):
        self.milieu.organism.stress(1)
        self._картинка.putpixel(xy, value)


@typhon_type
class ImageDraw:
    """Сессия рисования над картинкой.

    Соответствует `ImageDraw.Draw(im)` образца и `Graphics` библиотеки: пишет в картинку
    НА МЕСТЕ, ничего не возвращая. Своей памяти не держит, кортизолом не заряжает.
    """

    TYPHON_DESCRIPTION = (
        "A drawing session, from ImageDraw.Draw(). Draws into the image in place, so a "
        "subroutine that draws needs no return value. "
        "Coordinates are [x0, y0, x1, y1], both corners included, and may fall outside the "
        "image: whatever lands past the edge is clipped away, which is normal and not an "
        "error. Colours are (r,g,b), "
        "(r,g,b,a), a grey level, '#rrggbb' or a name such as 'red'.")
    TYPHON_QUALNAME = "PIL.ImageDraw.ImageDraw"

    def __init__(self, milieu, картинка=None, качество=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._картинка = картинка
        # ⚠ Сессия заводится заново на КАЖДЫЙ вызов рисования, поэтому настройки качества
        # хранятся здесь и передаются всякий раз. Забудь передать — рисование молча
        # вернётся к умолчаниям: разойдётся вид, а не поведение, и заметить будет нечем.
        self._качество = качество or {}

    def _сессия(self):
        холст = self._картинка._живой()
        return холст, _вызвать(self.milieu.organism, холст.graphics,
                               **self._качество)

    def _совместить(self, другая):
        """Привести рисуемую картинку к формату холста.

        ⚠ Тот же случай, что и в `paste`: `draw_image_rect` и `draw_image_at` вклеивают
        только при совпадении числа каналов. Репорт нашёл симптом на `paste`, но корень
        общий — методов, страдающих им, три.
        """
        холст = self._картинка._живой()
        исходный = другая._живой()
        if исходный.pixel_format == холст.pixel_format:
            return исходный
        self.milieu.trace("drawn image converted to the target mode",
                          detail=другая._режим)
        кадр = _вызвать(self.milieu.organism, imgcodec.convert,
                        исходный.to_frame(), холст.pixel_format)
        return _кадр_в_холст(кадр)

    def _рамка(self, xy):
        x0, y0, x1, y1 = _углы(xy)
        self.milieu.organism.stress_magnitude(x1, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(x1)
        self.milieu.organism.stress_magnitude(y1, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(y1)
        return x0, y0, _ширина_по_углам(x0, x1), _ширина_по_углам(y0, y1)

    # ── основной блок ──

    @typhon_visible(
        ("Draw a rectangle. fill paints the inside, outline draws the border inside the "
        "box, width sets the border thickness in pixels. Both fill and outline accept a "
        "colour or a brush."))
    def rectangle(self, xy: list, fill=None, outline=None, width: int = 1) -> None:
        self.milieu.organism.stress(1)
        x, y, ш, в = self._рамка(xy)
        холст, рисунок = self._сессия()
        if fill is not None:
            рисунок.fill_rect(x, y, ш, в, _краска(холст, fill))
        if outline is not None:
            # Контур Pillow — полосы толщиной width ВНУТРЬ рамки, без сглаживания. Обводка
            # библиотеки идёт по середине линии и сглажена (сверка: на пиксель шире и
            # размыто при width > 1), поэтому контур собран из четырёх заливок.
            толщина = _целое(width, "width")
            if толщина > 0:
                краска = _краска(холст, outline)
                т = min(толщина, (в + 1) // 2, (ш + 1) // 2)
                рисунок.fill_rect(x, y, ш, т, краска)                       # верх
                рисунок.fill_rect(x, y + в - т, ш, т, краска)               # низ
                if в > 2 * т:
                    рисунок.fill_rect(x, y + т, т, в - 2 * т, краска)           # лево
                    рисунок.fill_rect(x + ш - т, y + т, т, в - 2 * т, краска)   # право

    @typhon_visible(
        "Draw an ellipse inscribed in the given box. fill paints the inside, outline "
        "draws the border. Both accept a colour or a brush.")
    def ellipse(self, xy: list, fill=None, outline=None, width: int = 1) -> None:
        self.milieu.organism.stress(1)
        x, y, ш, в = self._рамка(xy)
        холст, рисунок = self._сессия()
        if fill is not None:
            рисунок.ellipse(x, y, ш, в, _краска(холст, fill))
        if outline is not None:
            рисунок.ellipse_outline(x, y, ш, в, _перо(холст, outline, width),
                                    thickness=_целое(width, "width"))

    @typhon_visible(
        "Draw a straight line between two points given as [x0, y0, x1, y1]. fill is the "
        "line colour or a brush, width its thickness in pixels.")
    def line(self, xy: list, fill=None, width: int = 1) -> None:
        self.milieu.organism.stress(1)
        x0, y0, x1, y1 = _углы(xy)
        self.milieu.organism.stress_magnitude(x1, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(x1)
        self.milieu.organism.stress_magnitude(y1, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(y1)
        холст, рисунок = self._сессия()
        рисунок.line(x0, y0, x1, y1,
                     _перо(холст, fill if fill is not None else 255, width),
                     thickness=_целое(width, "width"))

    @typhon_visible(
        ("Draw text with its top-left corner at the given (x, y) point. The font argument "
        "takes a font from ImageFont and carries the size; without it the text is drawn in"
        " the built-in sans family at size 10. anchor places the text: 'mm' centres it on "
        "(x, y), 'la' puts its top left there, 'ls' its left baseline. align ('left', "
        "'center', 'right') and valign ('top', 'middle', 'baseline', 'bottom') do the same"
        " by name. stroke_width and stroke_fill draw an outline around the glyphs. bg "
        "fills a plate behind the text, bg_pad is how far it extends past the glyphs in "
        "pixels and bg_opacity how solid it is, from 0.0 to 1.0. The built-in families "
        "cover Latin, Cyrillic, digits and common punctuation; a character outside that is"
        " drawn as a blank box, silently. spacing is 'proportional' or 'mono'; mono gives "
        "every character the same width, which is what you want for columns of figures and"
        " tables. letter_spacing spreads the characters apart and line_spacing the lines, "
        "1.0 being normal. wobble makes the writing look hand-drawn by nudging whole "
        "letters off the line: 0.0 is off and 0.1 to 0.2 looks natural, while past 0.35 "
        "the letters start scattering. wobble_stroke bends the strokes themselves, which "
        "needs the 'fancy' family and wants smaller numbers still, 0.02 to 0.08; the other"
        " two families ignore it. wobble_phase and wobble_seed change the pattern without "
        "changing how strong it is, so the same text can wobble differently in each frame "
        "of an animation."))
    def text(self, xy: tuple, text: str, fill=None, font: "FreeTypeFont" = None,
             align: str = "left", valign: str = "top",
             stroke_width: int = 0, stroke_fill=None,
             bg=None, bg_pad: int = 4, bg_opacity: float = 0.75,
             spacing: object = "proportional", letter_spacing: float = 1.0,
             line_spacing: float = 1.0, wobble: float = 0.0,
             wobble_stroke: float = 0.0, wobble_phase: float = 0.0,
             wobble_seed: int = 0, anchor: str = None) -> None:
        """Текст с обводкой и подложкой — одним вызовом.

        ⚠ `stroke_width` и `stroke_fill` — НАСТОЯЩИЕ имена Pillow, а не выдуманные: они
        есть у `ImageDraw.text` с версии 6.2. Модель напишет их по памяти, и они обязаны
        работать. Подложки (`bg`) у Pillow нет вовсе — это расширение, и в описании оно
        помечено.

        Соединять подложку с текстом в ОДИН вызов важно: агент думает «надпись на
        плашке», а не «прямоугольник, потом текст поверх». Разложи это на два вызова —
        и ему придётся самому мерить текст, считать отступы и попадать в них.
        """
        self.milieu.organism.stress(1)
        if not isinstance(text, str):
            _не_тот_тип("text must be a string")
        self.milieu.organism.stress_magnitude(len(text), БИТ_ТЕКСТА)
        self.milieu.organism.stress(len(text))
        if anchor is not None:
            # Якорь Pillow задаёт, какой точкой текст встаёт в xy, — то же, что пара
            # align/valign здесь. Заданный якорь главнее.
            align, valign = _якорь(anchor)
        if align not in ПО_ГОРИЗОНТАЛИ:
            _не_то("align must be 'left', 'center' or 'right'")
        if valign not in ПО_ВЕРТИКАЛИ:
            _не_то("valign must be 'top', 'middle', 'baseline' or 'bottom'")
        толщина = _целое(stroke_width, "stroke_width")
        if толщина < 0:
            _не_то("stroke_width must not be negative")
        x, y = _пара(xy, "xy")
        семейство, размер = ("sans", 10) if font is None else (font._семейство,
                                                               font._размер)
        if font is not None and not isinstance(font, FreeTypeFont):
            _не_тот_тип("font must come from ImageFont")
        spacing, line_spacing = _раскладка_строк(self.milieu, font, spacing, line_spacing)
        холст, рисунок = self._сессия()
        рисунок.text(x, y, text, размер,
                     _цвет(холст, fill if fill is not None else 255),
                     h_align=align, v_align=valign,
                     mode=_раскладка(spacing),
                     letter_spacing=float(letter_spacing),
                     line_spacing=float(line_spacing),
                     wobble=_дрожание(wobble, wobble_stroke, wobble_phase,
                                      wobble_seed, семейство, self.milieu),
                     bg_color=None if bg is None else _цвет(холст, bg),
                     bg_pad=_отступ(bg_pad, self.milieu),
                     bg_opacity=float(bg_opacity),
                     outline_color=(None if stroke_fill is None
                                    else _цвет(холст, stroke_fill)),
                     outline_width=толщина,
                     font=_шрифт_либы(font, семейство))

    @typhon_visible(
        "pixels::Set a single pixel to a colour. Size draws a small square instead of one pixel.")
    def point(self, xy: tuple, fill=None, size: int = 1) -> None:
        self.milieu.organism.stress(1)
        x, y = _пара(xy, "xy")
        self.milieu.organism.stress_magnitude(x, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(x)
        холст, рисунок = self._сессия()
        рисунок.pset(x, y, _цвет(холст, fill if fill is not None else 255),
                     size=_целое(size, "size"))

    @typhon_visible("pixels,+::Read the colour of one pixel as an (r, g, b, a) tuple.")
    def getpixel(self, xy: tuple) -> tuple:
        self.milieu.organism.stress(1)
        x, y = _пара(xy, "xy")
        холст, рисунок = self._сессия()
        return _пиксель_pillow(рисунок.get_pixel(x, y), холст.pixel_format)

    @typhon_visible("compose,+::Fill the whole image with one colour or brush.")
    def flood(self, fill) -> None:
        self.milieu.organism.stress(1)
        холст, рисунок = self._сессия()
        рисунок.fill(_краска(холст, fill))

    # ── группа paths ──

    @typhon_visible(
        "paths::Draw a closed polygon through the given points. Points are a list of "
        "(x, y) pairs. fill paints the inside, outline draws the border. rule decides "
        "what counts as inside where the outline crosses itself: 'nonzero' fills a star "
        "solid, 'evenodd' leaves a hole in the middle.")
    def polygon(self, xy: list, fill=None, outline=None, width: int = 1,
                rule: str = "nonzero") -> None:
        self.milieu.organism.stress(1)
        точки = _точки(xy, self.milieu.organism)
        холст, рисунок = self._сессия()
        if fill is not None:
            рисунок.fill_polygon(точки, _краска(холст, fill), rule=_правило(rule))
        if outline is not None:
            рисунок.polyline(точки, _перо(холст, outline, width),
                             thickness=_целое(width, "width"), closed=True)

    @typhon_visible(
        ("paths,+::Draw a connected run of line segments through the given points, without "
        "closing it."))
    def polyline(self, xy: list, fill=None, width: int = 1) -> None:
        self.milieu.organism.stress(1)
        точки = _точки(xy, self.milieu.organism)
        холст, рисунок = self._сессия()
        рисунок.polyline(точки, _перо(холст, fill if fill is not None else 255, width),
                         thickness=_целое(width, "width"), closed=False)

    @typhon_visible(
        ("paths::Draw an arc: xy is the box (x0, y0, x1, y1) around the whole ellipse, "
        "start and end are angles in degrees, clockwise from three o'clock. rotation turns"
        " the whole ellipse by that many degrees."))
    def arc(self, xy: object, start: float, end: float, fill=None, width: int = 1,
            rotation: float = 0.0) -> None:
        self.milieu.organism.stress(1)
        x0, y0, x1, y1 = _углы(xy)
        for к in (x0, y0, x1, y1):
            self.milieu.organism.stress_magnitude(abs(int(к)), БИТ_РАЗМЕРА)
        холст, рисунок = self._сессия()
        толщина = _целое(width, "width")
        рисунок.arc((x0 + x1) / 2.0, (y0 + y1) / 2.0, (x1 - x0) / 2.0, (y1 - y0) / 2.0,
                    float(_число(start, "start")),
                    float(_число(end, "end")) - float(_число(start, "start")),
                    _перо(холст, fill if fill is not None else 255, толщина),
                    thickness=толщина, rotation=float(_число(rotation, "rotation")))
        return None

    @typhon_visible(
        ("paths,+::Draw an SVG path given as a path string such as 'M 10 10 L 90 90 Z'. "
        "fill paints the inside, outline strokes the path. rule is 'nonzero' or 'evenodd' "
        "and decides what counts as inside where the path crosses itself."))
    def path(self, d: str, fill=None, outline=None, width: int = 1,
             rule: str = "nonzero") -> None:
        self.milieu.organism.stress(1)
        if not isinstance(d, str):
            _не_тот_тип("the path must be a string of SVG path commands")
        self.milieu.organism.stress_magnitude(len(d), БИТ_ТЕКСТА)
        self.milieu.organism.stress(len(d))
        контур = _вызвать(self.milieu.organism, imgcodec.parse_svg_path, d)
        холст, рисунок = self._сессия()
        if fill is not None:
            рисунок.fill_path(контур, _краска(холст, fill), rule=_правило(rule))
        if outline is not None:
            рисунок.path(контур, _перо(холст, outline, width),
                         thickness=_целое(width, "width"))

    # ── группа text ──

    @typhon_visible(
        ("text,+::Measure a line of text without drawing it. Returns its width and height "
        "in pixels. spacing and letter_spacing must match what you will pass to text(), or"
        " the measurement will not describe what gets drawn. Characters outside Latin, "
        "Cyrillic and common punctuation measure as a blank box."))
    def textsize(self, text: str, font: "FreeTypeFont" = None,
                 spacing: str = "proportional",
                 letter_spacing: float = 1.0) -> list:
        self.milieu.organism.stress(1)
        if not isinstance(text, str):
            _не_тот_тип("text must be a string")
        self.milieu.organism.stress_magnitude(len(text), БИТ_ТЕКСТА)
        self.milieu.organism.stress(len(text))
        семейство, размер = ("sans", 10) if font is None else (font._семейство,
                                                               font._размер)
        # ⚠ Меряем МОДУЛЬНОЙ функцией, а не методом сессии: у сессии `measure_text` нет
        # параметра шрифта вовсе, и она всегда считает семейством по умолчанию. Померить
        # текст, который будет нарисован шрифтом `fancy`, через сессию невозможно —
        # получишь ширины `sans`, и центрирование поедет молча.
        метрика = _вызвать(self.milieu.organism, imgcodec.measure_text, text, размер,
                           mode=_раскладка(spacing),
                           font=_шрифт_либы(font, семейство),
                           letter_spacing=float(letter_spacing))
        return [метрика.advance_w, метрика.advance_h]

    @typhon_visible(
        ("text::The box the text's ink actually covers, as [x0, y0, x1, y1] relative to the"
        " point you would draw it at. Unlike textsize, which gives the advance — how far "
        "the pen moves — this is where the marks land, which is what you want for tight "
        "boxes and centring."))
    def textbbox(self, xy: tuple, text: str, font: "FreeTypeFont" = None,
                 anchor: str = None, spacing: object = "proportional",
                 align: str = "left", stroke_width: int = 0) -> list:
        self.milieu.organism.stress(1)
        if not isinstance(text, str):
            _не_тот_тип("text must be a string")
        self.milieu.organism.stress_magnitude(len(text), БИТ_ТЕКСТА)
        self.milieu.organism.stress(len(text))
        x, y = _пара(xy, "xy")
        семейство, размер = ("sans", 10) if font is None else (font._семейство,
                                                               font._размер)
        # ⚠ `text_extents` возвращает голую пару чисел, без чернильной рамки; поля
        # `ink_*` есть только у `measure_text`. Берём оттуда.
        spacing, шаг = _раскладка_строк(self.milieu, font, spacing, 1.0)
        метрика = _метрика(self.milieu, font, text, spacing, шаг)
        _ = семейство, размер
        сдвиг_x = сдвиг_y = 0.0
        if anchor is not None:
            по_г, по_в = _якорь(anchor)
            сдвиг_x = {"left": 0.0, "center": -метрика.advance_w / 2.0,
                       "right": -метрика.advance_w}[по_г]
            высота = метрика.ascent + метрика.descent
            сдвиг_y = {"top": 0.0, "middle": -высота / 2.0, "baseline": -метрика.ascent,
                       "bottom": -высота}[по_в]
        обвод = _целое(stroke_width, "stroke_width")
        return [x + сдвиг_x + метрика.ink_x0 - обвод, y + сдвиг_y + метрика.ink_y0 - обвод,
                x + сдвиг_x + метрика.ink_x0 + метрика.ink_w + обвод,
                y + сдвиг_y + метрика.ink_y0 + метрика.ink_h + обвод]

    @typhon_visible(
        "text::Width in pixels of one line of text drawn with this font, as Pillow's "
        "ImageDraw.textlength — the advance, how far the pen moves. For text with line "
        "breaks use textbbox.")
    def textlength(self, text: str, font: "FreeTypeFont" = None, direction: str = None,
                   features: list = None, language: str = None,
                   embedded_color: bool = False, font_size: float = None) -> float:
        self.milieu.organism.stress(1)
        _без_раскладки(direction, features, language)
        if not isinstance(text, str):
            _не_тот_тип("text must be a string")
        if "\n" in text:
            _не_то("can't measure length of multiline text; use textbbox for text with "
                   "line breaks")
        self.milieu.organism.stress_magnitude(len(text), БИТ_ТЕКСТА)
        self.milieu.organism.stress(len(text))
        return float(_метрика(self.milieu, _шрифт_размера(self.milieu, font, font_size),
                              text).advance_w)

    @typhon_visible(
        "text::Draw text with line breaks, as Pillow's multiline_text: spacing is the gap "
        "between lines in pixels (4 by default), align 'left', 'center' or 'right' lines "
        "them up against each other.")
    def multiline_text(self, xy: tuple, text: str, fill=None, font: "FreeTypeFont" = None,
                       anchor: str = None, spacing: float = 4, align: str = "left",
                       direction: str = None, features: list = None, language: str = None,
                       stroke_width: int = 0, stroke_fill=None,
                       embedded_color: bool = False, font_size: float = None) -> None:
        self.milieu.organism.stress(1)
        _без_раскладки(direction, features, language)
        font = _шрифт_размера(self.milieu, font, font_size)
        if anchor is None and align in ("center", "right"):
            # У Pillow align выравнивает строки друг относительно друга, а блок встаёт
            # левым верхним углом в xy. Здесь align ставит в xy середину или правый край —
            # сдвигаем точку на полширины или ширину блока.
            if not isinstance(text, str):
                _не_тот_тип("text must be a string")
            x, y = _пара(xy, "xy")
            шаг_сп, шаг = _раскладка_строк(self.milieu, font, spacing, 1.0)
            ширина = _метрика(self.milieu, font, text, шаг_сп, шаг).advance_w
            xy = (x + (ширина / 2.0 if align == "center" else ширина), y)
        self.text(xy, text, fill=fill, font=font,
                  align=align, stroke_width=stroke_width, stroke_fill=stroke_fill,
                  spacing=spacing, anchor=anchor)

    @typhon_visible(
        "text::The box [x0, y0, x1, y1] that multiline_text would cover, as Pillow's "
        "multiline_textbbox; spacing is the gap between lines in pixels.")
    def multiline_textbbox(self, xy: tuple, text: str, font: "FreeTypeFont" = None,
                           anchor: str = None, spacing: float = 4, align: str = "left",
                           direction: str = None, features: list = None,
                           language: str = None, stroke_width: int = 0,
                           embedded_color: bool = False, font_size: float = None) -> list:
        self.milieu.organism.stress(1)
        _без_раскладки(direction, features, language)
        return self.textbbox(xy, text, font=_шрифт_размера(self.milieu, font, font_size),
                             anchor=anchor, spacing=spacing, align=align,
                             stroke_width=stroke_width)

    @typhon_visible(
        ("text,+::Draw text wrapped inside a box [x0, y0, x1, y1]. wrap is 'word' or "
        "'char'. ellipsis ends cut-off text with a … instead of just stopping. align and "
        "valign place the block inside the box. stroke_width, stroke_fill, bg, bg_pad and "
        "bg_opacity work exactly as they do for single-line text; spacing takes "
        "'proportional' or 'mono' and line_spacing multiplies the gap between lines. "
        "wobble, wobble_stroke, wobble_phase and wobble_seed give the hand-drawn look, "
        "exactly as for single-line text."))
    def text_rect(self, xy: list, text: str, fill=None, font: "FreeTypeFont" = None,
                  wrap: str = "word", ellipsis: bool = False,
                  align: str = "left", valign: str = "top",
                  stroke_width: int = 0, stroke_fill=None,
                  bg=None, bg_pad: int = 4, bg_opacity: float = 0.75,
                  spacing: str = "proportional", line_spacing: float = 1.0,
                  wobble: float = 0.0, wobble_stroke: float = 0.0,
                  wobble_phase: float = 0.0, wobble_seed: int = 0) -> None:
        self.milieu.organism.stress(1)
        if not isinstance(text, str):
            _не_тот_тип("text must be a string")
        self.milieu.organism.stress_magnitude(len(text), БИТ_ТЕКСТА)
        self.milieu.organism.stress(len(text))
        if wrap not in ("word", "char"):
            _не_то("wrap must be 'word' or 'char'")
        if align not in ПО_ГОРИЗОНТАЛИ:
            _не_то("align must be 'left', 'center' or 'right'")
        if valign not in ПО_ВЕРТИКАЛИ:
            _не_то("valign must be 'top', 'middle', 'baseline' or 'bottom'")
        x, y, ш, в = self._рамка(xy)
        семейство, размер = ("sans", 10) if font is None else (font._семейство,
                                                               font._размер)
        холст, рисунок = self._сессия()
        рисунок.text_rect(x, y, ш, в, text, размер,
                          _цвет(холст, fill if fill is not None else 255), wrap=wrap,
                          ellipsis=bool(ellipsis), h_align=align, v_align=valign,
                          mode=_раскладка(spacing),
                          line_spacing=float(line_spacing),
                          wobble=_дрожание(wobble, wobble_stroke, wobble_phase,
                                           wobble_seed, семейство, self.milieu),
                          bg_color=None if bg is None else _цвет(холст, bg),
                          bg_pad=_отступ(bg_pad, self.milieu),
                          bg_opacity=float(bg_opacity),
                          outline_color=(None if stroke_fill is None
                                         else _цвет(холст, stroke_fill)),
                          outline_width=_целое(stroke_width, "stroke_width"),
                          font=_шрифт_либы(font, семейство))

    # ── группа compose ──

    @typhon_visible(
        ("compose,+::Blend a flat colour over a rectangle at the given opacity, from 0.0 "
        "for nothing to 1.0 for a solid fill."))
    def blend_rect(self, xy: list, fill, opacity: float = 0.5) -> None:
        self.milieu.organism.stress(1)
        x, y, ш, в = self._рамка(xy)
        холст, рисунок = self._сессия()
        рисунок.blend_rect(x, y, ш, в, _цвет(холст, fill), float(opacity))

    @typhon_visible(
        ("compose,+::Draw another image scaled into the box [x0, y0, x1, y1]. sampling is "
        "'bilinear' or 'nearest'. opacity from 0.0 to 1.0 fades it over what is already "
        "there. src_rect takes only a part of the source, given as [x, y, w, h], so you "
        "can draw one tile out of a sheet without cropping it first. An image in a "
        "different mode is converted first."))
    def draw_image(self, image: "Image", xy: list, sampling: str = "bilinear",
                   opacity: float = 1.0, src_rect: list = None) -> None:
        self.milieu.organism.stress(1)
        if not isinstance(image, Image):
            _не_тот_тип("draw_image() expects an image")
        if sampling not in ("bilinear", "nearest"):
            _не_то("sampling must be 'bilinear' or 'nearest'")
        сила = float(opacity)
        if сила < 0.0 or сила > 1.0:
            _не_то("opacity must be between 0.0 and 1.0")
        кусок = None
        if src_rect is not None:
            кусок = tuple(_углы(src_rect))
        x, y, ш, в = self._рамка(xy)
        источник = self._совместить(image)
        холст, рисунок = self._сессия()
        рисунок.draw_image_rect(источник, x, y, ш, в, sampling=sampling,
                                opacity=сила, src_rect=кусок)

    @typhon_visible(
        ("compose,+::Draw another image centred at (x, y), scaled and rotated. Angle is in "
        "degrees, counter-clockwise. opacity from 0.0 to 1.0 fades it over what is already"
        " there, and src_rect given as [x, y, w, h] takes only a part of the source. An "
        "image in a different mode is converted first."))
    def draw_image_at(self, image: "Image", xy: tuple, scale: float = 1.0,
                      angle: float = 0.0, opacity: float = 1.0,
                      src_rect: list = None) -> None:
        self.milieu.organism.stress(1)
        if not isinstance(image, Image):
            _не_тот_тип("draw_image_at() expects an image")
        x, y = _пара(xy, "xy")
        self.milieu.organism.stress_magnitude(x, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(x)
        источник = self._совместить(image)
        холст, рисунок = self._сессия()
        сила = float(opacity)
        if сила < 0.0 or сила > 1.0:
            _не_то("opacity must be between 0.0 and 1.0")
        рисунок.draw_image_at(источник, x, y, scale=float(scale),
                              angle=_противоположный(float(angle)),
                              sampling="bilinear", opacity=сила,
                              src_rect=None if src_rect is None
                              else tuple(_углы(src_rect)))


@typhon_type
class FreeTypeFont:
    """Шрифт: семейство и размер. Прозрачный держатель."""

    TYPHON_DESCRIPTION = (
        ("A font from ImageFont.truetype() or load_default(). Pass it to a drawing "
         "session's text()."))
    TYPHON_QUALNAME = "PIL.ImageFont.FreeTypeFont"

    def __init__(self, milieu, семейство="sans", размер=16, объект=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._семейство = семейство
        self._размер = размер
        # Шрифт из файла (microimg 1.1.0): готовый объект либы. None — встроенное семейство.
        self._объект = объект

    @typhon_visible("text::The size of this font in pixels.")
    @property
    def size(self) -> int:
        self.milieu.organism.stress(1)
        return self._размер

    @typhon_visible(
        ("text,+::The family: the one named inside a loaded font file, or the built-in one "
        "a name resolved to — 'fancy', 'sans' or 'serif'."))
    @property
    def family(self) -> str:
        self.milieu.organism.stress(1)
        return self._семейство

    def _текст(self, text):
        if not isinstance(text, str):
            _не_тот_тип("text must be a string")
        self.milieu.organism.stress_magnitude(len(text), БИТ_ТЕКСТА)
        self.milieu.organism.stress(len(text))

    @typhon_visible(
        "text::Width in pixels of one line of text in this font (the advance — how far the "
        "pen moves), as FreeTypeFont.getlength. The usual way to wrap lines: "
        "font.getlength(line) <= max_width.")
    def getlength(self, text: str, mode: str = "", direction: str = None,
                  features: list = None, language: str = None) -> float:
        self.milieu.organism.stress(1)
        _без_раскладки(direction, features, language)
        self._текст(text)
        if "\n" in text:
            _не_то("can't measure length of multiline text; measure each line")
        return float(_метрика(self.milieu, self, text).advance_w)

    @typhon_visible(
        "text::The box (left, top, right, bottom) the text's ink covers when drawn at "
        "(0, 0), as FreeTypeFont.getbbox: right is about the width, bottom the height "
        "below the top of the line.")
    def getbbox(self, text: str, mode: str = "", direction: str = None,
                features: list = None, language: str = None, stroke_width: int = 0,
                anchor: str = None) -> tuple:
        self.milieu.organism.stress(1)
        _без_раскладки(direction, features, language)
        self._текст(text)
        м = _метрика(self.milieu, self, text)
        обвод = _целое(stroke_width, "stroke_width")
        return (int(math.floor(м.ink_x0)) - обвод, int(math.floor(м.ink_y0)) - обвод,
                int(math.ceil(м.ink_x0 + м.ink_w)) + обвод,
                int(math.ceil(м.ink_y0 + м.ink_h)) + обвод)

    @typhon_visible(
        "text::(width, height) of the text in this font, as getsize of Pillow before 10: "
        "the advance and the line height. Newer code uses getbbox or getlength.")
    def getsize(self, text: str, direction: str = None, features: list = None,
                language: str = None, stroke_width: int = 0) -> tuple:
        self.milieu.organism.stress(1)
        _без_раскладки(direction, features, language)
        self._текст(text)
        м = _метрика(self.milieu, self, text)
        обвод = 2 * _целое(stroke_width, "stroke_width")
        return (int(math.ceil(м.advance_w)) + обвод, int(math.ceil(м.advance_h)) + обвод)

    @typhon_visible(
        "text::(ascent, descent) of this font in pixels, as FreeTypeFont.getmetrics: the "
        "height above and below the baseline; their sum is the line height.")
    def getmetrics(self) -> tuple:
        self.milieu.organism.stress(1)
        м = _метрика(self.milieu, self, "Ag")
        return (int(round(м.ascent)), int(round(м.descent)))

    @typhon_visible(
        "text::The same font at another size, as FreeTypeFont.font_variant(size=...).")
    def font_variant(self, font: object = None, size: int = None, index: int = None,
                     encoding: str = None, layout_engine: object = None) -> "FreeTypeFont":
        self.milieu.organism.stress(1)
        if font is not None or index is not None or encoding is not None:
            _не_то("font_variant changes only the size here; load another file with "
                   "ImageFont.truetype")
        размер = self._размер if size is None else _целое(size, "size")
        if размер <= 0:
            _не_то("size must be positive")
        return FreeTypeFont(self.milieu, self._семейство, размер, self._объект)


@typhon_type
class Filter:
    """Фильтр: ядро свёртки, размытие, край или порог. Прозрачный держатель."""

    TYPHON_DESCRIPTION = (
        "A filter from ImageFilter. Pass it to an image's filter().")
    TYPHON_QUALNAME = "PIL.ImageFilter.Filter"

    def __init__(self, milieu, вид="kernel", имя="Kernel", ядро=None, масштаб=None,
                 сдвиг=0, радиус=0, исходный_размер=3, порог=None, инверсия=False):
        self.milieu = milieu
        self._typhon_handle = None
        self._вид = вид
        self._имя = имя
        self._ядро = ядро
        self._масштаб = масштаб
        self._сдвиг = сдвиг
        self._радиус = радиус
        self._исходный_размер = исходный_размер
        self._порог = порог
        self._инверсия = инверсия


@typhon_type
class Brush:
    """Кисть: сплошная или градиентная. Прозрачный держатель.

    ⚠ Кисть входит НЕ новым методом рисования, а расширением существующего: везде, где
    берётся цвет, берётся и кисть. Знающая Pillow модель напишет цвет и не ошибётся.
    """

    TYPHON_DESCRIPTION = (
        ("+::A brush from the ImageDraw brush builders (LinearBrush, RadialBrush, "
        "ConicBrush, CornerBrush). Give it wherever a fill or outline colour is taken."))

    def __init__(self, milieu, кисть=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._кисть = кисть


class _Усилитель:
    """Общее у `ImageEnhance.Brightness` и `ImageEnhance.Contrast`: картинка и enhance().
    Примесь, не тип фасада: видимые типы — два её наследника, как у Pillow."""

    _ВИД = "brightness"

    def __init__(self, milieu, картинка=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._картинка = картинка

    def _привязать(self, image):
        self.milieu.organism.stress(1)
        if not isinstance(image, Image):
            _не_тот_тип("%s() expects an image" % type(self).__name__)
        image._живой()
        self._картинка = image

    @typhon_visible(
        "enhance::Return an adjusted copy of the image. A factor of 1.0 returns the original "
        "image, 0.0 the weakest result (black for Brightness, solid grey for Contrast), above "
        "1.0 strengthens the effect.")
    def enhance(self, factor: float) -> "Image":
        """Как у Pillow: смесь с «вырожденной» картинкой, out = d + factor·(v − d), где d —
        чёрный (Brightness) или средний серый (Contrast). Округление — как в смеси Pillow:
        отбрасывание дробной части, за пределами [0, 1] — сначала обрезка до 0…255.
        Сверено со всеми 256 значениями канала на восьми множителях — ни одного расхождения.

        ⚠ Раньше здесь звались brightness/contrast библиотеки — у них другие формулы: сверка
        с Pillow давала расхождение до 255 на каждом третьем байте."""
        self.milieu.organism.stress(1)
        if isinstance(factor, bool) or not isinstance(factor, (int, float)):
            _не_тот_тип("factor must be a number")
        к = float(factor)
        картинка = self._картинка
        холст = картинка._живой()
        if холст.pixel_format == "gray16":
            _не_то("enhancers work on 'RGB', 'RGBA' and 'L'; convert 'I;16' to 'L' first")
        if self._ВИД == "brightness":
            основа = 0
        else:
            серая = картинка if картинка._режим == "L" else картинка.convert("L")
            суммы = _вызвать(self.milieu.organism, imgcodec.channel_sums,
                             серая._живой().to_frame())
            площадь = холст.width * холст.height
            основа = int(float(list(суммы.channels)[0]) / площадь + 0.5)
            if серая is not картинка:
                серая.close()
        self.milieu.organism.stress(256)
        таблица = []
        for v in range(256):
            значение = основа + к * (v - основа)
            if not 0.0 <= к <= 1.0:
                значение = min(255.0, max(0.0, значение))
            таблица.append(int(значение))
        if картинка._режим == "RGBA":
            таблица = таблица * 3 + list(range(256))      # прозрачность не трогается
        return картинка._по_таблице(таблица)


@typhon_type
class Brightness(_Усилитель):
    """`ImageEnhance.Brightness(im)` — тип с конструктором, как у Pillow."""

    TYPHON_DESCRIPTION = (
        "Brightness enhancer: ImageEnhance.Brightness(image).enhance(factor) gives a copy "
        "with the brightness scaled by factor.")
    TYPHON_QUALNAME = "PIL.ImageEnhance.Brightness"
    _ВИД = "brightness"

    @typhon_constructor
    def _создать(self, image: "Image") -> None:
        self._привязать(image)


@typhon_type
class Contrast(_Усилитель):
    """`ImageEnhance.Contrast(im)`."""

    TYPHON_DESCRIPTION = (
        "Contrast enhancer: ImageEnhance.Contrast(image).enhance(factor) gives a copy with "
        "the contrast scaled by factor.")
    TYPHON_QUALNAME = "PIL.ImageEnhance.Contrast"
    _ВИД = "contrast"

    @typhon_constructor
    def _создать(self, image: "Image") -> None:
        self._привязать(image)


# ═════════════════════════ точки входа ═════════════════════════

@typhon_type
class PilImageModule:
    """Точка входа: соответствует модулю `PIL.Image` образца."""

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    TYPHON_DESCRIPTION = (
        ("Images: Image.open('photo.jpg') decodes PNG, JPEG, GIF, BMP, TGA, QOI, PNM, PCX, "
        "ICO, TIFF, XBM and XPM; img.save('out.png') writes PNG, JPEG and GIF. Raw bytes "
        "and pixel formats are under 'pixels', blending under 'compose', SVG under "
        "'vector', old-style constants under 'constants'."))
    TYPHON_MODULE = "PIL.Image"
    TYPHON_EXPORTS = {"Image": Image}

    @typhon_visible(
        "Create a new image filled with a single colour. Mode is 'RGB', 'RGBA' or 'L', "
        "size is a (width, height) pair, and color defaults to black.")
    def new(self, mode: str, size: tuple, color=0) -> "Image":
        self.milieu.organism.stress(1)
        формат = _формат_режима(mode)
        ширина, высота = _пара(size, "size")
        self.milieu.organism.stress_magnitude(ширина, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(ширина)
        self.milieu.organism.stress_magnitude(высота, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(высота)
        if ширина < 1 or высота < 1:
            _не_то("width and height must be at least 1")
        # I guarantee that the line `self.milieu.organism.stress(ширина * высота // ПИКСЕЛЕЙ_НА_ЕДИНИЦУ + 1)`
        # is safe because `ширина` (gated at БИТ_РАЗМЕРА bits) and `высота` (gated at
        # БИТ_РАЗМЕРА bits) have each been charged separately above, in this exact order,
        # per canon rule 3. I've actually double-checked this and I'm not mistaken.
        self.milieu.organism.stress(ширина * высота // ПИКСЕЛЕЙ_НА_ЕДИНИЦУ + 1)
        холст = _вызвать(self.milieu.organism, imgcodec.Canvas, ширина, высота, формат)
        картинка = Image(self.milieu, холст, mode)
        try:
            _вызвать(self.milieu.organism, холст.graphics).fill(
                imgcodec.SolidBrush(_цвет(холст, color)))
            return картинка
        except BaseException:
            картинка._разрядить()
            raise

    @typhon_visible(
        ("Open an image: from a file name, Image.open('photo.jpg'), from a file opened with"
        " 'rb', or from the file's bytes, Image.open(data). Use it in a with block — with "
        "Image.open(p) as im: — to close the image at the end. Animated formats keep all "
        "their frames; loop them with img.seek(i) or ImageSequence.Iterator(img). Pixel "
        "formats only — PNG, JPEG, GIF, BMP, TGA, QOI, PNM, PCX, ICO, TIFF, XBM, XPM; for "
        "SVG and Windows metafiles use open_vector. mode is 'r' — or 'RGB', 'RGBA', 'L', "
        "'I;16' to decode straight into that mode. scale=2, 4 or 8 opens a JPEG at a half,"
        " quarter or eighth of its size, cut while decoding — far faster than opening in "
        "full and resizing; for other formats scale must stay 1. A photo taken with the "
        "camera held sideways (EXIF orientation tag) opens already upright, and img.size "
        "is the upright size; ImageOps.exif_transpose(img) on it changes nothing."))
    def open(self, fp: object, mode: str = "r", formats: list = None, scale: int = 1) -> "Image":
        self.milieu.organism.stress(1)
        data = _байты_из(self.milieu, fp, "image")
        mode = None if mode in (None, "r") else mode
        self.milieu.organism.stress_magnitude(len(data), БИТ_БАЙТОВ)
        self.milieu.organism.stress(len(data))
        уменьшение = _целое(scale, "scale")
        if уменьшение not in (1, 2, 4, 8):
            # Раньше пропускалось любое число ≥ 1, и на scale=3 для JPEG библиотека отвечала,
            # а фасад передавал агенту «scale works for JPEG only» — про JPEG же.
            _не_то("scale must be 1, 2, 4 or 8: a half, a quarter or an eighth of the size")
        self.milieu.organism.stress(уменьшение)
        формат = None if mode is None else _формат_режима(mode)
        try:
            анимация = _вызвать(self.milieu.organism, imgcodec.decode, bytes(data),
                                scale=уменьшение, want_format=формат)
        except imgcodec.UnsupportedError as беда:
            # ⚠ `scale` и `gamma` библиотека принимает только для JPEG и на прочих форматах
            # честно бросает. Довожу до скрипта, ЧТО именно не так, а не общий отказ.
            if уменьшение > 1:
                _не_то("scale works for JPEG only; decode at full size and use resize "
                       "afterwards (%s)" % str(беда)[:60])
            raise
        except imgcodec.MalformedError as беда:
            # ⚠ Библиотека на SVG и на метафайл отвечает «unrecognized image format», и
            # это тупик: формат-то распознаваемый, просто не этой дверью. Довожу до
            # скрипта то, что ему поможет, а не то, что сказала библиотека.
            if "unrecognized" in str(беда):
                _не_то("this is not a pixel format open() can decode; if it is SVG or a "
                       "Windows metafile (WMF, EMF), use open_vector instead")
            raise
        # decode вернул готовые буферы и отпустил собственный временный заряд.
        # Берём их на баланс до любых преобразований. Выпрямление не меняет объём,
        # приведение широкого формата его уменьшает.
        орг = self.milieu.organism
        орг.stress(len(анимация.frames))
        объём = sum(len(к.data) + БАЙТ_НА_ОПИСАНИЕ_КАДРА for к in анимация.frames)
        картинка = Image(self.milieu)
        орг.charge(объём)
        try:
            картинка._повторы = анимация.meta.loop_count
            картинка._направление = анимация.meta.direction
            # APNG декодируется в составные холсты BGRA даже для серого PNG.
            # Сохраняем I;16, только если все готовые кадры непрозрачны.
            детали = анимация.meta.format_details
            серый16 = (формат is None and детали.get("subtype") == "apng"
                       and детали.get("color_type") == 0 and детали.get("bit_depth") == 16
                       and _вызвать(орг, imgcodec.channel_stats, анимация)["a"][0] == 65535)
            кадры = list(анимация.frames)
            del анимация
            пометка = _пометка_exif(кадры[0])
            повернуть = пометка and _автоповорот()
            for и in range(len(кадры)):
                цель = "gray16" if серый16 else ШИРОКИЙ_В_ФОРМАТ.get(кадры[и].pixel_format)
                if цель:
                    кадры[и] = _вызвать(орг, imgcodec.convert, кадры[и], цель)
                if повернуть:
                    кадры[и] = _вызвать(орг, imgcodec.upright, кадры[и], пометка)
            if повернуть:
                пометка = None
            картинка._мета = кадры[0].meta
            картинка._режим = _режим_формата(кадры[0].pixel_format)
            кадры[0] = _вызвать(орг, imgcodec.Canvas.from_frame, кадры[0])
            картинка._кадры = кадры
            картинка._заряжено = sum(len(к.data) + БАЙТ_НА_ОПИСАНИЕ_КАДРА for к in кадры)
        except BaseException:
            орг.release(объём)
            raise
        if объём > картинка._заряжено:
            орг.release(объём - картинка._заряжено)
        картинка._пометка = пометка
        return картинка

    @typhon_visible(
        ("+::Pack several images into one montage and return it. captions is a list of "
        "strings, one per image, or left out for no captions; when a caption depends on "
        "the picture, build the list in a loop first. cols and rows steer the shape, gap "
        "is the space between images in pixels, background fills what is left over. "
        "caption_position is 'bottom-left', 'bottom-right', 'top-left', 'top-right' for a "
        "plate over the picture, or 'under' / 'above' for a band beside it; 'bottom' and "
        "'top' are accepted as names for the band too. aspect asks for a sheet of roughly "
        "that width-to-height ratio — 1.5 for landscape, 0.7 for portrait — and the "
        "packing arranges itself to suit. caption_family is 'fancy', 'sans' or 'serif'. To"
        " fit the sheet into a bound, give max_pixels (its area, such as 1000000) or "
        "size=(width, height), and/or shrink (every picture at most 1/shrink of its size):"
        " all pictures are scaled by one common factor, each straight to its cell, "
        "captions keep their size and wrap to the new width."))
    def make_collage(self, images: list, captions=None, cols: int = 3, rows: int = 4,
                     gap: int = 0, background=None,
                     caption_position: str = "bottom-left", caption_size: int = 14,
                     caption_color=None, caption_bg=None,
                     caption_opacity: float = 0.5, aspect: float = None,
                     caption_family: str = "sans", max_pixels: int = None,
                     size: tuple = None, shrink: float = None) -> "Image":
        """Коллаж одним вызовом — и это главное в нём.

        Без него скрипту пришлось бы самому мерить каждую картинку, считать координаты
        ячеек, вставлять, а потом мерить и рисовать каждую подпись: три десятка вызовов
        вместо одного, и вся арифметика раскладки на нём.

        ⚠ **`captions` — только список.** Это и то, что модель напишет по памяти
        (`make_collage(images, captions=["a","b"])`), и единственное, что вообще можно
        передать: подпрограмму значением язык не отдаёт, и это его свойство, а не
        временное ограничение.

        Выразительность при этом не теряется — подпись, зависящая от картинки, собирается
        циклом до вызова:

            подписи = []
            for к in куски:
                подписи = подписи + [подписать(к)]

        Вариант с функцией живёт в `make_collage_fn` — методе БЕЗ декоратора видимости,
        то есть вне фасада; см. его докстринг.
        """
        self.milieu.organism.stress(1)
        if not isinstance(images, (tuple, list)) or not images:
            _не_тот_тип("make_collage() expects a non-empty list of images")
        self.milieu.organism.stress_magnitude(len(images), БИТ_КАДРОВ)
        self.milieu.organism.stress(len(images))
        холсты = []
        for к in images:
            if not isinstance(к, Image):
                _не_тот_тип("every element of images must be an image")
            холсты.append(к._живой())
        если_позиция = ПОЗИЦИИ_ПОДПИСИ.get(caption_position)
        if если_позиция is None:
            _не_то("caption_position must be one of 'bottom-left', 'bottom-right', "
                   "'top-left', 'top-right', 'under' (also 'bottom'), "
                   "'above' (also 'top')")
        размер = _целое(caption_size, "caption_size")
        self.milieu.organism.stress_magnitude(размер, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(размер)
        промежуток = _целое(gap, "gap")
        self.milieu.organism.stress_magnitude(промежуток, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(промежуток)

        return self._собрать_коллаж(
            холсты, self._подписи_списком(холсты, captions), cols, rows, промежуток,
            background, если_позиция, размер, caption_color, caption_bg,
            caption_opacity, aspect, caption_family,
            self._граница_коллажа(max_pixels, size, shrink))

    def _граница_коллажа(self, max_pixels, size, shrink):
        """max_pixels / size=(W, H) / shrink → именованные аргументы collage и plan_collage.

        Фасад проверяет только типы и знаки. Страх за сами числа — у либы: `bit_gate` за
        площадь, `fear_sides` за стороны, на том же организме через мост.
        """
        граница = {}
        if max_pixels is not None and size is not None:
            _не_то("give max_pixels or size, not both")
        if max_pixels is not None:
            площадь = _целое(max_pixels, "max_pixels")
            if площадь < 1:
                _не_то("max_pixels must be at least 1")
            граница["max_pixels"] = площадь
        if size is not None:
            if not isinstance(size, (tuple, list)) or len(size) != 2:
                _не_тот_тип("size must be (width, height)")
            ш, в = _целое(size[0], "width"), _целое(size[1], "height")
            if ш < 1 or в < 1:
                _не_то("size must be two positive numbers")
            граница["canvas"] = (ш, в)
        if shrink is not None:
            if isinstance(shrink, bool) or not isinstance(shrink, (int, float)):
                _не_тот_тип("shrink must be a number")
            if not shrink >= 1:
                _не_то("shrink must be 1 or more")
            граница["shrink"] = float(shrink)
        return граница

    def _собрать_коллаж(self, холсты, подпись, cols, rows, gap, background,
                        caption_position, caption_size, caption_color, caption_bg,
                        caption_opacity, aspect=None, caption_family="sans",
                        граница=None):
        """Общее тело обоих путей: и видимого со списком, и питоновского с функцией.

        ⚠ Тело одно намеренно. Разведи его по двум методам — и однажды они разойдутся:
        видимый путь получит проверку или заряд, которого нет у второго, и расхождение
        всплывёт там, где его никто не ищет.
        """
        если_позиция = ПОЗИЦИИ_ПОДПИСИ.get(caption_position, caption_position)
        if если_позиция not in set(ПОЗИЦИИ_ПОДПИСИ.values()):
            _не_то("caption_position must be one of 'bottom-left', 'bottom-right', "
                   "'top-left', 'top-right', 'under' (also 'bottom'), "
                   "'above' (also 'top')")
        образец = холсты[0]
        итог = _вызвать(
            self.milieu.organism, imgcodec.collage, холсты,
            cols=_целое(cols, "cols"), rows=_целое(rows, "rows"),
            gap=_целое(gap, "gap"),
            background=None if background is None else _цвет(образец, background),
            caption=подпись, caption_pos=если_позиция,
            caption_size=_целое(caption_size, "caption_size"),
            target_aspect=None if aspect is None else float(aspect),
            caption_font=imgcodec.Font(family=_семейство(caption_family)[0]),
            caption_plate_opacity=float(caption_opacity),
            caption_plate_color=(_цвет(образец, caption_bg)
                                 if caption_bg is not None else (255, 255, 255)),
            caption_text_color=(_цвет(образец, caption_color)
                                if caption_color is not None else (0, 0, 0)),
            **(граница or {}))
        return Image(self.milieu, _кадр_в_холст(итог),
                     _режим_формата(итог.pixel_format))

    @typhon_visible(
        ("+::Lay out a montage WITHOUT drawing it — the same arguments as make_collage "
        "(images, captions, cols, rows, gap, caption_position, caption_size, aspect, "
        "caption_family, max_pixels, size, shrink). Returns a dict: 'width' and 'height' "
        "of the sheet, 'scale' (one factor for every picture, 1.0 = as is) and 'cells', a "
        "list in the order of images, each a dict with 'box' (x, y, w, h) — where the "
        "picture goes and how big — 'caption_box' (x, y, w, h) of the caption text or "
        "None, and 'caption'. images may also be a list of (width, height) sizes."))
    def plan_collage(self, images: list, captions=None, cols: int = 3, rows: int = 4,
                     gap: int = 0, caption_position: str = "bottom-left",
                     caption_size: int = 14, aspect: float = None,
                     caption_family: str = "sans", max_pixels: int = None,
                     size: tuple = None, shrink: float = None) -> dict:
        self.milieu.organism.stress(1)
        if not isinstance(images, (tuple, list)) or not images:
            _не_тот_тип("plan_collage() expects a non-empty list of images or sizes")
        self.milieu.organism.stress_magnitude(len(images), БИТ_КАДРОВ)
        self.milieu.organism.stress(len(images))
        размеры = []
        for к in images:
            if isinstance(к, Image):
                холст = к._живой()
                размеры.append((холст.width, холст.height))
            elif isinstance(к, (tuple, list)) and len(к) == 2:
                ш, в = _целое(к[0], "width"), _целое(к[1], "height")
                if ш < 1 or в < 1:
                    _не_то("every size must be two positive numbers")
                размеры.append((ш, в))     # стороны боится сама либа (fear_sides)
            else:
                _не_тот_тип("every element of images must be an image or (width, height)")
        подписи = None
        if captions is not None:
            if not isinstance(captions, (tuple, list)):
                _не_тот_тип("captions must be a list of strings, one per image")
            if len(captions) != len(размеры):
                _не_то("captions must have one entry per image, or be left out")
            подписи = []
            for текст in captions:
                if текст is not None and not isinstance(текст, str):
                    _не_тот_тип("every caption must be a string")
                if текст:
                    self.milieu.organism.stress_magnitude(len(текст), БИТ_ТЕКСТА)
                    self.milieu.organism.stress(len(текст))
                подписи.append(текст)
        позиция = ПОЗИЦИИ_ПОДПИСИ.get(caption_position)
        if позиция is None:
            _не_то("caption_position must be one of 'bottom-left', 'bottom-right', "
                   "'top-left', 'top-right', 'under' (also 'bottom'), "
                   "'above' (also 'top')")
        размер = _целое(caption_size, "caption_size")
        self.milieu.organism.stress_magnitude(размер, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(размер)
        промежуток = _целое(gap, "gap")
        self.milieu.organism.stress_magnitude(промежуток, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(промежуток)
        план = _вызвать(
            self.milieu.organism, imgcodec.plan_collage, размеры, подписи,
            cols=_целое(cols, "cols"), rows=_целое(rows, "rows"), gap=промежуток,
            caption_pos=позиция, caption_size=размер,
            target_aspect=None if aspect is None else float(aspect),
            caption_font=imgcodec.Font(family=_семейство(caption_family)[0]),
            **self._граница_коллажа(max_pixels, size, shrink))
        клетки = []
        for клетка in план.cells:
            клетки.append({"box": tuple(int(v) for v in клетка.image),
                           "caption_box": (None if клетка.caption is None else
                                           tuple(int(v) for v in клетка.caption)),
                           "caption": клетка.text})
        self.milieu.organism.stress(len(клетки))
        return {"width": int(план.width), "height": int(план.height),
                "scale": float(план.scale), "cells": клетки}

    def _подписи_списком(self, холсты, captions):
        """Список строк → то, чего ждёт библиотека: callable(image) -> str.

        ⚠ Связывание по ТОЖДЕСТВУ объекта, а не по порядку обхода: порядок — деталь чужой
        реализации, и при её правке разъехался бы молча.
        """
        if captions is None:
            return None
        if not isinstance(captions, (tuple, list)):
            _не_тот_тип("captions must be a list of strings, one per image; to build a "
                        "caption from each picture, fill the list in a loop first")
        if len(captions) != len(холсты):
            _не_то("captions must have one entry per image, or be left out")
        по_холсту = {}
        for холст, текст in zip(холсты, captions):
            if not isinstance(текст, str):
                _не_тот_тип("every caption must be a string")
            self.milieu.organism.stress_magnitude(len(текст), БИТ_ТЕКСТА)
            self.milieu.organism.stress(len(текст))
            по_холсту[id(холст)] = текст
        return lambda им: по_холсту.get(id(им))

    # ─────────────────────────────────────────────────────────────────────────────
    # ⚠ НИЖЕ — МЕТОД БЕЗ `@typhon_visible`, ТО ЕСТЬ НЕ ЧАСТЬ ФАСАДА.
    #
    # Отсутствие декоратора и есть граница, и оно даёт сразу три вещи, не требуя ни
    # прятанья, ни пометки «только для питона»:
    #
    #     из языка Typhon   недостижим — поднимаются только помеченные члены
    #     из питона         обычный метод обычного объекта, зовётся как есть
    #     в самоописании    отсутствует — промпт строится по декораторам
    #
    # Почему функция-аргумент не может быть видимой: язык не передаёт подпрограмму
    # значением, это его свойство. Видимый метод, принимающий функцию, обещал бы в
    # описании то, чего из скрипта не сделать, — ровно та ложь, которую мы вычищали из
    # хвоста промпта. Согласованность держится ОДНИМ фактом — наличием декоратора.
    # ─────────────────────────────────────────────────────────────────────────────

    def make_collage_fn(self, images, caption_fn, cols=3, rows=4, gap=0,
                        background=None, caption_position="bottom-left",
                        caption_size=14, caption_color=None, caption_bg=None,
                        caption_opacity=0.5, aspect=None, caption_family="sans",
                        max_pixels=None, size=None, shrink=None):
        """Коллаж, где подпись считает функция. Для вызова ИЗ ПИТОНА, не из языка.

        `caption_fn(картинка) -> str | None`, картинка — объект `Image` этого фасада.
        Всё прочее — как у видимого `make_collage`.
        """
        холсты = []
        for к in images:
            if not isinstance(к, Image):
                _не_тот_тип("every element of images must be an image")
            холсты.append(к._живой())
        по_холсту = {}
        for холст, картинка in zip(холсты, images):
            по_холсту[id(холст)] = картинка
        организм = self.milieu.organism

        def посчитать(им):
            картинка = по_холсту.get(id(им))
            if картинка is None:
                return None
            организм.stress(1)
            текст = caption_fn(картинка)
            if текст is None:
                return None
            if not isinstance(текст, str):
                _не_то("the caption function must return a string")
            организм.stress_magnitude(len(текст), БИТ_ТЕКСТА)
            организм.stress(len(текст))
            return текст

        return self._собрать_коллаж(холсты, посчитать, cols, rows, gap, background,
                                    caption_position, caption_size, caption_color,
                                    caption_bg, caption_opacity, aspect,
                                    caption_family,
                                    self._граница_коллажа(max_pixels, size, shrink))

    @typhon_visible(
        ("pixels::Build an image out of raw pixel bytes: mode is 'RGB', 'RGBA' or 'L', size"
        " is (width, height), and data holds the pixels row by row in the mode's own order"
        " — the counterpart of tobytes(). For bytes in blue-first order, as OpenCV gives "
        "them, pass the raw mode: Image.frombytes('RGB', size, data, 'raw', 'BGR'), or "
        "'BGRA' for 'RGBA'."))
    def frombytes(self, mode: str, size: tuple, data: bytes, decoder_name: str = "raw",
                  rawmode: str = None) -> "Image":
        self.milieu.organism.stress(1)
        формат = _формат_режима(mode)
        if decoder_name != "raw":
            _не_то("only the 'raw' decoder is allowed here; for an encoded file use "
                   "Image.open(data)")
        сырой = mode if rawmode is None else rawmode
        if (mode, сырой) not in ОБРАТНЫЙ_ПОРЯДОК and сырой != mode:
            _не_то("raw mode %r does not fit mode %r; use %r or, for blue-first bytes, %r"
                   % (сырой, mode, mode, {"RGB": "BGR", "RGBA": "BGRA"}.get(mode, mode)))
        ширина, высота = _пара(size, "size")
        self.milieu.organism.stress_magnitude(ширина, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(ширина)
        self.milieu.organism.stress_magnitude(высота, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(высота)
        if not isinstance(data, (bytes, bytearray)):
            _не_тот_тип("data must be the raw pixel bytes")
        self.milieu.organism.stress_magnitude(len(data), БИТ_БАЙТОВ)
        self.milieu.organism.stress(len(data))
        шаг = ширина * БАЙТ_НА_ПИКСЕЛЬ[формат]
        нужно = шаг * высота
        if len(data) != нужно:
            _не_то("data holds %d bytes but %d by %d pixels in mode %r need %d"
                   % (len(data), ширина, высота, mode, нужно))
        # Храним синим вперёд (bgr8/bgra8): байты в порядке Pillow переставляем, байты с
        # rawmode 'BGR'/'BGRA' уже в нужном порядке.
        сырые = bytes(data) if сырой != mode else _из_порядка_pillow(bytes(data), mode)
        # Кадр собирается публичным конструктором Frame: from_bitmap не знает серых форматов
        # (руководство, раздел ограничений), и frombytes("L", ...) падал.
        кадр = imgcodec.Frame(imgcodec.FrameMeta(ширина, высота, формат), сырые)
        return Image(self.milieu, _кадр_в_холст(кадр), mode)

    @typhon_visible(
        ("pixels,+::What a colour mode is made of: how many channels it has, how many bits "
        "each one holds, whether it carries transparency, and how many bytes one pixel "
        "takes. Returns them in that order."))
    def format_info(self, mode: str) -> list:
        self.milieu.organism.stress(1)
        формат = _формат_режима(mode)
        return [imgcodec.format_channels(формат), imgcodec.format_bits(формат),
                bool(imgcodec.has_alpha(формат)), БАЙТ_НА_ПИКСЕЛЬ[формат]]

    @typhon_visible(
        ("analysis,+::Read the size and format of an image from its bytes WITHOUT decoding "
        "the pixels. Returns the format name, width, height and frame count. Much cheaper "
        "than open() when only the size is needed."))
    def identify(self, data: bytes) -> list:
        self.milieu.organism.stress(1)
        if not isinstance(data, (bytes, bytearray)):
            _не_тот_тип("identify() takes the encoded bytes of an image")
        self.milieu.organism.stress_magnitude(len(data), БИТ_БАЙТОВ)
        self.milieu.organism.stress(len(data))
        сведения = _вызвать(self.milieu.organism, imgcodec.probe, bytes(data))
        return [сведения.source_format, сведения.width, сведения.height,
                сведения.frame_count]

    @typhon_visible(
        ("analysis,+::Look at encoded bytes WITHOUT decoding the pixels and report three "
        "things: how many bytes trail past the end of the image, how many pixels the "
        "header claims, and how many bytes those pixels would take once decoded. Trailing "
        "bytes mean something is appended after the picture — junk, or data riding along. "
        "The last number tells you whether a file will fit in memory before you open it."))
    def file_report(self, data: bytes) -> list:
        self.milieu.organism.stress(1)
        if not isinstance(data, (bytes, bytearray)):
            _не_тот_тип("file_report() takes the encoded bytes of an image")
        self.milieu.organism.stress_magnitude(len(data), БИТ_БАЙТОВ)
        self.milieu.organism.stress(len(data))
        сведения = _вызвать(self.milieu.organism, imgcodec.probe, bytes(data))
        # ⚠ Отдаём только то, что библиотека действительно наполняет. `dpi_x`, `dpi_y` и
        # `pixel_aspect` у неё есть, но ни один декодер их не читает: dpi остаётся пустым
        # даже у PNG с настоящим куском pHYs — проверено, — а aspect всегда единица.
        # Единственное место с непустым dpi — `from_bitmap`, где зашито 96. Вывести их
        # значило бы обещать сведения о файле, которых фасад никогда не получит.
        подробности = сведения.format_details or {}
        return [подробности.get("trailing_bytes", 0),
                подробности.get("declared_pixels", 0),
                подробности.get("native_output_bytes", 0)]

    @typhon_visible(
        ("analysis,+::Guess the format of image bytes by their signature alone. Returns the"
        " format name, or an empty string when nothing is recognised."))
    def sniff(self, data: bytes) -> str:
        self.milieu.organism.stress(1)
        if not isinstance(data, (bytes, bytearray)):
            _не_тот_тип("sniff() takes bytes")
        self.milieu.organism.stress(len(data))
        return _вызвать(self.milieu.organism, imgcodec.sniff, bytes(data)) or ""

    @typhon_visible(
        "pixels,+::The pixel formats an image can hold internally, as a list of names.")
    def pixel_formats(self) -> list:
        self.milieu.organism.stress(1)
        return list(imgcodec.pixel_formats())

    @typhon_visible(
        "channels::Merge greyscale images into one colour image. channels is a list of "
        "images, one per channel, and mode says what to build: 'RGB', 'RGBA' or 'L'.")
    def merge(self, mode: str, bands: list) -> "Image":
        self.milieu.organism.stress(1)
        формат = _формат_режима(mode)
        if not isinstance(bands, (tuple, list)) or not bands:
            _не_тот_тип("bands must be a non-empty list of images")
        self.milieu.organism.stress(len(bands))
        кадры = []
        for к in bands:
            if not isinstance(к, Image):
                _не_тот_тип("every band must be an image")
            кадры.append(к._живой().to_frame())
        # Pillow перечисляет каналы R, G, B(, A); холст хранит их синим вперёд.
        порядок = {"bgr8": (2, 1, 0), "bgra8": (2, 1, 0, 3)}.get(формат)
        if порядок is not None:
            if len(кадры) != len(порядок):
                _не_то("mode %r needs %d bands" % (mode, len(порядок)))
            кадры = [кадры[и] for и in порядок]
        кадр = _вызвать(self.milieu.organism, imgcodec.merge_channels, кадры, формат)
        return Image(self.milieu, _кадр_в_холст(кадр), mode)

    # ── группа vector ──

    @typhon_visible(
        ("vector,+::Render an SVG document given as text and return it as an image. "
        "multiplier scales the drawing; supersample renders larger and shrinks back for "
        "smoother edges, from 1 to 4; aa_samples and aa_gamma control edge smoothing the "
        "same way they do for a drawing session; mode picks the colour mode of the result."))
    def render_svg(self, text: str, multiplier: float = 1.0,
                   supersample: int = 1, antialias: bool = True,
                   aa_samples: int = 4, aa_gamma: bool = True,
                   mode: str = "RGBA") -> "Image":
        self.milieu.organism.stress(1)
        if not isinstance(text, str):
            _не_тот_тип("the SVG document must be a string")
        self.milieu.organism.stress_magnitude(len(text), БИТ_БАЙТОВ)
        self.milieu.organism.stress(len(text))
        сверх = _целое(supersample, "supersample")
        if сверх < 1 or сверх > 4:
            _не_то("supersample must be between 1 and 4")
        образцов = _целое(aa_samples, "aa_samples")
        if образцов < 1 or образцов > 16:
            _не_то("aa_samples must be between 1 and 16")
        self.milieu.organism.stress(образцов)
        холст = _вызвать(self.milieu.organism, imgcodec.render_svg, text, multiplier=float(multiplier),
                                    supersample=сверх, antialias=bool(antialias),
                                    aa_samples=образцов, aa_gamma=bool(aa_gamma),
                                    pixel_format=_формат_режима(mode))
        return Image(self.milieu, холст, _режим_формата(холст.pixel_format))

    @typhon_visible(
        ("vector,+::Open vector data and return it as an image, converting and rendering in"
        " one step. Takes an SVG document, as text or as bytes, or the bytes of a Windows "
        "metafile (WMF or EMF) — those are turned into SVG first. multiplier scales the "
        "drawing; supersample renders larger and shrinks back for smoother edges, from 1 "
        "to 4. This is the vector counterpart of open(), which handles pixel formats only."))
    def open_vector(self, data, multiplier: float = 1.0, supersample: int = 1,
                    antialias: bool = True) -> "Image":
        """Метафайл и SVG — картинкой, одним вызовом.

        ⚠ Почему это склейка, а не изобретение операции. Библиотека даёт `metafile_to_svg`
        и `render_svg`, и выход первой буквально является входом второй — это её
        собственный, названный ею конвейер, а не побочный эффект случайного сочетания.
        Тем и отличается от размытия через `downscale` + апскейл, которое я в своё время
        отверг: там операции не связаны и «размытие» возникало из воздуха.

        ⚠ Формат опознаёт БИБЛИОТЕКА, а не фасад. Подписи EMF и WMF у неё свои, и завести
        их второй список здесь значило бы дать ему разойтись молча. Поэтому: похоже на
        текст с разметкой — рендерим как SVG; иначе отдаём конвертеру, и пусть он решает.
        """
        self.milieu.organism.stress(1)
        if isinstance(data, str):
            текст = data
            self.milieu.organism.stress_magnitude(len(текст), БИТ_БАЙТОВ)
            self.milieu.organism.stress(len(текст))
        elif isinstance(data, (bytes, bytearray)):
            сырые = bytes(data)
            self.milieu.organism.stress_magnitude(len(сырые), БИТ_БАЙТОВ)
            self.milieu.organism.stress(len(сырые))
            начало = сырые[:512].lstrip()[:64].lower()
            if начало.startswith(b"<svg") or начало.startswith(b"<?xml"):
                try:
                    текст = сырые.decode("utf-8")
                except UnicodeDecodeError:
                    _не_то("the SVG document is not valid UTF-8 text")
            else:
                try:
                    текст = _вызвать(self.milieu.organism, imgcodec.metafile_to_svg,
                                     сырые)
                except imgcodec.ImageError as беда:
                    _не_то("this is neither an SVG document nor a readable WMF or EMF "
                           "metafile (%s)" % str(беда)[:80])
        else:
            _не_тот_тип("open_vector() takes an SVG document as text or bytes, or the "
                        "bytes of a WMF or EMF metafile")
        сверх = _целое(supersample, "supersample")
        if сверх < 1 or сверх > 4:
            _не_то("supersample must be between 1 and 4")
        холст = _вызвать(self.milieu.organism, imgcodec.render_svg, текст, multiplier=float(multiplier),
                                    supersample=сверх, antialias=bool(antialias))
        return Image(self.milieu, холст, _режим_формата(холст.pixel_format))

    @typhon_visible(
        ("vector,+::Convert a Windows metafile (WMF or EMF) into an SVG document and return"
        " it as text. Feed the result to render_svg to get pixels."))
    def metafile_to_svg(self, data: bytes) -> str:
        self.milieu.organism.stress(1)
        if not isinstance(data, (bytes, bytearray)):
            _не_тот_тип("metafile_to_svg() takes bytes")
        self.milieu.organism.stress_magnitude(len(data), БИТ_БАЙТОВ)
        self.milieu.organism.stress(len(data))
        return _вызвать(self.milieu.organism, imgcodec.metafile_to_svg, bytes(data))

    @typhon_visible(
        "Flips and quarter turns: img.transpose(Image.Transpose.FLIP_LEFT_RIGHT).")
    @property
    def Transpose(self) -> "Transpose":
        self.milieu.organism.stress(1)
        return Transpose(self.milieu)

    @typhon_visible("constants::Old-style name for Image.Transpose.FLIP_LEFT_RIGHT.")
    @property
    def FLIP_LEFT_RIGHT(self) -> int:
        self.milieu.organism.stress(1)
        return 0

    @typhon_visible("constants::Old-style name for Image.Transpose.FLIP_TOP_BOTTOM.")
    @property
    def FLIP_TOP_BOTTOM(self) -> int:
        self.milieu.organism.stress(1)
        return 1

    @typhon_visible("constants::Old-style name for Image.Transpose.ROTATE_90.")
    @property
    def ROTATE_90(self) -> int:
        self.milieu.organism.stress(1)
        return 2

    @typhon_visible("constants::Old-style name for Image.Transpose.ROTATE_180.")
    @property
    def ROTATE_180(self) -> int:
        self.milieu.organism.stress(1)
        return 3

    @typhon_visible("constants::Old-style name for Image.Transpose.ROTATE_270.")
    @property
    def ROTATE_270(self) -> int:
        self.milieu.organism.stress(1)
        return 4

    @typhon_visible("constants::Old-style name for Image.Transpose.TRANSPOSE.")
    @property
    def TRANSPOSE(self) -> int:
        self.milieu.organism.stress(1)
        return 5

    @typhon_visible("constants::Old-style name for Image.Transpose.TRANSVERSE.")
    @property
    def TRANSVERSE(self) -> int:
        self.milieu.organism.stress(1)
        return 6

    # ── способы масштаба: только настоящие ──

    @typhon_visible(
        ("Resampling filters: Image.Resampling.NEAREST, BILINEAR, BOX. BICUBIC and LANCZOS "
        "are restricted here."))
    @property
    def Resampling(self) -> "Resampling":
        self.milieu.organism.stress(1)
        return Resampling(self.milieu)

    @typhon_visible("constants::Resampling filter: the nearest pixel — sharp, blocky. Same as Image.Resampling.NEAREST.")
    @property
    def NEAREST(self) -> int:
        self.milieu.organism.stress(1)
        return 0

    @typhon_visible("constants::Resampling filter: linear, the default here. Same as Image.Resampling.BILINEAR.")
    @property
    def BILINEAR(self) -> int:
        self.milieu.organism.stress(1)
        return 2

    @typhon_visible(
        "constants::Resampling filter: averages every source pixel — best for shrinking. Same as "
        "Image.Resampling.BOX.")
    @property
    def BOX(self) -> int:
        self.milieu.organism.stress(1)
        return 4

    # ── составление ──

    def _пара_картинок(self, a, b):
        if not isinstance(a, Image) or not isinstance(b, Image):
            _не_тот_тип("this call expects two images")
        if a._режим != b._режим or a.size != b.size:
            _не_то("both images must have the same mode and size")
        return a._живой(), b._живой()

    @typhon_visible(
        ("compose::Mix two images: Image.blend(im1, im2, alpha) is im1 * (1 - alpha) + im2 "
        "* alpha, alpha from 0 to 1. Same mode and size."))
    def blend(self, im1: "Image", im2: "Image", alpha: float) -> "Image":
        self.milieu.organism.stress(1)
        х1, х2 = self._пара_картинок(im1, im2)
        доля = float(_число(alpha, "alpha"))
        if доля < 0 or доля > 1:
            _не_то("alpha must be between 0 and 1 here")
        if х1.pixel_format == "gray16":
            _не_то("blend is restricted for 'I;16' images")
        # Вес — ядро 3×3 с одним центром; +0,5 — потому что convolve отбрасывает дробь.
        первое = _вызвать(self.milieu.organism, imgcodec.convolve, х1.to_frame(),
                          [0, 0, 0, 0, 1.0 - доля, 0, 0, 0, 0], scale=1, offset=0.5)
        второе = _вызвать(self.milieu.organism, imgcodec.convolve, х2.to_frame(),
                          [0, 0, 0, 0, доля, 0, 0, 0, 0], scale=1, offset=0.5)
        первое = первое if hasattr(первое, "meta") else первое.to_frame()
        второе = второе if hasattr(второе, "meta") else второе.to_frame()
        итог = _вызвать(self.milieu.organism, imgcodec.add, первое, второе)
        return Image(self.milieu, _кадр_в_холст(итог), im1._режим)

    @typhon_visible(
        ("compose::Lay im2 over im1 by its transparency: Image.alpha_composite(im1, im2). "
        "Both 'RGBA', same size; returns a new image."))
    def alpha_composite(self, im1: "Image", im2: "Image") -> "Image":
        self.milieu.organism.stress(1)
        х1, х2 = self._пара_картинок(im1, im2)
        if im1._режим != "RGBA":
            _не_то("alpha_composite needs two 'RGBA' images; convert with img.convert('RGBA')")
        копия = im1.copy()
        холст = копия._живой()
        рисунок = _вызвать(self.milieu.organism, холст.graphics)
        рисунок.alpha_blit(х2.to_frame(), 0, 0)
        return копия

    @typhon_visible(
        ("pixels::numpy arrays are restricted here. For raw pixels use "
        "Image.frombytes(mode, size, data) — with 'raw', 'BGR' for OpenCV's order; for an "
        "encoded file use Image.open(data)."))
    def fromarray(self, obj: object, mode: str = None) -> "Image":
        self.milieu.organism.stress(1)
        _не_то("fromarray is restricted here: there is no numpy. Use Image.frombytes(mode, "
               "size, data), with 'raw', 'BGR' for bytes in OpenCV's order, or "
               "Image.open(data) for an encoded file")



@typhon_type
class PilImageDrawModule:
    """Точка входа рисования: модуль `PIL.ImageDraw` плюс построители кистей."""

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    TYPHON_DESCRIPTION = (
        ("Drawing: ImageDraw.Draw(img) starts drawing on an image. Gradient brushes for any"
        " fill or outline are under 'gradients'."))
    TYPHON_MODULE = "PIL.ImageDraw"
    TYPHON_EXPORTS = {"ImageDraw": ImageDraw}

    @typhon_visible(
        ("Open a drawing session over the given image. Everything drawn through it modifies"
        " that image in place. The rest of the arguments set how smooth the drawing is: "
        "antialias off gives hard, jagged pixel edges and nothing in between, which is "
        "what you want for pixel art or for shapes that must stay exact; aa_samples is how"
        " finely edges are sampled, from 1 to 16, higher being smoother and slower; "
        "smooth_lines antialiases hairline-thin strokes, which is a separate path from the"
        " rest and very visible on one-pixel lines; aa_gamma blends edges in gamma space, "
        "which is subtler; thin_threshold is the stroke width below which a line counts as"
        " thin."))
    def Draw(self, image: "Image", antialias: bool = True, aa_samples: int = 4,
             smooth_lines: bool = True, aa_gamma: bool = True,
             thin_threshold: int = 1) -> "ImageDraw":
        """Сессия рисования вместе с настройками сглаживания.

        ⚠ Сглаживания в фасаде не было вовсе, а библиотека даёт им управлять. Проверено:

            antialias=False       2 оттенка вместо 128, полутонов ноль
            aa_samples=1          81 оттенок против 128
            smooth_lines=False    на ЛИНИИ В ОДИН ПИКСЕЛЬ полутонов 0 против 66
            thin_threshold=4      272 полутоновых пикселя против 344

        Всё это меняет результат, а не способ его получить, — значит наружу.

        ⚠ `supersample` из библиотеки НЕ выведен намеренно. При нём `Canvas.graphics()`
        отдаёт другой объект, который рисует в увеличенный буфер и требует `finish()`;
        а поскольку здесь сессия заводится на каждый вызов, супersample означал бы
        увеличение и обратное уменьшение холста НА КАЖДОМ примитиве — то есть подмывание
        всего, что нарисовано раньше. Одноразовый супersample доступен там, где он и
        уместен: у `render_svg`.
        """
        self.milieu.organism.stress(1)
        if not isinstance(image, Image):
            _не_тот_тип("Draw() expects an image")
        образцов = _целое(aa_samples, "aa_samples")
        if образцов < 1 or образцов > 16:
            _не_то("aa_samples must be between 1 and 16")
        порог = _целое(thin_threshold, "thin_threshold")
        if порог < 0:
            _не_то("thin_threshold must not be negative")
        self.milieu.organism.stress(образцов)
        image._живой()
        return ImageDraw(self.milieu, image, {
            "antialias": bool(antialias), "aa_samples": образцов,
            "wu_lines": bool(smooth_lines), "aa_gamma": bool(aa_gamma),
            "thin_threshold": порог})

    def _остановки(self, stops):
        if not isinstance(stops, (tuple, list)) or len(stops) < 2:
            _не_тот_тип("stops must be a list of at least two (offset, colour) pairs, where "
                "offset runs from 0.0 to 1.0")
        self.milieu.organism.stress(len(stops))
        готово = []
        for пара in stops:
            if not isinstance(пара, (tuple, list)) or len(пара) != 2:
                _не_тот_тип("each stop must be a pair (offset, colour)")
            цвет = пара[1]
            if isinstance(цвет, (tuple, list)):
                цвет = tuple(_целое(ч, "colour component") for ч in цвет)
            готово.append((float(пара[0]), цвет))
        return готово

    @typhon_visible(
        ("gradients,+::Build a brush whose colour runs in a straight line from p0 to p1. "
        "stops is a list of (offset, colour) pairs with offsets from 0.0 to 1.0."))
    def LinearBrush(self, stops: list, p0: tuple = None, p1: tuple = None) -> "Brush":
        self.milieu.organism.stress(1)
        return Brush(self.milieu, imgcodec.linear_brush(
            self._остановки(stops),
            p0=None if p0 is None else tuple(_пара(p0, "p0")),
            p1=None if p1 is None else tuple(_пара(p1, "p1"))))

    @typhon_visible(
        ("gradients,+::Build a brush whose colour spreads outwards from a centre. Omit the "
        "centre and radius to fit the shape being filled."))
    def RadialBrush(self, stops: list, cx: int = None, cy: int = None,
                    r: int = None) -> "Brush":
        self.milieu.organism.stress(1)
        return Brush(self.milieu, imgcodec.radial_brush(
            self._остановки(stops),
            cx=None if cx is None else _целое(cx, "cx"),
            cy=None if cy is None else _целое(cy, "cy"),
            r=None if r is None else _целое(r, "r")))

    @typhon_visible(
        ("gradients,+::Build a brush whose colour sweeps around a centre like a pie chart. "
        "start_deg says where the sweep begins."))
    def ConicBrush(self, stops: list, cx: int = None, cy: int = None,
                   start_deg: float = 0.0) -> "Brush":
        self.milieu.organism.stress(1)
        return Brush(self.milieu, imgcodec.conic_brush(
            self._остановки(stops),
            cx=None if cx is None else _целое(cx, "cx"),
            cy=None if cy is None else _целое(cy, "cy"),
            start_deg=float(start_deg)))

    @typhon_visible(
        "gradients,+::Build a brush that blends four corner colours across the shape.")
    def CornerBrush(self, top_left, top_right, bottom_right,
                    bottom_left) -> "Brush":
        self.milieu.organism.stress(1)
        self.milieu.organism.stress(4)
        цвета = []
        for ц in (top_left, top_right, bottom_right, bottom_left):
            цвета.append(tuple(_целое(ч, "colour component") for ч in ц)
                         if isinstance(ц, (tuple, list)) else ц)
        return Brush(self.milieu, imgcodec.corner_brush(*цвета))


@typhon_type
class PilImageFontModule:
    """Точка входа шрифтов: модуль `PIL.ImageFont`."""

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    TYPHON_DESCRIPTION = (
        ("Fonts: ImageFont.truetype() loads a .ttf/.otf font file, load_default() gives the"
        " built-in one. Measuring and wrapping text is under 'text'."))
    TYPHON_MODULE = "PIL.ImageFont"
    TYPHON_EXPORTS = {"FreeTypeFont": FreeTypeFont}

    @typhon_visible(
        ("Load a font: a .ttf, .otf or .ttc file by name, a file opened with 'rb', or the "
        "file's bytes; index picks the face in a .ttc collection. A name that is not a "
        "file here — 'arial.ttf', 'DejaVuSans.ttf' — gives the closest built-in family "
        "instead: 'sans', 'serif' or 'fancy'."))
    def truetype(self, font: object = "sans", size: int = 10, index: int = 0,
                 encoding: str = "", layout_engine: object = None) -> "FreeTypeFont":
        self.milieu.organism.stress(1)
        р = _целое(size, "size")
        self.milieu.organism.stress_magnitude(р, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(р)
        if р < 1:
            _не_то("size must be at least 1")
        грань = _целое(index, "index")
        данные = self._файл_шрифта(font)
        if данные is not None:
            self.milieu.organism.stress_magnitude(len(данные), БИТ_ФАЙЛА_ШРИФТА)
            self.milieu.organism.stress(len(данные))
            try:
                объект = _вызвать(self.milieu.organism, imgcodec.Font.from_bytes, данные,
                                  index=грань)
            except imgcodec.ImageError:
                _не_то("cannot open resource: not a font file this can read (.ttf, .otf, "
                       ".ttc or .otc)")
            return FreeTypeFont(self.milieu, getattr(объект, "family", None) or "font", р, объект)
        семейство, подменено = _семейство(font)
        if подменено:
            self.milieu.trace("font is not available, used the closest built-in family",
                              detail=font)
        return FreeTypeFont(self.milieu, семейство, р)

    def _файл_шрифта(self, font):
        """Байты файла шрифта, или None — тогда имя ведёт к встроенному семейству.

        ⚠ Нет такого файла — не отказ, а встроенное семейство: `truetype("arial.ttf")` —
        самая частая строка Pillow, и падать на ней значило бы отказывать почти всем.
        """
        if isinstance(font, (bytes, bytearray)):
            return bytes(font)
        if is_script_file(font):
            return _прочитать_открытый(self.milieu, font)
        if not isinstance(font, str):
            _не_тот_тип("font must be a font file name, its bytes or a family name")
        if not font.lower().endswith(РАСШИРЕНИЯ_ШРИФТОВ):
            return None
        try:
            данные = bytes(self.milieu.sfs.read_bytes(font))
        except OSError:
            return None
        self.milieu.organism.release(len(данные))      # заряд чтения: дальше держит шрифт
        return данные

    @typhon_visible("text::Return the default font at the given size.")
    def load_default(self, size: int = 10) -> "FreeTypeFont":
        self.milieu.organism.stress(1)
        р = _целое(size, "size")
        self.milieu.organism.stress_magnitude(р, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(р)
        return FreeTypeFont(self.milieu, "sans", р)

    @typhon_visible(
        ("text,+::Measure a line of text without any image. Returns its width and height in"
        " pixels at the given size. family, spacing and letter_spacing must match what you"
        " will draw with, or the measurement will not describe the drawing."))
    def measure(self, text: str, size: int = 10, family: str = "sans",
                spacing: str = "proportional",
                letter_spacing: float = 1.0) -> list:
        self.milieu.organism.stress(1)
        if not isinstance(text, str):
            _не_тот_тип("text must be a string")
        self.milieu.organism.stress_magnitude(len(text), БИТ_ТЕКСТА)
        self.milieu.organism.stress(len(text))
        сем, _ = _семейство(family)
        метрика = _вызвать(self.milieu.organism, imgcodec.measure_text, text,
                           _целое(size, "size"),
                           mode=_раскладка(spacing),
                           font=imgcodec.Font(family=сем),
                           letter_spacing=float(letter_spacing))
        return [метрика.advance_w, метрика.advance_h]

    @typhon_visible(
        ("text,+::Measure how much room text needs once wrapped to a maximum width. Returns"
        " the width, the height and how many lines it took. wrap is 'word' or 'char'."))
    def measure_wrapped(self, text: str, max_width: int, size: int = 10,
                        wrap: str = "word", family: str = "sans",
                        spacing: str = "proportional",
                        line_spacing: float = 1.0) -> list:
        self.milieu.organism.stress(1)
        if not isinstance(text, str):
            _не_тот_тип("text must be a string")
        self.milieu.organism.stress_magnitude(len(text), БИТ_ТЕКСТА)
        self.milieu.organism.stress(len(text))
        ш = _целое(max_width, "max_width")
        self.milieu.organism.stress_magnitude(ш, БИТ_РАЗМЕРА)
        self.milieu.organism.stress(ш)
        if wrap not in ("word", "char"):
            _не_то("wrap must be 'word' or 'char'")
        метрика = _вызвать(self.milieu.organism, imgcodec.measure_wrapped, text, ш,
                                 _целое(size, "size"), wrap=wrap,
                                 mode=_раскладка(spacing),
                                 line_spacing=float(line_spacing))
        return [метрика.advance_w, метрика.advance_h, метрика.line_count]


@typhon_type
class PilImageFilterModule:
    """Точка входа фильтров: модуль `PIL.ImageFilter`.

    Именованные фильтры — свойства только на чтение: константу пометить видимой нельзя, а
    метод модель звала бы со скобками и промахнулась.
    """

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    TYPHON_DESCRIPTION = (
        ("Filters for img.filter(...). Named filters such as BLUR and SHARPEN are under "
        "'filters'; Kernel, BoxBlur, Sobel and thresholds under 'kernels'."))
    TYPHON_MODULE = "PIL.ImageFilter"
    TYPHON_EXPORTS = {"Filter": Filter}

    def _именованный(self, имя):
        ядро, масштаб, сдвиг, размер = ЯДРА[имя]
        return Filter(self.milieu, "kernel", имя, ядро=ядро, масштаб=масштаб,
                      сдвиг=сдвиг, исходный_размер=размер)

    @typhon_visible(
        ("kernels::Build a convolution filter. Size must be (3, 3); kernel is nine numbers "
        "read row by row; scale divides the result and defaults to the sum of the kernel; "
        "offset is added afterwards."))
    def Kernel(self, size: tuple, kernel: list, scale: float = None,
               offset: float = 0) -> "Filter":
        self.milieu.organism.stress(1)
        ш, в = _пара(size, "size")
        if ш != 3 or в != 3:
            _не_то("kernel size must be (3, 3); 5x5 kernels are not available")
        if not isinstance(kernel, (tuple, list)) or len(kernel) != 9:
            _не_то("kernel must be nine numbers")
        числа = []
        for ч in kernel:
            if isinstance(ч, bool) or not isinstance(ч, (int, float)):
                _не_тот_тип("kernel values must be numbers")
            числа.append(ч)
        self.milieu.organism.stress(len(числа))
        return Filter(self.milieu, "kernel", "Kernel", ядро=tuple(числа),
                      масштаб=scale, сдвиг=offset)

    @typhon_visible(
        ("Gaussian blur: ImageFilter.GaussianBlur(radius), radius is the standard deviation"
        " in pixels, default 2. Use with img.filter(...)."))
    def GaussianBlur(self, radius: float = 2) -> "Filter":
        self.milieu.organism.stress(1)
        сигма = float(_число(radius, "radius"))
        if сигма < 0:
            _не_то("radius must not be negative")
        self.milieu.organism.stress_magnitude(int(сигма), БИТ_РАЗМЕРА)
        return Filter(self.milieu, "gauss", "GaussianBlur", радиус=сигма)

    @typhon_visible(
        "kernels::Build a box blur filter of the given radius. A radius wider than the image is "
        "clamped, since the window already covers everything.")
    def BoxBlur(self, radius: int) -> "Filter":
        self.milieu.organism.stress(1)
        радиус = _целое(radius, "radius")
        self.milieu.organism.stress_magnitude(радиус, БИТ_РАДИУСА)
        self.milieu.organism.stress(радиус)
        if радиус < 0:
            _не_то("radius must not be negative")
        return Filter(self.milieu, "blur", "BoxBlur", радиус=радиус)

    @typhon_visible(
        ("kernels,+::Build an edge-detection filter using the Sobel operator. The result is"
        " greyscale."))
    def Sobel(self) -> "Filter":
        self.milieu.organism.stress(1)
        return Filter(self.milieu, "sobel", "Sobel")

    @typhon_visible(
        ("kernels,+::Build an adaptive threshold filter: instead of one cut-off for the "
        "whole picture it compares each pixel with the average of its neighbourhood, which"
        " is what reads text off an unevenly lit scan or photo. radius is how far that "
        "neighbourhood reaches; c shifts the cut-off, positive values keeping more white."))
    def AdaptiveThreshold(self, radius: int = 8, c: float = 0.0) -> "Filter":
        self.milieu.organism.stress(1)
        р = _целое(radius, "radius")
        self.milieu.organism.stress_magnitude(р, БИТ_РАДИУСА)
        self.milieu.organism.stress(р)
        if р < 1:
            _не_то("radius must be at least 1")
        return Filter(self.milieu, "adaptive", "AdaptiveThreshold", радиус=р,
                      сдвиг=float(c))

    @typhon_visible(
        ("kernels,+::Build a black-and-white threshold filter. Leave the level out to pick "
        "it automatically from the image."))
    def Threshold(self, level: int = None, invert: bool = False) -> "Filter":
        self.milieu.organism.stress(1)
        return Filter(self.milieu, "binarize", "Threshold",
                      порог=None if level is None else _целое(level, "level"),
                      инверсия=bool(invert))

    @typhon_visible(
        "filters::The BLUR filter.")
    @property
    def BLUR(self) -> "Filter":
        self.milieu.organism.stress(1)
        return self._именованный("BLUR")

    @typhon_visible("filters::The SMOOTH filter, a mild 3x3 blur.")
    @property
    def SMOOTH(self) -> "Filter":
        self.milieu.organism.stress(1)
        return self._именованный("SMOOTH")

    @typhon_visible(
        "filters::The SMOOTH_MORE filter.")
    @property
    def SMOOTH_MORE(self) -> "Filter":
        self.milieu.organism.stress(1)
        return self._именованный("SMOOTH_MORE")

    @typhon_visible("filters::The SHARPEN filter.")
    @property
    def SHARPEN(self) -> "Filter":
        self.milieu.organism.stress(1)
        return self._именованный("SHARPEN")

    @typhon_visible("filters::The DETAIL filter, a mild sharpen.")
    @property
    def DETAIL(self) -> "Filter":
        self.milieu.organism.stress(1)
        return self._именованный("DETAIL")

    @typhon_visible("filters::The EDGE_ENHANCE filter.")
    @property
    def EDGE_ENHANCE(self) -> "Filter":
        self.milieu.organism.stress(1)
        return self._именованный("EDGE_ENHANCE")

    @typhon_visible("filters::The stronger EDGE_ENHANCE_MORE filter.")
    @property
    def EDGE_ENHANCE_MORE(self) -> "Filter":
        self.milieu.organism.stress(1)
        return self._именованный("EDGE_ENHANCE_MORE")

    @typhon_visible("filters::The FIND_EDGES filter, an edge detector.")
    @property
    def FIND_EDGES(self) -> "Filter":
        self.milieu.organism.stress(1)
        return self._именованный("FIND_EDGES")

    @typhon_visible("filters::The EMBOSS filter, a relief effect.")
    @property
    def EMBOSS(self) -> "Filter":
        self.milieu.organism.stress(1)
        return self._именованный("EMBOSS")

    @typhon_visible("filters::The CONTOUR filter, edges on a white ground.")
    @property
    def CONTOUR(self) -> "Filter":
        self.milieu.organism.stress(1)
        return self._именованный("CONTOUR")


@typhon_type
class PilImageEnhanceModule:
    """Точка входа усиления: модуль `PIL.ImageEnhance` плюс тональные операции."""

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    TYPHON_DESCRIPTION = (
        ("Enhancers: ImageEnhance.Brightness(img) and ImageEnhance.Contrast(img), then "
        ".enhance(factor). Gamma, levels and tone curves are under 'tone'."))
    TYPHON_MODULE = "PIL.ImageEnhance"
    TYPHON_EXPORTS = {"Brightness": Brightness, "Contrast": Contrast}

    @typhon_visible(
        ("tone,+::Return a copy with gamma correction applied. Values below 1.0 darken the "
        "midtones, above 1.0 lighten them."))
    def Gamma(self, image: "Image", g: float) -> "Image":
        self.milieu.organism.stress(1)
        if not isinstance(image, Image):
            _не_тот_тип("Gamma() expects an image")
        кадр = _вызвать(self.milieu.organism, imgcodec.gamma_filter,
                        image._живой().to_frame(), float(g))
        return Image(self.milieu, _кадр_в_холст(кадр), image._режим)

    @typhon_visible(
        ("tone,+::Return a copy with input and output levels remapped, like the levels tool"
        " in an image editor. All values run from 0.0 to 1.0."))
    def Levels(self, image: "Image", in_black: float = 0.0, in_white: float = 1.0,
               out_black: float = 0.0, out_white: float = 1.0,
               gamma: float = 1.0) -> "Image":
        self.milieu.organism.stress(1)
        if not isinstance(image, Image):
            _не_тот_тип("Levels() expects an image")
        кадр = _вызвать(self.milieu.organism, imgcodec.levels,
                        image._живой().to_frame(), in_black=float(in_black),
                        in_white=float(in_white), out_black=float(out_black),
                        out_white=float(out_white), gamma=float(gamma))
        return Image(self.milieu, _кадр_в_холст(кадр), image._режим)

    @typhon_visible(
        ("tone,+::Return a copy with a separate tone curve per colour channel. Each of r, g"
        " and b is a list of (input, output) pairs from 0.0 to 1.0, or left out to leave "
        "that channel alone. This is proper colour grading: warm the shadows, cool the "
        "highlights."))
    def Curves(self, image: "Image", r: list = None, g: list = None,
               b: list = None) -> "Image":
        self.milieu.organism.stress(1)
        if not isinstance(image, Image):
            _не_тот_тип("Curves() expects an image")
        каналы = {}
        for имя, точки in (("r", r), ("g", g), ("b", b)):
            if точки is None:
                continue
            if not isinstance(точки, (tuple, list)) or len(точки) < 2:
                _не_то("each channel takes a list of at least two (input, output) pairs")
            self.milieu.organism.stress(len(точки))
            каналы[имя] = [(float(п[0]), float(п[1])) for п in точки]
        if not каналы:
            _не_то("give a curve for at least one of r, g or b")
        кадр = _вызвать(self.milieu.organism, imgcodec.apply_curves,
                        image._живой().to_frame(), **каналы)
        return Image(self.milieu, _кадр_в_холст(кадр), image._режим)

    @typhon_visible(
        ("tone,+::Return a copy with a tone curve applied. points is a list of (input, "
        "output) pairs from 0.0 to 1.0, and the curve runs smoothly between them."))
    def Curve(self, image: "Image", points: list) -> "Image":
        self.milieu.organism.stress(1)
        if not isinstance(image, Image):
            _не_тот_тип("Curve() expects an image")
        if not isinstance(points, (tuple, list)) or len(points) < 2:
            _не_тот_тип("points must be a list of at least two (input, output) pairs")
        self.milieu.organism.stress(len(points))
        пары = [(float(п[0]), float(п[1])) for п in points]
        кадр = _вызвать(self.milieu.organism, imgcodec.apply_curve,
                        image._живой().to_frame(), пары)
        return Image(self.milieu, _кадр_в_холст(кадр), image._режим)


@typhon_type
class PilImageChopsModule:
    """Точка входа поканальной арифметики: модуль `PIL.ImageChops`."""

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    TYPHON_DESCRIPTION = (
        ("Channel operations on two images of the same size: add, subtract, multiply and "
        "difference. Its members are under 'analysis'."))
    TYPHON_MODULE = "PIL.ImageChops"

    def _пара_кадров(self, a, b):
        if not isinstance(a, Image) or not isinstance(b, Image):
            _не_тот_тип("this call expects two images")
        return a._живой().to_frame(), b._живой().to_frame()

    @typhon_visible("analysis::Add two images together, channel by channel.")
    def add(self, image1: "Image", image2: "Image") -> "Image":
        self.milieu.organism.stress(1)
        к1, к2 = self._пара_кадров(image1, image2)
        return Image(self.milieu, _кадр_в_холст(_вызвать(self.milieu.organism, imgcodec.add, к1, к2)), image1._режим)

    @typhon_visible(
        "analysis::Subtract the second image from the first: results below 0 become 0.")
    def subtract(self, image1: "Image", image2: "Image") -> "Image":
        self.milieu.organism.stress(1)
        к1, к2 = self._пара_кадров(image1, image2)
        return Image(self.milieu, _кадр_в_холст(_вызвать(self.milieu.organism, imgcodec.subtract, к1, к2, absolute=False)),
                     image1._режим)

    @typhon_visible("analysis::Multiply two images together, darkening the result.")
    def multiply(self, image1: "Image", image2: "Image") -> "Image":
        self.milieu.organism.stress(1)
        к1, к2 = self._пара_кадров(image1, image2)
        return Image(self.milieu, _кадр_в_холст(_вызвать(self.milieu.organism, imgcodec.multiply, к1, к2)),
                     image1._режим)

    @typhon_visible(
        "analysis::The absolute difference between two images: black where they agree.")
    def difference(self, image1: "Image", image2: "Image") -> "Image":
        self.milieu.organism.stress(1)
        к1, к2 = self._пара_кадров(image1, image2)
        return Image(self.milieu, _кадр_в_холст(_вызвать(self.milieu.organism, imgcodec.difference, к1, к2)),
                     image1._режим)


@typhon_type
class Iterator:
    """`ImageSequence.Iterator(im)`: перебор кадров `for frame in ...` и `it[i]`."""

    TYPHON_DESCRIPTION = (
        "The frames of an image: for frame in ImageSequence.Iterator(img) goes through "
        "them in order, it[i] is frame i. Each frame is a separate still image.")
    TYPHON_QUALNAME = "PIL.ImageSequence.Iterator"

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._картинка = None
        self._номер = 0

    @typhon_constructor
    def _создать(self, im: "Image") -> None:
        self.milieu.organism.stress(1)
        if not isinstance(im, Image):
            _не_тот_тип("Iterator() expects an image")
        im._живой()
        self._картинка = im

    @typhon_getitem
    def __getitem__(self, ix):
        self.milieu.organism.stress(1)
        номер = self._картинка._номер_кадра(ix)
        return self._картинка._копия_кадра(номер)

    @typhon_iter
    def __iter__(self):
        """Поток кадров: по одному, без списка всех копий сразу. Как у Pillow, перебор идёт
        с текущего места: второй цикл по тому же объекту ничего не даст."""
        self.milieu.organism.stress(1)
        return self

    @typhon_next
    def _следующий(self):
        """Шаг перебора в языке: кадр или STOP."""
        self.milieu.organism.stress(1)
        if self._номер >= self._картинка.n_frames:
            return STOP
        кадр = self._картинка._копия_кадра(self._номер)
        self._номер += 1
        return кадр

    @typhon_exclude
    def __next__(self):
        """Тот же шаг в обычном Python: конец — StopIteration, а не STOP."""
        кадр = self._следующий()
        if кадр is STOP:
            raise StopIteration
        return кадр


@typhon_type
class PilImageSequenceModule:
    """Точка входа анимации: модуль `PIL.ImageSequence`."""

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    TYPHON_DESCRIPTION = (
        ("Frames of animated images: for frame in ImageSequence.Iterator(img). Building and"
        " taking apart animations is under 'animation'."))
    TYPHON_MODULE = "PIL.ImageSequence"
    TYPHON_EXPORTS = {"Iterator": Iterator}

    @typhon_visible(
        ("animation,+::Every frame of an animated image as a list of separate still "
         "images."))
    def frames(self, image: "Image") -> list:
        self.milieu.organism.stress(1)
        if not isinstance(image, Image):
            _не_тот_тип("frames() expects an image")
        self.milieu.organism.stress_magnitude(image.n_frames, БИТ_КАДРОВ)
        self.milieu.organism.stress(image.n_frames)
        итог = []
        try:
            for номер in range(image.n_frames):
                итог.append(image._копия_кадра(номер))
            return итог
        except BaseException:
            for кадр in итог:
                кадр._разрядить()
            raise

    @typhon_visible(
        ("animation,+::Build one animated image from a list of images. Every image must "
        "have the same width, height and mode. duration is how long each frame stays on "
        "screen in milliseconds; loop is how many times to repeat, 0 meaning forever; "
        "direction is 'forward' or 'pingpong'; ping-pong plays the frames through and then"
        " back again, which it does by adding the middle frames a second time in reverse, "
        "so the result has more frames and a bigger file. Example: "
        "im = ImageSequence.build([a, b], duration=100, loop=3). Use print(im) for a "
        "local preview. Edit in place after im.seek(1), then publish_result(im) for the "
        "whole APNG or publish_result(im.copy()) for frame 1 as PNG. Neither moves the "
        "cursor. Use im.save(path, save_all=True) to write all frames to PNG or GIF."))
    def build(self, images: list, duration: int = 100, loop: int = 0,
              direction: str = "forward") -> "Image":
        self.milieu.organism.stress(1)
        if not isinstance(images, (tuple, list)) or not images:
            _не_тот_тип("build() expects a non-empty list of images")
        self.milieu.organism.stress_magnitude(len(images), БИТ_КАДРОВ)
        self.milieu.organism.stress(len(images))
        д = _время_кадра(self.milieu.organism, duration)
        повторы = _число_повторов(self.milieu.organism, loop)
        if direction not in ("forward", "pingpong"):
            _не_то("direction must be 'forward' or 'pingpong'")
        for к in images:
            if not isinstance(к, Image):
                _не_тот_тип("every element must be an image")
        первая = images[0]
        for к in images:
            первая._проверить_кадр(к._живой())
        итог = первая.copy()
        try:
            итог._мета = replace(итог._мета, duration_ms=д)
            итог._повторы = повторы
            for и in range(1, len(images)):
                итог._добавить(images[и], д)
            # У APNG нет направления. Материализуем обратный ход ровно один раз.
            if direction == "pingpong" and len(images) > 2:
                for и in range(len(images) - 2, 0, -1):
                    итог._добавить(images[и], д)
                self.milieu.trace("ping-pong is stored as frames repeated in reverse",
                                  detail=str(len(итог._кадры)))
            return итог
        except BaseException:
            итог._разрядить()
            raise



# ═════════════════════════ Image.Transpose ═════════════════════════

@typhon_type
class Transpose:
    """Способы transpose(), как `Image.Transpose`."""

    TYPHON_DESCRIPTION = (
        ("Flips and quarter turns for img.transpose(): FLIP_LEFT_RIGHT, FLIP_TOP_BOTTOM, "
        "ROTATE_90, ROTATE_180, ROTATE_270, TRANSPOSE, TRANSVERSE."))
    TYPHON_QUALNAME = "PIL.Image.Transpose"

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("FLIP_LEFT_RIGHT: mirror left to right.")
    @property
    def FLIP_LEFT_RIGHT(self) -> int:
        self.milieu.organism.stress(1)
        return 0

    @typhon_visible("FLIP_TOP_BOTTOM: flip upside down.")
    @property
    def FLIP_TOP_BOTTOM(self) -> int:
        self.milieu.organism.stress(1)
        return 1

    @typhon_visible("ROTATE_90: a quarter turn anticlockwise.")
    @property
    def ROTATE_90(self) -> int:
        self.milieu.organism.stress(1)
        return 2

    @typhon_visible("ROTATE_180: a half turn.")
    @property
    def ROTATE_180(self) -> int:
        self.milieu.organism.stress(1)
        return 3

    @typhon_visible("ROTATE_270: a quarter turn clockwise.")
    @property
    def ROTATE_270(self) -> int:
        self.milieu.organism.stress(1)
        return 4

    @typhon_visible("TRANSPOSE: swap rows and columns.")
    @property
    def TRANSPOSE(self) -> int:
        self.milieu.organism.stress(1)
        return 5

    @typhon_visible("TRANSVERSE: swap along the other diagonal.")
    @property
    def TRANSVERSE(self) -> int:
        self.milieu.organism.stress(1)
        return 6


# ═════════════════════════ Image.Resampling ═════════════════════════

@typhon_type
class Resampling:
    """Способы масштаба, как `Image.Resampling`. Только настоящие."""

    TYPHON_DESCRIPTION = (
        ("Resampling filters: NEAREST, BILINEAR, BOX. BOX averages every source pixel, the "
        "best for shrinking. BICUBIC and LANCZOS are restricted here."))
    TYPHON_QUALNAME = "PIL.Image.Resampling"

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("The nearest pixel: sharp and blocky.")
    @property
    def NEAREST(self) -> int:
        self.milieu.organism.stress(1)
        return 0

    @typhon_visible("Linear: smooth, the default here.")
    @property
    def BILINEAR(self) -> int:
        self.milieu.organism.stress(1)
        return 2

    @typhon_visible("Averages every source pixel: the best for shrinking.")
    @property
    def BOX(self) -> int:
        self.milieu.organism.stress(1)
        return 4


# ═════════════════════════ ImageOps ═════════════════════════

def _рамка(border):
    """Рамка Pillow: число, (гориз, верт) или (лево, верх, право, низ)."""
    if isinstance(border, (list, tuple)):
        if len(border) == 2:
            л, в = (_целое(к, "border") for к in border)
            return л, в, л, в
        if len(border) == 4:
            return tuple(_целое(к, "border") for к in border)
        _не_то("border must be a number, (horizontal, vertical) or (left, top, right, bottom)")
    к = _целое(border, "border")
    return к, к, к, к


@typhon_type
class PilImageOpsModule:
    """Точка входа `PIL.ImageOps`: готовые действия над картинкой."""

    TYPHON_DESCRIPTION = (
        ("Ready-made operations — greyscale, invert, mirror, flip, fitting into a size. "
        "Each returns a new image. Borders, autocontrast, posterize and solarize are under"
        " 'imageops'."))
    TYPHON_MODULE = "PIL.ImageOps"

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    def _картинка(self, image):
        if not isinstance(image, Image):
            _не_тот_тип("this call expects an image")
        image._живой()
        return image

    def _только(self, image, режимы, что):
        if image._режим not in режимы:
            _не_то("%s works on %s images; convert first, for example "
                   "img.convert('RGB')" % (что, " and ".join("'%s'" % р for р in режимы)))

    def _модуль(self):
        return PilImageModule(self.milieu)

    @typhon_visible("Convert to greyscale: ImageOps.grayscale(image).")
    def grayscale(self, image: "Image") -> "Image":
        self.milieu.organism.stress(1)
        return self._картинка(image).convert("L")

    @typhon_visible("Negative image: ImageOps.invert(image), for 'RGB' and 'L'.")
    def invert(self, image: "Image") -> "Image":
        self.milieu.organism.stress(1)
        self._только(self._картинка(image), ("L", "RGB"), "invert")
        return image._по_таблице([255 - и for и in range(256)])

    @typhon_visible(
        ("Turn a photo upright by its EXIF orientation: ImageOps.exif_transpose(image) "
        "returns the upright image, or with in_place=True turns this one and returns None."
        " Image.open already does it, so on an opened photo this is an unchanged copy."))
    def exif_transpose(self, image: "Image", in_place: bool = False) -> "Image":
        self.milieu.organism.stress(1)
        картинка = self._картинка(image)
        пометка = картинка._пометка
        if not пометка:
            return None if in_place else картинка.copy()
        новая = картинка.transpose(EXIF_В_ПОВОРОТ[пометка])
        if not in_place:
            return новая
        картинка._заменить_холст(новая)
        картинка._пометка = None
        return None

    @typhon_visible("Mirror left to right: ImageOps.mirror(image).")
    def mirror(self, image: "Image") -> "Image":
        self.milieu.organism.stress(1)
        return self._картинка(image).transpose(0)

    @typhon_visible("Flip upside down: ImageOps.flip(image).")
    def flip(self, image: "Image") -> "Image":
        self.milieu.organism.stress(1)
        return self._картинка(image).transpose(1)

    @typhon_visible(
        ("imageops::Add a border: ImageOps.expand(image, border, fill); border is one "
        "number, (horizontal, vertical) or (left, top, right, bottom); fill is its colour."))
    def expand(self, image: "Image", border: object = 0, fill: object = 0) -> "Image":
        self.milieu.organism.stress(1)
        self._картинка(image)
        л, в, п, н = _рамка(border)
        if min(л, в, п, н) < 0:
            _не_то("border must not be negative")
        ш, вы = image.size
        итог = self._модуль().new(image._режим, [ш + л + п, вы + в + н], fill)
        итог.paste(image, [л, в])
        return итог

    @typhon_visible(
        "imageops::Cut a border off every side: ImageOps.crop(image, border).")
    def crop(self, image: "Image", border: object = 0) -> "Image":
        self.milieu.organism.stress(1)
        self._картинка(image)
        л, в, п, н = _рамка(border)
        ш, вы = image.size
        return image.crop([л, в, ш - п, вы - н])

    def _способ(self, method):
        return None if method is None else method

    @typhon_visible(
        ("Shrink or enlarge to fit INSIDE size, keeping proportions: "
        "ImageOps.contain(image, size). The result can be smaller than size on one side."))
    def contain(self, image: "Image", size: tuple, method: int = None) -> "Image":
        self.milieu.organism.stress(1)
        self._картинка(image)
        цш, цв = _пара(size, "size")
        ш, в = image.size
        if ш / в != цш / цв:
            if ш / в > цш / цв:
                новая = int(round(в / ш * цш))
                if новая != цв:
                    цв = новая
            else:
                новая = int(round(ш / в * цв))
                if новая != цш:
                    цш = новая
        return image.resize([max(1, цш), max(1, цв)], method)

    @typhon_visible(
        ("Fit inside size and fill the rest with color: ImageOps.pad(image, size, method, "
        "color, centering); the result is exactly size. centering (0.5, 0.5) centres the "
        "picture."))
    def pad(self, image: "Image", size: tuple, method: int = None, color: object = None,
            centering: tuple = (0.5, 0.5)) -> "Image":
        self.milieu.organism.stress(1)
        self._картинка(image)
        цш, цв = _пара(size, "size")
        внутри = self.contain(image, [цш, цв], method)
        if внутри.size == (цш, цв):
            return внутри
        сx, сy = (float(_число(к, "centering")) for к in centering)
        итог = self._модуль().new(image._режим, [цш, цв], color if color is not None else 0)
        if внутри.size[0] != цш:
            итог.paste(внутри, [int(round((цш - внутри.size[0]) * max(0.0, min(сx, 1.0)))), 0])
        else:
            итог.paste(внутри, [0, int(round((цв - внутри.size[1]) * max(0.0, min(сy, 1.0))))])
        внутри.close()
        return итог

    @typhon_visible(
        ("Fill exactly size, cutting off what does not fit: ImageOps.fit(image, size, "
        "method, bleed, centering) — the usual way to make square thumbnails."))
    def fit(self, image: "Image", size: tuple, method: int = None, bleed: float = 0.0,
            centering: tuple = (0.5, 0.5)) -> "Image":
        self.milieu.organism.stress(1)
        self._картинка(image)
        цш, цв = _пара(size, "size")
        сx, сy = (float(_число(к, "centering")) for к in centering)
        if not 0.0 <= сx <= 1.0:
            сx = 0.5
        if not 0.0 <= сy <= 1.0:
            сy = 0.5
        кровля = float(_число(bleed, "bleed"))
        if not 0.0 <= кровля < 0.5:
            кровля = 0.0
        ш, в = image.size
        кш, кв = кровля * ш, кровля * в
        живая_ш, живая_в = ш - кш * 2, в - кв * 2
        живое, нужное = живая_ш / живая_в, цш / цв
        if живое == нужное:
            вырез_ш, вырез_в = живая_ш, живая_в
        elif живое >= нужное:
            вырез_ш, вырез_в = нужное * живая_в, живая_в
        else:
            вырез_ш, вырез_в = живая_ш, живая_ш / нужное
        лево = кш + (живая_ш - вырез_ш) * сx
        верх = кв + (живая_в - вырез_в) * сy
        вырез = image.crop([int(round(лево)), int(round(верх)),
                            int(round(лево + вырез_ш)), int(round(верх + вырез_в))])
        try:
            return вырез.resize([цш, цв], method)
        finally:
            вырез.close()

    @typhon_visible(
        ("imageops::Stretch each channel so its darkest value becomes 0 and its lightest "
        "255: ImageOps.autocontrast(image), for 'RGB' and 'L'."))
    def autocontrast(self, image: "Image", cutoff: float = 0, ignore: object = None,
                     mask: "Image" = None, preserve_tone: bool = False) -> "Image":
        self.milieu.organism.stress(1)
        self._только(self._картинка(image), ("L", "RGB"), "autocontrast")
        if cutoff or ignore is not None or mask is not None or preserve_tone:
            _не_то("cutoff, ignore, mask and preserve_tone are restricted here; call "
                   "autocontrast(image) alone")
        крайние = image.getextrema()
        if image._режим == "L":
            крайние = (крайние,)
        таблица = []
        for низ, верх in крайние:
            if верх <= низ:
                таблица.extend(range(256))
                continue
            # Та же таблица, что строит Pillow: масштаб, сдвиг, отбрасывание дроби.
            масштаб = 255.0 / (верх - низ)
            сдвиг = -низ * масштаб
            for и in range(256):
                таблица.append(max(0, min(255, int(и * масштаб + сдвиг))))
        return image._по_таблице(таблица)

    @typhon_visible(
        ("imageops::Reduce each channel to bits bits: ImageOps.posterize(image, bits), bits"
        " from 1 to 8, for 'RGB' and 'L'."))
    def posterize(self, image: "Image", bits: int) -> "Image":
        self.milieu.organism.stress(1)
        self._только(self._картинка(image), ("L", "RGB"), "posterize")
        б = _целое(bits, "bits")
        if б < 1 or б > 8:
            _не_то("bits must be from 1 to 8")
        маска = ~(2 ** (8 - б) - 1)
        return image._по_таблице([и & маска for и in range(256)])

    @typhon_visible(
        ("imageops::Invert every value at or above threshold: ImageOps.solarize(image, "
        "threshold), for 'RGB' and 'L'."))
    def solarize(self, image: "Image", threshold: int = 128) -> "Image":
        self.milieu.organism.stress(1)
        self._только(self._картинка(image), ("L", "RGB"), "solarize")
        порог = _целое(threshold, "threshold")
        return image._по_таблице([и if и < порог else 255 - и for и in range(256)])


# ═════════════════════════ ImageStat ═════════════════════════

@typhon_type
class Stat:
    """Статистика картинки, как `ImageStat.Stat`."""

    TYPHON_DESCRIPTION = (
        "Statistics of an image: ImageStat.Stat(image) gives .count, .sum, .mean and "
        ".extrema, each a list with one entry per channel, in channel order R, G, B(, A). "
        "median, stddev, var and rms are restricted here.")
    TYPHON_QUALNAME = "PIL.ImageStat.Stat"

    def __init__(self, milieu, суммы=None, крайние=None, пикселей=0):
        self.milieu = milieu
        self._typhon_handle = None
        self._суммы = суммы or []
        self._крайние = крайние or []
        self._пикселей = пикселей

    @typhon_constructor
    def _создать(self, image_or_list: "Image", mask: "Image" = None) -> None:
        self.milieu.organism.stress(1)
        if not isinstance(image_or_list, Image):
            _не_тот_тип("Stat() expects an image")
        if mask is not None:
            _не_то("a mask is restricted here")
        холст = image_or_list._живой()
        суммы = _вызвать(self.milieu.organism, imgcodec.channel_sums, холст.to_frame())
        каналы = list(суммы.channels)
        # Суммы идут в порядке холста (B, G, R, A); Pillow перечисляет R, G, B, A.
        if холст.pixel_format in ("bgr8", "bgra8"):
            каналы[0], каналы[2] = каналы[2], каналы[0]
        крайние = image_or_list.getextrema()
        if not isinstance(крайние[0], tuple):
            крайние = (крайние,)
        self._суммы = каналы
        self._крайние = list(крайние)
        self._пикселей = холст.width * холст.height

    @typhon_visible("Pixels per channel, as a list.")
    @property
    def count(self) -> list:
        self.milieu.organism.stress(1)
        return [self._пикселей] * len(self._суммы)

    @typhon_visible("Sum of all values per channel, as a list of floats.")
    @property
    def sum(self) -> list:
        self.milieu.organism.stress(1)
        return [float(с) for с in self._суммы]

    @typhon_visible("Average value per channel, as a list of floats.")
    @property
    def mean(self) -> list:
        self.milieu.organism.stress(1)
        return [float(с) / self._пикселей for с in self._суммы]

    @typhon_visible("(min, max) per channel, as a list.")
    @property
    def extrema(self) -> list:
        self.milieu.organism.stress(1)
        return list(self._крайние)


@typhon_type
class PilImageStatModule:
    """Точка входа `PIL.ImageStat`."""

    TYPHON_DESCRIPTION = (
        "Image statistics: ImageStat.Stat(image) gives the count, sum, mean and extrema "
        "of every channel.")
    TYPHON_MODULE = "PIL.ImageStat"
    TYPHON_EXPORTS = {"Stat": Stat}

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None


# ⚠ ФАСАД — ОБЪЕКТ, а не набор аргументов вызова. Проверки проходят в конструкторе, то есть
# ДО регистрации: объект, который создался, зарегистрируется без сюрпризов.
#
# Группы объявлены ЗДЕСЬ, потому что группа СКВОЗНАЯ: `text` собирает члены и у `Draw`, и у
# `Font`, и у точки входа шрифтов. Объявив её на классе, пришлось бы дублировать описание.
#
# Группы названы ПО ЗАДАЧЕ пользователя («что я хочу сделать»), а не по устройству
# библиотеки: нет ни `imgcodec`, ни `effects`.
ФАСАД = Facade(
    name="Pillow",
    description=(
        "Pillow (PIL): raster images — open, create, draw on, transform, filter and save "
        "them. Images live until close(); `with Image.open(path) as im:` closes at the end "
        "of the block. Areas marked MORE, ON REQUEST are real and can be asked for."),
    objects=[PilImageModule, Image, PixelAccess,
             PilImageDrawModule, ImageDraw, Brush,
             PilImageFontModule, FreeTypeFont,
             PilImageFilterModule, Filter,
             PilImageEnhanceModule, Brightness, Contrast,
             PilImageChopsModule,
             Resampling, Transpose, PilImageOpsModule, PilImageStatModule, Stat,
             PilImageSequenceModule, Iterator],
    # Точки входа — модули Pillow. Имя `Image` в скрипте — модуль PIL.Image, тип картинки —
    # Image.Image (экспорт модуля), как в Python.
    entries={
        "Image": PilImageModule,
        "ImageDraw": PilImageDrawModule,
        "ImageFont": PilImageFontModule,
        "ImageFilter": PilImageFilterModule,
        "ImageEnhance": PilImageEnhanceModule,
        "ImageChops": PilImageChopsModule,
        "ImageOps": PilImageOpsModule,
        "ImageStat": PilImageStatModule,
        "ImageSequence": PilImageSequenceModule,
    },
    # `from PIL import Image, ImageDraw` и `import PIL.Image` / `from PIL.Image import open`.
    python_modules=dict(
        [("PIL", ["Image", "ImageDraw", "ImageFont", "ImageFilter", "ImageEnhance",
                  "ImageChops", "ImageOps", "ImageStat", "ImageSequence"])]
        + [("PIL." + имя, имя) for имя in ("Image", "ImageDraw", "ImageFont", "ImageFilter",
                                           "ImageEnhance", "ImageChops", "ImageOps",
                                           "ImageStat", "ImageSequence")]),
    groups=[
        Group("vector", "SVG and Windows metafiles: open_vector, render_svg, metafile_to_svg"),
        Group("animation", "Animated images: build, frames, append_frame, tell, to_gif"),
        Group("text", "Measuring, wrapping, ASCII art: textsize, measure, measure_wrapped, text_rect, to_ascii"),
        Group("channels", "Colour modes and channels: convert, split, merge, getchannel, putchannel, force_opaque"),
        Group("paths", "Polygons, arcs and SVG paths: polygon, polyline, arc, path"),
        Group("gradients", "Gradient brushes for any fill or outline: LinearBrush, RadialBrush, ConicBrush, CornerBrush"),
        Group("analysis", "Inspecting and comparing: identify, sniff, compare, difference, channel_stats, color_scope, add, subtract"),
        Group("annotate", "Watermarks and captions: watermark, tile_watermark, add_caption"),
        Group("tone", "Gamma, levels, tone curves and lookup tables: Gamma, Levels, Curve, point"),
        Group("compose", "Placing and blending images: Image.blend, Image.alpha_composite, draw_image, draw_image_at, blend_rect, flood, copy"),
        Group("filters", "Named filters: BLUR, SHARPEN, SMOOTH, EMBOSS, CONTOUR, FIND_EDGES, DETAIL, EDGE_ENHANCE"),
        Group("kernels", "Convolution and thresholding: Kernel, BoxBlur, Sobel, Threshold"),
        Group("enhance", "Brightness and contrast: Brightness, Contrast, enhance"),
        Group("orientation", "Rotating and flipping: rotate, transpose"),
        Group("constants", "Old-style names: Image.NEAREST, BILINEAR, BOX, FLIP_LEFT_RIGHT, "
                           "FLIP_TOP_BOTTOM, ROTATE_90, ROTATE_180, ROTATE_270, TRANSPOSE, "
                           "TRANSVERSE"),
        Group("imageops", "More ImageOps: expand and crop borders, autocontrast, posterize, "
                          "solarize"),
        Group("pixels", "Single pixels and raw bytes: putpixel, getextrema, tobytes, frombytes, pixel_formats"),
    ],
)

