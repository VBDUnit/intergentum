# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Часы модуля (решение владельца 06.11): готовый текст печати при создании агента и готовые варианты стоковых
напоминаний — общий кеш на всех агентов.

Рендер под замком запрещён (канон 040, гейт З-10), а печать и вставка напоминаний идут из синхронных обработчиков под
замком. Поэтому текст готовится заранее, вне замка: при загрузке модуля, задачей-тикером раз в `refresh_seconds` и
задачей после каждой печати. Обработчик берёт готовое; дата в нём отстаёт не больше периода тикера.

Гонка двух перерендеров (тикер и печать) безвредна: каждый пишет целиком свежий текст, побеждает последний, и оба
свежие. Перерендер после печати не размножается: пока поставленный не начался, новый не ставится."""
import dataclasses

from kernel.notifications import SEVERITY_WARNING
from kernel.render import DEFAULT
from modules.hints import prose, state

#: Ключ готового текста печати при создании в `state.CREATION`.
CREATION_KEY = 'text'
#: Ключ отметки «перерендер после печати поставлен» в `state.PENDING`.
REFRESH_KEY = 'clock.refresh'
#: Полный рендер: варианты `{а|б}`, `{{global.*}}`, `{{now.*}}` (рендер вне замка — условные блоки допустимы).
RENDER_OPTIONS = dataclasses.replace(DEFAULT, substitute_globals=True, substitute_now=True)


def _render(ctx, template, what):
    rendered = ctx.kernel_try_render_text_non_atomic(template, None, RENDER_OPTIONS)
    if rendered is None:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'hints.render_failed', f'{what} is not rendered: skipped until it '
                                 f'works')
    return rendered


def _creation_text(ctx):
    """Включённые части печати через перевод строки; пустые после рендера — мимо."""
    creation = state.SETTINGS.creation
    parts = ((creation.system_prompt_enabled, creation.system_prompt, 'the creation system prompt'),
             (creation.date_enabled, creation.date, 'the creation date'),
             (creation.time_enabled, creation.time, 'the creation time'),
             (creation.zone_enabled, creation.zone, 'the creation time zone'))
    out = []
    for enabled, template, what in parts:
        if not enabled or not template.strip():
            continue
        rendered = _render(ctx, template, what)
        if rendered is None:
            return None
        if rendered.strip():
            out.append(rendered.strip())
    return '\n'.join(out)


def _stock_variants(ctx, name, reminder):
    if prose.parse_every(reminder.every) is None:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'hints.stock_invalid', f'stock reminder {name}: the period '
                                 f'«{reminder.every}» is not «N messages | N minutes | N ktokens»; skipped')
        return ()
    count = max(1, state.SETTINGS.limits.variants_per_declaration)
    limit = state.SETTINGS.limits.max_hint_chars
    out = []
    for _ in range(count):
        rendered = _render(ctx, reminder.text, f'stock reminder {name}')
        if rendered is None:
            return ()
        out.append(rendered[:limit])
    return tuple(dict.fromkeys(out))


def refresh(ctx):
    """Перерендер кеша целиком — вне замка (синхронно: рендер без асинхронных утверждений мгновенный)."""
    state.PENDING.try_remove(REFRESH_KEY)
    text = _creation_text(ctx)
    if text is not None:
        state.CREATION.set(CREATION_KEY, text)
    names = set()
    for name, reminder in state.SETTINGS.stock.items():
        names.add(name)
        state.STOCK.set(name, _stock_variants(ctx, name, reminder))
    for name, _variants in state.STOCK.snapshot():
        if name not in names:
            state.STOCK.try_remove(name)


async def refresh_async(ctx):
    refresh(ctx)


def request_refresh(ctx):
    """Поставить перерендер после печати (из-под замка — только постановка задачи)."""
    if state.PENDING.try_add(REFRESH_KEY, True):
        ctx.kernel_spawn_task_non_atomic(refresh_async, ctx, name='hints: clock refresh')


def creation_text():
    """Готовый текст печати; `None` — кеша ещё нет."""
    found, text = state.CREATION.try_get(CREATION_KEY)
    return text if found else None


async def run_async():
    """Задача-тикер: секундомер ядра (пауза мира его морозит), выход — по `STOP`."""
    ctx = state.CTX
    stop = state.STOP
    while not stop.is_set():
        stopwatch = ctx.kernel_create_stopwatch_atomic(state.SETTINGS.creation.refresh_seconds)
        if await stopwatch.wait_async(stop, sanity=lambda: ctx.is_alive):
            return None
        refresh(ctx)
    return None
