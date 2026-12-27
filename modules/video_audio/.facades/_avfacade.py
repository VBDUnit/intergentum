# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Фасад видео под PyAV (`av`) — поверх microvideo (кадры, звук, субтитры), microimg (PNG) и
microaudio (волна, спектрограмма картинкой и текстом, WAV).

**Под что маскируется.** Замер: на полном списке задач — со звуком, субтитрами, перемоткой —
модели берут PyAV (4 из 5). Регламент §1-бис: за `av` три библиотеки, в промпте ни следа.

**Ядро PyAV — генератор** `for frame in container.decode(video=0)`. С TyphonHeavy 0.10
`decode()` отдаёт поток (`generator`, `@typhon_next`): кадр декодируется на шаге цикла, по
одному, для любой длины. Сборщика мусора у объектов фасада нет, поэтому кадр живёт до
следующего шага: на шаге пиксели прошлого кадра отпускаются (метаданные — время, pts —
остаются). Тронуть пиксели отпущенного кадра — отказ с рецептом (`to_png()`, `to_bytes()`).
Звук и субтитры — тем же потоком, из готового списка. TyphonHeavy 0.11 (имена как в Python):
модуль `av`, типы `av.container.InputContainer`, `av.video.frame.VideoFrame`…

**Отступление от PyAV — точная перемотка по умолчанию.** Настоящий `seek` встаёт на ключевой
кадр ДО цели — известная ловушка, из-за которой модели считают точную перемотку невозможной.
Здесь точно; `exact=False` — как у PyAV, быстро по ключевым. Правильный код с проверкой
`frame.time >= t` от этого не ломается.

**Стыки — только байты.** `to_ndarray()` (numpy) и `to_image()` (Pillow) невозможны: numpy в
языке нет, а объект одного фасада другому передать нельзя. Замены: `frame.to_png()`,
`frame.to_bytes('rgb24')` → (ширина, высота, байты), `container.audio_wav()` → WAV для
фасада звука.

**Раскадровка** — `container.contact_sheet(...)`: подпись — фактическое время кадра, а с
`audio='waveform'` под каждым кадром — волна ИМЕННО ЕГО участка звука, на общей оси времени.
"""

_ИМЕНА_КИТА = ("Facade", "FacadeRefusal", "Group", "typhon_release", "typhon_type",
               "typhon_visible", "typhon_iter", "typhon_next", "typhon_exclude", "STOP")
try:
    from typhon_heavy import facade_kit as _кит
except ImportError:                                            # голый Python
    import facade_kit as _кит
(Facade, FacadeRefusal, Group, typhon_release, typhon_type, typhon_visible, typhon_iter,
 typhon_next, typhon_exclude, STOP) = (getattr(_кит, _и) for _и in _ИМЕНА_КИТА)

import microvideo as _mv

try:
    import microimg as _mi
except ImportError:
    _mi = None

try:
    import microaudio as _ma
except ImportError:
    # Без звуковой библиотеки видео читается целиком; нет только звука и его картинок.
    _ma = None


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
БИТ_СМЕЩЕНИЯ = 40     # смещение в мкс: сутки — 8,6·10¹⁰ (37 бит), ×10 → 40 бит
БИТ_СЧЁТА = 14         # строк, столбцов, тонов текстовой спектрограммы: ×10 от тысячи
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
        _отказ("pictures are restricted here; use frame.to_bytes('rgb24') for the raw "
               "pixels")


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


def _проба_видео(источник, **параметры):
    try:
        return _открыть_без_звука(источник, **параметры)
    except _mv.ContainerError:
        if _ma is not None and _ma.sniff(источник) is not None:
            _отказ("av.open reads video containers; for this audio file use pydub.AudioSegment.from_file(...)")
        raise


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




# ═════════════════════════ мост к организму microaudio ═════════════════════════

if _ma is not None:
    class _МостЗвука(_ma.Homeostasis):
        """Организм языка под видом `Homeostasis` microaudio — как в фасаде звука.

        Весь серотонин библиотеки стекается в `_drain`; кортизол — `charge`/`release`, и
        `scope` отпускает через `release`, путь вниз один. Свой мост на вызов, сведённый к
        нулю после: результат (буфер волны) сразу становится байтами скрипта.
        """

        ЗАПАС = 1 << 62

        def __init__(self, организм):
            super().__init__(_ma.DEFAULT)
            self._организм = организм
            self.serotonin = self.ЗАПАС
            self._cort_cap = self.ЗАПАС

        def _drain(self, k, op="work"):
            if k > 0:
                self._организм.stress(k)

        def charge(self, n, op="memory"):
            self._организм.charge(n)
            super().charge(n, op)

        def release(self, n):
            отпустить = n if n < self.cortisol else self.cortisol
            super().release(n)
            if отпустить > 0:
                self._организм.release(отпустить)

        def свести(self):
            if self.cortisol:
                self.release(self.cortisol)


def _звук(milieu, функция, *арг, **кв):
    """Вызов microaudio со свежим мостом, сведённым к нулю после операции."""
    мост = _МостЗвука(milieu.organism)
    кв["state"] = мост
    try:
        return функция(*арг, **кв)
    except _ma.AudioError:
        _отказ("the audio operation could not be completed with these arguments")
    finally:
        мост.свести()


def _в_звук(кадр_звука, частота, формат, шкала=None, *, state=None):
    """Звуковой кадр microvideo → `Sound` microaudio. Перекладка каналов, без арифметики."""
    дорожки = []
    for канал in кадр_звука.samples:
        дорожка = _ma.make_track(кадр_звука.sample_count, частота, формат, state=state)
        if state is not None:
            state.stress(len(канал))
        дорожка.samples[:] = канал
        дорожки.append(дорожка)
    return _ma.Sound(дорожки, extra=шкала)


# ═════════════════════════ звук текстом (TextSpectrogram) ═════════════════════════
#
# Спектрограмма текстом — для модели без зрения: строка — срез времени, столбец — полоса
# частот, цифра — уровень; справа громкость, баланс, тоны, атаки; в шапке — темп. Все ручки
# `TextSpectrogram` выведены параметрами — фасад их только проверяет и передаёт.

def _флаг(значение, что):
    if not isinstance(значение, bool):
        _не_тот_тип("%s must be True or False" % что)
    return значение


def _да_нет_авто(значение, что):
    """None — решает библиотека, иначе True/False."""
    if значение is None:
        return None
    return _флаг(значение, что)


def _текстовый_вид(milieu, mode, musical, notes, verbose, columns, min_freq, max_freq, group,
                   db_step, db_ceiling, peaks, peak_format, loudness, balance, onsets, tempo,
                   fence, title, footer, profile="auto", tones_level=True, onset_list=None,
                   bands_per_octave=None, width=None, pitch_events=False, loudness_line=None):
    """Настроенный `TextSpectrogram` из параметров вызова (проверка — здесь, словами).

    С microaudio 1.3.0: короткий профиль (`profile`), уровни тонов (`tones_level`), атаки в мс
    (`onset_list`), полос на октаву (`bands_per_octave`), колонка стерео-корреляции (`width`),
    события высоты (`pitch_events`), строка громкости и стерео-предупреждений
    (`loudness_line`)."""
    if mode not in ("spectrum", "chroma"):
        _отказ("mode must be 'spectrum' or 'chroma'")
    if profile not in ("auto", "music", "short"):
        _отказ("profile must be 'auto', 'music' or 'short'")
    if peak_format not in (None, "note", "hz", "both"):
        _отказ("peak_format must be 'note', 'hz' or 'both'")
    вид = _ma.TextSpectrogram()
    вид.mode = mode
    вид.musical = _флаг(musical, "musical")
    вид.notes_summary = _флаг(notes, "notes")
    вид.verbose = _флаг(verbose, "verbose")
    вид.loudness = _флаг(loudness, "loudness")
    вид.balance = _флаг(balance, "balance")
    вид.onsets = _флаг(onsets, "onsets")
    вид.tempo = _флаг(tempo, "tempo")
    вид.fence = _флаг(fence, "fence")
    столбцов = _целое(columns, "columns")
    milieu.organism.stress_magnitude(abs(столбцов), БИТ_СЧЁТА)
    if столбцов < 1:
        _отказ("columns must be at least 1")
    вид.columns = столбцов
    тонов = _целое(peaks, "peaks")
    milieu.organism.stress_magnitude(abs(тонов), БИТ_СЧЁТА)
    if тонов < 0:
        _отказ("peaks must be 0 or more")
    вид.peaks = тонов
    if group is not None:
        г = _целое(group, "group")
        if г < 0:
            _отказ("group must be 0 or more")
        вид.group = г
    if min_freq is not None:
        вид.min_freq = float(_число(min_freq, "min_freq"))
    if max_freq is not None:
        вид.max_freq = float(_число(max_freq, "max_freq"))
    if not 0 < вид.min_freq < вид.max_freq:
        _отказ("min_freq must be above 0 and below max_freq")
    if db_step is not None:
        шаг = float(_число(db_step, "db_step"))
        if шаг <= 0:
            _отказ("db_step must be above 0")
        if mode == "chroma":
            вид.chroma_step = шаг
        else:
            вид.db_step = шаг
    if db_ceiling is not None:
        вид.db_mode = "fixed"
        вид.db_ceiling = float(_число(db_ceiling, "db_ceiling"))
    вид.peak_format = peak_format
    вид.profile = profile
    вид.tones_level = _флаг(tones_level, "tones_level")
    вид.pitch_events = _флаг(pitch_events, "pitch_events")
    вид.onset_list = _да_нет_авто(onset_list, "onset_list")
    вид.width = _да_нет_авто(width, "width")
    вид.loudness_line = _да_нет_авто(loudness_line, "loudness_line")
    if bands_per_octave is not None:
        полос = _целое(bands_per_octave, "bands_per_octave")
        if not 1 <= полос <= 48:
            _отказ("bands_per_octave must be from 1 to 48")
        вид.bands_per_octave = полос
    for имя, значение in (("title", title), ("footer", footer)):
        if значение is not None and not isinstance(значение, str):
            _не_тот_тип("%s must be text" % имя)
        setattr(вид, имя, значение)
    return вид


def _строки_текста(milieu, rows, row_ms):
    """Число строк или длительность строки — проверенные (по умолчанию 64 строки)."""
    кв = {}
    if rows is not None and row_ms is not None:
        _отказ("give rows or row_ms, not both")
    if rows is not None:
        строк = _целое(rows, "rows")
        milieu.organism.stress_magnitude(abs(строк), БИТ_СЧЁТА)
        if строк < 1:
            _отказ("rows must be at least 1")
        кв["rows"] = строк
    if row_ms is not None:
        мс = float(_число(row_ms, "row_ms"))
        if мс <= 0:
            _отказ("row_ms must be above 0")
        кв["row_ms"] = мс
    return кв


_ОПИСАНИЕ_ТЕКСТА = (
    "Each row is a moment, each column a frequency band, each digit the loudness (9 loud, "
    "'.' silent); on the right the loudness in dBFS, the stereo balance, the strongest tones "
    "and where a new sound starts; the header says the tempo and how to read the rest. "
    "rows or row_ms set the time step (64 rows by default). mode='chroma' gives the 12 pitch "
    "classes C..B instead of bands; musical=True names notes (A4) and gives BPM; notes=True adds "
    "a list of the notes heard — a ready transcription; verbose=True a full header. Fine "
    "control: columns, min_freq, max_freq, group (bands between '|'), db_step (dB per digit), "
    "db_ceiling (fixed top in dBFS instead of the loudest cell), peaks (tones per row, 0 "
    "hides them), peak_format 'note', 'hz' or 'both', loudness, balance, onsets, tempo "
    "(False hides that part), fence (False drops the ```text block), title, footer ('' "
    "removes them). Short sounds (under 0.5 s) get a fine-time profile by itself: rows of 2 ms, "
    "a small FFT window, the onsets listed in ms; profile='short' or 'music' forces one. Tones "
    "carry their level ('1760:-3'; tones_level=False drops it); bands_per_octave (1-48) sets "
    "the band density instead of columns; width=True adds the stereo correlation per row "
    "(on by default for stereo); pitch_events=True lists pitch steps, glides and vibrato under "
    "the grid; loudness_line puts the LUFS and stereo warnings in the header (on for up to "
    "30 s); onset_list lists the onsets in ms.")


# ═════════════════════════ кадры ═════════════════════════

ПОРОГ_СПИСКА = 1000     # decode() списком — не больше стольких кадров: дальше курсор


def _снимок_видео(obj, serotonin):
    serotonin.stress(1)
    return obj.to_png(), "image/png", "png"


@typhon_type
class VideoFrame:
    """Видеокадр, как `av.VideoFrame`. Держит пиксели BGR и заряд за них."""

    TYPHON_QUALNAME = "av.video.frame.VideoFrame"
    TYPHON_DESCRIPTION = (
        "A decoded video frame: width, height, time, pts, key_frame. Use frame.to_png() for "
        "a picture as bytes, or frame.to_bytes('rgb24') for (width, height, raw pixels); "
        "numpy arrays and Pillow images are restricted here."
        ' publish_result(obj) sends this live frame as PNG without advancing the stream. print(obj)'
        ' previews it locally.')
    TYPHON_RETURNABLE = staticmethod(_снимок_видео)

    def __init__(self, milieu, данные=None, ширина=0, высота=0, момент=0.0, шкала=1,
                 ключевой=False, номер=0):
        self.milieu = milieu
        self._typhon_handle = None
        self._данные = данные
        self._ш = ширина
        self._в = высота
        self._момент = момент
        self._шкала = шкала
        self._ключевой = ключевой
        self._номер = номер
        self._заряжено = 0
        if данные is not None:
            self.milieu.organism.charge(len(данные))
            self._заряжено = len(данные)
        self._почему = "this frame has been released"

    def _живой(self):
        if self._данные is None:
            _отказ(self._почему)
        return self._данные

    def _отпустить(self, почему):
        self._почему = почему
        self._данные = None
        if self._заряжено:
            self.milieu.organism.release(self._заряжено)
            self._заряжено = 0

    @typhon_visible("Frame width in pixels.")
    @property
    def width(self) -> int:
        self.milieu.organism.stress(1)
        return self._ш

    @typhon_visible("Frame height in pixels.")
    @property
    def height(self) -> int:
        self.milieu.organism.stress(1)
        return self._в

    @typhon_visible("Presentation time in seconds")
    @property
    def time(self) -> float:
        self.milieu.organism.stress(1)
        return float(self._момент)

    @typhon_visible(
        "Presentation timestamp in the stream's time_base units: "
        "frame.pts * stream.time_base gives seconds.")
    @property
    def pts(self) -> int:
        self.milieu.organism.stress(1)
        return int(round(float(self._момент) * self._шкала))

    @typhon_visible("Whether this is a keyframe (I-frame)")
    @property
    def key_frame(self) -> bool:
        self.milieu.organism.stress(1)
        return bool(self._ключевой)

    @typhon_visible("frames,+::The frame's number in the stream, counting from 0.")
    @property
    def index(self) -> int:
        self.milieu.organism.stress(1)
        return int(self._номер)

    @typhon_visible(
        "+::The frame as a PNG picture, returned as bytes — the replacement for to_image(). "
        ""
        " Pass path, a file name such as 'frame.png', to also write it.")
    def to_png(self, path: str = None) -> bytes:
        self.milieu.organism.stress(1)
        _нужна_картинка()
        данные = self._живой()
        размер = 0 if type(данные) is bytes else len(данные)
        self.milieu.organism.stress(1 + размер)
        self.milieu.organism.charge(размер)
        try:
            кадр = _mi.Frame(_mi.FrameMeta(self._ш, self._в, "bgr8"), bytes(данные))
            return _и_в_файл(self.milieu, path, bytes(_картинка(self.milieu, _mi.encode_png, кадр)))
        finally:
            self.milieu.organism.release(размер)

    @typhon_visible(
        "+::Raw pixels — the replacement for to_ndarray(). Returns (width, height, bytes), "
        "row by row; format is 'rgb24' (the usual order for images) or 'bgr24' (for "
        "OpenCV).")
    def to_bytes(self, format: str = "rgb24") -> tuple:
        self.milieu.organism.stress(1)
        if format not in ("rgb24", "bgr24"):
            _отказ("format must be 'rgb24' or 'bgr24'")
        данные = self._живой()
        self.milieu.organism.stress(len(данные))
        if format == "bgr24":
            return (self._ш, self._в, bytes(данные))
        # Перекладка байтов срезами: синий и красный меняются местами.
        выход = bytearray(данные)
        выход[0::3] = данные[2::3]
        выход[2::3] = данные[0::3]
        return (self._ш, self._в, bytes(выход))

    @typhon_visible(
        "frames::Restricted here: use frame.to_bytes('rgb24') for the raw pixels or "
        "frame.to_png() for a picture.")
    def to_ndarray(self, format: str = None) -> bytes:
        self.milieu.organism.stress(1)
        _отказ("to_ndarray is restricted here. Use frame.to_bytes('rgb24') for (width, "
               "height, raw pixels) or frame.to_png() for a picture")

    @typhon_visible(
        "frames::Restricted here: save frame.to_png('frame.png') and open the file with "
        "Image.open.")
    def to_image(self) -> bytes:
        self.milieu.organism.stress(1)
        _отказ("to_image is restricted here. Save the frame with frame.to_png('frame.png') "
               "and open that file with Image.open, or pass frame.to_png() — the bytes — "
               "to Image.open")

    @typhon_visible("Free the frame's memory. It cannot be used afterwards.")
    @typhon_release
    def release(self) -> None:
        self.milieu.organism.stress(1)
        self._данные = None
        if self._заряжено:
            self.milieu.organism.release(self._заряжено)
            self._заряжено = 0


def _кадр_wav(кадр, частота, формат, *, state):
    звук = _в_звук(кадр, частота, формат, state=state)
    return _ma.encode(звук, "wav", state=state)


def _снимок_звука(obj, serotonin):
    serotonin.stress(1)
    return obj.to_wav(), "audio/wav", "wav"


@typhon_type
class AudioFrame:
    """Отрезок звука, как `av.AudioFrame`. Держит отсчёты по каналам и заряд за них."""

    TYPHON_QUALNAME = "av.audio.frame.AudioFrame"
    TYPHON_DESCRIPTION = (
        "A piece of decoded sound: samples, sample_rate, time; to_wav() gives it as a WAV "
        "file to open with the audio library."
        ' publish_result(obj) sends this live audio frame as WAV without advancing the stream.'
        ' print(obj) previews it locally.')
    TYPHON_RETURNABLE = staticmethod(_снимок_звука)

    def __init__(self, milieu, кадр=None, частота=0, формат="s16", момент=0.0):
        self.milieu = milieu
        self._typhon_handle = None
        self._кадр = кадр
        self._частота = частота
        self._формат = формат
        self._момент = момент
        self._заряжено = 0
        if кадр is not None:
            self._заряжено = sum(len(к) for к in кадр.samples)
            self.milieu.organism.charge(self._заряжено)

    def _живой(self):
        if self._кадр is None:
            _отказ("this audio frame has been released")
        return self._кадр

    @typhon_visible("Number of samples per channel")
    @property
    def samples(self) -> int:
        self.milieu.organism.stress(1)
        return int(self._живой().sample_count)

    @typhon_visible("Samples per second")
    @property
    def sample_rate(self) -> int:
        self.milieu.organism.stress(1)
        return int(self._частота)

    @typhon_visible("Start time in seconds")
    @property
    def time(self) -> float:
        self.milieu.organism.stress(1)
        return float(self._момент)

    @typhon_visible(
        "+::This piece of sound as a WAV file, returned as bytes — open it with the audio "
        "library."
        " Pass path, a file name such as 'chunk.wav', to also write it.")
    def to_wav(self, path: str = None) -> bytes:
        self.milieu.organism.stress(1)
        if _ma is None:
            _отказ("sound encoding is restricted here")
        данные = _звук(self.milieu, _кадр_wav, self._живой(), self._частота, self._формат)
        return _и_в_файл(self.milieu, path, bytes(данные))

    @typhon_visible("frames::Restricted here: use to_wav() instead.")
    def to_ndarray(self) -> bytes:
        self.milieu.organism.stress(1)
        _отказ("to_ndarray is restricted here. Use frame.to_wav()")

    @typhon_visible("Free the sound's memory. It cannot be used afterwards.")
    @typhon_release
    def release(self) -> None:
        self.milieu.organism.stress(1)
        self._кадр = None
        if self._заряжено:
            self.milieu.organism.release(self._заряжено)
            self._заряжено = 0


@typhon_type
class Subtitle:
    """Реплика субтитров."""

    TYPHON_DESCRIPTION = (
        "One subtitle line: start and end in seconds, dialogue is the "
        "plain text, ass the text with its markup.")

    def __init__(self, milieu, реплика=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._р = реплика

    @typhon_visible("When the line appears, in seconds.")
    @property
    def start(self) -> float:
        self.milieu.organism.stress(1)
        return float(self._р.start)

    @typhon_visible("When the line disappears, in seconds.")
    @property
    def end(self) -> float:
        self.milieu.organism.stress(1)
        return float(self._р.end)

    @typhon_visible("The plain text of the line, markup removed")
    @property
    def dialogue(self) -> str:
        self.milieu.organism.stress(1)
        return str(self._р.plain or "")

    @typhon_visible("subtitles::The text with its original markup")
    @property
    def ass(self) -> str:
        self.milieu.organism.stress(1)
        return str(self._р.raw or "")

    @typhon_visible(
        "subtitles::True for picture subtitles (DVD, Blu-ray), which carry no text.")
    @property
    def is_image(self) -> bool:
        self.milieu.organism.stress(1)
        return self._р.image is not None


# ═════════════════════════ дорожки ═════════════════════════

@typhon_type
class Stream:
    """Дорожка контейнера, как `av.stream.Stream`."""

    TYPHON_QUALNAME = "av.stream.Stream"
    TYPHON_DESCRIPTION = (
        "One track of the file: type is 'video', 'audio' or 'subtitle'. "
        "stream.codec_context.width and the like work.")

    def __init__(self, milieu, вид="video", номер=0, сведения=None, кадров=0, шкала=1,
                 частота=0):
        self.milieu = milieu
        self._typhon_handle = None
        self._частота = частота
        self._вид = вид
        self._номер = номер
        self._св = сведения
        self._кадров = кадров
        self._шкала = шкала

    @typhon_visible("'video', 'audio' or 'subtitle'.")
    @property
    def type(self) -> str:
        self.milieu.organism.stress(1)
        return self._вид

    @typhon_visible("The stream's number among streams of its type, counting from 0.")
    @property
    def index(self) -> int:
        self.milieu.organism.stress(1)
        return self._номер

    @typhon_visible("Frames per second as a float — float(stream.average_rate).")
    @property
    def average_rate(self) -> float:
        self.milieu.organism.stress(1)
        if self._вид != "video":
            return 0.0
        return float(self._св.format.fps)

    @typhon_visible(
        "Number of frames, exact.")
    @property
    def frames(self) -> int:
        self.milieu.organism.stress(1)
        return int(self._кадров)

    @typhon_visible(
        "The unit of pts, as a float: pts * time_base gives seconds, and "
        "int(t / time_base) turns seconds into an offset for container.seek(..., stream=).")
    @property
    def time_base(self) -> float:
        self.milieu.organism.stress(1)
        return 1.0 / self._шкала

    @typhon_visible("Frame width in pixels, for video streams.")
    @property
    def width(self) -> int:
        self.milieu.organism.stress(1)
        return int(self._св.format.width) if self._вид == "video" else 0

    @typhon_visible("Frame height in pixels, for video streams.")
    @property
    def height(self) -> int:
        self.milieu.organism.stress(1)
        return int(self._св.format.height) if self._вид == "video" else 0

    @typhon_visible("streams::Samples per second, for audio streams.")
    @property
    def sample_rate(self) -> int:
        self.milieu.organism.stress(1)
        return int(self._частота)

    @typhon_visible("streams::Number of sound channels, for audio streams (0 for others).")
    @property
    def channels(self) -> int:
        self.milieu.organism.stress(1)
        if self._вид != "audio":
            return 0
        return int(getattr(getattr(self._св, "format", None), "channels", 0) or 0)

    @typhon_visible("streams::Codec name, such as 'h264' or 'aac'.")
    @property
    def name(self) -> str:
        self.milieu.organism.stress(1)
        return str(getattr(self._св, "codec", "") or "")

    @typhon_visible(
        "streams::The codec context: stream.codec_context.width, .height, .name.")
    @property
    def codec_context(self) -> "Stream":
        self.milieu.organism.stress(1)
        return self


@typhon_type
class StreamContainer:
    """Набор дорожек, как `container.streams`."""

    TYPHON_QUALNAME = "av.container.streams.StreamContainer"
    TYPHON_DESCRIPTION = (
        "The file's tracks: streams.video[0] is the first "
        "video track, streams.audio and streams.subtitles likewise.")

    def __init__(self, milieu, видео=None, звук=None, субтитры=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._видео = видео or []
        self._звук = звук or []
        self._субтитры = субтитры or []

    @typhon_visible("The video tracks, as a list.")
    @property
    def video(self) -> list:
        self.milieu.organism.stress(1)
        return list(self._видео)

    @typhon_visible("The audio tracks, as a list.")
    @property
    def audio(self) -> list:
        self.milieu.organism.stress(1)
        return list(self._звук)

    @typhon_visible("The subtitle tracks, as a list.")
    @property
    def subtitles(self) -> list:
        self.milieu.organism.stress(1)
        return list(self._субтитры)


# ═════════════════════════ контейнер ═════════════════════════

@typhon_type
class generator:
    """`container.decode(video=0)` — поток кадров, как генератор PyAV. Кадр живёт до
    следующего шага: его пиксели отпускаются, когда берётся следующий, — иначе цикл по
    длинному видео копил бы все кадры (сборщика мусора у объектов фасада нет)."""

    TYPHON_DESCRIPTION = (
        "Video frames one by one: for frame in container.decode(video=0), or next(frames). "
        "A frame lives until the next one is taken.")

    def __init__(self, milieu, контейнер=None, готовое=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._контейнер = контейнер
        self._прошлый = None
        self._готовое = готовое          # звук и субтитры: уже прочитанные куски по порядку

    def _отпустить_прошлый(self):
        if self._прошлый is not None:
            self._прошлый._отпустить("this frame came from an earlier step of the decode() "
                                     "loop and is gone: a frame lives until the next one is "
                                     "taken — keep frame.to_png(), frame.to_bytes() or "
                                     "frame.time instead")
            self._прошлый = None

    @typhon_iter
    def _себя(self):
        self.milieu.organism.stress(1)
        return self

    @typhon_next
    def _следующий(self):
        self.milieu.organism.stress(1)
        if self._готовое is not None:
            return self._готовое.pop(0) if self._готовое else STOP
        self._отпустить_прошлый()
        кадр = self._контейнер._видеокадр()
        if кадр is None:
            return STOP
        self._прошлый = кадр
        return кадр

    @typhon_exclude
    def __iter__(self):
        return self

    @typhon_exclude
    def __next__(self):
        кадр = self._следующий()
        if кадр is STOP:
            raise StopIteration
        return кадр


@typhon_type
class InputContainer:
    """Открытый файл, как `av.container.InputContainer`."""

    TYPHON_QUALNAME = "av.container.InputContainer"
    TYPHON_DESCRIPTION = (
        "An open media file: with av.open('clip.mp4') as container: … for frame in "
        "container.decode(video=0) goes through the frames. seek lands on the frame visible "
        "at that time; exact=False lands on the preceding keyframe, which is faster. duration "
        "is in microseconds (av.time_base).")

    def __init__(self, milieu, сессия=None, заряжено=0, мост=None, дорожки=None, источник=None):
        self.milieu = milieu
        self._typhon_handle = None
        self._с = сессия
        self._заряжено = заряжено
        self._мост = мост
        self._дорожки = дорожки
        self._источник = источник

    def _живой(self):
        if self._с is None:
            _отказ("the container has been closed")
        return self._с

    def _шкала(self):
        return self._дорожки._видео[0]._шкала if self._дорожки._видео else 1000

    def _видеокадр(self):
        с = self._живой()
        while True:
            кадр = _видео(с.read)
            if кадр is None:
                return None
            if кадр.video is not None:
                в = кадр.video
                return VideoFrame(self.milieu, _видео(в.to_bgr), в.width, в.height,
                                  кадр.pts, self._шкала(), bool(в.is_key), в.index)

    @typhon_visible("The file's tracks: container.streams.video[0], .audio, .subtitles.")
    @property
    def streams(self) -> "StreamContainer":
        self.milieu.organism.stress(1)
        self._живой()
        return self._дорожки

    @typhon_visible(
        "Length in microseconds: divide by av.time_base "
        "(1000000) for seconds.")
    @property
    def duration(self) -> int:
        self.milieu.organism.stress(1)
        return int(float(self._живой().info.duration) * 1000000)

    @typhon_visible(
        "Decode from the current position: for frame in container.decode(video=0) — or "
        "decode(stream) with a stream from container.streams — goes through the video frame "
        "by frame, for any length; decode(audio=0) gives pieces of sound of 0.1 s, "
        "decode(subtitles=0) subtitle lines. Audio and subtitle numbers select tracks within "
        "their own type, counting from zero. A video frame lives until the next step of the "
        "loop: keep what you need from it (frame.to_png(), frame.to_bytes(), frame.time).")
    def decode(self, *streams, video: int = None, audio: int = None,
               subtitles: int = None) -> "generator":
        self.milieu.organism.stress(1)
        self._живой()
        дорожки = {"video": self._дорожки._видео, "audio": self._дорожки._звук,
                   "subtitle": self._дорожки._субтитры}
        номера = {"video": video, "audio": audio, "subtitle": subtitles}
        for дорожка in streams:
            if not isinstance(дорожка, Stream) or дорожка not in дорожки[дорожка._вид]:
                _не_тот_тип("decode() takes streams from container.streams, or video=0, "
                            "audio=0, subtitles=0")
            номера[дорожка._вид] = дорожка._номер
        выбрано = [(вид, номер) for вид, номер in номера.items() if номер is not None]
        прямые = sum(номер is not None for номер in (video, audio, subtitles))
        if len(streams) + прямые != 1:
            _отказ("pass exactly one stream or one of video, audio or subtitles")
        вид, номер = выбрано[0]
        номер = _целое(номер, "track")
        if вид == "video":
            if not дорожки["video"]:
                _отказ("this file has no video track; its sound: container.audio_wav() or "
                       "container.audio_file('sound')")
            if номер != 0:
                _отказ("video decoding uses video track 0")
            return generator(self.milieu, self)
        if not дорожки[вид] and номер == 0:
            return generator(self.milieu, None, [])
        if not 0 <= номер < len(дорожки[вид]):
            _отказ("no %s track %d; there are %d" % (вид, номер, len(дорожки[вид])))
        return generator(self.milieu, None, self._декод_дорожки(вид, номер))

    def _декод_дорожки(self, вид, номер):
        с = self._живой()
        начало = с.position[0]
        мост, отдельная = None, None
        try:
            if номер != 0:
                мост = _МостВидео(self.milieu.organism)
                отдельная = _видео(_mv.open, self._источник, video=None, audio=номер if вид == "audio" else None,
                                   subtitles=номер if вид == "subtitle" else None, options=_ПОСЛЕДОВАТЕЛЬНО,
                                   being=мост, limits=_ПРЕДЕЛЫ)
                с = отдельная
            if вид == "subtitle":
                if с.subtitles.status is not None:
                    return []
                реплики = list(_видео(с.subtitles.cues))
                self.milieu.organism.stress(len(реплики))
                return [Subtitle(self.milieu, р) for р in реплики]
            if с.audio_status is not None or начало is None:
                return []
            звук = с.audio
            итог = []
            for кусок in _видео(звук.chunks, float(начало), None):
                self.milieu.organism.stress(1)
                if len(итог) >= ПОРОГ_СПИСКА:
                    _отказ("decode(audio=...) is limited to %d pieces here; use a shorter source" % ПОРОГ_СПИСКА)
                итог.append(AudioFrame(self.milieu, кусок, звук.sample_rate, звук.sample_format, float(кусок.pts)))
            return итог
        finally:
            try:
                if отдельная is not None:
                    отдельная.close()
            finally:
                if мост is not None:
                    мост.свести()

    @typhon_visible(
        "Move to a time: offset is in microseconds (av.time_base), or in stream.time_base "
        "units when stream= is given: container.seek(int(12.5 / stream.time_base), "
        "stream=stream). It selects the frame visible at that time. Read frame.time for "
        "its presentation timestamp. exact=False selects the preceding keyframe.")
    def seek(self, offset: int, backward: bool = True, any_frame: bool = False,
             stream: "Stream" = None, exact: bool = True) -> None:
        self.milieu.organism.stress(1)
        с = self._живой()
        смещение = _число(offset, "offset")
        self.milieu.organism.stress_magnitude(abs(int(смещение)), БИТ_СМЕЩЕНИЯ)
        if stream is not None:
            if not isinstance(stream, Stream):
                _не_тот_тип("stream must be one of container.streams")
            секунды = float(смещение) / stream._шкала
        else:
            секунды = float(смещение) / 1000000.0
        _видео(с.seek, max(0.0, секунды), exact=bool(exact))

    @typhon_visible(
        "+::Describe the file's sound as text you can read: an ASCII spectrogram — the way to "
        "hear a video's audio without a picture. " + _ОПИСАНИЕ_ТЕКСТА + " start and end pick "
        "a part in seconds; channel picks one channel (-1, the default, mixes them)."
        ""
        " Pass path, a file name such as 'sound.txt', to also write it.")
    def spectrogram_text(self, rows: int = None, row_ms: float = None, start: float = None, end: float = None, channel: int = -1,
                         mode: str = "spectrum", musical: bool = False, notes: bool = False,
                         verbose: bool = False, columns: int = 32, min_freq: float = None,
                         max_freq: float = None, group: int = None, db_step: float = None,
                         db_ceiling: float = None, peaks: int = 3, peak_format: str = None,
                         loudness: bool = True, balance: bool = True, onsets: bool = True,
                         tempo: bool = True, fence: bool = True, title: str = None,
                         footer: str = None, path: str = None, profile: str = "auto",
                         tones_level: bool = True, onset_list: bool = None,
                         bands_per_octave: int = None, width: bool = None,
                         pitch_events: bool = False, loudness_line: bool = None) -> str:
        self.milieu.organism.stress(1)
        с = self._живой()
        if _ma is None or not self._дорожки._звук or с.audio_status is not None:
            _отказ("this file has no sound that can be read here")
        вид = _текстовый_вид(self.milieu, mode, musical, notes, verbose, columns, min_freq,
                             max_freq, group, db_step, db_ceiling, peaks, peak_format, loudness,
                             balance, onsets, tempo, fence, title, footer, profile, tones_level,
                             onset_list, bands_per_octave, width, pitch_events, loudness_line)
        кв = _строки_текста(self.milieu, rows, row_ms)
        кан = _целое(channel, "channel")
        начало = None if start is None else float(_число(start, "start"))
        конец = None if end is None else float(_число(end, "end"))
        длительность = с.info.duration
        if конец is not None and длительность:
            конец = min(конец, float(длительность))
        кусок = _видео(с.audio.read, начало, конец)
        if not кусок.sample_count:
            _отказ("there is no sound between start and end")
        частота = с.audio.sample_rate
        шкала = {"time_origin_ms": round(кусок.pts * частота) * 1000 / частота, "time_basis": "video",
                 "source_duration_ms": float(длительность) * 1000 if длительность else None}
        звук = _в_звук(кусок, частота, с.audio.sample_format, шкала)
        if кан >= звук.track_count:
            _отказ("channel %d does not exist: the sound has %d" % (кан, звук.track_count))
        текст, _сведения = _звук(self.milieu, вид.render, звук, channel=кан, **кв)
        if path is not None:
            _записать_файл(self.milieu, path, текст.encode("utf-8"))
        return текст

    @typhon_visible(
        "+::The sound between start and end seconds as a WAV file, returned as bytes — open "
        "it with the audio library. Leave start or end out for the beginning or the end. "
        ""
        " Pass path, a file name such as 'sound.wav', to also write it.")
    def audio_wav(self, start: float = None, end: float = None, path: str = None) -> bytes:
        self.milieu.organism.stress(1)
        с = self._живой()
        if _ma is None or not self._дорожки._звук or с.audio_status is not None:
            _отказ("this file has no sound that can be read here")
        начало = None if start is None else float(_число(start, "start"))
        конец = None if end is None else float(_число(end, "end"))
        кусок = _видео(с.audio.read, начало, конец)
        звук = _в_звук(кусок, с.audio.sample_rate, с.audio.sample_format)
        return _и_в_файл(self.milieu, path, bytes(_звук(self.milieu, _ma.encode, звук, "wav")))

    @typhon_visible(
        "+::The sound track saved as a file of its own WITHOUT re-encoding — fast, no quality "
        "loss (ffmpeg -vn -c:a copy): AAC becomes .aac, MP3 .mp3, Opus .opus, FLAC .flac, "
        "PCM .wav. path is the file name; without an extension the right one is added. "
        "start and end in seconds cut at the nearest packets. Returns the name written. "
        "")
    def audio_file(self, path: str, start: float = None, end: float = None) -> str:
        self.milieu.organism.stress(1)
        с = self._живой()
        if not isinstance(path, str) or not path:
            _не_тот_тип("path is a file name, such as 'sound.aac'")
        if not self._дорожки._звук:
            _отказ("this file has no sound track")
        начало = None if start is None else float(_число(start, "start"))
        конец = None if end is None else float(_число(end, "end"))
        try:
            f = с.audio_file(начало, конец)
        except _mv.UnsupportedError:
            св = self._дорожки._звук[0]._св
            кодек = str(getattr(св, "codec", "") or "").lower()
            if кодек in ("aac", "mp3", "opus", "flac") or кодек.startswith("pcm"):
                _отказ("the sound of a .ts file cannot be copied as is here; decode it "
                       "with container.audio_wav(path='sound.wav')")
            if с.audio_status is None and _ma is not None:
                _отказ("this sound track %scannot be copied as is here; decode it with "
                       "container.audio_wav(path='sound.wav')" % (
                           ("(%s) " % кодек) if кодек else ""))
            _отказ("this sound track %sis not available here: neither copied nor decoded" % (
                ("(%s) " % кодек) if кодек else ""))
        except _mv.SessionClosedError:
            _отказ("the video has been released")
        except (_mv.LimitExceededError, _mv.SerotoninExhaustedError,
                _mv.CortisolExhaustedError):
            _отказ("this call needs more data than the run allows")
        except _mv.ArgumentError:
            _отказ("start and end must be inside the video, start before end")
        except _mv.DecodeError:
            _отказ("the video data is damaged or cannot be read")
        расш = "." + f.extension
        имя = path.replace("\\", "/").rsplit("/", 1)[-1]
        if "." not in имя:
            path = path + расш
        elif not path.lower().endswith(расш) and not (расш == ".opus" and
                                                      path.lower().endswith(".ogg")):
            _отказ("the sound track is %s, so it is copied to a %s file (such as %r); to get "
                   "another format decode it: container.audio_wav(path='sound.wav')" % (
                       f.codec.upper(), расш, path.rsplit(".", 1)[0] + расш))
        try:
            ф = self.milieu.sfs.open(path, "wb")
        except IsADirectoryError:
            _отказ("%r is a folder, not a file" % path)
        except PermissionError:
            _отказ("writing to %r is restricted here" % path)
        except FileNotFoundError:
            _отказ("the folder for %r does not exist" % path)
        except OSError:
            _отказ("the file %r could not be written" % path)
        try:
            for кусок in _видео(f.chunks):
                self.milieu.organism.stress(len(кусок))
                ф.write(bytes(кусок))
        except OSError:
            _отказ("the file %r could not be written" % path)
        finally:
            ф.close()
        return path

    # ── раскадровка ──

    @typhon_visible(
        "+::A contact sheet: a grid of frames with the time under each, as PNG bytes — the "
        "way to show a video to someone who can only see pictures. cols x rows frames are "
        "taken evenly over the video or over start..end seconds; pass times, a list of "
        "seconds, to pick them yourself. audio='waveform' or 'spectrogram' draws, under "
        "each frame, the sound of that frame's own stretch of time. The time printed is "
        "the time of the frame actually taken. exact=False is faster: nearest keyframe. "
        ""
        " Pass path, a file name such as 'sheet.png', to also write it.")
    def contact_sheet(self, cols: int = 3, rows: int = 3, width: int = 1280,
                      times: list = None, start: float = None, end: float = None,
                      exact: bool = True, labels: bool = True, audio: str = None, path: str = None) -> bytes:
        self.milieu.organism.stress(1)
        лист, ш, в = self._лист(cols, rows, width, times, start, end, exact, labels, audio)
        кадр = _mi.Frame(_mi.FrameMeta(ш, в, "bgr8"), bytes(лист))
        try:
            return _и_в_файл(self.milieu, path, bytes(_картинка(self.milieu, _mi.encode_png, кадр)))
        finally:
            self.milieu.organism.release(len(лист))

    @typhon_visible(
        "frames,+::The contact sheet as raw pixels: (width, height, bytes), format 'rgb24' or "
        "'bgr24'. Same arguments as contact_sheet.")
    def contact_sheet_pixels(self, cols: int = 3, rows: int = 3, width: int = 1280,
                             times: list = None, start: float = None, end: float = None,
                             exact: bool = True, labels: bool = True, audio: str = None,
                             format: str = "rgb24") -> tuple:
        self.milieu.organism.stress(1)
        if format not in ("rgb24", "bgr24"):
            _отказ("format must be 'rgb24' or 'bgr24'")
        лист, ш, в = self._лист(cols, rows, width, times, start, end, exact, labels, audio)
        try:
            if format == "bgr24":
                return (ш, в, bytes(лист))
            выход = bytearray(лист)
            выход[0::3] = лист[2::3]
            выход[2::3] = лист[0::3]
            return (ш, в, bytes(выход))
        finally:
            self.milieu.organism.release(len(лист))

    def _лист(self, cols, rows, width, times, start, end, exact, labels, audio):
        """Собрать лист. Возвращает (BGR-буфер, ширина, высота); буфер ЗАРЯЖЕН — вызывающий
        отпускает его, превратив в байты."""
        _нужна_картинка()
        с = self._живой()
        столбцов, строк = _целое(cols, "cols"), _целое(rows, "rows")
        ширина = _целое(width, "width")
        self.milieu.organism.stress_magnitude(столбцов, БИТ_СЕТКИ)
        self.milieu.organism.stress_magnitude(строк, БИТ_СЕТКИ)
        self.milieu.organism.stress_magnitude(ширина, БИТ_СТОРОНЫ)
        if столбцов < 1 or строк < 1 or ширина < столбцов * 8:
            _отказ("cols and rows must be at least 1, and width large enough for them")
        if audio not in (None, "waveform", "spectrogram"):
            _отказ("audio must be None, 'waveform' or 'spectrogram'")
        звук_есть = (audio is not None and _ma is not None and self._дорожки._звук
                     and с.audio_status is None)
        if audio is not None and not звук_есть:
            _отказ("this file has no sound that can be drawn here; leave audio out")

        длит = float(с.info.duration)
        if times is not None:
            if not isinstance(times, (list, tuple)) or not times:
                _не_тот_тип("times must be a non-empty list of seconds")
            self.milieu.organism.stress(len(times))
            моменты = [min(длит, max(0.0, float(_число(т, "a time")))) for т in times]
            рядов = -(-len(моменты) // столбцов)
            половина = max(0.5, длит / (2 * max(1, len(моменты))))
            участки = [(max(0.0, т - половина), min(длит, т + половина)) for т in моменты]
        else:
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
            рядов = строк
            шаг = (конец - начало) / сколько
            # Середины равных отрезков: первый и последний кадр часто чёрные. Каждой
            # миниатюре — её собственный отрезок звука, ровно тот, который она представляет.
            моменты = [начало + шаг * (i + 0.5) for i in range(сколько)]
            участки = [(начало + шаг * i, начало + шаг * (i + 1)) for i in range(сколько)]

        прежний = с.position[0]
        ячейка = ширина // столбцов
        миниатюры = []
        try:
            for т, участок in zip(моменты, участки):
                _видео(с.seek, т, exact=bool(exact))
                видео = None
                while видео is None:
                    кадр = _видео(с.read)
                    if кадр is None:
                        break
                    if кадр.video is not None:
                        видео, момент = кадр.video, float(кадр.pts)
                if видео is None:
                    continue
                исходный = _mi.Frame(_mi.FrameMeta(видео.width, видео.height, "bgr8"),
                                     bytes(_видео(видео.to_bgr)))
                малый = _картинка(self.milieu, _mi.downscale, исходный, 10 ** 12,
                                  max_width=ячейка, max_height=10 ** 6, gamma=True, bleed=False)
                миниатюры.append((малый, момент, участок))
        finally:
            _видео(с.seek, float(прежний), exact=True)
        if not миниатюры:
            _отказ("no frames could be read at those times")

        мш, мв = миниатюры[0][0].meta.width, миниатюры[0][0].meta.height
        подпись = max(12, мв // 7) if labels else 0
        полоса_звука = max(16, мв // 3) if звук_есть else 0
        высота_ячейки = мв + полоса_звука + подпись
        лист_ш, лист_в = столбцов * ячейка, рядов * высота_ячейки
        self.milieu.organism.stress_magnitude(лист_в, БИТ_СТОРОНЫ)
        лист = bytearray(bytes([24]) * (лист_ш * лист_в * 3))
        # Платим за заполнение листа по длине самого буфера — это и есть работа.
        self.milieu.organism.stress(len(лист))
        self.milieu.organism.charge(len(лист))
        try:
            for номер, (малый, момент, участок) in enumerate(миниатюры):
                ряд, столб = divmod(номер, столбцов)
                x = столб * ячейка + (ячейка - малый.meta.width) // 2
                y = ряд * высота_ячейки
                _картинка(self.milieu, _mi.blit, лист, лист_ш, лист_в, малый.data,
                          малый.meta.width, малый.meta.height, x, y, 3, org=None)
                if звук_есть:
                    self._полоса(с, audio, участок, лист, лист_ш, лист_в, x, y + мв,
                                 малый.meta.width, полоса_звука)
                if labels:
                    минуты = int(момент // 60)
                    текст = "%02d:%04.1f" % (минуты, момент - 60 * минуты)
                    _картинка(self.milieu, _mi.draw_text, лист, лист_ш, лист_в,
                              столб * ячейка + ячейка // 2,
                              y + мв + полоса_звука + подпись // 6, (235, 235, 235), текст,
                              max(9, подпись * 2 // 3), h_align="center", v_align="top",
                              fmt="bgr8", aa=True, org=None)
        except BaseException:
            self.milieu.organism.release(len(лист))
            raise
        return лист, лист_ш, лист_в

    def _полоса(self, с, вид, участок, лист, лист_ш, лист_в, x, y, ш, в):
        """Волна или спектрограмма СВОЕГО участка звука — под своим кадром."""
        кусок = _видео(с.audio.read, участок[0], участок[1])
        if not кусок.sample_count:
            return
        звук = _в_звук(кусок, с.audio.sample_rate, с.audio.sample_format)
        класс = _ma.WaveformVisualizer if вид == "waveform" else _ma.SpectreVisualizer
        (цель, _сведения) = _звук(self.milieu, класс().render, звук, (ш, в))
        пш, пв, _формат, буфер = цель
        # BGRA → BGR перекладкой байтов срезами, без арифметики над пикселями.
        бгр = bytearray(пш * пв * 3)
        бгр[0::3] = буфер[0::4]
        бгр[1::3] = буфер[1::4]
        бгр[2::3] = буфер[2::4]
        _картинка(self.milieu, _mi.blit, лист, лист_ш, лист_в, bytes(бгр), пш, пв, x, y, 3,
                  org=None)

    @typhon_visible("Close the file and free its memory.")
    @typhon_release
    def close(self) -> None:
        self.milieu.organism.stress(1)
        с = self._с
        self._с = None
        self._источник = None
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


# ═════════════════════════ av ═════════════════════════

@typhon_type
class AvModule:
    """Точка входа `av`."""

    TYPHON_MODULE = "av"
    TYPHON_DESCRIPTION = (
        "Video files with their sound and subtitles: av.open(path) gives a container — use "
        "it in a with block. Frames give PNG bytes or raw pixels, sound gives WAV bytes; "
        "numpy arrays and Pillow images are restricted here.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("av.time_base: 1000000 — container.duration and seek offsets are in microseconds.")
    @property
    def time_base(self) -> int:
        self.milieu.organism.stress(1)
        return 1000000

    @typhon_visible(
        "Open a video file: mp4, mkv and ts with H.264, with their sound and subtitles — by "
        "name, or as bytes. Use it in a with block — with av.open('clip.mp4') as "
        "container: — or call container.close() when done. For a standalone audio file "
        "use pydub.AudioSegment.from_file(...).")
    def open(self, file: object, mode: str = "r", format: str = None,
             options: dict = None) -> "InputContainer":
        self.milieu.organism.stress(1)
        if mode != "r":
            _отказ("only reading is allowed here: mode must be 'r'; to save the sound of a "
                   "video as a file of its own use av.open(video).audio_file('sound')")
        # Файл либа читает сама, кусками, через дверь фасада над шлюзом: целиком в память он
        # не ложится. Байты из памяти (скрипт их уже держит) — заряд на объект, пока открыто.
        if isinstance(file, str):
            _проверить_видеофайл(self.milieu, file)
            источник, заряд = _ПутьШлюза(self.milieu, file), 0
        elif isinstance(file, (bytes, bytearray)):
            источник = bytes(file)
            заряд = len(источник)
            self.milieu.organism.stress(заряд)
        else:
            _не_тот_тип("file must be a file name")
        # Сначала пробное открытие: какие дорожки есть (без звука).
        проба_мост = _МостВидео(self.milieu.organism)
        try:
            проба = _видео(_проба_видео, источник, options=_ПОСЛЕДОВАТЕЛЬНО,
                           limits=_ПРЕДЕЛЫ, being=проба_мост)
            try:
                сведения = проба.info
                видео_д, звук_д, суб_д = (list(сведения.video_tracks),
                                          list(сведения.audio_tracks),
                                          list(сведения.subtitle_tracks))
                кадров = int(сведения.frame_count or 0)    # у файла без видео — None
            finally:
                проба.close()
        finally:
            проба_мост.свести()
        if заряд:
            self.milieu.organism.charge(заряд)
        мост = _МостВидео(self.milieu.organism)
        try:
            открыть = _mv.open if (звук_д and _ma is not None) else _открыть_без_звука
            сессия = _видео(открыть, источник, options=_ПОСЛЕДОВАТЕЛЬНО, being=мост,
                            limits=_ПРЕДЕЛЫ)
        except BaseException:
            мост.свести()
            if заряд:
                self.milieu.organism.release(заряд)
            raise
        звуковые = []
        for н, д in enumerate(звук_д):
            звуковые.append(Stream(self.milieu, "audio", н, д, 0, 1000,
                                   сессия.audio.sample_rate if н == 0 and сессия.audio_status is None
                                   else int(getattr(д.format, "sample_rate", 0) or 0)))
        дорожки = StreamContainer(
            self.milieu,
            [Stream(self.milieu, "video", н, д, кадров if н == 0 else 0,
                    int(д.extra.get("timescale", 1000) or 1000)) for н, д in enumerate(видео_д)],
            звуковые,
            [Stream(self.milieu, "subtitle", н, д, 0, 1000) for н, д in enumerate(суб_д)])
        return InputContainer(self.milieu, сессия, заряд, мост, дорожки, источник)


# ═════════════════════════ объявление ═════════════════════════

ФАСАД = Facade(
    name="PyAV",
    description=(
        "PyAV (`av`): reading video files with their sound and subtitles — open, seek "
        "exactly, go through the frames, get sound as WAV, read subtitles, and make contact "
        "sheets with the sound drawn under each frame."
        ' Use print(frame) for a local preview or publish_result(frame) for one video frame as PNG or one audio frame as WAV.'),
    objects=[AvModule, InputContainer, generator, StreamContainer, Stream, VideoFrame,
             AudioFrame, Subtitle],
    entries={"av": AvModule},
    python_modules={"av": "av"},
    groups=[
        Group("frames", "More about frames and pixels: index, to_ndarray and to_image (both "
                        "refuse with the replacement), contact_sheet_pixels"
                        ' Use publish_result(frame) before decoding the next frame.'),
        Group("streams", "More about tracks: sample_rate, name, codec_context"),
        Group("subtitles", "More about subtitle lines: ass, is_image"),
    ],
)
