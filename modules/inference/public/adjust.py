# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Функции регулировок агента (арх инференса §8, канон v26.57): единственная дверь записи индивидуальных параметров —
GUI, роли, loop_guard, budget_control, изображения, mcp_tools пишут через неё. Регулировка — сообщение ленты
(`agents/regulations.py`); мету агента функции не трогают.

`inference_adjust` и `inference_reset` — атомарно-быстрые (одиночные атомарные операции над лентой, без актов и
ожиданий); `inference_get_effective` — долгая синхронная (снимок ленты без замка — затухание надбавки)."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_SEMILOCAL
from modules.inference import state
from modules.inference.agents import regulations
from modules.inference.providers import knowledge, selection
from modules.inference.public import api

MODE_DELETE = 'delete'
MODE_DEFAULT = 'default'
MODES = (MODE_DELETE, MODE_DEFAULT)


def inference_adjust(activity_id, changes):
    """Регулировка агента → id сообщения; негодный параметр или значение — `ValueError`, ничего не пишется."""
    api.agent_activity(activity_id)
    return regulations.write(state.CTX, activity_id, changes)


def _names(names):
    names = [names] if isinstance(names, str) else list(names or ())
    known = regulations.names()
    for name in names:
        if name not in known:
            raise ValueError(f'регулировки «{name}» нет (есть: {", ".join(known)})')
    if not names:
        raise ValueError('отмена регулировки: нужен хотя бы один параметр')
    return names


def inference_reset(activity_id, names, mode):
    """Отмена: `delete` — параметр уходит из ближайшей своей регулировки (последний — сообщение удаляется);
    `default` — новая регулировка с текущим умолчанием (закрепление). Умолчания нет — `ValueError`."""
    api.agent_activity(activity_id)
    if mode not in MODES:
        raise ValueError(f'режим отмены — одно из {MODES}, получено {mode!r}')
    names = _names(names)
    ctx = state.CTX
    if mode == MODE_DEFAULT:
        defaults = regulations.defaults(regulations.default_provider())
        missing = [name for name in names if defaults.get(name) is None]
        if missing:
            raise ValueError(f'у {", ".join(missing)} нет умолчания в настройках модуля — отмените удалением')
        return regulations.write(ctx, activity_id, {name: defaults[name] for name in names})
    for name in names:
        for item, values in regulations.own(ctx, activity_id):
            if name not in values:
                continue
            rest = {key: value for key, value in values.items() if key != name}
            if not rest:
                ctx.kernel_remove_message_atomic(activity_id, item.id)
            else:
                item.meta.set(AREA_SEMILOCAL, regulations.VALUES_KEY, rest)
                text = regulations.prose(regulations.language(ctx), rest)
                ctx.kernel_replace_message_content_atomic(activity_id, item.id, Message((TextChunk(text),)), 'keep_meta')
            break
    return None


def inference_get_effective(activity_id):
    """Действующие параметры агента со слоями: параметр → (значение, источник) — `agent` / `ancestor` / `provider` /
    `model` / `card` / `none`; надбавка — с затуханием."""
    api.agent_activity(activity_id)
    ctx = state.CTX
    regs = regulations.of(ctx, activity_id)
    candidates, _reason = selection.chain(ctx, regs)
    provider, model = candidates[0] if candidates else (None, None)
    base = {name: (value, regulations.SOURCE_PROVIDER) for name, value in regulations.defaults(provider).items()}
    quirks = state.DIALECTS.get(provider.dialect) if provider is not None else None
    if quirks is not None:
        info = knowledge.model_info(state.SETTINGS, quirks, model, state.CARDS)
        for name, value in info.sampling.items():
            base.setdefault(regulations.SAMPLING_PREFIX + name, (value, info.sampling_sources[name]))
    messages = ctx.kernel_get_feed_snapshot_non_atomic(activity_id).messages
    out = {}
    for name in regulations.names():
        if regulations.is_delta(name):
            value = regs.delta(name, messages)
            out[name] = (value, regulations.SOURCE_AGENT) if value is not None else (None, regulations.SOURCE_NONE)
            continue
        found, value = regs.try_get(name)
        if found:
            out[name] = (value, regs.source(name))
        elif name in base:
            out[name] = base[name]
        else:
            out[name] = (None, regulations.SOURCE_NONE)
    return out


#: (имя, делегат, описание, класс) — регистрирует `main.py`.
FUNCTIONS = (
    ('inference_adjust', inference_adjust,
     'регулировка агента: записать индивидуальные параметры инференса (провайдер, модель, лимит ответа, уровень '
     'экономии, параметры и надбавки выборки, logit_bias) сообщением в его ленту; id сообщения', 'atomic'),
    ('inference_reset', inference_reset,
     'отменить регулировку параметров агента: delete — удалить из своей регулировки, default — закрепить текущее '
     'умолчание модуля', 'atomic'),
    ('inference_get_effective', inference_get_effective,
     'действующие параметры инференса агента со слоями: параметр → (значение, источник '
     'agent/ancestor/provider/model/card/none)',
     'non_atomic'),
)
