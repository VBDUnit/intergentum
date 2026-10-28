# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сборщик мусора туннелей Grant-API (арх модуля §8 «Сборщик мусора туннелей»; настройки `[gc]`).

Туннель — ветка «(наше И вызывающий — id)» в праве предка; умерла активность — ветка вечно ложна (id не
переиспользуются), защите не вредит, но копится. Почти вся работа — локально и без замков, мировой лок — только при
куче подозреваемых:
- досье — слабые ссылки на сообщения-права, в которых видели туннель: кладёт запись туннеля (`extend.rewrite`);
  правка сообщения чанками объект не пересоздаёт — ссылка жива;
- тикер запускается лениво первым туннелем процесса; без туннелей сборщика нет вовсе;
- такт (`[gc].tick_min`): досье пусто — ничего; иначе рейд по досье (не по лентам): мёртвые ссылки — вон, id
  туннелей, которых нет в этом мире, — подозреваемые;
- подозреваемых не больше `[gc].suspects_threshold` — конец такта; больше — проверка по всему дереву миров под
  мировым локом; лок не собрался — проверки не было, ждём следующего такта (молчащий мир — не кладбище);
- чистка: из туннелей вынимаются подтверждённо мёртвые id (код — общий с отзывом, `trees.remove_tunnel_ids`).

# CANON-QUESTION: досье наполняет и «конструктор утверждения при разборе права» (этап 0 (а)) — но разбор деревьев
# ведёт распознаватель через движок ядра, а тело утверждения не знает сообщения-источника; здесь досье наполняют
# только записи туннелей. Эпоха мира в туннеле (шаг 3, этап 6) не пишется: модулю эпоха не видна (дверь только ядру),
# а после загрузки снимка с замещением активности возвращаются с теми же id — «чужая эпоха» не значит «мёртв».
"""
import asyncio
import dataclasses
import weakref

from kernel.world_lock import WorldLockError, WorldLockTimeoutError
from modules.roles import state, trees
from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentDict
from sync.timers import AsyncPeriodicTimer

SECONDS_PER_MINUTE = 60

#: Досье: текст id сообщения → слабая ссылка на сообщение-право.
DOSSIER = ConcurrentDict()
STARTED = Atomic(False)
TIMER = None


@dataclasses.dataclass(frozen=True)
class TickReport:
    """Итог такта: сообщений в досье, подозреваемых, была ли проверка по миру, почищено сообщений."""
    messages: int = 0
    suspects: int = 0
    checked: bool = False
    cleaned: int = 0


def reset():
    global DOSSIER, STARTED, TIMER
    stop()
    DOSSIER = ConcurrentDict()
    STARTED = Atomic(False)
    TIMER = None


def stop():
    if TIMER is not None:
        TIMER.stop()


def running():
    """Запущен ли тикер (первый туннель процесса его запускает)."""
    return bool(STARTED.get())


def note(message):
    """В досье — сообщение с туннелем; первый раз — запуск тикера."""
    DOSSIER.set(message.id.value, weakref.ref(message))
    if STARTED.compare_exchange(False, True) is False:
        state.CTX.kernel_spawn_task_non_atomic(_launch_async, name='roles: сборщик туннелей')


async def _launch_async():
    global TIMER
    ctx = state.CTX
    timer = AsyncPeriodicTimer(state.SETTINGS.gc.tick_min * SECONDS_PER_MINUTE, _on_tick_async,
                               name='roles.tunnel_gc', sanity=lambda: TIMER is timer and state.CTX is ctx)
    TIMER = timer
    timer.start(asyncio.get_running_loop(), spawn=lambda fn, *, name, loop: ctx.kernel_spawn_task_non_atomic(
        fn, name=name))


async def _on_tick_async(woken):
    await tick_async()


def _live():
    """Рейд по досье: `(сообщение, id его туннелей)`; мёртвые ссылки и сообщения без туннелей — из досье вон."""
    from modules.roles import extend
    ctx = state.CTX
    out = []
    for key, reference in DOSSIER.snapshot():
        message = reference()
        if message is None or message.activity_id is None:
            DOSSIER.try_remove(key)
            continue
        ids = set()
        documents = ctx.kernel_parse_strict_yaml_non_atomic(extend._text(message))
        for spec in dict((documents[0] if documents else {}).get('arguments') or {}).values():
            if isinstance(spec, dict) and spec.get('constraint') is not None:
                ids |= trees.tunnel_ids(extend._canonical(ctx, spec['constraint'], 'yaml'))
        if not ids:
            DOSSIER.try_remove(key)
            continue
        out.append((message, ids))
    return out


async def tick_async():
    """Один такт сборщика → `TickReport`."""
    from modules.roles import extend
    ctx = state.CTX
    live = _live()
    if not live:
        return TickReport()
    every = sorted(set().union(*(ids for _message, ids in live)))
    here = ctx.kernel_check_activities_exist_long_atomic(every)
    suspects = sorted(item for item in every if not here[item])
    if len(suspects) <= state.SETTINGS.gc.suspects_threshold:
        return TickReport(len(live), len(suspects))
    seconds = state.SETTINGS.interroom.reply_timeout_sec
    try:
        token = await ctx.kernel_world_lock_acquire_async(seconds)
    except WorldLockTimeoutError:
        return TickReport(len(live), len(suspects))
    try:
        found = ctx.kernel_check_activities_exist_long_atomic(suspects, token)
    except WorldLockError:
        return TickReport(len(live), len(suspects))     # мир не подтвердил лок: проверки не было
    finally:
        try:
            await ctx.kernel_world_lock_release_async(token)
        except WorldLockError:
            pass        # грант протух по дедлайну — арбитр уже отдал его дальше, отпускать нечего
    dead = {item for item, exists in found.items() if not exists}
    cleaned = 0
    for message, ids in live:
        if not ids & dead:
            continue
        changed, tunnels = extend.rewrite(ctx, message.activity_id, message.id,
                                          lambda tree: trees.remove_tunnel_ids(tree, dead))
        cleaned += int(changed)
        if not tunnels:
            DOSSIER.try_remove(message.id.value)
    return TickReport(len(live), len(suspects), True, cleaned)
