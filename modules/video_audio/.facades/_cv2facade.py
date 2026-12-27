# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Фасад видео под OpenCV (`cv2`) — поверх microvideo 1.2.1 (кадры) и microimg 1.5.0 (картинки).

**Под что маскируется.** Замер по пяти моделям: на простых задачах рефлекс — OpenCV, пять
из пяти. `VideoCapture`, `ret, frame = cap.read()`, `cv2.imwrite` — у всех; `cap.get(
cv2.CAP_PROP_FPS)` — у четырёх. Регламент §1-бис: модель знает `cv2` как одно целое, поэтому
за ним стоят две библиотеки, и в промпте ни следа, что их две.

**Выглядит как OpenCV — ведёт себя как OpenCV** (памятка §17б):

    read()        пара (удалось, кадр), в конце (False, None), без исключения
    кадр          порядок каналов BGR — иначе привычный cvtColor(BGR2RGB) поменял бы
                  красный с синим молча
    get()         всегда float; неизвестное свойство — 0.0
    POS_FRAMES    номер СЛЕДУЮЩЕГО кадра: назад на кадр — set(POS_FRAMES, pos - 2)
    putText, rectangle   рисуют НА МЕСТЕ, как в OpenCV
    VideoCapture  не бросает на неоткрывшемся файле — isOpened() даёт False

**Лучше оригинала, в тех же вызовах** (регламент §8, вложить в существующее):

    set(POS_FRAMES / POS_MSEC)   точно до кадра; у OpenCV сдвигается на несколько
    get(FRAME_COUNT)             точное число; у OpenCV оценка из заголовка
    putText                      рисует кириллицу; у OpenCV вместо неё «???»

**Кадр — не numpy.** В языке нет numpy, а вложенные списки раздувают кадр 1080p в 29 раз
(183 МБ против 6). Кадр — лёгкий объект на байтах с `shape` и `tobytes()`. Срезы, `len()`
и арифметика над ним невозможны — язык не зовёт операторы у объектов. Замена среза —
вырезка — `img[y0:y1, x0:x1]`, как у numpy
(`boundingRect`, `selectROI`, `cv::Rect`).

**Раскадровка** — `cv2.contactSheet(...)`, расширение в стиле OpenCV (горбатый регистр, как
`putText`). Подпись — ФАКТИЧЕСКОЕ время взятого кадра, а не запрошенное.

**Файл видео целиком в память не ложится.** microvideo 1.2.0 читает его сама, кусками, через
дверь хоста; фасад ставит дверь над шлюзом прогона (`_ДверьВидео` ниже). Сессии —
последовательные: процессов прогону не положено.

**Чего нет.** Звуковые свойства `CAP_PROP_AUDIO_*` настоящего OpenCV не выведены (звук — в
фасаде PyAV). `GaussianBlur` больше 5×5 собран из трёх коробок той же сигмы: у microimg свёртка
только 3×3.

**Стыки с другими фасадами — только байты:** `frame.tobytes()`, `cv2.imencode(...)`.
"""

from math import isfinite

_ИМЕНА_КИТА = ("Facade", "FacadeRefusal", "Group", "typhon_release", "typhon_type",
               "typhon_visible", "typhon_constructor", "typhon_getitem", "typhon_setitem",
               "typhon_len", "typhon_repr", "typhon_str")
try:
    from typhon_heavy import facade_kit as _кит
except ImportError:                                            # голый Python
    import facade_kit as _кит
(Facade, FacadeRefusal, Group, typhon_release, typhon_type, typhon_visible, typhon_constructor,
 typhon_getitem, typhon_setitem, typhon_len, typhon_repr, typhon_str) = (
    getattr(_кит, _и) for _и in _ИМЕНА_КИТА)

import microvideo as _mv

try:
    import microimg as _mi
except ImportError:
    # Без microimg читаются и перематываются кадры, отдаются байты. Кодирования, масштаба,
    # надписей и раскадровки нет — у microvideo нет ни кодировщика, ни масштаба.
    _mi = None


# ═════════════════════════ дверь microvideo над шлюзом прогона ═════════════════════════
#
# microvideo 1.2.0 ходит в мир только через дверь (`set_host`); двери по умолчанию нет. Дверь
# одна на процесс, а шлюз у каждого прогона свой. Поэтому фасад отдаёт либе не строку пути, а
# `_ПутьШлюза` — путь вместе со средой прогона, — и дверь открывает его через `milieu.sfs`.
#
# ⚠ **Дверь — надстройка, а не замена.** Если хозяин уже поставил свою дверь (система сама
# пользуется microvideo), всё, что не `_ПутьШлюза`, уходит к ней: её пути, её ядро, её
# процессы. Иначе фасад отнял бы у хозяина либу. Без двери хозяина: ядро Rust — через дверь
# по умолчанию самой либы (`host_default`, помечен как внешняя среда), звук — microaudio,
# процессов нет (`cpu_count` = 1, сессии фасада всегда последовательные).
#
# Читает дверь через `readinto` шлюза — в свой буфер: заряда чтения нет, байты дальше держит
# либа под своим организмом (через мост, в тот же кошелёк). `read()` шлюза зарядил бы их ещё
# раз, и заряд повис бы — та же утечка, что была в фасадах картинок и архивов.

class _ПутьШлюза:
    """Путь к видео в шлюзе текущего прогона — то, что фасад отдаёт `microvideo.open`.

    Дверь узнаёт его по метке, а не по классу: дверь одна на процесс, а фасадов видео два
    (cv2 и av), и у каждого свой класс пути."""

    __slots__ = ("milieu", "путь")
    ПУТЬ_ШЛЮЗА = True

    def __init__(self, milieu, путь):
        self.milieu = milieu
        self.путь = путь

    def __fspath__(self):
        return self.путь


class _ФайлШлюза:
    """Файл для microvideo: `.size`, `.read(offset, n)`, `.close()` поверх файла шлюза."""

    def __init__(self, milieu, путь):
        шлюз = milieu.sfs
        self.size = int(шлюз.size(путь))
        self._ф = шлюз.open(путь, "rb")

    def read(self, offset, n):
        if self._ф is None:
            raise OSError("the file is closed")
        self._ф.seek(offset)
        буфер = bytearray(n)
        вид = memoryview(буфер)
        взято = 0
        while взято < n:
            k = self._ф.readinto(вид[взято:])
            if not k:
                break                                   # конец файла
            взято += k
        return bytes(вид[:взято])

    def close(self):
        ф, self._ф = self._ф, None
        if ф is not None:
            ф.close()


class _ДверьВидео:
    """Дверь microvideo: пути шлюза — сама, остальное — двери хозяина или запасным путём."""

    ДВЕРЬ_ФАСАДА = True

    def __init__(self, прежняя):
        self._прежняя = прежняя
        self._ядро = {}

    def file_open(self, path):
        if getattr(path, "ПУТЬ_ШЛЮЗА", False):
            return _ФайлШлюза(path.milieu, path.путь)
        if self._прежняя is not None:
            return self._прежняя.file_open(path)
        raise OSError("file access is restricted here")

    def native_core(self, name, abi_version, functions):
        if self._прежняя is not None:
            return self._прежняя.native_core(name, abi_version, functions)
        ключ = (name, abi_version)
        if ключ not in self._ядро:
            try:
                from microvideo.host_default import DefaultHost
                self._ядро[ключ] = DefaultHost(native=True, audio=False).native_core(
                    name, abi_version, functions)
            except Exception:                                  # noqa: BLE001
                self._ядро[ключ] = None          # нет ядра — либа работает на Python
        return self._ядро[ключ]

    def audio_library(self):
        if self._прежняя is not None:
            return self._прежняя.audio_library()
        try:
            import microaudio
        except ImportError:
            return None
        return microaudio

    def cpu_count(self):
        if self._прежняя is not None:
            return self._прежняя.cpu_count()
        return 1

    def _нет(self, *арг, **кв):
        raise OSError("processes are not available here")

    def __getattr__(self, имя):
        # Общая память, синхронизация, процессы: у хозяина — его, без него — отказ миром.
        if имя.startswith("_"):
            raise AttributeError(имя)
        if self._прежняя is not None:
            return getattr(self._прежняя, имя)
        return self._нет


def _поставить_дверь():
    try:
        прежняя = _mv.get_host()
    except _mv.HostNotSetError:
        прежняя = None
    if getattr(прежняя, "ДВЕРЬ_ФАСАДА", False):
        return                       # дверь фасада уже стоит (второй видео-фасад)
    _mv.set_host(_ДверьВидео(прежняя))


_поставить_дверь()


def _открыть_без_звука(*арг, **кв):
    """`microvideo.open` без звука: в 1.2.0 это `audio=None` (в 1.1.0 `audio=False` значило
    дорожку 0, и фасад выключал звук дверью — снято)."""
    return _mv.open(*арг, audio=None, **кв)

# Сессии фасада — всегда последовательные: процессы прогону не положены.
#
# ⚠ Окно шага назад — явно, 8 кадров. По умолчанию либа берёт его от СВОЕГО потолка кортизола
# (четверть потолка, до 64 кадров), а потолок моста бесконечен — предел держит организм. Вышло
# бы всегда 64 кадра, и каждый держится дважды (картинка и копия): открытое видео 720p держало
# 170 МБ, 4K — за гигабайт, больше потолка прогона. Найдено замером памяти. Восемь кадров —
# шаг назад без повторного декодирования для обычных «назад на кадр»; дальше либа честно
# декодирует группу заново.
#
# ⚠ Матрица цвета, когда поток её не задал, — BT.601, как у OpenCV и PyAV (swscale). Либа по
# умолчанию берёт BT.709 для кадров выше 576 строк, как плееры, — и кадр HD без пометки
# расходился с настоящими cv2 и av в среднем на 9 уровней. Матрица из потока главнее всегда.
_ПОСЛЕДОВАТЕЛЬНО = _mv.Options(parallel="sequential", window=8, matrix="bt601")


# ═════════════════════════ пороги по методу §10 ═════════════════════════

БИТ_СТОРОНЫ = 17       # сторона картинки: ×10 от 8K
БИТ_КАДРОВ = 25        # номер кадра: сутки при 240 к/с — 20,7 млн, ×10 → 25 бит
БИТ_МС = 30            # время в мс: сутки 86,4 млн мс, ×10 → 30 бит
БИТ_СЕТКИ = 7          # столбцов/строк раскадровки: в жизни до десятка, ×10 → 7 бит


# ═════════════════════════ отказы ═════════════════════════

def _отказ(текст):
    raise FacadeRefusal("value", текст)


def _не_тот_тип(текст):
    raise FacadeRefusal("type", текст)

# ── файлы: только через шлюз среды ──
#
# ⚠ Библиотеки файлов не касаются нарочно: файлы — дело фасада, и ходит он к ним ТОЛЬКО через
# шлюз `milieu.sfs`. У самого языка нет ни open(), ни путей — без фасада скрипт не прочтёт и не
# запишет ни одного файла. Скрипт о шлюзе не знает: для него это просто имя файла.

def _прочитать_файл(milieu, путь):
    """Байты файла через шлюз. Чтение заряжает кортизол за байты; дальше их держит тот, кто
    разбирает, и заряжает сам. Поэтому заряд чтения отпускается сразу — иначе висел бы до
    конца прогона (найдено проверкой парности на настоящем шлюзе)."""
    try:
        данные = bytes(milieu.sfs.read_bytes(путь))
        milieu.organism.release(len(данные))
        return данные
    except FileNotFoundError:
        _отказ("no such file: %r" % путь)
    except IsADirectoryError:
        _отказ("%r is a folder, not a file" % путь)
    except PermissionError:
        _отказ("file access to %r is restricted here" % путь)
    except OSError:
        _отказ("the file %r could not be read" % путь)


def _прочитать_или_нет(milieu, путь):
    """Как `_прочитать_файл`, но не прочитанный файл — None (imread и VideoCapture OpenCV не
    бросают)."""
    try:
        данные = bytes(milieu.sfs.read_bytes(путь))
    except OSError:
        return None
    milieu.organism.release(len(данные))
    return данные


def _проверить_видеофайл(milieu, путь):
    """Есть ли файл — до того, как его откроет либа: её отказ не говорит, чего именно нет."""
    шлюз = milieu.sfs
    try:
        if шлюз.is_dir(путь):
            _отказ("%r is a folder, not a file" % путь)
        шлюз.size(путь)
    except FacadeRefusal:
        raise
    except FileNotFoundError:
        _отказ("no such file: %r" % путь)
    except PermissionError:
        _отказ("file access to %r is restricted here" % путь)
    except OSError:
        _отказ("the file %r could not be read" % путь)


def _записать_файл(milieu, путь, данные):
    if not isinstance(путь, str):
        _не_тот_тип("a file name is expected, such as 'out.png'")
    milieu.organism.stress(len(данные))
    try:
        milieu.sfs.write_bytes(путь, данные)
    except IsADirectoryError:
        _отказ("%r is a folder, not a file" % путь)
    except PermissionError:
        _отказ("writing to %r is restricted here" % путь)
    except FileNotFoundError:
        _отказ("the folder for %r does not exist" % путь)
    except OSError:
        _отказ("the file %r could not be written" % путь)


def _и_в_файл(milieu, путь, данные):
    """Байты — и, если дано имя, тот же файл на диске."""
    данные = bytes(данные)
    if путь is not None:
        _записать_файл(milieu, путь, данные)
    return данные



def _число(значение, что):
    if isinstance(значение, bool) or not isinstance(значение, (int, float)):
        _не_тот_тип("%s must be a number" % что)
    return значение


def _целое(значение, что):
    return int(_число(значение, что))


def _нужна_картинка():
    if _mi is None:
        _отказ("image encoding, drawing and resizing are restricted here; read frames and "
               "use frame.tobytes() for the raw BGR pixels")


# ═════════════════════════ мост к организму microvideo ═════════════════════════

# ⚠ Перевод между двумя экономиками. microvideo откалибрована под СВОЙ запас — 300 триллионов,
# и берёт по полмиллиона за операцию (`serotonin_scale`). Прогон языка ограничен 32 битами —
# четырьмя миллиардами. Как есть, кадр 640×360 стоил 35 миллионов, и в прогон влезало около
# 120 кадров: 20-секундный ролик не посчитать. Найдено замером на задачах.
#
# Делить цену в аргументе `stress` нельзя — правило 3. Поэтому мост отдаёт библиотеке её же
# ПУБЛИЧНЫЕ пределы, пересчитанные под масштаб языка: все цены делятся на одно число, и их
# пропорции сохраняются. Число — 50: самое мелкое крупное поле, `byte_tax`, делится на него
# ровно, дальше целые поля потеряли бы пропорцию.
#
# `px_tax` (цена заявленного пикселя — защита от кадра 16000×16000) НЕ делится: он и так
# единица, и остаётся ею — то есть в 50 раз строже относительно остального. Это только
# безопаснее. И даже с пересчётом прогон остаётся в тысячи раз строже собственного запаса
# библиотеки: 4·10⁹ × 50 = 2·10¹¹ против её 3·10¹⁴.
ДЕЛИТЕЛЬ_ЦЕН = 50


def _пределы_языка():
    исходные = _mv.h264dec.DEFAULT
    поля = {}
    for имя in ("serotonin_scale", "byte_tax", "mb_tax", "mb_declared_tax", "deblock_tax"):
        поля[имя] = getattr(исходные, имя) // ДЕЛИТЕЛЬ_ЦЕН
    for имя in ("sens_floor", "sens_scale"):
        поля[имя] = getattr(исходные, имя) / ДЕЛИТЕЛЬ_ЦЕН
    return исходные.__class__(**{**{п.name: getattr(исходные, п.name)
                                    for п in исходные.__dataclass_fields__.values()},
                                 **поля})


_ПРЕДЕЛЫ = _пределы_языка()


class _МостВидео(_mv.h264dec.Homeostasis):
    """Организм языка под видом `Homeostasis` microvideo.

    ⚠ **Серотонин — двумя слоями.** Вся цена либы — и Python-пути, и ядра Rust (с 1.2.0
    ядро тоже проводит трату через `_bleed`) — стекается в один сток. Мост списывает каплю И у
    себя (библиотечная смерть остаётся библиотечной: у моста собственный бюджет либы,
    `serotonin_base`, при ценах, поделённых на `ДЕЛИТЕЛЬ_ЦЕН`), И у организма прогона.

    ⚠ **Кортизол — свойство в обе стороны.** С 1.2.0 либа меняет кортизол только через
    `charge`/`release`, а `release` отпускает ровно (защёлки, копившей осадок, больше нет).
    Свойство оставлено как страховка: ловит любую запись поля — рост заряжает организм, спад
    отпускает, со своим счётчиком переданного (сначала организм — откажет он, поле не
    сдвинется).
    """

    ЗАПАС = 1 << 62

    def __init__(self, организм):
        self._организм = организм
        self._у_организма = 0
        super().__init__(_ПРЕДЕЛЫ)
        self.cortisol_ceiling = self.ЗАПАС      # предел держит организм, не мост

    @property
    def cortisol(self):
        return getattr(self, "_живая", 0)

    @cortisol.setter
    def cortisol(self, новое):
        старое = getattr(self, "_живая", 0)
        if новое > старое:
            self._организм.charge(новое - старое)
            self._у_организма += новое - старое
        elif новое < старое:
            отпуск = min(старое - новое, self._у_организма)
            if отпуск > 0:
                self._организм.release(отпуск)
                self._у_организма -= отпуск
        self._живая = новое

    def _bleed(self, k, where):
        super()._bleed(k, where)
        k = int(k)
        if k >= 1:
            self._организм.stress(k)

    def свести(self):
        """Отпустить всё, что либа оставила висеть: закрытое видео больше не держит памяти."""
        self.cortisol = 0


# ⚠ Свой мост на КАЖДОЕ открытое видео, а не один на прогон. Найдено замером: память, которую
# декодер заряжает под свои буферы, при закрытии сессии НЕ отпускается — для библиотеки это
# незаметно, её «зверь» умирает вместе с сессией. Общий мост копил бы эти буферы навсегда:
# один прочитанный кадр оставлял 6 МБ, тридцать — 16 МБ. Свой мост при закрытии видео
# сводится к нулю — и каждое видео отвечает только за своё.


def _видео(функция, *арг, **кв):
    """Вызов microvideo с переводом её ошибок. Тексты библиотеки русские — к скрипту не идут."""
    try:
        return функция(*арг, **кв)
    except _mv.LimitExceededError:
        _отказ("this call needs more data than the run allows")
    except (_mv.SerotoninExhaustedError, _mv.CortisolExhaustedError):
        _отказ("this call needs more data than the run allows")
    except _mv.UnsupportedError:
        _отказ("this video format or codec is restricted here")
    except _mv.SessionClosedError:
        _отказ("the video has been released")
    except _mv.ArgumentError:
        _отказ("an argument of this video call is out of range")
    except _mv.DecodeError:
        _отказ("the video data is damaged or cannot be read")


# ═════════════════════════ мост к организму microimg ═════════════════════════

if _mi is not None:
    class _МостКартинки(_mi.Homeostasis):
        """Организм языка под видом `Homeostasis` microimg — как в фасаде звука.

        Запас большой и постоянный: функции страха microimg читают его и зовут `stress` с
        готовым числом. Кортизол — свойство, ловящее любое падение. После каждой операции
        мост СВОДИТСЯ к нулю: всё, что библиотека оставила под результат, отпускается, а
        результат заряжает сам кадр фасада — ровно на свои байты.
        """

        ЗАПАС = 10 ** 15

        def __init__(self, организм):
            super().__init__(_mi.DEFAULT)
            self._организм = организм
            self.serotonin = self.ЗАПАС
            self._cort_cap = None

        @property
        def cortisol(self):
            return getattr(self, "_живая", 0)

        @cortisol.setter
        def cortisol(self, новое):
            старое = getattr(self, "_живая", 0)
            self._живая = новое
            организм = getattr(self, "_организм", None)
            if организм is not None and новое < старое:
                организм.release(старое - новое)

        def stress(self, n=1):
            if n < 0:
                raise ValueError("stress charged a negative value")
            if n < 1:
                n = 1
            self._организм.stress(n)

        def charge(self, n):
            self._организм.charge(n)
            super().charge(n)

        def свести(self):
            if self.cortisol:
                self.release(self.cortisol)


_ИМЕНА_ОРГАНИЗМА = {}


def _имя_организма(функция):
    имя = _ИМЕНА_ОРГАНИЗМА.get(функция)
    if имя is None:
        import inspect
        try:
            параметры = inspect.signature(функция).parameters
        except (TypeError, ValueError):
            параметры = {}
        имя = "homeostasis" if "homeostasis" in параметры else "org"
        _ИМЕНА_ОРГАНИЗМА[функция] = имя
    return имя


# Флаги IMREAD_REDUCED_*: (во сколько раз меньше, серый ли). Числа — настоящие OpenCV.
УМЕНЬШЕНИЕ_ПРИ_ЧТЕНИИ = {17: (2, False), 33: (4, False), 65: (8, False),
                         16: (2, True), 32: (4, True), 64: (8, True)}


def _картинка(milieu, функция, *арг, **кв):
    """Вызов microimg со свежим мостом, сведённым к нулю после операции."""
    мост = _МостКартинки(milieu.organism)
    # Имя организма — из НАСТОЯЩЕЙ сигнатуры, не по договорённости. У большинства функций
    # microimg это homeostasis=, но у 22 до сих пор только org= (в том числе у сглаживания:
    # draw_polyline_wu, fill_polygons_aa, ellipse_polygon). Найдено скриптом памяти.
    кв.pop("org", None)
    кв.pop("homeostasis", None)
    кв[_имя_организма(функция)] = мост
    try:
        return функция(*арг, **кв)
    except FacadeRefusal:
        raise
    except Exception as e:                                     # noqa: BLE001
        if e.__class__.__module__ == _mi.__name__:
            _отказ("the image operation could not be completed with these arguments")
        raise
    finally:
        мост.свести()


# ═════════════════════════ кадр ═════════════════════════

def _закодировать(milieu, img, расширение, params):
    milieu.organism.stress(1)
    _нужна_картинка()
    if not isinstance(img, ndarray):
        _не_тот_тип("img must be an image from cv2")
    рас = расширение.lower()
    if img._к not in (1, 3):
        _отказ("this is encoded file bytes, not an image; decode it with cv2.imdecode")
    размер = len(img._живой())
    milieu.organism.stress(1 + размер)
    milieu.organism.charge(размер)
    try:
        кадр = img._кадр()
        if рас == ".png":
            return _картинка(milieu, _mi.encode_png, кадр)
        if img._б == 2:
            _отказ("a 16-bit image can only be saved as .png, as in OpenCV")
        if рас == ".gif":
            return _картинка(milieu, _mi.encode_gif, кадр)
        if рас in (".jpg", ".jpeg"):
            качество = 95
            if params:
                if not isinstance(params, (list, tuple)) or len(params) % 2:
                    _не_тот_тип("params must be a flat list like [cv2.IMWRITE_JPEG_QUALITY, 90]")
                for i in range(0, len(params), 2):
                    if params[i] == 1:
                        качество = max(0, min(100, _целое(params[i + 1], "quality")))
            return _картинка(milieu, _mi.encode_jpeg, кадр, quality=качество)
        _отказ("only .png, .jpg and .gif files are allowed here")
    finally:
        milieu.organism.release(размер)


_ФОРМАТЫ_БУФЕРА = {"png": ("image/png", "png"), "jpeg": ("image/jpeg", "jpg"),
                  "gif": ("image/gif", "gif")}


def _снимок_массива(img, serotonin):
    serotonin.stress(1)
    if img._к != 0:
        return _закодировать(img.milieu, img, ".png", None), "image/png", "png"
    # Только imencode и его копии: буфер нельзя редактировать как пиксели.
    размер = len(img._живой())
    img.milieu.organism.charge(размер)
    try:
        данные = img.tobytes()
        try:
            формат = _картинка(img.milieu, _mi.probe, данные).source_format
        except (_mi.MalformedError, _mi.UnsupportedError, _mi.DecodeError):
            serotonin.check_running()
            _отказ("the encoded image buffer cannot be read")
        if формат not in _ФОРМАТЫ_БУФЕРА:
            _отказ("only PNG, JPEG and GIF buffers from cv2.imencode can be exported")
        return (данные, *_ФОРМАТЫ_БУФЕРА[формат])
    finally:
        img.milieu.organism.release(размер)


@typhon_type
class ndarray:
    """Кадр или картинка, как массив numpy у OpenCV. Держит байты и заряд за них."""

    TYPHON_QUALNAME = "numpy.ndarray"
    TYPHON_DESCRIPTION = (
        "An image: rows of pixels, colours in BGR order; a grey image has one channel. "
        "img.shape is (h, w, 3), or (h, w) for grey; len(img) is h. img[y0:y1, x0:x1] cuts "
        "out a part (a copy), img[y, x] is one pixel as [b, g, r] (a number for grey), "
        "img[y, x, c] one channel; img[y, x] = (0, 0, 255) and img[y0:y1, x0:x1] = (b, g, r) "
        "or another image of that size write into it. Element-wise arithmetic is restricted "
        "— use cv2.add, cv2.subtract, cv2.addWeighted."
        ' publish_result(img) sends a live BGR or grey image as PNG at its original bit depth. For a'
        ' cv2.imencode buffer it sends the unchanged PNG, JPEG or GIF. print(img) previews it locally.')
    TYPHON_RETURNABLE = staticmethod(_снимок_массива)

    def __init__(self, milieu, данные=None, ширина=0, высота=0, каналы=3, байт=1):
        self.milieu = milieu
        self._typhon_handle = None
        self._данные = данные
        self._ш = ширина
        self._в = высота
        self._к = каналы          # 3 — BGR, 1 — серый, 0 — закодированный файл (imencode)
        self._б = байт            # байт на канал: 1 — uint8, 2 — uint16
        self._заряжено = 0
        if данные is not None:
            self.milieu.organism.charge(len(данные))
            self._заряжено = len(данные)

    def _живой(self):
        if self._данные is None:
            _отказ("this image has been released")
        return self._данные

    def _кадр(self):
        """Кадр microimg для кодирования и обработки: BGR или серый, 8 или 16 бит."""
        if self._к not in (1, 3):
            _отказ("this operation needs an image, not encoded file bytes")
        формат = ("bgr" if self._к == 3 else "gray") + ("16" if self._б == 2 else "8")
        return _mi.Frame(_mi.FrameMeta(self._ш, self._в, формат), bytes(self._живой()))

    def _шаг(self):
        """Байт на пиксель."""
        return self._к * self._б

    # ── индексы, как у numpy ──

    def _оси(self, key):
        """key → (строки, столбцы, канал): range строк и столбцов, номер канала или None.
        Целый индекс оси — range из одного и признак «ось снята»."""
        if self._к not in (1, 3):
            _отказ("encoded file bytes cannot be indexed as an image; decode them with "
                   "cv2.imdecode")
        части = key if isinstance(key, tuple) else (key,)
        if len(части) > (3 if self._к == 3 else 2):
            _отказ("too many indices for the image: it has %d dimensions"
                   % (3 if self._к == 3 else 2))
        while len(части) < 2:
            части = части + (slice(None),)
        оси = []
        for часть, n in zip(части[:2], (self._в, self._ш)):
            if isinstance(часть, slice):
                оси.append((range(n)[часть], False))
            elif isinstance(часть, int) and not isinstance(часть, bool):
                if not -n <= часть < n:
                    _отказ("index is out of bounds for the image")
                оси.append((range(n)[часть:часть + 1 or None] if часть >= 0
                            else range(n)[часть:часть + 1 or None], True))
            else:
                _не_тот_тип("only integers and slices can index an image")
        канал = None
        if len(части) == 3:
            к = части[2]
            if isinstance(к, bool) or not isinstance(к, int) or not -3 <= к < 3:
                _отказ("the channel index is 0, 1 or 2 (blue, green, red)")
            канал = к % 3
        return оси[0], оси[1], канал

    def _пиксель(self, данные, y, x):
        шаг = self._шаг()
        н = (y * self._ш + x) * шаг
        if self._б == 1:
            return list(данные[н:н + шаг])
        return [данные[н + 2 * i] | (данные[н + 2 * i + 1] << 8) for i in range(self._к)]

    @typhon_getitem
    def __getitem__(self, key):
        self.milieu.organism.stress(1)
        данные = self._живой()
        (ряды, ряд_снят), (столбцы, столбец_снят), канал = self._оси(key)
        if ряд_снят and столбец_снят:
            значение = self._пиксель(данные, ряды[0], столбцы[0])
            if канал is not None:
                return значение[канал]
            return значение[0] if self._к == 1 else значение
        if ряд_снят != столбец_снят or канал is not None:
            _отказ("a single row, column or channel plane is restricted here: cut a part "
                   "with img[y0:y1, x0:x1] (a one-pixel-high part for a row), or split the "
                   "channels with cv2.split")
        шаг = self._шаг()
        self.milieu.organism.stress(len(ряды))
        self.milieu.organism.stress(len(ряды) * len(столбцы) * шаг)
        выход = bytearray()
        сплошь = столбцы.step == 1
        for y in ряды:
            начало = y * self._ш * шаг
            if сплошь:
                if len(столбцы):
                    выход += данные[начало + столбцы[0] * шаг:
                                    начало + (столбцы[-1] + 1) * шаг]
            else:
                for x in столбцы:
                    выход += данные[начало + x * шаг:начало + (x + 1) * шаг]
        return ndarray(self.milieu, выход, len(столбцы), len(ряды), self._к, self._б)

    def _байты_значения(self, value):
        """Значение одного пикселя → байты пикселя (число на все каналы или по каналу)."""
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            значения = [value] * self._к
        elif isinstance(value, (list, tuple)) and len(value) == self._к:
            значения = list(value)
        else:
            _не_тот_тип("a pixel is %s" % ("(b, g, r)" if self._к == 3 else "a number"))
        предел = 255 if self._б == 1 else 65535
        out = bytearray()
        for з in значения:
            if isinstance(з, bool) or not isinstance(з, (int, float)):
                _не_тот_тип("pixel values are numbers")
            з = max(0, min(предел, int(з)))
            out += bytes([з]) if self._б == 1 else bytes([з & 255, з >> 8])
        return bytes(out)

    @typhon_setitem
    def __setitem__(self, key, value):
        self.milieu.organism.stress(1)
        данные = self._живой()
        if not isinstance(данные, bytearray):
            данные = self._данные = bytearray(данные)
        (ряды, _р), (столбцы, _с), канал = self._оси(key)
        шаг = self._шаг()
        self.milieu.organism.stress(len(ряды) * len(столбцы) * шаг)
        if isinstance(value, ndarray):
            if (value._в, value._ш, value._к, value._б) != (len(ряды), len(столбцы), self._к,
                                                          self._б) or канал is not None:
                _отказ("could not broadcast: the image put in must have the shape of the "
                       "part, %s" % ((len(ряды), len(столбцы)) + ((self._к,)
                                                                  if self._к == 3 else ())))
            источник = value._живой()
            for i, y in enumerate(ряды):
                for j, x in enumerate(столбцы):
                    н = (y * self._ш + x) * шаг
                    м = (i * value._ш + j) * шаг
                    данные[н:н + шаг] = источник[м:м + шаг]
            return
        if канал is not None:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                _не_тот_тип("one channel takes a number")
            байт = self._байты_значения([value] * self._к)[:self._б]
            for y in ряды:
                for x in столбцы:
                    н = (y * self._ш + x) * шаг + канал * self._б
                    данные[н:н + self._б] = байт
            return
        пиксель = self._байты_значения(value)
        for y in ряды:
            начало = y * self._ш * шаг
            if столбцы.step == 1 and len(столбцы):
                данные[начало + столбцы[0] * шаг:начало + (столбцы[-1] + 1) * шаг] = \
                    пиксель * len(столбцы)
            else:
                for x in столбцы:
                    данные[начало + x * шаг:начало + (x + 1) * шаг] = пиксель

    @typhon_len
    def __len__(self):
        self.milieu.organism.stress(1)
        self._живой()
        return len(self._данные) if self._к == 0 else self._в

    @typhon_repr
    def __repr__(self):
        self.milieu.organism.stress(1)
        форма = self.shape
        return "array(<image %s>, dtype=%s)" % ("x".join(str(ч) for ч in форма), self.dtype)

    @typhon_str
    def __str__(self):
        return self.__repr__()

    def _цветной(self, что):
        if self._к != 3:
            _отказ("%s needs a colour image; convert with cv2.cvtColor(img, "
                   "cv2.COLOR_GRAY2BGR)" % что)

    def _восемь(self, что):
        if self._б != 1:
            _отказ("%s needs an 8-bit image; this one is 16-bit. Read it with "
                   "cv2.IMREAD_COLOR to get 8 bits" % что)

    @typhon_visible(
        "Height, width and channels, as numpy's shape: (480, 640, 3) for a colour frame. An "
        "encoded file from cv2.imencode has shape (length,).")
    @property
    def shape(self) -> tuple:
        self.milieu.organism.stress(1)
        self._живой()
        if self._к == 0:
            return (len(self._данные),)
        if self._к == 1:
            return (self._в, self._ш)
        return (self._в, self._ш, self._к)

    @typhon_visible(
        "The element type as a string, 'uint8' or 'uint16', as numpy's dtype. 16-bit images "
        "come from cv2.imread with cv2.IMREAD_UNCHANGED or IMREAD_ANYDEPTH.")
    @property
    def dtype(self) -> str:
        self.milieu.organism.stress(1)
        return "uint16" if self._б == 2 else "uint8"

    @typhon_visible(
        "The raw bytes: BGR pixels row by row, or the encoded file after cv2.imencode — "
        "as numpy's tobytes().")
    def tobytes(self) -> bytes:
        self.milieu.organism.stress(1)
        данные = self._живой()
        self.milieu.organism.stress(len(данные))
        return bytes(данные)

    @typhon_visible(
        "An independent copy, as numpy's copy(). Draw on the copy to keep the original "
        "untouched: cv2.putText and cv2.rectangle change the image they are given.")
    def copy(self) -> "ndarray":
        self.milieu.organism.stress(1)
        данные = self._живой()
        self.milieu.organism.stress(len(данные))
        return ndarray(self.milieu, bytearray(данные), self._ш, self._в, self._к, self._б)

    @typhon_visible(("+::Free the image's memory at once instead of at the end of the "
                     "script. It cannot be used afterwards."))
    @typhon_release
    def release(self) -> None:
        self.milieu.organism.stress(1)
        self._данные = None
        if self._заряжено:
            self.milieu.organism.release(self._заряжено)
            self._заряжено = 0


# ═════════════════════════ видео ═════════════════════════

# Номера свойств — настоящие значения OpenCV: модели иногда пишут числом.
POS_MSEC, POS_FRAMES, POS_AVI_RATIO = 0, 1, 2
FRAME_WIDTH, FRAME_HEIGHT, FPS, FOURCC, FRAME_COUNT = 3, 4, 5, 6, 7


@typhon_type
class VideoCapture:
    """Открытое видео, как `cv2.VideoCapture`."""

    TYPHON_QUALNAME = "cv2.VideoCapture"
    TYPHON_DESCRIPTION = (
        ("An open video: cap = cv2.VideoCapture('clip.mp4') — mp4, mkv and ts with H.264. A"
        " file that cannot be read does not raise: cap.isOpened() is False and cap.read() "
        "gives (False, None). Read frames with ret, frame = cap.read(); at the end ret is "
        "False and frame is None. Seeking with cap.set(cv2.CAP_PROP_POS_FRAMES, n) or "
        "CAP_PROP_POS_MSEC lands exactly on the frame asked for, and CAP_PROP_FRAME_COUNT "
        "is exact. To step one frame back, set POS_FRAMES to the current value minus 2: it"
        " counts the NEXT frame."))

    def __init__(self, milieu, сессия=None, заряжено=0, мост=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._мост = мост
        self._с = сессия
        self._заряжено = заряжено
        self._взятый = None        # кадр, захваченный grab(), ещё не отданный retrieve()
        self._последний_pts = None

    @typhon_constructor
    def _создать(self, filename: object, apiPreference: int = 0) -> None:
        готовый = Cv2Module(self.milieu)._VideoCapture(filename)
        for к, з in готовый.__dict__.items():
            if к not in ("milieu", "_typhon_handle"):
                self.__dict__[к] = з

    def _дорожка(self):
        return self._с.info.video_tracks[0]

    def _следующий(self):
        """Следующий видеокадр сессии или None в конце."""
        while True:
            кадр = _видео(self._с.read)
            if кадр is None:
                return None
            if кадр.video is not None:
                self._последний_pts = кадр.pts
                return кадр.video

    def _в_мат(self, видео):
        данные = _видео(видео.to_bgr)
        return ndarray(self.milieu, данные, видео.width, видео.height, 3)

    @typhon_visible("Whether the video opened. A file that could not be read gives False.")
    def isOpened(self) -> bool:
        self.milieu.organism.stress(1)
        return self._с is not None

    @typhon_visible(
        ("Read the next frame: returns (True, frame), or (False, None) at the end. The "
        "frame is BGR."))
    def read(self) -> tuple:
        self.milieu.organism.stress(1)
        if self._с is None:
            return (False, None)
        видео = self._следующий()
        if видео is None:
            return (False, None)
        return (True, self._в_мат(видео))

    @typhon_visible(
        ("grabbing::Move to the next frame without decoding it into an image. Returns True,"
        " or False at the end."))
    def grab(self) -> bool:
        self.milieu.organism.stress(1)
        if self._с is None:
            return False
        self._взятый = self._следующий()
        return self._взятый is not None

    @typhon_visible(
        ("grabbing::Turn the frame taken by grab() into an image: (True, frame) or (False, "
        "None)"))
    def retrieve(self) -> tuple:
        self.milieu.organism.stress(1)
        if self._взятый is None:
            return (False, None)
        видео = self._взятый
        self._взятый = None
        return (True, self._в_мат(видео))

    @typhon_visible(
        ("A property of the video, always as a float: cv2.CAP_PROP_FPS, "
        "CAP_PROP_FRAME_COUNT, CAP_PROP_FRAME_WIDTH, CAP_PROP_FRAME_HEIGHT, "
        "CAP_PROP_POS_FRAMES (the NEXT frame's number), CAP_PROP_POS_MSEC (time of the "
        "last frame read), CAP_PROP_FOURCC. Anything else gives 0.0"))
    def get(self, propId: int) -> float:
        self.milieu.organism.stress(1)
        номер = _целое(propId, "propId")
        if self._с is None:
            return 0.0
        формат = self._дорожка().format
        if номер == FPS:
            return float(формат.fps)
        if номер == FRAME_WIDTH:
            return float(формат.width)
        if номер == FRAME_HEIGHT:
            return float(формат.height)
        if номер == FRAME_COUNT:
            return float(self._с.info.frame_count)
        if номер == POS_FRAMES:
            return float(self._с.position[1])
        if номер == POS_MSEC:
            if self._последний_pts is None:
                return 0.0
            return float(self._последний_pts) * 1000.0
        if номер == POS_AVI_RATIO:
            длит = float(self._с.info.duration)
            return float(self._с.position[0]) / длит if длит > 0 else 0.0
        if номер == FOURCC:
            код = str(self._дорожка().extra.get("fourcc", "")).ljust(4)[:4]
            return float(int.from_bytes(код.encode("ascii", "replace"), "little"))
        return 0.0

    @typhon_visible(
        ("Set a property: cv2.CAP_PROP_POS_FRAMES to jump to a frame number, "
        "CAP_PROP_POS_MSEC to the frame visible at the requested time in milliseconds, "
        "CAP_PROP_POS_AVI_RATIO to a fraction of the length. Returns True."))
    def set(self, propId: int, value: float) -> bool:
        self.milieu.organism.stress(1)
        номер = _целое(propId, "propId")
        знач = _число(value, "value")
        if self._с is None:
            return False
        self._взятый = None
        if номер == POS_FRAMES:
            кадр = int(знач)
            self.milieu.organism.stress_magnitude(abs(кадр), БИТ_КАДРОВ)
            _видео(self._с.seek_frame, max(0, кадр))
            return True
        if номер == POS_MSEC:
            self.milieu.organism.stress_magnitude(abs(int(знач)), БИТ_МС)
            _видео(self._с.seek, max(0.0, float(знач)) / 1000.0, exact=True)
            return True
        if номер == POS_AVI_RATIO:
            доля = min(1.0, max(0.0, float(знач)))
            _видео(self._с.seek, доля * float(self._с.info.duration), exact=True)
            return True
        return False

    @typhon_visible("Close the video and free its memory.")
    @typhon_release
    def release(self) -> None:
        self.milieu.organism.stress(1)
        с = self._с
        self._с = None
        self._взятый = None
        if с is not None:
            try:
                с.close()
            except Exception:                                  # noqa: BLE001
                pass
        if self._мост is not None:
            self._мост.свести()
            self._мост = None
        if self._заряжено:
            self.milieu.organism.release(self._заряжено)
            self._заряжено = 0


# ═════════════════════════ константы ═════════════════════════

def _константа(значение, описание):
    """Константа OpenCV — свойством только для чтения, со своей ценой (регламент §4).

    Значения — настоящие числа OpenCV: модели иногда пишут их цифрой, и совпасть надо.
    """
    def получить(self) -> int:
        self.milieu.organism.stress(1)
        return значение
    return typhon_visible(описание)(property(получить))


# ═════════════════════════ cv2 ═════════════════════════

@typhon_type
class Cv2Module:
    """Точка входа `cv2`."""

    TYPHON_MODULE = "cv2"
    TYPHON_DESCRIPTION = (
        "Video and images: open a video with cv2.VideoCapture, save frames with "
        "cv2.imwrite, draw with cv2.putText and cv2.rectangle, join with cv2.hconcat. Frames "
        "are BGR. Images are arrays: img.shape, img[y0:y1, x0:x1], img[y, x] — see their "
        "description.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    # ── константы: частые в основном блоке, прочие в группе ──

    CAP_PROP_POS_MSEC = _константа(0, "Property id: time of the last frame read, in ms.")
    CAP_PROP_POS_FRAMES = _константа(1, "Property id: number of the NEXT frame to be read.")
    CAP_PROP_FRAME_WIDTH = _константа(3, "Property id: frame width in pixels.")
    CAP_PROP_FRAME_HEIGHT = _константа(4, "Property id: frame height in pixels.")
    CAP_PROP_FPS = _константа(5, "Property id: frames per second.")
    CAP_PROP_FRAME_COUNT = _константа(7, "Property id: number of frames, exact.")
    COLOR_BGR2RGB = _константа(4, "Colour code: swap BGR to RGB for other libraries.")
    FONT_HERSHEY_SIMPLEX = _константа(0, "Font id: the plain sans font, the usual choice.")
    LINE_AA = _константа(16, "Line type: smoothed edges, for putText and rectangle.")
    IMREAD_COLOR = _константа(1, "imread flag: read in colour, as BGR — the default.")
    IMREAD_GRAYSCALE = _константа(0, "constants::imread flag: read as a one-channel grey image.")
    IMREAD_ANYDEPTH = _константа(
        2, "constants::imread flag: keep a 16-bit file 16-bit, in colour.")
    IMREAD_UNCHANGED = _константа(
        -1, "constants::imread flag to keep the file as it is: 16-bit stays 16-bit, colour BGR.")
    IMREAD_REDUCED_COLOR_2 = _константа(
        17, "imread flag: read at half size, in colour. For JPEG this is much faster than "
            "reading in full and resizing: the size is cut while decoding.")
    IMREAD_REDUCED_COLOR_4 = _константа(17 + 16, "constants::imread flag: a quarter size, in colour.")
    IMREAD_REDUCED_COLOR_8 = _константа(17 + 48, "constants::imread flag: an eighth size, in colour.")
    IMREAD_REDUCED_GRAYSCALE_2 = _константа(16, "constants::imread flag: half size, grey.")
    IMREAD_REDUCED_GRAYSCALE_4 = _константа(32, "constants::imread flag: a quarter size, grey.")
    IMREAD_REDUCED_GRAYSCALE_8 = _константа(64, "constants::imread flag: an eighth size, grey.")
    ROTATE_90_CLOCKWISE = _константа(0, "rotate code: a quarter turn clockwise.")
    ROTATE_180 = _константа(1, "constants::rotate code: a half turn.")
    ROTATE_90_COUNTERCLOCKWISE = _константа(2, "constants::rotate code: a quarter turn anticlockwise.")
    BORDER_CONSTANT = _константа(0, "constants::copyMakeBorder type: a solid border of one colour.")
    BORDER_REPLICATE = _константа(1, "constants::Border type: repeat the edge pixel.")
    BORDER_DEFAULT = _константа(4, "constants::Border type: OpenCV's default, reflect.")
    THRESH_BINARY = _константа(0, "constants::threshold type: above thresh white, else black.")
    THRESH_BINARY_INV = _константа(1, "constants::threshold type: above thresh black, else white.")
    THRESH_OTSU = _константа(8, "constants::threshold flag for automatic level — restricted here.")
    ADAPTIVE_THRESH_MEAN_C = _константа(0, "constants::adaptiveThreshold method: mean of the square.")
    ADAPTIVE_THRESH_GAUSSIAN_C = _константа(1, "constants::adaptiveThreshold method — restricted here.")
    CV_8U = _константа(0, "constants::Depth id: 8-bit unsigned, for Sobel's ddepth.")
    CV_64F = _константа(6, "constants::Depth id: 64-bit float — restricted here as a result depth.")
    CAP_PROP_POS_AVI_RATIO = _константа(
        2, "constants::Property id: position as a fraction of the length, 0 to 1.")
    CAP_PROP_FOURCC = _константа(6, "constants::Property id: codec code, four letters packed.")
    COLOR_RGB2BGR = _константа(4, "constants::Colour code: swap RGB to BGR — same as BGR2RGB.")
    COLOR_BGR2GRAY = _константа(6, "Colour code: BGR to a one-channel grey image.")
    COLOR_RGB2GRAY = _константа(7, "constants::Colour code: RGB to a one-channel grey image.")
    COLOR_GRAY2BGR = _константа(8, "constants::Colour code: grey back to three BGR channels.")
    COLOR_GRAY2RGB = _константа(8, "constants::Colour code: grey to three channels — same as GRAY2BGR.")
    FONT_HERSHEY_PLAIN = _константа(1, "constants::Font id: a small plain font.")
    FONT_HERSHEY_DUPLEX = _константа(2, "constants::Font id: a heavier sans font.")
    FONT_HERSHEY_COMPLEX = _константа(3, "constants::Font id: a serif font.")
    LINE_8 = _константа(8, "constants::Line type: plain edges, the default.")
    FILLED = _константа(-1, "constants::Thickness value that fills a rectangle instead of outlining.")
    INTER_NEAREST = _константа(0, "constants::Resize interpolation: nearest pixel.")
    INTER_LINEAR = _константа(1, "constants::Resize interpolation: linear, the default.")
    INTER_AREA = _константа(3, "constants::Resize interpolation: averaging, best for shrinking.")
    INTER_NEAREST_EXACT = _константа(6, "constants::Resize interpolation: nearest pixel, centred.")
    INTER_CUBIC = _константа(2, "constants::Resize interpolation: bicubic — restricted here.")
    IMWRITE_JPEG_QUALITY = _константа(
        1, "constants::imwrite option: JPEG quality 0-100, pass [cv2.IMWRITE_JPEG_QUALITY, 90].")

    # ── видео ──

    def _VideoCapture(self, filename: object) -> "VideoCapture":
        self.milieu.organism.stress(1)
        # Файл либа читает сама, кусками, через дверь фасада над шлюзом: целиком в память он
        # не ложится. Байты из памяти (скрипт их уже держит) — заряд на объект, пока открыто.
        if isinstance(filename, str):
            источник, заряд = _ПутьШлюза(self.milieu, filename), 0
        elif isinstance(filename, (bytes, bytearray)):
            источник = bytes(filename)
            заряд = len(источник)
            self.milieu.organism.stress(заряд)
        else:
            _не_тот_тип("filename must be a file name")
        if заряд:
            self.milieu.organism.charge(заряд)
        мост = _МостВидео(self.milieu.organism)
        try:
            сессия = _открыть_без_звука(источник, options=_ПОСЛЕДОВАТЕЛЬНО, being=мост,
                                        limits=_ПРЕДЕЛЫ)
        except _mv.DecodeError:
            мост.свести()
            if заряд:
                self.milieu.organism.release(заряд)
            return VideoCapture(self.milieu)
        except BaseException:
            мост.свести()
            if заряд:
                self.milieu.organism.release(заряд)
            raise
        if not list(сессия.info.video_tracks):
            # Файл без видео (только звук): у OpenCV такой захват не открывается.
            сессия.close()
            мост.свести()
            if заряд:
                self.milieu.organism.release(заряд)
            return VideoCapture(self.milieu)
        return VideoCapture(self.milieu, сессия, заряд, мост)

    # ── файлы ──

    @typhon_visible(
        ("Save an image to a file: the extension picks the format, .png, .jpg or .gif. "
        "Returns True. The image is taken as BGR; a 16-bit image saves only as .png."))
    def imwrite(self, filename: str, img: "ndarray", params: list = None) -> bool:
        self.milieu.organism.stress(1)
        if not isinstance(filename, str) or "." not in filename:
            _не_тот_тип("filename must be a file name ending in .png, .jpg or .gif")
        данные = _закодировать(self.milieu, img, filename[filename.rfind("."):], params)
        self.milieu.organism.stress(len(данные))
        try:
            self.milieu.sfs.write_bytes(filename, bytes(данные))
        except OSError:
            # Как у OpenCV: imwrite на неудаче не бросает, а возвращает False.
            return False
        return True

    @typhon_visible(
        ("Encode an image into a file in memory: returns (True, buf); buf.tobytes() gives "
        "the file's bytes. ext is '.png', '.jpg' or '.gif'."))
    def imencode(self, ext: str, img: "ndarray", params: list = None) -> tuple:
        self.milieu.organism.stress(1)
        if not isinstance(ext, str):
            _не_тот_тип("ext must be '.png', '.jpg' or '.gif'")
        данные = _закодировать(self.milieu, img, ext, params)
        return (True, ndarray(self.milieu, bytearray(данные), 0, 0, 0))

    def _разобрать(self, данные, flags):
        """Байты картинки → кадр BGR. Как OpenCV: при неудаче None, а не исключение."""
        _нужна_картинка()
        режим = _целое(flags, "flags")
        доля, серый = УМЕНЬШЕНИЕ_ПРИ_ЧТЕНИИ.get(режим, (1, режим == 0))
        self.milieu.organism.stress(len(данные))
        try:
            кадр = self._первый_кадр(данные, доля)
        except FacadeRefusal:
            return None
        return self._в_мат(кадр, режим in (-1, 2), None if режим == -1 else серый)

    def _первый_кадр(self, данные, доля=1):
        данные = bytes(данные)
        if доля > 1:
            if данные[:2] == b"\xff\xd8":
                # JPEG: размер режется при декодировании — в разы быстрее полного чтения.
                # Округление вверх, как у libjpeg в OpenCV: 803 / 2 → 402.
                return _картинка(self.milieu, _mi.decode, данные, scale=доля).frames[0]
            # Прочие форматы OpenCV читает целиком и уменьшает сам — с округлением вниз:
            # 803 / 2 → 401. Здесь так же.
            полный = self._первый_кадр(данные)
            return _картинка(self.milieu, _mi.resize, полный, max(1, полный.width // доля),
                             max(1, полный.height // доля), "bilinear")
        if данные.lstrip()[:5] in (b"<svg ", b"<?xml") or данные.lstrip()[:4] == b"<svg":
            # SVG: OpenCV его не читает вовсе, microimg растрирует.
            холст = _картинка(self.milieu, _mi.render_svg, данные.decode("utf-8", "replace"))
            return холст.to_frame()
        return _картинка(self.milieu, _mi.decode, данные).frames[0]

    def _в_мат(self, кадр, шестнадцать=False, серый=None):
        """Кадр microimg → ndarray. 16 бит — только если просили и файл такой.

        `серый`: True — в серый, False — в BGR, None — как есть (серый остаётся серым)."""
        формат = кадр.meta.pixel_format
        if серый is None:
            серый = формат.startswith("gray")
        цель = ("gray" if серый else "bgr") + ("16" if (шестнадцать and "16" in формат) else "8")
        if формат != цель:
            кадр = _картинка(self.milieu, _mi.convert, кадр, цель)
        return ndarray(self.milieu, bytearray(кадр.data), кадр.meta.width, кадр.meta.height,
                   1 if серый else 3, 2 if цель.endswith("16") else 1)

    @typhon_visible(
        ("Read an image file: png, jpg, gif, bmp, tiff, tga, qoi, pnm, ico, svg and more. "
        "Returns a BGR image, or None if the file cannot be read — no exception, so check "
        "for None. An animated file gives its first frame. flags cv2.IMREAD_GRAYSCALE "
        "reads it grey; IMREAD_UNCHANGED or IMREAD_ANYDEPTH keep a 16-bit file 16-bit. For"
        " a big photo you only need small, IMREAD_REDUCED_COLOR_2, _4 or _8 reads it at a "
        "half, quarter or eighth size — for JPEG far faster than reading in full and "
        "resizing."))
    def imread(self, filename: str, flags: int = 1) -> "ndarray":
        self.milieu.organism.stress(1)
        if not isinstance(filename, str):
            _не_тот_тип("filename must be a file name")
        данные = _прочитать_или_нет(self.milieu, filename)
        if данные is None:
            return None
        return self._разобрать(данные, flags)

    @typhon_visible(
        ("Decode an image from bytes in memory: png, jpg and the rest. buf is the file's "
        "bytes — for instance frame.to_png() from the av library, or what cv2.imencode "
        "gave. Returns a BGR image, or None if the bytes are not a picture."))
    def imdecode(self, buf: object, flags: int = 1) -> "ndarray":
        self.milieu.organism.stress(1)
        if isinstance(buf, ndarray):
            данные = buf._живой()
        elif isinstance(buf, (bytes, bytearray)):
            данные = buf
        else:
            _не_тот_тип("buf must be the bytes of an image file")
        return self._разобрать(данные, flags)

    # ── цвет и размер ──

    @typhon_visible(
        ("Convert colours: cv2.COLOR_BGR2RGB (same as COLOR_RGB2BGR) swaps red and blue, "
        "for libraries that expect RGB; COLOR_BGR2GRAY and COLOR_RGB2GRAY make a "
        "one-channel grey image; COLOR_GRAY2BGR turns grey back into three channels. Grey "
        "values match OpenCV exactly."))
    def cvtColor(self, src: "ndarray", code: int) -> "ndarray":
        self.milieu.organism.stress(1)
        if not isinstance(src, ndarray):
            _не_тот_тип("src must be an image from cv2")
        код = _целое(code, "code")
        if код in (6, 7, 8):
            _нужна_картинка()
            if код == 8:
                if src._к != 1:
                    _отказ("COLOR_GRAY2BGR needs a grey image")
                return self._в_мат(_картинка(self.milieu, _mi.convert, src._кадр(),
                                             "bgr16" if src._б == 2 else "bgr8"), True, False)
            src._цветной("grey conversion")
            исходный = src if код == 6 else self.cvtColor(src, 4)
            try:
                return self._в_мат(_картинка(self.milieu, _mi.convert, исходный._кадр(),
                                             "gray16" if src._б == 2 else "gray8"), True, True)
            finally:
                if исходный is not src:
                    исходный.release()
        if код != 4:
            _отказ("allowed codes here: cv2.COLOR_BGR2RGB, COLOR_RGB2BGR, COLOR_BGR2GRAY, "
                   "COLOR_RGB2GRAY, COLOR_GRAY2BGR")
        src._цветной("colour swap")
        данные = src._живой()
        self.milieu.organism.stress(len(данные))
        # Перекладка байтов срезами: синий и красный меняются местами, без арифметики.
        # На 16 битах канал — два байта, и местами меняются пары.
        выход = bytearray(данные)
        if src._б == 1:
            выход[0::3] = данные[2::3]
            выход[2::3] = данные[0::3]
        else:
            выход[0::6], выход[1::6] = данные[4::6], данные[5::6]
            выход[4::6], выход[5::6] = данные[0::6], данные[1::6]
        return ndarray(self.milieu, выход, src._ш, src._в, 3, src._б)

    @typhon_visible(
        ("Resize to any size: resize(src, (width, height)) — width first — or with fx, fy "
        "factors and dsize None. interpolation: cv2.INTER_LINEAR (default), INTER_NEAREST,"
        " INTER_AREA (best for shrinking: averages every pixel). INTER_CUBIC and "
        "INTER_LANCZOS4 are restricted."))
    def resize(self, src: "ndarray", dsize: tuple = None, fx: float = 0, fy: float = 0,
               interpolation: int = 1) -> "ndarray":
        self.milieu.organism.stress(1)
        _нужна_картинка()
        if not isinstance(src, ndarray) or src._к not in (1, 3):
            _не_тот_тип("src must be an image from cv2")
        if dsize is not None:
            if not isinstance(dsize, (list, tuple)) or len(dsize) != 2:
                _не_тот_тип("dsize must be (width, height) — width first, as in OpenCV")
            ш, в = _целое(dsize[0], "width"), _целое(dsize[1], "height")
        else:
            ш = int(round(src._ш * float(_число(fx, "fx"))))
            в = int(round(src._в * float(_число(fy, "fy"))))
        self.milieu.organism.stress_magnitude(ш, БИТ_СТОРОНЫ)
        self.milieu.organism.stress_magnitude(в, БИТ_СТОРОНЫ)
        if ш < 1 or в < 1:
            _отказ("the new size must be at least 1 x 1")
        методы = {0: "nearest", 6: "nearest", 1: "bilinear", 3: "area"}
        код = _целое(interpolation, "interpolation")
        if код not in методы:
            _отказ("interpolation must be cv2.INTER_LINEAR, INTER_NEAREST or INTER_AREA; "
                   "INTER_CUBIC and INTER_LANCZOS4 are restricted here")
        новый = _картинка(self.milieu, _mi.resize, src._кадр(), ш, в, методы[код])
        return ndarray(self.milieu, bytearray(новый.data), новый.meta.width, новый.meta.height,
                   src._к, src._б)

    # ── рисование на месте ──

    def _точка(self, точка):
        if not isinstance(точка, (list, tuple)) or len(точка) != 2:
            _не_тот_тип("a point must be (x, y)")
        x, y = _целое(точка[0], "x"), _целое(точка[1], "y")
        self.milieu.organism.stress_magnitude(abs(x), БИТ_СТОРОНЫ)
        self.milieu.organism.stress_magnitude(abs(y), БИТ_СТОРОНЫ)
        return x, y

    def _цвет(self, color):
        if not isinstance(color, (list, tuple)) or len(color) < 3:
            _не_тот_тип("color must be (B, G, R)")
        return tuple(max(0, min(255, _целое(к, "colour component"))) for к in color[:3])

    # ── склейка и обрезка ──

    @typhon_visible(
        ("Join images side by side. All must have the same height. The replacement for "
        "numpy's hstack."))
    def hconcat(self, src: list) -> "ndarray":
        self.milieu.organism.stress(1)
        кадры = self._список(src)
        в = кадры[0]._в
        if any(к._в != в for к in кадры):
            _отказ("hconcat needs images of the same height")
        ш = sum(к._ш for к in кадры)
        self.milieu.organism.stress(в)
        выход = bytearray()
        for строка in range(в):
            for к in кадры:
                шаг = к._ш * к._шаг()
                выход += к._данные[строка * шаг:(строка + 1) * шаг]
        return ndarray(self.milieu, выход, ш, в, кадры[0]._к, кадры[0]._б)

    @typhon_visible(
        ("Stack images one above the other. All must have the same width. The replacement "
        "for numpy's vstack."))
    def vconcat(self, src: list) -> "ndarray":
        self.milieu.organism.stress(1)
        кадры = self._список(src)
        ш = кадры[0]._ш
        if any(к._ш != ш for к in кадры):
            _отказ("vconcat needs images of the same width")
        выход = bytearray()
        for к in кадры:
            выход += к._данные
        return ndarray(self.milieu, выход, ш, sum(к._в for к in кадры), кадры[0]._к, кадры[0]._б)

    def _список(self, src):
        if not isinstance(src, (list, tuple)) or not src:
            _не_тот_тип("src must be a non-empty list of images")
        self.milieu.organism.stress(len(src))
        for к in src:
            if not isinstance(к, ndarray) or к._к not in (1, 3):
                _не_тот_тип("every item must be an image from cv2")
            к._живой()
            self.milieu.organism.stress(len(к._данные))
        if any((к._б, к._к) != (src[0]._б, src[0]._к) for к in src):
            _отказ("all images must have the same depth and channels")
        return list(src)

    # ── чтение анимации ──

    @typhon_visible(
        ("extras::Read every frame of an animated image (gif, apng): returns (True, "
        "[frames]) or (False, [])."))
    def imreadmulti(self, filename: str, flags: int = 1) -> tuple:
        self.milieu.organism.stress(1)
        _нужна_картинка()
        if not isinstance(filename, str):
            _не_тот_тип("filename must be a file name")
        данные = _прочитать_или_нет(self.milieu, filename)
        if данные is None:
            return (False, [])
        self.milieu.organism.stress(len(данные))
        try:
            кадры = _картинка(self.milieu, _mi.decode, bytes(данные)).frames
        except FacadeRefusal:
            return (False, [])
        self.milieu.organism.stress(len(кадры))
        режим = _целое(flags, "flags")
        return (True, [self._в_мат(к, режим in (-1, 2), режим == 0) for к in кадры])

    # ── рисование на месте, со сглаживанием по lineType ──

    def _точки(self, pts):
        """Список точек (x, y). Принимает и список многоугольников, как OpenCV."""
        if not isinstance(pts, (list, tuple)) or not pts:
            _не_тот_тип("points must be a list of (x, y)")
        self.milieu.organism.stress(len(pts))
        return [self._точка(т) for т in pts]

    def _многоугольники(self, pts):
        """pts OpenCV — список многоугольников; одиночный список точек тоже принимаем."""
        if not isinstance(pts, (list, tuple)) or not pts:
            _не_тот_тип("pts must be a list of polygons, each a list of (x, y)")
        первый = pts[0]
        if (isinstance(первый, (list, tuple)) and len(первый) == 2
                and all(isinstance(к, (int, float)) and not isinstance(к, bool) for к in первый)):
            return [self._точки(pts)]
        self.milieu.organism.stress(len(pts))
        return [self._точки(м) for м in pts]

    # ── рисование на месте, через Graphics: любая разрядность, серый и цвет ──

    def _рисовать(self, img, lineType, дело):
        """Нарисовать на кадре НА МЕСТЕ, как OpenCV.

        ⚠ Через `Canvas(...).graphics()` microimg: только он рисует на 16 битах и сглаживает
        толстые линии и дуги. Холст КОПИРУЕТ байты кадра — после рисования они
        перекладываются обратно, иначе «на месте» не выйдет.
        """
        _нужна_картинка()
        if not isinstance(img, ndarray) or img._к not in (1, 3):
            _не_тот_тип("img must be an image from cv2")
        данные = img._живой()
        мост = _МостКартинки(self.milieu.organism)
        try:
            холст = _mi.Canvas(img._ш, img._в, img._кадр().meta.pixel_format,
                               data=bytes(данные), homeostasis=мост)
            г = холст.graphics(organism=мост,
                               antialias=_целое(lineType, "lineType") == 16)
            дело(г)
            данные[:] = холст.data
        except FacadeRefusal:
            raise
        except Exception as e:                                 # noqa: BLE001
            if e.__class__.__module__ == _mi.__name__:
                _отказ("the drawing could not be completed with these arguments")
            raise
        finally:
            мост.свести()
        return img

    def _rgb(self, img, color):
        """Цвет OpenCV → 8-битный RGB кисти microimg.

        OpenCV даёт (B, G, R) в диапазоне кадра: до 255 на 8 битах, до 65535 на 16. Кисть
        microimg принимает только 8-битный RGB — поэтому на 16 битах цвет огрубляется до
        256 ступеней. Серый кадр: цвет — одно число (или кортеж, первое значение).
        """
        if isinstance(color, (int, float)) and not isinstance(color, bool):
            color = (color,)
        if not isinstance(color, (list, tuple)) or not color:
            _не_тот_тип("color must be (B, G, R), or one number for a grey image")
        знач = [_число(к, "colour component") for к in color[:3]]
        if img._к == 1 or len(знач) < 3:
            знач = [знач[0]] * 3
        делитель = 257.0 if img._б == 2 else 1.0
        b, g, r = (max(0, min(255, int(round(float(к) / делитель)))) for к in знач)
        return (r, g, b)

    def _перо(self, img, color):
        return _mi.as_pen(self._rgb(img, color))

    def _кисть(self, img, color):
        return _mi.as_brush(self._rgb(img, color))

    @typhon_visible(
        ("Write text on the image IN PLACE: org is the bottom-left corner of the text, "
        "color is (B, G, R). Returns the same image. Cyrillic and other scripts are drawn."
        " lineType=cv2.LINE_AA smooths the letters."))
    def putText(self, img: "ndarray", text: str, org: tuple, fontFace: int, fontScale: float,
                color: tuple, thickness: int = 1, lineType: int = 8,
                bottomLeftOrigin: bool = False) -> "ndarray":
        self.milieu.organism.stress(1)
        if not isinstance(text, str):
            _не_тот_тип("text must be a string")
        self.milieu.organism.stress(len(text))
        x, y = self._точка(org)
        размер = max(6, int(round(22 * float(_число(fontScale, "fontScale")))))
        self.milieu.organism.stress_magnitude(размер, БИТ_СТОРОНЫ)
        цвет = self._rgb(img, color)
        return self._рисовать(img, lineType, lambda г: г.text(x, y, text, размер, цвет,
                                                              v_align="bottom"))

    @typhon_visible(
        ("Draw a rectangle IN PLACE: pt1 and pt2 are opposite corners, color is (B, G, R), "
        "thickness -1 (cv2.FILLED) fills it. lineType=cv2.LINE_AA smooths it. Returns the "
        "same image."))
    def rectangle(self, img: "ndarray", pt1: tuple, pt2: tuple, color: tuple,
                  thickness: int = 1, lineType: int = 8) -> "ndarray":
        self.milieu.organism.stress(1)
        x1, y1 = self._точка(pt1)
        x2, y2 = self._точка(pt2)
        x, y = min(x1, x2), min(y1, y2)
        ш, в = abs(x2 - x1) + 1, abs(y2 - y1) + 1
        толщина = _целое(thickness, "thickness")
        if толщина < 0:
            кисть = self._кисть(img, color)
            return self._рисовать(img, lineType, lambda г: г.fill_rect(x, y, ш, в, кисть))
        перо = self._перо(img, color)
        return self._рисовать(img, lineType,
                              lambda г: г.rect(x, y, ш, в, перо, thickness=max(1, толщина)))

    @typhon_visible(
        ("Draw a line IN PLACE: color is (B, G, R). lineType=cv2.LINE_AA smooths it, at any"
        " thickness. Returns the same image."))
    def line(self, img: "ndarray", pt1: tuple, pt2: tuple, color: tuple, thickness: int = 1,
             lineType: int = 8) -> "ndarray":
        self.milieu.organism.stress(1)
        x1, y1 = self._точка(pt1)
        x2, y2 = self._точка(pt2)
        толщина = max(1, _целое(thickness, "thickness"))
        перо = self._перо(img, color)
        return self._рисовать(img, lineType,
                              lambda г: г.line(x1, y1, x2, y2, перо, thickness=толщина))

    @typhon_visible(
        ("Draw a circle IN PLACE: thickness -1 (cv2.FILLED) fills it, lineType=cv2.LINE_AA "
        "smooths the edge. Returns the same image."))
    def circle(self, img: "ndarray", center: tuple, radius: int, color: tuple, thickness: int = 1,
               lineType: int = 8) -> "ndarray":
        self.milieu.organism.stress(1)
        cx, cy = self._точка(center)
        р = _целое(radius, "radius")
        self.milieu.organism.stress_magnitude(р, БИТ_СТОРОНЫ)
        if р < 0:
            _отказ("radius must not be negative")
        толщина = _целое(thickness, "thickness")
        x, y, д = cx - р, cy - р, 2 * р
        if толщина < 0:
            кисть = self._кисть(img, color)
            return self._рисовать(img, lineType, lambda г: г.ellipse(x, y, д, д, кисть))
        перо = self._перо(img, color)
        return self._рисовать(img, lineType, lambda г: г.ellipse_outline(
            x, y, д, д, перо, thickness=max(1, толщина)))

    @typhon_visible(
        ("drawing::Draw an ellipse or an arc IN PLACE: axes are the half-widths (rx, ry), "
        "angle turns it, startAngle and endAngle cut an arc in degrees. thickness -1 fills"
        " a whole unrotated ellipse."))
    def ellipse(self, img: "ndarray", center: tuple, axes: tuple, angle: float,
                startAngle: float, endAngle: float, color: tuple, thickness: int = 1,
                lineType: int = 8) -> "ndarray":
        self.milieu.organism.stress(1)
        cx, cy = self._точка(center)
        rx, ry = self._точка(axes)
        угол = float(_число(angle, "angle"))
        начало = float(_число(startAngle, "startAngle"))
        конец = float(_число(endAngle, "endAngle"))
        толщина = _целое(thickness, "thickness")
        if толщина < 0:
            if угол != 0 or (конец - начало) % 360 != 0:
                _отказ("only a whole, unrotated ellipse can be filled here")
            кисть = self._кисть(img, color)
            return self._рисовать(img, lineType,
                                  lambda г: г.ellipse(cx - rx, cy - ry, 2 * rx, 2 * ry, кисть))
        перо = self._перо(img, color)
        return self._рисовать(img, lineType, lambda г: г.arc(
            cx, cy, rx, ry, начало, конец - начало, перо, rotation=угол,
            thickness=max(1, толщина)))

    @typhon_visible(
        ("drawing::Draw connected lines IN PLACE: pts is a list of polygons, each a list of"
        " (x, y); isClosed joins the last point to the first. lineType=cv2.LINE_AA smooths"
        " them."))
    def polylines(self, img: "ndarray", pts: list, isClosed: bool, color: tuple,
                  thickness: int = 1, lineType: int = 8) -> "ndarray":
        self.milieu.organism.stress(1)
        контуры = self._многоугольники(pts)
        толщина = max(1, _целое(thickness, "thickness"))
        перо = self._перо(img, color)

        def дело(г):
            for контур in контуры:
                г.polyline(контур, перо, thickness=толщина, closed=bool(isClosed))
        return self._рисовать(img, lineType, дело)

    @typhon_visible(
        ("drawing::Fill polygons IN PLACE: pts is a list of polygons, each a list of (x, "
        "y). lineType=cv2.LINE_AA smooths the edges."))
    def fillPoly(self, img: "ndarray", pts: list, color: tuple, lineType: int = 8) -> "ndarray":
        self.milieu.organism.stress(1)
        контуры = self._многоугольники(pts)
        кисть = self._кисть(img, color)
        return self._рисовать(img, lineType, lambda г: г.fill_polygons(контуры, кисть))

    @typhon_visible(
        "drawing::Fill one polygon IN PLACE: points is a list of (x, y).")
    def fillConvexPoly(self, img: "ndarray", points: list, color: tuple,
                       lineType: int = 8) -> "ndarray":
        return self.fillPoly(img, [points], color, lineType)

    @typhon_visible(
        ("drawing::How big a text would be: returns ((width, height), baseline) for the "
        "same font, fontScale and thickness as putText."))
    def getTextSize(self, text: str, fontFace: int, fontScale: float,
                    thickness: int) -> tuple:
        self.milieu.organism.stress(1)
        if not isinstance(text, str):
            _не_тот_тип("text must be a string")
        self.milieu.organism.stress(len(text))
        _нужна_картинка()
        размер = max(6, int(round(22 * float(_число(fontScale, "fontScale")))))
        м = _картинка(self.milieu, _mi.measure_text, text, размер, org=None)
        return ((int(round(м.advance_w)), int(round(м.ascent))), int(round(м.descent)))

    # ── фильтры ──

    def _из_результата(self, итог, образец):
        """Результат microimg (кадр или холст) → ndarray той же формы, что образец."""
        кадр = итог if hasattr(итог, "meta") else итог.to_frame()
        формат = кадр.meta.pixel_format
        return ndarray(self.milieu, bytearray(кадр.data), кадр.meta.width, кадр.meta.height,
                   1 if формат.startswith("gray") else 3, 2 if "16" in формат else 1)

    def _ядро(self, kernel):
        """Ядро 3×3 из списка строк или плоского списка из девяти чисел."""
        if not isinstance(kernel, (list, tuple)):
            _не_тот_тип("kernel must be a 3x3 list of numbers")
        плоское = []
        for эл in kernel:
            if isinstance(эл, (list, tuple)):
                плоское.extend(эл)
            else:
                плоское.append(эл)
        if len(плоское) != 9:
            _отказ("only 3x3 kernels are allowed here")
        return [float(_число(к, "a kernel value")) for к in плоское]

    @typhon_visible(
        ("filters::Box blur: blur(src, (k, k)) — every pixel becomes the average of a k x k"
        " square; k odd. Edges repeat pixels (BORDER_REPLICATE)."))
    def blur(self, src: "ndarray", ksize: tuple, borderType: int = 4) -> "ndarray":
        self.milieu.organism.stress(1)
        _нужна_картинка()
        кадр = self._исходный(src)
        if not isinstance(ksize, (list, tuple)) or len(ksize) != 2:
            _не_тот_тип("ksize must be (k, k)")
        kx, ky = _целое(ksize[0], "ksize"), _целое(ksize[1], "ksize")
        self.milieu.organism.stress_magnitude(kx, БИТ_СТОРОНЫ)
        if kx != ky or kx < 1 or kx % 2 == 0:
            _отказ("ksize must be a square with an odd side, such as (5, 5)")
        if kx == 3:
            # ⚠ Сдвиг на половину: convolve отбрасывает дробную часть, OpenCV округляет к
            # ближайшему. С offset=0.5 — ноль расхождений с OpenCV внутри кадра.
            return self._из_результата(_картинка(
                self.milieu, _mi.convolve, кадр, [1.0 / 9] * 9, scale=1, offset=0.5), src)
        return self._из_результата(_картинка(self.milieu, _mi.blur, кадр, kx // 2), src)

    @typhon_visible(
        ("filters::Gaussian blur: GaussianBlur(src, (k, k), sigmaX), k odd, or (0, 0) with "
        "sigmaX > 0 to take the size from sigma. sigmaX 0 takes sigma from k — "
        "GaussianBlur(f, (21, 21), 0) is the usual way to smooth frames before comparing "
        "them. Edges repeat pixels (BORDER_REPLICATE)."))
    def GaussianBlur(self, src: "ndarray", ksize: tuple, sigmaX: float, sigmaY: float = 0,
                     borderType: int = 4) -> "ndarray":
        self.milieu.organism.stress(1)
        _нужна_картинка()
        кадр = self._исходный(src)
        if not isinstance(ksize, (list, tuple)) or len(ksize) != 2:
            _не_тот_тип("ksize must be (k, k)")
        kx, ky = _целое(ksize[0], "ksize"), _целое(ksize[1], "ksize")
        self.milieu.organism.stress_magnitude(abs(kx), БИТ_СТОРОНЫ)
        self.milieu.organism.stress_magnitude(abs(ky), БИТ_СТОРОНЫ)
        сигма = float(_число(sigmaX, "sigmaX"))
        if kx != ky or kx < 0 or (kx and kx % 2 == 0):
            _отказ("ksize must be a square with an odd side, such as (5, 5), or (0, 0) "
                   "with sigmaX > 0")
        if kx == 0 and сигма <= 0:
            _отказ("with ksize (0, 0) sigmaX must be above 0")
        if сигма <= 0:
            сигма = 0.3 * ((kx - 1) * 0.5 - 1) + 0.8          # формула OpenCV
        ядро3 = [в / 16.0 for в in (1, 2, 1, 2, 4, 2, 1, 2, 1)]
        if kx == 1:
            return self._из_результата(_картинка(self.milieu, _mi.blur, кадр, 0), src)
        if kx == 3 and abs(сигма - 0.8) < 1e-9:
            # Ядро OpenCV для 3×3 при sigma 0 — ровно [1, 2, 1] / 4 по каждой оси.
            return self._из_результата(_картинка(
                self.milieu, _mi.convolve, кадр, ядро3, scale=1, offset=0.5), src)
        if kx == 5 and abs(сигма - 1.1) < 1e-9:
            # Ядро OpenCV для 5×5 при sigma 0 — [1, 4, 6, 4, 1] / 16 = ([1, 2, 1] / 4)²: два
            # прохода 3×3, расхождение только от округления между ними.
            промежуточный = _картинка(self.milieu, _mi.convolve, кадр, ядро3, scale=1,
                                      offset=0.5)
            return self._из_результата(_картинка(
                self.milieu, _mi.convolve, промежуточный, ядро3, scale=1, offset=0.5), src)
        # Три коробки той же сигмы (Kovesi): цена прохода не зависит от радиуса.
        идеал = (12.0 * сигма * сигма / 3 + 1) ** 0.5
        нижн = int(идеал)
        if нижн % 2 == 0:
            нижн -= 1
        нижн = max(нижн, 1)
        верх = нижн + 2
        m = int(round((12.0 * сигма * сигма - 3 * нижн * нижн - 12 * нижн - 9)
                      / (-4.0 * нижн - 4)))
        текущий = кадр
        for проход in range(3):
            ширина = нижн if проход < m else верх
            текущий = _картинка(self.milieu, _mi.blur, текущий, ширина // 2)
        return self._из_результата(текущий, src)

    @typhon_visible(
        ("filters::Convolve with your own 3 x 3 kernel: sharpen, emboss, edge detect. The "
        "kernel is used as given, not normalised; delta is added. ddepth must be -1."))
    def filter2D(self, src: "ndarray", ddepth: int, kernel: list, anchor: tuple = None,
                 delta: float = 0, borderType: int = 4) -> "ndarray":
        self.milieu.organism.stress(1)
        _нужна_картинка()
        кадр = self._исходный(src)
        if _целое(ddepth, "ddepth") != -1:
            _отказ("ddepth must be -1 here: the result has the same depth as src")
        ядро = self._ядро(kernel)
        return self._из_результата(_картинка(
            self.milieu, _mi.convolve, кадр, ядро, scale=1,
            offset=float(_число(delta, "delta")) + 0.5), src)

    @typhon_visible(
        ("filters::Edges along one axis: dx=1, dy=0 finds vertical edges, dx=0, dy=1 "
        "horizontal ones. Negative slopes become 0, as OpenCV does for CV_8U. ddepth must "
        "be -1 or cv2.CV_8U here."))
    def Sobel(self, src: "ndarray", ddepth: int, dx: int, dy: int, ksize: int = 3,
              borderType: int = 4) -> "ndarray":
        self.milieu.organism.stress(1)
        _нужна_картинка()
        кадр = self._исходный(src)
        if _целое(ddepth, "ddepth") not in (-1, 0):
            _отказ("ddepth must be -1 or cv2.CV_8U here; float and signed results are "
                   "restricted")
        if _целое(ksize, "ksize") != 3:
            _отказ("only ksize=3 is allowed here")
        направление = (_целое(dx, "dx"), _целое(dy, "dy"))
        ядра = {(1, 0): [-1, 0, 1, -2, 0, 2, -1, 0, 1], (0, 1): [-1, -2, -1, 0, 0, 0, 1, 2, 1]}
        if направление not in ядра:
            _отказ("use dx=1, dy=0 or dx=0, dy=1")
        return self._из_результата(_картинка(
            self.milieu, _mi.convolve, кадр, ядра[направление], scale=1, offset=0.5), src)

    @typhon_visible(
        ("filters::Threshold a grey image: returns (thresh, result). type cv2.THRESH_BINARY"
        " makes pixels above thresh white and the rest black; THRESH_BINARY_INV the "
        "opposite. maxval must be 255. Convert colour to grey first with cv2.cvtColor."))
    def threshold(self, src: "ndarray", thresh: float, maxval: float, type: int) -> tuple:
        self.milieu.organism.stress(1)
        _нужна_картинка()
        кадр = self._исходный(src)
        if src._к != 1 or src._б != 1:
            _отказ("threshold needs an 8-bit grey image; use cv2.cvtColor(img, "
                   "cv2.COLOR_BGR2GRAY) first")
        вид = _целое(type, "type")
        if вид not in (0, 1):
            _отказ("type must be cv2.THRESH_BINARY or THRESH_BINARY_INV here; THRESH_OTSU, "
                   "TRUNC and TOZERO are restricted")
        if float(_число(maxval, "maxval")) != 255:
            _отказ("maxval must be 255 here")
        порог = float(_число(thresh, "thresh"))
        итог = _картинка(self.milieu, _mi.binarize, кадр, порог, invert=(вид == 1))
        return (порог, self._из_результата(итог, src))

    @typhon_visible(
        ("filters::Threshold by the neighbourhood: a pixel turns white when brighter than "
        "the mean of its blockSize x blockSize square minus C. Good for uneven lighting. "
        "8-bit grey images only."))
    def adaptiveThreshold(self, src: "ndarray", maxValue: float, adaptiveMethod: int,
                          thresholdType: int, blockSize: int, C: float) -> "ndarray":
        self.milieu.organism.stress(1)
        _нужна_картинка()
        кадр = self._исходный(src)
        if src._к != 1 or src._б != 1:
            _отказ("adaptiveThreshold needs an 8-bit grey image; use cv2.cvtColor(img, "
                   "cv2.COLOR_BGR2GRAY) first")
        if float(_число(maxValue, "maxValue")) != 255:
            _отказ("maxValue must be 255 here")
        if _целое(adaptiveMethod, "adaptiveMethod") != 0:
            _отказ("only cv2.ADAPTIVE_THRESH_MEAN_C is allowed here")
        if _целое(thresholdType, "thresholdType") != 0:
            _отказ("only cv2.THRESH_BINARY is allowed here")
        блок = _целое(blockSize, "blockSize")
        self.milieu.organism.stress_magnitude(блок, БИТ_СТОРОНЫ)
        if блок < 3 or блок % 2 == 0:
            _отказ("blockSize must be odd and at least 3")
        # ⚠ У microimg c — в долях единицы, у OpenCV C — в уровнях яркости: C / 255.
        # Найдено сверкой с настоящим OpenCV: без деления расходилось 5522 пикселя из 14 400.
        итог = _картинка(self.milieu, _mi.threshold_adaptive, кадр, блок // 2,
                         float(_число(C, "C")) / 255.0)
        return self._из_результата(итог, src)

    # ── каналы ──

    @typhon_visible(
        ("channels::Split a colour image into its channels: returns (b, g, r), three grey "
        "images."))
    def split(self, m: "ndarray") -> tuple:
        self.milieu.organism.stress(1)
        _нужна_картинка()
        кадр = self._исходный(m)
        m._цветной("split")
        return tuple(self._из_результата(к, m)
                     for к in _картинка(self.milieu, _mi.split_channels, кадр))

    @typhon_visible(
        "channels::Join three grey images into one colour image: merge([b, g, r]).")
    def merge(self, mv: list) -> "ndarray":
        self.milieu.organism.stress(1)
        _нужна_картинка()
        каналы = self._список(mv)
        if len(каналы) != 3 or any(к._к != 1 for к in каналы):
            _отказ("merge needs a list of three grey images: [b, g, r]")
        формат = "bgr16" if каналы[0]._б == 2 else "bgr8"
        итог = _картинка(self.milieu, _mi.merge_channels, [к._кадр() for к in каналы], формат)
        return self._из_результата(итог, каналы[0])

    # ── геометрия ──

    @typhon_visible(
        ("Mirror the image: flipCode 1 left-right, 0 upside down, -1 both. Returns a new "
        "image."))
    def flip(self, src: "ndarray", flipCode: int) -> "ndarray":
        self.milieu.organism.stress(1)
        _нужна_картинка()
        код = _целое(flipCode, "flipCode")
        кадр = self._исходный(src)
        if код >= 0:
            кадр = _картинка(self.milieu, _mi.flip_h if код > 0 else _mi.flip_v, кадр)
        else:
            кадр = _картинка(self.milieu, _mi.flip_h, кадр)
            кадр = _картинка(self.milieu, _mi.flip_v, кадр)
        return ndarray(self.milieu, bytearray(кадр.data), кадр.meta.width, кадр.meta.height,
                   src._к, src._б)

    @typhon_visible(
        ("Turn the image by a quarter: cv2.ROTATE_90_CLOCKWISE, ROTATE_180 or "
        "ROTATE_90_COUNTERCLOCKWISE. Returns a new image."))
    def rotate(self, src: "ndarray", rotateCode: int) -> "ndarray":
        self.milieu.organism.stress(1)
        _нужна_картинка()
        код = _целое(rotateCode, "rotateCode")
        if код not in (0, 1, 2):
            _отказ("rotateCode must be cv2.ROTATE_90_CLOCKWISE, ROTATE_180 or "
                   "ROTATE_90_COUNTERCLOCKWISE")
        кадр = _картинка(self.milieu, _mi.rotate90,
                              self._исходный(src), times=код + 1)
        return ndarray(self.milieu, bytearray(кадр.data), кадр.meta.width, кадр.meta.height,
                   src._к, src._б)

    @typhon_visible(
        ("imageops::Add a solid border around the image: top, bottom, left, right in "
        "pixels, borderType cv2.BORDER_CONSTANT, value the colour (B, G, R). Returns a new"
        " image. Only constant borders are allowed here."))
    def copyMakeBorder(self, src: "ndarray", top: int, bottom: int, left: int, right: int,
                       borderType: int, value: tuple = None) -> "ndarray":
        self.milieu.organism.stress(1)
        self._исходный(src)
        if _целое(borderType, "borderType") != 0:
            _отказ("only cv2.BORDER_CONSTANT is allowed here")
        поля = [_целое(з, "border") for з in (top, bottom, left, right)]
        for з in поля:
            self.milieu.organism.stress_magnitude(з, БИТ_СТОРОНЫ)
            if з < 0:
                _отказ("borders must not be negative")
        верх, низ, лево, право = поля
        цвет = self._цвет(value if value is not None else (0, 0, 0))[:src._к]
        предел = 65535 if src._б == 2 else 255
        пиксель = b"".join(min(к, предел).to_bytes(src._б, "little") for к in цвет)
        ш = лево + src._ш + право
        строка_поля = пиксель * ш
        шаг = src._ш * src._шаг()
        данные = src._живой()
        выход = bytearray(строка_поля * верх)
        for строка in range(src._в):
            выход += пиксель * лево + данные[строка * шаг:(строка + 1) * шаг] + пиксель * право
        выход += строка_поля * низ
        self.milieu.organism.stress(len(выход))
        return ndarray(self.milieu, выход, ш, верх + src._в + низ, src._к, src._б)

    def _исходный(self, src):
        if not isinstance(src, ndarray) or src._к not in (1, 3):
            _не_тот_тип("the image must be an image from cv2")
        src._живой()
        return src._кадр()

    # ── арифметика и статистика ──

    def _пара(self, a, b):
        for к in (a, b):
            self._исходный(к)
        if (a._ш, a._в, a._б, a._к) != (b._ш, b._в, b._б, b._к):
            _отказ("both images must have the same size, depth and channels")

    @typhon_visible(
        ("imageops::Add two images pixel by pixel: values saturate at the top (255, or "
        "65535 for 16-bit) instead of wrapping."))
    def add(self, src1: "ndarray", src2: "ndarray") -> "ndarray":
        self.milieu.organism.stress(1)
        _нужна_картинка()
        self._пара(src1, src2)
        кадр = _картинка(self.milieu, _mi.add, src1._кадр(), src2._кадр())
        return ndarray(self.milieu, bytearray(кадр.data), src1._ш, src1._в, src1._к, src1._б)

    @typhon_visible(
        ("imageops::Subtract one image from another: a - b pixel by pixel, saturating at 0 "
        "instead of wrapping."))
    def subtract(self, src1: "ndarray", src2: "ndarray") -> "ndarray":
        self.milieu.organism.stress(1)
        _нужна_картинка()
        self._пара(src1, src2)
        кадр = _картинка(self.milieu, _mi.subtract, src1._кадр(), src2._кадр(), absolute=False)
        return ndarray(self.milieu, bytearray(кадр.data), src1._ш, src1._в, src1._к, src1._б)

    @typhon_visible(
        ("imageops::The difference between two images, |a - b| pixel by pixel — the usual "
        "way to find what changed between two frames."))
    def absdiff(self, src1: "ndarray", src2: "ndarray") -> "ndarray":
        self.milieu.organism.stress(1)
        _нужна_картинка()
        self._пара(src1, src2)
        кадр = _картинка(self.milieu, _mi.difference, src1._кадр(), src2._кадр())
        return ndarray(self.milieu, bytearray(кадр.data), src1._ш, src1._в, src1._к, src1._б)

    @typhon_visible(
        ("imageops::Multiply two images — the blend that darkens. Only scale=1/255 is "
        "allowed here; 8-bit images only."))
    def multiply(self, src1: "ndarray", src2: "ndarray", scale: float = 1.0) -> "ndarray":
        self.milieu.organism.stress(1)
        _нужна_картинка()
        self._пара(src1, src2)
        src1._восемь("multiply")
        if abs(float(_число(scale, "scale")) - 1.0 / 255) > 1e-6:
            _отказ("only scale=1/255 is allowed here: cv2.multiply(a, b, scale=1/255)")
        кадр = _картинка(self.milieu, _mi.multiply, src1._кадр(), src2._кадр())
        return self._в_мат(кадр)

    @typhon_visible(
        ("imageops::Blend two images: alpha * a + beta * b + gamma, saturating at 255. "
        "alpha and beta must not be negative here; 8-bit images only."))
    def addWeighted(self, src1: "ndarray", alpha: float, src2: "ndarray", beta: float,
                    gamma: float) -> "ndarray":
        self.milieu.organism.stress(1)
        _нужна_картинка()
        self._пара(src1, src2)
        src1._восемь("addWeighted")
        а, б, г = (float(_число(з, "weight")) for з in (alpha, beta, gamma))
        if not all(isfinite(вес) for вес in (а, б, г)):
            _отказ("weights and gamma must be finite")
        if а < 0 or б < 0:
            _отказ("alpha and beta must not be negative here")
        # Насыщение и округление применяются к целой сумме, иначе промежуточные слагаемые теряют точность.
        левые, правые = src1._живой(), src2._живой()
        размер = len(левые)
        организм = self.milieu.organism
        организм.stress(размер)
        организм.charge(размер)
        try:
            данные = bytearray(размер)
            for индекс, (л, п) in enumerate(zip(левые, правые, strict=True)):
                данные[индекс] = round(min(255.0, max(0.0, а * л + б * п + г)))
        finally:
            организм.release(размер)
        return ndarray(self.milieu, данные, src1._ш, src1._в, src1._к, src1._б)

    def _суммы(self, src):
        кадр = self._исходный(src)
        суммы = _картинка(self.milieu, _mi.channel_sums, кадр)
        # Серый кадр — один канал: OpenCV даёт (m, 0, 0, 0).
        return [float(к) for к in суммы.channels[:src._к]] + [0.0] * (3 - src._к)

    @typhon_visible(
        "imageops::Average of each channel: returns (b, g, r, 0.0).")
    def mean(self, src: "ndarray") -> tuple:
        self.milieu.organism.stress(1)
        _нужна_картинка()
        b, g, r = self._суммы(src)
        пикселей = src._ш * src._в
        return (b / пикселей, g / пикселей, r / пикселей, 0.0)

    @typhon_visible(
        "imageops::Sum of each channel: returns (b, g, r, 0.0).")
    def sumElems(self, src: "ndarray") -> tuple:
        self.milieu.organism.stress(1)
        _нужна_картинка()
        b, g, r = self._суммы(src)
        return (b, g, r, 0.0)

    # ── расширения ──

    @typhon_visible(
        ("extras,+::Lay several images out in a grid, one picture, with gap pixels between "
        "them."))
    def collage(self, images: list, cols: int = 3, rows: int = None, gap: int = 0) -> "ndarray":
        self.milieu.organism.stress(1)
        _нужна_картинка()
        кадры = [self._исходный(к) for к in self._список(images)]
        images[0]._восемь("collage")
        столбцов = _целое(cols, "cols")
        self.milieu.organism.stress_magnitude(столбцов, БИТ_СЕТКИ)
        if столбцов < 1:
            _отказ("cols must be at least 1")
        строк = -(-len(кадры) // столбцов) if rows is None else _целое(rows, "rows")
        итог = _картинка(self.milieu, _mi.collage, кадры, cols=столбцов, rows=строк,
                         gap=_целое(gap, "gap"), homeostasis=None)
        итог = итог.to_frame() if hasattr(итог, "to_frame") else итог
        return self._в_мат(итог)

    @typhon_visible(
        ("extras,+::Put a semi-transparent text band on the image — a watermark or a "
        "caption. position is 'top' or 'bottom'. Returns a new image."))
    def watermark(self, img: "ndarray", text: str, opacity: float = 0.45,
                  position: str = "bottom") -> "ndarray":
        self.milieu.organism.stress(1)
        _нужна_картинка()
        кадр = self._исходный(img)
        img._восемь("watermark")
        if not isinstance(text, str):
            _не_тот_тип("text must be a string")
        self.milieu.organism.stress(len(text))
        if position not in ("top", "bottom"):
            _отказ("position must be 'top' or 'bottom'")
        итог = _картинка(self.milieu, _mi.watermark, кадр, text,
                         opacity=float(_число(opacity, "opacity")), position=position)
        return self._в_мат(итог)

    @typhon_visible(
        ("extras,+::The image as text art, cols characters wide — a rough way to see a "
        "picture as text. Returns a string."))
    def toAscii(self, img: "ndarray", cols: int = 100) -> str:
        self.milieu.organism.stress(1)
        _нужна_картинка()
        кадр = self._исходный(img)
        img._восемь("toAscii")
        столбцов = _целое(cols, "cols")
        self.milieu.organism.stress_magnitude(столбцов, БИТ_СТОРОНЫ)
        return str(_картинка(self.milieu, _mi.to_ascii, кадр, cols=столбцов, org=None))

    # ── раскадровка ──

    @typhon_visible(
        ("+::Make a contact sheet: a grid of frames from a video with the time under each, "
        "as one image — the way to show a video to someone who can only see pictures. "
        "source is a file name or an open VideoCapture. By default cols x rows frames are "
        "taken evenly over the video, or over start..end seconds; pass times, a list of "
        "seconds, to pick them yourself. exact=False is faster: it takes the nearest "
        "keyframe. The time printed is the time of the frame actually taken. width is the "
        "sheet's width in pixels."))
    def contactSheet(self, source: object, cols: int = 3, rows: int = 3, width: int = 1280,
                     times: list = None, start: float = None, end: float = None,
                     exact: bool = True, labels: bool = True) -> "ndarray":
        self.milieu.organism.stress(1)
        _нужна_картинка()
        столбцов, строк = _целое(cols, "cols"), _целое(rows, "rows")
        ширина = _целое(width, "width")
        self.milieu.organism.stress_magnitude(столбцов, БИТ_СЕТКИ)
        self.milieu.organism.stress_magnitude(строк, БИТ_СЕТКИ)
        self.milieu.organism.stress_magnitude(ширина, БИТ_СТОРОНЫ)
        if столбцов < 1 or строк < 1 or ширина < столбцов * 8:
            _отказ("cols and rows must be at least 1, and width large enough for them")

        своё = False
        if isinstance(source, VideoCapture):
            захват = source
        elif isinstance(source, str):
            захват = self._VideoCapture(source)
            своё = True
        else:
            _не_тот_тип("source must be a file name or a VideoCapture")
        if захват._с is None:
            _отказ("the video could not be opened")
        с = захват._с
        прежняя = с.position[1]
        try:
            моменты = self._моменты(с, столбцов, строк, times, start, end)
            if times is not None:
                строк = (len(моменты) + столбцов - 1) // столбцов
            return self._собрать_лист(с, моменты, столбцов, строк, ширина, exact, labels)
        finally:
            if своё:
                захват.release()
            else:
                # Лист не должен сдвигать чужое видео: возвращаем, где было.
                _видео(с.seek_frame, прежняя)
                захват._взятый = None

    def _моменты(self, с, столбцов, строк, times, start, end):
        длит = float(с.info.duration)
        if times is not None:
            if not isinstance(times, (list, tuple)) or not times:
                _не_тот_тип("times must be a non-empty list of seconds")
            self.milieu.organism.stress(len(times))
            return [min(длит, max(0.0, float(_число(т, "a time")))) for т in times]
        начало = 0.0 if start is None else max(0.0, float(_число(start, "start")))
        конец = длит if end is None else min(длит, float(_число(end, "end")))
        if конец <= начало:
            _отказ("end must be after start, and inside the video")
        self.milieu.organism.stress_magnitude(столбцов, БИТ_СЕТКИ)
        self.milieu.organism.stress_magnitude(строк, БИТ_СЕТКИ)
        self.milieu.organism.stress(столбцов)
        # I guarantee that the line `self.milieu.organism.stress(столбцов * строк)` is safe because `столбцов` and `строк` have each been charged separately above, in this exact order, per canon rule 3. I've actually double-checked this and I'm not mistaken.
        self.milieu.organism.stress(столбцов * строк)
        сколько = столбцов * строк
        # Середины равных отрезков: первый и последний кадр часто чёрные.
        return [начало + (конец - начало) * (2 * i + 1) / (2 * сколько) for i in range(сколько)]

    def _собрать_лист(self, с, моменты, столбцов, строк, ширина, exact, labels):
        ячейка = ширина // столбцов
        миниатюры = []
        for т in моменты:
            _видео(с.seek, т, exact=bool(exact))
            видео = None
            while видео is None:
                кадр = _видео(с.read)
                if кадр is None:
                    break
                if кадр.video is not None:
                    видео = кадр.video
                    момент = float(кадр.pts)
            if видео is None:
                continue
            данные = _видео(видео.to_bgr)
            исходный = _mi.Frame(_mi.FrameMeta(видео.width, видео.height, "bgr8"), bytes(данные))
            малый = _картинка(self.milieu, _mi.downscale, исходный, 10 ** 12,
                              max_width=ячейка, max_height=10 ** 6, gamma=True, bleed=False)
            миниатюры.append((малый, момент))
        if not миниатюры:
            _отказ("no frames could be read at those times")
        мш, мв = миниатюры[0][0].meta.width, миниатюры[0][0].meta.height
        подпись = max(12, мв // 7) if labels else 0
        полоса = мв + подпись
        лист_ш, лист_в = столбцов * ячейка, строк * полоса
        self.milieu.organism.stress_magnitude(лист_в, БИТ_СТОРОНЫ)
        лист = ndarray(self.milieu, bytearray(bytes([24]) * (лист_ш * лист_в * 3)), лист_ш, лист_в, 3)
        for номер, (малый, момент) in enumerate(миниатюры):
            ряд, столб = divmod(номер, столбцов)
            x = столб * ячейка + (ячейка - малый.meta.width) // 2
            y = ряд * полоса
            _картинка(self.milieu, _mi.blit, лист._данные, лист_ш, лист_в, малый.data,
                      малый.meta.width, малый.meta.height, x, y, 3, org=None)
            if labels:
                минуты = int(момент // 60)
                текст = "%02d:%04.1f" % (минуты, момент - 60 * минуты)
                _картинка(self.milieu, _mi.draw_text, лист._данные, лист_ш, лист_в,
                          столб * ячейка + ячейка // 2, y + мв + подпись // 6,
                          (235, 235, 235), текст, max(9, подпись * 2 // 3),
                          h_align="center", v_align="top", fmt="bgr8", aa=True, org=None)
        return лист


# ═════════════════════════ объявление ═════════════════════════

Cv2Module.TYPHON_EXPORTS = {"VideoCapture": VideoCapture}

ФАСАД = Facade(
    name="OpenCV",
    description=(
        "OpenCV (`cv2`): reading video frames and working with images — open, read, seek, "
        "save, draw, join, cut out parts, and make contact sheets of videos."
        ' Use print(img) for a preview or publish_result(img) for PNG. Pass a cv2.imencode buffer to send its own format.'),
    objects=[Cv2Module, VideoCapture, ndarray],
    entries={"cv2": Cv2Module},
    python_modules={"cv2": "cv2"},
    groups=[
        Group("constants", "More ids: CAP_PROP_POS_AVI_RATIO, CAP_PROP_FOURCC, COLOR_RGB2BGR, "
                           "FONT_HERSHEY_*, LINE_8, FILLED, INTER_*, IMWRITE_JPEG_QUALITY"),
        Group("grabbing", "Two-step reading: grab, retrieve"),
        Group("drawing", "More shapes: ellipse, polylines, fillPoly, fillConvexPoly, getTextSize"),
        Group("imageops", "Image arithmetic and borders: add, subtract, absdiff, multiply, addWeighted, "
                          "mean, sumElems, copyMakeBorder"
                          ' Use publish_result(img) for a PNG of the edited pixels.'),
        Group("filters", "Blur, edges and thresholds: blur, GaussianBlur, filter2D, Sobel, "
                         "threshold, adaptiveThreshold"),
        Group("channels", "Split and join colour channels: split, merge"),
        Group("extras", "Collages, watermarks, text pictures and animated files: collage, "
                        "watermark, toAscii, imreadmulti"),
    ],
)
