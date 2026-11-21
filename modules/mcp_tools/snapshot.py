# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пер-туловая тройка снимков аватаров (арх §7 «Снапшот-контракт класса аватаров»): одна функция каждого вида на
модуль. Пер-исполненческого состояния нет (вход — первое сообщение ленты, сессия сервера в снимок непереносима) —
`None`. Восстановление — каскад судьбы вызова; решение принимает тело, вне замка (под замком вливания ленту
снимком не читают):

0. Страховочный чек: в ленте вызова уже есть выход — последнее сообщение активности, не первое и не прогресс. По
   канону так не бывает (финал тула атомарен) — тело завершается этим выходом (void), не обращаясь к серверу,
   и WARNING `mcp_tools.restore_anomaly_output_present`.
1. Точечная настройка `[tools].restore.<сервер>.<тул>` — `restart` или `abort`.
2. Аннотации MCP-тула из меты аватара (`mcp.annotations`; при `[tools].trust_annotations`): `readOnlyHint` или
   `idempotentHint` — рестарт (тело зовёт сервер заново с теми же аргументами).
3. Умолчание — обрыв: честный текст и финал исходом «ошибка» (`RestoredBodyError` ядра: штатный финал без доклада).

Аватара уже нет (снимок влит до подъёма серверов, тул снят) — обрыв. Имена протокола носят только функции `main.py`.
"""
from kernel.notifications import SEVERITY_WARNING
from kernel.tools import RestoredBodyError
from modules.mcp_tools import state, texts
from modules.mcp_tools.feedback.progress import PROGRESS_META

RESTART = 'restart'
ABORT = 'abort'
RESTART_HINTS = ('readOnlyHint', 'idempotentHint')


def tool_i_state(ctx, capture, tool_activity):
    return None


def tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def _meta_of(ctx, tool_name):
    if not ctx.kernel_tool_exists_atomic(tool_name):
        return None
    return dict(ctx.kernel_get_tool_info_atomic(tool_name).meta)


def fate(meta, settings):
    """Судьба вызова по мете аватара и настройкам: `restart` / `abort` (ступени 1–3 каскада)."""
    if meta is None:
        return ABORT
    pinned = settings.tools.restore.get(meta.get('mcp.config'), {}).get(meta.get('mcp.tool'))
    if pinned in (RESTART, ABORT):
        return pinned
    annotations = meta.get('mcp.annotations') or {}
    if settings.tools.trust_annotations and any(annotations.get(hint) is True for hint in RESTART_HINTS):
        return RESTART
    return ABORT


def _output_present(ctx, activity_id):
    messages = ctx.kernel_get_feed_snapshot_non_atomic(activity_id).messages
    if len(messages) < 2:
        return False
    last = messages[-1]
    if last.author != activity_id:
        return False
    return not any(key.name == PROGRESS_META for key, _value in last.meta)


def tool_restore_body(ctx, tool_activity, i_state, p_states, load_params):
    activity_id = tool_activity.id
    tool_name = tool_activity.tool_name
    arguments = {name: value for name, value in tool_activity.arguments}

    async def restored():
        from modules.mcp_tools.avatars import body
        if _output_present(ctx, activity_id):
            ctx.kernel_notify_atomic(SEVERITY_WARNING, 'mcp_tools.restore_anomaly_output_present',
                                     f'вызов тула {tool_name!r} (активность {activity_id.value}): выход уже в ленте '
                                     f'при живой активности — завершён им, сервер не звали')
            return None
        meta = _meta_of(ctx, tool_name)
        if fate(meta, state.SETTINGS) == RESTART:
            binding = state.MANAGER.call_binding(tool_name)
            return await body.invoke_async(activity_id, tool_name, binding, arguments)
        server = (meta or {}).get('mcp.config') or '?'
        raise RestoredBodyError(texts.text('aborted_by_restore', tool=(meta or {}).get('mcp.tool') or tool_name,
                                           server=server))
    return restored
