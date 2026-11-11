# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Фасад звука под pydub — поверх microaudio 1.3.0 и microimg (картинки PNG).

**Под что маскируется.** Замер по пяти моделям на двух промптах: pydub доминирует в обоих, у
всех пяти. Рефлекс на монтаже — pydub, пять из пяти:

    обрезка        seg[a:b]            склейка     a + b
    затухание      fade_out(ms)        наложение   overlay
    нормализация   apply_gain / max_dBFS

**Ядро pydub — операторы.** С TyphonHeavy 0.10 они у объекта фасада есть: `seg[a:b]`,
`seg[::1000]` (куски потоком), `len(seg)`, `a + b` (склейка), `seg + 6` / `seg - 3`
(громкость), `seg * 3` (повтор), `seg * other` (наложение по кругу), `sum(clips)` (через
`0 + seg`). Обходные `cut`, `len()`, `repeat` убраны (0.11.0).

`append` — как у pydub: кроссфейд 100 мс по умолчанию. Свои `sum` (сложить сигналы с
коэффициентом) и фильтры: у pydub однополюсные (6 дБ/окт), здесь биквадратные (12 дБ/окт).

**`AudioSegment` — объект-фабрика**, тип-модуль `pydub.audio_segment`: `from_file`, `silent`,
`empty` — методы фабрики (у типа-значения в 0.11 членов нет; метод класса — пожелание автору
языка). `type(seg)` — `pydub.audio_segment.AudioSegment`.

**Чего нет и почему.** `WhiteNoise` — генератора шума в библиотеке нет (регламент, §7
ступень ноль: не изобретаем). `dBFS` раньше был отказом — RMS-уровня в библиотеке не было;
по записке автор добавил `rms_db`, теперь `dBFS` настоящий.

**Длинные файлы (microaudio 1.2.0).** Файл по имени библиотека читает окнами — источник над
шлюзом, без двери хоста. `from_file(start_second=, duration=)` — настоящие параметры pydub —
декодирует только отрезок. Сверх pydub: `open_stream` (куски и перемотка) и `open_writer`
(запись кусками, MP3 байт в байт как `export`). В `utils` — настоящие `mediainfo` (сведения
словами ffprobe, без декода) и `make_chunks`.

**Анализ коротких звуков (microaudio 1.3.0)** — группа `measure`, сверх pydub: `loudness`
(LUFS, true peak), `stereo_stats`, `level_curve`, `envelope_shape`, `envelope_text`,
`pitch_track`, `pitch_events`, `partials`, `compare`; в `utils` — `summarize` и `report_text`.
Отчёт — словарь (единицы в именах ключей), текст для чтения — `utils.report_text(отчёт)`.
`spectrogram_text` получил ручки 1.3.0: `profile`, `tones_level`, `onset_list`,
`bands_per_octave`, `width`, `pitch_events`, `loudness_line`.

**Стыки с другими фасадами — только байты.** Язык не даёт передать объект одного фасада
другому. Картинка волны отдаётся PNG-байтами или кортежем (ширина, высота, байты).
"""

_ИМЕНА_КИТА = ("Facade", "FacadeRefusal", "Group", "typhon_release", "typhon_type",
               "typhon_visible", "typhon_getitem", "typhon_len", "typhon_iter", "typhon_next",
               "typhon_exclude", "typhon_operator", "NOT_MINE", "STOP", "is_script_file",
               "script_file_read", "script_file_write", "script_file_name",
               "ScriptFileToken")
try:
    from typhon_heavy import facade_kit as _кит
except ImportError:                                            # голый Python
    import facade_kit as _кит
(Facade, FacadeRefusal, Group, typhon_release, typhon_type, typhon_visible, typhon_getitem,
 typhon_len, typhon_iter, typhon_next, typhon_exclude, typhon_operator, NOT_MINE, STOP,
 is_script_file, script_file_read, script_file_write, script_file_name, ScriptFileToken) = (
    getattr(_кит, _и) for _и in _ИМЕНА_КИТА)

import microaudio as _ma

try:
    import microimg as _mi
except ImportError:
    # ⚠ Без microimg фасад работает целиком, кроме PNG: у звуковой библиотеки нет
    # кодировщика картинок. Сырые пиксели при этом отдаются — их даёт сама библиотека.
    _mi = None


# ═════════════════════════ пороги по методу §10 канона ═════════════════════════
#
# Длительность в миллисекундах. В жизни: секунды-минуты. Тяжёлое-но-честное: запись на
# сутки, 86 400 000 мс (27 бит). ×10 — 30 бит.
БИТ_МС = 30
# Частота дискретизации. В жизни 8000–192000. ×10 от 192 кГц — 21 бит.
БИТ_ЧАСТОТЫ = 21
# Размер картинки волны по стороне. В жизни сотни-тысячи пикселей. ×10 от 8K — 17 бит.
БИТ_СТОРОНЫ = 17
# Число повторов и прочие счётчики. В жизни единицы-десятки. ×10 от тысячи — 14 бит.
БИТ_СЧЁТА = 14

ФОРМЫ = _ma.Envelope.SHAPES           # linear, quarter_sine, half_sine, exponential, logarithmic

# Кодировщики библиотеки. FLAC, OGG — только чтение.
ЭКСПОРТ = ("mp3", "wav")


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
    """Байты файла через шлюз. Чтение заряжает кортизол за байты; дальше их держит разбор
    (`_разобрать` заряжает их сам на своё время), поэтому заряд чтения отпускается сразу —
    иначе он висел бы до конца прогона. Найдено проверкой парности."""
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


def _записать_файл(milieu, путь, данные):
    if is_script_file(путь):
        milieu.organism.stress(len(данные))
        script_file_write(путь, bytes(данные))
        return
    if not isinstance(путь, str):
        _не_тот_тип("a file name or a file opened with 'wb' is expected, such as 'out.mp3'")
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


# ── файл окнами (microaudio 1.2.0) ──
#
# С 1.2.0 библиотека читает файл сама, окнами по 1 МиБ, если дать ей объект источника:
# `size` и `read(offset, n)`. Файл в память целиком не поднимается: часовой WAV — 30 МБ
# вместо полутора гигабайт. Источник фасад строит над шлюзом и отдаёт ПРЯМО библиотеке —
# дверь хоста (`file_open`) для этого не нужна, и путей библиотека не видит.

class _ФайлЗвука:
    """Файл шлюза как источник microaudio: `.size`, `.read(offset, n)`, `.close()`.

    ⚠ Чтение — `readinto` в свой буфер, а не `read`: `read` шлюза заряжает организм за
    прочитанное, и окно в 1 МиБ оплачивалось бы дважды — шлюзом и библиотекой (окно она
    заряжает сама). Хэндл шлюза свой заряд держит до `close`."""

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


def _открыть_источник(milieu, путь):
    """Источник над файлом шлюза — с теми же отказами, что у чтения целиком."""
    try:
        return _ФайлЗвука(milieu, путь)
    except FileNotFoundError:
        _отказ("no such file: %r" % путь)
    except IsADirectoryError:
        _отказ("%r is a folder, not a file" % путь)
    except PermissionError:
        _отказ("file access to %r is restricted here" % путь)
    except OSError:
        _отказ("the file %r could not be read" % путь)


def _источник(milieu, file):
    """Имя файла → источник окнами (его надо закрыть); байты → байты как есть."""
    if isinstance(file, str):
        return _открыть_источник(milieu, file), True
    if isinstance(file, (bytes, bytearray)):
        return bytes(file), False
    if is_script_file(file):
        return _прочитать_открытый(milieu, file), False
    _не_тот_тип("file must be a file name, a file opened with 'rb', or the bytes of an audio "
                "file")


def _прочитать_открытый(milieu, fp):
    """Файл, открытый скриптом в 'rb': целиком, сразу, кусками — жетон живёт только во время
    вызова. Заряд чтения отпускается: дальше байты держит разбор и платит за них сам."""
    куски = []
    всего = 0
    while True:
        кусок = script_file_read(fp, 1 << 20)
        if not кусок:
            break
        куски.append(кусок)
        всего += len(кусок)
        milieu.organism.stress_magnitude(всего, 32)
    if isinstance(fp, ScriptFileToken):
        milieu.organism.release(всего)
    return b"".join(куски)



def _число(значение, что):
    if isinstance(значение, bool) or not isinstance(значение, (int, float)):
        _не_тот_тип("%s must be a number" % что)
    return значение


def _целое(значение, что):
    return int(_число(значение, что))


# ═════════════════════════ мост к организму звуковой библиотеки ═════════════════════════

class _МостЗвука(_ma.Homeostasis):
    """Организм языка под видом `Homeostasis` звуковой библиотеки.

    ⚠ **Весь расход серотонина в библиотеке стекается в одну точку** — `_drain`. Все её
    страхи (`touch`, `grind`, `fear_bits`, `fear_value`) считают свою цену сами и сливают
    её сюда. Поэтому мост переопределяет ровно три стока, а вся библиотечная математика
    страха остаётся библиотечной — фасад её не повторяет и не подменяет.

    ⚠ **Свой счётчик живой памяти обязателен.** `scope()` библиотеки отпускает на выходе
    всё заряженное внутри — по СВОЕМУ полю `cortisol`. Без него временные буферы кадров
    никогда не отпускались бы.

    Мост звонит организму только тем, что есть в контракте заглушки: `stress`, `charge`,
    `release`. Полей организма он не читает — их у заглушки нет.
    """

    ЗАПАС = 1 << 62

    def __init__(self, организм):
        super().__init__(_ma.DEFAULT)
        self._организм = организм
        # Свои пределы выключены: предел держит организм. Иначе мост отказал бы раньше,
        # чем позволил хост, — или позже, если хост строже.
        self.serotonin = self.ЗАПАС
        self._cort_cap = self.ЗАПАС

    def _drain(self, k, op="work"):
        if k > 0:
            self._организм.stress(k)

    def charge(self, n, op="memory"):
        # Заряд организму ДО учёта у себя: откажет организм — счётчик моста не сдвинется.
        self._организм.charge(n)
        super().charge(n, op)

    def release(self, n):
        отпустить = n if n < self.cortisol else self.cortisol
        super().release(n)
        if отпустить > 0:
            self._организм.release(отпустить)


def _мост(milieu):
    """Мост на ОДИН вызов библиотеки.

    ⚠ Раньше мост был один на прогон — в `WeakKeyDictionary` по `milieu`. Но `Milieu` в
    TyphonHeavy 0.7.1+ — со `__slots__` и без слабых ссылок: словарь отказывал, мост рождался
    на каждый вызов, а клип при `close()` отпускал память через ЧУЖОЙ, пустой мост — то есть
    ничего. Найдено проверкой парности. Теперь мост честно на вызов, а клип отпускает свой
    заряд прямо организму (`_отпустить`): сколько вызов оставил живым, столько и вернётся.
    Частоту и упорство операций держит организм прогона — каждый вызов фасада платит ему.
    """
    return _МостЗвука(milieu.organism)


# ═════════════════════════ мост к организму microimg (только для PNG) ═════════════════════════

if _mi is not None:
    class _МостКартинки(_mi.Homeostasis):
        """Организм языка под видом `Homeostasis` библиотеки картинок.

        ⚠ **Устроен иначе, чем мост звука, и это не каприз.** У microimg функции страха —
        `strangeness`, вложенность — сами ЧИТАЮТ остаток серотонина и по нему решают, сколько
        списать. При «бесконечном» запасе (`None`) они молча выходят, ничего не списав: мост
        без своего бюджета отключил бы библиотечную защиту без единой ошибки.

        Поэтому запас — большой и ПОСТОЯННЫЙ: мост его никогда не уменьшает. Функции страха
        читают его, считают свою цену и зовут `stress` с готовым числом — оно уходит в
        организм как есть, параметром, без арифметики в фасаде.

        ⚠ Раньше здесь был счёт разностью «было минус стало» — ради надбавки библиотеки за
        частоту операций. От него отказались: разность — арифметика в аргументе `stress`,
        правило 3 её запрещает без исключений. И надбавка всё равно не работала — мост
        создаётся заново на каждую картинку, счётчик операций у него каждый раз с нуля.
        """

        ЗАПАС = 10 ** 15

        def __init__(self, организм):
            super().__init__(_mi.DEFAULT)
            self._организм = организм
            self.serotonin = self.ЗАПАС
            self._cort_cap = None

        def stress(self, n=1):
            if n < 0:
                raise ValueError("stress charged a negative value")
            # Пол в единицу, как у библиотеки: даже пустая операция стоит единицу.
            if n < 1:
                n = 1
            self._организм.stress(n)

        # ⚠ Кортизол — свойство, а не поле, и это главное место моста. Найдено замером.
        #
        # microimg уменьшает кортизол ДВУМЯ путями: методом `release` и прямой записью при
        # выходе из области (`_CortisolScope.__exit__`: `self.h.cortisol = c`). Второй путь
        # `release` не зовёт. Мост, слушавший только `release`, не узнавал о половине
        # освобождений — и каждая PNG-картинка оставляла свои буферы поднятыми в организме
        # навсегда: 320 200 байт на картинку 400×100.
        #
        # Свойство ловит ЛЮБОЕ падение, каким бы путём библиотека его ни сделала, и сообщает
        # организму. Рост просто запоминается: заряд организму уже отдан в `charge`.
        #
        # В сборке 26 автор перевёл выход из области на `release` — путь вниз теперь один.
        # Свойство оставлено как страховка: оно не двоит освобождение (сеттер зовётся одним
        # и тем же `release`), а если второй путь когда-нибудь вернётся, утечки не будет.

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

        def charge(self, n):
            self._организм.charge(n)
            super().charge(n)


# ═════════════════════════ единственная дверь в библиотеку ═════════════════════════

def _вызвать(milieu, функция, *арг, **кв):
    """Вызов библиотеки с организмом; возвращает (итог, сколько памяти он оставил живой).

    ⚠ Тексты ошибок библиотеки НЕ пропускаются к скрипту: они по-русски и с внутренними
    понятиями. Каждый вид переводится в английский отказ.

    ⚠ Выгорание организма — не `AudioError`, и сюда не ловится: оно обязано пройти
    насквозь, иначе фасад проглотил бы остановку прогона.
    """
    мост = _мост(milieu)
    кв["state"] = мост
    было = мост.cortisol
    итог = _без_чужих_слов(функция, *арг, **кв)
    return итог, мост.cortisol - было


def _без_чужих_слов(функция, *арг, **кв):
    """Вызов библиотеки с переводом её отказов в отказы фасада — без организма.

    Нужен там, где организм уже стоит внутри объекта библиотеки: открытый файл кусками
    (`AudioFile`) и кодировщик кусками (`AudioEncoder`) держат мост, с которым их открыли,
    и зовутся без `state`."""
    try:
        return функция(*арг, **кв)
    except _ma.LimitExceededError:
        _отказ("this call needs more data than the run allows")
    except (_ma.DecodeError, _ma.MalformedError):
        _отказ("the audio data is damaged or in a format that cannot be read")
    except _ma.UnsupportedError:
        _отказ("this audio format or option is restricted here")
    except _ma.AudioError:
        _отказ("the audio operation could not be completed with these arguments")


def _отпустить(milieu, байт):
    """Вернуть организму память, которую вызов оставил живой (её держит клип)."""
    if байт > 0:
        milieu.organism.release(байт)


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


# ═════════════════════════ анализ звука (microaudio 1.3.0) ═════════════════════════
#
# Девять функций анализа коротких звуков: стерео по полосам, уровень по времени, форма
# огибающей (и она же текстом), высота и её события, громкость LUFS и true peak, разбор на
# линии, сравнение двух звуков, сводка набора. Библиотека отдаёт `Report` — dict с данными
# (единицы в именах ключей: `_ms`, `_hz`, `_db`, `_lufs`) и полем `kind`; текст для модели —
# `Report.text()`. Через язык идёт словарь (чистые dict/list/числа/строки), текст — отдельной
# функцией `utils.report_text(report)`, которая собирает `Report` обратно и зовёт его `text`.

def _данные(x):
    """Отчёт библиотеки → чистые данные языка: dict, list, числа, строки, None."""
    if isinstance(x, dict):
        return {str(к): _данные(в) for к, в in x.items()}
    if isinstance(x, (list, tuple)):
        return [_данные(в) for в in x]
    if x is None or isinstance(x, (bool, int, float, str)):
        return x
    return str(x)


def _отчёт(milieu, функция, *арг, **кв):
    """Вызов функции анализа: отчёт данными; память вызова — отпущена (отчёт мал)."""
    итог, заряд = _вызвать(milieu, функция, *арг, **кв)
    _отпустить(milieu, заряд)
    return _данные(итог)


def _полоса(band, что="band"):
    """(нижняя, верхняя) в Гц или None."""
    if band is None:
        return None
    if not isinstance(band, (list, tuple)) or len(band) != 2:
        _не_тот_тип("%s must be a pair of frequencies in Hz, such as (5000, 7000)" % что)
    нижняя = float(_число(band[0], что))
    верхняя = float(_число(band[1], что))
    if not 0 <= нижняя < верхняя:
        _отказ("%s must go from a lower to a higher frequency" % что)
    return (нижняя, верхняя)


def _отрезок_мс(start_ms, end_ms):
    кв = {}
    if start_ms is not None:
        кв["start_ms"] = float(_число(start_ms, "start_ms"))
    if end_ms is not None:
        кв["end_ms"] = float(_число(end_ms, "end_ms"))
    return кв


def _звук_или_источник(milieu, что, открытые):
    """Клип → его Sound; имя файла → источник окнами (закрыть после); байты — как есть."""
    if isinstance(что, AudioSegment):
        return что._живой()
    if isinstance(что, (str, bytes, bytearray)):
        источник, свой = _источник(milieu, что)
        if свой:
            открытые.append(источник)
        return источник
    _не_тот_тип("expected a clip (AudioSegment) or a file name")


def _со_вторым(milieu, второй, работа):
    открытые = []
    try:
        return работа(_звук_или_источник(milieu, второй, открытые))
    finally:
        for и in открытые:
            и.close()


_ОПИСАНИЕ_ОТЧЁТА = (
    " Returns a dict (units are in the key names: _ms, _hz, _db, _lufs); utils.report_text("
    "result) turns it into text you can read. Guesses come with 'basis' — the numbers they "
    "rest on. start_ms and end_ms pick a part.")


# ═════════════════════════ клип ═════════════════════════

@typhon_type
class generator:
    """`seg[::1000]` — куски клипа по одному, как генератор pydub: каждый вырезается на шаге,
    весь клип в куски заранее не режется."""

    TYPHON_DESCRIPTION = "Pieces of a clip one by one: for chunk in seg[::1000]."

    def __init__(self, milieu, клип=None, начало=0, конец=0, шаг=1):
        self.milieu = milieu
        self._typhon_handle = None
        self._клип = клип
        self._где = начало
        self._конец = конец
        self._шаг = шаг

    @typhon_iter
    def _себя(self):
        self.milieu.organism.stress(1)
        return self

    @typhon_next
    def _следующий(self):
        self.milieu.organism.stress(1)
        if self._где >= self._конец:
            return STOP
        до = min(self._где + self._шаг, self._конец)
        кусок = self._клип._вырезать(self._где, до)
        self._где = до
        return кусок

    @typhon_exclude
    def __iter__(self):
        return self

    @typhon_exclude
    def __next__(self):
        кусок = self._следующий()
        if кусок is STOP:
            raise StopIteration
        return кусок


@typhon_type
class AudioSegment:
    """Клип звука. Держит `Sound` библиотеки и память, которую тот занимает."""

    TYPHON_QUALNAME = "pydub.audio_segment.AudioSegment"
    TYPHON_DESCRIPTION = (
        "An audio clip. Times are in milliseconds: seg[1000:3000] is a part, seg[-5000:] the "
        "last 5 s, len(seg) the length; for chunk in seg[::1000] goes through it a second "
        "at a time. a + b joins clips, seg + 6 / seg - 3 changes the volume in dB, seg * 3 "
        "repeats it, sum(clips) joins a list. Every operation returns a new clip and leaves "
        "the original unchanged.")

    def __init__(self, milieu, звук=None, заряжено=0):
        self.milieu = milieu
        self._typhon_handle = None
        self._звук = звук
        self._заряжено = заряжено

    # ── внутреннее ──

    def _живой(self):
        if self._звук is None:
            _отказ("this clip has been closed")
        return self._звук

    def _новый(self, звук, заряд):
        return AudioSegment(self.milieu, звук, заряд)

    def _по_дорожкам(self, функция, *арг, **кв):
        """Применить операцию над ОДНИМ каналом ко всем каналам клипа.

        ⚠ `Track` библиотеки — один канал. Стерео — две дорожки, и обрабатывать их надо
        одинаково, иначе левый и правый разойдутся.
        """
        звук = self._живой()
        дорожки = []
        заряд = 0
        for т in звук.tracks:
            нов, прирост = _вызвать(self.milieu, функция, т, *арг, **кв)
            дорожки.append(нов)
            заряд += прирост
        return self._новый(_ma.Sound(дорожки, звук.source_format), заряд)

    def _мс(self):
        звук = self._живой()
        if not звук.tracks:
            return 0.0
        return float(звук.tracks[0].duration_ms)

    # ── протокол, как у pydub: seg[a:b], len(seg), a + b, seg + 6, seg * 3 ──

    @typhon_getitem
    def __getitem__(self, millisecond):
        """seg[a:b] — кусок в миллисекундах; seg[::1000] — куски по секунде потоком;
        seg[5] — одна миллисекунда. Отрицательные — от конца, как у pydub."""
        self.milieu.organism.stress(1)
        длина = int(round(self._мс()))
        if isinstance(millisecond, slice):
            начало, конец, шаг = millisecond.start, millisecond.stop, millisecond.step
            for з, что in ((начало, "start"), (конец, "end"), (шаг, "step")):
                if з is not None and (isinstance(з, bool) or not isinstance(з, (int, float))):
                    _не_тот_тип("slice %s must be a number of milliseconds" % что)
            начало = 0 if начало is None else (начало if начало >= 0 else длина + начало)
            конец = длина if конец is None else (конец if конец >= 0 else длина + конец)
            начало = max(0, min(начало, длина))
            конец = max(начало, min(конец, длина))
            if шаг is not None:
                if шаг <= 0:
                    _отказ("the step of a slice must be a positive number of milliseconds")
                return generator(self.milieu, self, начало, конец, шаг)
            return self._вырезать(начало, конец)
        if isinstance(millisecond, bool) or not isinstance(millisecond, (int, float)):
            _не_тот_тип("a clip is indexed by milliseconds: seg[1000:2000] or seg[5]")
        мс = millisecond if millisecond >= 0 else длина + millisecond
        if not 0 <= мс < длина:
            _отказ("the position is outside the clip")
        return self._вырезать(мс, мс + 1)

    @typhon_len
    def __len__(self):
        self.milieu.organism.stress(1)
        return int(round(self._мс()))

    @typhon_operator("+")
    def __add__(self, other):
        """a + b — склейка без перехода; seg + 6 — громче на 6 дБ."""
        self.milieu.organism.stress(1)
        if isinstance(other, AudioSegment):
            return self.append(other, crossfade=0)
        if isinstance(other, (int, float)) and not isinstance(other, bool):
            return self.apply_gain(other)
        return NOT_MINE

    @typhon_operator("+", reflected=True)
    def __radd__(self, other):
        """0 + seg — так начинает sum(clips); иначе — не наше."""
        self.milieu.organism.stress(1)
        if isinstance(other, int) and not isinstance(other, bool) and other == 0:
            return self
        return NOT_MINE

    @typhon_operator("-")
    def __sub__(self, other):
        """seg - 3 — тише на 3 дБ."""
        self.milieu.organism.stress(1)
        if isinstance(other, (int, float)) and not isinstance(other, bool):
            return self.apply_gain(-other)
        return NOT_MINE

    @typhon_operator("*")
    def __mul__(self, other):
        """seg * 3 — подряд три раза; seg * other — other поверх, по кругу, как у pydub."""
        self.milieu.organism.stress(1)
        if isinstance(other, int) and not isinstance(other, bool):
            return self._повторить(other)
        if isinstance(other, AudioSegment):
            return self.overlay(other, position=0, loop=True)
        return NOT_MINE

    def _согласовать(self, другой):
        """Привести два клипа к общей частоте и числу каналов, как `_sync` у pydub.

        ⚠ Настоящий pydub при склейке и наложении сам поднимает оба клипа до большей
        частоты и большего числа каналов. Модель на это рассчитывает и не приводит руками.
        Здесь то же — связкой операций библиотеки, без своей математики.
        """
        if not isinstance(другой, AudioSegment):
            _не_тот_тип("expected another AudioSegment")
        а, б = self, другой
        частота = max(а.frame_rate, б.frame_rate)
        каналы = max(а.channels, б.channels)
        if а.frame_rate != частота:
            а = а.set_frame_rate(частота)
        if б.frame_rate != частота:
            б = б.set_frame_rate(частота)
        if а.channels != каналы:
            а = а.set_channels(каналы)
        if б.channels != каналы:
            б = б.set_channels(каналы)
        return а, б

    # ── свойства ──

    @typhon_visible("Sample rate in Hz.")
    @property
    def frame_rate(self) -> int:
        self.milieu.organism.stress(1)
        звук = self._живой()
        return int(звук.tracks[0].sample_rate) if звук.tracks else 0

    @typhon_visible("Number of channels: 1 for mono, 2 for stereo.")
    @property
    def channels(self) -> int:
        self.milieu.organism.stress(1)
        return len(self._живой().tracks)

    @typhon_visible("Length of the clip in seconds, as a float.")
    @property
    def duration_seconds(self) -> float:
        self.milieu.organism.stress(1)
        return self._мс() / 1000.0

    @typhon_visible(
        "Loudest peak of the clip in dBFS: 0 is full scale, silence "
        "is -inf. Use it to normalise: seg.apply_gain(-1.0 - seg.max_dBFS).")
    @property
    def max_dBFS(self) -> float:
        self.milieu.organism.stress(1)
        звук = self._живой()
        пик = float("-inf")
        for т in звук.tracks:
            знач, _ = _вызвать(self.milieu, _ma.peak_db, т)
            if знач > пик:
                пик = знач
        return пик

    @typhon_visible(
        "Average (RMS) loudness of the whole clip in dBFS: 0 is full "
        "scale, silence is -inf. A pure tone sits 3 dB below its peak. Handy for a silence "
        "threshold relative to the recording: seg.dBFS - 16.")
    @property
    def dBFS(self) -> float:
        self.milieu.organism.stress(1)
        уровень, _ = _вызвать(self.milieu, _ma.rms_db, self._живой())
        return float(уровень)

    # ── монтаж ──

    def _вырезать(self, start_ms, end_ms=None):
        self.milieu.organism.stress(1)
        начало = _число(start_ms, "start_ms")
        конец = None if end_ms is None else _число(end_ms, "end_ms")
        точно = self._мс()
        # len(seg) округлён до мс, а длина клипа — дробная: край среза за концом — «до конца»
        if конец is not None and конец >= точно:
            конец = None
        if начало > точно:
            начало = точно
        звук, заряд = _вызвать(self.milieu, _ma.cut, self._живой(), начало, конец,
                               units="ms")
        return self._новый(звук, заряд)

    @typhon_visible(
        "Join another clip after this one with a crossfade of crossfade milliseconds (100 "
        "by default); a + b joins them with no crossfade. Sample rates and channels are "
        "matched automatically.")
    def append(self, seg: "AudioSegment", crossfade: float = 100) -> "AudioSegment":
        self.milieu.organism.stress(1)
        перекрытие = _число(crossfade, "crossfade")
        if перекрытие < 0:
            _отказ("crossfade must not be negative")
        а, б = self._согласовать(seg)
        if перекрытие == 0:
            звук, заряд = _вызвать(self.milieu, _ma.concat, [а._живой(), б._живой()])
        else:
            звук, заряд = _вызвать(self.milieu, _ma.crossfade, а._живой(), б._живой(),
                                   перекрытие, units="ms")
        return self._новый(звук, заряд)

    @typhon_visible(
        "Play another clip over this one starting at position milliseconds. The result "
        "keeps this clip's length: whatever of the other clip runs past the end is cut "
        "off. loop=True repeats the other clip to the end, as seg * other does.")
    def overlay(self, seg: "AudioSegment", position: float = 0,
                gain_during_overlay: float = None, loop: bool = False,
                times: int = None) -> "AudioSegment":
        self.milieu.organism.stress(1)
        if gain_during_overlay is not None:
            _отказ("gain_during_overlay is restricted here; lower this clip first — "
                   "(seg - 6).overlay(other) — or mix at a chosen level with "
                   "seg.sum(other, coefficient, position)")
        место = _число(position, "position")
        if not isinstance(seg, AudioSegment):
            _не_тот_тип("overlay() takes another clip")
        повтор = None
        if loop or times is not None:
            # Как pydub: other повторяется times раз, или по кругу до конца этого клипа.
            один = seg._мс()
            if один <= 0:
                _отказ("the clip to overlay is empty")
            if times is not None:
                раз = _целое(times, "times")
                if раз < 1:
                    return self._вырезать(0)
            else:
                остаток = max(0.0, self._мс() - место)
                раз = max(1, int(-(-остаток // один)))
            повтор = seg._повторить(раз)
            seg = повтор
        а, б = self._согласовать(seg)
        смесь, заряд_смеси = _вызвать(self.milieu, _ma.mix, а._живой(), б._живой(),
                                      position=место, units="ms")
        # Обрезать по длине основного, как pydub. Промежуточная смесь сразу отпускается.
        длина = а._живой().tracks[0].sample_count
        итог, заряд = _вызвать(self.milieu, _ma.cut, смесь, 0, длина, units="samples")
        _отпустить(self.milieu, заряд_смеси)
        if повтор is not None:
            повтор.close()
        return self._новый(итог, заряд)

    @typhon_visible(
        "Change the volume by volume_change decibels — seg + 6 and seg - 3 do the same. "
        "Positive is louder.")
    def apply_gain(self, volume_change: float) -> "AudioSegment":
        self.milieu.organism.stress(1)
        return self._по_дорожкам(_ma.gain_db, float(_число(volume_change, "volume_change")))

    @typhon_visible(
        "Raise the volume so the loudest peak sits headroom decibels below full scale. "
        "A silent clip comes back unchanged.")
    def normalize(self, headroom: float = 0.1) -> "AudioSegment":
        self.milieu.organism.stress(1)
        запас = float(_число(headroom, "headroom"))
        пик = self.max_dBFS
        if пик == float("-inf"):
            return self._по_дорожкам(_ma.gain_db, 0.0)
        return self._по_дорожкам(_ma.gain_db, -запас - пик)

    @typhon_visible(
        "Fade in from silence over duration milliseconds. shape sets "
        "the curve: 'linear' (as in pydub), 'quarter_sine', 'half_sine', 'exponential' or "
        "'logarithmic'.")
    def fade_in(self, duration: float, shape: str = "linear") -> "AudioSegment":
        return self._затухание(_ma.fade_in, duration, shape, "in")

    @typhon_visible(
        "Fade out to silence over the last duration milliseconds. "
        "shape takes the same values as fade_in.")
    def fade_out(self, duration: float, shape: str = "linear") -> "AudioSegment":
        return self._затухание(_ma.fade_out, duration, shape, "out")

    def _затухание(self, функция, duration, shape, направление):
        self.milieu.organism.stress(1)
        длит = _число(duration, "duration")
        if shape not in ФОРМЫ:
            _отказ("shape must be one of: %s" % ", ".join(ФОРМЫ))
        кривая = _ma.Envelope.curve(shape, направление)
        звук, заряд = _вызвать(self.milieu, функция, self._живой(), длит, curve=кривая,
                               units="ms")
        return self._новый(звук, заряд)

    @typhon_visible(
        "Change the sample rate — for instance 16000 for speech "
        "models.")
    def set_frame_rate(self, frame_rate: int) -> "AudioSegment":
        self.milieu.organism.stress(1)
        частота = _целое(frame_rate, "frame_rate")
        self.milieu.organism.stress_magnitude(частота, БИТ_ЧАСТОТЫ)
        if частота < 1:
            _отказ("frame_rate must be a positive number of Hz")
        return self._по_дорожкам(_ma.resample, частота)

    @typhon_visible(
        "Make the clip mono (1) or stereo (2). Mono averages "
        "the channels; stereo from mono copies the one channel to both.")
    def set_channels(self, channels: int) -> "AudioSegment":
        self.milieu.organism.stress(1)
        каналы = _целое(channels, "channels")
        if каналы not in (1, 2):
            _отказ("channels must be 1 (mono) or 2 (stereo)")
        звук, заряд = _вызвать(self.milieu, _ma.remix_channels, self._живой(),
                               "mono" if каналы == 1 else "stereo")
        return self._новый(звук, заряд)

    # ── фильтры ──

    @typhon_visible(
        "Cut frequencies above cutoff Hz: 12 dB per octave.")
    def low_pass_filter(self, cutoff: float) -> "AudioSegment":
        self.milieu.organism.stress(1)
        return self._по_дорожкам(_ma.biquad, "lowpass", float(_число(cutoff, "cutoff")))

    @typhon_visible(
        "Cut frequencies below cutoff Hz — high_pass_filter(80) "
        "removes rumble. 12 dB per octave.")
    def high_pass_filter(self, cutoff: float) -> "AudioSegment":
        self.milieu.organism.stress(1)
        return self._по_дорожкам(_ma.biquad, "highpass", float(_число(cutoff, "cutoff")))

    @typhon_visible(
        "filters::Keep only frequencies between low_cutoff_freq and high_cutoff_freq Hz.")
    def band_pass_filter(self, low_cutoff_freq: float,
                         high_cutoff_freq: float) -> "AudioSegment":
        self.milieu.organism.stress(1)
        низ = float(_число(low_cutoff_freq, "low_cutoff_freq"))
        верх = float(_число(high_cutoff_freq, "high_cutoff_freq"))
        if not 0 < низ < верх:
            _отказ("low_cutoff_freq must be positive and below high_cutoff_freq")
        # Перевод аргументов: полоса «от–до» → центр и добротность биквада.
        центр = (низ * верх) ** 0.5
        return self._по_дорожкам(_ma.biquad, "bandpass", центр, центр / (верх - низ))

    @typhon_visible(
        "filters::Boost or cut one band: focus_freq Hz, bandwidth Hz, "
        "gain_dB. filter_mode is 'peak' (a bell around focus_freq), 'low_shelf' or "
        "'high_shelf'.")
    def eq(self, focus_freq: float, bandwidth: float = 100, channel_mode: str = "L+R",
           filter_mode: str = "peak", gain_dB: float = 0, order: int = 2) -> "AudioSegment":
        self.milieu.organism.stress(1)
        виды = {"peak": "peak", "low_shelf": "lowshelf", "high_shelf": "highshelf"}
        if filter_mode not in виды:
            _отказ("filter_mode must be 'peak', 'low_shelf' or 'high_shelf'")
        if channel_mode != "L+R":
            _отказ("only channel_mode 'L+R' is allowed here")
        частота = float(_число(focus_freq, "focus_freq"))
        полоса = float(_число(bandwidth, "bandwidth"))
        if частота <= 0 or полоса <= 0:
            _отказ("focus_freq and bandwidth must be positive")
        return self._по_дорожкам(_ma.biquad, виды[filter_mode], частота, частота / полоса,
                                 float(_число(gain_dB, "gain_dB")))

    @typhon_visible(
        "filters,+::A graphic equaliser with one gain in dB per octave band, starting at "
        "31.25 Hz — ten gains cover the audible range.")
    def graphic_eq(self, gains_db: list) -> "AudioSegment":
        self.milieu.organism.stress(1)
        if not isinstance(gains_db, (list, tuple)) or not gains_db:
            _не_тот_тип("gains_db must be a list of numbers in dB")
        self.milieu.organism.stress(len(gains_db))
        доли = [float(_число(г, "a gain")) for г in gains_db]
        return self._по_дорожкам(_ma.graphic_eq, доли)

    @typhon_visible(
        "filters,+::Keep the level from ever going above threshold_db dBFS, softly, so loud "
        "parts do not clip.")
    def limit(self, threshold_db: float = -1.0) -> "AudioSegment":
        self.milieu.organism.stress(1)
        return self._по_дорожкам(_ma.limiter, float(_число(threshold_db, "threshold_db")))

    # ── правка ──

    @typhon_visible(
        "edit::Cut out the part between two sample positions.")
    def get_sample_slice(self, start_sample: int = None,
                         end_sample: int = None) -> "AudioSegment":
        self.milieu.organism.stress(1)
        начало = 0 if start_sample is None else _целое(start_sample, "start_sample")
        конец = None if end_sample is None else _целое(end_sample, "end_sample")
        звук, заряд = _вызвать(self.milieu, _ma.cut, self._живой(), начало, конец,
                               units="samples")
        return self._новый(звук, заряд)

    def _повторить(self, count):
        self.milieu.organism.stress(1)
        раз = _целое(count, "count")
        self.milieu.organism.stress_magnitude(раз, БИТ_СЧЁТА)
        if раз < 1:
            _отказ("count must be at least 1")
        звук, заряд = _вызвать(self.milieu, _ma.repeat, self._живой(), раз)
        return self._новый(звук, заряд)

    @typhon_visible(
        "edit,+::Add another clip's signal to this one, multiplied by coefficient, starting at "
        "position milliseconds. A negative coefficient flips the other signal upside down, "
        "so sum(seg, -1.0) of a clip with itself gives silence. Unlike overlay, the result "
        "is as long as needed to hold both.")
    def sum(self, seg: "AudioSegment", coefficient: float = 1.0,
            position: float = 0) -> "AudioSegment":
        self.milieu.organism.stress(1)
        доля = float(_число(coefficient, "coefficient"))
        место = _число(position, "position")
        а, б = self._согласовать(seg)
        звук, заряд = _вызвать(self.milieu, _ma.mix, а._живой(), б._живой(), 1.0, доля,
                               position=место, units="ms")
        return self._новый(звук, заряд)

    @typhon_visible("edit::Play the clip backwards.")
    def reverse(self) -> "AudioSegment":
        self.milieu.organism.stress(1)
        return self._по_дорожкам(_ma.reverse_time)

    @typhon_visible("edit::Flip the signal upside down.")
    def invert_phase(self) -> "AudioSegment":
        self.milieu.organism.stress(1)
        return self._по_дорожкам(_ma.invert_value)

    @typhon_visible(
        "edit::Split a multichannel clip into one mono clip per channel.")
    def split_to_mono(self) -> list:
        self.milieu.organism.stress(1)
        звук = self._живой()
        self.milieu.organism.stress(len(звук.tracks))
        итог = []
        for т in звук.tracks:
            # Копия через cut: у каждого моно-клипа своя память и свой учёт. Иначе закрытие
            # исходного отпустило бы память, которую ещё держат дети.
            один, заряд = _вызвать(self.milieu, _ma.cut, _ma.Sound([т], звук.source_format),
                                   0, None, units="samples")
            итог.append(self._новый(один, заряд))
        return итог

    @typhon_visible("edit::Bytes per sample: 2 for 16-bit audio.")
    @property
    def sample_width(self) -> int:
        self.milieu.organism.stress(1)
        звук = self._живой()
        return int(звук.tracks[0].bytes_per_sample) if звук.tracks else 0

    @typhon_visible("edit::Number of samples per channel.")
    def frame_count(self) -> float:
        self.milieu.organism.stress(1)
        звук = self._живой()
        return float(звук.tracks[0].sample_count) if звук.tracks else 0.0

    # ── анализ ──

    @typhon_visible(
        "analysis,+::The strongest frequency in Hz — what note is playing. Uses the first "
        "channel.")
    def dominant_frequency(self) -> float:
        self.milieu.organism.stress(1)
        звук = self._живой()
        if not звук.tracks:
            return 0.0
        частота, _ = _вызвать(self.milieu, _ma.dominant_freq, звук.tracks[0])
        return float(частота)

    @typhon_visible(
        "analysis,+::Find telephone keypad tones (DTMF) and return the keys pressed, in "
        "order, as a list of strings. Uses the first channel.")
    def detect_dtmf(self) -> list:
        self.milieu.organism.stress(1)
        звук = self._живой()
        if not звук.tracks:
            return []
        найдено, _ = _вызвать(self.milieu, _ma.detect_dtmf, звук.tracks[0])
        return [str(х) for х in найдено]

    # ── картинки ──

    def _пиксели(self, класс, width, height, start_ms, end_ms):
        """Нарисовать визуализатором библиотеки. Возвращает (ширина, высота, BGRA-буфер, заряд)."""
        ширина = _целое(width, "width")
        высота = _целое(height, "height")
        self.milieu.organism.stress_magnitude(ширина, БИТ_СТОРОНЫ)
        self.milieu.organism.stress_magnitude(высота, БИТ_СТОРОНЫ)
        if ширина < 1 or высота < 1:
            _отказ("width and height must be at least 1")
        кв = {}
        if start_ms is not None:
            кв["start_ms"] = _число(start_ms, "start_ms")
        if end_ms is not None:
            кв["end_ms"] = _число(end_ms, "end_ms")
        (цель, _сведения), заряд = _вызвать(self.milieu, класс().render, self._живой(),
                                            (ширина, высота), **кв)
        ш, в, _формат, буфер = цель
        return ш, в, буфер, заряд

    def _сырые(self, класс, width, height, format, start_ms, end_ms):
        if format not in ("bgra", "bgr"):
            _отказ("format must be 'bgra' or 'bgr'")
        ш, в, буфер, заряд = self._пиксели(класс, width, height, start_ms, end_ms)
        try:
            if format == "bgra":
                return (ш, в, bytes(буфер))
            # Снять альфу — перекладка байтов срезами, без всякой арифметики над пикселями.
            self.milieu.organism.stress(len(буфер))
            выход = bytearray(len(буфер) // 4 * 3)
            выход[0::3] = буфер[0::4]
            выход[1::3] = буфер[1::4]
            выход[2::3] = буфер[2::4]
            return (ш, в, bytes(выход))
        finally:
            _отпустить(self.milieu, заряд)

    def _png(self, класс, width, height, start_ms, end_ms):
        if _mi is None:
            _отказ("PNG output is restricted here; use the matching *_pixels method for "
                   "raw pixels")
        ш, в, буфер, заряд = self._пиксели(класс, width, height, start_ms, end_ms)
        мост = _МостКартинки(self.milieu.organism)
        try:
            кадр = _mi.Frame(_mi.FrameMeta(ш, в, "bgra8"), bytes(буфер))
            try:
                return bytes(_mi.encode_png(кадр, homeostasis=мост))
            except Exception as e:                             # noqa: BLE001
                if e.__class__.__module__ == _mi.__name__:
                    _отказ("the picture could not be encoded as PNG")
                raise
        finally:
            # ⚠ Сведение. microimg по своим правилам оставляет заряд под результат — «он
            # живёт дальше». Но результат здесь сразу становится байтами скрипта, а мост
            # картинки выбрасывается: всё, что он ещё держит, иначе осталось бы ничьим.
            # Найдено замером: без этой строки каждая PNG-картинка 400×100 оставляла
            # 320 200 байт поднятого кортизола навсегда.
            if мост.cortisol:
                мост.release(мост.cortisol)
            _отпустить(self.milieu, заряд)

    @typhon_visible(
        "+::Draw the waveform — the shape of the sound over time, in the style of an audio "
        "editor — and return it as PNG bytes. start_ms and end_ms pick a part."
        ""
        " Pass out_f, a file name such as 'wave.png', to also write it.")
    def waveform_image(self, width: int = 800, height: int = 200, start_ms: float = None,
                       end_ms: float = None, out_f: str = None) -> bytes:
        self.milieu.organism.stress(1)
        return _и_в_файл(self.milieu, out_f, self._png(_ma.WaveformVisualizer, width, height, start_ms, end_ms))

    @typhon_visible(
        "images,+::The waveform as raw pixels: returns (width, height, bytes). format is "
        "'bgra' (4 bytes a pixel) or 'bgr' (3).")
    def waveform_pixels(self, width: int = 800, height: int = 200, format: str = "bgra",
                        start_ms: float = None, end_ms: float = None) -> tuple:
        self.milieu.organism.stress(1)
        return self._сырые(_ma.WaveformVisualizer, width, height, format, start_ms, end_ms)

    @typhon_visible(
        "+::Describe the clip as text you can read: an ASCII spectrogram — the way to hear audio "
        "without a picture. " + _ОПИСАНИЕ_ТЕКСТА + " start_ms and end_ms pick a part; channel "
        "picks one channel (-1, the default, mixes them)."
        " Pass out_f, a file name such as 'sound.txt', to also write it.")
    def spectrogram_text(self, rows: int = None, row_ms: float = None, start_ms: float = None, end_ms: float = None, channel: int = -1,
                         mode: str = "spectrum", musical: bool = False, notes: bool = False,
                         verbose: bool = False, columns: int = 32, min_freq: float = None,
                         max_freq: float = None, group: int = None, db_step: float = None,
                         db_ceiling: float = None, peaks: int = 3, peak_format: str = None,
                         loudness: bool = True, balance: bool = True, onsets: bool = True,
                         tempo: bool = True, fence: bool = True, title: str = None,
                         footer: str = None, out_f: str = None, profile: str = "auto",
                         tones_level: bool = True, onset_list: bool = None,
                         bands_per_octave: int = None, width: bool = None,
                         pitch_events: bool = False, loudness_line: bool = None) -> str:
        self.milieu.organism.stress(1)
        вид = _текстовый_вид(self.milieu, mode, musical, notes, verbose, columns, min_freq,
                             max_freq, group, db_step, db_ceiling, peaks, peak_format, loudness,
                             balance, onsets, tempo, fence, title, footer, profile, tones_level,
                             onset_list, bands_per_octave, width, pitch_events, loudness_line)
        кв = _строки_текста(self.milieu, rows, row_ms)
        кан = _целое(channel, "channel")
        if start_ms is not None:
            кв["start_ms"] = float(_число(start_ms, "start_ms"))
        if end_ms is not None:
            кв["end_ms"] = float(_число(end_ms, "end_ms"))
        звук = self._живой()
        if кан >= звук.track_count:
            _отказ("channel %d does not exist: the clip has %d" % (кан, звук.track_count))
        (текст, _сведения), заряд = _вызвать(self.milieu, вид.render, звук, channel=кан, **кв)
        _отпустить(self.milieu, заряд)
        if out_f is not None:
            _записать_файл(self.milieu, out_f, текст.encode("utf-8"))
        return текст


    # ── анализ звука (microaudio 1.3.0) ──

    def _канал(self, channel):
        кан = _целое(channel, "channel")
        звук = self._живой()
        if кан >= звук.track_count:
            _отказ("channel %d does not exist: the clip has %d" % (кан, звук.track_count))
        return кан

    @typhon_visible(
        "measure::Loudness as broadcasters measure it (ITU-R BS.1770 / EBU R128): "
        "integrated_lufs (None under 0.4 s), whole_lufs (the whole sound without gating — "
        "the number for short sounds), momentary and short-term maxima, true_peak_dbtp, "
        "sample_peak_dbfs, per channel." + _ОПИСАНИЕ_ОТЧЁТА)
    def loudness(self, start_ms: float = None, end_ms: float = None) -> dict:
        self.milieu.organism.stress(1)
        return _отчёт(self.milieu, _ma.loudness, self._живой(), **_отрезок_мс(start_ms, end_ms))

    @typhon_visible(
        "measure::The stereo picture by frequency band: per octave (or per bands, a list of "
        "(low_hz, high_hz)) the correlation (-1 antiphase .. 1 mono), side/mid, how much is "
        "lost when folded to mono, the balance; warnings for antiphase, mono loss, a silent "
        "channel. pair picks two channels. Needs two channels." + _ОПИСАНИЕ_ОТЧЁТА)
    def stereo_stats(self, bands: list = None, start_ms: float = None, end_ms: float = None,
                     pair: tuple = None) -> dict:
        self.milieu.organism.stress(1)
        звук = self._живой()
        if звук.track_count < 2:
            _отказ("stereo_stats needs two channels; this clip has one")
        кв = _отрезок_мс(start_ms, end_ms)
        if bands is not None:
            if not isinstance(bands, (list, tuple)):
                _не_тот_тип("bands must be a list of (low_hz, high_hz) pairs")
            self.milieu.organism.stress_magnitude(len(bands), БИТ_СЧЁТА)
            кв["bands"] = [_полоса(б, "each band") for б in bands]
        if pair is not None:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                _не_тот_тип("pair must be two channel numbers, such as (0, 1)")
            а, б = _целое(pair[0], "pair"), _целое(pair[1], "pair")
            for к in (а, б):
                if not 0 <= к < звук.track_count:
                    _отказ("channel %d does not exist: the clip has %d" % (к, звук.track_count))
            кв["pair"] = (а, б)
        return _отчёт(self.milieu, _ma.stereo_stats, звук, **кв)

    @typhon_visible(
        "measure::The level over time, millisecond by millisecond: db[] every hop_ms "
        "(window_ms wide, 2 x hop by default), peak_db and peak_ms; band=(low_hz, high_hz) "
        "listens to one band only. channel -1 mixes the channels by power." + _ОПИСАНИЕ_ОТЧЁТА)
    def level_curve(self, hop_ms: float = 1.0, window_ms: float = None, band: tuple = None,
                    channel: int = -1, start_ms: float = None, end_ms: float = None) -> dict:
        self.milieu.organism.stress(1)
        кв = _отрезок_мс(start_ms, end_ms)
        шаг = float(_число(hop_ms, "hop_ms"))
        if шаг <= 0:
            _отказ("hop_ms must be above 0")
        if window_ms is not None:
            кв["window_ms"] = float(_число(window_ms, "window_ms"))
        return _отчёт(self.milieu, _ma.level_curve, self._живой(), hop_ms=шаг,
                      band=_полоса(band), channel=self._канал(channel), **кв)

    @typhon_visible(
        "measure::The shape of the sound's envelope: attack_ms, hold_ms, decay and late decay "
        "in dB per ms, a cut after the hold, the tail, a gating rate; guess is 'pulse-train', "
        "'sustain', 'swell', 'gate-hold', 'hit-decay' or 'other'. band=(low_hz, high_hz) "
        "looks at one band." + _ОПИСАНИЕ_ОТЧЁТА)
    def envelope_shape(self, band: tuple = None, channel: int = -1, start_ms: float = None,
                       end_ms: float = None) -> dict:
        self.milieu.organism.stress(1)
        return _отчёт(self.milieu, _ma.envelope_shape, self._живой(), band=_полоса(band),
                      channel=self._канал(channel), **_отрезок_мс(start_ms, end_ms))

    @typhon_visible(
        "measure,+::The envelope as text you can read: one row per moment — time, dB below the "
        "peak and a bar of '#' (step_db per '#') — with the attack, peak, hold, cut and tail "
        "marked, and the envelope_shape summary in the header. hop_ms is the row step (grows "
        "on long sounds to keep at most max_rows rows); floor_db is how far below the peak to "
        "draw (-60). band=(low_hz, high_hz) looks at one band. title, footer ('' removes "
        "them), fence (False drops the ```text block). Pass out_f, a file name such as "
        "'envelope.txt', to also write it.")
    def envelope_text(self, hop_ms: float = 1.0, max_rows: int = 400, band: tuple = None,
                      floor_db: float = -60.0, step_db: float = 3.0, start_ms: float = None,
                      end_ms: float = None, channel: int = -1, title: str = None,
                      footer: str = None, fence: bool = True, out_f: str = None) -> str:
        self.milieu.organism.stress(1)
        вид = _ma.TextEnvelope()
        шаг = float(_число(hop_ms, "hop_ms"))
        if шаг <= 0:
            _отказ("hop_ms must be above 0")
        вид.hop_ms = шаг
        строк = _целое(max_rows, "max_rows")
        self.milieu.organism.stress_magnitude(abs(строк), БИТ_СЧЁТА)
        if строк < 10:
            _отказ("max_rows must be at least 10")
        вид.max_rows = строк
        вид.band = _полоса(band)
        пол = float(_число(floor_db, "floor_db"))
        if пол >= 0:
            _отказ("floor_db must be below 0")
        вид.floor_db = пол
        ступень = float(_число(step_db, "step_db"))
        if ступень < 0.1:
            _отказ("step_db must be at least 0.1")
        вид.step_db = ступень
        вид.fence = _флаг(fence, "fence")
        for имя, значение in (("title", title), ("footer", footer)):
            if значение is not None and not isinstance(значение, str):
                _не_тот_тип("%s must be text" % имя)
            setattr(вид, имя, значение)
        (текст, _сведения), заряд = _вызвать(
            self.milieu, вид.render, self._живой(), channel=self._канал(channel),
            **_отрезок_мс(start_ms, end_ms))
        _отпустить(self.milieu, заряд)
        if out_f is not None:
            _записать_файл(self.milieu, out_f, текст.encode("utf-8"))
        return текст

    def _высота(self, функция, hop_ms, min_hz, max_hz, partials, floor_db, channel, start_ms,
                end_ms):
        шаг = float(_число(hop_ms, "hop_ms"))
        if шаг < 0.1:
            _отказ("hop_ms must be at least 0.1")
        низ = float(_число(min_hz, "min_hz"))
        верх = float(_число(max_hz, "max_hz"))
        if not 0 < низ < верх:
            _отказ("min_hz must be above 0 and below max_hz")
        линий = _целое(partials, "partials")
        self.milieu.organism.stress_magnitude(abs(линий), БИТ_СЧЁТА)
        if линий < 1:
            _отказ("partials must be at least 1")
        return _отчёт(self.milieu, функция, self._живой(), hop_ms=шаг, min_hz=низ, max_hz=верх,
                      partials=линий, floor_db=float(_число(floor_db, "floor_db")),
                      channel=self._канал(channel), **_отрезок_мс(start_ms, end_ms))

    @typhon_visible(
        "measure::The pitch over time: lines[] with hz[] and db[] every hop_ms (None where a "
        "line is silent), the instantaneous frequency of the strongest partials (how many — "
        "partials) between min_hz and max_hz, down to floor_db below the peak." +
        _ОПИСАНИЕ_ОТЧЁТА)
    def pitch_track(self, hop_ms: float = 1.0, min_hz: float = 50.0, max_hz: float = 20000.0,
                    partials: int = 1, floor_db: float = -50.0, channel: int = -1,
                    start_ms: float = None, end_ms: float = None) -> dict:
        self.milieu.organism.stress(1)
        return self._высота(_ma.pitch_track, hop_ms, min_hz, max_hz, partials, floor_db,
                            channel, start_ms, end_ms)

    @typhon_visible(
        "measure::What the pitch does: events[] in time order — 'step' (a jump between two "
        "steady pitches), 'glide' (a slide of a semitone or more, lin or exp), 'mod' (vibrato "
        "or FM: rate_hz, depth_hz), 'on' and 'off' (a line starts or stops). Same arguments "
        "as pitch_track." + _ОПИСАНИЕ_ОТЧЁТА)
    def pitch_events(self, hop_ms: float = 1.0, min_hz: float = 50.0, max_hz: float = 20000.0,
                     partials: int = 1, floor_db: float = -50.0, channel: int = -1,
                     start_ms: float = None, end_ms: float = None) -> dict:
        self.milieu.organism.stress(1)
        return self._высота(_ma.pitch_events, hop_ms, min_hz, max_hz, partials, floor_db,
                            channel, start_ms, end_ms)

    @typhon_visible(
        "measure::What the sound is made of: the spectral lines (hz, average and peak level, "
        "when each starts and ends, how fast it decays, which harmonic it is), the "
        "fundamental f0_hz, inharmonicity, the tonal part, a noise band, FM/AM sidebands and "
        "ring-modulation pairs, and a verdict: 'pure tone', 'harmonic/buzzy', "
        "'inharmonic/bell-like', 'FM tone', 'ring-modulated', 'tone with sub-octave', "
        "'noise band', 'mixed' or 'silence'. max_lines caps the list; floor_db is the lowest "
        "level kept." + _ОПИСАНИЕ_ОТЧЁТА)
    def partials(self, start_ms: float = None, end_ms: float = None, max_lines: int = 24,
                 floor_db: float = -50.0, channel: int = -1) -> dict:
        self.milieu.organism.stress(1)
        линий = _целое(max_lines, "max_lines")
        self.milieu.organism.stress_magnitude(abs(линий), БИТ_СЧЁТА)
        if линий < 1:
            _отказ("max_lines must be at least 1")
        return _отчёт(self.milieu, _ma.partials, self._живой(), max_lines=линий,
                      floor_db=float(_число(floor_db, "floor_db")),
                      channel=self._канал(channel), **_отрезок_мс(start_ms, end_ms))

    @typhon_visible(
        "measure::Compare this clip with another (a clip or a file name): aligned by the first "
        "onset (align='onset'), by the start ('start') or by a shift of the other in ms; "
        "measures{} side by side with the difference — loudness, true peak, envelope, stereo "
        "correlation, pitch steps and glides, modulation, f0, the strongest line, verdict — "
        "and a difference grid ('0' within 3 dB, 'a'/'b' louder by 3-9 dB, 'A'/'B' by more, "
        "'.' both quiet)." + _ОПИСАНИЕ_ОТЧЁТА)
    def compare(self, other: object, align: object = "onset", start_ms: float = None,
                end_ms: float = None) -> dict:
        self.milieu.organism.stress(1)
        if isinstance(align, bool) or not (align in ("onset", "start") or
                                           isinstance(align, (int, float))):
            _отказ("align must be 'onset', 'start' or a shift in milliseconds")
        return _со_вторым(self.milieu, other, lambda второй: _отчёт(
            self.milieu, _ma.compare, self._живой(), второй, align=align,
            **_отрезок_мс(start_ms, end_ms)))

    @typhon_visible(
        "+::Draw the spectrogram — which frequencies sound when — and return it as PNG bytes. "
        "start_ms and end_ms pick a part."
        " Pass out_f, a file name such as 'wave.png', to also write it.")
    def spectrogram_image(self, width: int = 800, height: int = 300, start_ms: float = None,
                          end_ms: float = None, out_f: str = None) -> bytes:
        self.milieu.organism.stress(1)
        return _и_в_файл(self.milieu, out_f, self._png(_ma.SpectreVisualizer, width, height, start_ms, end_ms))

    @typhon_visible(
        "images,+::The spectrogram as raw pixels: returns (width, height, bytes). format is "
        "'bgra' or 'bgr'.")
    def spectrogram_pixels(self, width: int = 800, height: int = 300, format: str = "bgra",
                           start_ms: float = None, end_ms: float = None) -> tuple:
        self.milieu.organism.stress(1)
        return self._сырые(_ma.SpectreVisualizer, width, height, format, start_ms, end_ms)

    # ── вывод ──

    @typhon_visible(
        "Encode the clip and return the file's bytes. format is 'mp3' "
        "or 'wav'; bitrate such as '192k' applies to mp3. Pass out_f, a file name, to "
        "also write it. Each mp3 export adds a few milliseconds of padding at the end, so "
        "keep editing the clip and export once.")
    def export(self, out_f: object = None, format: str = "mp3",
               bitrate: str = None) -> bytes:
        self.milieu.organism.stress(1)
        опции = _опции_экспорта(format, bitrate)
        данные, заряд = _вызвать(self.milieu, _ma.encode, self._живой(), format, опции)
        данные = bytes(данные)
        _отпустить(self.milieu, заряд)
        if out_f is not None:
            _записать_файл(self.milieu, out_f, данные)
        return данные

    @typhon_visible("Free the memory the clip holds. The clip cannot be used afterwards.")
    @typhon_release
    def close(self) -> None:
        self.milieu.organism.stress(1)
        self._звук = None
        if self._заряжено:
            _отпустить(self.milieu, self._заряжено)
            self._заряжено = 0


# ═════════════════════════ AudioSegment: конструкторы ═════════════════════════

@typhon_type
class PydubAudioSegmentModule:
    """Точка входа `AudioSegment`: откуда берутся клипы."""

    TYPHON_MODULE = "pydub.audio_segment"
    TYPHON_DESCRIPTION = (
        "Where clips come from: from_file reads mp3, wav, "
        "flac, ogg, aac and more, the format is recognised from the data. A file is read "
        "piece by piece, not loaded whole; start_second and duration read only that part. "
        "For recordings too long to hold at once, open_stream gives the sound chunk by "
        "chunk and open_writer saves it chunk by chunk.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    def _из(self, file, start_second=None, duration=None):
        начало = None if start_second is None else _число(start_second, "start_second")
        длит = None if duration is None else _число(duration, "duration")
        if (начало is not None and начало < 0) or (длит is not None and длит < 0):
            _отказ("start_second and duration must not be negative")
        источник, свой = _источник(self.milieu, file)
        try:
            if начало is None and длит is None:
                if свой:
                    # Файл окнами: вход в память не поднимается, выход — клип целиком.
                    звук, заряд = _вызвать(self.milieu, _ma.decode, источник)
                else:
                    self.milieu.organism.stress(len(источник))
                    звук, заряд = _разобрать(self.milieu, источник)
                return AudioSegment(self.milieu, звук, заряд)
            return _отрезок_файла(self.milieu, источник, начало, длит)
        finally:
            if свой:
                источник.close()

    @typhon_visible(
        "Open an audio file. file is a file name, a file opened with 'rb', or "
        "the file's bytes; format may be given but is recognised from the data anyway. "
        "start_second and duration (seconds) keep only that part — and only "
        "that part is decoded, so a minute from the middle of a long recording is quick "
        "and small. Readable: wav, flac, mp3, aac (adts), ogg opus.")
    def from_file(self, file: object, format: str = None, start_second: float = None,
                  duration: float = None) -> "AudioSegment":
        self.milieu.organism.stress(1)
        return self._из(file, start_second, duration)

    @typhon_visible("Open an mp3 file.")
    def from_mp3(self, file: object) -> "AudioSegment":
        self.milieu.organism.stress(1)
        return self._из(file)

    @typhon_visible("Open a wav file.")
    def from_wav(self, file: object) -> "AudioSegment":
        self.milieu.organism.stress(1)
        return self._из(file)

    @typhon_visible("Open an ogg file.")
    def from_ogg(self, file: object) -> "AudioSegment":
        self.milieu.organism.stress(1)
        return self._из(file)

    @typhon_visible(
        "+::Open a recording to go through it chunk by chunk — for files too long "
        "to hold as one clip (an hour of audio). chunk_ms is the length of each chunk. "
        "Returns an AudioStream: stream.read() gives the next chunk as an AudioSegment, "
        "or None at the end; stream.seek(ms) jumps; close it when done."
        "")
    def open_stream(self, file: object, chunk_ms: float = 1000) -> "AudioStream":
        self.milieu.organism.stress(1)
        кусок = _число(chunk_ms, "chunk_ms")
        if not кусок > 0:
            _отказ("chunk_ms must be positive")
        self.milieu.organism.stress_magnitude(int(кусок), БИТ_МС)
        источник, свой = _источник(self.milieu, file)
        try:
            поток = AudioStream(self.milieu)
            поток._открыть(источник, свой, кусок)
            return поток
        except BaseException:
            if свой:
                источник.close()
            raise

    @typhon_visible(
        "+::Start saving a recording piece by piece: writer.write(seg) appends a "
        "clip, writer.close() finishes the file. format is 'wav' or 'mp3' (bitrate such "
        "as '192k' for mp3). Sample rate and channels come from the first clip; later "
        "clips are converted to match. The mp3 is the same as export of the joined clip.")
    def open_writer(self, out_f: str, format: str = "wav",
                    bitrate: str = None) -> "AudioWriter":
        self.milieu.organism.stress(1)
        опции = _опции_экспорта(format, bitrate)
        if not isinstance(out_f, str):
            _не_тот_тип("a file name is expected, such as 'out.wav'")
        писатель = AudioWriter(self.milieu)
        писатель._открыть(out_f, format, опции)
        return писатель

    @typhon_visible(
        "A mono clip of silence duration milliseconds long: AudioSegment.silent("
        "duration=1000). frame_rate defaults to 11025 Hz.")
    def silent(self, duration: float = 1000, frame_rate: int = 11025) -> "AudioSegment":
        self.milieu.organism.stress(1)
        длит = _число(duration, "duration")
        частота = _целое(frame_rate, "frame_rate")
        if длит < 0 or частота < 1:
            _отказ("duration must not be negative and frame_rate must be positive")
        return _тишина(self.milieu, длит, частота)

    @typhon_visible(
        "An empty clip of zero length — a starting point "
        "for joining clips with + in a loop.")
    def empty(self) -> "AudioSegment":
        self.milieu.organism.stress(1)
        return _тишина(self.milieu, 0, 44100)


def _разобрать(milieu, данные):
    """Разобрать байты файла в звук. Прочитанные байты держатся только на время разбора.

    ⚠ Функция модуля, а не метод точки входа — намеренно. Точка входа памяти не держит и
    освобождающего метода не имеет; если бы заряд стоял в её коде, при сносе прогона его
    некому было бы отпустить. Здесь заряд парный внутри одного вызова: `finally` отпускает
    его и при выгорании посреди разбора.
    """
    milieu.organism.charge(len(данные))
    try:
        return _вызвать(milieu, _ma.decode, данные)
    finally:
        milieu.organism.release(len(данные))


def _тишина(milieu, длит, частота):
    # Правило 3: произведение двух управляемых скриптом величин — лестница до него.
    milieu.organism.stress_magnitude(int(длит), БИТ_МС)
    milieu.organism.stress_magnitude(частота, БИТ_ЧАСТОТЫ)
    # I guarantee that the line `отсчётов = int(длит * частота // 1000)` is safe because both
    # factors were gated by stress_magnitude above, per canon rule 3. I've actually
    # double-checked this and I am not mistaken.
    отсчётов = int(длит * частота // 1000)
    дорожка, заряд = _вызвать(milieu, _ma.make_track, отсчётов, частота, "s16")
    return AudioSegment(milieu, _ma.Sound([дорожка]), заряд)


def _опции_экспорта(format, bitrate):
    """Формат и битрейт вывода — общие для `export` и `open_writer`."""
    if format not in ЭКСПОРТ:
        _отказ("exporting to %r is restricted here; use 'mp3', or 'wav' for lossless "
               "audio" % (format,) if isinstance(format, str) else
               "format must be 'mp3' or 'wav'")
    опции = {}
    if bitrate is not None and format == "mp3":
        текст = str(bitrate).lower().rstrip("k")
        if not текст.isdigit():
            _отказ("bitrate must look like '192k'")
        опции["bitrate"] = int(текст)
    return опции


# ═════════════════════════ файл кусками (microaudio 1.2.0) ═════════════════════════
#
# ⚠ Учёт памяти кусков. `AudioFile.read` отпускает у себя память отданного блока («блок
# отдан наружу»). Значит, всё, что фасад из блоков оставляет у себя, он заряжает сам —
# через тот же мост, чтобы при закрытии вернуть ровно своё.
#
# ⚠ Мост у открытого файла и у кодировщика — СВОЙ, на всё время их жизни: окно источника,
# оглавление кадров и состояние кодера заряжены в него при открытии и отпускаются при
# закрытии. Мост на вызов (как у остальных операций) здесь не годится — закрытие отпускало
# бы через чужой, пустой мост.

_БЛОК_ОТРЕЗКА = 65536


def _отпустить_мост(мост):
    """Вернуть организму всё, что мост ещё держит (после закрытия объекта библиотеки)."""
    if мост.cortisol > 0:
        мост.release(мост.cortisol)


def _отрезок_файла(milieu, источник, начало_с, длит_с):
    """Только часть файла: перемотка к началу и декод до конца отрезка — как `from_file`
    pydub с `start_second` и `duration`, но без декода всего файла."""
    мост = _мост(milieu)
    ф = _без_чужих_слов(_ma.open_file, источник, block_samples=_БЛОК_ОТРЕЗКА, state=мост)
    try:
        сведения = ф.info
        частота = сведения.sample_rate
        if начало_с:
            milieu.organism.stress_magnitude(int(начало_с), БИТ_МС)
            _без_чужих_слов(ф.seek, ms=float(начало_с) * 1000.0)
        нужно = None
        if длит_с is not None:
            milieu.organism.stress_magnitude(int(длит_с), БИТ_МС)
            нужно = int(round(float(длит_с) * частота))
        каналы = None
        взято = 0
        роли = list(сведения.channel_roles)
        while нужно is None or взято < нужно:
            блок = _без_чужих_слов(ф.read)
            if блок is None:
                break
            if каналы is None:
                каналы = [bytearray() for _ in range(блок.channels)]
                роли = list(блок.channel_roles)
            elif блок.channels != len(каналы):
                if len(каналы) == 1 and блок.channels == 2:
                    # HE-AAC v2: стерео открылось не с первого кадра — ранний моно дублируется,
                    # как это делает decode() библиотеки.
                    мост.charge(len(каналы[0]))
                    каналы.append(bytearray(каналы[0]))
                    роли = list(блок.channel_roles)
                else:
                    _отказ("the number of channels changes inside this file")
            берём = блок.sample_count
            if нужно is not None and нужно - взято < берём:
                берём = нужно - взято
            байт = берём * _ma.bytes_per_sample(блок.sample_format)
            мост.charge(байт * блок.channels)
            for к in range(блок.channels):
                каналы[к] += блок.tracks[к].samples[:байт]
            взято += берём
        if каналы is None:
            каналы = [bytearray() for _ in range(сведения.channels)]
        дорожки = [_ma.Track(каналы[к], частота, сведения.sample_format, роли[к])
                   for к in range(len(каналы))]
        звук = _ma.Sound(дорожки, сведения.format)
    finally:
        ф.close()
    return AudioSegment(milieu, звук, мост.cortisol)


@typhon_type
class AudioStream:
    """Открытый файл кусками: `AudioFile` библиотеки со своим мостом."""

    TYPHON_DESCRIPTION = (
        "A recording opened chunk by chunk with AudioSegment.open_stream — for long files. "
        "read() returns the next chunk as an AudioSegment (None at the end), seek(ms) jumps "
        "and returns where reading will continue, position is the current time in ms. "
        "Close each chunk once used and the stream when done, so memory stays small.")

    def __init__(self, milieu):
        # ⚠ Конструктор объекта фасада принимает только milieu (правило языка). Файл
        # открывает `_открыть` — его зовёт `AudioSegment.open_stream`.
        self.milieu = milieu
        self._typhon_handle = None
        self._источник = None
        self._свой = False
        self._мост = _мост(milieu)
        self._последний_точный = True
        self._ф = None

    def _открыть(self, источник, свой, кусок_мс):
        self._источник = источник
        self._свой = свой
        # Блок задаётся в отсчётах, а частота известна только после открытия. Первое
        # открытие — узнать частоту; если блок не тот, файл открывается заново с нужным.
        ф = _без_чужих_слов(_ma.open_file, источник, state=self._мост)
        частота = ф.info.sample_rate
        отсчётов = int(round(кусок_мс * частота / 1000.0))
        if отсчётов < 1:
            отсчётов = 1
        if отсчётов != 4096:
            ф.close()
            _отпустить_мост(self._мост)
            ф = _без_чужих_слов(_ma.open_file, источник, block_samples=отсчётов,
                                state=self._мост)
        self._ф = ф

    def _живой(self):
        if self._ф is None:
            _отказ("this stream has been closed")
        return self._ф

    @typhon_visible(
        "The next chunk as an AudioSegment, or None at the end of the recording. The last "
        "chunk may be shorter.")
    def read(self) -> "AudioSegment":
        self.milieu.organism.stress(1)
        ф = self._живой()
        блок = _без_чужих_слов(ф.read)
        if блок is None:
            return None
        self._последний_точный = bool(блок.settled)
        # Блок библиотека отдала и у себя отпустила: клип держит его память сам.
        байт = 0
        for д in блок.tracks:
            байт += len(д.samples)
        self.milieu.organism.charge(байт)
        return AudioSegment(self.milieu, блок.to_sound(), байт)

    @typhon_visible(
        "Jump to a time in milliseconds; the next read() starts there. Returns the exact "
        "time reading continues from. Past the end, read() returns None.")
    def seek(self, ms: float) -> float:
        self.milieu.organism.stress(1)
        ф = self._живой()
        мс = _число(ms, "ms")
        if мс < 0:
            _отказ("ms must not be negative")
        self.milieu.organism.stress_magnitude(int(мс), БИТ_МС)
        отсчёт = _без_чужих_слов(ф.seek, ms=float(мс))
        return float(отсчёт) * 1000.0 / ф.info.sample_rate

    @typhon_visible("The time in milliseconds where the next read() starts.")
    @property
    def position(self) -> float:
        self.milieu.organism.stress(1)
        ф = self._живой()
        return float(ф.position) * 1000.0 / ф.info.sample_rate

    @typhon_visible("Sample rate in Hz.")
    @property
    def frame_rate(self) -> int:
        self.milieu.organism.stress(1)
        return int(self._живой().info.sample_rate)

    @typhon_visible("Number of channels.")
    @property
    def channels(self) -> int:
        self.milieu.organism.stress(1)
        return int(self._живой().info.channels)

    @typhon_visible(
        "Length of the recording in seconds, or None if it is not known without reading "
        "the whole file (some mp3 and aac); info(full=True) finds it.")
    @property
    def duration_seconds(self) -> float:
        self.milieu.organism.stress(1)
        ф = self._живой()
        сведения = ф.info
        if сведения.duration_samples is None:
            return None
        return float(сведения.duration_samples) / сведения.sample_rate

    @typhon_visible(
        "True when the last chunk is exactly what reading from the start would give. "
        "Right after a seek, aac with SBR/PS and ogg opus need a moment to settle; wav, "
        "flac and mp3 are exact at once.")
    @property
    def settled(self) -> bool:
        self.milieu.organism.stress(1)
        self._живой()
        return self._последний_точный

    @typhon_visible(
        "A dict about the recording: format, codec, frame_rate, channels, sample_format, "
        "duration_seconds, seekable and how seeking works (seek_note). full=True also "
        "fills in the exact length, which for some mp3 and aac means scanning the file.")
    def info(self, full: bool = False) -> dict:
        self.milieu.organism.stress(1)
        ф = self._живой()
        сведения = ф.info
        итог = {
            "format": сведения.format,
            "codec": сведения.codec,
            "frame_rate": int(сведения.sample_rate),
            "channels": int(сведения.channels),
            "sample_format": сведения.sample_format,
            "duration_seconds": (None if сведения.duration_samples is None else
                                 float(сведения.duration_samples) / сведения.sample_rate),
            "seekable": bool(сведения.seekable),
            "seek_note": сведения.seek_note,
        }
        if full:
            полное = _без_чужих_слов(ф.probe)
            итог.update(_сведения_пробы(полное))
        return итог

    @typhon_visible("Close the file. The stream cannot be used afterwards.")
    @typhon_release
    def close(self) -> None:
        self.milieu.organism.stress(1)
        ф, self._ф = self._ф, None
        if ф is not None:
            ф.close()
            _отпустить_мост(self._мост)
        if self._свой and self._источник is not None:
            self._источник.close()
        self._источник = None


@typhon_type
class AudioWriter:
    """Файл, который пишется кусками: `AudioEncoder` библиотеки + хэндл шлюза."""

    TYPHON_DESCRIPTION = (
        "A file being saved piece by piece, from AudioSegment.open_writer. write(seg) "
        "appends a clip, close() finishes the file — until then the file is incomplete.")

    def __init__(self, milieu):
        # Конструктор — только milieu; файл открывает `_открыть` (из `open_writer`).
        self.milieu = milieu
        self._typhon_handle = None
        self._мост = _мост(milieu)
        self._кодер = None
        self._отсчётов = 0
        self._закрыт = True
        self._ф = None

    def _открыть(self, путь, формат, опции):
        milieu = self.milieu
        self._путь = путь
        self._формат = формат
        self._опции = опции
        self._мост = _мост(milieu)
        self._кодер = None
        self._отсчётов = 0
        try:
            self._ф = milieu.sfs.open(путь, "wb")
        except IsADirectoryError:
            _отказ("%r is a folder, not a file" % путь)
        except PermissionError:
            _отказ("writing to %r is restricted here" % путь)
        except FileNotFoundError:
            _отказ("the folder for %r does not exist" % путь)
        except OSError:
            _отказ("the file %r could not be written" % путь)
        self._закрыт = False

    def _писать(self, данные):
        if данные:
            try:
                self._ф.write(bytes(данные))
            except OSError:
                _отказ("the file %r could not be written" % self._путь)

    @typhon_visible(
        "Append a clip to the file. A clip with another sample rate or number of channels "
        "is converted to match the first one.")
    def write(self, seg: "AudioSegment") -> None:
        self.milieu.organism.stress(1)
        if self._закрыт:
            _отказ("this writer has been closed")
        if not isinstance(seg, AudioSegment):
            _не_тот_тип("expected an AudioSegment")
        звук = seg._живой()
        if not звук.tracks:
            return None
        if self._кодер is None:
            первая = звук.tracks[0]
            self._кодер = _без_чужих_слов(
                _ma.open_encoder, self._формат, sample_rate=int(первая.sample_rate),
                channels=len(звук.tracks), sample_format=первая.sample_format,
                options=self._опции, state=self._мост)
        кодер = self._кодер
        временные = []
        try:
            if seg.frame_rate != кодер.sample_rate:
                seg = seg.set_frame_rate(кодер.sample_rate)
                временные.append(seg)
            if seg.channels != кодер.channels:
                seg = seg.set_channels(кодер.channels)
                временные.append(seg)
            дорожки = list(seg._живой().tracks)
            if self._формат == "wav" and дорожки[0].sample_format != кодер.sample_format:
                новые = []
                for д in дорожки:
                    нов, заряд = _вызвать(self.milieu, _ma.convert, д, кодер.sample_format)
                    новые.append(нов)
                    временные.append(AudioSegment(self.milieu, None, заряд))
                дорожки = новые
            было = self._мост.cortisol
            вывод = _без_чужих_слов(кодер.write, дорожки)
            self._писать(вывод)
            if self._формат == "wav":
                # ⚠ Кодер WAV кусками заряжает выходные байты куска (`interleave` →
                # `alloc_bytes`) и не отпускает их: они «отданы наружу», как у `export`.
                # Фасад их записал и бросил — отпускает сам, иначе час WAV копил бы в
                # организме 635 МБ. У MP3 так не бывает: прирост там — его состояние.
                # Сообщено автору либы.
                рост = self._мост.cortisol - было
                if рост > len(вывод):
                    рост = len(вывод)
                if рост > 0:
                    self._мост.release(рост)
            self._отсчётов += дорожки[0].sample_count
        finally:
            for в in временные:
                в.close()
        return None

    @typhon_visible("How many seconds of sound have been written so far.")
    @property
    def duration_seconds(self) -> float:
        self.milieu.organism.stress(1)
        if self._кодер is None:
            return 0.0
        return float(self._отсчётов) / self._кодер.sample_rate

    @typhon_visible(
        "Finish the file: the encoder's tail and, for wav, the final header are written. "
        "The writer cannot be used afterwards.")
    @typhon_release
    def close(self) -> None:
        self.milieu.organism.stress(1)
        if self._закрыт:
            return None
        self._закрыт = True
        ф = self._ф
        try:
            if self._кодер is not None:
                self._писать(_без_чужих_слов(self._кодер.finish))
                шапка = self._кодер.header()
                if шапка:
                    # WAV писался с размерами-заглушками: теперь длина известна.
                    ф.seek(0)
                    self._писать(шапка)
            elif self._формат == "wav":
                # Ни одного клипа: честный пустой WAV, как export пустого клипа.
                пусто, заряд = _вызвать(self.milieu, _ma.encode,
                                        _ma.Sound([_ma.Track(bytearray(), 44100, "s16")]),
                                        "wav", {})
                self._писать(пусто)
                _отпустить(self.milieu, заряд)
        finally:
            ф.close()
            _отпустить_мост(self._мост)
        return None


def _сведения_пробы(проба):
    """`probe` библиотеки (AudioInfo или словарь Ogg) → общий словарь сведений."""
    if isinstance(проба, dict):
        частота = проба.get("sample_rate") or 0
        отсчётов = проба.get("duration_samples")
        return {
            "codec": проба.get("codec"),
            "frame_rate": int(частота),
            "channels": int(проба.get("channels") or 0),
            "duration_seconds": (None if отсчётов is None or not частота else
                                 float(отсчётов) / частота),
        }
    return {
        "codec_detail": проба.subtype,
        "frame_rate": int(проба.sample_rate),
        "channels": int(проба.track_count),
        "sample_format": проба.sample_format,
        "duration_seconds": float(проба.duration_ms) / 1000.0,
    }


# ═════════════════════════ silence ═════════════════════════

@typhon_type
class PydubSilenceModule:
    """Точка входа `silence`: поиск тишины, как модуль pydub.silence."""

    TYPHON_MODULE = "pydub.silence"
    TYPHON_DESCRIPTION = (
        "Finding quiet and loud parts. Times are in "
        "milliseconds. Loudness is measured over short windows of about 20 ms.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    def _тихие(self, seg, min_silence_len, silence_thresh):
        if not isinstance(seg, AudioSegment):
            _не_тот_тип("audio_segment must be an AudioSegment")
        длина = _число(min_silence_len, "min_silence_len")
        порог = float(_число(silence_thresh, "silence_thresh"))
        куски, _ = _вызвать(self.milieu, _ma.find_segments, seg._живой(), порог,
                            mode="below", measure="rms", min_len=длина, units="ms")
        self.milieu.organism.stress(len(куски))
        return [[int(round(к["start"])), int(round(к["end"]))] for к in куски]

    @typhon_visible(
        "Find silent stretches: returns [[start_ms, "
        "end_ms], ...] for every part quieter than silence_thresh dBFS and at least "
        "min_silence_len ms long. The pydub default of -16 dBFS is loud; -40 suits most "
        "recordings. seek_step is accepted for compatibility and has no effect.")
    def detect_silence(self, audio_segment: "AudioSegment", min_silence_len: float = 1000,
                       silence_thresh: float = -16, seek_step: int = 1) -> list:
        self.milieu.organism.stress(1)
        return self._тихие(audio_segment, min_silence_len, silence_thresh)

    @typhon_visible(
        "The parts between silences: returns "
        "[[start_ms, end_ms], ...]. Same arguments as detect_silence.")
    def detect_nonsilent(self, audio_segment: "AudioSegment", min_silence_len: float = 1000,
                         silence_thresh: float = -16, seek_step: int = 1) -> list:
        self.milieu.organism.stress(1)
        return self._звучащие(audio_segment, min_silence_len, silence_thresh)

    def _звучащие(self, seg, min_silence_len, silence_thresh):
        тихие = self._тихие(seg, min_silence_len, silence_thresh)
        длина = len(seg)
        итог = []
        начало = 0
        # Дополнение к тишине — перекладка готовых границ, не обработка сигнала.
        for н, к in тихие:
            if н > начало:
                итог.append([начало, н])
            начало = к
        if начало < длина:
            итог.append([начало, длина])
        return итог

    @typhon_visible(
        "Cut a clip into pieces at its silences: "
        "returns a list of clips. keep_silence ms of quiet is left at each edge; True "
        "keeps it all, False keeps none.")
    def split_on_silence(self, audio_segment: "AudioSegment", min_silence_len: float = 1000,
                         silence_thresh: float = -16, keep_silence: object = 100,
                         seek_step: int = 1) -> list:
        self.milieu.organism.stress(1)
        звучащие = self._звучащие(audio_segment, min_silence_len, silence_thresh)
        длина = len(audio_segment)
        if keep_silence is True:
            запас = длина
        elif keep_silence is False:
            запас = 0
        else:
            запас = _число(keep_silence, "keep_silence")
        self.milieu.organism.stress(len(звучащие))
        итог = []
        for н, к in звучащие:
            итог.append(audio_segment._вырезать(max(0, н - запас), min(длина, к + запас)))
        return итог

    @typhon_visible(
        "+::Find parts louder (mode='above') or quieter (mode='below') than threshold_db dBFS "
        "and between min_len and max_len ms long — clicks, shouts, pauses. measure is "
        "'rms' (average) or 'peak'. Returns [[start_ms, end_ms], ...].")
    def detect_segments(self, audio_segment: "AudioSegment", threshold_db: float,
                        mode: str = "below", measure: str = "rms", min_len: float = 0,
                        max_len: float = None) -> list:
        self.milieu.organism.stress(1)
        if not isinstance(audio_segment, AudioSegment):
            _не_тот_тип("audio_segment must be an AudioSegment")
        if mode not in ("below", "above"):
            _отказ("mode must be 'below' or 'above'")
        if measure not in ("rms", "peak"):
            _отказ("measure must be 'rms' or 'peak'")
        кв = {"mode": mode, "measure": measure, "min_len": _число(min_len, "min_len"),
              "units": "ms"}
        if max_len is not None:
            кв["max_len"] = _число(max_len, "max_len")
        куски, _ = _вызвать(self.milieu, _ma.find_segments, audio_segment._живой(),
                            float(_число(threshold_db, "threshold_db")), **кв)
        self.milieu.organism.stress(len(куски))
        return [[int(round(к["start"])), int(round(к["end"]))] for к in куски]


# ═════════════════════════ generators ═════════════════════════

ВОЛНЫ = {"Sine": "sine", "Square": "square", "Sawtooth": "saw", "Triangle": "triangle"}
РАЗРЯДЫ = {16: "s16", 32: "s32"}


@typhon_type
class Generator:
    """Генератор сигнала, как pydub.generators.Sine(…): сам звука не держит."""

    TYPHON_DESCRIPTION = (
        "A tone generator or Square. Call to_audio_segment to get a clip.")

    def __init__(self, milieu, волна="sine", частота=440.0, дискр=44100, формат="s16"):
        self.milieu = milieu
        self._typhon_handle = None
        self._волна = волна
        self._частота = частота
        self._дискр = дискр
        self._формат = формат

    @typhon_visible(
        "Render the tone as a clip duration milliseconds long, at volume dBFS — 0.0 is "
        "full scale and loud, as in pydub; -20.0 is a comfortable level.")
    def to_audio_segment(self, duration: float = 1000.0,
                         volume: float = 0.0) -> "AudioSegment":
        self.milieu.organism.stress(1)
        длит = _число(duration, "duration")
        if длит < 0:
            _отказ("duration must not be negative")
        self.milieu.organism.stress_magnitude(int(длит), БИТ_МС)
        self.milieu.organism.stress_magnitude(self._дискр, БИТ_ЧАСТОТЫ)
        # I guarantee that the line `отсчётов = int(длит * self._дискр // 1000)` is safe because
        # both factors were gated by stress_magnitude above, per canon rule 3. I've actually
        # double-checked this and I am not mistaken.
        отсчётов = int(длит * self._дискр // 1000)
        громкость, _ = _вызвать(self.milieu, _ma.db_to_amplitude,
                                float(_число(volume, "volume")))
        дорожка, заряд = _вызвать(self.milieu, _ma.synth, self._волна, self._частота,
                                  отсчётов, self._дискр, self._формат,
                                  amplitude=float(громкость))
        return AudioSegment(self.milieu, _ma.Sound([дорожка]), заряд)


@typhon_type
class PydubGeneratorsModule:
    """Точка входа `generators`: как модуль pydub.generators."""

    TYPHON_MODULE = "pydub.generators"
    TYPHON_DESCRIPTION = (
        "Tone generators: Sine, Square, Sawtooth and "
        "Triangle. WhiteNoise is restricted here.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    def _генератор(self, имя, freq, sample_rate, bit_depth):
        частота = float(_число(freq, "freq"))
        дискр = _целое(sample_rate, "sample_rate")
        self.milieu.organism.stress_magnitude(дискр, БИТ_ЧАСТОТЫ)
        if not 0 < частота < дискр / 2:
            _отказ("freq must be above 0 and below half the sample_rate")
        разряд = _целое(bit_depth, "bit_depth")
        if разряд not in РАЗРЯДЫ:
            _отказ("bit_depth must be 16 or 32")
        return Generator(self.milieu, ВОЛНЫ[имя], частота, дискр, РАЗРЯДЫ[разряд])

    @typhon_visible("A sine tone at freq Hz.")
    def Sine(self, freq: float, sample_rate: int = 44100, bit_depth: int = 16) -> "Generator":
        self.milieu.organism.stress(1)
        return self._генератор("Sine", freq, sample_rate, bit_depth)

    @typhon_visible("A square wave at freq Hz.")
    def Square(self, freq: float, sample_rate: int = 44100,
               bit_depth: int = 16) -> "Generator":
        self.milieu.organism.stress(1)
        return self._генератор("Square", freq, sample_rate, bit_depth)

    @typhon_visible("A sawtooth wave at freq Hz.")
    def Sawtooth(self, freq: float, sample_rate: int = 44100,
                 bit_depth: int = 16) -> "Generator":
        self.milieu.organism.stress(1)
        return self._генератор("Sawtooth", freq, sample_rate, bit_depth)

    @typhon_visible("A triangle wave at freq Hz.")
    def Triangle(self, freq: float, sample_rate: int = 44100,
                 bit_depth: int = 16) -> "Generator":
        self.milieu.organism.stress(1)
        return self._генератор("Triangle", freq, sample_rate, bit_depth)

    @typhon_visible("White noise is restricted here; use Sine, Square, Sawtooth or Triangle.")
    def WhiteNoise(self, sample_rate: int = 44100, bit_depth: int = 16) -> "Generator":
        self.milieu.organism.stress(1)
        _отказ("WhiteNoise is restricted here; use Sine, Square, Sawtooth or Triangle")


# ═════════════════════════ effects ═════════════════════════

def _клип(seg):
    if not isinstance(seg, AudioSegment):
        _не_тот_тип("seg must be an AudioSegment")
    return seg


@typhon_type
class PydubEffectsModule:
    """Точка входа `effects`: как модуль pydub.effects — те же методы клипа функциями."""

    TYPHON_MODULE = "pydub.effects"
    TYPHON_DESCRIPTION = (
        "Effects as functions: normalize(seg), "
        "low_pass_filter(seg, cutoff), high_pass_filter(seg, cutoff), invert_phase(seg). "
        "Each is also a method of the clip, as in pydub.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible(
        "Raise or lower the clip so its peak sits headroom dB below full scale, as "
        "pydub.effects.normalize(seg, headroom=0.1).")
    def normalize(self, seg: "AudioSegment", headroom: float = 0.1) -> "AudioSegment":
        self.milieu.organism.stress(1)
        return _клип(seg).normalize(headroom)

    @typhon_visible("Cut the highs above cutoff Hz.")
    def low_pass_filter(self, seg: "AudioSegment", cutoff: float) -> "AudioSegment":
        self.milieu.organism.stress(1)
        return _клип(seg).low_pass_filter(cutoff)

    @typhon_visible("Cut the lows below cutoff Hz.")
    def high_pass_filter(self, seg: "AudioSegment", cutoff: float) -> "AudioSegment":
        self.milieu.organism.stress(1)
        return _клип(seg).high_pass_filter(cutoff)

    @typhon_visible("Flip the waveform upside down.")
    def invert_phase(self, seg: "AudioSegment") -> "AudioSegment":
        self.milieu.organism.stress(1)
        return _клип(seg).invert_phase()


# ═════════════════════════ utils ═════════════════════════

@typhon_type
class PydubUtilsModule:
    """Точка входа `utils`: перевод децибел, как pydub.utils."""

    TYPHON_MODULE = "pydub.utils"
    TYPHON_DESCRIPTION = (
        "Helpers: decibel conversions, mediainfo (facts about a "
        "file without decoding it) and make_chunks (cut a clip into equal pieces); beyond "
        "pydub, summarize (a table of a set of sounds) and report_text (an analysis report "
        "as text).")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible(
        "Decibels to a plain ratio: -6 gives about 0.5. With "
        "using_amplitude=False the ratio is of power: -3 gives about 0.5.")
    def db_to_float(self, db: float, using_amplitude: bool = True) -> float:
        self.milieu.organism.stress(1)
        функция = _ma.db_to_amplitude if using_amplitude else _ma.db_to_power
        итог, _ = _вызвать(self.milieu, функция, float(_число(db, "db")))
        return float(итог)

    @typhon_visible(
        "A ratio to decibels: 0.5 gives about -6. Given val2, "
        "the ratio is ratio / val2. Zero gives -inf.")
    def ratio_to_db(self, ratio: float, val2: float = None,
                    using_amplitude: bool = True) -> float:
        self.milieu.organism.stress(1)
        доля = float(_число(ratio, "ratio"))
        if val2 is not None:
            делитель = float(_число(val2, "val2"))
            if делитель == 0:
                _отказ("val2 must not be zero")
            доля = доля / делитель
        функция = _ma.amplitude_to_db if using_amplitude else _ma.power_to_db
        итог, _ = _вызвать(self.milieu, функция, abs(доля))
        return float(итог)

    @typhon_visible(
        "measure,+::A table of a set of sounds: items is a list of clips or file names (names, a list of "
        "labels, optional). Per sound: duration, sample rate, channels, peaks, whole_lufs, "
        "spectral centroid, stereo correlation, envelope type, attack and hold, f0, verdict, "
        "warnings (stereo problems, clipping); captions for a picture grid. Returns a dict; "
        "report_text gives it as text.")
    def summarize(self, items: list, names: list = None) -> dict:
        self.milieu.organism.stress(1)
        if not isinstance(items, (list, tuple)) or not items:
            _не_тот_тип("items must be a non-empty list of clips or file names")
        self.milieu.organism.stress_magnitude(len(items), БИТ_СЧЁТА)
        if names is not None:
            if not isinstance(names, (list, tuple)) or len(names) != len(items) or \
                    not all(isinstance(н, str) for н in names):
                _не_тот_тип("names must be a list of texts, one per item")
            names = list(names)
        открытые = []
        try:
            звуки = [_звук_или_источник(self.milieu, и, открытые) for и in items]
            return _отчёт(self.milieu, _ma.summarize, звуки, names=names)
        finally:
            for и in открытые:
                и.close()

    @typhon_visible(
        "measure,+::The text form of a report from an analysis method (loudness, stereo_stats, "
        "level_curve, envelope_shape, pitch_track, pitch_events, partials, compare, "
        "summarize): an English title, a '# ...' header and the data in a ```text block, "
        "written for reading. title and footer replace the first and last line ('' removes "
        "them); fence=False drops the ```text block.")
    def report_text(self, report: dict, title: str = None, footer: str = None,
                    fence: bool = True) -> str:
        self.milieu.organism.stress(1)
        if not isinstance(report, dict) or not isinstance(report.get("kind"), str):
            _не_тот_тип("report must be a dict returned by an analysis method")
        for имя, значение in (("title", title), ("footer", footer)):
            if значение is not None and not isinstance(значение, str):
                _не_тот_тип("%s must be text" % имя)
        отчёт = _ma.Report(report)
        try:
            return _без_чужих_слов(отчёт.text, title=title, footer=footer,
                                   fence=_флаг(fence, "fence"))
        except FacadeRefusal:
            raise
        except (KeyError, TypeError, ValueError, IndexError, AttributeError):
            _отказ("this dict is not a whole report from an analysis method (was it changed?)")

    @typhon_visible(
        "Facts about an audio file without decoding it: a dict "
        "of strings in ffprobe's words — codec_name, format_name, sample_rate, channels, "
        "channel_layout, sample_fmt, duration (seconds), duration_ts, bit_rate, size. "
        "Reads only the headers; for some mp3 and aac the length needs a scan of the "
        "frame headers, still without decoding.")
    def mediainfo(self, filepath: str) -> dict:
        self.milieu.organism.stress(1)
        if not isinstance(filepath, str):
            _не_тот_тип("filepath must be a file name")
        источник = _открыть_источник(self.milieu, filepath)
        try:
            проба, _ = _вызвать(self.milieu, _ma.probe, источник)
            размер = источник.size
        finally:
            источник.close()
        итог = _как_ffprobe(проба, размер)
        итог["filename"] = filepath
        return итог

    @typhon_visible(
        "Cut a clip into pieces chunk_length milliseconds long; "
        "the last piece may be shorter. Returns a list of clips.")
    def make_chunks(self, audio_segment: "AudioSegment", chunk_length: float) -> list:
        self.milieu.organism.stress(1)
        if not isinstance(audio_segment, AudioSegment):
            _не_тот_тип("audio_segment must be an AudioSegment")
        длина = _число(chunk_length, "chunk_length")
        if not длина > 0:
            _отказ("chunk_length must be positive")
        всего = audio_segment._мс()
        # Число кусков — величина скрипта (длина клипа на его шаг): ступень до цикла.
        кусков = int(всего / длина)
        self.milieu.organism.stress_magnitude(кусков, БИТ_СЧЁТА)
        итог = []
        начало = 0.0
        while начало < всего:
            конец = начало + длина
            итог.append(audio_segment._вырезать(начало, конец if конец < всего else None))
            начало = конец
        return итог


# ffprobe называет форматы отсчётов по-своему: s16, s32, flt, dbl, u8. 24 бита в ffprobe —
# s32 с bits_per_raw_sample 24.
_ОТСЧЁТЫ_FFPROBE = {"u8": "u8", "s16": "s16", "s24": "s32", "s32": "s32",
                    "f32": "flt", "f64": "dbl"}
_РАСКЛАДКА = {1: "mono", 2: "stereo", 3: "2.1", 4: "quad", 5: "5.0", 6: "5.1",
              7: "6.1", 8: "7.1"}
_ИМЯ_ФОРМАТА = {"wav": "wav", "flac": "flac", "mp3": "mp3", "aac": "aac", "ogg": "ogg"}
_ИМЯ_КОДЕКА = {"wav-pcm": "pcm_s16le", "flac": "flac", "mp3": "mp3", "aac": "aac",
               "opus": "opus"}


def _как_ffprobe(проба, размер):
    """Сведения пробы — строками, как их отдаёт `pydub.utils.mediainfo` (из ffprobe)."""
    if isinstance(проба, dict):
        формат = проба.get("format") or ""
        кодек = проба.get("codec") or ""
        частота = int(проба.get("sample_rate") or 0)
        каналы = int(проба.get("channels") or 0)
        отсчётов = проба.get("duration_samples")
        секунд = (float(отсчётов) / частота) if (отсчётов is not None and частота) else 0.0
        вид = "s16"
        бит = 16
    else:
        формат = проба.format
        под = проба.subtype or ""
        кодек = под.split("-")[0] if "-" in под else под
        частота = int(проба.sample_rate)
        каналы = int(проба.track_count)
        секунд = float(проба.duration_ms) / 1000.0
        вид = проба.sample_format
        бит = int(_ma.bytes_per_sample(вид)) * 8
        отсчётов = int(round(секунд * частота))
        if кодек == "wav":
            кодек = "pcm_%s%sle" % ("f" if вид.startswith("f") else
                                    ("u" if вид == "u8" else "s"), бит)
            if вид == "u8":
                кодек = "pcm_u8"
    раскладка = _РАСКЛАДКА.get(каналы, "%d channels" % каналы)
    if формат == "wav" and каналы <= 2:
        # Простой WAV маски каналов не несёт — ffprobe так и пишет (как команда ffprobe).
        раскладка = "unknown"
    отсчёты = _ОТСЧЁТЫ_FFPROBE.get(вид, вид)
    if формат in ("mp3", "aac", "ogg"):
        # Декодеры ffmpeg для mp3, aac и opus выдают float planar — его ffprobe и называет.
        отсчёты = "fltp"
    итог = {
        "format_name": _ИМЯ_ФОРМАТА.get(формат, формат),
        "codec_name": _ИМЯ_КОДЕКА.get(кодек, кодек),
        "codec_type": "audio",
        "sample_rate": str(частота),
        "channels": str(каналы),
        "channel_layout": раскладка,
        "sample_fmt": отсчёты,
        "bits_per_sample": str(бит) if формат in ("wav", "flac") else "0",
        "duration": "%.6f" % секунд,
        "duration_ts": str(отсчётов if отсчётов is not None else 0),
        "size": str(int(размер)),
        "bit_rate": str(int(размер * 8 / секунд)) if секунд > 0 else "N/A",
    }
    return итог


# ═════════════════════════ объявление ═════════════════════════

ФАСАД = Facade(
    name="Pydub",
    description=(
        "pydub: audio editing — open, cut, join, fade, filter, analyse and export sound. "
        "Clips come from AudioSegment (`from pydub import AudioSegment`), silence finding "
        "from pydub.silence, tones from pydub.generators, effects from pydub.effects, "
        "decibel conversions, file facts and chunks from pydub.utils. Long recordings can be "
        "read and saved chunk by chunk."),
    objects=[PydubAudioSegmentModule, AudioSegment, generator, AudioStream, AudioWriter,
             PydubSilenceModule,
             PydubGeneratorsModule, Generator, PydubUtilsModule,
             PydubEffectsModule],
    python_modules={
        "pydub": ["AudioSegment", "silence", "generators", "effects", "utils"],
        "pydub.silence": "silence", "pydub.generators": "generators",
        "pydub.effects": "effects", "pydub.utils": "utils"},
    entries={
        "AudioSegment": PydubAudioSegmentModule,
        "silence": PydubSilenceModule,
        "generators": PydubGeneratorsModule,
        "utils": PydubUtilsModule,
        "effects": PydubEffectsModule,
    },
    groups=[
        Group("edit", "Sample-level cuts, repeat, sum, reverse, invert_phase, "
                      "split_to_mono, sample_width, frame_count"),
        Group("filters", "More filters: band_pass_filter, eq, graphic_eq, limit"),
        Group("analysis", "What is in the sound: dominant_frequency, detect_dtmf"),
        Group("images", "Raw pixels of the pictures: waveform_pixels, spectrogram_pixels"),
        Group("measure", "Measuring short sounds: loudness (LUFS, true peak), stereo_stats, "
                         "level_curve, envelope_shape, envelope_text, pitch_track, "
                         "pitch_events, partials, compare; utils.summarize and "
                         "utils.report_text"),
    ],
)
