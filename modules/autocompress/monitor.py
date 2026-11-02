# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тикер и двухуровневая поколенческая инвалидация (концепт, арх справочный блок §3–§4).

Тик обходит перечень агентов модуля. По каждому: служебная верхняя комната (`service_room=true`) — мимо навсегда;
поколение ленты совпало с кешем — ноль работы; иначе пары «сообщение → поколение» и токены только у новых и
изменившихся сообщений, удалённые — из кеша вон. Метка модуля сжатия `compress.running` сменилась — заголовок
перерисовывается (до проверки «сжатие уже идёт»: «Сжатие контекста…» видно и при своём сжатии). Порог превышен и гистерезис пускает — задача сжатия (`trigger`).
Окно — публичной функцией модуля сжатия `compress_get_context_window` (окно модели агента либо условное окно настроек
сжатия; одно место на порог и шапку ноды — решение архитектора 29.10), заново только при смене поколения ленты:
регулировки модели живут в ленте. Заполнение пишется в шапку ноды окна (`caption`)."""
from kernel.activities.errors import ActivityNotFoundError, MessageNotFoundError
from kernel.entities.activity import AgentActivity
from kernel.entities.meta import AREA_GLOBAL
from kernel.modules import FUNCTION_NON_ATOMIC
from modules.autocompress import caption, state, trigger

COMPRESS = 'compress'
CONTEXT_WINDOW = 'compress_get_context_window'
SERVICE_ROOM_KEY = 'service_room'


class Record:
    """Кеш одного агента. `messages` — id сообщения → (поколение, токены); `held` — порог превышен, но гистерезис
    держит (тик по неизменной ленте перепроверяет только его); `compressed_generation` и `cooldown` — след последнего
    сжатия (пишет задача сжатия до того, как снимет агента из «в работе»; кулдаун 0 — `None`)."""

    __slots__ = ('service', 'feed_generation', 'total', 'messages', 'window', 'known', 'held',
                 'compressed_generation', 'cooldown', 'running')

    def __init__(self, service):
        self.service = service
        self.feed_generation = None
        self.total = 0
        self.messages = {}
        self.window = None
        self.known = False
        self.held = False
        self.compressed_generation = None
        self.cooldown = None
        self.running = False                # метка сжатия на агенте — как показана в заголовке


def _service(ctx, agent_id):
    """Верхняя комната агента несёт `service_room=true` — метка на вершине покрывает всю матрёшку."""
    top = ctx.kernel_find_top_room_atomic(agent_id)
    if top is None:
        return False
    room = ctx.kernel_find_activity_atomic(top[0])
    if room is None:
        return False
    found, marked = room.meta.try_get(AREA_GLOBAL, SERVICE_ROOM_KEY)
    return found and marked is True


def _window(ctx, agent_id):
    """`(окно, известно_ли)` по процедуре 060; модуля сжатия нет — `(None, False)`: только абсолютный порог."""
    if not ctx.kernel_module_exists_atomic(COMPRESS) or not any(
            info.name == CONTEXT_WINDOW and info.function_class == FUNCTION_NON_ATOMIC
            for info in ctx.kernel_get_module_public_functions_atomic(COMPRESS)):
        return None, False
    window, known = ctx.kernel_call_module_function_non_atomic(COMPRESS, CONTEXT_WINDOW, agent_id)
    return window, known


def _recount(ctx, agent_id, record, generation):
    """Уровень 2: пересчёт токенов только у новых и изменившихся сообщений."""
    fresh = {}
    total = 0
    for message_id, message_generation in ctx.kernel_get_feed_generations_atomic(agent_id):
        known = record.messages.get(message_id)
        if known is not None and known[0] == message_generation:
            tokens = known[1]
        else:
            try:
                message = ctx.kernel_get_message_atomic(agent_id, message_id)
            except MessageNotFoundError:
                continue                    # удалили между чтением пар и сообщения — его поколение уже другое
            tokens = ctx.kernel_get_message_tokens_non_atomic(message)[0]
        fresh[message_id] = (message_generation, tokens)
        total += tokens
    record.messages = fresh
    record.total = total
    record.feed_generation = generation
    record.window, record.known = _window(ctx, agent_id)


def over_threshold(record):
    thresholds = state.SETTINGS.thresholds
    limits = []
    if record.window:
        limits.append(record.window * thresholds.threshold_percent / 100)
    if thresholds.threshold_tokens_abs:
        limits.append(thresholds.threshold_tokens_abs)
    return bool(limits) and record.total >= min(limits)


def _released(record):
    """Гистерезис: после сжатия — лента ушла вперёд И кулдаун прошёл."""
    if record.compressed_generation is None:
        return True
    return record.feed_generation != record.compressed_generation and (record.cooldown is None
                                                                       or record.cooldown.expired)


def _check(ctx, key, agent_id):
    """Один агент за тик. Мёртвый — из перечня и кеша вон."""
    activity = ctx.kernel_find_activity_atomic(agent_id)
    if not isinstance(activity, AgentActivity):
        state.AGENTS.try_remove(key)
        state.CACHE.try_remove(key)
        return
    found, record = state.CACHE.try_get(key)
    if not found:
        record = Record(_service(ctx, agent_id))
        state.CACHE.set(key, record)
    if record.service:
        return
    own = state.RUNNING.contains(key)       # своё сжатие идёт — ленту не пересчитываем, заголовок — по метке
    changed = False
    if not own:
        generation = ctx.kernel_get_feed_generation_atomic(agent_id)
        if generation != record.feed_generation:
            _recount(ctx, agent_id, record, generation)
            record.held = over_threshold(record)
            changed = True
    running = caption.running(activity)
    if running != record.running:           # сжатие началось или кончилось (ручное или своё)
        record.running = running
        changed = True
    if changed:
        caption.show(activity, record, ctx)
    if own or running:                      # ленту уже жмут (своё или ручное) — второе сжатие поверх не пускаем
        return
    if record.held and state.COMPRESS_PRESENT and _released(record):
        trigger.start(ctx, key, agent_id, record)


def tick(ctx):
    for key, agent_id in state.AGENTS.snapshot():
        if state.STOP.is_set() or ctx.kernel_is_world_paused_atomic():
            return
        try:
            _check(ctx, key, agent_id)
        except ActivityNotFoundError:
            state.AGENTS.try_remove(key)    # умер посреди проверки
            state.CACHE.try_remove(key)


async def run_async():
    """Задача-тикер: секундомер ядра (пауза мира его морозит — на паузе проходов нет), выход — по `STOP`."""
    ctx = state.CTX
    stop = state.STOP
    while not stop.is_set():
        stopwatch = ctx.kernel_create_stopwatch_atomic(state.SETTINGS.monitor.tick_seconds)
        if await stopwatch.wait_async(stop, sanity=lambda: ctx.is_alive):
            return None
        tick(ctx)
    return None
