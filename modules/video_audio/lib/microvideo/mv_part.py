# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microvideo: база всех частей (Part), настройки (Options), реестры.

Part — то, что обязано быть ОДИНАКОВЫМ у всех частей:
  * существо: переданное (вызывающий владеет, часть его не убивает) или своё
    (рождается с частью, умирает с ней);
  * каждый публичный вызов стоит не меньше единицы серотонина — здесь, ОДИН
    раз, через _call(); наследник тратит сверх этого по своей работе;
  * пределы, идемпотентное закрытие, with / async with.

Существо — класс Homeostasis декодера H.264.
"""
from . import h264dec as _H
from .mv_types import SessionClosedError, LimitExceededError, ArgumentError, panic_from

Being = _H.Homeostasis
DEFAULT_LIMITS = _H.DEFAULT


def new_being(limits=None, multiplier=1.0):
    """Своё существо части. Множитель — рычаг честной ненормально
    тяжёлой работы: поднимает и запас серотонина, и потолок кортизола."""
    return Being(limits or DEFAULT_LIMITS, multiplier=multiplier)


import contextlib as _ctx
import functools as _ft


@_ctx.contextmanager
def boundary():
    """Граница microvideo: исключение h264dec — в исключение microvideo.
    Одно место на все пути: новый путь, забывший перевести ошибку, всё равно не
    выпустит её наружу в обёртке h264dec."""
    from .mv_types import (MalformedError, UnsupportedError,
                          LimitExceededError)
    try:
        yield
    except _H.Burnout as e:
        raise panic_from(e) from e
    except _H.MalformedError as e:
        raise MalformedError(str(e)) from e
    except _H.UnsupportedError as e:
        raise UnsupportedError(str(e)) from e
    except _H.LimitExceededError as e:
        raise LimitExceededError(str(e)) from e


def at_boundary(fn):
    """Метод публичного API — через границу. Генераторы — каждый шаг."""
    import inspect
    if inspect.isgeneratorfunction(fn):
        @_ft.wraps(fn)
        def gen(*a, **k):
            it = fn(*a, **k)
            while True:
                with boundary():
                    try:
                        x = next(it)
                    except StopIteration:
                        return
                yield x
        return gen

    @_ft.wraps(fn)
    def call(*a, **k):
        with boundary():
            return fn(*a, **k)
    return call


class Part:
    """База любой обрабатывающей части."""

    def __init__(self, being=None, limits=None, multiplier=1.0):
        self._own_being = being is None
        self.limits = limits or DEFAULT_LIMITS
        self.being = being if being is not None else new_being(self.limits, multiplier)
        self._closed = False

    # --- плата за вызов: одно место на все части ---
    def _call(self, what):
        """Каждый публичный вызов — не меньше единицы, включая бездействие.
        Закрытая часть — ошибка, а не тихий ноль."""
        if self._closed:
            raise SessionClosedError("%s: called after close" % type(self).__name__)
        try:
            self.being.touch(what)
        except (_H.SerotoninBurnout, _H.CortisolBurnout) as e:
            raise panic_from(e) from e

    # --- жизненный цикл ---
    def close(self):
        if self._closed:
            return
        self._closed = True
        self._close()

    def _close(self):
        """Наследник отпускает своё (память — кортизол вниз)."""

    @property
    def closed(self):
        return self._closed

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


# ═══ НАСТРОЙКИ ══════════════════════════════════════════════════════
class Options:
    BACKENDS = ("auto", "native", "python")
    PARALLEL = ("auto", "sequential", "wave", "pipe", "shards")
    ON_ERROR = ("raise", "skip", "conceal")

    MATRIX = ("auto", "bt601", "bt709")
    AUDIO = ("decode", "as_is")

    __slots__ = ("backend", "parallel", "workers", "exact_seek", "on_error",
                 "window", "multiplier", "matrix", "audio")

    def __init__(self, backend="auto", parallel="auto", workers=None, exact_seek=True,
                 on_error="raise", window=None, multiplier=1.0, matrix="auto", audio="decode"):
        if backend not in self.BACKENDS:
            raise ArgumentError("backend: one of %s" % (self.BACKENDS,))
        if matrix not in self.MATRIX:
            raise ArgumentError("matrix: one of %s" % (self.MATRIX,))
        if audio not in self.AUDIO:
            raise ArgumentError("audio: one of %s" % (self.AUDIO,))
        if parallel not in self.PARALLEL:
            raise ArgumentError("parallel: one of %s" % (self.PARALLEL,))
        if on_error not in self.ON_ERROR:
            raise ArgumentError("on_error: one of %s" % (self.ON_ERROR,))
        if on_error != "raise":
            # Честно: пропуск и скрытие битых кадров в первой версии не сделаны —
            # внятный отказ, а не молчаливое игнорирование настройки.
            raise ArgumentError("on_error=%r: only 'raise' is supported" % on_error)
        if window is not None and (not isinstance(window, int) or not 2 <= window <= 4096):
            raise ArgumentError("window: frames in the step-back window, 2..4096 or None (by budget)")
        self.backend = backend
        self.parallel = parallel
        self.workers = workers
        self.exact_seek = exact_seek
        self.on_error = on_error
        self.window = window            # кадров в окне; None — от потолка кортизола
        # Множитель своего существа сессии (0..1000) — рычаг честной
        # ненормально тяжёлой работы. Проверяется самим существом при рождении.
        self.multiplier = float(multiplier)
        # Матрица кадров, если поток её не задал: "auto" — по высоте кадра.
        self.matrix = matrix
        # Звук: "decode" — отсчёты через библиотеку звука (если хост её дал);
        # "as_is" — не декодировать: дорожка только файлом в своём кодеке
        # (s.audio_file()), библиотека звука не нужна и не трогается.
        self.audio = audio

    def __repr__(self):
        return "Options(%s)" % ", ".join("%s=%r" % (k, getattr(self, k)) for k in self.__slots__)


# ═══ РЕЕСТРЫ ══════════════════════════════════════════════════════════════════
DEMUXERS = []                     # классы распаковщиков
DECODERS = {}                     # код кодека -> [классы декодеров]


def register_demuxer(cls):
    DEMUXERS.append(cls)
    return cls


def register_decoder(cls):
    for c in cls.codecs:
        DECODERS.setdefault(c, []).append(cls)
    return cls


def decoder_for(track):
    """Первый декодер, согласный взять дорожку; иначе (None, причина)."""
    reasons = []
    for cls in DECODERS.get(track.codec, ()):
        ok, why = cls.supports(track)
        if ok:
            return cls, None
        reasons.append(why)
    if not reasons:
        return None, "codec %r is not supported" % track.codec
    return None, "; ".join(reasons)
