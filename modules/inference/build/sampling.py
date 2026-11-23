# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Эффективные параметры сэмплинга (арх инференса §7.1а; канон v26.57 — слои и надбавка вычислением): регулировка
агента (лента, наследуется) ← `[providers.*].sampling` (явный выбор оператора) ← запись оператора про модель
`[models.<имя>].sampling` ← общая база для локальных провайдеров ← карточка модели (рекомендованная выборка
производителя) ← не передаётся. Слои после провайдера приходят в `ModelInfo.sampling` (`providers/knowledge.py`).
Поверх действующего — надбавка `sampling.<параметр>_delta` (только
своя лента, затухание по ответам агента ниже неё — `agents/regulations.py`). Эффективное — `clamp(база + надбавка)`:
клампится результат, не надбавка. Мусор (не число, NaN, ±бесконечность) отбрасывается с WARNING — генерация едет без
него. Белый список диалекта режет поля, которых диалект не терпит; отрезанный параметр регулировки — WARNING разово на
пару (агент, параметр). `logit_bias` — база провайдера и регулировки по режиму `extend` | `replace`. После генерации
модуль ничего не пишет (затухание вычисляется). Сэмплинг пост-форвардный: кеши префикса он не трогает."""
import math

from kernel.notifications import SEVERITY_WARNING
from modules.inference import state
from modules.inference.agents import regulations
from modules.inference.providers.selection import GLOBALS_ONLY

LOGIT_BIAS = 'logit_bias'
MODE_EXTEND = 'extend'
MODE_REPLACE = 'replace'


def _number(ctx, agent_id, source, value):
    """Число или `None` с WARNING (мусор — не ошибка генерации). Строка с `{{global.*}}` — подстановкой ядра (значения
    меты затеняются глобальными, арх §13)."""
    if isinstance(value, str) and '{{' in value:
        rendered = ctx.kernel_try_render_text_non_atomic(value, None, GLOBALS_ONLY)
        try:
            value = float(rendered)
        except (TypeError, ValueError):
            pass
    if not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value):
        return value
    ctx.kernel_notify_atomic(SEVERITY_WARNING, 'inference.sampling_sanitized',
                             f'сэмплинг: {source} = {value!r} — не конечное число, отброшено (агент {agent_id.value})')
    return None


def effective(ctx, agent_id, regs, provider, quirks, messages, info):
    """Словарь «параметр → значение» в порядке таблицы параметров; пусто — сэмплинг провайдеру не передаётся.
    `regs` — свёртка регулировок агента, `messages` — снимок его ленты (затухание надбавки), `info` — слитая карточка
    модели (выборка оператора про модель и карточки; проверена при загрузке)."""
    out = {}
    for spec in state.SAMPLING:
        name = regulations.SAMPLING_PREFIX + spec.name
        base = None
        own = False
        if spec.name in provider.sampling:
            base = _number(ctx, agent_id, f'[providers.{provider.name}].sampling.{spec.name}', provider.sampling[spec.name])
        elif spec.name in info.sampling:
            base = info.sampling[spec.name]
        found, value = regs.try_get(name)
        if found:
            value = _number(ctx, agent_id, name, value)
            if value is not None:
                base, own = value, True
        delta = regs.delta(name + regulations.DELTA_SUFFIX, messages)
        if base is None:
            continue                                     # нет базы — надбавке не к чему прибавляться
        result = min(max(base + (delta or 0), spec.min), spec.max)
        if spec.integer:
            result = int(round(result))
        if _allowed(ctx, agent_id, quirks, spec.name, own or delta is not None):
            out[spec.name] = result
    bias = _logit_bias(ctx, agent_id, regs, provider)
    if bias is not None and _allowed(ctx, agent_id, quirks, LOGIT_BIAS, regs.try_get(regulations.LOGIT_BIAS)[0]):
        out[LOGIT_BIAS] = bias
    return out


def _allowed(ctx, agent_id, quirks, name, from_agent):
    if not quirks.field_whitelist or name in quirks.field_whitelist:
        return True
    if from_agent and state.DROPPED.try_add((agent_id.value, name), True):
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'inference.sampling_param_dropped',
                                 f'параметр сэмплинга «{name}» агента {agent_id.value} не поддержан диалектом '
                                 f'«{quirks.name}» и не передаётся')
    return False


def _logit_bias(ctx, agent_id, regs, provider):
    base = provider.sampling.get(LOGIT_BIAS)
    if base is not None and not isinstance(base, dict):
        _number(ctx, agent_id, f'[providers.{provider.name}].sampling.logit_bias', base)
        base = None
    found, own = regs.try_get(regulations.LOGIT_BIAS)
    if not found:
        return dict(base) if base else None
    _found, mode = regs.try_get(regulations.LOGIT_BIAS_MODE)
    if mode == MODE_REPLACE:
        return dict(own)
    return {**(base or {}), **own}


def max_tokens(regs):
    """Лимит ответа агента (регулировка, целое > 0) либо `None`."""
    found, value = regs.try_get(regulations.MAX_TOKENS)
    if isinstance(value, str):
        try:
            value = int(value)                       # значение через `{{global.*}}` — после подстановки
        except ValueError:
            return None
    if found and not isinstance(value, bool) and isinstance(value, int) and value > 0:
        return value
    return None
