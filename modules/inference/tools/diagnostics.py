# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Диагностические тулы инференса (арх §7): `get_inference_info` — слитая карточка провайдера и модели агента и его
уровень экономии; `get_context_length` — окно и сколько из него съела беседа; `count_tokens` — сколько токенов в тексте
и вложениях (той же дверью ядра, что `get_context_length`: числа одной природы с окном; ТЗ ролей исследования §5);
`get_generation_stats` — факты его генераций из банка метрик. Опциональные, группа `diagnostics`, возвращают текст; агент — эмиттер активности тула.
Тексты — по-английски: модели дешевле токенами (канон §7.1 п.2 (I)).

Снапшот-контракт — рестарт (чтения состояния, идемпотентны); таймаут — 3600 с (`APPENDIX_tool_timeouts`)."""
from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.tools import ToolArgument
from modules.inference import state
from modules.inference.agents import regulations
from modules.inference.build import view
from modules.inference.conversion.prepare import attachment_label
from modules.inference.public import adjust, api

GROUP = 'diagnostics'
TIMEOUT = 3600
CONTEXT_ARGUMENT = (ToolArgument('context', 'text', {'ru': 'зачем спрашиваешь', 'en': 'why you ask'}, optional=True),)


def _agent():
    return state.CTX.kernel_get_current_activity_atomic().emitter_id


def _descriptor(name, ru, en):
    return dict(name=name, description={'ru': ru, 'en': en}, arguments=CONTEXT_ARGUMENT, group=GROUP, required=False,
                default_timeout=TIMEOUT)


GET_INFERENCE_INFO = _descriptor(
    'get_inference_info',
    'Узнать, какой провайдер и какая модель тебе отвечают: окно контекста, предел ответа, модальности, уровень экономии.',
    'Learn which provider and model answer you: context window, answer limit, modalities, economy level.')
GET_CONTEXT_LENGTH = _descriptor(
    'get_context_length',
    'Узнать окно контекста твоей модели и сколько из него уже занимает беседа (токены и проценты).',
    'Learn the context window of your model and how much of it the conversation already takes (tokens and percent).')
COUNT_TOKENS = dict(
    name='count_tokens',
    description={'ru': 'Посчитать, сколько токенов в тексте и во вложениях — той же линейкой, что окно контекста '
                       '(get_context_length). Брать, чтобы проверить, укладывается ли ответ в заданный бюджет, прежде '
                       'чем отдавать его. Вложение, которое посчитать нечем, — «not counted».',
                 'en': 'Count the tokens of a text and of attachments — by the same measure as the context window '
                       '(get_context_length). Use it to check that an answer fits the given budget before you hand it '
                       'over. An attachment that cannot be counted is reported as «not counted».'},
    arguments=(ToolArgument('text', 'text', {'ru': 'текст, который посчитать', 'en': 'the text to count'}),
               ToolArgument('attachments', 'chunks', {'ru': 'вложения, которые посчитать (необязательно)',
                                                      'en': 'attachments to count (optional)'}, optional=True))
    + CONTEXT_ARGUMENT,
    group=GROUP, required=False, default_timeout=TIMEOUT, external=True)
GET_GENERATION_STATS = _descriptor(
    'get_generation_stats',
    'Узнать факты своих генераций: скорость, время до первого токена, расход последней генерации.',
    'Learn the facts of your generations: speed, time to first token, spending of the last generation.')


async def get_inference_info(context=None):
    agent_id = _agent()
    found = api.inference_get_provider_for(agent_id)
    if found['provider'] is None:
        return f'No provider is selected for you: {found["reason"]}.'
    level, _source = adjust.inference_get_effective(agent_id)[regulations.ECONOMY]
    economy = f'{level} (the higher — the thriftier)' if level is not None else 'unknown'
    return '\n'.join((
        f'provider: {found["provider"]} (family {found["family"]}, dialect {found["dialect"]}, '
        f'placement {found["placement"]})',
        f'model: {found["model"] or "the one loaded by the provider"}',
        f'context window: {found["context_window"]} tokens; answer limit: {found["max_output"] or "unknown"} tokens',
        f'tools placement: {found["tools_placement"]}',
        f'modalities: {", ".join(found["modalities"])} ({found["modalities_source"] or "unconfirmed"})',
        f'economy level: {economy}'))


async def get_context_length(context=None):
    agent_id = _agent()
    found = api.inference_get_provider_for(agent_id)
    if found['provider'] is None:
        return f'No provider is selected for you: {found["reason"]}.'
    chunks = []
    for message in state.CTX.kernel_get_feed_snapshot_non_atomic(agent_id).messages:
        values = view.meta(message)
        if view.is_slot(message, values):
            break
        if values.get(view.HIDDEN_KEY) is not True:
            chunks.extend(message.chunks)
    used, _uncounted = state.CTX.kernel_get_chunks_tokens_non_atomic(chunks)
    window = found['context_window']
    share = 100.0 * used / window if window else 0.0
    return f'context window: {window} tokens\nused by the conversation: {used} tokens ({share:.1f}%)'


def _attachments(attachments):
    if attachments is None:
        return ()
    return tuple(attachments) if isinstance(attachments, (list, tuple)) else (attachments,)


async def count_tokens(text, attachments=None, context=None):
    """Итог, строка на текст и на каждое вложение; посчитать нечем — «not counted» (не ноль и не оценка по весу)."""
    ctx = state.CTX
    counted, _uncounted = ctx.kernel_get_chunks_tokens_non_atomic((TextChunk(text),))
    lines = [f'text: {counted} tokens']
    total, missing = counted, 0
    for chunk in _attachments(attachments):
        tokens, uncounted = ctx.kernel_get_chunks_tokens_non_atomic((chunk,))
        if uncounted:
            missing += 1
            count = 'not counted'
        else:
            total += tokens
            count = f'{tokens} tokens'
        if isinstance(chunk, BinaryChunk):
            lines.extend((attachment_label(chunk), count))
        else:
            lines.append(f'{chunk.visible_name}: {count}')
    head = f'total: {total} tokens' + (f' (not counted: {missing} attachment(s))' if missing else '')
    return '\n'.join([head] + lines)


async def get_generation_stats(context=None):
    metrics = api.inference_get_metrics(_agent())
    active = metrics.get('active') if metrics else None
    stats = metrics.get('slices', {}).get(active) if active else None
    if not stats:
        return 'no generations yet'
    lines = [f'provider/model: {active}', f'generations: {stats["generations"]}, interrupted: {stats["interrupted"]}, '
             f'cut by the answer limit: {stats["length_hits"]}']
    ttft = stats['ttft_ms']
    if ttft['median'] is not None:
        lines.append(f'TTFT: median {ttft["median"]:.0f} ms, recent {ttft["avg_avg_last"]:.0f} ms')
    for bucket, speed in stats['speed_tps'].items():
        if speed['median'] is not None:
            lines.append(f'speed at context {bucket}: median {speed["median"]:.1f} tokens/s')
    passport = metrics.get('passport') or {}
    output = passport.get('output', {})
    if output.get('value') is not None:
        lines.append(f'last answer: {output["value"]} tokens ({output["accuracy"]}), finish: {passport.get("finish")}')
    lines.append('cache hits: unknown')
    return '\n'.join(lines)


TOOLS = ((GET_INFERENCE_INFO, get_inference_info), (GET_CONTEXT_LENGTH, get_context_length),
         (COUNT_TOKENS, count_tokens), (GET_GENERATION_STATS, get_generation_stats))
