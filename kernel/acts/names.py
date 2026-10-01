# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Имена встроенных актов ядра (041_builtin) — одно публичное объявление (вердикт архитектора по A-04 второго ревью):
на него ссылаются и тела (`kernel/acts/builtin/*`, регистрируя акты), и ядро (менеджеры, дверь `system_acts`). Ядро не
импортирует пакет тел ради имени, а тело не знает, кто его зовёт. Модуль — лист: ни одного импорта из ядра.
"""

# --- домен `sys`: само ядро узнаёт время, случайность, pid и окружение только этими актами ---
#: монотонные секунды — ими сторож честности замеряет атомарные акты.
CLOCK_ACT_NAME = 'sys.time.monotonic'
#: секунды эпохи по стенным часам.
WALL_CLOCK_ACT_NAME = 'sys.time.now'
#: местное время кортежем — источник `system_acts.local_datetime`.
LOCAL_TIME_ACT_NAME = 'sys.time.local'
#: случайные байты — зерно генератора ядра, один раз за жизнь процесса.
ENTROPY_ACT_NAME = 'sys.random.bytes'
#: идентификатор процесса.
PID_ACT_NAME = 'sys.pid'
#: имя хоста.
HOSTNAME_ACT_NAME = 'sys.hostname'
#: переменная окружения.
ENV_GET_ACT_NAME = 'sys.env.get'
#: текст локали ОС — язык системы при `kernel_language = "auto"`.
LOCALE_ACT_NAME = 'sys.locale'
#: число процессоров.
CPU_COUNT_ACT_NAME = 'sys.cpu_count'
#: система, релиз, машина, версия python — регистр путей у менеджера блоков.
PLATFORM_ACT_NAME = 'sys.platform'
#: ОЗУ машины — цели менеджера блоков.
MEMORY_ACT_NAME = 'sys.memory.info'

# --- домен `block`: файлы менеджера блоков (своп, ссылки, наблюдение) ---
BLOCK_STAT_ACT_NAME = 'block.stat'
BLOCK_READ_BEGIN_ACT_NAME = 'block.read.begin'
BLOCK_READ_NEXT_ACT_NAME = 'block.read.next'
BLOCK_READ_FINISH_ACT_NAME = 'block.read.finish'
BLOCK_WRITE_BEGIN_ACT_NAME = 'block.write.begin'
BLOCK_WRITE_NEXT_ACT_NAME = 'block.write.next'
BLOCK_WRITE_FINISH_ACT_NAME = 'block.write.finish'
BLOCK_WARM_ACT_NAME = 'block.warm'
BLOCK_LINK_ACT_NAME = 'block.link'
BLOCK_UNLINK_ACT_NAME = 'block.unlink'
BLOCK_DELETE_ACT_NAME = 'block.delete'
BLOCK_WATCH_BEGIN_ACT_NAME = 'block.watch.begin'
BLOCK_WATCH_ADD_ACT_NAME = 'block.watch.add'
BLOCK_WATCH_REMOVE_ACT_NAME = 'block.watch.remove'
BLOCK_WATCH_NEXT_ACT_NAME = 'block.watch.next'
BLOCK_WATCH_FINISH_ACT_NAME = 'block.watch.finish'
#: Все акты домена в порядке регистрации — менеджер блоков берёт их пачкой при старте.
BLOCK_ACT_NAMES = (BLOCK_STAT_ACT_NAME, BLOCK_READ_BEGIN_ACT_NAME, BLOCK_READ_NEXT_ACT_NAME, BLOCK_READ_FINISH_ACT_NAME, BLOCK_WRITE_BEGIN_ACT_NAME, BLOCK_WRITE_NEXT_ACT_NAME, BLOCK_WRITE_FINISH_ACT_NAME, BLOCK_WARM_ACT_NAME, BLOCK_LINK_ACT_NAME, BLOCK_UNLINK_ACT_NAME, BLOCK_DELETE_ACT_NAME, BLOCK_WATCH_BEGIN_ACT_NAME, BLOCK_WATCH_ADD_ACT_NAME, BLOCK_WATCH_REMOVE_ACT_NAME, BLOCK_WATCH_NEXT_ACT_NAME, BLOCK_WATCH_FINISH_ACT_NAME)

# --- домен `global`: сегмент глобальных переменных (акты публичные и служебные) ---
GLOBAL_VAR_OPEN_ACT_NAME = 'global.var.open'
GLOBAL_VAR_CLOSE_ACT_NAME = 'global.var.close'
GLOBAL_VAR_MAINTAIN_ACT_NAME = 'global.var.maintain'
GLOBAL_VAR_STATS_ACT_NAME = 'global.var.stats'
GLOBAL_VAR_KERNEL_SET_ACT_NAME = 'global.var.kernel_set'
GLOBAL_VAR_GET_ACT_NAME = 'global.var.get'
GLOBAL_VAR_TRY_GET_ACT_NAME = 'global.var.try_get'
GLOBAL_VAR_SET_ACT_NAME = 'global.var.set'
GLOBAL_VAR_EXISTS_ACT_NAME = 'global.var.exists'
GLOBAL_VAR_DELETE_ACT_NAME = 'global.var.delete'
GLOBAL_VAR_KEYS_ACT_NAME = 'global.var.keys'
GLOBAL_VAR_PAIRS_ACT_NAME = 'global.var.pairs'
GLOBAL_VAR_INCREMENT_ACT_NAME = 'global.var.increment'
GLOBAL_VAR_DECREMENT_ACT_NAME = 'global.var.decrement'
GLOBAL_VAR_ADD_ACT_NAME = 'global.var.add'
GLOBAL_VAR_EXCHANGE_ACT_NAME = 'global.var.exchange'
GLOBAL_VAR_COMPARE_EXCHANGE_ACT_NAME = 'global.var.compare_exchange'
GLOBAL_VAR_READ_BATCH_ACT_NAME = 'global.var.read_batch'
