# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""core.errors — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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




# ─────────────────────────────────────────────────────────────────────────────
# 1. ИЕРАРХИЯ ОШИБОК
#    Наружу НИКОГДА не летит голый IndexError / struct.error / MemoryError /
#    зависание. Три РАЗЛИЧИМЫХ вида паники (канон §16/§28):
#      MalformedError      — битый/некорректный вход
#      EffortExhaustedError — серотонин выгорел (зациклили / перемололи)
#      MemoryExceededError  — кортизол улетел (memory-бомба)
# ─────────────────────────────────────────────────────────────────────────────

class Micro3DError(Exception):
    """База всех ошибок micro3d."""


class MalformedError(Micro3DError):
    """Вход синтаксически/семантически битый."""


class UnsupportedError(Micro3DError):
    """Формат/возможность распознаны, но не поддержаны.

    ТЗ v2.1 §10: несёт три поля — ЧТО не сделано (message), ПОЧЕМУ (code) и ЧТО ДЕЛАТЬ (hint).
    Обратно совместим: `UnsupportedError("текст")` работает как раньше, code/hint необязательны.
    """

    def __init__(self, message="", code=None, hint=None):
        super().__init__(message)
        self.code = code
        self.hint = hint


class GeometryCoreError(MalformedError, ValueError):
    """Ядро (B-rep, эйлеровы операторы, выравнивание, учёт вегетативки) получило вход, нарушающий
    его инварианты: битая топология, неверный вызов. Исключение ЛИБЫ (ТЗ_MVP М0); наследник
    ValueError — прежние `except ValueError` живы."""


class CoreGapError(UnsupportedError, NotImplementedError):
    """Случай, который ядро честно ещё не умеет (геометрия «v2», не та пара поверхностей).
    В стеке — отказ фичи (`StackWarning`), не падение. Наследник NotImplementedError — прежние
    `except NotImplementedError` живы."""

    def __init__(self, message="", code="KERNEL_GAP", hint=None):
        super().__init__(message, code=code, hint=hint)


class AbstractMethodError(UnsupportedError, NotImplementedError):
    """Метод базы не реализован наследником — ошибка программы (стек её не прячет)."""

    def __init__(self, message="the base method is not implemented by the subclass", code=None, hint=None):
        super().__init__(message, code=code or CODE_NOT_IMPLEMENTED, hint=hint)


class UsageError(MalformedError, TypeError):
    """API вызван не так (база вместо наследника и т. п.). Наследник TypeError."""


class MissingKeyError(MalformedError, KeyError):
    """Чтение того, что не объявлено (буфер постпроцессора и т. п.). Наследник KeyError."""


class StackError(Micro3DError):
    """Строгий режим стека: то, что в нестрогом было бы `skipped`, здесь падает сразу."""

    def __init__(self, message="", code=None, hint=None):
        super().__init__(message)
        self.code = code
        self.hint = hint


class Micro3DWarning(UserWarning):
    """База ВСЕХ предупреждений библиотеки (АРХ_СЦЕНА_API §4): работа сделана, но результат может
    быть не тем, что ждали. Хост обязан доводить их до агента: `warnings.simplefilter("always",
    Micro3DWarning)` + `warnings.catch_warnings(record=True)` вокруг вызова (по умолчанию Python
    показывает предупреждение один раз на место вызова и пишет в stderr — агент его не видит)."""


class StackWarning(Micro3DWarning):
    """Элемент стека не сделал то, что просили (skipped), или сменил тип (converted)."""


class GeometryWarning(Micro3DWarning):
    """Параметр геометрии законный, но подозрительный (отрицательный размер: геометрия зеркальна,
    ориентация граней у генераторов разная)."""


class ParallelFallbackWarning(Micro3DWarning, RuntimeWarning):
    """Параллельный рендер не запустился — откат на один процесс (кадр тот же, медленнее)."""


class WorkerLostError(Micro3DError, RuntimeError):
    """Процесс-воркер рендера умер (OS-kill, падение интерпретатора, spawn без `__main__`). Класс отката:
    рендер повторяется в одном процессе с предупреждением."""


class GpuExecutionError(UnsupportedError):
    """A backend cannot initialize/compile/execute a GPU operation; scanline may still work.

    Distinct from malformed input, exhausted budgets and generic unsupported scene features.
    Subclasses UnsupportedError to preserve existing consumers' error handling.
    """


class GpuLostError(Micro3DError, RuntimeError):
    """Устройство слоя «GPU ОС» потеряно (`АРХ_GPU_ОС.md` §2.2): драйвер сброшен или удалён
    (`DXGI_ERROR_DEVICE_REMOVED`, сброс контекста GL, ошибка командного буфера Metal), процесс GPU
    умер или завис. Класс отката: потребитель переходит на свой программный путь."""


class GpuFallbackWarning(Micro3DWarning, RuntimeWarning):
    """Слою «GPU ОС» нечего открыть (нет API на этой ОС, нет устройства, запрещено дверью) или
    устройство потеряно — работа сделана программным путём (медленнее)."""


class GpuReadbackWarning(Micro3DWarning, RuntimeWarning):
    """A valid GPU readback looks suspicious in a bounded sample."""


class GpuApproxWarning(Micro3DWarning, RuntimeWarning):
    """Кадр рендерера на видеокарте приближён (`АРХ_РЕНДЕР_GPU.md` §6а п.5): то, чего этап ещё не
    умеет (тени, площадные лампы, поля материалов…), перечислено в тексте — агент видит, что кадр
    не точен."""


class DecodeError(Micro3DError):
    """Сбой декодирования, не сводимый к Malformed."""


class LimitExceededError(Micro3DError):
    """База для исчерпания вегетативных ресурсов. Текст несёт, что делать (`hint`): агент, получивший
    отказ лимита, иначе не знает, что запас — настройка, а не дефект (найдено в приёмке S1)."""
    hint = ("work or memory beyond the process budget: reduce the work (frame size, samples, segments) or raise "
            "the budget — Scene(limits=Limits(multiplier=…))")

    def __str__(self):
        msg = super().__str__()
        return "%s | %s" % (msg, self.hint) if self.hint else msg


class EffortExhaustedError(LimitExceededError):
    """Серотонин выгорел: слишком много работы / упорство / зацикливание."""


class MemoryExceededError(LimitExceededError):
    """Кортизол пробит: пик одновременно живой памяти превысил потолок."""


# Коды диагностики (ТЗ §10.1) — стабильные идентификаторы: по ним пишут тесты и парсят агенты.
CODE_KIND_MISMATCH = "KIND_MISMATCH"


CODE_CONVERTED_DOWN = "CONVERTED_DOWN"


CODE_FEATURE_AFTER_DOWNGRADE = "FEATURE_AFTER_DOWNGRADE"


CODE_DISABLED = "DISABLED"


CODE_EMPTY_BODY = "EMPTY_BODY"


CODE_NO_SKETCH = "NO_SKETCH"


CODE_SKETCH_ON_MESH = "SKETCH_ON_MESH"
CODE_SKETCH_PLANE_NOT_PLANAR = "SKETCH_PLANE_NOT_PLANAR"
CODE_SKETCH_OPEN = "SKETCH_OPEN"
CODE_SKETCH_SELF_INTERSECT = "SKETCH_SELF_INTERSECT"
CODE_SKETCH_UNSUPPORTED_ENTITY = "SKETCH_UNSUPPORTED_ENTITY"
CODE_CONTOURS_EMPTY = "CONTOURS_EMPTY"
CODE_DATUM_NO_RULE = "DATUM_NO_RULE"
CODE_DATUM_DEGENERATE = "DATUM_DEGENERATE"



CODE_PARAMS_IGNORED = "PARAMS_IGNORED"


CODE_TOBODY_NOT_PLANAR = "TOBODY_NOT_PLANAR"


CODE_SELECTOR_EMPTY = "SELECTOR_EMPTY"


CODE_SELECTOR_AMBIGUOUS = "SELECTOR_AMBIGUOUS"


CODE_BOOLEAN_TARGET_EMPTY = "BOOLEAN_TARGET_EMPTY"


# Не отказ ядра, а недоделанный класс: цикл стека такое НЕ ловит — это баг, он должен падать
# (ТЗ §1.4, тем же правилом, что и MalformedError).
CODE_NOT_IMPLEMENTED = "NOT_IMPLEMENTED"


class Diag:
    """Запись отчёта стека: ЧТО (item), как прошло (status), почему (code/message), что делать (hint).
    Статусы: ok · converted (сработало, но тип сменился) · skipped (не сработало) · disabled."""

    __slots__ = ("item", "status", "code", "message", "hint")

    def __init__(self, item, status, code=None, message="", hint=None):
        self.item = item
        self.status = status
        self.code = code
        self.message = message
        self.hint = hint

    def __repr__(self):
        return "Diag(%s, %s, %s: %s)" % (self.item, self.status, self.code, self.message)

    def __str__(self):
        """Читаемо агенту (ТЗ_MVP М0): «Hole «болты»: skipped [HOLE_POINT_OUTSIDE] текст | что делать»."""
        it = self.item
        nm = getattr(it, "name", None)
        who = type(it).__name__ + (" «%s»" % nm if isinstance(nm, str) and nm else "")
        out = "%s: %s" % (who, self.status)
        if self.code:
            out += " [%s]" % self.code
        if self.message:
            out += " %s" % self.message
        if self.hint:
            out += " | %s" % self.hint
        return out
