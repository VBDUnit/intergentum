# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Справка «ты — модель X» (концепт инференса «Справка „ты — модель X“»; флаг `[agents].tell_self`, канон v26.57):
перед ответом модуль пишет, кто фактически отвечает — модель, провайдер, диалект, параметры выборки провайдера. Пишется,
когда фактическая модель отличается от отвечавшей в прошлый раз: ближайшая справка своей ленты с тем же текстом —
новая не нужна. Метка `inference.self_info`; `no_forward`, `compress.disable` — как у регулировки; не регулировка,
ничего не переопределяет."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.entities.predicates import COND_EQUALS, MessagePredicate
from modules.inference import state
from modules.inference.agents import regulations

LABELLED = MessagePredicate(meta_key=regulations.SELF_INFO_KEY, meta_condition=COND_EQUALS, meta_value=True)


def text(ctx, provider, model):
    templates = state.SETTINGS.agents.templates[regulations.language(ctx)]
    numbers = [f'{name} = {value}' for name, value in provider.sampling.items() if not isinstance(value, dict)]
    parameters = f' {", ".join(numbers)}.' if numbers else ''
    return templates.self_info.format(model=model or '?', provider=provider.name, dialect=provider.dialect,
                                      parameters=parameters)


def tell(ctx, agent_id, regs, provider, model):
    """Справка в конец ленты, если ближайшая своя говорит о другом."""
    wanted = text(ctx, provider, model)
    found = ctx.kernel_find_message_ascending_atomic(agent_id, LABELLED, regulations.OWN_ONLY)
    if found is not None and ''.join(chunk.text for chunk in found[1].chunks_non_atomic()) == wanted:
        return None
    item = Message((TextChunk(wanted),))
    item.meta.set(AREA_SEMILOCAL, regulations.SELF_INFO_KEY, True)
    item.meta.set_many(AREA_GLOBAL, [(regulations.NO_FORWARD_KEY, True), (regulations.COMPRESS_DISABLE_KEY, 1)])
    return ctx.kernel_add_message_atomic(agent_id, item)
