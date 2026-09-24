# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Чистая политика такта менеджера блоков: старение статистики, пороги, выбор кандидатов, хеши кусков
(`design_block_manager.md` §1.2, §3.4–§3.5, §3.7.3). Ни ввода-вывода, ни замков, ни ссылок на ядро —
функции над числами и слотами; проверяются unit-тестами отдельно от менеджера.

Принципы из исследования (§1.2): частота — число ТАКТОВ с чтениями, не число чтений (скан из тысяч окон за
такт — один бит); новичок «на испытании», пока не читан в двух разных тактах; охлаждать — испытуемых раньше
проверенных, давно не читанных раньше свежих; греть — только проверенных, самых частых первыми; между
«цель − гистерезис» и целью — мёртвая зона.
"""
import zlib

#: Окно «недавнего»: восемь тактов (при периоде в минуту — восемь минут) — столько живёт свежесть присутствия.
RECENT_TICKS = 8
RECENT_MASK = (1 << RECENT_TICKS) - 1
#: Вся история присутствия — 64 такта; старше — забывается сдвигом.
HISTORY_TICKS = 64
HISTORY_MASK = (1 << HISTORY_TICKS) - 1
#: Минимальное доказательство «блок нужен не однажды»: присутствие в двух разных тактах.
PROVEN_MIN = 2
#: Отсрочка слота после сбоя операции: пять тактов — диск успеет освободиться, а шторм повторов не случится.
FAIL_BACKOFF_TICKS = 5


def trailing_zeros(presence):
    """Тактов с последнего присутствия: 0 — читан в этом такте; без присутствия вовсе — `HISTORY_TICKS`."""
    if presence == 0:
        return HISTORY_TICKS
    return (presence & -presence).bit_length() - 1


def age(slot, reads_now):
    """Один шаг старения слота (единственный писатель — такт): чтения такта → бит присутствия, сдвиг маски."""
    delta = reads_now - slot.seen
    slot.seen = reads_now
    slot.presence = ((slot.presence << 1) | (1 if delta > 0 else 0)) & HISTORY_MASK
    slot.popcount = bin(slot.presence & RECENT_MASK).count('1')
    slot.idle = trailing_zeros(slot.presence)
    return delta


def is_proven(slot):
    return slot.popcount >= PROVEN_MIN


def thresholds(ram, settings):
    """`(start, target, hyst)` в байтах: min(проценты ОЗУ, абсолют); ОЗУ неизвестно — только абсолюты."""
    def pick(percent, absolute):
        if ram is None:
            return absolute
        by_percent = ram * percent // 100
        return by_percent if by_percent < absolute else absolute
    return (pick(settings.block_swap_start_percent, settings.block_swap_start_bytes),
            pick(settings.block_swap_target_percent, settings.block_swap_target_bytes),
            pick(settings.block_swap_hysteresis_percent, settings.block_swap_hysteresis_bytes))


def cooling_key(slot):
    """Порядок охлаждения: испытуемые раньше проверенных, давно не читанные раньше свежих, реже читанные раньше
    частых, крупные раньше мелких; хвост — ключ (детерминизм)."""
    return (0 if is_proven(slot) else -1, -slot.idle, slot.popcount, -slot.size, slot.key)


def warming_key(slot):
    """Порядок нагрева: самые частые первыми, при равенстве — свежие, мелкие, старшие по ключу."""
    return (-slot.popcount, slot.idle, slot.size, slot.key)


def plan_cooling(candidates, load, target):
    """Ключи горячих меняющих температуру слотов к охлаждению, пока нагрузка не опустится до цели."""
    out = []
    if load <= target:
        return out
    for slot in sorted(candidates, key=cooling_key):
        out.append(slot.key)
        load -= slot.size - slot.header_len
        if load <= target:
            break
    return out


def plan_warming(candidates, load, limit):
    """Ключи холодных проверенных слотов к нагреву, пока «нагрузка + тело» помещается под `limit`."""
    out = []
    for slot in sorted(candidates, key=warming_key):
        if not is_proven(slot):
            continue
        cost = slot.size - slot.header_len
        if load + cost > limit:
            continue
        out.append(slot.key)
        load += cost
    return out


def chunk_count(size, chunk):
    return (size + chunk - 1) // chunk


def chunk_span(offset, size, chunk, total):
    """Диапазон, расширенный до границ кусков: `(start, length, first_index)`; пустой диапазон — как есть."""
    if size <= 0:
        return offset, 0, offset // chunk
    first = offset // chunk
    last = (offset + size - 1) // chunk
    start = first * chunk
    end = min((last + 1) * chunk, total)
    return start, end - start, first


def crc_table(data, chunk):
    """Таблица crc32 по кускам `chunk` байт над массивом в ОЗУ (`zlib.crc32` — C, гигабайты в секунду)."""
    view = memoryview(data)
    return tuple(zlib.crc32(view[i:i + chunk]) for i in range(0, len(view), chunk))


def crc_of(piece):
    return zlib.crc32(piece)
