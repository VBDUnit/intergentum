# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Команды SafeShell модуля звука и видео: ffmpeg, ffprobe, sox, soxi — над microvideo 1.2.0
(чтение видео: MP4/MKV/TS, H.264, звук, субтитры), microaudio 1.2.0 (звук: WAV, MP3, FLAC,
AAC, Opus; кодирование WAV и MP3; обработка и рисование; файл окнами и кусками) и microimg 1.4.0
(кадры: PNG, JPEG, GIF).

**Звуковые файлы — окнами** (с microaudio 1.2.0): целиком они в рабочий процесс не попадают.
soxi и ffprobe читают только шапку и оглавление; `sox … trim` и `ffmpeg -ss/-t` декодируют только
отрезок; `sox in out` без эффектов идёт кусками. Хозяину для этого — методы `range` (кусок
файла) и `append` (дописать). Подробнее — раздел «звук окнами».

**Маска** — Debian 12: ffmpeg 5.1.6 (сборка без видеокодеров и мьюксеров видео — так она и
описывает себя в строке configuration), sox 14.4.2. Формы выбраны опросом моделей
(«сделай X в терминале»: ffmpeg 32 и 31 раз, sox 55, ffprobe и soxi — сведения), вывод и коды
сверены с настоящими утилитами.

**Что пишется.** Кадры — PNG, JPEG, GIF (в том числе анимация и палитра palettegen); звук —
WAV и MP3. Видео в контейнер (mp4, mkv, …) не пишется: кодеров видео и мьюксеров у либ нет, и
ffmpeg отвечает тем, чем ответила бы такая сборка, — «Unable to find a suitable output format».
Чего нет у sox (tempo, pitch, …) — sox этих эффектов не знает, и слово уходит в имена файлов,
как у настоящего sox с незнакомым эффектом.

**Кто что делает.**

    рабочий процесс   разбор видео и звука, фильтры, кодирование, весь вывод
    сторона хозяина   файлы и короткие сообщения о работе в ленту прогона

⚠ **Тяжёлые импорты — внутри главных методов**: файл грузят обе стороны.

⚠ **Время — внешний мир**, его даёт только хозяин, а методам @host двери с часами движок не
передаёт. Поэтому в строке прогресса ffmpeg скорость не мерится: `speed=N/A`, как у ffmpeg,
когда время неизвестно.
"""

from __future__ import annotations

import asyncio
import fnmatch
import math
import posixpath
import struct

from safeshell.declaration import Flag, command, host, main


# ═════════════════════════ паспорт машины ═════════════════════════
#
# ⚠ Одно место для всех строк версий: агент сверяет их между собой. Debian 12 — как у
# остальных команд (qrencode 4.1.1, 7-Zip 23.01, …).

ВЕРСИЯ_FFMPEG = "5.1.6-0+deb12u1"
LAVF = "Lavf59.27.100"
LAVC = "Lavc59.37.100"

# ⚠ Строка configuration — честная: что выключено, то и выключено. Агент, который её
# прочтёт, увидит, что видео сюда не кодируется, раньше, чем упрётся в отказ.
_НАСТРОЙКА_FFMPEG = (
    "--prefix=/usr --extra-version=0+deb12u1 --toolchain=hardened "
    "--libdir=/usr/lib/x86_64-linux-gnu --incdir=/usr/include/x86_64-linux-gnu --arch=amd64 "
    "--enable-gpl --disable-stripping --disable-encoders --enable-encoder=png,mjpeg,gif,"
    "pcm_s16le,pcm_s24le,pcm_s32le,pcm_f32le,pcm_u8,libmp3lame --disable-muxers "
    "--enable-muxer=image2,image2pipe,gif,wav,mp3,null --disable-decoders "
    "--enable-decoder=h264,aac,mp3,mp3float,flac,opus,pcm_s16le,pcm_s24le,pcm_s32le,pcm_f32le,"
    "pcm_u8,png,mjpeg,gif,bmp,subrip,ass,webvtt --enable-libmp3lame --disable-network "
    "--disable-doc --enable-shared")
_ВЕРСИИ_LIB = (
    ("libavutil", "57. 28.100"), ("libavcodec", "59. 37.100"), ("libavformat", "59. 27.100"),
    ("libavdevice", "59.  7.100"), ("libavfilter", " 8. 44.100"), ("libswscale", " 6.  7.100"),
    ("libswresample", " 4.  7.100"), ("libpostproc", "56.  6.100"))


def _шапка_ffmpeg(программа, отступ="  "):
    год = "2000" if программа == "ffmpeg" else "2007"
    строки = ["%s version %s Copyright (c) %s-2024 the FFmpeg developers" % (
        программа, ВЕРСИЯ_FFMPEG, год),
        отступ + "built with gcc 12 (Debian 12.2.0-14)",
        отступ + "configuration: " + _НАСТРОЙКА_FFMPEG]
    for имя, в in _ВЕРСИИ_LIB:
        строки.append("%s%-14s%s / %s" % (отступ, имя, в, в))
    return "\n".join(строки) + "\n"


ВЕРСИЯ_SOX = "sox:      SoX v14.4.2\n"


# ═════════════════════════ рабочий процесс: библиотеки ═════════════════════════

class _ДверьВидео:
    """Дверь microvideo в рабочем процессе. Файл либа открывает по пути хозяина
    (`_ПутьХозяина`) и читает окнами методом хозяина `range`; иных путей нет. Ядро Rust —
    через дверь самой либы; звук — microaudio; процессов нет: команда — один процесс."""

    def __init__(self):
        self._ядро = {}

    def file_open(self, path):
        if isinstance(path, _ПутьХозяина):
            return _ИсточникХозяина(path.вызов, path.путь, path.размер)
        raise OSError("file access is restricted here")

    def native_core(self, name, abi_version, functions):
        ключ = (name, abi_version)
        if ключ not in self._ядро:
            try:
                from microvideo.host_default import DefaultHost
                self._ядро[ключ] = DefaultHost(native=True, audio=False).native_core(
                    name, abi_version, functions)
            except Exception:                                  # noqa: BLE001
                self._ядро[ключ] = None
        return self._ядро[ключ]

    def audio_library(self):
        try:
            import microaudio
        except ImportError:
            return None
        return microaudio

    def cpu_count(self):
        return 1

    def __getattr__(self, имя):
        if имя.startswith("_"):
            raise AttributeError(имя)

        def нет(*а, **к):
            raise OSError("processes are not available here")
        return нет


_ДВЕРЬ = []


def _mv():
    import microvideo
    if not _ДВЕРЬ:
        дверь = _ДверьВидео()
        microvideo.set_host(дверь)
        _ДВЕРЬ.append(дверь)
    return microvideo


def _ma():
    import microaudio
    return microaudio


def _mi():
    import microimg
    return microimg


def _сессия(данные, *, видео=0, звук=None):
    """Сессия microvideo над байтами файла — последовательная (процессов нет), окно шага назад
    маленькое: команда идёт только вперёд. Матрица цвета без пометки в потоке — BT.601, как у
    ffmpeg (swscale). Декодируются только выбранные дорожки."""
    mv = _mv()
    опции = mv.Options(parallel="sequential", window=2, matrix="bt601")
    return mv.open(данные, video=видео, audio=звук, subtitles=None, options=опции)


# ═════════════════════════ сторона хозяина ═════════════════════════

class _Файлы:
    """Тонкая сторона хозяина. Доступ к файлам и прогресс текущего прогона."""

    @host("media_progress")
    async def прогресс(self, access, данные):
        if isinstance(данные, (tuple, list)) and len(данные) == 3:
            метод = getattr(access, "report_progress", None)
            if метод is not None:
                метод(self._команда, *данные)

    @host("read")
    async def читать(self, access, пути):
        итог = []
        for путь in пути:
            try:
                св = access.info(путь)
                if св is None:
                    итог.append({"error": "missing"})
                elif св.get("directory"):
                    итог.append({"error": "directory"})
                else:
                    итог.append({"bytes": access.read(путь)})
            except FileNotFoundError:
                итог.append({"error": "missing"})
            except PermissionError:
                итог.append({"error": "denied"})
            except IsADirectoryError:
                итог.append({"error": "directory"})
        return итог

    @host("info")
    async def сведения(self, access, пути):
        итог = []
        for путь in пути:
            try:
                итог.append(access.info(путь))
            except (FileNotFoundError, PermissionError):
                итог.append(None)
        return итог

    @host("range")
    async def кусок(self, access, задание):
        """Кусок файла: {path, offset, size} → {bytes} или {error}. Звук читается окнами."""
        try:
            return {"bytes": access.read(задание["path"], int(задание["offset"]),
                                         int(задание["size"]))}
        except FileNotFoundError:
            return {"error": "missing"}
        except PermissionError:
            return {"error": "denied"}
        except IsADirectoryError:
            return {"error": "directory"}
        except OSError:
            return {"error": "io"}

    @host("append")
    async def дописать(self, access, задания):
        """Дописать в конец файла — запись звука кусками."""
        итог = []
        for з in задания:
            try:
                access.write(з["path"], з["bytes"], append=True)
                итог.append(None)
            except PermissionError:
                итог.append("Permission denied")
            except FileNotFoundError:
                итог.append("No such file or directory")
            except IsADirectoryError:
                итог.append("Is a directory")
            except NotADirectoryError:
                итог.append("Not a directory")
        return итог

    @host("list")
    async def список(self, access, папка):
        try:
            return access.listing(папка)
        except (FileNotFoundError, PermissionError, NotADirectoryError):
            return None

    @host("write")
    async def записать(self, access, задания):
        итог = []
        for з in задания:
            try:
                access.write(з["path"], з["bytes"])
                итог.append(None)
            except PermissionError:
                итог.append("Permission denied")
            except FileNotFoundError:
                итог.append("No such file or directory")
            except IsADirectoryError:
                итог.append("Is a directory")
            except NotADirectoryError:
                итог.append("Not a directory")
        return итог


# ═════════════════════════ работа команды — в своём потоке ═════════════════════════
#
# ⚠ Либы синхронны: microvideo и microaudio зовут `read(offset, n)` источника изнутри
# разбора и декода. А окно файла — вызов канала, корутина цикла событий рабочего процесса.
# Поэтому тело каждой команды идёт в отдельном потоке со своим циклом (`_в_потоке`): там
# синхронный код спокойно ждёт окно, а цикл рабочего процесса свободен и отвечает на вызов.
# Вызовы канала из тела (запись, сведения) переправляются в цикл рабочего процесса.

class _КаналВПотоке:
    def __init__(self, канал, цикл):
        self._канал = канал
        self._цикл = цикл

    async def call(self, метод, данные=None):
        return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(
            self._канал.call(метод, данные), self._цикл))


class _КонтекстВПотоке:
    """Контекст звена для тела команды в потоке: всё как у ctx, канал — через цикл рабочего
    процесса, плюс `синхронно(метод, данные)` для источников окнами."""

    def __init__(self, ctx, цикл):
        self._ctx = ctx
        self._цикл = цикл
        self.channel = _КаналВПотоке(ctx.channel, цикл)
        self._прогресс = None

    def ход(self, этап, сделано=0, всего=None):
        # Через границу передаём изменения пакетами. Частоту сообщений ленты
        # ограничивает рабочий секундомер на системной стороне оболочки.
        if self._ctx.channel is None:
            return
        шаг = 32 if этап == "frames" else 1000
        раньше = self._прогресс
        if раньше is None or этап != раньше[0] or сделано < раньше[1] or сделано - раньше[1] >= шаг:
            self.синхронно("media_progress", (этап, сделано, всего))
            self._прогресс = этап, сделано

    def синхронно(self, метод, данные):
        return asyncio.run_coroutine_threadsafe(
            self._ctx.channel.call(метод, данные), self._цикл).result()

    def __getattr__(self, имя):
        return getattr(self._ctx, имя)


async def _в_потоке(ctx, работа, *арг):
    """Выполнить корутину тела команды в своём потоке (см. выше)."""
    прокси = _КонтекстВПотоке(ctx, asyncio.get_running_loop())
    return await asyncio.to_thread(asyncio.run, работа(прокси, *арг))


# ═════════════════════════ файл целиком — только до порога ═════════════════════════
#
# Правило оболочки (канон v26.156, safe_shell §0.3б): файл больше `whole_file_bytes`
# (умолчание 64 МиБ) рабочий процесс команды целиком не берёт — только окнами. Порог даёт
# сторона системы вместе с пределами оболочки (ctx.extra); нет его — умолчание.
#
# Окнами читаются: звук (wav, mp3, flac, aac, ogg) и видео (mp4, mov, mkv, webm, ts, сырой
# h264) — во всех четырёх командах. Целиком (до порога) — то, что окнами не читается:
# картинки на входе ffmpeg (png, jpg, gif, bmp, последовательности), список `-f concat`,
# текстовые файлы. Больше порога — отказ «File too large», без подъёма в память.

ПОРОГ_ЦЕЛИКОМ = 64 << 20


def _порог_целиком(ctx):
    """Порог `whole_file_bytes`: из пределов оболочки, какими их даёт сторона системы
    (`ctx.limits` или `ctx.extra` — словарь, в нём или в `limits`); иначе 64 МиБ."""
    пределы = getattr(ctx, "limits", None)
    if isinstance(getattr(пределы, "whole_file_bytes", None), int):
        return пределы.whole_file_bytes
    доп = getattr(ctx, "extra", None)
    for место in (доп, (доп or {}).get("limits") if isinstance(доп, dict) else None):
        if isinstance(место, dict) and isinstance(место.get("whole_file_bytes"), int):
            return место["whole_file_bytes"]
    return ПОРОГ_ЦЕЛИКОМ


def _слишком_большой(размер, порог):
    return "File too large to load whole (%d bytes; limit %d)" % (размер, порог)


async def _прочесть(ctx, путь):
    """Байты файла (не больше порога) или текст ошибки ОС ('No such file or directory' …)."""
    св = (await ctx.channel.call("info", [путь]))[0]
    if св and not св.get("directory") and св.get("size") is not None:
        порог = _порог_целиком(ctx)
        if int(св["size"]) > порог:
            return None, _слишком_большой(int(св["size"]), порог)
    ответ = (await ctx.channel.call("read", [путь]))[0]
    if "error" in ответ:
        return None, {"missing": "No such file or directory", "denied": "Permission denied",
                      "directory": "Is a directory"}[ответ["error"]]
    return bytes(ответ["bytes"]), None


async def _есть(ctx, путь):
    return (await ctx.channel.call("info", [путь]))[0] is not None


async def _записать(ctx, путь, данные):
    return (await ctx.channel.call("write", [{"path": путь, "bytes": bytes(данные)}]))[0]


async def _по_шаблону(ctx, шаблон):
    """Имена по шаблону оболочки (glob) — через список папки у хозяина. Отсортированы, как у
    glob(3)."""
    папка, имя = posixpath.split(шаблон)
    список = await ctx.channel.call("list", папка or ".")
    if not список:
        return []
    return [posixpath.join(папка, и) if папка else и
            for и in sorted(список) if fnmatch.fnmatchcase(и, имя)]


# ═════════════════════════ общее: время и числа ═════════════════════════

def _время_ffmpeg(текст):
    """Длительность ffmpeg: [-][HH:]MM:SS[.m...] или [-]S+[.m...][s|ms|us]. None — не разобрать."""
    т = текст.strip()
    знак = 1.0
    if т.startswith("-"):
        знак, т = -1.0, т[1:]
    множитель = 1.0
    for хвост, м in (("ms", 1e-3), ("us", 1e-6), ("s", 1.0)):
        if т.endswith(хвост) and ":" not in т:
            т, множитель = т[:-len(хвост)], м
            break
    try:
        if ":" in т:
            части = т.split(":")
            if len(части) > 3 or any(not ч for ч in части[:-1]):
                return None
            итог = 0.0
            for ч in части[:-1]:
                if not ч.isdigit():
                    return None
                итог = итог * 60 + int(ч)
            return знак * (итог * 60 + float(части[-1]))
        return знак * float(т) * множитель
    except ValueError:
        return None


def _чч_мм_сс(секунды, знаков=2):
    """00:00:04.00 — как в строках ffmpeg."""
    if секунды is None:
        return "N/A"
    сотые = int(round(секунды * 10 ** знаков))
    целые, доля = divmod(сотые, 10 ** знаков)
    ч, ост = divmod(целые, 3600)
    м, с = divmod(ост, 60)
    return "%02d:%02d:%02d.%0*d" % (ч, м, с, знаков, доля)


def _дробь(x):
    """Дробь в виде ffprobe: 25/1, 30000/1001."""
    from fractions import Fraction
    д = Fraction(x).limit_denominator(1001000)
    return "%d/%d" % (д.numerator, д.denominator)


def _раскладка(каналов):
    return {1: "mono", 2: "stereo"}.get(каналов, "%d channels" % каналов)


# ═════════════════════════ звук: обёртки над microaudio ═════════════════════════

class _БитыйВход(Exception):
    """Байты не разобрались как звук, видео или картинка."""


class _НетВозможности(Exception):
    """Либа такого не умеет (кодек, частота); текст — для вывода утилиты."""


def _звук_из_байт(данные):
    ma = _ma()
    try:
        return ma.decode(данные)
    except ma.AudioError as e:
        if isinstance(e, ma.UnsupportedError):
            raise _НетВозможности(str(e))
        raise _БитыйВход(str(e))


def _частота(звук):
    return звук.tracks[0].sample_rate if звук.tracks else 44100


def _отсчётов(звук):
    return звук.tracks[0].sample_count if звук.tracks else 0


def _длительность(звук):
    return _отсчётов(звук) / float(_частота(звук)) if звук.tracks else 0.0


def _новый_звук(дорожки):
    return _ma().Sound(list(дорожки))


def _тишина(секунд, частота, каналов, формат="s16"):
    ma = _ma()
    n = max(0, int(round(секунд * частота)))
    return _новый_звук(ma.make_track(n, частота, формат) for _ in range(каналов))


def _к_формату(звук, формат):
    ma = _ma()
    if all(д.sample_format == формат for д in звук.tracks):
        return звук
    return _новый_звук(ma.convert(д, формат) for д in звук.tracks)


def _к_частоте(звук, частота):
    ma = _ma()
    if not звук.tracks or _частота(звук) == частота:
        return звук
    return _новый_звук(ma.resample(д, int(частота)) for д in звук.tracks)


def _к_каналам(звук, каналов):
    ma = _ma()
    if not звук.tracks or звук.track_count == каналов:
        return звук
    if каналов == 1:
        return ma.remix_channels(звук, "mono")
    if каналов == 2 and звук.track_count == 1:
        return ma.remix_channels(звук, "stereo")
    if каналов == 2:
        return _новый_звук(звук.tracks[:2])
    # больше двух: первые как есть, недостающие — копией последнего
    дорожки = list(звук.tracks[:каналов])
    while len(дорожки) < каналов:
        дорожки.append(дорожки[-1])
    return _новый_звук(дорожки)


def _срез(звук, начало=None, конец=None):
    """Кусок [начало, конец) в секундах; за края — обрезается."""
    ma = _ma()
    if not звук.tracks:
        return звук
    n = _отсчётов(звук)
    a = 0 if начало is None else min(n, max(0, int(round(начало * _частота(звук)))))
    b = n if конец is None else min(n, max(a, int(round(конец * _частота(звук)))))
    if a == 0 and b == n:
        return звук
    return ma.cut(звук, a, b)


def _склеить(звуки):
    """Склейка подряд: частота, каналы и формат — по первому."""
    ma = _ma()
    звуки = [з for з in звуки if з.tracks]
    if not звуки:
        return _новый_звук([])
    первый = звуки[0]
    к, ч, ф = первый.track_count, _частота(первый), первый.tracks[0].sample_format
    приведённые = [_к_формату(_к_частоте(_к_каналам(з, к), ч), ф) for з in звуки]
    if len(приведённые) == 1:
        return приведённые[0]
    return ma.concat(приведённые)


def _смешать(звуки, нормировать=True):
    """Сложить звуки поверх друг друга (sox -m, amix): длина — по длинному; громкость каждого
    делится на их число, как у sox -m и amix."""
    ma = _ma()
    звуки = [з for з in звуки if з.tracks]
    первый = звуки[0]
    к, ч = первый.track_count, _частота(первый)
    приведённые = [_к_формату(_к_частоте(_к_каналам(з, к), ч), "f32") for з in звуки]
    доля = 1.0 / len(приведённые) if нормировать else 1.0
    итог = приведённые[0]
    for з in приведённые[1:]:
        if _отсчётов(з) > _отсчётов(итог):
            итог, з = з, итог
        итог = ma.mix(итог, з, gain_a=1.0, gain_b=1.0)
    if доля != 1.0:
        итог = _новый_звук(ma.gain(д, доля) for д in итог.tracks)
    return итог


def _громкость(звук, множитель):
    ma = _ma()
    return _новый_звук(ma.gain(д, множитель) for д in звук.tracks)


def _пик(звук):
    """Пиковый уровень, доля полной шкалы (0..1)."""
    ma = _ma()
    if not _отсчётов(звук):
        return 0.0
    дб = ma.peak_db(звук)
    return 0.0 if дб is None or дб == float("-inf") else 10 ** (дб / 20.0)


def _кодировать_wav(звук, формат="s16", с_тегом=False):
    """WAV через microaudio. `с_тегом` — блок LIST/INFO/ISFT, как пишет ffmpeg (Lavf)."""
    ma = _ma()
    данные = bytes(ma.encode(_к_формату(звук, формат), "wav"))
    if not с_тегом:
        return данные
    строка = LAVF.encode() + b"\0"
    if len(строка) & 1:
        строка += b"\0"
    info = b"INFO" + b"ISFT" + struct.pack("<I", len(LAVF) + 1) + строка
    список = b"LIST" + struct.pack("<I", len(info)) + info
    # блок LIST — сразу после fmt, как у ffmpeg; размер RIFF — заново
    i = данные.find(b"data", 12)
    if i < 0:
        return данные
    тело = данные[12:i] + список + данные[i:]
    return b"RIFF" + struct.pack("<I", 4 + len(тело)) + b"WAVE" + тело


MP3_ЧАСТОТЫ = (44100, 22050, 24000, 16000)


def _кодировать_mp3(звук, битрейт=None, vbr=None):
    """MP3 через microaudio. Частоты кодера — 44100 / 22050 / 24000 / 16000 Гц: прочие
    приводятся к ближайшей из них (48 кГц → 44,1 кГц). Каналов — не больше двух."""
    ma = _ma()
    if звук.track_count > 2:
        звук = _к_каналам(звук, 2)
    ч = _частота(звук)
    if ч not in MP3_ЧАСТОТЫ:
        звук = _к_частоте(звук, min(MP3_ЧАСТОТЫ, key=lambda x: (abs(x - ч), -x)))
    опции = {}
    if битрейт:
        опции["bitrate"] = int(битрейт)
    if vbr is not None and _частота(звук) == 44100:
        опции["vbr"] = int(vbr)
    try:
        return bytes(ma.encode(_к_формату(звук, "s16"), "mp3", опции))
    except ma.AudioError as e:
        raise _НетВозможности(str(e))


def _id3_lavf():
    """Тег ID3v2.4 с одним кадром TSSE — им ffmpeg (мьюксер mp3) начинает файл."""
    текст = b"\x03" + LAVF.encode() + b"\x00"
    кадр = b"TSSE" + bytes((0, 0, 0, len(текст))) + b"\x00\x00" + текст
    размер = len(кадр)
    return b"ID3\x04\x00\x00" + bytes((0, 0, размер >> 7 & 0x7f, размер & 0x7f)) + кадр


def _ближайший_битрейт(кбит, частота):
    таблица = (32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320) \
        if частота == 44100 else (8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)
    return min(таблица, key=lambda x: abs(x - кбит))


# ═════════════════════════ сведения о файлах ═════════════════════════

_ПРОФИЛИ_H264 = {66: "Baseline", 77: "Main", 88: "Extended", 100: "High", 110: "High 10",
                 122: "High 4:2:2", 244: "High 4:4:4 Predictive", 44: "CAVLC 4:4:4"}
_ПРОФИЛИ_AAC = {1: "Main", 2: "LC", 3: "SSR", 4: "LTP", 5: "HE-AAC", 29: "HE-AACv2"}
_ФОРМАТЫ_КОНТЕЙНЕРА = {
    "mp4": ("mov,mp4,m4a,3gp,3g2,mj2", "QuickTime / MOV"),
    "mov": ("mov,mp4,m4a,3gp,3g2,mj2", "QuickTime / MOV"),
    "mkv": ("matroska,webm", "Matroska / WebM"),
    "webm": ("matroska,webm", "Matroska / WebM"),
    "ts": ("mpegts", "MPEG-TS (MPEG-2 Transport Stream)"),
    "m2ts": ("mpegts", "MPEG-TS (MPEG-2 Transport Stream)"),
}
_ДЛИННЫЕ_КОДЕКИ = {
    "h264": "H.264 / AVC / MPEG-4 AVC / MPEG-4 part 10", "aac": "AAC (Advanced Audio Coding)",
    "mp3": "MP3 (MPEG audio layer 3)", "flac": "FLAC (Free Lossless Audio Codec)",
    "opus": "Opus (Opus Interactive Audio Codec)", "subrip": "SubRip subtitle",
    "ass": "ASS (Advanced SSA) subtitle", "webvtt": "WebVTT subtitle",
    "pcm_s16le": "PCM signed 16-bit little-endian", "pcm_s24le": "PCM signed 24-bit little-endian",
    "pcm_s32le": "PCM signed 32-bit little-endian", "pcm_f32le": "PCM 32-bit floating point little-endian",
    "pcm_u8": "PCM unsigned 8-bit", "png": "PNG (Portable Network Graphics) image",
    "mjpeg": "Motion JPEG", "gif": "GIF (Graphics Interchange Format)",
    "hevc": "H.265 / HEVC (High Efficiency Video Coding)", "vp9": "Google VP9", "av1": "Alliance for Open Media AV1",
}


def _fps_текст(x):
    if x is None:
        return None
    x = float(x)
    if abs(x - round(x)) < 1e-6:
        return "%d" % round(x)
    return ("%.2f" % x).rstrip("0").rstrip(".")


def _tb_текст(x):
    x = int(x)
    if x % 1000 == 0 and x >= 1000:
        return "%dk" % (x // 1000)
    return "%d" % x


def _сжатие_дробью(ш, в, sar):
    from fractions import Fraction
    sar = Fraction(sar or 1)
    dar = Fraction(ш, в) * sar if в else Fraction(1)
    return "%d:%d" % (sar.numerator, sar.denominator), "%d:%d" % (dar.numerator, dar.denominator)


class _Дорожка:
    """Сведения об одной дорожке — для строк ffmpeg и полей ffprobe."""

    def __init__(self, вид, кодек, **поля):
        self.вид = вид                   # video / audio / subtitle
        self.кодек = кодек               # имя кодека ffmpeg
        self.поля = поля

    def __getattr__(self, имя):
        if имя.startswith("_") or имя in ("вид", "кодек", "поля"):
            raise AttributeError(имя)
        return self.поля.get(имя)


class _Файл:
    """Разобранный вход: сведения (контейнер, дорожки, длительность) и доступ к звуку и кадрам.

    вид: 'видео' (контейнер microvideo), 'звук' (microaudio), 'картинка', 'картинки'
    (последовательность), 'синтез' (lavfi), 'склейка' (concat)."""

    def __init__(self, имя, вид):
        self.имя = имя
        self.вид = вид
        self.данные = b""
        self.контейнер = ""
        self.длинное = ""
        self.длительность = None
        self.начало = 0.0
        self.битрейт = None
        self.размер = 0
        self.дорожки = []
        self.метаданные = []
        self.части = []                  # для склейки и последовательности картинок
        self.звук_готовый = None         # для синтеза и звука из байт (разобран заранее)
        self.источник = None             # звуковой файл окнами: звук — по запросу отрезка
        self.отсчётов = 0
        self.частота_звука = 0
        self.каналов_звука = 0
        self.отрезки = {}                # (начало, конец) → Sound, подгружено окнами
        self.кадры_готовые = None        # для картинок: [(w, h, bgr)]
        self.частота_кадров = None

    def дорожки_вида(self, вид):
        return [д for д in self.дорожки if д.вид == вид]


_ВИДЫ_ПОТОКОВ = {"v": "video", "a": "audio"}


def _потоки_по_метке(метка, файлы, вид_по_умолчанию=None):
    """Поддерживаемые карты ffmpeg: вход, вход:индекс или вход:вид:номер."""
    необязательно = метка.endswith("?")
    части = метка.removesuffix("?").split(":")
    if not части[0].isascii() or not части[0].isdecimal():
        raise _Отказ("Unsupported stream selector '%s'\n" % метка)
    н = int(части[0])
    if н < len(файлы):
        ф = файлы[н]
        if len(части) == 1:
            виды = (вид_по_умолчанию,) if вид_по_умолчанию is not None else _ВИДЫ_ПОТОКОВ.values()
            найдено = {вид: (н, ф, 0) for вид in виды if ф.дорожки_вида(вид)}
            if найдено:
                return найдено
        elif len(части) == 2 and части[1].isascii() and части[1].isdecimal():
            индекс = int(части[1])
            if индекс < len(ф.дорожки):
                вид = ф.дорожки[индекс].вид
                if вид not in _ВИДЫ_ПОТОКОВ.values():
                    raise _Отказ("Unsupported stream type in selector '%s'\n" % метка)
                номер = sum(д.вид == вид for д in ф.дорожки[:индекс])
                return {вид: (н, ф, номер)}
        elif len(части) in (2, 3) and части[1] in _ВИДЫ_ПОТОКОВ:
            вид = _ВИДЫ_ПОТОКОВ[части[1]]
            if len(части) == 3 and (not части[2].isascii() or not части[2].isdecimal()):
                raise _Отказ("Unsupported stream selector '%s'\n" % метка)
            номер = int(части[2]) if len(части) == 3 else 0
            if номер < len(ф.дорожки_вида(вид)):
                return {вид: (н, ф, номер)}
        else:
            raise _Отказ("Unsupported stream selector '%s'\n" % метка)
    if необязательно:
        return {}
    raise _Отказ("Stream map '%s' matches no streams\n" % метка)


def _исходный_поток(откуда, вид):
    н, ф, номер = откуда
    индексы = [индекс for индекс, дорожка in enumerate(ф.дорожки) if дорожка.вид == вид]
    if номер >= len(индексы):
        return н, 0, "pcm_s16le" if вид == "audio" else "png"
    индекс = индексы[номер]
    return н, индекс, ф.дорожки[индекс].кодек


def _из_avcc(конфиг):
    """Профиль и уровень H.264 из avcC."""
    if len(конфиг) >= 4 and конфиг[0] == 1:
        профиль = _ПРОФИЛИ_H264.get(конфиг[1], "unknown")
        if конфиг[1] == 66 and конфиг[2] & 0x40:
            профиль = "Constrained Baseline"
        return профиль, конфиг[3]
    return "unknown", None


def _из_asc(конфиг):
    if конфиг:
        тип = конфиг[0] >> 3
        return _ПРОФИЛИ_AAC.get(тип, "unknown")
    return "LC"


def _разобрать_видео(имя, данные):
    """Контейнер microvideo: сведения о дорожках."""
    mv = _mv()
    try:
        с = _сессия(данные, видео=None)
    except mv.UnsupportedError:
        raise _БитыйВход("unsupported")
    except mv.DecodeError:
        raise _БитыйВход("damaged")
    try:
        св = с.info
        ф = _Файл(имя, "видео")
        ф.данные = данные
        ф.размер = len(данные)
        ф.контейнер, ф.длинное = _ФОРМАТЫ_КОНТЕЙНЕРА.get(св.container, (св.container, св.container))
        ф.длительность = float(св.duration) if св.duration is not None else None
        if ф.длительность:
            ф.битрейт = int(len(данные) * 8 / ф.длительность)
        доп = св.extra or {}
        if доп.get("brand"):
            ф.метаданные.append(("major_brand", доп["brand"]))
        if доп.get("minor_version") is not None:
            ф.метаданные.append(("minor_version", str(доп["minor_version"])))
        if доп.get("compatible_brands"):
            ф.метаданные.append(("compatible_brands", "".join(доп["compatible_brands"])))
        for д in св.video_tracks:
            формат = д.format
            профиль, уровень = _из_avcc(bytes(д.config or b"")) if д.codec == "h264" else ("unknown", None)
            ф.дорожки.append(_Дорожка(
                "video", д.codec, профиль=профиль, уровень=уровень, ширина=формат.width,
                высота=формат.height, fps=формат.fps, sar=формат.sar or 1,
                пиксели=формат.pixel_format or "yuv420p", язык=д.language,
                шкала=(д.extra or {}).get("timescale") or {"mkv": 1000, "ts": 90000}.get(св.container, 1000),
                fourcc=(д.extra or {}).get("fourcc"), id=(д.extra or {}).get("track_id"),
                кадров=int(св.frame_count) if св.frame_count else None,
                пакетов=(д.extra or {}).get("packets"), битрейт=(д.extra or {}).get("bit_rate"),
                обработчик=(д.extra or {}).get("handler_name"),
                по_умолчанию=bool(д.default), поддержано=д.supported,
                конфиг=len(д.config or b"")))
        for д in св.audio_tracks:
            формат = д.format
            ф.дорожки.append(_Дорожка(
                "audio", д.codec, профиль=_из_asc(bytes(д.config or b"")) if д.codec == "aac" else None,
                частота=формат.sample_rate, каналов=формат.channels, язык=д.language,
                fourcc=(д.extra or {}).get("fourcc"), id=(д.extra or {}).get("track_id"),
                шкала=(д.extra or {}).get("timescale") or формат.sample_rate,
                пакетов=(д.extra or {}).get("packets"), битрейт=(д.extra or {}).get("bit_rate"),
                обработчик=(д.extra or {}).get("handler_name"),
                по_умолчанию=bool(д.default), поддержано=д.supported,
                конфиг=len(д.config or b"")))
        for д in св.subtitle_tracks:
            кодек = {"srt": "subrip", "ass": "ass", "ssa": "ass", "webvtt": "webvtt"}.get(д.codec, д.codec)
            ф.дорожки.append(_Дорожка("subtitle", кодек, язык=д.language,
                                      по_умолчанию=bool(д.default), id=None))
        if not ф.дорожки:
            raise _БитыйВход("no streams")
        if ф.контейнер.startswith("mov"):
            # mov/mp4: «по умолчанию» у ffmpeg — первая дорожка каждого вида
            виды = set()
            for д in ф.дорожки:
                д.поля["по_умолчанию"] = д.вид not in виды
                виды.add(д.вид)
        return ф
    finally:
        с.close()


def _mp3_битрейт(данные):
    """Битрейт первого кадра MP3 (кбит/с) — для строки Stream; ID3 пропускается."""
    i = 0
    if данные[:3] == b"ID3" and len(данные) > 10:
        i = 10 + ((данные[6] & 0x7f) << 21 | (данные[7] & 0x7f) << 14 |
                  (данные[8] & 0x7f) << 7 | (данные[9] & 0x7f))
    while i + 4 <= len(данные) and i < 1 << 16:
        if данные[i] == 0xFF and данные[i + 1] & 0xE0 == 0xE0:
            версия = (данные[i + 1] >> 3) & 3
            индекс = данные[i + 2] >> 4
            if 0 < индекс < 15:
                if версия == 3:
                    return (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)[индекс]
                return (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)[индекс]
        i += 1
    return None


def _разобрать_звук(имя, данные):
    """Звуковой файл из байт: сведения и звук целиком (склейка concat — её части байтами)."""
    ma = _ma()
    try:
        св = ma.probe(данные)
    except ma.AudioError:
        raise _БитыйВход("damaged")
    звук = _звук_из_байт(данные)
    ф = _файл_звука(имя, данные, len(данные), св, _частота(звук), звук.track_count,
                    _отсчётов(звук))
    ф.данные = данные
    ф.звук_готовый = звук
    return ф


def _поля_пробы(св):
    """probe microaudio → (формат, sample_format, длительность в мс или None).

    ⚠ Для Ogg probe отдаёт словарь, а не AudioInfo (прежде здесь `св.format` падал на
    любом .ogg — найдено при переводе на окна)."""
    if isinstance(св, dict):
        return св.get("format") or "ogg", "s16", None
    return св.format, св.sample_format, св.duration_ms


def _файл_звука(имя, голова, размер, св, частота, каналов, отсчётов):
    """_Файл звука по сведениям. `голова` — начало файла (шапка WAV, первый кадр MP3)."""
    ф = _Файл(имя, "звук")
    ф.размер = размер
    ф.отсчётов = отсчётов
    ф.частота_звука = частота
    ф.каналов_звука = каналов
    формат, вид_отсчётов, мс = _поля_пробы(св)
    ф.контейнер, ф.длинное = {
        "wav": ("wav", "WAV / WAVE (Waveform Audio)"), "mp3": ("mp3", "MP2/3 (MPEG audio layer 2/3)"),
        "flac": ("flac", "raw FLAC"), "ogg": ("ogg", "Ogg"), "adts": ("aac", "raw ADTS AAC (Advanced Audio Coding)"),
        "aac": ("aac", "raw ADTS AAC (Advanced Audio Coding)")}.get(формат, (формат, формат))
    ф.длительность = (отсчётов / float(частота) if частота else 0.0) if мс is None else мс / 1000.0
    биты = {"s16": 16, "s24": 24, "s32": 32, "f32": 32, "u8": 8}.get(вид_отсчётов, 16)
    if формат == "wav":
        тег = struct.unpack("<H", голова[20:22])[0] if len(голова) >= 22 else 1
        кодек = ("pcm_f32le" if тег == 3 or вид_отсчётов == "f32" else
                 {8: "pcm_u8", 16: "pcm_s16le", 24: "pcm_s24le", 32: "pcm_s32le"}.get(биты, "pcm_s16le"))
        ф.битрейт = частота * каналов * биты
        дорожка = _Дорожка("audio", кодек, частота=частота, каналов=каналов, биты=биты,
                           битрейт=ф.битрейт, тег=тег)
    elif формат == "mp3":
        кбит = _mp3_битрейт(голова)
        ф.битрейт = int(размер * 8 / ф.длительность) if ф.длительность else None
        дорожка = _Дорожка("audio", "mp3", частота=частота, каналов=каналов,
                           битрейт=кбит * 1000 if кбит else None)
    elif формат == "flac":
        if ф.длительность:
            ф.битрейт = int(размер * 8 / ф.длительность)
        дорожка = _Дорожка("audio", "flac", частота=частота, каналов=каналов, биты=биты)
    else:
        кодек = "opus" if (формат == "ogg") else "aac"
        if ф.длительность:
            ф.битрейт = int(размер * 8 / ф.длительность)
        дорожка = _Дорожка("audio", кодек, частота=частота, каналов=каналов,
                           профиль="LC" if кодек == "aac" else None)
    ф.дорожки.append(дорожка)
    return ф


# ═════════════════════════ звук окнами (microaudio 1.2.0) ═════════════════════════
#
# Звуковой файл не читается целиком: microaudio берёт его окнами по 1 МиБ через объект
# источника (`size`, `read(offset, n)`). Байты у хозяина — источник ходит к нему методом
# `range` за каждым окном.
#
# ⚠ **Либа синхронна, канал — нет.** `read` источника зовётся изнутри декодера, а вызов
# канала — корутина цикла событий команды. Поэтому вся работа либы над источником идёт в
# рабочем потоке (`asyncio.to_thread`), а `read` отдаёт вызов канала обратно в цикл
# (`run_coroutine_threadsafe`) и ждёт ответа. Цикл в это время свободен: он ждёт поток.
#
# Что даёт:
#   soxi, ffprobe            только шапка и оглавление — без декода и без всего файла;
#   sox … trim, ffmpeg -ss/-t   декодируется только отрезок;
#   sox in out (без эффектов)   кусками: память — блок, а не файл.

_ГОЛОВА = 1 << 17          # начало файла: подпись, шапка WAV, первый кадр MP3 за тегом ID3
_БЛОК = 1 << 16            # отсчётов на канал в блоке чтения кусками


class _ИсточникХозяина:
    """Файл у хозяина как источник microaudio и microvideo: `size`, `read(offset, n)`,
    `close()`. Окна берутся методом хозяина `range`; прочитанное окно (не меньше 1 МиБ)
    держится, пока чтение в него попадает — microvideo читает отсчёты мелко, и без этого
    каждый отсчёт был бы отдельным обращением к хозяину.

    ⚠ Зовётся ТОЛЬКО из потока работы команды (`_в_потоке`): `вызов` ждёт ответа цикла
    событий команды и в самом цикле дал бы взаимную блокировку."""

    ОКНО = 1 << 20

    def __init__(self, вызов, путь, размер, голова=b""):
        self._вызов = вызов
        self._путь = путь
        self.size = размер
        self.голова = голова
        self._с = 0
        self._окно = b""

    def read(self, offset, n):
        if n <= 0 or offset >= self.size:
            return b""
        if offset + n <= len(self.голова):
            return self.голова[offset:offset + n]
        if self._с <= offset and offset + n <= self._с + len(self._окно):
            return self._окно[offset - self._с:offset - self._с + n]
        сколько = max(n, self.ОКНО)
        if offset + сколько > self.size:
            сколько = self.size - offset
        ответ = self._вызов("range", {"path": self._путь, "offset": offset, "size": сколько})
        if "error" in ответ:
            raise OSError(ответ["error"])
        данные = bytes(ответ["bytes"])
        self._с, self._окно = offset, данные
        return данные[:n]

    def close(self):
        self._окно = b""


class _ПутьХозяина:
    """Путь к файлу у хозяина — то, что команда отдаёт `microvideo.open` вместо байт. Дверь
    узнаёт его и открывает источник окнами."""

    def __init__(self, вызов, путь, размер):
        self.вызов = вызов
        self.путь = путь
        self.размер = размер

    def __fspath__(self):
        return self.путь

    def __len__(self):
        return self.размер


def _похоже_на_звук(данные):
    return (данные[:4] == b"RIFF" and данные[8:12] == b"WAVE" or данные[:3] == b"ID3" or
            данные[:4] in (b"fLaC", b"OggS") or (len(данные) > 1 and данные[0] == 0xFF and
                                                данные[1] & 0xE0 == 0xE0))


async def _голова_файла(ctx, имя):
    """(размер, первые байты) файла у хозяина; None — нет файла, папка, пустой, отказ: тогда
    вызывающий идёт прежним путём и получает прежние тексты ошибок."""
    св = (await ctx.channel.call("info", [имя]))[0]
    if not св or св.get("directory") or not св.get("size"):
        return None
    размер = int(св["size"])
    ответ = await ctx.channel.call("range", {"path": имя, "offset": 0,
                                             "size": min(размер, _ГОЛОВА)})
    if "error" in ответ:
        return None
    return размер, bytes(ответ["bytes"])


async def _источник_звука(ctx, имя, голова_файла=None):
    """Звуковой файл → источник окнами; что угодно другое → None."""
    г = голова_файла or await _голова_файла(ctx, имя)
    if г is None:
        return None
    размер, голова = г
    if not _похоже_на_звук(голова) or _вид_картинки(голова)[0] is not None:
        return None
    return _ИсточникХозяина(ctx.синхронно, имя, размер, голова)


def _сведения_окнами(имя, источник):
    """(в рабочем потоке) Сведения о звуке без декода: шапка, оглавление, длина."""
    ma = _ma()
    try:
        ф = ma.open_file(источник, block_samples=1024)
    except ma.UnsupportedError as e:
        raise _НетВозможности(str(e))
    except ma.AudioError:
        raise _БитыйВход("damaged")
    try:
        сведения = ф.info
        try:
            св = ф.probe()
        except ma.AudioError:
            raise _БитыйВход("damaged")
        отсчётов = сведения.duration_samples
        if отсчётов is None:
            отсчётов = св.get("duration_samples") if isinstance(св, dict) else св.declared_samples
        итог = _файл_звука(имя, источник.голова, источник.size, св, сведения.sample_rate,
                           сведения.channels, int(отсчётов or 0))
    finally:
        ф.close()
    итог.источник = источник
    return итог


async def _разобрать_вход(ctx, имя, *, сведения_gif=False):
    """Вход по имени → (_Файл, беда); беда — текст ошибки ОС.

    Звук и видео — окнами: в рабочий процесс файл целиком не попадает, какого бы размера ни
    был. Картинки и прочее — байтами, но только до порога `whole_file_bytes`."""
    г = await _голова_файла(ctx, имя)
    if г is not None:
        размер, голова = г
        источник = await _источник_звука(ctx, имя, г)
        if источник is not None:
            try:
                return await asyncio.to_thread(_сведения_окнами, имя, источник), None
            except _БитыйВход:
                pass                     # не звук — дальше видео
        if _вид_картинки(голова)[0] is None:
            try:
                return _разобрать_видео(имя, _ПутьХозяина(ctx.синхронно, имя, размер)), None
            except _БитыйВход:
                pass                     # не видео — байтами (до порога)
    данные, беда = await _прочесть(ctx, имя)
    if беда:
        return None, беда
    if сведения_gif and _вид_картинки(данные)[0] == "gif":
        return _разобрать_gif(имя, данные), None
    return _разобрать(имя, данные), None


def _отрезок_окнами(ф, начало=None, конец=None, ход=None):
    """Sound на точном интервале. Предысторию декодера выбирает библиотека."""
    with _ma().open_file(ф.источник, block_samples=_БЛОК) as файл:
        частота = файл.info.sample_rate
        a = 0 if начало is None else max(0, round(начало * частота))
        b = None if конец is None else max(a, round(конец * частота))
        полная = файл.info.duration_samples
        граница = полная if b is None else b if полная is None else min(b, полная)
        всего = None if граница is None else round(max(0, граница - a) * 1000 / частота)
        if ход is not None:
            ход("decode_audio", 0, всего)

        def блок(позиция):
            сделано = round((позиция - a) * 1000 / частота)
            итог = всего if всего is None or сделано <= всего else None
            ход("decode_audio", сделано, итог)

        return файл.read_window(a, b, on_block=блок if ход is not None else None)


async def _звук_файла(ф, начало=None, конец=None, ход=None):
    """Sound звукового входа на отрезке: из готового (байты) или окнами."""
    if ф.звук_готовый is not None:
        return _срез(ф.звук_готовый, начало, конец)
    try:
        return await asyncio.to_thread(_отрезок_окнами, ф, начало, конец, ход)
    except _ma().UnsupportedError as e:
        raise _НетВозможности(str(e))
    except _ma().AudioError:
        raise _БитыйВход("damaged")


def _картинку_в_bgr(данные):
    """Байты картинки → (ширина, высота, BGR); первый кадр анимации."""
    mi = _mi()
    try:
        анимация = mi.decode(данные)
    except Exception:                                          # noqa: BLE001
        raise _БитыйВход("image")
    кадр = анимация.frames[0]
    if hasattr(кадр, "image"):
        кадр = кадр.image
    кадр = mi.convert(кадр, "bgr8")
    return кадр.meta.width, кадр.meta.height, bytes(кадр.data)


def _вид_картинки(данные):
    if данные[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", "png_pipe"
    if данные[:3] == b"\xff\xd8\xff":
        return "mjpeg", "jpeg_pipe"
    if данные[:4] in (b"GIF8",):
        return "gif", "gif"
    if данные[:2] == b"BM":
        return "bmp", "bmp_pipe"
    if данные[:4] == b"RIFF" and данные[8:12] == b"WEBP":
        return "webp", "webp_pipe"
    return None, None


def _разобрать_gif(имя, данные):
    """Сведения GIF по структуре контейнера. Пиксели и LZW не декодируются."""
    from fractions import Fraction

    mi = _mi()
    try:
        сведения = mi.probe(данные)
    except mi.ImageError as ошибка:
        raise _БитыйВход("gif") from ошибка
    файл = _Файл(имя, "картинка")
    файл.контейнер = "gif"
    файл.длинное = _ДЛИННЫЕ_КОДЕКИ["gif"]
    файл.размер = len(данные)
    задержки = {кадр.duration_ms for кадр in сведения.frame_metas}
    длительность = сведения.total_duration_ms
    fps = None
    if длительность > 0:
        файл.длительность = длительность / 1000
        fps = Fraction(сведения.frame_count * 1000, длительность)
    файл.дорожки.append(_Дорожка("video", "gif", ширина=сведения.width, высота=сведения.height, sar=1,
                                  кадров=сведения.frame_count, пиксели="bgra", шкала=100,
                                  fps=fps, частота_кадров=fps if len(задержки) == 1 else None))
    return файл


def _разобрать(имя, данные):
    """Вход любого вида по сигнатуре."""
    кодек, демукс = _вид_картинки(данные)
    if кодек is not None and кодек != "gif":
        ш, в, bgr = _картинку_в_bgr(данные)
        ф = _Файл(имя, "картинка")
        ф.данные = данные
        ф.размер = len(данные)
        ф.контейнер = демукс
        ф.кадры_готовые = [(ш, в, bgr)]
        ф.дорожки.append(_Дорожка("video", кодек, ширина=ш, высота=в, fps=None, sar=1,
                                  пиксели="rgb24" if кодек == "png" else "yuvj420p"))
        return ф
    if данные[:4] == b"RIFF" and данные[8:12] == b"WAVE" or данные[:3] == b"ID3" or \
            данные[:4] in (b"fLaC", b"OggS") or (len(данные) > 1 and данные[0] == 0xFF and
                                                   данные[1] & 0xE0 == 0xE0):
        try:
            return _разобрать_звук(имя, данные)
        except _БитыйВход:
            pass
    try:
        return _разобрать_видео(имя, данные)
    except _БитыйВход:
        pass
    return _разобрать_звук(имя, данные)


# ═════════════════════════ кадры ═════════════════════════

class _Кадр:
    """Кадр: время, ширина, высота, BGR."""

    __slots__ = ("t", "w", "h", "bgr")

    def __init__(self, t, w, h, bgr):
        self.t, self.w, self.h, self.bgr = t, w, h, bgr


def _кадры_видео(данные, начало=0.0, конец=None, дорожка=0):
    """Кадры контейнера по порядку показа от `начало` (точно) до `конец` (не включая)."""
    mv = _mv()
    с = _сессия(данные, видео=дорожка)
    try:
        if начало:
            с.seek(float(начало), exact=True)
        while True:
            кадр = с.read()
            if кадр is None:
                return
            if кадр.video is None:
                continue
            t = float(кадр.pts)
            if конец is not None and t >= конец - 1e-9:
                return
            в = кадр.video
            yield _Кадр(t, в.width, в.height, bytes(в.to_bgr()))
    except mv.DecodeError:
        raise _БитыйВход("damaged")
    finally:
        с.close()


def _звук_видео(данные, начало=None, конец=None, дорожка=0):
    """Звук выбранной дорожки контейнера на его шкале; None — дорожка не читается."""
    mv = _mv()
    ma = _ma()
    с = _сессия(данные, видео=None, звук=дорожка)
    try:
        if с.audio_status is not None:
            return None
        вид = с.audio
        частота = вид.sample_rate
        формат = вид.sample_format
        длит = float(с.info.duration) if с.info.duration else None
        if длит is not None and конец is not None:
            конец = min(конец, длит)
        кусок = вид.read(начало, конец)
        дорожки = []
        for канал in кусок.samples:
            д = ma.make_track(кусок.sample_count, частота, формат)
            д.samples[:] = канал
            дорожки.append(д)
        момент = round(кусок.pts * частота) * 1000 / частота
        return ma.Sound(дорожки, extra={"time_origin_ms": момент, "time_basis": "video",
                                       "source_duration_ms": None if длит is None else длит * 1000})
    except mv.DecodeError:
        raise _БитыйВход("damaged")
    finally:
        с.close()


def _кадр_microimg(к):
    mi = _mi()
    return mi.Frame(mi.FrameMeta(к.w, к.h, "bgr8"), к.bgr)


def _из_microimg(t, картинка):
    mi = _mi()
    кадр = картинка if hasattr(картинка, "meta") else картинка.to_frame()
    if кадр.meta.pixel_format != "bgr8":
        кадр = mi.convert(кадр, "bgr8")
    return _Кадр(t, кадр.meta.width, кадр.meta.height, bytes(кадр.data))


def _png(к):
    return bytes(_mi().encode_png(_кадр_microimg(к)))


def _jpeg(к, качество=None):
    mi = _mi()
    return bytes(mi.encode_jpeg(_кадр_microimg(к), quality=качество or 85))


def _gif(кадры, задержка_мс):
    """Анимированный GIF (или одиночный кадр) — общая палитра медианным сечением microimg."""
    mi = _mi()
    if len(кадры) == 1:
        return bytes(mi.encode_gif(_кадр_microimg(кадры[0])))
    рамки = []
    for к in кадры:
        рамки.append(mi.Frame(mi.FrameMeta(к.w, к.h, "bgr8", duration_ms=int(задержка_мс)), к.bgr))
    return bytes(mi.encode_gif(mi.build_animation(рамки, loop_count=0)))


def _палитра_gif(данные):
    """Глобальная палитра GIF → список (r, g, b)."""
    if данные[:3] != b"GIF" or not данные[10] & 0x80:
        return []
    n = 2 << (данные[10] & 7)
    return [tuple(данные[13 + 3 * i:16 + 3 * i]) for i in range(n)]


# ═════════════════════════ выражения ffmpeg (av_expr) ═════════════════════════

class _ОшибкаВыражения(Exception):
    pass


_ФУНКЦИИ = {
    "eq": lambda a, b: 1.0 if a == b else 0.0, "gt": lambda a, b: 1.0 if a > b else 0.0,
    "gte": lambda a, b: 1.0 if a >= b else 0.0, "lt": lambda a, b: 1.0 if a < b else 0.0,
    "lte": lambda a, b: 1.0 if a <= b else 0.0, "not": lambda a: 1.0 if a == 0 else 0.0,
    "mod": lambda a, b: math.fmod(a, b) if b else float("nan"),
    "between": lambda x, a, b: 1.0 if a <= x <= b else 0.0,
    "trunc": lambda a: float(math.trunc(a)), "floor": lambda a: float(math.floor(a)),
    "ceil": lambda a: float(math.ceil(a)), "round": lambda a: float(math.floor(a + 0.5)),
    "min": min, "max": max, "abs": abs, "sqrt": lambda a: math.sqrt(a) if a >= 0 else float("nan"),
    "if": lambda c, a, b=0.0: a if c else b, "ifnot": lambda c, a, b=0.0: b if c else a,
    "pow": lambda a, b: a ** b, "lerp": lambda a, b, t: a + (b - a) * t,
}


def _вычислить(текст, переменные):
    """Вычислить выражение ffmpeg: числа (с суффиксами K, M), переменные, + - * / ^,
    скобки и функции eq, gt, mod, if, trunc, min, max … Отказ — `_ОшибкаВыражения`."""
    т = текст.replace("\\,", ",").replace("\\:", ":").strip()
    поз = [0]

    def пробелы():
        while поз[0] < len(т) and т[поз[0]] == " ":
            поз[0] += 1

    def первичное():
        пробелы()
        if поз[0] >= len(т):
            raise _ОшибкаВыражения()
        с = т[поз[0]]
        if с in "+-":
            поз[0] += 1
            v = первичное()
            return v if с == "+" else -v
        if с == "(":
            поз[0] += 1
            v = сумма()
            пробелы()
            if поз[0] >= len(т) or т[поз[0]] != ")":
                raise _ОшибкаВыражения()
            поз[0] += 1
            return v
        if с.isdigit() or с == ".":
            нач = поз[0]
            while поз[0] < len(т) and (т[поз[0]].isdigit() or т[поз[0]] in ".eE" or
                                      (т[поз[0]] in "+-" and т[поз[0] - 1] in "eE")):
                поз[0] += 1
            try:
                v = float(т[нач:поз[0]])
            except ValueError:
                raise _ОшибкаВыражения()
            if поз[0] < len(т) and т[поз[0]] in "KMG":
                v *= {"K": 1e3, "M": 1e6, "G": 1e9}[т[поз[0]]]
                поз[0] += 1
            return v
        if с.isalpha() or с == "_":
            нач = поз[0]
            while поз[0] < len(т) and (т[поз[0]].isalnum() or т[поз[0]] == "_"):
                поз[0] += 1
            имя = т[нач:поз[0]]
            пробелы()
            if поз[0] < len(т) and т[поз[0]] == "(":
                поз[0] += 1
                арг = [сумма()]
                пробелы()
                while поз[0] < len(т) and т[поз[0]] == ",":
                    поз[0] += 1
                    арг.append(сумма())
                    пробелы()
                if поз[0] >= len(т) or т[поз[0]] != ")" or имя not in _ФУНКЦИИ:
                    raise _ОшибкаВыражения()
                поз[0] += 1
                try:
                    return float(_ФУНКЦИИ[имя](*арг))
                except TypeError:
                    raise _ОшибкаВыражения()
            if имя in переменные:
                return float(переменные[имя])
            if имя in ("PI", "E", "PHI"):
                return {"PI": math.pi, "E": math.e, "PHI": (1 + 5 ** 0.5) / 2}[имя]
            raise _ОшибкаВыражения()
        raise _ОшибкаВыражения()

    def степень():
        v = первичное()
        пробелы()
        if поз[0] < len(т) and т[поз[0]] == "^":
            поз[0] += 1
            v = v ** степень()
        return v

    def произведение():
        v = степень()
        while True:
            пробелы()
            if поз[0] < len(т) and т[поз[0]] in "*/":
                оп = т[поз[0]]
                поз[0] += 1
                п = степень()
                v = v * п if оп == "*" else (v / п if п else float("inf") if v else float("nan"))
            else:
                return v

    def сумма():
        v = произведение()
        while True:
            пробелы()
            if поз[0] < len(т) and т[поз[0]] in "+-":
                оп = т[поз[0]]
                поз[0] += 1
                п = произведение()
                v = v + п if оп == "+" else v - п
            else:
                return v

    v = сумма()
    пробелы()
    if поз[0] != len(т):
        raise _ОшибкаВыражения()
    return v


# ═════════════════════════ граф фильтров ffmpeg ═════════════════════════

def _разрезать(текст, разделитель):
    """Разрезать по разделителю вне кавычек, скобок и после обратной косой."""
    части, текущее, глубина, кавычка, i = [], [], 0, False, 0
    while i < len(текст):
        с = текст[i]
        if с == "\\" and i + 1 < len(текст):
            текущее.append(текст[i:i + 2])
            i += 2
            continue
        if с == "'":
            кавычка = not кавычка
            текущее.append(с)
        elif not кавычка and с in "([":
            глубина += 1
            текущее.append(с)
        elif not кавычка and с in ")]":
            глубина -= 1
            текущее.append(с)
        elif not кавычка and глубина == 0 and с == разделитель:
            части.append("".join(текущее))
            текущее = []
        else:
            текущее.append(с)
        i += 1
    части.append("".join(текущее))
    return части


class _Фильтр:
    def __init__(self, имя, позиционные, именованные, текст):
        self.имя = имя
        self.поз = позиционные
        self.имен = именованные
        self.текст = текст
        self.входы = []
        self.выходы = []

    def арг(self, имена, номер=None, умолчание=None):
        """Значение параметра по любому из имён или по номеру среди позиционных."""
        for и in имена:
            if и in self.имен:
                return self.имен[и]
        if номер is not None and номер < len(self.поз):
            return self.поз[номер]
        return умолчание


def _без_кавычек(з):
    з = з.strip()
    if len(з) >= 2 and з[0] == з[-1] == "'":
        з = з[1:-1]
    return з.replace("\\'", "'")


def _разобрать_фильтр(текст):
    текст = текст.strip()
    входы, выходы = [], []
    while текст.startswith("["):
        к = текст.find("]")
        входы.append(текст[1:к])
        текст = текст[к + 1:].strip()
    while текст.endswith("]"):
        н = текст.rfind("[")
        выходы.insert(0, текст[н + 1:-1])
        текст = текст[:н].strip()
    имя, _, аргументы = текст.partition("=")
    имя = имя.strip()
    позиционные, именованные = [], {}
    if аргументы:
        for кусок in _разрезать(_без_кавычек(аргументы) if аргументы.startswith("'")
                                and аргументы.endswith("'") else аргументы, ":"):
            ключ, есть, значение = кусок.partition("=")
            if есть and ключ and ключ.replace("_", "").isalnum() and not ключ[0].isdigit():
                именованные[ключ.strip()] = _без_кавычек(значение)
            else:
                позиционные.append(_без_кавычек(кусок))
    ф = _Фильтр(имя, позиционные, именованные, текст)
    ф.входы, ф.выходы = входы, выходы
    return ф


def _разобрать_граф(текст):
    """Граф: цепочки через ';', фильтры через ','. Возвращает список цепочек фильтров."""
    return [[_разобрать_фильтр(ф) for ф in _разрезать(цепочка, ",") if ф.strip()]
            for цепочка in _разрезать(текст, ";") if цепочка.strip()]


class _НетФильтра(Exception):
    pass


class _ПлохойФильтр(Exception):
    """Неверный параметр фильтра; текст — как у ffmpeg."""


ФИЛЬТРЫ_ВИДЕО = {"scale", "fps", "crop", "hflip", "vflip", "transpose", "format", "setsar",
                 "setdar", "null", "select", "palettegen", "paletteuse", "pad", "setpts",
                 "reverse", "framestep", "trim", "thumbnail"}
ФИЛЬТРЫ_ЗВУКА = {"volume", "aresample", "atrim", "afade", "highpass", "lowpass", "bandpass",
                 "equalizer", "bass", "treble", "loudnorm", "silenceremove", "areverse", "apad",
                 "aformat", "pan", "asetrate", "anull", "amix", "concat", "showspectrumpic",
                 "showwavespic", "asplit", "split", "alimiter", "showspectrumtext"}
ИСТОЧНИКИ = {"sine", "anullsrc", "color"}


_ТОЛЬКО_СЛОЖНЫЕ = frozenset(("showspectrumpic", "showwavespic", "amix", "concat"))


def _план_фильтров(текст, разрешены, *, сложный=False):
    граф = _разобрать_граф(текст or "")
    после_текста = False
    for цепочка in граф:
        if сложный:
            после_текста = False
        for ф in цепочка:
            if ф.имя not in разрешены:
                raise _Отказ("No such filter: '%s'\nInvalid argument\n" % ф.имя)
            if после_текста:
                raise _Отказ("Filter showspectrumtext must be the last one in the chain\n")
            if ф.имя == "showspectrumtext":
                try:
                    _опции_текста_ffmpeg(ф)
                except _ПлохойТекст as error:
                    raise _Отказ(str(error) + "\n") from error
                после_текста = True
    return граф


# ── видео ──

def _размер_scale(ф, iw, ih):
    w = ф.арг(("w", "width"), 0, "iw")
    h = ф.арг(("h", "height"), 1, "ih")
    if "x" in w and h == "ih" and ":" not in w and not any(с.isalpha() and с != "x" for с in w):
        w, h = w.split("x", 1)
    перем = {"iw": iw, "ih": ih, "in_w": iw, "in_h": ih, "a": iw / float(ih), "dar": iw / float(ih),
             "sar": 1, "hsub": 2, "vsub": 2}
    try:
        шир = _вычислить(w, перем)
        перем.update(ow=шир, out_w=шир)
        выс = _вычислить(h, перем)
        перем.update(oh=выс, out_h=выс)
        if шир not in (-1, -2) and h not in ("oh",):
            шир = _вычислить(w, перем)
    except _ОшибкаВыражения:
        raise _ПлохойФильтр("scale")
    if шир < 0 and выс < 0:
        шир, выс = iw, ih
    elif шир < 0:
        кратно = int(-шир)
        шир = iw * выс / float(ih)
        шир = int(round(шир / кратно)) * кратно if кратно > 1 else int(round(шир))
    elif выс < 0:
        кратно = int(-выс)
        выс = ih * шир / float(iw)
        выс = int(round(выс / кратно)) * кратно if кратно > 1 else int(round(выс))
    шир, выс = int(шир), int(выс)
    if шир <= 0 or выс <= 0:
        raise _ПлохойФильтр("scale")
    return шир, выс


def _scale(кадры, ф):
    mi = _mi()
    for к in кадры:
        w, h = _размер_scale(ф, к.w, к.h)
        if (w, h) == (к.w, к.h):
            yield к
            continue
        метод = "area" if w < к.w and h < к.h else "bilinear"
        yield _из_microimg(к.t, mi.resize(_кадр_microimg(к), w, h, метод))


def _частота_выражением(текст):
    try:
        return float(_вычислить(текст, {"ntsc": 30000 / 1001.0, "pal": 25, "film": 24}))
    except _ОшибкаВыражения:
        if "/" in текст:
            a, _, b = текст.partition("/")
            return float(a) / float(b)
        raise _ПлохойФильтр("fps")


def _fps(кадры, частота, начало=0.0, частота_входа=None):
    """Фильтр fps (round=near): кадр на каждый слот k/частота; пропуски — повтором. Слот за
    концом последнего кадра (его время плюс длительность кадра входа) не выводится — как у
    ffmpeg на конце потока."""
    шаг = 1.0 / частота
    следующий = 0
    прежний = None
    длит_кадра = 1.0 / частота_входа if частота_входа else 0.0
    for к in кадры:
        слот = int(math.floor((к.t - начало) * частота + 0.5))
        while прежний is not None and следующий < слот:
            yield _Кадр(начало + следующий * шаг, прежний.w, прежний.h, прежний.bgr)
            следующий += 1
        if слот >= следующий and (not длит_кадра or начало + слот * шаг < к.t + длит_кадра - 1e-9):
            yield _Кадр(начало + следующий * шаг, к.w, к.h, к.bgr)
            следующий = слот + 1
        прежний = к


def _crop(кадры, ф):
    mi = _mi()
    for к in кадры:
        перем = {"iw": к.w, "ih": к.h, "in_w": к.w, "in_h": к.h, "t": к.t}
        try:
            w = _вычислить(ф.арг(("w", "out_w"), 0, "iw"), перем)
            перем.update(ow=w, out_w=w)
            h = _вычислить(ф.арг(("h", "out_h"), 1, "ih"), перем)
            перем.update(oh=h, out_h=h)
            x = _вычислить(ф.арг(("x",), 2, "(in_w-out_w)/2"), перем)
            y = _вычислить(ф.арг(("y",), 3, "(in_h-out_h)/2"), перем)
        except _ОшибкаВыражения:
            raise _ПлохойФильтр("crop")
        w, h, x, y = int(w), int(h), int(x), int(y)
        if w <= 0 or h <= 0 or w > к.w or h > к.h:
            raise _ПлохойФильтр("crop")
        x = min(max(0, x), к.w - w)
        y = min(max(0, y), к.h - h)
        yield _из_microimg(к.t, mi.crop(_кадр_microimg(к), (x, y, w, h)))


def _поворот(кадры, режим):
    mi = _mi()
    for к in кадры:
        кадр = _кадр_microimg(к)
        if режим == "hflip":
            итог = mi.flip_h(кадр)
        elif режим == "vflip":
            итог = mi.flip_v(кадр)
        else:
            р = {"0": 0, "cclock_flip": 0, "1": 1, "clock": 1, "2": 2, "cclock": 2,
                 "3": 3, "clock_flip": 3}.get(str(режим))
            if р is None:
                raise _ПлохойФильтр("transpose")
            итог = mi.rotate90(кадр, 1 if р in (1, 3) else 3)
            if р in (0, 3):
                итог = mi.flip_v(итог) if р == 0 else mi.flip_v(итог)
        yield _из_microimg(к.t, итог)


def _pad(кадры, ф):
    mi = _mi()
    for к in кадры:
        перем = {"iw": к.w, "ih": к.h, "in_w": к.w, "in_h": к.h}
        try:
            w = _вычислить(ф.арг(("w", "width"), 0, "iw"), перем) or к.w
            перем.update(ow=w, out_w=w)
            h = _вычислить(ф.арг(("h", "height"), 1, "ih"), перем) or к.h
            перем.update(oh=h, out_h=h)
            x = _вычислить(ф.арг(("x",), 2, "0"), перем)
            y = _вычислить(ф.арг(("y",), 3, "0"), перем)
        except _ОшибкаВыражения:
            raise _ПлохойФильтр("pad")
        w, h, x, y = int(w), int(h), int(x), int(y)
        if w < к.w or h < к.h:
            raise _ПлохойФильтр("pad")
        цвет = _цвет(ф.арг(("color", "c"), 4, "black"))
        холст = bytearray(bytes((цвет[2], цвет[1], цвет[0])) * (w * h))
        mi.blit(холст, w, h, к.bgr, к.w, к.h, min(max(0, x), w - к.w), min(max(0, y), h - к.h), 3)
        yield _Кадр(к.t, w, h, bytes(холст))


_ЦВЕТА = {"black": (0, 0, 0), "white": (255, 255, 255), "red": (255, 0, 0),
          "green": (0, 128, 0), "blue": (0, 0, 255), "gray": (128, 128, 128),
          "yellow": (255, 255, 0)}


def _цвет(текст):
    т = текст.split("@")[0].lower()
    if т in _ЦВЕТА:
        return _ЦВЕТА[т]
    т = т.lstrip("#").replace("0x", "")
    if len(т) >= 6:
        try:
            return tuple(int(т[i:i + 2], 16) for i in (0, 2, 4))
        except ValueError:
            pass
    raise _ПлохойФильтр("color")


def _select(кадры, выражение):
    for n, к in enumerate(кадры):
        try:
            v = _вычислить(выражение, {"n": n, "t": к.t, "selected_n": n})
        except _ОшибкаВыражения:
            raise _ПлохойФильтр("select")
        if v and v == v:
            yield к


def _setpts(кадры, выражение):
    for n, к in enumerate(кадры):
        try:
            t = _вычислить(выражение, {"PTS": к.t, "N": n, "T": к.t, "STARTPTS": 0, "TB": 1})
        except _ОшибкаВыражения:
            raise _ПлохойФильтр("setpts")
        yield _Кадр(t, к.w, к.h, к.bgr)


def _видеофильтр(кадры, ф, частота_входа):
    """Применить один видеофильтр к потоку кадров; вернуть (поток, новая частота)."""
    и = ф.имя
    if и == "scale":
        return _scale(кадры, ф), частота_входа
    if и == "fps":
        ч = _частота_выражением(ф.арг(("fps",), 0, "25"))
        if ч <= 0:
            raise _ПлохойФильтр("fps")
        return _fps(кадры, ч, 0.0, частота_входа), ч
    if и == "crop":
        return _crop(кадры, ф), частота_входа
    if и in ("hflip", "vflip"):
        return _поворот(кадры, и), частота_входа
    if и == "transpose":
        return _поворот(кадры, ф.арг(("dir",), 0, "cclock_flip")), частота_входа
    if и == "pad":
        return _pad(кадры, ф), частота_входа
    if и == "select":
        return _select(кадры, ф.арг(("expr", "e"), 0, "1")), частота_входа
    if и == "setpts":
        return _setpts(кадры, ф.арг(("expr",), 0, "PTS")), частота_входа
    if и == "framestep":
        шаг = max(1, int(float(ф.арг(("step",), 0, "1"))))
        return (к for n, к in enumerate(кадры) if n % шаг == 0), (частота_входа or 25) / шаг
    if и == "reverse":
        список = list(кадры)
        времена = [к.t for к in список]
        return (_Кадр(t, к.w, к.h, к.bgr) for t, к in zip(времена, reversed(список))), частота_входа
    if и == "trim":
        a = _время_ffmpeg(ф.арг(("start", "starti"), 0, "0") or "0") or 0.0
        b = ф.арг(("end", "endi"), 1)
        д = ф.арг(("duration", "durationi"))
        конец = _время_ffmpeg(b) if b else (a + _время_ffmpeg(д) if д else None)
        return (к for к in кадры if к.t >= a and (конец is None or к.t < конец)), частота_входа
    if и == "thumbnail":
        return _thumbnail(кадры, int(float(ф.арг(("n",), 0, "100")))), частота_входа
    # format, setsar, setdar, null, palettegen/paletteuse (их ведёт выход)
    return кадры, частота_входа


def _thumbnail(кадры, партия):
    """Фильтр thumbnail: из каждой партии кадров — ближайший к среднему по гистограмме."""
    партия_кадров = []
    for к in кадры:
        партия_кадров.append(к)
        if len(партия_кадров) >= партия:
            yield _самый_типичный(партия_кадров)
            партия_кадров = []
    if партия_кадров:
        yield _самый_типичный(партия_кадров)


def _самый_типичный(кадры):
    гисто = []
    for к in кадры:
        г = [0] * 48
        шаг = max(1, len(к.bgr) // 3 // 4096) * 3
        for i in range(0, len(к.bgr) - 2, шаг):
            г[к.bgr[i] >> 4] += 1
            г[16 + (к.bgr[i + 1] >> 4)] += 1
            г[32 + (к.bgr[i + 2] >> 4)] += 1
        гисто.append(г)
    среднее = [sum(г[j] for г in гисто) / float(len(гисто)) for j in range(48)]
    лучший = min(range(len(кадры)),
                 key=lambda i: sum((гисто[i][j] - среднее[j]) ** 2 for j in range(48)))
    return кадры[лучший]


# ── звук ──

def _дб_или_число(текст):
    т = текст.strip()
    if т.lower().endswith("db"):
        return 10 ** (float(т[:-2]) / 20.0)
    return float(_вычислить(т, {}))


def _биквад(звук, вид, частота, q=0.7071, усиление=0.0):
    ma = _ma()
    ч = _частота(звук)
    частота = min(max(1.0, частота), ч / 2.0 - 1)
    return _новый_звук(ma.biquad(д, вид, частота, q=q, gain_db=усиление) for д in звук.tracks)


def _loudnorm(звук, цель=-24.0, пик=-2.0):
    """Нормализация громкости по EBU R128 (приближённо): K-взвешивание биквадами либы,
    интегральная громкость по среднеквадратичному с порогом −70 LUFS, усиление к цели и
    ограничение истинного пика."""
    ma = _ma()
    if not _отсчётов(звук):
        return звук
    взвешенный = _биквад(_биквад(_к_формату(звук, "f32"), "highshelf", 1681.97, 0.7071, 4.0),
                         "highpass", 38.13, 0.5)
    уровни = [ma.rms_db(д) for д in взвешенный.tracks]
    мощность = sum(10 ** (у / 10.0) for у in уровни if у is not None and у > -200)
    if мощность <= 0:
        return звук
    громкость = -0.691 + 10 * math.log10(мощность)
    if громкость < -70:
        return звук
    итог = _громкость(_к_формату(звук, "f32"), 10 ** ((цель - громкость) / 20.0))
    return _новый_звук(ma.limiter(д, threshold_db=пик) for д in итог.tracks)


def _куски(звук, порог_дб, режим):
    """Куски громче ('above') или тише ('below') порога — [(начало, конец)] в секундах.
    Уровень — пик по окнам в 0,1 мс: граница почти по отсчёту, как у sox и silenceremove."""
    ma = _ma()
    ч = float(_частота(звук))
    return [(к["start"] / ч, к["end"] / ч)
            for к in ma.find_segments(звук, порог_дб, mode=режим, measure="peak", win_ms=0.1,
                                      units="samples")]


def _порог(текст, умолчание):
    т = (текст or умолчание).strip()
    if т.lower().endswith("db"):
        return float(т[:-2])
    v = float(т)
    return 20 * math.log10(v) if v > 0 else -200.0


def _silenceremove(звук, ф):
    """Убрать тишину в начале (start_periods) и в конце (stop_periods)."""
    начало = int(float(ф.арг(("start_periods",), 0, "0")))
    длит_н = _время_ffmpeg(ф.арг(("start_duration",), 1, "0")) or 0.0
    порог_н = _порог(ф.арг(("start_threshold",), 2), "0")
    конец = int(float(ф.арг(("stop_periods",), 3, "0")))
    порог_к = _порог(ф.арг(("stop_threshold",), 5), "0")
    if not _отсчётов(звук):
        return звук
    итог_н, итог_к = 0.0, _длительность(звук)
    if начало:
        куски = _куски(звук, порог_н, "above")
        if куски:
            итог_н = max(0.0, куски[0][0] - длит_н)
        else:
            return _срез(звук, 0, 0)
    if конец:
        куски = _куски(звук, порог_к, "above")
        if куски:
            итог_к = min(итог_к, куски[-1][1])
    return _срез(звук, итог_н, итог_к)


def _звукофильтр(звук, ф):
    """Применить один звуковой фильтр к Sound."""
    ma = _ma()
    и = ф.имя
    try:
        if и == "volume":
            return _громкость(_к_формату(звук, "f32"), _дб_или_число(ф.арг(("volume",), 0, "1")))
        if и == "aresample":
            return _к_частоте(звук, int(float(ф.арг(("sample_rate", "osr", "out_sample_rate"), 0,
                                                    str(_частота(звук))))))
        if и == "asetrate":
            ч = int(float(ф.арг(("sample_rate", "r"), 0, str(_частота(звук)))))
            return _новый_звук(_с_частотой(д, ч) for д in звук.tracks)
        if и == "atrim":
            a = _время_ffmpeg(ф.арг(("start", "starti"), 0, "0") or "0") or 0.0
            b = ф.арг(("end", "endi"), 1)
            д = ф.арг(("duration", "durationi"))
            return _срез(звук, a, _время_ffmpeg(b) if b else (a + _время_ffmpeg(д) if д else None))
        if и == "afade":
            вид = ф.арг(("type", "t"), 0, "in")
            ч = _частота(звук)
            ss = ф.арг(("start_sample", "ss"))
            st = ф.арг(("start_time", "st"))
            нач = int(ss) / float(ч) if ss else (_время_ffmpeg(st) if st else 0.0)
            ns = ф.арг(("nb_samples", "ns"), 2)
            д = ф.арг(("duration", "d"))
            длит = _время_ffmpeg(д) if д else (int(ns) / float(ч) if ns else 44100 / float(ч))
            кусок_до = _срез(звук, 0, нач)
            кусок = _срез(звук, нач, нач + длит)
            кусок_после = _срез(звук, нач + длит, None)
            if вид == "in":
                кусок = ma.fade_in(кусок, длит * 1000.0)
                кусок_до = _громкость(кусок_до, 0.0)
            else:
                кусок = ma.fade_out(кусок, длит * 1000.0)
                кусок_после = _громкость(кусок_после, 0.0)
            return _склеить([кусок_до, кусок, кусок_после])
        if и in ("highpass", "lowpass", "bandpass"):
            return _биквад(звук, и, float(ф.арг(("frequency", "f"), 0, "3000" if и != "highpass" else "3000")))
        if и == "equalizer":
            return _биквад(звук, "peak", float(ф.арг(("frequency", "f"), 0, "1000")),
                           float(ф.арг(("width", "w"), 2, "1")), float(ф.арг(("gain", "g"), 3, "0")))
        if и in ("bass", "treble"):
            return _биквад(звук, "lowshelf" if и == "bass" else "highshelf",
                           float(ф.арг(("frequency", "f"), 1, "100" if и == "bass" else "3000")),
                           0.7071, float(ф.арг(("gain", "g"), 0, "0")))
        if и == "loudnorm":
            return _loudnorm(звук, float(ф.арг(("I", "i"), 0, "-24")),
                             float(ф.арг(("TP", "tp"), 2, "-2")))
        if и == "silenceremove":
            return _silenceremove(звук, ф)
        if и == "areverse":
            return _новый_звук(ma.reverse_time(д) for д in звук.tracks)
        if и == "apad":
            pd = ф.арг(("pad_dur",))
            wd = ф.арг(("whole_dur",))
            if pd:
                добавить = _время_ffmpeg(pd)
            elif wd:
                добавить = max(0.0, _время_ffmpeg(wd) - _длительность(звук))
            else:
                добавить = 0.0
            return _склеить([звук, _тишина(добавить, _частота(звук), звук.track_count,
                                           звук.tracks[0].sample_format)])
        if и == "aformat":
            итог = звук
            частоты = ф.арг(("sample_rates", "r"))
            if частоты:
                итог = _к_частоте(итог, int(частоты.split("|")[0]))
            раскладки = ф.арг(("channel_layouts", "cl"))
            if раскладки:
                итог = _к_каналам(итог, 1 if раскладки.split("|")[0] == "mono" else 2)
            return итог
        if и == "pan":
            раскладка = (ф.поз[0] if ф.поз else "").split("|")[0]
            return _к_каналам(звук, 1 if раскладка in ("mono", "1c") else 2)
        if и == "alimiter":
            предел = float(ф.арг(("limit",), 2, "1"))
            return _новый_звук(ma.limiter(д, threshold_db=20 * math.log10(предел)) for д in звук.tracks)
        return звук          # anull, asplit
    except (ValueError, TypeError, _ОшибкаВыражения):
        raise _ПлохойФильтр(и)


def _с_частотой(дорожка, частота):
    """Та же дорожка с другой частотой (asetrate, sox speed): отсчёты как есть."""
    ma = _ma()
    д = ma.make_track(дорожка.sample_count, int(частота), дорожка.sample_format)
    д.samples[:] = дорожка.samples
    return д


def _синтез(описание, длительность_опцией=None):
    """Источник lavfi: sine, anullsrc. Возвращает Sound."""
    ma = _ma()
    ф = _разобрать_фильтр(описание)
    if ф.имя == "sine":
        частота = int(float(ф.арг(("sample_rate", "r"), 2, "44100")))
        тон = float(ф.арг(("frequency", "f"), 0, "440"))
        д = ф.арг(("duration", "d"))
        длит = _время_ffmpeg(д) if д else (длительность_опцией or 0.0)
        n = int(round(длит * частота))
        # sine у ffmpeg — 1/8 полной шкалы
        дорожка = ma.synth("sine", тон, n, частота, "s16", amplitude=0.125)
        return _новый_звук([дорожка])
    if ф.имя == "anullsrc":
        частота = int(float(ф.арг(("sample_rate", "r"), 1, "44100")))
        раскладка = ф.арг(("channel_layout", "cl"), 0, "stereo")
        д = ф.арг(("duration", "d"))
        длит = _время_ffmpeg(д) if д else (длительность_опцией or 0.0)
        return _тишина(длит, частота, 1 if раскладка == "mono" else 2)
    raise _НетФильтра(ф.имя)


# ═════════════════════════ ffmpeg: строки вывода ═════════════════════════

_ФОРМАТ_ЗВУКА = {"aac": "fltp", "mp3": "fltp", "opus": "fltp", "flac": "s16",
                 "pcm_s16le": "s16", "pcm_s24le": "s32 (24 bit)", "pcm_s32le": "s32",
                 "pcm_f32le": "flt", "pcm_u8": "u8"}
_ТЕГИ_WAV = {"pcm_s16le": "[1][0][0][0] / 0x0001", "pcm_s24le": "[1][0][0][0] / 0x0001",
             "pcm_s32le": "[1][0][0][0] / 0x0001", "pcm_u8": "[1][0][0][0] / 0x0001",
             "pcm_f32le": "[3][0][0][0] / 0x0003"}
_FOURCC = {"avc1": "avc1 / 0x31637661", "mp4a": "mp4a / 0x6134706D", "hvc1": "hvc1 / 0x31637668"}


def _строка_видео(д, контейнер):
    части = [д.кодек]
    if д.профиль and д.профиль != "unknown" and д.кодек == "h264":
        части[0] += " (%s)" % д.профиль
    if контейнер.startswith("mov") and д.fourcc in _FOURCC:
        части[0] += " (%s)" % _FOURCC[д.fourcc]
    elif контейнер == "mpegts" and д.кодек == "h264":
        части[0] += " ([27][0][0][0] / 0x001B)"
    if д.кодек in ("png",):
        части.append("rgb24(pc)")
    elif д.кодек == "mjpeg":
        части.append("yuvj420p(pc, bt470bg/unknown/unknown)")
    else:
        части.append("%s(progressive)" % (д.пиксели or "yuv420p"))
    sar, dar = _сжатие_дробью(д.ширина, д.высота, д.sar)
    части.append("%dx%d [SAR %s DAR %s]" % (д.ширина, д.высота, sar, dar)
                 if д.кодек not in ("png",) else "%dx%d" % (д.ширина, д.высота))
    if д.битрейт:
        части.append("%d kb/s" % (д.битрейт // 1000))
    if д.fps:
        f = _fps_текст(д.fps)
        части.append("%s fps, %s tbr, %s tbn" % (f, f, _tb_текст(д.шкала or 1000)))
    else:
        части.append("25 tbr, 25 tbn")
    текст = "Video: " + ", ".join(части)
    if д.по_умолчанию:
        текст += " (default)"
    return текст


def _строка_звука(д, контейнер):
    имя = д.кодек
    if д.кодек == "aac" and д.профиль:
        имя += " (%s)" % д.профиль
    if контейнер.startswith("mov") and д.fourcc in _FOURCC:
        имя += " (%s)" % _FOURCC[д.fourcc]
    elif контейнер == "wav" and д.кодек in _ТЕГИ_WAV:
        имя += " (%s)" % _ТЕГИ_WAV[д.кодек]
    части = [имя, "%d Hz" % д.частота, _раскладка(д.каналов),
             _ФОРМАТ_ЗВУКА.get(д.кодек, "fltp")]
    if д.битрейт:
        части.append("%d kb/s" % (д.битрейт // 1000))
    текст = "Audio: " + ", ".join(части)
    if д.по_умолчанию:
        текст += " (default)"
    return текст


def _описание_входа(номер, ф, имя_для_вывода=None):
    """Блок «Input #n, …» ffmpeg/ffprobe."""
    строки = ["Input #%d, %s, from '%s':" % (номер, ф.контейнер, имя_для_вывода or ф.имя)]
    if ф.метаданные:
        строки.append("  Metadata:")
        for к, з in ф.метаданные:
            строки.append("    %-16s: %s" % (к, з))
    длит = "N/A" if ф.длительность is None or ф.вид == "синтез" \
        else _чч_мм_сс(ф.длительность)
    бит = "%d kb/s" % (ф.битрейт // 1000) if ф.битрейт else "N/A"
    if ф.вид == "звук" and ф.контейнер == "wav":
        строки.append("  Duration: %s, bitrate: %s" % (длит, бит))
    elif ф.вид == "картинка" and ф.длительность is None:
        строки.append("  Duration: N/A, bitrate: N/A")
    else:
        строки.append("  Duration: %s, start: %.6f, bitrate: %s" % (длит, ф.начало, бит))
    for i, д in enumerate(ф.дорожки):
        метка = "  Stream #%d:%d" % (номер, i)
        if ф.контейнер.startswith("mov") and д.id:
            метка += "[0x%x]" % д.id
        if д.язык and ф.контейнер.startswith("mov"):
            метка += "(%s)" % д.язык
        elif д.язык and д.язык != "und":
            метка += "(%s)" % д.язык
        if д.вид == "video":
            строки.append(метка + ": " + _строка_видео(д, ф.контейнер))
        elif д.вид == "audio":
            строки.append(метка + ": " + _строка_звука(д, ф.контейнер))
        else:
            строки.append(метка + ": Subtitle: %s%s" % (д.кодек, " (default)" if д.по_умолчанию else ""))
        if д.обработчик:
            строки.append("    Metadata:")
            строки.append("      %-16s: %s" % ("handler_name", д.обработчик))
    return "\n".join(строки) + "\n"


# ═════════════════════════ ffmpeg: разбор строки ═════════════════════════

_БЕЗ_ЗНАЧЕНИЯ = {"-y", "-n", "-hide_banner", "-nostdin", "-stdin", "-stats", "-nostats",
                 "-an", "-vn", "-sn", "-dn", "-shortest", "-re", "-copyts", "-benchmark",
                 "-version", "-h", "-help", "-formats", "-encoders", "-decoders", "-filters",
                 "-codecs", "-muxers", "-demuxers", "-accurate_seek", "-noaccurate_seek",
                 "-report", "-autorotate", "-noautorotate", "-ignore_unknown"}
_СО_ЗНАЧЕНИЕМ = {
    "-i", "-f", "-ss", "-t", "-to", "-sseof", "-c", "-codec", "-c:v", "-c:a", "-c:s",
    "-codec:v", "-codec:a", "-codec:s", "-vcodec", "-acodec", "-scodec", "-b:v", "-b:a", "-ab",
    "-vb", "-b", "-q:v", "-q:a", "-qscale", "-qscale:v", "-qscale:a", "-q", "-r", "-framerate",
    "-s", "-aspect", "-vf", "-filter:v", "-af", "-filter:a", "-filter", "-ac", "-ar",
    "-sample_fmt", "-pix_fmt", "-map", "-map_metadata", "-metadata", "-frames:v", "-vframes",
    "-frames:a", "-aframes", "-frames", "-preset", "-crf", "-tune", "-profile:v", "-level",
    "-g", "-movflags", "-pattern_type", "-start_number", "-safe", "-loop", "-update",
    "-fps_mode", "-vsync", "-strict", "-bsf:v", "-bsf:a", "-maxrate", "-bufsize", "-tag:v",
    "-loglevel", "-v", "-filter_complex", "-lavfi", "-threads", "-filter_complex_threads",
    "-x264-params", "-x265-params", "-compression_level", "-ac:a", "-ar:a", "-channel_layout",
    "-max_muxing_queue_size", "-probesize", "-analyzeduration", "-itsoffset", "-stream_loop",
    "-timelimit", "-fs", "-dpi", "-pred", "-row-mt", "-cpu-used", "-deadline", "-tile-columns",
    "-lossless", "-quality", "-plays", "-final_delay", "-gifflags",
}
_ГЛОБАЛЬНЫЕ = {"-y", "-n", "-hide_banner", "-nostdin", "-stdin", "-stats", "-nostats",
               "-loglevel", "-v", "-filter_complex", "-lavfi", "-threads", "-benchmark",
               "-filter_complex_threads", "-report", "-ignore_unknown"}

_УРОВНИ = {"quiet": -8, "panic": 0, "fatal": 8, "error": 16, "warning": 24, "info": 32,
           "verbose": 40, "debug": 48, "trace": 56}


def _уровень(текст):
    т = текст.split("+")[-1].split("level")[-1] if "+" in текст else текст
    if т in _УРОВНИ:
        return _УРОВНИ[т]
    try:
        return int(т)
    except ValueError:
        return None


class _Отказ(Exception):
    """Конец работы ffmpeg с текстом в stderr и кодом."""

    def __init__(self, текст, код=1):
        super().__init__(текст)
        self.текст = текст
        self.код = код


class _ФайлСтроки:
    def __init__(self, имя, опции):
        self.имя = имя
        self.опции = опции           # список (опция, значение) по порядку

    def взять(self, *имена, умолчание=None):
        итог = умолчание
        for о, з in self.опции:
            if о in имена:
                итог = з
        return итог

    def есть(self, *имена):
        return any(о in имена for о, _ in self.опции)


def _разобрать_строку_ffmpeg(слова):
    """→ (глобальные [(опция, значение)], входы [_ФайлСтроки], выходы [_ФайлСтроки])."""
    глобальные, входы, выходы, текущие = [], [], [], []
    i = 0
    while i < len(слова):
        с = слова[i]
        i += 1
        if с.startswith("-") and len(с) > 1:
            if с in _БЕЗ_ЗНАЧЕНИЯ:
                значение = True
            elif с in _СО_ЗНАЧЕНИЕМ:
                if i >= len(слова):
                    raise _Отказ("Missing argument for option '%s'.\nError splitting the "
                                 "argument list: Invalid argument\n" % с[1:])
                значение = слова[i]
                i += 1
            else:
                raise _Отказ("Unrecognized option '%s'.\nError splitting the argument list: "
                             "Option not found\n" % с[1:])
            if с == "-i":
                входы.append(_ФайлСтроки(значение, текущие))
                текущие = []
            elif с in _ГЛОБАЛЬНЫЕ:
                глобальные.append((с, значение))
            else:
                текущие.append((с, значение))
        else:
            выходы.append(_ФайлСтроки(с, текущие))
            текущие = []
    if текущие:
        # опции после последнего файла: ffmpeg предупреждает и не применяет
        pass
    return глобальные, входы, выходы, текущие


_ШАБЛОН_ПРОЦЕНТ = None


def _имя_по_шаблону(шаблон, номер):
    """printf-шаблон image2: %d, %03d, %%. None — шаблона в имени нет."""
    итог, i, было = [], 0, False
    while i < len(шаблон):
        с = шаблон[i]
        if с == "%" and i + 1 < len(шаблон):
            if шаблон[i + 1] == "%":
                итог.append("%")
                i += 2
                continue
            j = i + 1
            while j < len(шаблон) and шаблон[j].isdigit():
                j += 1
            if j < len(шаблон) and шаблон[j] == "d":
                ширина = шаблон[i + 1:j]
                итог.append(("%" + ширина + "d") % номер)
                было = True
                i = j + 1
                continue
        итог.append(с)
        i += 1
    return "".join(итог) if было else None


# ═════════════════════════ ffmpeg: выходы ═════════════════════════

_ВИДЕО_КОНТЕЙНЕРЫ = {"mp4", "m4v", "mkv", "mov", "avi", "webm", "ts", "m2ts", "mts", "flv",
                     "wmv", "mpg", "mpeg", "3gp", "ogv", "vob", "m4a", "aac", "ogg", "oga",
                     "opus", "flac", "wma", "ac3", "mka", "mp2", "amr", "aiff", "aif", "au",
                     "caf", "h264", "264", "hevc", "y4m", "nut", "mxf", "dv", "f4v", "asf",
                     "srt", "ass", "vtt", "apng", "webp", "avif", "jxl"}
_КАРТИНКИ_БЕЗ_КОДЕРА = {"bmp", "tif", "tiff", "ppm", "pgm", "pbm", "tga", "jp2", "pcx",
                        "sgi", "xwd", "dpx", "exr", "pam", "pnm", "xbm", "qoi", "hdr"}
_КОДЕРЫ = {"png", "mjpeg", "gif", "pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_f32le",
           "pcm_u8", "libmp3lame", "mp3", "copy"}
_ФОРМАТЫ_ВЫХОДА = {"image2", "image2pipe", "gif", "wav", "mp3", "null"}


def _вид_выхода(имя, формат):
    """→ ('image'|'gif'|'wav'|'mp3'|'null'|'pipeimage', кодек по умолчанию) или отказ."""
    if формат is not None:
        if формат not in _ФОРМАТЫ_ВЫХОДА:
            raise _Отказ("Requested output format '%s' is not a suitable output format\n"
                         "%s: Invalid argument\n" % (формат, имя if имя != "-" else "pipe:"))
        if формат in ("image2", "image2pipe"):
            расш = posixpath.splitext(имя)[1].lower().lstrip(".")
            return "image", "mjpeg" if расш in ("jpg", "jpeg") else "png"
        return формат, {"gif": "gif", "wav": "pcm_s16le", "mp3": "libmp3lame", "null": None}[формат]
    if имя in ("-", "pipe:", "pipe:1"):
        raise _Отказ("[NULL @ 0x55d0c1e3a2c0] Unable to find a suitable output format for "
                     "'pipe:'\npipe:: Invalid argument\n")
    расш = posixpath.splitext(имя)[1].lower().lstrip(".")
    if расш in ("png",):
        return "image", "png"
    if расш in ("jpg", "jpeg"):
        return "image", "mjpeg"
    if расш == "gif":
        return "gif", "gif"
    if расш == "wav":
        return "wav", "pcm_s16le"
    if расш == "mp3":
        return "mp3", "libmp3lame"
    if расш in _КАРТИНКИ_БЕЗ_КОДЕРА:
        return "image", расш
    raise _Отказ("[NULL @ 0x55d0c1e3a2c0] Unable to find a suitable output format for '%s'\n"
                 "%s: Invalid argument\n" % (имя, имя))


def _кбайт(n):
    return "%.0fkB" % (n / 1024.0)


class _Журнал:
    """stderr ffmpeg с уровнями."""

    def __init__(self, ctx, уровень):
        self.ctx = ctx
        self.уровень = уровень

    def инфо(self, текст):
        if self.уровень >= 32:
            self.ctx.write_error(текст)

    def ошибка(self, текст):
        if self.уровень >= 16:
            self.ctx.write_error(текст)

    def предупреждение(self, текст):
        if self.уровень >= 24:
            self.ctx.write_error(текст)


# ═════════════════════════ ffmpeg: входы ═════════════════════════

def _слова(ctx):
    """Слова строки как написаны: движок разобрал их флагами, а у ffmpeg важен порядок."""
    return [с.text for с in ctx.written]


async def _открыть_вход(ctx, вход, журнал):
    """Прочесть и разобрать вход ffmpeg. → _Файл."""
    формат = вход.взять("-f")
    имя = вход.имя
    if формат == "lavfi":
        try:
            длит = _время_ffmpeg(вход.взять("-t", умолчание="")) if вход.есть("-t") else None
            звук = _синтез(имя, длит)
        except _НетФильтра as e:
            raise _Отказ("[AVFilterGraph @ 0x55d0c1e41a80] No such filter: '%s'\n"
                         "%s: Invalid argument\n" % (e.args[0], имя))
        except (_ПлохойФильтр, ValueError, TypeError):
            raise _Отказ("%s: Invalid argument\n" % имя)
        ф = _Файл(имя, "синтез")
        ф.контейнер = "lavfi"
        ф.звук_готовый = звук
        ф.длительность = None
        ф.битрейт = _частота(звук) * звук.track_count * 16
        ф.дорожки.append(_Дорожка("audio", "pcm_s16le", частота=_частота(звук),
                                  каналов=звук.track_count, битрейт=ф.битрейт))
        return ф
    if формат == "concat":
        текст, беда = await _прочесть(ctx, имя)
        if беда:
            raise _Отказ("%s: %s\n" % (имя, беда))
        безопасно = вход.взять("-safe", умолчание="1") not in ("0", "-1")
        части = []
        for строка in текст.decode("utf-8", "replace").splitlines():
            с = строка.strip()
            if not с or с.startswith("#"):
                continue
            слово, _, остаток = с.partition(" ")
            if слово != "file":
                continue
            путь = _без_кавычек(остаток.strip())
            if безопасно and (путь.startswith("/") or ".." in путь.split("/") or
                              any(not (ч.isalnum() or ч in "_-.") for ч in путь.replace("/", ""))):
                raise _Отказ("[concat @ 0x55d0c1e3a2c0] Unsafe file name '%s'\n%s: Operation "
                             "not permitted\n" % (путь, имя))
            if not путь.startswith("/"):
                папка = posixpath.dirname(имя)
                путь = posixpath.join(папка, путь) if папка else путь
            try:
                часть, беда = await _разобрать_вход(ctx, путь)
            except (_БитыйВход, _НетВозможности):
                raise _Отказ("[concat @ 0x55d0c1e3a2c0] Impossible to open '%s'\n%s: Invalid "
                             "data found when processing input\n" % (путь, имя))
            if беда:
                raise _Отказ("[concat @ 0x55d0c1e3a2c0] Impossible to open '%s'\n%s: %s\n"
                             % (путь, имя, беда))
            части.append(часть)
        if not части:
            raise _Отказ("%s: Invalid data found when processing input\n" % имя)
        ф = _Файл(имя, "склейка")
        ф.контейнер = "concat"
        ф.части = части
        ф.дорожки = list(части[0].дорожки)
        ф.длительность = None
        ф.битрейт = None
        return ф
    шаблон = вход.взять("-pattern_type") == "glob"
    по_номеру = (формат in (None, "image2")) and _имя_по_шаблону(имя, 1) is not None
    if шаблон or (формат == "image2" and any(с in имя for с in "*?[")):
        имена = await _по_шаблону(ctx, имя)
        if not имена:
            raise _Отказ("%s: No such file or directory\n" % имя)
        return await _последовательность(ctx, вход, имя, имена)
    if по_номеру:
        старт = int(вход.взять("-start_number", умолчание="-1"))
        имена = []
        начала = [старт] if старт >= 0 else range(0, 5)
        for н0 in начала:
            н = н0
            while True:
                и = _имя_по_шаблону(имя, н)
                if not await _есть(ctx, и):
                    break
                имена.append(и)
                н += 1
            if имена:
                break
        if not имена:
            raise _Отказ("[image2 @ 0x55d0c1e3a2c0] Could find no file with path '%s' and "
                         "index in the range 0-4\n%s: No such file or directory\n" % (имя, имя))
        return await _последовательность(ctx, вход, имя, имена)
    try:
        ф, беда = await _разобрать_вход(ctx, имя)
    except (_БитыйВход, _НетВозможности):
        raise _Отказ("%s: Invalid data found when processing input\n" % имя)
    if беда:
        raise _Отказ("%s: %s\n" % (имя, беда))
    return ф


async def _подгрузить_звук(файлы, границы, ход):
    """Звуковые входы окнами: декодировать ровно те отрезки, что возьмёт выход."""
    for ф in файлы:
        if ф.вид == "склейка":
            # части склейки берутся целиком (`_звук_входа(часть, None, None)`)
            await _подгрузить_звук(ф.части, lambda _: (None, None), ход)
            continue
        if ф.вид != "звук" or ф.звук_готовый is not None:
            continue
        ключ = границы(ф)
        if ключ in ф.отрезки:
            continue
        try:
            ф.отрезки[ключ] = await _звук_файла(ф, *ключ, ход=ход)
        except (_БитыйВход, _НетВозможности):
            raise _Отказ("%s: Invalid data found when processing input\n" % ф.имя)


async def _последовательность(ctx, вход, шаблон, имена):
    частота = _частота_выражением(вход.взять("-framerate", "-r", умолчание="25"))
    кадры = []
    for i, имя in enumerate(имена):
        данные, беда = await _прочесть(ctx, имя)
        if беда:
            raise _Отказ("%s: %s\n" % (имя, беда))
        try:
            ш, в, bgr = _картинку_в_bgr(данные)
        except _БитыйВход:
            raise _Отказ("%s: Invalid data found when processing input\n" % шаблон)
        кадры.append((ш, в, bgr))
    ф = _Файл(шаблон, "картинки")
    ф.контейнер = "image2"
    ф.кадры_готовые = кадры
    ф.частота_кадров = частота
    ф.длительность = len(кадры) / частота
    кодек, _ = _вид_картинки(данные)
    ф.дорожки.append(_Дорожка("video", кодек or "png", ширина=кадры[0][0], высота=кадры[0][1],
                              fps=частота, sar=1, пиксели="rgb24", шкала=частота))
    return ф


def _кадры_входа(ф, начало, конец, дорожка=0):
    """Поток кадров входа от `начало` до `конец` (секунды входа). → (поток, частота)."""
    if ф.вид == "видео":
        д = ф.дорожки_вида("video")
        if дорожка >= len(д) or not д[дорожка].поддержано:
            return iter(()), None
        return _кадры_видео(ф.данные, начало or 0.0, конец, дорожка), float(д[дорожка].fps or 25)
    if ф.вид == "картинка":
        ш, в, bgr = ф.кадры_готовые[0]
        return iter([_Кадр(0.0, ш, в, bgr)]), 25.0
    if ф.вид == "картинки":
        ч = ф.частота_кадров
        поток = (_Кадр(i / ч, ш, в, bgr) for i, (ш, в, bgr) in enumerate(ф.кадры_готовые)
                 if i / ч >= (начало or 0.0) - 1e-9 and (конец is None or i / ч < конец - 1e-9))
        return поток, ч
    if ф.вид == "склейка":
        def все():
            сдвиг = 0.0
            for часть in ф.части:
                поток, ч = _кадры_входа(часть, None, None, дорожка)
                последний = None
                for к in поток:
                    t = к.t + сдвиг
                    if (начало is None or t >= начало - 1e-9) and (конец is None or t < конец):
                        yield _Кадр(t, к.w, к.h, к.bgr)
                    последний = к
                длина = часть.длительность or ((последний.t + 1.0 / (ч or 25)) if последний else 0)
                сдвиг += длина
        первая = ф.части[0].дорожки_вида("video")
        return все(), float(первая[0].fps or 25) if первая and первая[0].fps else 25.0
    return iter(()), None


def _звук_входа(ф, начало, конец, дорожка=0):
    """Sound входа на отрезке; None — звука нет."""
    if ф.вид == "видео":
        if дорожка >= len(ф.дорожки_вида("audio")):
            return None
        return _звук_видео(ф.данные, начало, конец, дорожка)
    if ф.вид in ("звук", "синтез"):
        if ф.звук_готовый is None:
            # звук окнами: отрезок подгружен заранее (`_подгрузить_звук`)
            return ф.отрезки[(начало, конец)]
        return _срез(ф.звук_готовый, начало, конец)
    if ф.вид == "склейка":
        звуки = [_звук_входа(ч, None, None, дорожка) for ч in ф.части]
        звуки = [з for з in звуки if з is not None]
        if not звуки:
            return None
        return _срез(_склеить(звуки), начало, конец)
    return None


# ═════════════════════════ ffmpeg: команда ═════════════════════════

_СПРАВКА_FFMPEG = (
    "Hyper fast Audio and Video encoder\n"
    "usage: ffmpeg [options] [[infile options] -i infile]... {[outfile options] outfile}...\n\n"
    "Use -h to get full help or, even better, run 'man ffmpeg'\n")

_ПОЛНАЯ_СПРАВКА = (
    "Hyper fast Audio and Video encoder\n"
    "usage: ffmpeg [options] [[infile options] -i infile]... {[outfile options] outfile}...\n\n"
    "Getting help:\n"
    "    -h      -- print basic options\n"
    "    -h long -- print more options\n"
    "    -h full -- print all options (including all format and codec specific options, very long)\n"
    "    -h type=name -- print all options for the named decoder/encoder/demuxer/muxer/filter/bsf/protocol\n"
    "    See man ffmpeg for detailed description of the options.\n\n"
    "Print help / information / capabilities:\n"
    "-L                  show license\n"
    "-h topic            show help\n"
    "-version            show version\n"
    "-formats            show available formats\n"
    "-muxers             show available muxers\n"
    "-demuxers           show available demuxers\n"
    "-encoders           show available encoders\n"
    "-decoders           show available decoders\n"
    "-filters            show available filters\n\n"
    "Global options (affect whole program instead of just one file):\n"
    "-loglevel loglevel  set logging level\n"
    "-v loglevel         set logging level\n"
    "-y                  overwrite output files\n"
    "-n                  never overwrite output files\n"
    "-stats              print progress report during encoding\n\n"
    "Per-file main options:\n"
    "-f fmt              force format\n"
    "-c codec            codec name\n"
    "-codec codec        codec name\n"
    "-t duration         record or transcode \"duration\" seconds of audio/video\n"
    "-to time_stop       record or transcode stop time\n"
    "-ss time_off        set the start time offset\n"
    "-frames number      set the number of frames to output\n"
    "-filter filter_graph  set stream filtergraph\n\n"
    "Video options:\n"
    "-vframes number     set the number of video frames to output\n"
    "-r rate             set frame rate (Hz value, fraction or abbreviation)\n"
    "-s size             set frame size (WxH or abbreviation)\n"
    "-vn                 disable video\n"
    "-vcodec codec       force video codec ('copy' to copy stream)\n"
    "-vf filter_graph    set video filters\n\n"
    "Audio options:\n"
    "-aframes number     set the number of audio frames to output\n"
    "-aq quality         set audio quality (codec-specific)\n"
    "-ar rate            set audio sampling rate (in Hz)\n"
    "-ac channels        set number of audio channels\n"
    "-an                 disable audio\n"
    "-acodec codec       force audio codec ('copy' to copy stream)\n"
    "-af filter_graph    set audio filters\n\n"
    "Sound as text: -af showspectrumtext[=options] out.txt (or - for standard output) writes "
    "an ASCII spectrogram readable without a picture; ffmpeg -h filter=showspectrumtext lists "
    "its options.\n\n")


def _флаги_ffmpeg():
    флаги = []
    for ф in sorted(_БЕЗ_ЗНАЧЕНИЯ):
        флаги.append(Flag(ф, param="f_" + ф[1:].replace(":", "_").replace("-", "_"),
                          repeatable=True))
    for ф in sorted(_СО_ЗНАЧЕНИЕМ):
        флаги.append(Flag(ф, param="f_" + ф[1:].replace(":", "_").replace("-", "_"),
                          takes_value=True, repeatable=True))
    return флаги


@command(
    "ffmpeg",
    description="Convert audio and video: cut, extract sound, save frames as PNG/JPEG, make "
                "GIFs, change sample rate and channels, filter with -vf/-af/-filter_complex. "
                "Sound as readable text: -af showspectrumtext out.txt (or -), options in "
                "ffmpeg -h filter=showspectrumtext. Options go before the file they apply to, "
                "as in ffmpeg. Video and audio files of any size are read piece by piece; "
                "pictures, image sequences and -f concat lists are loaded whole, up to the "
                "shell's whole-file limit (64 MiB by default).",
    result_codes=(0, 1),
    flags=_флаги_ffmpeg(),
)
class Ffmpeg(_Файлы):
    _команда = "ffmpeg"

    @main
    async def run(self, ctx, *words, **_):
        # тело — в своём потоке: либы читают файл окнами синхронно (см. _в_потоке)
        return await _в_потоке(ctx, self._тело, *words)

    async def _тело(self, ctx, *words):
        слова = _слова(ctx)
        уровень = 32
        for i, с in enumerate(слова[:-1]):
            if с in ("-v", "-loglevel"):
                у = _уровень(слова[i + 1])
                if у is not None:
                    уровень = у
        журнал = _Журнал(ctx, уровень)
        шапка = "-hide_banner" not in слова
        if "-version" in слова:
            ctx.write(_шапка_ffmpeg("ffmpeg", ""))
            return 0
        if шапка:
            журнал.инфо(_шапка_ffmpeg("ffmpeg"))
        if not слова:
            ctx.write_error(_СПРАВКА_FFMPEG)
            return 1
        if any(с in слова for с in ("-h", "-help")):
            i = слова.index("-h" if "-h" in слова else "-help")
            тема = слова[i + 1] if i + 1 < len(слова) else ""
            if тема.startswith("filter="):
                справка = _справка_фильтра(тема[7:])
                if справка is None:
                    ctx.write_error("Unknown filter '%s'.\n" % тема[7:])
                    return 1
                ctx.write(справка)
                return 0
            ctx.write(_ПОЛНАЯ_СПРАВКА)
            return 0
        for вопрос, ответ in (("-encoders", _список_кодеров), ("-formats", _список_форматов),
                              ("-muxers", _список_форматов), ("-filters", _список_фильтров)):
            if вопрос in слова:
                ctx.write(ответ())
                return 0
        try:
            return await self._работа(ctx, слова, журнал)
        except _Отказ as о:
            журнал.ошибка(о.текст)
            return о.код

    async def _работа(self, ctx, слова, журнал):
        глобальные, входы, выходы, хвост = _разобрать_строку_ffmpeg(слова)
        перезапись = any(о == "-y" for о, _ in глобальные)
        не_писать = any(о == "-n" for о, _ in глобальные)
        граф_текст = None
        for о, з in глобальные:
            if о in ("-filter_complex", "-lavfi"):
                граф_текст = з
        if not выходы:
            if хвост:
                журнал.предупреждение("Trailing option(s) found in the command: may be ignored.\n")
            raise _Отказ("At least one output file must be specified\n")
        граф = None if граф_текст is None else _план_фильтров(граф_текст, ФИЛЬТРЫ_ВИДЕО | ФИЛЬТРЫ_ЗВУКА,
                                                              сложный=True)
        планы = [(
            _план_фильтров(выход.взять("-vf", "-filter:v", "-filter"), ФИЛЬТРЫ_ВИДЕО),
            _план_фильтров(выход.взять("-af", "-filter:a"), ФИЛЬТРЫ_ЗВУКА - _ТОЛЬКО_СЛОЖНЫЕ),
        ) for выход in выходы]
        файлы = []
        for н, вход in enumerate(входы):
            ф = await _открыть_вход(ctx, вход, журнал)
            ф.строка = вход
            файлы.append(ф)
            журнал.инфо(_описание_входа(н, ф))
        for н, (выход, план) in enumerate(zip(выходы, планы)):
            код = await self._выход(ctx, н, выход, файлы, граф, план, перезапись, не_писать, журнал)
            if код:
                return код
        return 0

    async def _выход(self, ctx, номер, выход, файлы, граф, план, перезапись, не_писать, журнал):
        имя = выход.имя
        аудиограф = граф if граф is not None else план[1]
        текстовый = any(ф.имя == "showspectrumtext" for цепочка in аудиограф for ф in цепочка)
        if текстовый and (имя.lower().endswith(".txt") or имя == "-") and \
                выход.взять("-f") in (None, "data", "spectrumtext"):
            вид, кодек = "text", None
        else:
            вид, кодек = _вид_выхода(имя, выход.взять("-f"))
        # кодеры
        кодер_в = выход.взять("-c:v", "-vcodec", "-codec:v", "-c", "-codec")
        кодер_з = выход.взять("-c:a", "-acodec", "-codec:a", "-c", "-codec")
        for к in (кодер_в, кодер_з):
            if к is not None and к not in _КОДЕРЫ:
                raise _Отказ("Unknown encoder '%s'\n" % к)
        if вид == "image" and кодек in _КАРТИНКИ_БЕЗ_КОДЕРА:
            raise _Отказ("Automatic encoder selection failed for output stream #%d:0. Default "
                         "encoder for format image2 (codec %s) is probably disabled. Please "
                         "choose an encoder manually.\nError selecting an encoder for stream "
                         "%d:0\n" % (номер, кодек, номер))
        # перезапись
        if вид != "null" and имя != "-" and await _есть(ctx, имя) and \
                _имя_по_шаблону(имя, 1) is None:
            if не_писать:
                raise _Отказ("File '%s' already exists. Exiting.\n" % имя)
            if not перезапись:
                ctx.write_error("File '%s' already exists. Overwrite? [y/N] " % имя)
                raise _Отказ("Not overwriting - exiting\n")
        хочет_видео = вид in ("image", "gif", "null") and not выход.есть("-vn")
        хочет_звук = вид in ("wav", "mp3", "null", "text") and not выход.есть("-an")
        # отрезок времени
        def границы(ф):
            вх = ф.строка
            si = _время_ffmpeg(вх.взять("-ss", умолчание="0")) or 0.0
            ti = вх.взять("-t")
            toi = вх.взять("-to")
            конец = None
            if toi is not None:
                конец = _время_ffmpeg(toi)
            if ti is not None:
                к = si + (_время_ffmpeg(ti) or 0.0)
                конец = к if конец is None else min(конец, к)
            so = _время_ffmpeg(выход.взять("-ss", умолчание="0")) or 0.0
            to_ = выход.взять("-t")
            too = выход.взять("-to")
            начало = si + so
            if too is not None:
                к = si + (_время_ffmpeg(too) or 0.0)
                конец = к if конец is None else min(конец, к)
            if to_ is not None:
                к = начало + (_время_ffmpeg(to_) or 0.0)
                конец = к if конец is None else min(конец, к)
            return начало, конец

        # Звуковые файлы (окнами): отрезок выхода декодируется заранее — дальше код синхронный.
        if хочет_звук or граф is not None:
            await _подгрузить_звук(файлы, границы, ctx.ход)
        ctx.ход("process")
        потоки = await self._потоки(выход, файлы, граф, план, хочет_видео, хочет_звук, границы)
        if not потоки:
            raise _Отказ("Output file #%d does not contain any stream\n" % номер)
        if "t" in потоки and вид != "text":
            raise _Отказ("Filter showspectrumtext gives text: write it to a .txt file or to "
                         "'-' (standard output)\nError initializing complex filters.\n"
                         "Invalid argument\n")
        if вид == "text":
            if "t" not in потоки:
                raise _Отказ("[NULL @ 0x55d0c1e3a2c0] Unable to find a suitable output format "
                             "for '%s'\n%s: Invalid argument\n" % (имя, имя))
            return await self._записать_текст(ctx, номер, выход, потоки["t"], журнал)
        return await self._записать(ctx, номер, выход, вид, кодек, кодер_з, потоки, файлы,
                                    журнал)

    async def _потоки(self, выход, файлы, граф, план, хочет_видео, хочет_звук, границы):
        """Что идёт в выход: {'v': (поток кадров, частота, откуда, фильтр-описание),
        'a': (Sound, откуда)}."""
        итог = {}
        карты = [з for о, з in выход.опции if о == "-map"]
        if граф is not None:
            return self._граф(граф, файлы, границы, выход, хочет_видео, хочет_звук)

        def найти(вид):
            for н, ф in enumerate(файлы):
                if ф.дорожки_вида(вид) and not (вид == "video" and ф.вид == "звук"):
                    return н, ф, 0
            return None

        выбранные = {}
        for к in карты:
            for вид, исходник in _потоки_по_метке(к, файлы).items():
                if вид in выбранные and выбранные[вид] != исходник:
                    raise _Отказ("This output supports one %s stream; choose a single -map\n" % вид)
                выбранные[вид] = исходник
        if хочет_видео:
            найдено = выбранные.get("video") if выбранные else найти("video")
            if найдено:
                _, ф, дорожка = найдено
                начало, конец = границы(ф)
                поток, частота = _кадры_входа(ф, начало, конец, дорожка)
                поток = self._с_нуля(поток, начало if ф.вид != "картинка" else 0.0)
                фильтр = выход.взять("-vf", "-filter:v", "-filter")
                if фильтр:
                    поток, частота = self._цепочка_видео(поток, частота, план[0])
                итог["v"] = (поток, частота, найдено, фильтр)
        if хочет_звук:
            найдено = выбранные.get("audio") if выбранные else найти("audio")
            if найдено:
                _, ф, дорожка = найдено
                начало, конец = границы(ф)
                звук = _звук_входа(ф, начало, конец, дорожка)
                if звук is not None:
                    фильтр = выход.взять("-af", "-filter:a")
                    if фильтр:
                        звук = self._цепочка_звука(звук, план[1])
                    if isinstance(звук, _Текст):
                        итог["t"] = (звук, найдено, фильтр)
                    else:
                        итог["a"] = (звук, найдено, фильтр)
                elif выбранные:
                    raise _Отказ("Could not decode the selected audio stream\n")
        return итог

    @staticmethod
    def _с_нуля(поток, сдвиг):
        for к in поток:
            yield _Кадр(max(0.0, к.t - сдвиг), к.w, к.h, к.bgr)

    @staticmethod
    def _цепочка_видео(поток, частота, граф):
        for цепочка in граф:
            for ф in цепочка:
                поток, частота = _видеофильтр(поток, ф, частота)
                if ф.имя == "palettegen":
                    поток = Ffmpeg._палитра(поток)
        return поток, частота

    @staticmethod
    def _цепочка_звука(звук, граф):
        for цепочка in граф:
            for ф in цепочка:
                if ф.имя == "showspectrumtext":
                    return _текст_ffmpeg(звук, ф)
                try:
                    звук = _звукофильтр(звук, ф)
                except _ПлохойФильтр as error:
                    raise _Отказ("[Parsed_%s_0] Invalid argument\nConversion failed!\n" % ф.имя) from error
        return звук

    @staticmethod
    def _палитра(поток):
        """palettegen: 16×16 картинка палитры — медианным сечением microimg по всем кадрам."""
        кадры = list(поток)
        if not кадры:
            return iter(())
        данные = _gif(кадры, 100)
        цвета = _палитра_gif(данные)[:256]
        цвета += [(0, 0, 0)] * (256 - len(цвета))
        bgr = b"".join(bytes((b, g, r)) for r, g, b in цвета)
        return iter([_Кадр(0.0, 16, 16, bgr)])

    def _граф(self, граф, файлы, границы, выход, хочет_видео, хочет_звук):
        """-filter_complex: цепочки с метками. Неподписанный последний выход — в файл."""
        метки = {}

        def вход_по_метке(метка, тип_по_умолчанию):
            if метка in метки:
                return метки.pop(метка)
            найденные = _потоки_по_метке(метка, файлы, _ВИДЫ_ПОТОКОВ[тип_по_умолчанию])
            if not найденные:
                raise _Отказ("Stream specifier '%s' in filtergraph matches no streams\n" % метка)
            вид, (_, ф, дорожка) = next(iter(найденные.items()))
            начало, конец = границы(ф)
            if вид == "audio":
                звук = _звук_входа(ф, начало, конец, дорожка)
                if звук is None:
                    raise _Отказ("Stream specifier '%s' in filtergraph description matches no "
                                 "streams.\n" % метка)
                return ("a", звук)
            поток, ч = _кадры_входа(ф, начало, конец, дорожка)
            return ("v", self._с_нуля(поток, начало), ч)

        последний = None
        for цепочка in граф:
            текущее = []
            for i, ф in enumerate(цепочка):
                тип_ф = "a" if ф.имя in ФИЛЬТРЫ_ЗВУКА and ф.имя not in ("concat", "split") else "v"
                входы = [вход_по_метке(м, тип_ф) for м in ф.входы]
                if not входы:
                    входы = текущее or [вход_по_метке("0", тип_ф)]
                текущее = self._узел(ф, входы)
                if ф.выходы:
                    for метка, поток in zip(ф.выходы, текущее):
                        метки[метка] = поток
                    текущее = []
            if текущее:
                последний = текущее
        if последний is None:
            последний = list(метки.values())
        итог = {}
        for поток in последний:
            if поток[0] == "v" and хочет_видео and "v" not in итог:
                итог["v"] = (поток[1], поток[2], None, "complex")
            elif поток[0] == "a" and хочет_звук and "a" not in итог:
                итог["a"] = (поток[1], None, "complex")
            elif поток[0] == "t" and "t" not in итог:
                итог["t"] = (поток[1], None, "complex")
        return итог

    def _узел(self, ф, входы):
        и = ф.имя
        if и == "concat":
            n = int(ф.арг(("n",), 0, "2"))
            v = int(ф.арг(("v",), 1, "1"))
            a = int(ф.арг(("a",), 2, "0"))
            if len(входы) != n * (v + a):
                raise _Отказ("[Parsed_concat_0 @ 0x55d0c1e41a80] Input link parameters do not "
                             "match\nError initializing complex filters.\nInvalid argument\n")
            итог = []
            if v:
                видео = [входы[k * (v + a)] for k in range(n)]

                def склейка_кадров():
                    сдвиг = 0.0
                    for вход in видео:
                        последний = None
                        for к in вход[1]:
                            yield _Кадр(к.t + сдвиг, к.w, к.h, к.bgr)
                            последний = к
                        if последний is not None:
                            сдвиг += последний.t + 1.0 / (вход[2] or 25)
                итог.append(("v", склейка_кадров(), видео[0][2]))
            if a:
                звуки = [входы[k * (v + a) + v][1] for k in range(n)]
                итог.append(("a", _склеить(звуки)))
            return итог
        if и == "amix":
            return [("a", _смешать([в[1] for в in входы]))]
        if и in ("showspectrumpic", "showwavespic"):
            return [("v", iter([_картинка_звука(входы[0][1], ф)]), 1.0)]
        if и == "showspectrumtext":
            try:
                return [("t", _текст_ffmpeg(входы[0][1], ф))]
            except _ПлохойТекст as e:
                raise _Отказ("[Parsed_showspectrumtext_0 @ 0x55d0c1e41a80] %s\nError "
                             "initializing complex filters.\nInvalid argument\n" % e)
        if и in ("split", "asplit"):
            сколько = int(ф.арг(("outputs",), 0, "2"))
            if входы[0][0] == "a":
                return [входы[0]] * сколько
            кадры = list(входы[0][1])
            return [("v", iter(list(кадры)), входы[0][2]) for _ in range(сколько)]
        if и == "paletteuse":
            # палитру берёт кодер GIF (то же медианное сечение по тем же кадрам)
            return [входы[0]]
        вход = входы[0]
        if вход[0] == "a":
            if и not in ФИЛЬТРЫ_ЗВУКА:
                raise _Отказ("Media type mismatch between the '%s' filter output pad 0 and the "
                             "output pad 0 of the previous filter\nError initializing complex "
                             "filters.\nInvalid argument\n" % и)
            try:
                return [("a", _звукофильтр(вход[1], ф))]
            except _ПлохойФильтр:
                raise _Отказ("Error initializing complex filters.\nInvalid argument\n")
        поток, ч = _видеофильтр(вход[1], ф, вход[2])
        if и == "palettegen":
            поток = self._палитра(поток)
        return [("v", поток, ч)]

    async def _записать(self, ctx, номер, выход, вид, кодек, кодер_з, потоки, файлы, журнал):
        # Stream mapping
        строки = ["Stream mapping:"]
        for тип in ("v", "a"):
            if тип not in потоки:
                continue
            откуда = потоки[тип][-2]
            if тип == "v":
                цель = {"image": кодек, "gif": "gif", "null": "wrapped_avframe"}[вид]
                if откуда is None:
                    строки.append("  filter -> Stream #%d:0 (%s)" % (номер, цель))
                else:
                    н, индекс, исх = _исходный_поток(откуда, "video")
                    строки.append("  Stream #%d:%d -> #%d:%d (%s (native) -> %s (native))"
                                  % (н, индекс, номер, 0, исх, цель))
            else:
                if вид == "mp3":
                    цель = "mp3 (libmp3lame)"
                elif вид == "null":
                    цель = "pcm_s16le (native)"
                else:
                    цель = "%s (native)" % self._кодек_wav(кодер_з)
                выходной_индекс = 1 if "v" in потоки else 0
                if откуда is None:
                    строки.append("  filter -> Stream #%d:%d (%s)" % (номер, выходной_индекс, цель))
                else:
                    н, индекс, исх = _исходный_поток(откуда, "audio")
                    строки.append("  Stream #%d:%d -> #%d:%d (%s (native) -> %s)"
                                  % (н, индекс, номер, выходной_индекс, исх, цель))
        журнал.инфо("\n".join(строки) + "\n")
        if not any(о == "-nostdin" for о, _ in []) and "-nostdin" not in _слова(ctx):
            журнал.инфо("Press [q] to stop, [?] for help\n")
        if вид in ("image", "gif") or (вид == "null" and "v" in потоки):
            return await self._записать_кадры(ctx, номер, выход, вид, кодек, потоки, журнал)
        return await self._записать_звук(ctx, номер, выход, вид, кодер_з, потоки, журнал)

    @staticmethod
    def _кодек_wav(кодер):
        return кодер if кодер and кодер.startswith("pcm_") else "pcm_s16le"

    async def _записать_кадры(self, ctx, номер, выход, вид, кодек, потоки, журнал):
        поток, частота, откуда, фильтр = потоки["v"]
        предел = выход.взять("-frames:v", "-vframes", "-frames")
        предел = int(предел) if предел is not None else None
        r = выход.взять("-r")
        if r is not None:
            частота_вх = частота
            частота = _частота_выражением(r)
            поток = _fps(поток, частота, 0.0, частота_вх)
        размер = выход.взять("-s")
        if размер:
            ш, _, в = размер.partition("x")
            поток = _scale(поток, _Фильтр("scale", [ш, в], {}, ""))
        частота = частота or 25.0
        качество = выход.взять("-q:v", "-qscale:v", "-qscale", "-q")
        jpeg_q = None
        if качество is not None:
            q = max(1.0, min(31.0, float(качество)))
            jpeg_q = int(round(100 - (q - 1) * 3))
        обновлять = выход.взять("-update", умолчание="0") not in ("0", "false")
        старт = int(выход.взять("-start_number", умолчание="1"))
        имя = выход.имя
        шаблон = _имя_по_шаблону(имя, старт) is not None
        всего, байт, записи, гиф = 0, 0, [], []
        ошибка_шаблона = False
        первый = None
        try:
            for к in поток:
                if предел is not None and всего >= предел:
                    break
                if первый is None:
                    первый = к
                    журнал.инфо(self._описание_выхода(номер, имя, вид, кодек, к, частота))
                всего += 1
                ctx.ход("frames", всего)
                if вид == "gif":
                    гиф.append(к)
                    continue
                if вид == "null":
                    continue
                данные = _png(к) if кодек == "png" else _jpeg(к, jpeg_q)
                if шаблон:
                    записи.append((_имя_по_шаблону(имя, старт + всего - 1), данные))
                elif всего == 1 or обновлять:
                    записи = [(имя, данные)]
                else:
                    ошибка_шаблона = True
                    break
                байт += len(данные)
                if шаблон and len(записи) >= 32:
                    await self._сдать(ctx, записи)
                    записи = []
        except _ПлохойФильтр as e:
            raise _Отказ("[Parsed_%s_0 @ 0x55d0c1e41a80] Invalid argument\nError "
                         "reinitializing filters!\nConversion failed!\n" % e.args[0])
        except _БитыйВход:
            raise _Отказ("Error while decoding stream #0:0: Invalid data found when processing "
                         "input\nConversion failed!\n")
        if первый is None:
            журнал.инфо(self._описание_выхода(номер, имя, вид, кодек, None, частота))
            журнал.инфо("video:0kB audio:0kB subtitle:0kB other streams:0kB global "
                        "headers:0kB muxing overhead: unknown\n")
            журнал.предупреждение("Output file is empty, nothing was encoded (check -ss / -t / "
                                  "-frames parameters if used)\n")
            return 0
        if вид == "gif":
            данные = _gif(гиф, 1000.0 / частота)
            байт = len(данные)
            записи = [(имя, данные)]
        if вид != "null":
            await self._сдать(ctx, записи)
        последний_t = (всего - 1) / частота if всего else 0.0
        if ошибка_шаблона:
            журнал.ошибка("[image2 @ 0x55d0c1e3a2c0] Could not get frame filename number 2 from "
                          "pattern '%s'. Use '-frames:v 1' for a single image, or '-update' "
                          "option, or use a pattern such as %%03d within the filename.\n"
                          "av_interleaved_write_frame(): Invalid argument\n" % имя)
        журнал.инфо("frame=%5d fps=0.0 q=-0.0 Lsize=%s time=%s bitrate=%s speed=N/A    \n" % (
            всего, "N/A" if вид != "gif" else "%8s" % _кбайт(байт), _чч_мм_сс(последний_t),
            "N/A" if вид != "gif" or not последний_t else
            "%6.1fkbits/s" % (байт * 8 / 1000.0 / последний_t)))
        журнал.инфо("video:%s audio:0kB subtitle:0kB other streams:0kB global headers:0kB "
                    "muxing overhead: %s\n" % (_кбайт(байт), "unknown" if вид != "gif"
                                               else "0.000000%"))
        if ошибка_шаблона:
            журнал.ошибка("Conversion failed!\n")
            return 1
        return 0

    async def _записать_текст(self, ctx, номер, выход, поток, журнал):
        """Текстовая спектрограмма: в .txt или в stdout ('-')."""
        текст, откуда, _ = поток
        имя = выход.имя
        журнал.инфо("Stream mapping:\n")
        if откуда is not None:
            н, индекс, исх = _исходный_поток(откуда, "audio")
            журнал.инфо("  Stream #%d:%d (%s) -> showspectrumtext\n" % (н, индекс, исх))
        журнал.инфо("  showspectrumtext -> Stream #%d:0 (text)\n" % номер)
        if "-nostdin" not in _слова(ctx):
            журнал.инфо("Press [q] to stop, [?] for help\n")
        журнал.инфо("Output #%d, spectrumtext, to '%s':\n  Metadata:\n    encoder         : %s\n"
                    "  Stream #%d:0: Data: text (ASCII spectrogram)\n"
                    % (номер, имя if имя != "-" else "pipe:", LAVF, номер))
        данные = текст.encode("utf-8")
        if имя == "-":
            ctx.write(данные)
        else:
            беда = await _записать(ctx, имя, данные)
            if беда:
                raise _Отказ("%s: %s\n" % (имя, беда))
        журнал.инфо("size=%8s time=N/A bitrate=N/A speed=N/A    \nvideo:0kB audio:0kB "
                    "subtitle:0kB other streams:%s global headers:0kB muxing overhead: "
                    "0.000000%%\n" % (_кбайт(len(данные)), _кбайт(len(данные))))
        return 0

    async def _сдать(self, ctx, записи):
        if not записи:
            return
        ответы = await ctx.channel.call("write", [{"path": и, "bytes": д} for и, д in записи])
        for (и, _), беда in zip(записи, ответы):
            if беда:
                raise _Отказ("%s: %s\n" % (и, беда))

    @staticmethod
    def _описание_выхода(номер, имя, вид, кодек, кадр, частота):
        контейнер = {"image": "image2", "gif": "gif", "null": "null"}[вид]
        строки = ["Output #%d, %s, to '%s':" % (номер, контейнер, имя), "  Metadata:",
                  "    encoder         : " + LAVF]
        if кадр is not None:
            sar, dar = _сжатие_дробью(кадр.w, кадр.h, 1)
            f = _fps_текст(частота)
            if вид == "gif":
                пиксели, enc = "bgr8", "gif"
            elif вид == "null":
                пиксели, enc = "yuv420p", "wrapped_avframe"
            elif кодек == "png":
                пиксели, enc = "rgb24", "png"
            else:
                пиксели, enc = "yuvj420p(pc, progressive)", "mjpeg"
            tbn = "100" if вид == "gif" else f
            строки.append("  Stream #%d:0: Video: %s, %s, %dx%d [SAR %s DAR %s], q=2-31, 200 kb/s, "
                          "%s fps, %s tbn" % (номер, enc, пиксели, кадр.w, кадр.h, sar, dar, f, tbn))
            строки.append("    Metadata:")
            строки.append("      encoder         : %s %s" % (LAVC, enc))
        return "\n".join(строки) + "\n"

    async def _записать_звук(self, ctx, номер, выход, вид, кодер_з, потоки, журнал):
        звук, откуда, _ = потоки["a"]
        ctx.ход("process")
        ac = выход.взять("-ac")
        ar = выход.взять("-ar")
        try:
            if ac is not None:
                звук = _к_каналам(звук, max(1, int(ac)))
            if ar is not None:
                звук = _к_частоте(звук, int(float(ar.lower().replace("k", "e3"))))
        except ValueError:
            raise _Отказ("Invalid value for -ac/-ar\n")
        имя = выход.имя
        каналов, частота = звук.track_count, _частота(звук)
        if вид == "mp3":
            битрейт = выход.взять("-b:a", "-ab", "-b")
            vbr = выход.взять("-q:a", "-qscale:a", "-aq")
            кбит = None
            if битрейт:
                кбит = int(float(битрейт.lower().rstrip("k")) / (1000 if битрейт[-1].isdigit()
                                                                and float(битрейт) > 1000 else 1))
            if частота not in MP3_ЧАСТОТЫ:
                частота = min(MP3_ЧАСТОТЫ, key=lambda x: (abs(x - частота), -x))
            if кбит:
                кбит = _ближайший_битрейт(кбит, частота)
            elif vbr is None:
                кбит = (128 if звук.track_count > 1 else 64) if частота == 44100 else 64
            строка = "  Stream #%d:0: Audio: mp3, %d Hz, %s, fltp%s" % (
                номер, частота, _раскладка(min(каналов, 2)), ", %d kb/s" % кбит if кбит else "")
            журнал.инфо("Output #%d, mp3, to '%s':\n  Metadata:\n    TSSE            : %s\n%s\n"
                        "    Metadata:\n      encoder         : %s libmp3lame\n"
                        % (номер, имя, LAVF, строка, LAVC))
            try:
                данные = _id3_lavf() + _кодировать_mp3(
                    звук, кбит, int(float(vbr)) if vbr is not None and not кбит else None)
            except _НетВозможности:
                raise _Отказ("[libmp3lame @ 0x55d0c1e41a80] Unsupported channel layout\nError "
                             "initializing output stream 0:0 -- Error while opening encoder for "
                             "output stream #0:0 - maybe incorrect parameters such as bit_rate, "
                             "rate, width or height\nConversion failed!\n")
        elif вид == "wav":
            кодер = self._кодек_wav(кодер_з)
            формат = {"pcm_s16le": "s16", "pcm_s24le": "s24", "pcm_s32le": "s32",
                      "pcm_f32le": "f32", "pcm_u8": "u8"}[кодер]
            биты = {"s16": 16, "s24": 24, "s32": 32, "f32": 32, "u8": 8}[формат]
            журнал.инфо("Output #%d, wav, to '%s':\n  Metadata:\n    ISFT            : %s\n"
                        "  Stream #%d:0: Audio: %s (%s), %d Hz, %s, %s, %d kb/s\n    Metadata:\n"
                        "      encoder         : %s %s\n" % (
                            номер, имя, LAVF, номер, кодер, _ТЕГИ_WAV[кодер], частота,
                            _раскладка(каналов), _ФОРМАТ_ЗВУКА[кодер],
                            частота * каналов * биты // 1000, LAVC, кодер))
            данные = _кодировать_wav(звук, формат, с_тегом=True)
        else:
            данные = b""
        if вид != "null":
            if имя == "-":
                ctx.write(данные)
            else:
                беда = await _записать(ctx, имя, данные)
                if беда:
                    raise _Отказ("%s: %s\n" % (имя, беда))
        длит = _длительность(звук)
        чистые = _отсчётов(звук) * каналов * 2
        if not _отсчётов(звук):
            журнал.инфо("size=%8s time=N/A bitrate=N/A speed=N/A    \nvideo:0kB audio:0kB "
                        "subtitle:0kB other streams:0kB global headers:0kB muxing overhead: "
                        "unknown\n" % _кбайт(len(данные)))
            журнал.предупреждение("Output file is empty, nothing was encoded (check -ss / -t / "
                                  "-frames parameters if used)\n")
            return 0
        журнал.инфо("size=%8s time=%s bitrate=%6.1fkbits/s speed=N/A    \n" % (
            _кбайт(len(данные)), _чч_мм_сс(длит), len(данные) * 8 / 1000.0 / max(длит, 1e-9)))
        накладные = (len(данные) - чистые) * 100.0 / чистые if чистые and вид == "wav" else 0.0
        журнал.инфо("video:0kB audio:%s subtitle:0kB other streams:0kB global headers:0kB "
                    "muxing overhead: %.6f%%\n" % (_кбайт(len(данные) if вид == "mp3" else чистые),
                                                  max(0.0, накладные)))
        return 0


class _Текст(str):
    """Текстовая спектрограмма — «поток» ffmpeg, который пишется в .txt или stdout."""


_СВОЙСТВА_ТЕКСТА = ("mode", "columns", "min_freq", "max_freq", "group", "db_step",
                    "chroma_step", "db_mode", "db_ceiling", "peaks", "peak_format", "musical",
                    "loudness", "balance", "onsets", "tempo", "title", "footer", "verbose",
                    "fence", "notes_summary")


class _ПлохойТекст(Exception):
    """Неверная ручка текстовой спектрограммы; текст — для вывода утилиты."""


def _текст_звука(звук, свойства, rows=None, row_ms=None, start_ms=None, end_ms=None,
                 channel=-1):
    """TextSpectrogram microaudio: свойства — ручки по именам либы."""
    ma = _ma()
    if not _отсчётов(звук):
        raise _ПлохойТекст("the sound is empty")
    вид = ma.TextSpectrogram()
    for имя, значение in свойства.items():
        setattr(вид, имя, значение)
    if channel >= звук.track_count:
        raise _ПлохойТекст("channel %d out of range (have %d)" % (channel, звук.track_count))
    кв = {"channel": channel}
    if rows is not None:
        кв["rows"] = rows
    if row_ms is not None:
        кв["row_ms"] = row_ms
    if start_ms is not None:
        кв["start_ms"] = start_ms
    if end_ms is not None:
        кв["end_ms"] = end_ms
    try:
        текст, _сведения = вид.render(звук, **кв)
    except ma.AudioError as e:
        raise _ПлохойТекст(str(e))
    return текст


def _да_нет(текст):
    т = str(текст).lower()
    if т in ("1", "true", "yes", "on", "y"):
        return True
    if т in ("0", "false", "no", "off", "n"):
        return False
    raise ValueError(текст)


_ОПЦИИ_ТЕКСТА_FFMPEG = (
    # (опция фильтра, свойство либы или ручка render, вид значения, описание)
    ("rows", "rows", "int", "number of rows (time slices); default 64"),
    ("row_ms", "row_ms", "float", "length of a row in milliseconds, instead of rows"),
    ("columns", "columns", "int", "number of frequency bands; default 32"),
    ("start", "min_freq", "float", "lowest frequency in Hz; default 65.41 (C2)"),
    ("stop", "max_freq", "float", "highest frequency in Hz; default 16744 (C10)"),
    ("group", "group", "int", "bands between '|' separators; default an octave, 0 = none"),
    ("mode", "mode", "str", "spectrum (bands) or chroma (12 pitch classes C..B)"),
    ("step", "db_step", "float", "dB per digit step; default 6 (3 in chroma mode)"),
    ("ceiling", "db_ceiling", "float", "fixed top level in dBFS (digit 9) instead of the "
                                       "loudest cell"),
    ("musical", "musical", "bool", "name notes (A4), octave ruler from C, tempo in BPM; "
                                   "default 0 = everything in Hz"),
    ("notes", "notes_summary", "bool", "add a list of the notes heard under the grid"),
    ("verbose", "verbose", "bool", "full header with band edges and dB levels"),
    ("peaks", "peaks", "int", "tones listed per row; 0 hides the column; default 3"),
    ("peak_format", "peak_format", "str", "tones as note, hz or both"),
    ("loudness", "loudness", "bool", "rms column; default 1"),
    ("balance", "balance", "bool", "left/right balance column for stereo; default 1"),
    ("onsets", "onsets", "bool", "onset column (* new tone, x hit); default 1"),
    ("tempo", "tempo", "bool", "tempo line in the header; default 1"),
    ("fence", "fence", "bool", "put the grid in a ```text block; default 1"),
    ("channel", "channel", "int", "one channel (0, 1, …); default -1 = all mixed"),
    ("title", "title", "str", "first line; '' removes it"),
    ("footer", "footer", "str", "last line; '' removes it"),
)


def _опции_текста_ffmpeg(ф):
    """Фильтр showspectrumtext: опции ffmpeg → ручки TextSpectrogram."""
    свойства, ручки = {}, {}
    известные = {о: (с, вид) for о, с, вид, _ in _ОПЦИИ_ТЕКСТА_FFMPEG}
    for ключ, значение in ф.имен.items():
        if ключ not in известные:
            raise _ПлохойТекст("Option '%s' not found" % ключ)
        свойство, вид = известные[ключ]
        try:
            v = {"int": int, "float": float, "bool": _да_нет, "str": str}[вид](значение)
        except ValueError:
            raise _ПлохойТекст("Unable to parse option value \"%s\" for '%s'" % (значение, ключ))
        if свойство in ("rows", "row_ms", "channel"):
            ручки[свойство] = v
        elif свойство == "db_ceiling":
            свойства["db_mode"] = "fixed"
            свойства["db_ceiling"] = v
        elif свойство == "db_step" and ф.имен.get("mode") == "chroma":
            свойства["chroma_step"] = v
        else:
            свойства[свойство] = v
    if ф.поз:
        try:
            ручки["rows"] = int(ф.поз[0])
        except ValueError:
            raise _ПлохойТекст("Unable to parse option value \"%s\" for 'rows'" % ф.поз[0])
    return свойства, ручки


def _текст_ffmpeg(звук, ф):
    свойства, ручки = _опции_текста_ffmpeg(ф)
    return _Текст(_текст_звука(звук, свойства, **ручки))


def _справка_фильтра(имя):
    if имя == "showspectrumtext":
        строки = ["Filter showspectrumtext",
                  "  Convert input audio to a text (ASCII) spectrogram: rows are moments, "
                  "columns frequency bands, digits loudness; on the right rms, balance, tones "
                  "and onsets, tempo in the header. Readable without a picture.",
                  "    Inputs:", "       #0: default (audio)", "    Outputs:",
                  "       #0: default (text: write it to a .txt file or to '-')",
                  "showspectrumtext AVOptions:"]
        for о, _, вид, описание in _ОПЦИИ_ТЕКСТА_FFMPEG:
            строки.append("   %-16s<%s>%s %s" % (о, вид, " " * (8 - len(вид)), описание))
        строки.append("")
        строки.append("Example: ffmpeg -i in.wav -af showspectrumtext=rows=40:musical=1 spec.txt")
        return "\n".join(строки) + "\n"
    if имя in ФИЛЬТРЫ_ВИДЕО | ФИЛЬТРЫ_ЗВУКА:
        return "Filter %s\n  (see the ffmpeg-filters manual)\n" % имя
    return None


def _картинка_звука(звук, ф):
    """showspectrumpic / showwavespic: картинка всего звука."""
    размер = ф.арг(("s", "size"), 0, "4096x2048" if ф.имя == "showspectrumpic" else "600x240")
    ш, _, в = размер.partition("x")
    try:
        ш, в = int(ш), int(в)
    except ValueError:
        raise _ПлохойФильтр(ф.имя)
    if ф.имя == "showspectrumpic":
        return _лист_спектра(звук, ш, в, "ffmpeg")
    return _волна(звук, ш, в)


def _список_кодеров():
    return ("Encoders:\n V..... = Video\n A..... = Audio\n S..... = Subtitle\n"
            " .F.... = Frame-level multithreading\n ..S... = Slice-level multithreading\n"
            " ...X.. = Codec is experimental\n ....B. = Supports draw_horiz_band\n"
            " .....D = Supports direct rendering method 1\n ------\n"
            " V....D gif                  GIF (Graphics Interchange Format)\n"
            " VFS... mjpeg                MJPEG (Motion JPEG)\n"
            " VF.... png                  PNG (Portable Network Graphics) image\n"
            " A....D pcm_f32le            PCM 32-bit floating point little-endian\n"
            " A....D pcm_s16le            PCM signed 16-bit little-endian\n"
            " A....D pcm_s24le            PCM signed 24-bit little-endian\n"
            " A....D pcm_s32le            PCM signed 32-bit little-endian\n"
            " A....D pcm_u8               PCM unsigned 8-bit\n"
            " A....D libmp3lame           libmp3lame MP3 (MPEG audio layer 3) (codec mp3)\n")


def _список_форматов():
    return ("File formats:\n D. = Demuxing supported\n .E = Muxing supported\n --\n"
            " D  aac             raw ADTS AAC (Advanced Audio Coding)\n"
            " D  concat          Virtual concatenation script\n"
            " D  flac            raw FLAC\n"
            " DE gif             CompuServe Graphics Interchange Format (GIF)\n"
            " DE image2          image2 sequence\n"
            "  E image2pipe      piped image2 sequence\n"
            " D  lavfi           Libavfilter virtual input device\n"
            " D  matroska,webm   Matroska / WebM\n"
            " D  mov,mp4,m4a,3gp,3g2,mj2 QuickTime / MOV\n"
            " DE mp3             MP3 (MPEG audio layer 3)\n"
            " D  mpegts          MPEG-TS (MPEG-2 Transport Stream)\n"
            "  E null            raw null video\n"
            " D  ogg             Ogg\n"
            " DE wav             WAV / WAVE (Waveform Audio)\n")


def _список_фильтров():
    строки = ["Filters:", "  T.. = Timeline support", "  .S. = Slice threading",
              "  ..C = Command support", "  A = Audio input/output", "  V = Video input/output",
              "  N = Dynamic number and/or type of input/output", "  | = Source or sink filter"]
    for и in sorted(ФИЛЬТРЫ_ЗВУКА | ФИЛЬТРЫ_ВИДЕО | ИСТОЧНИКИ):
        if и in ИСТОЧНИКИ:
            тип = "|->A" if и != "color" else "|->V"
        elif и in ("showspectrumpic", "showwavespic"):
            тип = "A->V"
        elif и == "showspectrumtext":
            тип = "A->T"
        elif и in ("amix", "concat"):
            тип = "N->N"
        elif и in ФИЛЬТРЫ_ЗВУКА:
            тип = "A->A"
        else:
            тип = "V->V"
        строки.append(" ... %-16s %s       %s" % (и, тип, и))
    return "\n".join(строки) + "\n"


# ═════════════════════════ ffprobe ═════════════════════════

_ЦЕЛЫЕ_ПОЛЯ = {"index", "width", "height", "coded_width", "coded_height", "closed_captions",
               "film_grain", "has_b_frames", "level", "refs", "channels", "bits_per_sample",
               "initial_padding", "start_pts", "duration_ts", "extradata_size", "nb_streams",
               "nb_programs", "probe_score"}
_РАСПОЛОЖЕНИЯ = ("default", "dub", "original", "comment", "lyrics", "karaoke", "forced",
                 "hearing_impaired", "visual_impaired", "clean_effects", "attached_pic",
                 "timed_thumbnails", "captions", "descriptions", "metadata", "dependent",
                 "still_image")
_ТЕГ_КОДЕКА = {"avc1": ("avc1", "0x31637661"), "mp4a": ("mp4a", "0x6134706d")}


def _поля_дорожки(ф, i, д, кадров_прочитано=None):
    """Поля [STREAM] ffprobe по порядку: [(ключ, значение)]; расположение и теги отдельно."""
    дл = _дробь
    if ф.контейнер.startswith("mov") and д.fourcc in _ТЕГ_КОДЕКА:
        тег_с, тег = _ТЕГ_КОДЕКА[д.fourcc]
    elif ф.контейнер == "wav" and д.вид == "audio":
        тег_с, тег = "[%d][0][0][0]" % (д.тег or 1), "0x%04x" % (д.тег or 1)
    elif ф.контейнер == "mpegts" and д.кодек == "h264":
        тег_с, тег = "[27][0][0][0]", "0x001b"
    else:
        тег_с, тег = "[0][0][0][0]", "0x0000"
    поля = [("index", i), ("codec_name", д.кодек),
            ("codec_long_name", _ДЛИННЫЕ_КОДЕКИ.get(д.кодек, д.кодек))]
    if д.вид != "subtitle":
        поля.append(("profile", д.профиль or "unknown"))
    поля += [("codec_type", д.вид), ("codec_tag_string", тег_с), ("codec_tag", тег)]
    длит = ф.длительность
    if д.вид == "video":
        gif = д.кодек == "gif"
        sar, dar = _сжатие_дробью(д.ширина, д.высота, д.sar)
        шкала = int(д.шкала or 25)
        частота = д.частота_кадров if gif else д.fps
        поля += [("width", д.ширина), ("height", д.высота), ("coded_width", д.ширина),
                 ("coded_height", д.высота), ("closed_captions", 0), ("film_grain", 0),
                 ("has_b_frames", 0 if д.профиль in ("Baseline", "Constrained Baseline") or
                  д.кодек != "h264" else 2),
                 ("sample_aspect_ratio", sar), ("display_aspect_ratio", dar),
                 ("pix_fmt", д.пиксели if gif or д.кодек == "h264" else "rgb24"),
                 ("level", д.уровень if д.уровень is not None else -99),
                 ("color_range", "unknown"), ("color_space", "unknown"),
                 ("color_transfer", "unknown"), ("color_primaries", "unknown"),
                 ("chroma_location", "left" if д.кодек == "h264" else "unspecified"),
                 ("field_order", "progressive" if д.кодек == "h264" else "unknown"),
                 ("refs", 1)]
        if д.кодек == "h264":
            поля += [("is_avc", "true" if ф.контейнер != "mpegts" else "false"),
                     ("nal_length_size", "4" if ф.контейнер != "mpegts" else "0")]
        поля += [("id", "0x%x" % д.id if д.id else "N/A"),
                 ("r_frame_rate", дл(частота) if частота else ("0/0" if gif else "25/1")),
                 ("avg_frame_rate", дл(д.fps) if д.fps else "0/0"),
                 ("time_base", "1/%d" % шкала), ("start_pts", 0), ("start_time", "0.000000"),
                 ("duration_ts", int(round(длит * шкала)) if длит else "N/A"),
                 ("duration", "%.6f" % длит if длит else "N/A"),
                 ("bit_rate", str(д.битрейт) if д.битрейт else "N/A"), ("max_bit_rate", "N/A"),
                 ("bits_per_raw_sample", "8"),
                 ("nb_frames", str(д.пакетов or д.кадров) if (д.пакетов or д.кадров) and
                  (gif or ф.контейнер.startswith("mov")) else "N/A"),
                 ("nb_read_frames", str(кадров_прочитано) if кадров_прочитано is not None else "N/A"),
                 ("nb_read_packets", "N/A")]
        if д.конфиг:
            поля.append(("extradata_size", д.конфиг))
    elif д.вид == "audio":
        формат = _ФОРМАТ_ЗВУКА.get(д.кодек, "fltp").split(" ")[0]
        поля += [("sample_fmt", формат), ("sample_rate", str(д.частота)),
                 ("channels", д.каналов),
                 ("channel_layout", _раскладка(д.каналов) if ф.контейнер != "wav" or
                  д.каналов > 2 else "unknown"),
                 ("bits_per_sample", д.биты if ф.контейнер == "wav" else 0),
                 ("initial_padding", 0),
                 ("id", "0x%x" % д.id if д.id else "N/A"),
                 ("r_frame_rate", "0/0"), ("avg_frame_rate", "0/0"),
                 ("time_base", "1/%d" % д.частота),
                 ("start_pts", 0 if ф.вид == "видео" else "N/A"),
                 ("start_time", "0.000000" if ф.вид == "видео" else "N/A"),
                 ("duration_ts", int(round(длит * д.частота)) if длит else "N/A"),
                 ("duration", "%.6f" % длит if длит else "N/A"),
                 ("bit_rate", str(д.битрейт) if д.битрейт else "N/A"), ("max_bit_rate", "N/A"),
                 ("bits_per_raw_sample", "N/A"),
                 ("nb_frames", str(д.пакетов) if д.пакетов else "N/A"),
                 ("nb_read_frames", "N/A"), ("nb_read_packets", "N/A")]
        if д.конфиг:
            поля.append(("extradata_size", д.конфиг))
    else:
        поля += [("id", "N/A"), ("r_frame_rate", "0/0"), ("avg_frame_rate", "0/0"),
                 ("time_base", "1/1000"), ("start_pts", 0), ("start_time", "0.000000"),
                 ("duration_ts", int(round(длит * 1000)) if длит else "N/A"),
                 ("duration", "%.6f" % длит if длит else "N/A"),
                 ("bit_rate", "N/A"), ("max_bit_rate", "N/A"), ("bits_per_raw_sample", "N/A"),
                 ("nb_frames", "N/A"), ("nb_read_frames", "N/A"), ("nb_read_packets", "N/A")]
    располож = [(к, 1 if к == "default" and д.по_умолчанию else 0) for к in _РАСПОЛОЖЕНИЯ]
    теги = [("language", д.язык)] if д.язык and ф.контейнер.startswith("mov") else \
        ([("language", д.язык)] if д.язык and д.язык != "und" else [])
    if д.обработчик:
        теги.append(("handler_name", д.обработчик))
    return поля, располож, теги


def _поля_формата(ф):
    поля = [("filename", ф.имя), ("nb_streams", len(ф.дорожки)), ("nb_programs", 0),
            ("format_name", ф.контейнер), ("format_long_name", ф.длинное or ф.контейнер)]
    if ф.контейнер != "wav":
        поля.append(("start_time", "%.6f" % ф.начало))
    else:
        поля.append(("start_time", "N/A"))
    поля += [("duration", "%.6f" % ф.длительность if ф.длительность else "N/A"),
             ("size", str(ф.размер)), ("bit_rate", str(ф.битрейт) if ф.битрейт else "N/A"),
             ("probe_score", 100 if ф.вид != "картинка" else 99)]
    return поля, ф.метаданные


class _Раздел:
    """Раздел вывода: имя (stream / format), поля, расположение, теги."""

    def __init__(self, имя, поля, располож=(), теги=()):
        self.имя = имя
        self.поля = поля
        self.располож = list(располож)
        self.теги = list(теги)


def _значение_json(к, з):
    if isinstance(з, int) and (к in _ЦЕЛЫЕ_ПОЛЯ):
        return str(з)
    return '"%s"' % str(з).replace("\\", "\\\\").replace('"', '\\"')


def _вывод_ffprobe(писатель, параметры, разделы, есть_программы):
    """Отформатировать разделы писателем ffprobe."""
    nk = параметры.get("nokey", параметры.get("nk")) in ("1", "true")
    nw = параметры.get("noprint_wrappers", параметры.get("nw")) in ("1", "true")
    if писатель == "default":
        строки = []
        for р in разделы:
            if not nw:
                строки.append("[%s]" % р.имя.upper())
            for к, з in р.поля + [("DISPOSITION:" + к, з) for к, з in р.располож] + \
                    [("TAG:" + к, з) for к, з in р.теги]:
                строки.append(str(з) if nk else "%s=%s" % (к, з))
            if not nw:
                строки.append("[/%s]" % р.имя.upper())
        return "\n".join(строки) + ("\n" if строки else "")
    if писатель == "csv" or писатель == "compact":
        разд = параметры.get("item_sep", параметры.get("s", "," if писатель == "csv" else "|"))
        с_именем = параметры.get("print_section", параметры.get("p", "1")) not in ("0", "false")
        csv_nk = nk or (писатель == "csv" and параметры.get("nokey", параметры.get("nk")) is None)
        строки = []
        for р in разделы:
            части = [р.имя] if с_именем else []
            for к, з in р.поля + [("disposition:" + к, з) for к, з in р.располож] + \
                    [("tag:" + к, з) for к, з in р.теги]:
                части.append(str(з) if csv_nk else "%s=%s" % (к, з))
            строки.append(разд.join(части))
        return "\n".join(строки) + ("\n" if строки else "")
    if писатель == "flat":
        разд = параметры.get("sep_char", параметры.get("s", "."))
        строки, номер = [], {}
        for р in разделы:
            if р.имя == "stream":
                н = номер.get("stream", 0)
                номер["stream"] = н + 1
                префикс = разд.join(("streams", "stream", str(н)))
            else:
                префикс = р.имя
            for к, з in р.поля:
                v = str(з) if isinstance(з, int) and к in _ЦЕЛЫЕ_ПОЛЯ else '"%s"' % з
                строки.append("%s%s%s=%s" % (префикс, разд, к, v))
            for к, з in р.располож:
                строки.append("%s%sdisposition%s%s=%s" % (префикс, разд, разд, к, з))
            for к, з in р.теги:
                строки.append('%s%stags%s%s="%s"' % (префикс, разд, разд, к, з))
        return "\n".join(строки) + ("\n" if строки else "")
    if писатель == "ini":
        строки, номер = ["# ffprobe output", ""], 0
        for р in разделы:
            if р.имя == "stream":
                строки.append("[streams.stream.%d]" % номер)
                номер += 1
            else:
                строки.append("[%s]" % р.имя)
            строки += ["%s=%s" % (к, з) for к, з in р.поля]
            строки.append("")
        return "\n".join(строки)
    if писатель == "xml":
        строки = ['<?xml version="1.0" encoding="UTF-8"?>', "<ffprobe>"]
        if есть_программы:
            строки += ["    <programs>", "    </programs>", ""]
        потоки = [р for р in разделы if р.имя == "stream"]
        if потоки:
            строки.append("    <streams>")
            for р in потоки:
                атр = " ".join('%s="%s"' % (к, з) for к, з in р.поля if з != "N/A")
                строки.append("        <stream %s/>" % атр if атр else "        <stream />")
            строки.append("    </streams>")
        for р in разделы:
            if р.имя == "format":
                атр = " ".join('%s="%s"' % (к, з) for к, з in р.поля if з != "N/A")
                строки.append("    <format %s/>" % атр)
        строки.append("</ffprobe>")
        return "\n".join(строки) + "\n"
    # json
    def объект(р, отступ):
        о = " " * отступ
        элементы = ['%s"%s": %s' % (о + "    ", к, _значение_json(к, з))
                    for к, з in р.поля if з != "N/A" and not (з == "unknown" and
                                                               к.startswith("color_"))]
        if р.располож:
            элементы.append('%s"disposition": {\n%s\n%s}' % (
                о + "    ", ",\n".join('%s"%s": %d' % (о + "        ", к, з)
                                     for к, з in р.располож), о + "    "))
        if р.теги:
            элементы.append('%s"tags": {\n%s\n%s}' % (
                о + "    ", ",\n".join('%s"%s": "%s"' % (о + "        ", к, з)
                                     for к, з in р.теги), о + "    "))
        if not элементы:
            return о + "{\n\n" + о + "}"
        return о + "{\n" + ",\n".join(элементы) + "\n" + о + "}"
    части = []
    if есть_программы:
        части.append('    "programs": [\n\n    ]')
    потоки = [р for р in разделы if р.имя == "stream"]
    if потоки:
        части.append('    "streams": [\n' + ",\n".join(объект(р, 8) for р in потоки) + "\n    ]")
    for р in разделы:
        if р.имя == "format":
            части.append('    "format": ' + объект(р, 4).lstrip())
    return "{\n" + ",\n".join(части) + "\n}\n"


def _разобрать_entries(текст):
    """-show_entries stream=a,b:format=c:stream_tags=lang → {раздел: [поля] или None (все)}."""
    итог = {}
    for кусок in текст.split(":"):
        раздел, есть, поля = кусок.partition("=")
        итог[раздел.strip()] = [п.strip() for п in поля.split(",") if п.strip()] if есть else None
    return итог


def _подходит_поток(указание, i, д, номер_вида):
    if указание is None:
        return True
    вид, _, номер = указание.partition(":")
    if вид.isdigit():
        return int(вид) == i
    тип = {"v": "video", "V": "video", "a": "audio", "s": "subtitle", "d": "data"}.get(вид)
    if тип is None or д.вид != тип:
        return False
    return not номер or (номер.isdigit() and int(номер) == номер_вида)


@command(
    "ffprobe",
    description="Show what is inside a media file: duration, streams, codecs, resolution, "
                "frame rate, sample rate; -show_entries and -of choose fields and format. GIF timing "
                "and frame count are read from its structure without decoding pixels. "
                "Reads only what it needs, so files of any size are fine; a picture is loaded "
                "whole, up to the shell's whole-file limit (64 MiB by default).",
    result_codes=(0, 1),
    flags=[Flag(ф, param="p_" + ф[1:].replace(":", "_"), takes_value=т, repeatable=True)
           for ф, т in (("-v", True), ("-loglevel", True), ("-hide_banner", False),
                        ("-show_format", False), ("-show_streams", False),
                        ("-show_entries", True), ("-select_streams", True), ("-of", True),
                        ("-print_format", True), ("-output_format", True), ("-i", True),
                        ("-count_frames", False), ("-count_packets", False),
                        ("-pretty", False), ("-sexagesimal", False), ("-unit", False),
                        ("-prefix", False), ("-byte_binary_prefix", False),
                        ("-show_error", False), ("-show_programs", False),
                        ("-version", False), ("-h", False), ("-f", True))],
)
class Ffprobe(_Файлы):
    _команда = "ffprobe"

    @main
    async def run(self, ctx, *words, **_):
        # тело — в своём потоке: либы читают файл окнами синхронно (см. _в_потоке)
        return await _в_потоке(ctx, self._тело, *words)

    async def _тело(self, ctx, *words):
        слова = _слова(ctx)
        уровень = 32
        параметры = {}
        писатель = "default"
        имя = None
        показать_формат = показать_потоки = считать = False
        entries = None
        выбор = None
        i = 0
        while i < len(слова):
            с = слова[i]
            i += 1
            if с in ("-v", "-loglevel", "-show_entries", "-select_streams", "-of",
                     "-print_format", "-output_format", "-i", "-f"):
                if i >= len(слова):
                    ctx.write_error("Missing argument for option '%s'.\n" % с[1:])
                    return 1
                з = слова[i]
                i += 1
                if с in ("-v", "-loglevel"):
                    уровень = _уровень(з) if _уровень(з) is not None else уровень
                elif с == "-show_entries":
                    entries = _разобрать_entries(з)
                elif с == "-select_streams":
                    выбор = з
                elif с in ("-of", "-print_format", "-output_format"):
                    писатель, _, оп = з.partition("=")
                    for кв in оп.split(":") if оп else []:
                        к, _, v = кв.partition("=")
                        параметры[к] = v
                elif с == "-i":
                    имя = з
            elif с == "-show_format":
                показать_формат = True
            elif с == "-show_streams":
                показать_потоки = True
            elif с == "-count_frames":
                считать = True
            elif с == "-version":
                ctx.write(_шапка_ffmpeg("ffprobe", ""))
                return 0
            elif not с.startswith("-") or с == "-":
                имя = с
        журнал = _Журнал(ctx, уровень)
        if "-hide_banner" not in слова:
            журнал.инфо(_шапка_ffmpeg("ffprobe"))
        if писатель not in ("default", "json", "csv", "flat", "ini", "xml", "compact"):
            журнал.ошибка("Unknown output format with name '%s'\n" % писатель)
            return 1
        if имя is None:
            журнал.ошибка("Simple multimedia streams analyzer\nusage: ffprobe [OPTIONS] "
                          "INPUT_FILE\n\nYou have to specify one input file.\nUse -h to get "
                          "full help or, even better, run 'man ffprobe'.\n")
            return 1
        try:
            ф, беда = await _разобрать_вход(ctx, имя, сведения_gif=True)
        except (_БитыйВход, _НетВозможности):
            журнал.ошибка("%s: Invalid data found when processing input\n" % имя)
            return 1
        if беда:
            журнал.ошибка("%s: %s\n" % (имя, беда))
            return 1
        журнал.инфо(_описание_входа(0, ф))
        разделы = []
        номера = {}
        нужны_потоки = показать_потоки or (entries is not None and
                                          any(к.startswith("stream") for к in entries))
        if нужны_потоки:
            for i, д in enumerate(ф.дорожки):
                н = номера.get(д.вид, 0)
                номера[д.вид] = н + 1
                if not _подходит_поток(выбор, i, д, н):
                    continue
                прочитано = None
                if считать and д.вид == "video":
                    if д.кодек == "gif":
                        прочитано = д.кадров
                    elif ф.вид == "видео":
                        прочитано = 0
                        ctx.ход("frames")
                        for прочитано, _ in enumerate(_кадры_видео(ф.данные), 1):
                            ctx.ход("frames", прочитано)
                    else:
                        прочитано = 1
                поля, располож, теги = _поля_дорожки(ф, i, д, прочитано)
                if entries is not None and not показать_потоки:
                    выбранные = entries.get("stream", [])
                    поля = [(к, з) for к, з in поля if выбранные is None or к in выбранные] \
                        if "stream" in entries else []
                    располож = располож if "stream_disposition" in entries and \
                        entries["stream_disposition"] is None else \
                        [(к, з) for к, з in располож if к in (entries.get("stream_disposition") or [])]
                    теги = теги if "stream_tags" in entries and entries["stream_tags"] is None \
                        else [(к, з) for к, з in теги if к in (entries.get("stream_tags") or [])]
                    if выбранные is not None and "stream" in entries:
                        порядок = {к: n for n, к in enumerate(к for к, _ in _поля_дорожки(ф, i, д, прочитано)[0])}
                        поля.sort(key=lambda кз: порядок.get(кз[0], 0))
                разделы.append(_Раздел("stream", поля, располож, теги))
        нужен_формат = показать_формат or (entries is not None and
                                         any(к.startswith("format") for к in entries))
        if нужен_формат:
            поля, теги = _поля_формата(ф)
            if entries is not None and not показать_формат:
                выбранные = entries.get("format", [])
                поля = [(к, з) for к, з in поля if выбранные is None or к in выбранные] \
                    if "format" in entries else []
                теги = теги if "format_tags" in entries and entries["format_tags"] is None \
                    else [(к, з) for к, з in теги if к in (entries.get("format_tags") or [])]
            разделы.append(_Раздел("format", поля, (), теги))
        есть_программы = entries is not None and "stream" in entries and not показать_потоки
        if разделы or писатель in ("json", "xml"):
            ctx.write(_вывод_ffprobe(писатель, параметры, разделы, есть_программы))
        return 0


# ═════════════════════════ картинки звука: спектрограмма и волна ═════════════════════════

# Палитра sox (как у spectrogram без -m/-l): чёрный → синий → пурпур → красный → жёлтый →
# белый. BGRA 0..1 — так её берёт визуализатор microaudio.
_ПАЛИТРА_SOX = [(0.0, 0.0, 0.0, 0.0, 1.0), (0.2, 0.45, 0.0, 0.1, 1.0),
                (0.4, 0.5, 0.0, 0.55, 1.0), (0.6, 0.15, 0.0, 0.9, 1.0),
                (0.8, 0.0, 0.55, 1.0, 1.0), (1.0, 0.85, 1.0, 1.0, 1.0)]
_ПАЛИТРА_СЕРАЯ = [(0.0, 0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0, 1.0, 1.0)]


def _нарисовать_спектр(звук, ш, в, диапазон=120.0, палитра=None):
    """Спектрограмма звука (линейная ось частот) → BGR-буфер ш×в."""
    ma = _ma()
    вис = ma.SpectreVisualizer("bgra8")
    вис.freq_scale = "linear"
    вис.db_range = float(диапазон)
    вис.db_ceiling = 0.0
    вис.palette = list(палитра or _ПАЛИТРА_SOX)
    if not _отсчётов(звук):
        return bytes(ш * в * 3)
    (цель, _св) = вис.render(_к_каналам(звук, 1), (ш, в))
    _ш, _в, _ф, буфер = цель
    bgra = bytes(буфер)
    выход = bytearray(ш * в * 3)
    выход[0::3] = bgra[0::4]
    выход[1::3] = bgra[1::4]
    выход[2::3] = bgra[2::4]
    return bytes(выход)


def _волна(звук, ш, в):
    """showwavespic: волна всего звука на прозрачном фоне → PNG-кадр (BGR на чёрном)."""
    ma = _ma()
    вис = ma.WaveformVisualizer("bgra8")
    вис.zero_line = False
    вис.wave_color = (0.0, 0.0, 1.0, 1.0)
    (цель, _св) = вис.render(_к_каналам(звук, 1), (ш, в))
    _ш, _в, _ф, буфер = цель
    bgra = bytes(буфер)
    выход = bytearray(ш * в * 3)
    выход[0::3] = bgra[0::4]
    выход[1::3] = bgra[1::4]
    выход[2::3] = bgra[2::4]
    return _Кадр(0.0, ш, в, bytes(выход))


def _прямоугольник(буфер, ш, x0, y0, x1, y1, цвет):
    """Залить прямоугольник [x0, x1) × [y0, y1) в BGR-буфере."""
    полоса = bytes(цвет) * (x1 - x0)
    for y in range(y0, y1):
        начало = (y * ш + x0) * 3
        буфер[начало:начало + len(полоса)] = полоса


def _текст(буфер, ш, в, x, y, текст, размер, цвет=(255, 255, 255), гор="left", верт="top"):
    mi = _mi()
    try:
        mi.draw_text(буфер, ш, в, x, y, tuple(цвет[::-1]), текст, размер, h_align=гор,
                     v_align=верт, fmt="bgr8", aa=True)
    except Exception:                                          # noqa: BLE001
        pass


def _лист_спектра(звук, пш, пв, стиль, диапазон=120.0, заголовок=None, комментарий=None,
                  сырой=False, светлый=False, серый=False):
    """Спектрограмма с осями, шкалой и подписями — в раскладке sox или ffmpeg.

    sox:    поле графика пш×пв, слева 58, сверху 30, всего (пш+144)×(пв+78)
    ffmpeg: поле графика пш×пв, слева 140, сверху 64, всего (пш+282)×(пв+128)
    """
    палитра = _ПАЛИТРА_СЕРАЯ if серый else _ПАЛИТРА_SOX
    поле = _нарисовать_спектр(звук, пш, пв, диапазон, палитра)
    if сырой:
        return _Кадр(0.0, пш, пв, поле)
    mi = _mi()
    if стиль == "sox":
        лево, верх, ш, в = 58, 30, пш + 144, пв + 78
    else:
        лево, верх, ш, в = 140, 64, пш + 282, пв + 128
    фон = (255, 255, 255) if светлый else (0, 0, 0)
    чернила = (0, 0, 0) if светлый else (255, 255, 255)
    лист = bytearray(bytes(фон) * (ш * в))
    mi.blit(лист, ш, в, поле, пш, пв, лево, верх, 3)
    # рамка
    серый_цвет = (128, 128, 128) if стиль == "sox" else (255, 255, 255)
    _прямоугольник(лист, ш, лево - 1, верх - 1, лево + пш + 1, верх, серый_цвет)
    _прямоугольник(лист, ш, лево - 1, верх + пв, лево + пш + 1, верх + пв + 1, серый_цвет)
    _прямоугольник(лист, ш, лево - 1, верх, лево, верх + пв, серый_цвет)
    _прямоугольник(лист, ш, лево + пш, верх, лево + пш + 1, верх + пв, серый_цвет)
    длит = _длительность(звук)
    найк = _частота(звук) / 2.0
    размер = 11
    # ось времени: шаг 1, 2 или 5 × 10^k, чтобы меток было около десятка
    if длит > 0:
        сырой_шаг = длит / 10.0
        степень = 10 ** math.floor(math.log10(сырой_шаг))
        шаг = next(м * степень for м in (1, 2, 5, 10) if м * степень >= сырой_шаг)
        t = 0.0
        while t <= длит + 1e-9:
            x = лево + int(round(t / длит * (пш - 1)))
            _прямоугольник(лист, ш, x, верх + пв + 1, x + 1, верх + пв + 4, серый_цвет)
            метка = ("%g" % round(t, 6)).replace(".", "·" if стиль == "sox" else ".")
            if стиль != "sox":
                метка += "s"
            _текст(лист, ш, в, x, верх + пв + 5, метка, размер, чернила, "center")
            _текст(лист, ш, в, x, верх - 16, метка, размер, чернила, "center")
            t += шаг
    # ось частот: кГц у sox, Гц у ffmpeg
    if найк > 0:
        шаг_гц = 1000.0 if стиль == "sox" else найк / 10.0
        f = 0.0
        while f <= найк + 1e-6:
            y = верх + пв - 1 - int(round(f / найк * (пв - 1)))
            _прямоугольник(лист, ш, лево - 4, y, лево - 1, y + 1, серый_цвет)
            if стиль == "sox":
                метка = "DC" if f == 0 else "%d" % round(f / 1000)
            else:
                метка = "DC" if f == 0 else "%.2f" % f
            _текст(лист, ш, в, лево - 6, y, метка, размер, чернила, "right", "middle")
            f += шаг_гц
    # шкала дБ справа
    x0 = лево + пш + (34 if стиль == "sox" else 20)
    высота_шкалы = пв - 60 if стиль == "sox" else пв
    y0 = верх + (пв - высота_шкалы) // 2
    for i in range(высота_шкалы):
        доля = 1.0 - i / float(max(1, высота_шкалы - 1))
        цвет = _цвет_палитры(палитра, доля)
        _прямоугольник(лист, ш, x0, y0 + i, x0 + 12, y0 + i + 1, цвет)
    for дб in range(0, int(диапазон) + 1, 10 if стиль == "sox" else max(1, int(диапазон) // 15)):
        y = y0 + int(round(дб / диапазон * (высота_шкалы - 1)))
        _текст(лист, ш, в, x0 + 15, y, "%+d" % -дб if дб else "+0", размер, чернила,
               "left", "middle")
    _текст(лист, ш, в, x0 + 6, y0 + высота_шкалы + 8, "dBFS", размер, чернила, "center")
    if стиль == "sox":
        _текст(лист, ш, в, лево + пш // 2, в - 22, "Time (s)", размер, чернила, "center")
        _текст(лист, ш, в, 2, в - 14, "Created by SoX", размер, чернила)
        if заголовок:
            _текст(лист, ш, в, лево + пш // 2, 2, заголовок, размер + 2, чернила, "center")
        if комментарий:
            _текст(лист, ш, в, лево, в - 14, комментарий, размер, чернила)
    else:
        _текст(лист, ш, в, лево + пш // 2, верх + пв + 30, "TIME", размер, чернила, "center")
        _текст(лист, ш, в, 2, в - 14, "CREATED BY LIBAVFILTER", размер, чернила)
        _текст(лист, ш, в, ш - 4, в - 14, "%d Hz | %s" % (_частота(звук), _раскладка(звук.track_count)),
               размер, чернила, "right")
    return _Кадр(0.0, ш, в, bytes(лист))


def _цвет_палитры(палитра, доля):
    """Цвет палитры (позиция, B, G, R, A — доли 0..1) в точке доля → (B, G, R) 0..255."""
    доля = max(0.0, min(1.0, доля))
    for a, b in zip(палитра, палитра[1:]):
        if доля <= b[0]:
            f = (доля - a[0]) / (b[0] - a[0]) if b[0] > a[0] else 0.0
            return tuple(int(round(255 * (a[k] + (b[k] - a[k]) * f))) for k in (1, 2, 3))
    return tuple(int(round(255 * палитра[-1][k])) for k in (1, 2, 3))


# ═════════════════════════ sox: паспорт и сведения ═════════════════════════

_ЭФФЕКТЫ_SOX = ("bass", "channels", "dither", "equalizer", "fade", "gain", "highpass",
                "lowpass", "norm", "pad", "rate", "remix", "repeat", "reverse", "silence",
                "spectrogram", "speed", "stat", "stats", "synth", "treble", "trim", "vol")
_ЧИТАЕТ_SOX = {"wav": "wav", "mp3": "mp3", "flac": "flac", "ogg": "ogg", "opus": "opus",
               "aac": "aac", "m4a": None}
_ПИШЕТ_SOX = {"wav", "mp3"}


def _sigfigs3(n):
    """lsx_sigfigs3 sox: три значащие цифры и множитель k, M, G."""
    a = int(n)
    степень = 0
    while a >= 1000:
        a, степень = a / 1000.0, степень + 1
    if степень == 0:
        return "%d" % a
    буква = " kMGTPEZY"[степень]
    if a < 10:
        return "%.2f%s" % (a, буква)
    if a < 100:
        return "%.1f%s" % (a, буква)
    return "%.0f%s" % (a, буква)


def _кодирование_sox(тип, биты, кодек):
    if тип == "mp3":
        return "MPEG audio (layer I, II or III)"
    if тип == "flac":
        return "FLAC"
    if тип in ("ogg", "opus"):
        return "Opus" if тип == "opus" or кодек == "opus" else "Vorbis"
    if кодек == "pcm_f32le":
        return "32-bit Floating Point PCM"
    if биты == 8:
        return "8-bit Unsigned Integer PCM"
    return "%d-bit Signed Integer PCM" % биты


def _сведения_sox(имя, данные, ф):
    """Поля soxi: (каналы, частота, точность, отсчётов, размер, битрейт, кодирование, тип).
    Всё — из сведений файла: звук для soxi не декодируется."""
    д = ф.дорожки[0]
    тип = {"wav": "wav", "mp3": "mp3", "flac": "flac", "ogg": "ogg", "aac": "aac"}.get(ф.контейнер,
                                                                                      ф.контейнер)
    биты = д.биты if тип in ("wav", "flac") and д.биты else 16
    отсчётов = ф.отсчётов
    битрейт = (д.битрейт if тип == "mp3" and д.битрейт else
               (ф.битрейт if тип != "wav" else ф.частота_звука * ф.каналов_звука * биты))
    return {"каналов": ф.каналов_звука, "частота": ф.частота_звука, "биты": биты,
            "точность": биты, "отсчётов": отсчётов, "размер": ф.размер,
            "битрейт": битрейт or 0, "кодирование": _кодирование_sox(тип, биты, д.кодек),
            "тип": тип}


def _блок_soxi(имя, св):
    частота = св["частота"]
    отсчётов = св["отсчётов"]
    секунд = отсчётов / float(частота) if частота else 0.0
    сектора = секунд * 75.0
    точно = частота == 44100 and отсчётов % 588 == 0
    сект = ("%g" % round(сектора, 2)) if сектора >= 1 else "%.3g" % сектора
    return ("\nInput File     : '%s'\nChannels       : %d\nSample Rate    : %d\n"
            "Precision      : %d-bit\nDuration       : %s = %d samples %s %s CDDA sectors\n"
            "File Size      : %s\nBit Rate       : %s\nSample Encoding: %s\n\n" % (
                имя, св["каналов"], частота, св["точность"], _чч_мм_сс(секунд), отсчётов,
                "=" if точно else "~", сект, _sigfigs3(св["размер"]), _sigfigs3(св["битрейт"]),
                св["кодирование"]))


async def _открыть_sox(ctx, имя, прога="sox"):
    """Вход sox → (_Файл, байты или None, текст отказа). Звуковой файл открывается окнами:
    сведения — без декода, звук — по запросу (`_звук_файла`)."""
    источник = await _источник_звука(ctx, имя)
    данные = None
    расш = posixpath.splitext(имя)[1].lower().lstrip(".")
    чужое = расш and расш not in _ЧИТАЕТ_SOX and расш not in ("wave", "mp2")
    if источник is None:
        # Файл есть, а расширение чужое (видео и т. п.) — отказ sox, не читая файла.
        св = (await ctx.channel.call("info", [имя]))[0]
        if not (чужое and св and not св.get("directory")):
            данные, беда = await _прочесть(ctx, имя)
            if беда:
                return None, None, "%s FAIL formats: can't open input file `%s': %s\n" % (
                    прога, имя, беда)
    if чужое:
        return None, None, "%s FAIL formats: no handler for file extension `%s'\n" % (прога, расш)
    try:
        if источник is not None:
            ф = await asyncio.to_thread(_сведения_окнами, имя, источник)
        else:
            ф = _разобрать_звук(имя, данные)
    except (_БитыйВход, _НетВозможности):
        причина = {"wav": "WAVE: RIFF header not found", "mp3": "MP3 file appears to be empty",
                   "flac": "FLAC ERROR: FLAC__STREAM_DECODER_ERROR_STATUS_LOST_SYNC"}.get(
            расш, "could not open input file")
        return None, None, "%s FAIL formats: can't open input file `%s': %s\n" % (прога, имя, причина)
    return ф, данные, None


# ═════════════════════════ soxi ═════════════════════════

@command(
    "soxi",
    description="Show sound file information: channels, sample rate, precision, duration, "
                "size, bit rate, encoding; -D seconds, -d time, -s samples, -r rate, -c channels.",
    result_codes=(0, 1),
    flags=[Flag("-%s" % б, param="s_" + б, repeatable=True)
           for б in "DdsrcbpeatBTVq"],
)
class Soxi(_Файлы):
    _команда = "soxi"

    @main
    async def run(self, ctx, *files, **флаги):
        # тело — в своём потоке: либы читают файл окнами синхронно (см. _в_потоке)
        return await _в_потоке(ctx, self._тело, *files)

    async def _тело(self, ctx, *files):
        слова = _слова(ctx)
        return await _soxi(ctx, слова, "soxi")


async def _soxi(ctx, слова, прога):
    поле = None
    итог = False
    имена = []
    for с in слова:
        if с.startswith("-") and len(с) == 2 and с[1] in "DdsrcbpeatB":
            поле = с[1]
        elif с == "-T":
            итог = True
        elif с in ("-V", "-q") or с.startswith("-V"):
            continue
        else:
            имена.append(с)
    if not имена:
        ctx.write_error(
            "Usage: soxi [-V[level]] [-T] [-t|-r|-c|-s|-d|-D|-b|-B|-p|-e|-a] infile1 ...\n\n"
            "-V[n]\tIncrement or set verbosity level (default is 2)\n"
            "-T\tWith -s, -d or -D, display the total across all given files\n\n"
            "-t\tShow detected file-type\n-r\tShow sample-rate\n-c\tShow number of channels\n"
            "-s\tShow number of samples (0 if unavailable)\n"
            "-d\tShow duration in hours, minutes and seconds (0 if unavailable)\n"
            "-D\tShow duration in seconds (0 if unavailable)\n"
            "-b\tShow number of bits per sample (0 if not applicable)\n"
            "-B\tShow the bitrate averaged over the whole file (0 if unavailable)\n"
            "-p\tShow estimated sample precision in bits\n"
            "-e\tShow the name of the audio encoding\n"
            "-a\tShow file comments (annotations) if available\n\n"
            "With no options, as much information as is available is shown for\n"
            "each given file.\n")
        return 1
    вывод = []
    сумма_с, сумма_т = 0, 0.0
    for имя in имена:
        ф, данные, беда = await _открыть_sox(ctx, имя, прога)
        if беда:
            ctx.write("".join(вывод))
            ctx.write_error(беда)
            return 1
        св = _сведения_sox(имя, данные, ф)
        секунд = св["отсчётов"] / float(св["частота"])
        сумма_с += св["отсчётов"]
        сумма_т += секунд
        if итог and поле in ("s", "d", "D"):
            continue
        if поле is None:
            вывод.append(_блок_soxi(имя, св))
        elif поле == "D":
            вывод.append("%f\n" % секунд)
        elif поле == "d":
            вывод.append(_чч_мм_сс(секунд) + "\n")
        elif поле == "s":
            вывод.append("%d\n" % св["отсчётов"])
        elif поле == "r":
            вывод.append("%d\n" % св["частота"])
        elif поле == "c":
            вывод.append("%d\n" % св["каналов"])
        elif поле == "b":
            вывод.append("%d\n" % (св["биты"] if св["тип"] in ("wav", "flac") else 0))
        elif поле == "p":
            вывод.append("%d\n" % св["точность"])
        elif поле == "e":
            вывод.append(св["кодирование"] + "\n")
        elif поле == "t":
            вывод.append(св["тип"] + "\n")
        elif поле == "B":
            вывод.append(_sigfigs3(св["битрейт"]) + "\n")
        elif поле == "a":
            pass
    if итог and поле in ("s", "d", "D"):
        вывод.append({"s": "%d\n" % сумма_с, "d": _чч_мм_сс(сумма_т) + "\n",
                      "D": "%f\n" % сумма_т}[поле])
    elif итог and поле is None:
        вывод.append("Total Duration of %d files: %s\n" % (len(имена), _чч_мм_сс(сумма_т)))
    ctx.write("".join(вывод))
    return 0


_СПРАВКА_SOX = '\nUsage summary: [gopts] [[fopts] infile]... [fopts] outfile [effect [effopt]]...\n\nSPECIAL FILENAMES (infile, outfile):\n-                        Pipe/redirect input/output (stdin/stdout); may need -t\n-d, --default-device     Use the default audio device (where available)\n-n, --null               Use the `null\' file handler; e.g. with synth effect\n-p, --sox-pipe           Alias for `-t sox -\'\n\nSPECIAL FILENAMES (infile only):\n"|program [options] ..." Pipe input from external program (where supported)\nhttp://server/file       Use the given URL as input file (where supported)\n\nGLOBAL OPTIONS (gopts) (can be specified at any point before the first effect):\n--buffer BYTES           Set the size of all processing buffers (default 8192)\n--clobber                Don\'t prompt to overwrite output file (default)\n--combine concatenate    Concatenate all input files (default for sox, rec)\n--combine sequence       Sequence all input files (default for play)\n-D, --no-dither          Don\'t dither automatically\n--dft-min NUM            Minimum size (log2) for DFT processing (default 10)\n--effects-file FILENAME  File containing effects and options\n-G, --guard              Use temporary files to guard against clipping\n-h, --help               Display version number and usage information\n--help-effect NAME       Show usage of effect NAME, or NAME=all for all\n--help-format NAME       Show info on format NAME, or NAME=all for all\n--i, --info              Behave as soxi(1)\n--input-buffer BYTES     Override the input buffer size (default: as --buffer)\n--no-clobber             Prompt to overwrite output file\n-m, --combine mix        Mix multiple input files (instead of concatenating)\n--combine mix-power      Mix to equal power (instead of concatenating)\n-M, --combine merge      Merge multiple input files (instead of concatenating)\n--magic                  Use `magic\' file-type detection\n--multi-threaded         Enable parallel effects channels processing\n--norm                   Guard (see --guard) & normalise\n--play-rate-arg ARG      Default `rate\' argument for auto-resample with `play\'\n--plot gnuplot|octave    Generate script to plot response of filter effect\n-q, --no-show-progress   Run in quiet mode; opposite of -S\n--replay-gain track|album|off  Default: off (sox, rec), track (play)\n-R                       Use default random numbers (same on each run of SoX)\n-S, --show-progress      Display progress while processing audio data\n--single-threaded        Disable parallel effects channels processing\n--temp DIRECTORY         Specify the directory to use for temporary files\n-T, --combine multiply   Multiply samples of corresponding channels from all\n                         input files (instead of concatenating)\n--version                Display version number of SoX and exit\n-V[LEVEL]                Increment or set verbosity level (default 2); levels:\n                           1: failure messages\n                           2: warnings\n                           3: details of processing\n                           4-6: increasing levels of debug messages\nFORMAT OPTIONS (fopts):\nInput file format options need only be supplied for files that are headerless.\nOutput files will have the same format as the input file where possible and not\noverridden by any of various means including providing output format options.\n\n-v|--volume FACTOR       Input file volume adjustment factor (real number)\n--ignore-length          Ignore input file length given in header; read to EOF\n-t|--type FILETYPE       File type of audio\n-e|--encoding ENCODING   Set encoding (ENCODING may be one of signed-integer,\n                         unsigned-integer, floating-point, mu-law, a-law,\n                         ima-adpcm, ms-adpcm, gsm-full-rate)\n-b|--bits BITS           Encoded sample size in bits\n-N|--reverse-nibbles     Encoded nibble-order\n-X|--reverse-bits        Encoded bit-order\n--endian little|big|swap Encoded byte-order; swap means opposite to default\n-L/-B/-x                 Short options for the above\n-c|--channels CHANNELS   Number of channels of audio data; e.g. 2 = stereo\n-r|--rate RATE           Sample rate of audio\n-C|--compression FACTOR  Compression factor for output format\n--add-comment TEXT       Append output file comment\n--comment TEXT           Specify comment text for the output file\n--comment-file FILENAME  File containing comment text for the output file\n--no-glob                Don\'t `glob\' wildcard match the following filename\n\nAUDIO FILE FORMATS: flac mp3 ogg opus wav\nPLAYLIST FORMATS: \nAUDIO DEVICE DRIVERS: \n\nEFFECTS: bass channels dither equalizer fade gain highpass lowpass norm pad rate remix repeat reverse silence spectrogram speed stat stats synth treble trim vol\n  * Deprecated effect    + Experimental effect    # LibSoX-only effect\nEFFECT OPTIONS (effopts): effect dependent; see --help-effect\n'


# ═════════════════════════ sox ═════════════════════════

class _ОтказSox(Exception):
    def __init__(self, текст, код=2):
        super().__init__(текст)
        self.текст = текст
        self.код = код


def _время_sox(текст, частота, длина=None):
    """Позиция sox: [[hh:]mm:]ss[.frac], NNNs (отсчёты); =pos абсолютно, -pos от конца.
    → секунды или None."""
    т = текст.strip()
    от_конца = False
    if т.startswith("="):
        т = т[1:]
    elif т.startswith("-"):
        т, от_конца = т[1:], True
    try:
        if т.endswith("s"):
            v = int(т[:-1]) / float(частота)
        else:
            части = т.split(":")
            if len(части) > 3:
                return None
            v = 0.0
            for ч in части[:-1]:
                v = v * 60 + int(ч)
            v = v * 60 + float(части[-1]) if len(части) > 1 else float(части[-1])
    except ValueError:
        return None
    if от_конца:
        return None if длина is None else max(0.0, длина - v)
    return v


def _порог_sox(текст):
    """Порог silence: '1%' от полной шкалы, '-50d' в дБ, число — доля шкалы → дБFS."""
    т = текст.strip().lower()
    try:
        if т.endswith("%"):
            v = float(т[:-1]) / 100.0
            return 20 * math.log10(v) if v > 0 else -200.0
        if т.endswith("db"):
            return float(т[:-2])
        if т.endswith("d"):
            return float(т[:-1])
        v = float(т)
        return 20 * math.log10(v) if v > 0 else -200.0
    except ValueError:
        return None


_ИСПОЛЬЗОВАНИЕ = {
    "trim": "{position}",
    "silence": "[ -l ] above_periods [ duration threshold[d|%] ] [ below_periods duration "
               "threshold[d|%] ]",
    "fade": "[ type ] fade-in-length [ stop-position [ fade-out-length ] ]\n       Time is in "
            "hh:mm:ss.frac format.\n       Fade type one of q, h, t, l or p.",
    "pad": "{length[@position]}",
    "gain": "[-e|-b|-B|-r] [-n] [-l|-h] [gain-dB]",
    "norm": "[-e|-b|-B|-r] [-n] [-l|-h] [gain-dB]",
    "vol": "GAIN [TYPE [LIMITERGAIN]]\n\t(default TYPE=amplitude: 1 is constant, < 0 change "
           "phase;\n\tTYPE=power 1 is constant; TYPE=dB: 0 is constant, +6 doubles ampl.)\n"
           "\tThe peak limiter has a gain much less than 1 (e.g. 0.05 or 0.02) and\n\tis only "
           "used on peaks (to prevent clipping); default is no limiter.",
    "remix": "[-m|-a] [-p] <0|in-chan[v|p|i volume]{,in-chan[v|p|i volume]}>",
    "channels": "number",
    "rate": "[-q|-l|-m|-h|-v] [override-options] RATE[k]",
    "speed": "factor[c]",
    "highpass": "[-1|-2] frequency [width[q|o|h|k](0.707q)]",
    "lowpass": "[-1|-2] frequency [width[q|o|h|k]](0.707q)",
    "bass": "gain [frequency(100) [width[s|h|k|q|o]](0.5s)]",
    "treble": "gain [frequency(3000) [width[s|h|k|q|o]](0.5s)]",
    "equalizer": "frequency width[q|o|h|k] gain",
    "synth": "[-j KEY] [-n] [length [offset [phase [p1 [p2 [p3]]]]]]] {type [combine] "
             "[[%]freq[k][:|+|/|-[%]freq2[k]] [offset [phase [p1 [p2 [p3]]]]]]}",
    "repeat": "[count (1)]",
    "reverse": "",
    "stat": "[ -s N ] [ -rms ] [-v] [ -d ]",
    "spectrogram": "[options]\n"
                   "\t-x num\tX-axis size in pixels; default derived or 800\n"
                   "\t-X num\tX-axis pixels/second; default derived or 100\n"
                   "\t-y num\tY-axis size in pixels (per channel); slow if not 1 + 2^n\n"
                   "\t-Y num\tY-height total (i.e. not per channel); default 550\n"
                   "\t-z num\tZ-axis range in dB; default 120\n"
                   "\t-Z num\tZ-axis maximum in dBFS; default 0\n"
                   "\t-q num\tZ-axis quantisation (0 - 249); default 249\n"
                   "\t-w name\tWindow: Hann(default)/Hamming/Bartlett/Rectangular/Kaiser/Dolph\n"
                   "\t-W num\tWindow adjust parameter (-10 - 10); applies only to Kaiser/Dolph\n"
                   "\t-s\tSlack overlap of windows\n"
                   "\t-a\tSuppress axis lines\n"
                   "\t-r\tRaw spectrogram; no axes or legends\n"
                   "\t-l\tLight background\n"
                   "\t-m\tMonochrome\n"
                   "\t-h\tHigh colour\n"
                   "\t-p num\tPermute colours (1 - 6); default 1\n"
                   "\t-A\tAlternative, inferior, fixed colour-set (for compatibility only)\n"
                   "\t-t text\tTitle text\n"
                   "\t-c text\tComment text\n"
                   "\t-o text\tOutput file name; default `spectrogram.png'\n"
                   "\t-d time\tAudio duration to fit to X-axis; e.g. 1:00, 48\n"
                   "\t-S position\tStart the spectrogram at the given input position\n"
                   "\tText (ASCII) spectrogram, readable without a picture: -T, or -o FILE.txt,\n"
                   "\tor -o - for standard output. Rows are moments, columns frequency bands,\n"
                   "\tdigits loudness; on the right rms, balance, tones and onsets; tempo in the\n"
                   "\theader. With text, -x is the number of rows (default 64), -X rows per\n"
                   "\tsecond, -y the number of bands (default 32), -z the dB range of the 10\n"
                   "\tdigits, -Z a fixed top in dBFS, -t the first line, -c the last ('' removes),\n"
                   "\t-d and -S as above, and also:\n"
                   "\t-k\tChroma: 12 pitch classes C..B instead of bands\n"
                   "\t-M\tMusical: note names (A4), octave ruler from C, tempo in BPM\n"
                   "\t-N\tList the notes heard under the grid (a transcription)\n"
                   "\t-V\tFull header with band edges and dB levels\n"
                   "\t-P num\tTones listed per row; 0 hides them; default 3\n"
                   "\t-L num\tLowest frequency in Hz; default 65.41 (C2)\n"
                   "\t-H num\tHighest frequency in Hz; default 16744 (C10)\n"
                   "\t-g num\tBands between '|' separators; default an octave, 0 = none\n"
                   "\t-B\tNo left/right balance column\n"
                   "\t-F\tNo ```text fence around the grid",
    "stats": "[-b bits|-x bits|-s scale] [-w window-time]",
}


def _ошибка_эффекта(эффект, причина=None):
    текст = ""
    if причина:
        текст += "sox FAIL %s: %s\n" % (эффект, причина)
    текст += "sox FAIL %s: usage: %s\n" % (эффект, _ИСПОЛЬЗОВАНИЕ.get(эффект, ""))
    return _ОтказSox(текст, 1)


def _q_ширины(текст, частота):
    """Ширина полосы sox (0.707q, 1o, 100h, 1k) → добротность."""
    т = текст.strip().lower()
    try:
        if т.endswith("q"):
            return float(т[:-1])
        if т.endswith("o"):
            o = float(т[:-1])
            return math.sqrt(2 ** o) / (2 ** o - 1)
        if т.endswith("h"):
            return частота / float(т[:-1])
        if т.endswith("k"):
            return частота / (float(т[:-1]) * 1000)
        if т.endswith("s"):
            return 0.7071
        return float(т)
    except (ValueError, ZeroDivisionError):
        return None


def _эффект_sox(звук, имя, арг, контекст):
    """Один эффект sox над Sound. `контекст` — для stat/stats/spectrogram (вывод, файлы)."""
    ma = _ma()
    ч = _частота(звук)
    длина = _длительность(звук)
    if имя == "trim":
        if not арг:
            raise _ошибка_эффекта("trim")
        позиции = []
        прежняя = 0.0
        for i, а in enumerate(арг):
            if i == 0 or а.startswith(("=", "-")):
                p = _время_sox(а, ч, длина)
            else:
                d = _время_sox(а, ч, длина)
                p = None if d is None else прежняя + d
            if p is None:
                raise _ОтказSox("sox FAIL trim: Error parsing position %d\nsox FAIL trim: usage: "
                                "{position}\n" % (i + 1), 1)
            позиции.append(p)
            прежняя = p
        if len(позиции) % 2:
            позиции.append(None)
        куски = [_срез(звук, позиции[k], позиции[k + 1]) for k in range(0, len(позиции), 2)]
        return _склеить(куски) if len(куски) > 1 else куски[0]
    if имя in ("norm", "gain"):
        нормировать = имя == "norm"
        дб = 0.0
        for а in арг:
            if а == "-n":
                нормировать = True
            elif а in ("-e", "-b", "-B", "-r", "-l", "-h"):
                continue
            else:
                try:
                    дб = float(а)
                except ValueError:
                    raise _ошибка_эффекта(имя)
        if нормировать:
            пик = _пик(звук)
            if пик <= 0:
                return звук
            return _громкость(_к_формату(звук, "f32"), 10 ** (дб / 20.0) / пик)
        return _громкость(_к_формату(звук, "f32"), 10 ** (дб / 20.0))
    if имя == "vol":
        if not арг:
            raise _ошибка_эффекта("vol")
        т = арг[0].lower()
        тип = арг[1].lower() if len(арг) > 1 else "amplitude"
        try:
            if т.endswith("db"):
                множ = 10 ** (float(т[:-2]) / 20.0)
            elif тип.startswith("d"):
                множ = 10 ** (float(т) / 20.0)
            elif тип.startswith("p"):
                множ = math.sqrt(float(т))
            else:
                множ = float(т)
        except ValueError:
            raise _ошибка_эффекта("vol")
        return _громкость(_к_формату(звук, "f32"), множ)
    if имя == "channels":
        try:
            n = int(арг[0])
        except (IndexError, ValueError):
            raise _ошибка_эффекта("channels")
        return _к_каналам(звук, n)
    if имя == "remix":
        if not арг:
            raise _ошибка_эффекта("remix")
        вых = []
        for а in арг:
            if а in ("-m", "-a", "-p"):
                continue
            if а == "-":
                вых.append(list(range(звук.track_count)))
                continue
            if а == "0":
                вых.append([])
                continue
            номера = []
            for кусок in а.split(","):
                кусок = кусок.rstrip("vpi0123456789.").strip() or кусок
                base = "".join(с for с in кусок.split("v")[0] if с.isdigit() or с == "-")
                if "-" in base:
                    a, _, b = base.partition("-")
                    try:
                        номера += list(range(int(a or 1) - 1, int(b or звук.track_count)))
                    except ValueError:
                        raise _ошибка_эффекта("remix")
                else:
                    try:
                        н = int(base) - 1
                    except ValueError:
                        raise _ошибка_эффекта("remix")
                    if not 0 <= н < звук.track_count:
                        raise _ОтказSox("sox FAIL remix: too few input channels\n", 1)
                    номера.append(н)
            вых.append(номера)
        дорожки = []
        for номера in вых:
            if not номера:
                дорожки.append(ma.make_track(_отсчётов(звук), ч, "f32"))
            elif len(номера) == 1:
                дорожки.append(_к_формату(_новый_звук([звук.tracks[номера[0]]]), "f32").tracks[0])
            else:
                часть = _новый_звук([звук.tracks[н] for н in номера])
                дорожки.append(_к_формату(ma.remix_channels(часть, "mono"), "f32").tracks[0])
        return _новый_звук(дорожки)
    if имя == "rate":
        числа = [а for а in арг if not а.startswith("-")]
        if not числа:
            raise _ошибка_эффекта("rate")
        т = числа[-1].lower()
        try:
            новая = float(т[:-1]) * 1000 if т.endswith("k") else float(т)
        except ValueError:
            raise _ОтказSox("sox FAIL rate: usage: %s\n" % _ИСПОЛЬЗОВАНИЕ["rate"], 1)
        return _к_частоте(звук, int(round(новая)))
    if имя == "speed":
        if not арг:
            raise _ошибка_эффекта("speed")
        т = арг[0].lower()
        try:
            множ = 2 ** (float(т[:-1]) / 1200.0) if т.endswith("c") else float(т)
        except ValueError:
            raise _ошибка_эффекта("speed")
        if множ <= 0:
            raise _ошибка_эффекта("speed")
        # быстрее в множ раз: пересчитать к частоте ч/множ и считать её прежней
        пересчитано = _к_частоте(звук, max(1, int(round(ч / множ))))
        return _новый_звук(_с_частотой(д, ч) for д in пересчитано.tracks)
    if имя == "reverse":
        return _новый_звук(ma.reverse_time(д) for д in звук.tracks)
    if имя == "repeat":
        try:
            n = int(арг[0]) if арг else 1
        except ValueError:
            raise _ошибка_эффекта("repeat")
        return _склеить([звук] * (n + 1))
    if имя == "pad":
        if not арг:
            raise _ошибка_эффекта("pad")
        try:
            до = _время_sox(арг[0], ч) if "@" not in арг[0] else None
            после = _время_sox(арг[1], ч) if len(арг) > 1 else 0.0
        except IndexError:
            raise _ошибка_эффекта("pad")
        if до is None and "@" not in арг[0] or после is None:
            raise _ошибка_эффекта("pad")
        ф = звук.tracks[0].sample_format
        if "@" in арг[0]:
            длина_, _, где = арг[0].partition("@")
            д = _время_sox(длина_, ч)
            п = _время_sox(где, ч, длина)
            if д is None or п is None:
                raise _ошибка_эффекта("pad")
            return _склеить([_срез(звук, 0, п), _тишина(д, ч, звук.track_count, ф),
                             _срез(звук, п, None)])
        return _склеить([_тишина(до, ч, звук.track_count, ф), звук,
                         _тишина(после, ч, звук.track_count, ф)])
    if имя == "fade":
        аа = list(арг)
        if аа and аа[0] in ("q", "h", "t", "l", "p"):
            аа.pop(0)          # вид кривой: у fade_in/fade_out либы — линейная
        if not аа:
            raise _ошибка_эффекта("fade")
        вход_ = _время_sox(аа[0], ч)
        стоп = _время_sox(аа[1], ч, длина) if len(аа) > 1 else None
        выход_ = _время_sox(аа[2], ч) if len(аа) > 2 else (вход_ if len(аа) > 1 else 0.0)
        if вход_ is None or (len(аа) > 1 and стоп is None) or выход_ is None:
            raise _ошибка_эффекта("fade")
        if стоп is not None and стоп == 0:
            стоп = длина
        итог = звук
        if вход_:
            итог = ma.fade_in(итог, вход_ * 1000.0)
        if стоп is not None and выход_:
            итог = _склеить([_срез(итог, 0, стоп)])
            итог = ma.fade_out(итог, выход_ * 1000.0)
        return итог
    if имя in ("highpass", "lowpass"):
        аа = [а for а in арг if а not in ("-1", "-2")]
        try:
            f = float(аа[0].lower().rstrip("k")) * (1000 if аа[0].lower().endswith("k") else 1)
        except (IndexError, ValueError):
            raise _ошибка_эффекта(имя)
        q = _q_ширины(аа[1], f) if len(аа) > 1 else 0.7071
        if q is None:
            raise _ошибка_эффекта(имя)
        return _биквад(звук, имя, f, q)
    if имя in ("bass", "treble"):
        try:
            g = float(арг[0])
            f = float(арг[1]) if len(арг) > 1 else (100.0 if имя == "bass" else 3000.0)
        except (IndexError, ValueError):
            raise _ошибка_эффекта(имя)
        return _биквад(звук, "lowshelf" if имя == "bass" else "highshelf", f, 0.7071, g)
    if имя == "equalizer":
        try:
            f = float(арг[0])
            q = _q_ширины(арг[1], f)
            g = float(арг[2])
        except (IndexError, ValueError):
            raise _ошибка_эффекта("equalizer")
        if q is None:
            raise _ошибка_эффекта("equalizer")
        return _биквад(звук, "peak", f, q, g)
    if имя == "silence":
        return _silence_sox(звук, арг)
    if имя == "synth":
        return _synth_sox(звук, арг, контекст)
    if имя == "dither":
        return звук
    if имя == "spectrogram":
        контекст.setdefault("спектрограммы", []).append((_опции_спектра(арг), звук))
        return звук
    if имя in ("stat", "stats"):
        контекст.setdefault("отчёты", []).append((имя, звук))
        return звук
    raise _ошибка_эффекта(имя)


def _silence_sox(звук, арг):
    аа = list(арг)
    оставить = False
    if аа and аа[0] == "-l":
        оставить = True
        аа.pop(0)
    if not аа:
        raise _ошибка_эффекта("silence")
    try:
        выше = int(аа[0])
    except ValueError:
        raise _ошибка_эффекта("silence")
    ч = _частота(звук)
    длина = _длительность(звук)
    начало, конец = 0.0, длина
    if выше > 0:
        if len(аа) < 3:
            raise _ошибка_эффекта("silence")
        д = _время_sox(аа[1], ч)
        порог = _порог_sox(аа[2])
        if д is None or порог is None:
            raise _ошибка_эффекта("silence")
        куски = _куски(звук, порог, "above")
        if not куски:
            return _срез(звук, 0, 0)
        начало = куски[0][0]
        аа = аа[3:]
    else:
        аа = аа[1:]
    if аа:
        try:
            ниже = int(аа[0])
        except ValueError:
            raise _ошибка_эффекта("silence")
        if len(аа) < 3:
            raise _ошибка_эффекта("silence")
        д = _время_sox(аа[1], ч)
        порог = _порог_sox(аа[2])
        if д is None or порог is None:
            raise _ошибка_эффекта("silence")
        тихие = [к for к in _куски(звук, порог, "below") if к[1] - к[0] >= д and к[0] > начало]
        if ниже > 0 and тихие:
            т = тихие[0]
            конец = т[1] if оставить else т[0]
        elif ниже < 0 and тихие:
            куски, прежний = [], начало
            for т in тихие:
                куски.append(_срез(звук, прежний, т[0] + (д if оставить else 0.0)))
                прежний = т[1]
            куски.append(_срез(звук, прежний, длина))
            return _склеить(куски)
    return _срез(звук, начало, конец)


def _synth_sox(звук, арг, контекст):
    ma = _ma()
    аа = [а for а in арг if а not in ("-n",)]
    типы = {"sine": "sine", "square": "square", "triangle": "triangle", "sawtooth": "saw"}
    длина = None
    if аа and аа[0] not in типы and аа[0] not in ("whitenoise", "pinknoise", "brownnoise",
                                                   "noise", "trapezium", "exp", "pluck"):
        длина = _время_sox(аа[0], _частота(звук))
        if длина is None:
            raise _ошибка_эффекта("synth")
        аа = аа[1:]
    if not аа or аа[0] not in типы:
        raise _ошибка_эффекта("synth")
    тип = типы[аа[0]]
    тон = 440.0
    if len(аа) > 1:
        т = аа[1].lower()
        try:
            тон = float(т[:-1]) * 1000 if т.endswith("k") else float(т)
        except ValueError:
            raise _ошибка_эффекта("synth")
    ч = _частота(звук)
    if длина is None or длина == 0:
        длина = _длительность(звук)
    n = int(round(длина * ч))
    if not 0 < тон < ч / 2.0:
        raise _ОтказSox("sox FAIL synth: frequency must be less than half the sample rate\n", 1)
    дорожка = ma.synth(тип, тон, n, ч, "f32", amplitude=1.0)
    return _новый_звук([дорожка] * max(1, звук.track_count))


def _опции_спектра(арг):
    """Опции эффекта spectrogram: картинки (как у sox) и текста (-T и его ручки)."""
    оп = {"x": None, "y": None, "z": 120.0, "o": None, "r": False, "t": None, "c": None,
          "m": False, "l": False, "X": None, "Z": None, "d": None, "S": None,
          "T": False, "k": False, "M": False, "N": False, "V": False, "P": None, "F": False,
          "L": None, "H": None, "g": None, "B": False}
    со_значением = ("-x", "-y", "-z", "-o", "-t", "-c", "-X", "-Y", "-Z", "-q", "-w", "-W", "-p",
                    "-d", "-S", "-P", "-L", "-H", "-g")
    i = 0
    while i < len(арг):
        а = арг[i]
        i += 1
        if а in со_значением:
            if i >= len(арг):
                raise _ошибка_эффекта("spectrogram")
            з = арг[i]
            i += 1
            try:
                if а in ("-x", "-y", "-P", "-g"):
                    оп[а[1]] = int(з)
                elif а in ("-z", "-X", "-Z", "-L", "-H"):
                    оп[а[1]] = float(з)
                elif а in ("-o", "-t", "-c", "-d", "-S"):
                    оп[а[1]] = з
            except ValueError:
                raise _ошибка_эффекта("spectrogram")
        elif а in ("-r", "-m", "-l", "-a", "-h", "-s", "-A", "-T", "-k", "-M", "-N", "-V",
                   "-F", "-B"):
            оп[а[1]] = True
        else:
            raise _ошибка_эффекта("spectrogram")
    if оп["o"] is not None and (оп["o"] == "-" or оп["o"].lower().endswith(".txt")):
        оп["T"] = True
    if оп["o"] is None:
        оп["o"] = "spectrogram.txt" if оп["T"] else "spectrogram.png"
    return оп


def _кусок_спектра(звук, оп):
    """-S начало и -d длительность эффекта spectrogram → кусок звука (секунды)."""
    ч = _частота(звук)
    длина = _длительность(звук)
    начало = _время_sox(оп["S"], ч, длина) if оп["S"] else 0.0
    if начало is None:
        raise _ошибка_эффекта("spectrogram")
    конец = None
    if оп["d"]:
        д = _время_sox(оп["d"], ч)
        if д is None:
            raise _ошибка_эффекта("spectrogram")
        конец = начало + д
    return начало, конец


def _текст_sox(звук, оп):
    """spectrogram -T: текстовая спектрограмма microaudio по опциям sox."""
    начало, конец = _кусок_спектра(звук, оп)
    свойства = {"mode": "chroma" if оп["k"] else "spectrum", "musical": оп["M"],
                "notes_summary": оп["N"], "verbose": оп["V"], "fence": not оп["F"]}
    if оп["y"]:
        свойства["columns"] = оп["y"]
    if оп["P"] is not None:
        свойства["peaks"] = оп["P"]
    if оп["L"] is not None:
        свойства["min_freq"] = оп["L"]
    if оп["H"] is not None:
        свойства["max_freq"] = оп["H"]
    if оп["g"] is not None:
        свойства["group"] = оп["g"]
    if оп["z"] != 120.0:
        свойства["chroma_step" if оп["k"] else "db_step"] = оп["z"] / 10.0
    if оп["Z"] is not None:
        свойства["db_mode"] = "fixed"
        свойства["db_ceiling"] = оп["Z"]
    if оп["B"]:
        свойства["balance"] = False
    if оп["t"] is not None:
        свойства["title"] = оп["t"]
    if оп["c"] is not None:
        свойства["footer"] = оп["c"]
    ручки = {"start_ms": начало * 1000.0}
    if конец is not None:
        ручки["end_ms"] = конец * 1000.0
    if оп["x"] is not None:
        if оп["x"] < 1:
            raise _ОтказSox("sox FAIL spectrogram: -x (rows) must be at least 1\n", 1)
        ручки["rows"] = оп["x"]
    elif оп["X"] is not None:
        if оп["X"] <= 0:
            raise _ОтказSox("sox FAIL spectrogram: -X (rows per second) must be above 0\n", 1)
        ручки["row_ms"] = 1000.0 / оп["X"]
    try:
        return _текст_звука(звук, свойства, **ручки)
    except _ПлохойТекст as e:
        raise _ОтказSox("sox FAIL spectrogram: %s\n" % e, 1)


def _stat_sox(звук):
    """Отчёт эффекта stat (sox) по первому каналу смеси — как у sox для моно."""
    import array
    смесь = _к_формату(_к_каналам(звук, 1), "f32")
    a = array.array("f")
    a.frombytes(bytes(смесь.tracks[0].samples))
    n = len(a)
    if not n:
        return ""
    макс, мин = max(a), min(a)
    сумма_abs = sum(abs(x) for x in a)
    сумма = sum(a)
    сумма_кв = sum(x * x for x in a)
    дельты = [abs(a[i] - a[i - 1]) for i in range(1, n)] or [0.0]
    пересечений = sum(1 for i in range(1, n) if (a[i - 1] < 0) != (a[i] < 0))
    rms = math.sqrt(сумма_кв / n)
    rms_d = math.sqrt(sum(x * x for x in дельты) / len(дельты))
    частота = int(round(пересечений / 2.0 / (n / float(_частота(звук))))) if n else 0
    пик = max(abs(макс), abs(мин))
    return ("Samples read:      %12d\nLength (seconds):  %12.6f\nScaled by:         %12.1f\n"
            "Maximum amplitude: %12.6f\nMinimum amplitude: %12.6f\nMidline amplitude: %12.6f\n"
            "Mean    norm:      %12.6f\nMean    amplitude: %12.6f\nRMS     amplitude: %12.6f\n"
            "Maximum delta:     %12.6f\nMinimum delta:     %12.6f\nMean    delta:     %12.6f\n"
            "RMS     delta:     %12.6f\nRough   frequency: %12d\nVolume adjustment: %12.3f\n" % (
                n * звук.track_count, n / float(_частота(звук)), 2147483647.0, макс, мин,
                (макс + мин) / 2, сумма_abs / n, сумма / n, rms, max(дельты), min(дельты),
                sum(дельты) / len(дельты), rms_d, частота, 1.0 / пик if пик else 0.0))


def _stats_sox(звук):
    """Отчёт эффекта stats (sox): одна колонка на канал, если их больше одного."""
    import array
    колонки = []
    for д in _к_формату(звук, "f32").tracks:
        a = array.array("f")
        a.frombytes(bytes(д.samples))
        n = len(a) or 1
        пик = max((abs(x) for x in a), default=0.0)
        rms = math.sqrt(sum(x * x for x in a) / n)
        окно = max(1, int(0.05 * _частота(звук)))
        окна = [math.sqrt(sum(x * x for x in a[i:i + окно]) / float(len(a[i:i + окно])))
                for i in range(0, len(a), окно) if len(a[i:i + окно]) == окно] or [rms]
        pk_count = sum(1 for x in a if abs(x) >= пик) if пик else 0

        def дб(v):
            return "%.2f" % (20 * math.log10(v)) if v > 0 else "-inf"
        колонки.append({
            "DC offset": "%.6f" % (sum(a) / n), "Min level": "%.6f" % min(a, default=0.0),
            "Max level": "%.6f" % max(a, default=0.0), "Pk lev dB": дб(пик),
            "RMS lev dB": дб(rms), "RMS Pk dB": дб(max(окна)), "RMS Tr dB": дб(min(окна)),
            "Crest factor": "%.2f" % (пик / rms) if rms else "-",
            "Flat factor": "%.2f" % 0.0, "Pk count": _sigfigs3(pk_count).replace(" ", ""),
            "Bit-depth": "16/16", "Num samples": _sigfigs3(len(a)),
            "Length s": "%.3f" % (len(a) / float(_частота(звук))), "Scale max": "1.000000",
            "Window s": "0.050"})
    порядок = list(колонки[0].keys())
    if len(колонки) == 1:
        return "".join("%-12s%s\n" % (к, колонки[0][к]) for к in порядок)
    общие = dict(колонки[0])
    строки = ["             Overall     " + "     ".join(("Left", "Right", "Ch3", "Ch4")[:len(колонки)])]
    for к in порядок:
        строки.append("%-12s%9s" % (к, общие[к]) + "".join("%11s" % к_[к] for к_ in колонки))
    return "\n".join(строки) + "\n"


def _разобрать_sox(слова):
    """Строка sox → (глобальные, файлы [(имя, опции)], эффекты [(имя, аргументы)])."""
    с_значением = {"-t", "--type", "-r", "--rate", "-c", "--channels", "-b", "--bits", "-e",
                   "--encoding", "-v", "--volume", "-C", "--compression", "--combine",
                   "--buffer", "--input-buffer", "--temp", "--effects-file", "--plot",
                   "--replay-gain", "--comment", "--add-comment", "--comment-file", "--endian",
                   "--help-effect", "--help-format"}
    глобальные = {"--norm", "-q", "--no-show-progress", "-S", "--show-progress", "-G",
                  "--guard", "-D", "--no-dither", "-m", "-M", "-T", "--clobber",
                  "--no-clobber", "-R", "--single-threaded", "--multi-threaded", "--magic",
                  "--no-glob", "--ignore-length"}
    г, файлы, эффекты, опции = {}, [], [], []
    i = 0
    while i < len(слова):
        с = слова[i]
        i += 1
        if эффекты:
            if с in _ЭФФЕКТЫ_SOX:
                эффекты.append((с, []))
            else:
                эффекты[-1][1].append(с)
            continue
        if с in _ЭФФЕКТЫ_SOX and len(файлы) >= 1:
            эффекты.append((с, []))
            continue
        if с.startswith("--norm"):
            г["norm"] = с.partition("=")[2] or "0"
        elif с in с_значением:
            if i >= len(слова):
                raise _ОтказSox("sox FAIL sox: option `%s' requires an argument\n" % с.lstrip("-"), 1)
            з = слова[i]
            i += 1
            if с == "--combine":
                г["combine"] = з
            elif с in ("--help-effect", "--help-format"):
                г[с] = з
            else:
                опции.append((с, з))
        elif с in глобальные:
            г[с] = True
        elif с.startswith("-V"):
            continue
        elif с in ("-n", "--null"):
            файлы.append(("-n", опции))
            опции = []
        elif с in ("-L", "-B", "-x", "-N", "-X", "-s", "-u", "-f", "-U", "-A", "-a", "-i", "-g",
                   "-1", "-2", "-3", "-4", "-8"):
            continue
        else:
            файлы.append((с, опции))
            опции = []
    return г, файлы, эффекты


def _опция(опции, *имена):
    итог = None
    for о, з in опции:
        if о in имена:
            итог = з
    return итог


def _trim_одним_куском(арг, частота, отсчётов):
    """trim одной парой позиций → (начало, конец) секунд; иначе None (тогда trim — эффектом).
    Позиции считаются ровно как в эффекте trim — по длине звука."""
    if not арг or len(арг) > 2 or not частота:
        return None
    длина = отсчётов / float(частота)
    начало = _время_sox(арг[0], частота, длина)
    if начало is None:
        return None
    if len(арг) == 1:
        return начало, None
    а = арг[1]
    if а.startswith(("=", "-")):
        конец = _время_sox(а, частота, длина)
    else:
        d = _время_sox(а, частота, длина)
        конец = None if d is None else начало + d
    if конец is None:
        return None
    return начало, конец


def _перекодировать_кусками(ф, кодер, формат, писать, ход):
    """(в рабочем потоке) Файл блоками → кодер → `писать(байты)` пачками по ~1 МиБ."""
    ma = _ma()
    файл = ma.open_file(ф.источник, block_samples=_БЛОК)
    пачка = bytearray()
    try:
        for блок in файл:
            дорожки = list(блок.tracks)
            if формат is not None and дорожки[0].sample_format != формат:
                дорожки = [ma.convert(д, формат) for д in дорожки]
            пачка += кодер.write(дорожки)
            ход("encode_audio", round((блок.start_sample + блок.sample_count) * 1000 / блок.sample_rate))
            if len(пачка) >= 1 << 20:
                писать(bytes(пачка))
                пачка = bytearray()
        пачка += кодер.finish()
        писать(bytes(пачка))
    finally:
        файл.close()


class _НеЗаписалось(Exception):
    pass


async def _sox_кусками(ctx, ф, биты_входа, тип_вых, оп_вых, выход):
    """sox in out без эффектов — кусками. None — этот случай кусками не идёт (смена частоты,
    каналов, mp3 не на частоте кодера): тогда прежний путь целиком. Выход байт в байт тот же."""
    ma = _ma()
    частота, каналов = ф.частота_звука, ф.каналов_звука
    r = _опция(оп_вых, "-r", "--rate")
    c = _опция(оп_вых, "-c", "--channels")
    b = _опция(оп_вых, "-b", "--bits")
    e = _опция(оп_вых, "-e", "--encoding")
    try:
        if r is not None and int(float(r.lower().replace("k", "e3"))) != частота:
            return None
        if c is not None and int(c) != каналов:
            return None
    except ValueError:
        return None
    if тип_вых == "mp3":
        if каналов > 2 or частота not in MP3_ЧАСТОТЫ:
            return None
        сжатие = _опция(оп_вых, "-C", "--compression")
        кбит = None
        if сжатие is not None:
            try:
                кбит = _ближайший_битрейт(int(float(сжатие)), 44100)
            except ValueError:
                кбит = None
        битрейт = кбит or 128 if частота == 44100 else кбит
        опции = {"bitrate": int(битрейт)} if битрейт else {}
        формат = None
        try:
            кодер = ma.open_encoder("mp3", sample_rate=частота, channels=каналов, options=опции)
        except ma.AudioError as о:
            raise _ОтказSox("sox FAIL formats: can't open output file `%s': %s\n" % (выход, о))
    else:
        биты = int(b) if b is not None else биты_входа
        формат = "f32" if (e or "").startswith("float") else \
            {8: "u8", 16: "s16", 24: "s24", 32: "s32"}.get(биты, "s16")
        кодер = ma.open_encoder("wav", sample_rate=частота, channels=каналов,
                                sample_format=формат, total_samples=ф.отсчётов)
    первый = [True]

    def писать(данные):
        метод = "write" if первый[0] else "append"
        первый[0] = False
        беда = ctx.синхронно(метод, [{"path": выход, "bytes": данные}])[0]
        if беда:
            raise _НеЗаписалось(беда)

    try:
        ctx.ход("encode_audio")
        await asyncio.to_thread(_перекодировать_кусками, ф, кодер, формат, писать, ctx.ход)
    except _НеЗаписалось as о:
        raise _ОтказSox("sox FAIL formats: can't open output file `%s': %s\n" % (выход, о))
    except ma.AudioError:
        raise _ОтказSox("sox FAIL formats: can't open input file `%s': could not open input "
                        "file\n" % ф.имя)
    return 0


@command(
    "sox",
    description="Sound processing: convert, cut (trim), normalise (norm, gain -n), join files, "
                "change rate and channels, fade, speed, filters, synth tones, spectrogram as "
                "PNG or as text you can read (spectrogram -T, or -o out.txt / -o -), stats. "
                "sox [opts] infile... outfile [effect [args]]...",
    result_codes=(0, 1, 2),
    numeric_shorthand="s_num",
    flags=[Flag(ф, param="s_" + ф.lstrip("-").replace("-", "_"), takes_value=т, repeatable=True)
           for ф, т in (("-t", True), ("--type", True), ("-r", True), ("--rate", True),
                        ("-c", True), ("--channels", True), ("-b", True), ("--bits", True),
                        ("-e", True), ("--encoding", True), ("-v", True), ("--volume", True),
                        ("-C", True), ("--compression", True), ("--combine", True),
                        ("--buffer", True), ("--help-effect", True), ("--help-format", True),
                        ("--comment", True), ("--endian", True), ("--plot", True),
                        ("--norm", False), ("-q", False), ("--no-show-progress", False),
                        ("-S", False), ("--show-progress", False), ("-G", False),
                        ("--guard", False), ("-D", False), ("--no-dither", False),
                        ("-m", False), ("-M", False), ("-T", False), ("--clobber", False),
                        ("--no-clobber", False), ("-R", False), ("-n", False),
                        ("--null", False), ("-V", False), ("-L", False), ("-B", False),
                        ("-x", False), ("-N", False), ("-X", False), ("--i", False),
                        ("--info", False), ("-h", False), ("--help", False),
                        ("--version", False), ("-l", False), ("-o", True), ("-y", True),
                        ("-z", True), ("-Y", True), ("-Z", True), ("-a", False),
                        ("-s", False), ("-w", True), ("-d", True), ("-p", True),
                        ("-j", True), ("-u", False), ("-f", False), ("-k", False),
                        ("-F", False), ("-P", True), ("-H", True), ("-g", True),
                        ("--ignore-length", False), ("--single-threaded", False),
                        ("--multi-threaded", False))],
)
class Sox(_Файлы):
    _команда = "sox"

    @main
    async def run(self, ctx, *words, **_):
        # тело — в своём потоке: либы читают файл окнами синхронно (см. _в_потоке)
        return await _в_потоке(ctx, self._тело, *words)

    async def _тело(self, ctx, *words):
        слова = _слова(ctx)
        if "--i" in слова or "--info" in слова:
            return await _soxi(ctx, [с for с in слова if с not in ("--i", "--info")], "sox")
        if "--version" in слова:
            ctx.write(ВЕРСИЯ_SOX)
            return 0
        if слова and слова[0] in ("-h", "--help"):
            ctx.write(ВЕРСИЯ_SOX + _СПРАВКА_SOX)
            return 0
        try:
            return await self._работа(ctx, слова)
        except _ОтказSox as о:
            ctx.write_error(о.текст)
            return о.код

    async def _работа(self, ctx, слова):
        г, файлы, эффекты = _разобрать_sox(слова)
        if "--help-effect" in г:
            имя = г["--help-effect"]
            имена = _ЭФФЕКТЫ_SOX if имя == "all" else [имя]
            текст = ВЕРСИЯ_SOX + "\nEffect usage:\n\n"
            for и in имена:
                if и not in _ЭФФЕКТЫ_SOX:
                    raise _ОтказSox("sox FAIL sox: effect `%s' does not exist!\n" % и, 1)
                текст += "%s %s\n\n" % (и, _ИСПОЛЬЗОВАНИЕ.get(и, ""))
            ctx.write(текст)
            return 0
        if len(файлы) < 2:
            ctx.write(ВЕРСИЯ_SOX + "\n" + _СПРАВКА_SOX)
            raise _ОтказSox("sox FAIL sox: Not enough input filenames specified\n", 1)
        входы, (выход, оп_вых) = файлы[:-1], файлы[-1]
        # входы: открываются с конца, как у sox
        открытые = [None] * len(входы)
        for i in range(len(входы) - 1, -1, -1):
            имя, оп = входы[i]
            if имя == "-n":
                частота = int(float((_опция(оп, "-r", "--rate") or "48000").lower().replace(
                    "k", "e3")))
                каналов = int(_опция(оп, "-c", "--channels") or 1)
                открытые[i] = (_тишина(0, частота, каналов, "f32"), 32)
                continue
            ф, данные, беда = await _открыть_sox(ctx, имя)
            if беда:
                raise _ОтказSox(беда)
            громк = _опция(оп, "-v", "--volume")
            if громк is not None:
                try:
                    float(громк)
                except ValueError:
                    raise _ОтказSox("sox FAIL sox: Volume value `%s' is not a number\n" % громк, 1)
            биты = ф.дорожки[0].биты if ф.контейнер in ("wav", "flac") and ф.дорожки[0].биты else 16
            # Звук ещё не декодирован: сначала решается, нужен ли он целиком (ниже).
            открытые[i] = (ф, биты)
        # вид выхода
        тип_вых = _опция(оп_вых, "-t", "--type")
        if выход == "-n":
            тип_вых = "null"
        elif тип_вых is None:
            if выход == "-":
                raise _ОтказSox("sox FAIL sox: Can't determine type of output file `-'\n", 1)
            тип_вых = posixpath.splitext(выход)[1].lower().lstrip(".")
            if not тип_вых:
                raise _ОтказSox("sox FAIL formats: can't determine type of `%s'\n" % выход)
        тип_вых = {"wave": "wav"}.get(тип_вых, тип_вых)
        if тип_вых != "null" and тип_вых not in _ПИШЕТ_SOX:
            raise _ОтказSox("sox FAIL formats: no handler for file extension `%s'\n" % тип_вых)
        # Один файл без эффектов → кусками: блок за блоком в кодер и на диск.
        if len(входы) == 1 and isinstance(открытые[0][0], _Файл) and \
                открытые[0][0].источник is not None and not эффекты and "norm" not in г and \
                _опция(входы[0][1], "-v", "--volume") is None and \
                тип_вых in ("wav", "mp3") and выход != "-":
            код = await _sox_кусками(ctx, открытые[0][0], открытые[0][1], тип_вых, оп_вых, выход)
            if код is not None:
                return код
        # Звук входов. trim первым эффектом у единственного входа — декодируется только отрезок.
        for i, (о, биты) in enumerate(открытые):
            if not isinstance(о, _Файл):
                continue
            начало = конец = None
            if len(входы) == 1 and эффекты and эффекты[0][0] == "trim":
                границы = _trim_одним_куском(эффекты[0][1], о.частота_звука, о.отсчётов)
                if границы is not None:
                    начало, конец = границы
                    эффекты = эффекты[1:]
            try:
                звук = await _звук_файла(о, начало, конец, ctx.ход)
            except (_БитыйВход, _НетВозможности):
                raise _ОтказSox("sox FAIL formats: can't open input file `%s': could not open "
                                "input file\n" % о.имя)
            громк = _опция(входы[i][1], "-v", "--volume")
            if громк is not None:
                звук = _громкость(_к_формату(звук, "f32"), float(громк))
            открытые[i] = (звук, биты)
        звуки = [з for з, _ in открытые]
        биты_входа = открытые[0][1]
        режим = г.get("combine", "concatenate")
        if г.get("-m"):
            режим = "mix"
        if г.get("-M"):
            режим = "merge"
        if len(звуки) > 1:
            if режим in ("concatenate", "sequence"):
                for з in звуки[1:]:
                    if _частота(з) != _частота(звуки[0]):
                        raise _ОтказSox("sox FAIL sox: Input files must have the same sample-rate\n", 1)
                    if з.track_count != звуки[0].track_count:
                        raise _ОтказSox("sox FAIL sox: Input files must have the same # channels\n", 1)
                звук = _склеить(звуки)
            elif режим in ("mix", "mix-power"):
                for з in звуки[1:]:
                    if _частота(з) != _частота(звуки[0]):
                        raise _ОтказSox("sox FAIL sox: Input files must have the same sample-rate\n", 1)
                звук = _смешать(звуки)
            elif режим == "merge":
                длина = max(_длительность(з) for з in звуки)
                дорожки = []
                for з in звуки:
                    з = _склеить([з, _тишина(длина - _длительность(з), _частота(з),
                                            з.track_count, з.tracks[0].sample_format)])
                    дорожки += list(_к_формату(з, "f32").tracks)
                звук = _новый_звук(дорожки)
            else:
                raise _ОтказSox("sox FAIL sox: invalid --combine method `%s'\n" % режим, 1)
        else:
            звук = звуки[0]
        контекст = {}
        ctx.ход("process")
        for имя, арг in эффекты:
            звук = _эффект_sox(звук, имя, арг, контекст)
        if "norm" in г:
            пик = _пик(звук)
            if пик > 0:
                звук = _громкость(_к_формату(звук, "f32"), 10 ** (float(г["norm"]) / 20.0) / пик)
        # формат выхода
        r = _опция(оп_вых, "-r", "--rate")
        c = _опция(оп_вых, "-c", "--channels")
        b = _опция(оп_вых, "-b", "--bits")
        e = _опция(оп_вых, "-e", "--encoding")
        try:
            if c is not None:
                звук = _к_каналам(звук, int(c))
            if r is not None:
                звук = _к_частоте(звук, int(float(r.lower().replace("k", "e3"))))
        except ValueError:
            raise _ОтказSox("sox FAIL sox: Rate value `%s' is not a positive number\n" % r, 1)
        # отчёты и спектрограммы
        for имя, з in контекст.get("отчёты", []):
            ctx.write_error(("\n" if имя == "stat" else "") +
                            (_stat_sox(з) if имя == "stat" else _stats_sox(з)))
        for оп, з in контекст.get("спектрограммы", []):
            if оп["T"]:
                текст = _текст_sox(з, оп).encode("utf-8")
                if оп["o"] == "-":
                    ctx.write(текст)
                    continue
                беда = await _записать(ctx, оп["o"], текст)
                if беда:
                    raise _ОтказSox("sox FAIL spectrogram: can't create output file `%s': %s\n"
                                    % (оп["o"], беда))
                continue
            начало, конец = _кусок_спектра(з, оп)
            з = _срез(з, начало, конец)
            пв = 2 * оп["y"] + 1 if оп["y"] else 513
            лист = _лист_спектра(з, оп["x"] or 800, пв, "sox", оп["z"], оп["t"], оп["c"],
                                 оп["r"], оп["l"], оп["m"])
            беда = await _записать(ctx, оп["o"], _png(лист))
            if беда:
                raise _ОтказSox("sox FAIL spectrogram: can't create output file `%s': %s\n"
                                % (оп["o"], беда))
        if тип_вых == "null":
            return 0
        if тип_вых == "mp3":
            сжатие = _опция(оп_вых, "-C", "--compression")
            кбит = None
            if сжатие is not None:
                try:
                    кбит = _ближайший_битрейт(int(float(сжатие)), 44100)
                except ValueError:
                    кбит = None
            try:
                данные = _кодировать_mp3(звук, кбит or 128 if _частота(звук) == 44100 else кбит)
            except _НетВозможности as e:
                raise _ОтказSox("sox FAIL formats: can't open output file `%s': %s\n" % (выход, e))
        else:
            биты = int(b) if b is not None else биты_входа
            формат = "f32" if (e or "").startswith("float") else \
                {8: "u8", 16: "s16", 24: "s24", 32: "s32"}.get(биты, "s16")
            данные = _кодировать_wav(звук, формат)
        if выход == "-":
            ctx.write(данные)
            return 0
        беда = await _записать(ctx, выход, данные)
        if беда:
            raise _ОтказSox("sox FAIL formats: can't open output file `%s': %s\n" % (выход, беда))
        return 0


# ═════════════════════════ версии и справки ═════════════════════════

# Первое, чем модель проверяет утилиту, — `-version`, `--help`, `-list format` (трасса
# модулей 09.11): отказ на них она читает как «утилиты нет». Ответы сняты с настоящих
# утилит; справка — только по флагам, которые у команды есть. Обработка — обёрткой
# главного метода: флаги добавляются к объявлению, ответ уходит до разбора остального.
#
# Правило: формы флага; out/err — тексты; код; «одна» — только если других слов нет
# (`unzip -v` без архива — версия, с архивом — подробный список); пустые формы — команда
# без единого слова; «значение» — флаг со значением (`-list format`).

import inspect as _inspect_спр

from safeshell.declaration import Flag as _Flag_спр, declaration_of as _объявление_спр


def _ответ_справки(ctx, правило, значение=None):
    out, err, код = правило["out"], правило["err"], правило["код"]
    if правило.get("значение") is not None:
        if (значение or "").lower() == правило["значение"]:
            out = _ТЕКСТЫ_СПРАВОК.get("список", "")
        else:
            прог = _ПРЕФИКСЫ_СПРАВОК.get(правило["команда"], правило["команда"])
            известные = ("color", "configure", "delegate", "font", "format", "magic",
                         "module", "resource", "type")
            if (значение or "").lower() in известные:
                err = "%s: list type `%s' is not available; available: format\n" % (прог, значение)
            else:
                err = "%s: unrecognized list type `%s' @ error/%s.c/%sImageCommand/%s.\n" % (
                    прог, значение, правило["команда"], правило["команда"].capitalize(),
                    {"convert": 1979, "identify": 719}.get(правило["команда"], 0))
            out, код = "", 1
    if out:
        ctx.write(out)
    if err:
        ctx.write_error(_ТЕКСТЫ_СПРАВОК.get(err, err))
    return код


def _справки(cls, правила):
    д = _объявление_спр(cls)
    занятые = set(д.supported_forms())
    новые = []
    for i, пр in enumerate(правила):
        свои = [ф for ф in пр["формы"] if ф not in занятые]
        if свои:
            занятые.update(свои)
            новые.append(_Flag_спр(*свои, param="_спр%d" % i,
                                   takes_value=пр.get("значение") is not None,
                                   description=("Print version information" if any(
                                       "ver" in ф for ф in свои) else "Print help")))
    оригинал = д.main
    имена = [ф.param for ф in новые]

    async def главный(self, ctx, *слова, **kw):
        for имя in имена:
            kw.pop(имя, None)
        написано = [с for с in ctx.written if с.kind in ("flag", "plain")]
        for пр in правила:
            if not пр["формы"]:
                if not написано:
                    return _ответ_справки(ctx, пр)
                continue
            for i, с in enumerate(ctx.written):
                if с.kind == "flag" and с.text in пр["формы"]:
                    if пр["одна"] and len(написано) != 1:
                        break
                    значение = None
                    if i + 1 < len(ctx.written) and ctx.written[i + 1].kind == "value":
                        значение = ctx.written[i + 1].text
                    return _ответ_справки(ctx, пр, значение)
        итог = оригинал(self, ctx, *слова, **kw)
        if _inspect_спр.isawaitable(итог):
            итог = await итог
        return итог

    подпись = _inspect_спр.signature(оригинал)
    параметры = list(подпись.parameters.values())
    хвост = [п for п in параметры if п.kind is _inspect_спр.Parameter.VAR_KEYWORD]
    параметры = [п for п in параметры if п.kind is not _inspect_спр.Parameter.VAR_KEYWORD]
    параметры += [_inspect_спр.Parameter(имя, _inspect_спр.Parameter.KEYWORD_ONLY, default=None)
                  for имя in имена] + хвост
    главный.__signature__ = подпись.replace(parameters=параметры)
    главный.__name__ = оригинал.__name__
    главный.__safeshell_main__ = True
    setattr(cls, оригинал.__name__, главный)
    д.main = главный
    д.flags = tuple(д.flags) + tuple(новые)
    д.result_codes = frozenset(д.result_codes) | {пр["код"] for пр in правила} | (
        {1} if any(пр.get("значение") is not None for пр in правила) else set())


def _приложить_справки():
    for значение in list(globals().values()):
        if isinstance(значение, type):
            д = _объявление_спр(значение)
            if д is not None and д.cls is значение and д.name in _СПРАВКИ:
                правила = [dict(пр, команда=д.name) for пр in _СПРАВКИ[д.name]]
                _справки(значение, правила)

_СПРАВКИ = {'ffprobe': [{'формы': ['-h', '-?', '-help', '--help'],
              'out': 'Simple multimedia streams analyzer\n'
                     'usage: ffprobe [OPTIONS] INPUT_FILE\n'
                     '\n'
                     'Main options:\n'
                     '-h topic            show help\n'
                     '-? topic            show help\n'
                     '-help topic         show help\n'
                     '--help topic        show help\n'
                     '-version            show version\n'
                     '-loglevel loglevel  set logging level\n'
                     '-v loglevel         set logging level\n'
                     '-hide_banner hide_banner  do not show program banner\n'
                     '-f format           force format\n'
                     '-unit               show unit of the displayed values\n'
                     '-prefix             use SI prefixes for the displayed values\n'
                     '-byte_binary_prefix  use binary prefixes for byte units\n'
                     '-sexagesimal        use sexagesimal format HOURS:MM:SS.MICROSECONDS for time '
                     'units\n'
                     '-pretty             prettify the format of displayed values, make it more '
                     'human readable\n'
                     '-output_format format  set the output printing format (available formats '
                     'are: default, compact, csv, flat, ini, json, xml)\n'
                     '-print_format       alias for -output_format (deprecated)\n'
                     '-of format          alias for -output_format\n'
                     '-select_streams stream_specifier  select the specified streams\n'
                     '-show_error         show probing error\n'
                     '-show_format        show format/container info\n'
                     '-show_entries entry_list  show a set of specified entries\n'
                     '-show_programs      show programs info\n'
                     '-show_streams       show streams info\n'
                     '-count_frames       count the number of frames per stream\n'
                     '-count_packets      count the number of packets per stream\n'
                     '-i input_file       read specified file\n',
              'err': '@шапка_ffprobe',
              'код': 0,
              'одна': False,
              'значение': None}],
 'soxi': [{'формы': [],
           'out': 'soxi:      SoX v14.4.2\n'
                  '\n'
                  'Usage: soxi [-V[level]] [-T] [-t|-r|-c|-s|-d|-D|-b|-B|-p|-e|-a] infile1 ...\n'
                  '\n'
                  '-V[n]\tIncrement or set verbosity level (default is 2)\n'
                  '-T\tWith -s, -d or -D, display the total across all given files\n'
                  '\n'
                  '-t\tShow detected file-type\n'
                  '-r\tShow sample-rate\n'
                  '-c\tShow number of channels\n'
                  '-s\tShow number of samples (0 if unavailable)\n'
                  '-d\tShow duration in hours, minutes and seconds (0 if unavailable)\n'
                  '-D\tShow duration in seconds (0 if unavailable)\n'
                  '-b\tShow number of bits per sample (0 if not applicable)\n'
                  '-B\tShow the bitrate averaged over the whole file (0 if unavailable)\n'
                  '-p\tShow estimated sample precision in bits\n'
                  '-e\tShow the name of the audio encoding\n'
                  '-a\tShow file comments (annotations) if available\n'
                  '\n'
                  'With no options, as much information as is available is shown for\n'
                  'each given file.\n',
           'err': '',
           'код': 0,
           'одна': True,
           'значение': None},
          {'формы': ['-h', '--help'],
           'out': 'soxi:      SoX v14.4.2\n'
                  '\n'
                  'Usage: soxi [-V[level]] [-T] [-t|-r|-c|-s|-d|-D|-b|-B|-p|-e|-a] infile1 ...\n'
                  '\n'
                  '-V[n]\tIncrement or set verbosity level (default is 2)\n'
                  '-T\tWith -s, -d or -D, display the total across all given files\n'
                  '\n'
                  '-t\tShow detected file-type\n'
                  '-r\tShow sample-rate\n'
                  '-c\tShow number of channels\n'
                  '-s\tShow number of samples (0 if unavailable)\n'
                  '-d\tShow duration in hours, minutes and seconds (0 if unavailable)\n'
                  '-D\tShow duration in seconds (0 if unavailable)\n'
                  '-b\tShow number of bits per sample (0 if not applicable)\n'
                  '-B\tShow the bitrate averaged over the whole file (0 if unavailable)\n'
                  '-p\tShow estimated sample precision in bits\n'
                  '-e\tShow the name of the audio encoding\n'
                  '-a\tShow file comments (annotations) if available\n'
                  '\n'
                  'With no options, as much information as is available is shown for\n'
                  'each given file.\n',
           'err': "soxi WARN getopt: option `h' not recognized\n",
           'код': 1,
           'одна': False,
           'значение': None}]}

_ТЕКСТЫ_СПРАВОК = {}
_ПРЕФИКСЫ_СПРАВОК = {}

_ТЕКСТЫ_СПРАВОК["@шапка_ffprobe"] = _шапка_ffmpeg("ffprobe")
_приложить_справки()
# ═════════════════════════ конец: версии и справки ═════════════════════════
