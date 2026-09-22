# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Временный поставщик времени для «мяса» идентификатора — ЗАТЕНЯЕТСЯ АКТОМ `sys.time.now` В ЗАХОДЕ 1.5.

Время — внешний мир (`041`, домен `sys.*`); до появления менеджера актов тело живёт здесь, в единственном
месте ядра, где внешний мир легален (тела встроенных актов, `041_builtin`). В заходе 1.5 становится телом
атомарного акта, вызывающий переключается на акт.
"""
import time


def monotonic():
    """Монотонные секунды процесса — для сторожей и дедлайнов ядра (тело будущего акта `sys.time.monotonic`)."""
    return time.monotonic()


def wall_clock_text():
    """`ЧЧ:ММ:СС.ммм` местного времени — для строк boot-лога."""
    now = time.time()
    local = time.localtime(now)
    return f'{local.tm_hour:02d}:{local.tm_min:02d}:{local.tm_sec:02d}.{int((now - int(now)) * 1000):03d}'


def local_day_time():
    """`(день, час, минута, секунда, миллисекунда)` местного времени — для сегмента `ддччммссмс`."""
    now = time.time()
    local = time.localtime(now)
    return local.tm_mday, local.tm_hour, local.tm_min, local.tm_sec, int((now - int(now)) * 1000)
