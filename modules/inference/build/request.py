# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сборщик запроса (арх §7.1–§7.2, канон v26.55; ТЗ 2.2 §2.7): снимок ленты → нейтральный запрос
`{'model', 'system', 'tools'?, 'messages'}`. Порядок проверок строг: скрытое → право → пачка имён → system →
ответ тула (правило пар) → `author_override` → автор-агент (реплика из чанков по полям) → «мир».

Детерминизм: один диапазон — байт в байт один запрос; волатильного в голове нет. Диапазон — до первого незаполненного
слота. Запрос, кончающийся не репликой собеседника, не собирается: `None` и причина (хвост-ассистент — отвечать не на
что)."""
from modules.inference.build import pairs, tools_decl, view

ROLE_USER = 'user'
ROLE_ASSISTANT = 'assistant'
ROLE_SYSTEM = 'system'
ROLE_TOOL = 'tool'
TYPE_TOOL = 'tool'
TYPE_SYSTEM = 'system'
TYPE_NAMES_BATCH = 'tool_names_batch'
#: Маркер результата тула в `inference.author_override` (ставит распознаватель; канон 120).
TOOL_MARKER = 'tool'
REASON_EMPTY = 'empty'
REASON_TRAILING = 'trailing_assistant'


def build(ctx, messages, agent_id, provider, model, quirks, info, settings):
    """`(запрос, None, якорь)` либо `(None, причина, None)`; якорь — id последнего сообщения диапазона (после него
    ляжет ответ). `messages` — снимки сообщений ленты агента по порядку."""
    render = settings.render
    own_stamp = provider.stamp(model)
    system_parts = []
    declarations = []
    names_batch = []
    out = []
    consumed = set()
    anchor = None
    for index, message in enumerate(messages):
        values = view.meta(message)
        if view.is_slot(message, values):
            break                                              # дальше незаполненного слота — не рендерится
        anchor = message.id
        if index in consumed or values.get(view.HIDDEN_KEY) is True:
            continue
        kind = values.get(view.TYPE_KEY)
        if kind == TYPE_TOOL:
            _right(ctx, agent_id, message, declarations, out, render)
            continue
        if kind == TYPE_NAMES_BATCH:
            names_batch.append(view.plain_text(message))
            continue
        if kind == TYPE_SYSTEM:
            system_parts.append(view.plain_text(message))
            continue
        if values.get(view.ANSWER_KEY) is True:
            out.append(_text_result(message, values, render))  # ответ без вызова в диапазоне — текстом
            continue
        override = values.get(view.OVERRIDE_KEY)
        if isinstance(override, str) and override and override != TOOL_MARKER:
            out.append(_override(message, override, quirks))
            continue
        if message.author == agent_id:
            out.extend(_assistant(ctx, messages, index, own_stamp, quirks, render, consumed))
            continue
        out.append({'role': ROLE_USER, 'content': view.plain_text(message)})
    if quirks.merge_consecutive:
        out = _merge_users(out)
    if not out:
        return None, REASON_EMPTY, None
    if out[-1]['role'] not in (ROLE_USER, ROLE_TOOL):
        return None, REASON_TRAILING, None
    if quirks.requires_reasoning_echo:
        for item in out:
            if item['role'] == ROLE_ASSISTANT:
                item.setdefault('reasoning', '')
    system = [render.inline_data_instruction] + system_parts
    if names_batch:
        system.append(render.tool_names_batch.format(names=', '.join(names_batch)))
    request = {'model': model}
    if declarations and info.tools_placement == 'field':
        request['tools'] = declarations
    elif declarations:
        system.append(tools_decl.as_text(declarations, render.tools_heading))
    request['system'] = '\n\n'.join(part for part in system if part)
    request['messages'] = out
    return request, None, anchor


def _right(ctx, agent_id, message, declarations, out, render):
    name, prose = tools_decl.parse_right(ctx, view.plain_text(message))
    item = tools_decl.declaration(ctx, name, prose) if name else None
    if item is None:
        out.append({'role': ROLE_USER, 'content': render.tool_unavailable.format(tool=name or '?')})
        return
    if any(existing['name'] == item['name'] for existing in declarations):
        return
    if tools_decl.allowed(ctx, agent_id, item['name']):
        declarations.append(item)


def _override(message, override, quirks):
    if override == ROLE_SYSTEM and quirks.mid_system != 'native':
        return {'role': ROLE_USER, 'content': view.plain_text(message)}
    return {'role': override, 'content': view.plain_text(message)}


def _assistant(ctx, messages, index, own_stamp, quirks, render, consumed):
    """Реплика агента из чанков по полям; вызовы — по правилу пар; ответы полной пары — нативной ролью."""
    message = messages[index]
    calls = pairs.native_calls(message)
    block = pairs.answer_block(messages, index)
    structured = []
    if pairs.complete(calls, block):
        for chunk, call_id, stamp in calls:
            call = pairs.structured_call(ctx, chunk, call_id, stamp, own_stamp, quirks)
            if call is None:
                structured = []
                break
            structured.append(call)
    content = []
    reasoning = None
    for chunk in message.chunks:
        field = view.chunk_value(chunk, view.FIELD_KEY)
        if field == view.FIELD_THINKING:
            signature = view.chunk_value(chunk, view.SIGNATURE_KEY)
            if signature and view.chunk_value(chunk, view.STAMP_KEY) == own_stamp:
                reasoning = (view.chunk_text(chunk), signature)
            continue
        if field == view.FIELD_TOOL_CALLS and structured:
            continue
        content.append(view.chunk_text(chunk))
    reply = {'role': ROLE_ASSISTANT, 'content': '\n'.join(content)}
    if reasoning is not None:
        reply['reasoning'], reply['reasoning_signature'] = reasoning
    if not structured:
        return [reply]
    reply['tool_calls'] = structured
    out = [reply]
    ids = {str(call_id): call['id'] for (_, call_id, _), call in zip(calls, structured)}
    for position, answer, values in block:
        consumed.add(position)
        result = {'role': ROLE_TOOL, 'tool_call_id': ids[str(values.get(view.RECOGNIZER_CALL_ID_KEY))],
                  'content': view.plain_text(answer)}
        if values.get(view.RECOGNIZER_REFUSED_KEY) is True and quirks.tool_result_error_flag:
            result['is_error'] = True
        out.append(result)
    return out


def _text_result(message, values, render):
    tool = values.get(view.RECOGNIZER_TOOL_KEY) or '?'
    args = values.get(view.RECOGNIZER_ARGS_KEY)
    prefix = render.tool_result_prefix.format(tool=tool, args=f' ({args})' if args else '')
    return {'role': ROLE_USER, 'content': f'{prefix}\n{view.plain_text(message)}'}


def _merge_users(items):
    out = []
    for item in items:
        if out and item['role'] == ROLE_USER and out[-1]['role'] == ROLE_USER and len(item) == 2 and len(out[-1]) == 2:
            out[-1] = {'role': ROLE_USER, 'content': out[-1]['content'] + '\n\n' + item['content']}
        else:
            out.append(item)
    return out
