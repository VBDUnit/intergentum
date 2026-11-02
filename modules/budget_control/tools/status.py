# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`get_budget_status` (арх §7): бюджетная картина агента смыслами — по статьям безнадёжность, бюджет, потрачено, с
какого момента счёт, темп и прогноз «долетишь ли» (линейная оценка, помечена оценкой). Pull в момент развилки: плодить
ли субагента, дорогой ли путь. Бюджетов нет — честное «трать спокойно». Текст ответа — английский (агенту)."""
from kernel.entities.activity import AgentActivity
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.tools import ToolArgument
from modules.budget_control import accounting, articles, state


def _agent():
    ctx = state.CTX
    me = ctx.kernel_get_current_activity_atomic()
    agent = ctx.kernel_find_activity_atomic(me.emitter_id)
    return agent if isinstance(agent, AgentActivity) else None


def _rate(ctx, holder, article, spent):
    """Темп в единицах статьи за час с прошлого сброса (оценка) либо `None`."""
    found, since = holder.meta.try_get(AREA_SEMILOCAL, f'{accounting.RESET_AT}{article}')
    if not found or not hasattr(since, 'tzinfo'):
        return None, None
    hours = (ctx.kernel_get_coarse_time_atomic().local - since).total_seconds() / 3600
    return (spent / hours if hours > 0 else None), since


async def get_budget_status(context=None):
    ctx = state.CTX
    agent = _agent()
    if agent is None:
        return 'Budget status is available to agents only.'
    found = articles.ladder(ctx, agent)
    lines = []
    for article, (holder, budget) in sorted(found.items()):
        reason = articles.dead_reason(article)
        if reason is not None or budget <= 0:
            continue
        spent = articles.spent(holder, article)
        hopeless = spent / budget
        rate, since = _rate(ctx, holder, article, spent)
        line = (f'- {article}: spent {spent:g} of {budget:g} ({hopeless:.0%}), held by room {holder.id.value}'
                + (f', counting since {since:%Y-%m-%d %H:%M}' if since is not None else ', counting since the start'))
        if rate:
            left = max(0.0, budget - spent)
            line += f'; pace ≈ {rate:g}/h, ≈ {left / rate:.1f} h left at this pace (estimate)'
        lines.append(line)
    if not lines:
        return 'No budgets in your scope — spend freely.'
    return 'Your budgets:\n' + '\n'.join(lines)


GET_BUDGET_STATUS = dict(
    name='get_budget_status',
    description={
        'ru': 'Твоя бюджетная картина: по каждой статье — бюджет, потрачено, доля, с какого момента идёт счёт, темп и '
              'прогноз «хватит ли» (оценка). Зови перед дорогим решением: плодить ли субагента, идти ли длинным путём.',
        'en': 'Your budget picture: for each article — budget, spent, share, since when it is counted, pace and an '
              '"enough?" forecast (an estimate). Call it before a costly decision: whether to spawn a sub-agent or '
              'take a long path.'},
    arguments=(ToolArgument('context', 'text', {'ru': 'зачем спрашиваешь', 'en': 'why you ask'}, optional=True),),
    group='diagnostics', required=False, default_timeout=30)

TOOLS = ((GET_BUDGET_STATUS, get_budget_status),)
