# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Логарифмический ингибитор обратной связи (решение архитектора по вопросу В3): сервер, который зачастил с
уведомлениями или запросами, начинает получать паузу до обработки — и чем чаще он шлёт, тем она длиннее, но растёт
по логарифму и упирается в потолок.

Так делают и другие (замедление вместо отказа): «slow down» веб-серверов (`express-slow-down`: после N запросов в
окне каждый следующий ждёт дольше, с потолком задержки; `limit_req … delay` у nginx), «смола» почтовых серверов
(tarpit: подозрительному отправителю отвечают всё медленнее). Смысл — нормальная работа не замечает ничего, а
сломанный или враждебный сервер тормозит сам себя, не получая отказов, которые он бы просто повторял.

Учёт — на соединение, по видам `feedback.limits` (уведомление, запрос к модели, любой запрос): приход
записывается в окно минуты рабочих часов ядра. Пока приходов в окне не больше бесплатного числа вида
(`[inhibitor].free_*_per_min`), паузы нет. Сверх него на `n` — пауза `step_sec × log2(1 + n)`, не больше
`max_pause_sec`: первый лишний — `step`, восьмой — `3 × step`, тысяча двадцать третий — `10 × step`.

Где пауза: запрос сервера — перед ответом (его задача ждёт); уведомление — перед чтением следующих сообщений
канала (насос транспорта ждёт, и сервер упирается в собственный канал — обратное давление). Пауза меряется
секундомером ядра: смерть соединения её прерывает. Лимиты (`[limits]`) остаются как были — они отказывают, когда
ингибитор не помог. `[inhibitor].enabled = false` — паузы нет вовсе.
"""
import collections
import math

from kernel.clock import ClockWaitAbandonedError
from modules.mcp_tools.feedback import limits

#: Окно «в минуту», секунды рабочих часов.
WINDOW = 60.0


class Inhibitor:
    def __init__(self, ctx, settings):
        self.ctx = ctx
        self.settings = settings
        self._arrivals = {kind: collections.deque() for kind in limits.KINDS}

    def _free(self, kind):
        inhibitor = self.settings.inhibitor
        return {limits.NOTIFICATION: inhibitor.free_notifications_per_min, limits.LLM: inhibitor.free_llm_per_min,
                limits.REQUEST: inhibitor.free_requests_per_min}[kind]

    def pause(self, kind):
        """Приход ещё одного → пауза в секундах (0 — без паузы). Зовётся из цикла событий без ожиданий внутри:
        запись в окно и расчёт — одним куском."""
        inhibitor = self.settings.inhibitor
        if not inhibitor.enabled:
            return 0.0
        now = self.ctx.kernel_get_coarse_time_atomic().work
        arrivals = self._arrivals[kind]
        while arrivals and now - arrivals[0] >= WINDOW:
            arrivals.popleft()
        arrivals.append(now)
        over = len(arrivals) - self._free(kind)
        if over <= 0:
            return 0.0
        return min(float(inhibitor.max_pause_sec), inhibitor.step_sec * math.log2(1 + over))


async def pause_async(ctx, seconds, wake, sanity):
    """Выждать паузу секундомером ядра; событие `wake` (смерть соединения) или погасший `sanity` — раньше срока."""
    if seconds <= 0:
        return None
    try:
        await ctx.kernel_create_stopwatch_atomic(seconds).wait_async(wake, sanity=sanity)
    except ClockWaitAbandonedError:
        pass                            # ждать дальше незачем: канал или модуль уходят
    return None
