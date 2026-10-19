# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Эффективные параметры сэмплинга (арх инференса §7.1а, вердикт v26.41 «база + дельта»): база провайдера
(`[providers.*].sampling`) ← база агента (мета `inference.sampling.<параметр>`, затеняет попараметрно) ← дельта агента
(`inference.sampling.<параметр>_delta`, складывается с любой активной базой). Эффективное — `clamp(база + дельта)`:
клампится результат, не дельта. Мусор (не число, NaN, ±бесконечность) отбрасывается с WARNING — генерация едет без
него. Белый список диалекта режет поля, которых диалект не терпит; отрезанный ключ агентской меты — WARNING разово на
пару (агент, ключ). `logit_bias` — база провайдера и агента по режиму `extend` | `replace`.

Дрейф — после каждой генерации агента: все его дельты ×`delta_decay`, меньше `delta_snap` по модулю — ключ удаляется
(терапия затухает физикой, мета нулями не мусорится). Сэмплинг пост-форвардный: кеши префикса он не трогает."""
import math

from kernel.entities.meta import AREA_GLOBAL
from kernel.notifications import SEVERITY_WARNING
from modules.inference import state
from modules.inference.providers.selection import GLOBALS_ONLY

BASE_PREFIX = 'inference.sampling.'
DELTA_SUFFIX = '_delta'
LOGIT_BIAS = 'logit_bias'
LOGIT_BIAS_KEY = 'inference.logit_bias'
LOGIT_BIAS_MODE_KEY = 'inference.logit_bias_mode'
MODE_EXTEND = 'extend'
MODE_REPLACE = 'replace'
MAX_TOKENS_KEY = 'inference.max_tokens_per_answer'


def _meta(activity, key):
    found, value = activity.meta.try_get(AREA_GLOBAL, key)
    return (True, value) if found else (False, None)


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


def effective(ctx, agent_id, activity, provider, quirks):
    """Словарь «параметр → значение» в порядке таблицы параметров; пусто — сэмплинг провайдеру не передаётся."""
    out = {}
    for spec in state.SAMPLING:
        base = None
        own = False
        if spec.name in provider.sampling:
            base = _number(ctx, agent_id, f'[providers.{provider.name}].sampling.{spec.name}', provider.sampling[spec.name])
        found, value = _meta(activity, BASE_PREFIX + spec.name)
        if found:
            value = _number(ctx, agent_id, BASE_PREFIX + spec.name, value)
            if value is not None:
                base, own = value, True
        found, delta = _meta(activity, BASE_PREFIX + spec.name + DELTA_SUFFIX)
        delta = _number(ctx, agent_id, BASE_PREFIX + spec.name + DELTA_SUFFIX, delta) if found else None
        if base is None:
            continue                                     # нет базы — дельте не к чему прибавляться
        result = min(max(base + (delta or 0), spec.min), spec.max)
        if spec.integer:
            result = int(round(result))
        if _allowed(ctx, agent_id, quirks, spec.name, own or delta is not None):
            out[spec.name] = result
    bias = _logit_bias(ctx, agent_id, activity, provider)
    if bias is not None and _allowed(ctx, agent_id, quirks, LOGIT_BIAS, _meta(activity, LOGIT_BIAS_KEY)[0]):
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


def _logit_bias(ctx, agent_id, activity, provider):
    base = provider.sampling.get(LOGIT_BIAS)
    if base is not None and not isinstance(base, dict):
        _number(ctx, agent_id, f'[providers.{provider.name}].sampling.logit_bias', base)
        base = None
    found, own = _meta(activity, LOGIT_BIAS_KEY)
    if found and not isinstance(own, dict):
        _number(ctx, agent_id, LOGIT_BIAS_KEY, own)
        found, own = False, None
    if not found:
        return dict(base) if base else None
    _found, mode = _meta(activity, LOGIT_BIAS_MODE_KEY)
    if mode == MODE_REPLACE:
        return dict(own)
    return {**(base or {}), **own}


def max_tokens(activity):
    """Лимит ответа агента (`inference.max_tokens_per_answer`, целое > 0) либо `None`."""
    found, value = _meta(activity, MAX_TOKENS_KEY)
    if found and not isinstance(value, bool) and isinstance(value, int) and value > 0:
        return value
    return None


def drift(activity, settings):
    """После генерации: дельты ×decay; меньше снапа — ключ прочь."""
    for spec in state.SAMPLING:
        key = BASE_PREFIX + spec.name + DELTA_SUFFIX
        found, value = _meta(activity, key)
        if not found or isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            continue
        value = value * settings.delta_decay
        if abs(value) < settings.delta_snap:
            activity.meta.try_delete(AREA_GLOBAL, key)
        else:
            activity.meta.set(AREA_GLOBAL, key, value)
