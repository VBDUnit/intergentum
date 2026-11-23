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
from kernel.activities.errors import ActivityNotFoundError
from kernel.entities.activity import AgentActivity
from kernel.entities.meta import AREA_GLOBAL
from modules.autocompress import caption, state, trigger

SERVICE_ROOM_KEY = 'service_room'


class Record:
    """Кеш одного агента. `messages` — id сообщения → (поколение, токены, есть неизмеримые чанки); `held` — порог превышен, но гистерезис
    держит (тик по неизменной ленте перепроверяет только его); `compressed_generation` и `cooldown` — след последнего
    сжатия (пишет задача сжатия до того, как снимет агента из «в работе»; кулдаун 0 — `None`)."""

    __slots__ = ('activity', 'service', 'feed_generation', 'total', 'messages', 'window', 'known', 'held',
                 'compressed_generation', 'cooldown', 'running')

    def __init__(self, service, activity=None):
        self.activity = activity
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


def _recount(ctx, agent_id, record, generation):
    """Уровень 2: пересчёт токенов только у новых и изменившихся сообщений."""
    record.messages = trigger.counted_messages(ctx, agent_id, record.messages)
    record.total = sum(tokens for _, tokens, _ in record.messages.values())
    record.feed_generation = generation
    record.window, record.known = trigger.context_window(ctx, agent_id)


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


def _forget(key, activity):
    # Событие рождения могло обновить перечень между проверкой ядра и очисткой.
    state.AGENTS.update_or_remove(key, lambda found, saved: (found and saved is not activity, saved))
    _, record = state.CACHE.try_get(key)
    if record is not None and record.activity is activity:
        state.CACHE.try_remove(key)


def _check(ctx, key, activity):
    """Один агент за тик. Мёртвый — из перечня и кеша вон."""
    agent_id = activity.id
    if not isinstance(activity, AgentActivity) or ctx.kernel_find_activity_atomic(agent_id) is not activity:
        _forget(key, activity)
        return
    found, record = state.CACHE.try_get(key)
    if not found or record.activity is not activity:
        record = Record(_service(ctx, agent_id), activity)
        state.CACHE.set(key, record)
    if record.service:
        return
    own = state.RUNNING.contains(activity)  # своё сжатие идёт — ленту не пересчитываем, заголовок — по метке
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
        trigger.start(ctx, activity, record)


def tick(ctx):
    for key, activity in state.AGENTS.snapshot():
        if state.STOP.is_set() or ctx.kernel_is_world_paused_atomic():
            return
        try:
            _check(ctx, key, activity)
        except ActivityNotFoundError:
            _forget(key, activity)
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
