# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сборщик запроса (арх §7.1–§7.2, канон v26.55; ТЗ 2.2 §2.7): снимок ленты → нейтральный запрос
`{'model', 'system', 'tools'?, 'messages'}`. Порядок проверок строг: скрытое → право → пачка имён → system →
ответ тула (правило пар) → `author_override` → автор-агент (реплика из чанков по полям) → «мир».

Детерминизм: один диапазон — байт в байт один запрос; волатильного в голове нет. Диапазон — до первого незаполненного
слота. Запрос, кончающийся не репликой собеседника, не собирается: `None` и причина (хвост-ассистент — отвечать не на
что)."""
from modules.inference.build import pairs, speaker, tools_decl, view
from modules.inference.providers.families import base as families

ROLE_USER = 'user'
ROLE_ASSISTANT = 'assistant'
ROLE_SYSTEM = 'system'
ROLE_TOOL = 'tool'
TYPE_TOOL = 'tool'
TYPE_SYSTEM = 'system'
FILE_READERS = ('read_file', 'read_binary_file')
TYPE_NAMES_BATCH = 'tool_names_batch'
REASON_EMPTY = 'empty'
REASON_TRAILING = 'trailing_assistant'
REASON_CONTINUATION_UNAVAILABLE = 'continuation_unavailable'
#: Обрывы, которые `continuation` доделывает: ответ мира, сторож, выгрузка, переполнение очереди паузы. Прерванное по
#: просьбе (`cancelled`: «стоп», удаление агента) остаётся как есть — его оборвали нарочно.
CONTINUABLE = frozenset(('network', 'watchdog', 'unload', 'pause_overflow'))


def build(ctx, messages, agent_id, provider, model, quirks, info, settings, *, continuation=False, forms=None,
          requested=None):
    """`(запрос, None, якорь)` либо `(None, причина, None)`; якорь — id последнего сообщения диапазона (после него
    ляжет ответ). `messages` — снимки сообщений ленты агента по порядку.

    `forms` — формы чанков по политике конвертации (`conversion/prepare.py`; арх §7.3), без них — текст как есть,
    бинарные вложения по полному ID.

    `continuation` (политика ретрая, арх §17а): диапазон кончается оборванным ответом агента — запрос его доделывает
    (`request['continuation']` — способ карточки модели; якорь — сам полуответ, ответ пишется в него); способа нет —
    `(None, REASON_CONTINUATION_UNAVAILABLE, id полуответа)`.

    `requested` — id ответа, который просили доделать (`inference_continue_generation`): если диапазон кончается им,
    он доделывается, по какой бы причине ни был оборван (просьба явная)."""
    render = settings.render
    words = speaker.Words(ctx, render)
    own_stamp = provider.stamp(model)
    system_parts = []
    declarations = []
    names_batch = []
    rights = None                                              # функции распознавателя — при первом праве
    out = []
    consumed = set()
    anchor = None
    last = None
    conversation = tuple(message for message in messages if not view.is_originals(message.meta))
    has_originals = len(conversation) != len(messages)
    messages = conversation
    for index, message in enumerate(messages):
        values = view.meta(message)
        if view.is_slot(message, values):
            break                                              # дальше незаполненного слота — не рендерится
        anchor = message.id
        last = (message, values)
        if index in consumed or values.get(view.HIDDEN_KEY) is True:
            continue
        kind = values.get(view.TYPE_KEY)
        if kind == TYPE_TOOL:
            rights = rights or tools_decl.reader(ctx)
            if rights[0]:
                _right(ctx, agent_id, message, rights[1], declarations, out, words)
            continue
        if kind == TYPE_NAMES_BATCH:
            names_batch.append(view.plain_text(message, forms))
            continue
        if kind == TYPE_SYSTEM:
            system_parts.append(view.plain_text(message, forms))
            continue
        if values.get(view.ANSWER_KEY) is True:
            out.append(_text_result(message, values, words, forms))  # ответ без вызова в диапазоне — текстом
            continue
        override = values.get(view.OVERRIDE_KEY)
        own = view.is_own(message, agent_id, values)
        if isinstance(override, str) and override and override != speaker.TOOL_MARKER and not own:
            reply = _override(message, override, quirks, forms)
            if reply['role'] == ROLE_USER:
                reply['content'] = words.signed(speaker.sender(ctx, agent_id, message, values), reply['content'])
            out.append(reply)
            continue
        if own:
            out.extend(_assistant(ctx, messages, index, own_stamp, quirks, render, consumed, forms))
            continue
        out.append({'role': ROLE_USER, 'content': words.signed(speaker.sender(ctx, agent_id, message, values),
                                                               view.content(message, forms))})
    if not families.family_of(provider.family).tool_result_attachments:
        out = _carry_tool_attachments(out)
    if quirks.merge_consecutive:
        out = _merge_users(out)
    if not out:
        return None, REASON_EMPTY, None
    style = None
    if (continuation or requested is not None) and out[-1]['role'] == ROLE_ASSISTANT \
            and _continuable(agent_id, *last, requested):
        if not families.family_of(provider.family).continues(info.continuation_style):
            return None, REASON_CONTINUATION_UNAVAILABLE, last[0].id
        style = info.continuation_style
        anchor = last[0].id
        if style == families.STYLE_USER_INSTRUCTION:
            half = out.pop()
            out.append({'role': ROLE_USER, 'content': render.continuation_instruction.format(answer=half['content'])})
    if style is None and out[-1]['role'] not in (ROLE_USER, ROLE_TOOL):
        return None, REASON_TRAILING, None
    if quirks.requires_reasoning_echo:
        for item in out:
            if item['role'] == ROLE_ASSISTANT:
                item.setdefault('reasoning', '')
    system = [words.text('agent_identity').format(id=agent_id.value), render.inline_data_instruction] + system_parts
    if has_originals:
        system.append(words.text('preserved_attachments'))
    if names_batch:
        system.append(render.tool_names_batch.format(names=', '.join(names_batch)))
    request = {'model': model}
    if declarations and info.tools_placement == 'field':
        request['tools'] = declarations
    elif declarations:
        system.append(tools_decl.as_text(declarations, render.tools_heading))
        system.append(render.tools_call_format.format(example=tools_decl.call_example(ctx, declarations[0])))
    request['system'] = '\n\n'.join(part for part in system if part)
    request['messages'] = out
    if style is not None:
        request['continuation'] = style
    return request, None, anchor


def in_range(messages):
    """Сообщения диапазона сборки, которые увидит модель: до первого незаполненного слота, без скрытых."""
    out = []
    for message in messages:
        if view.is_originals(message.meta):
            continue
        values = view.meta(message)
        if view.is_slot(message, values):
            break
        if values.get(view.HIDDEN_KEY) is not True:
            out.append(message)
    return out


def _continuable(agent_id, message, values, requested=None):
    """Оборванный ответ самого агента, который `continuation` доделывает: обрыв — не по просьбе (или доделать
    попросили явно — `requested`); вызовов в нём нет (шаг 1: полуответ с вызовом — правилом пар, шаг 2)."""
    if not view.is_own(message, agent_id, values) or values.get(view.HIDDEN_KEY) is True:
        return False
    if message.id != requested:
        if values.get(view.INTERRUPTED_KEY) is not True:
            return False
        usage = values.get(view.USAGE_KEY)
        if not isinstance(usage, dict) or usage.get('interrupted_by') not in CONTINUABLE:
            return False
    return not any(view.chunk_value(chunk, view.FIELD_KEY) == view.FIELD_TOOL_CALLS for chunk in message.chunks)


def _right(ctx, agent_id, message, checked, declarations, out, words):
    """Право → объявление; запрет — молча мимо (тул здесь не показывается); тула нет или текст не право — заметка
    «тул недоступен» на месте сообщения; машина прав тул не признаёт (`checked` — проверка у распознавателя есть) —
    мимо."""
    right = tools_decl.parse_right(ctx, message)
    if right is not None and right['deny']:
        return
    item = tools_decl.declaration(ctx, right) if right is not None else None
    if item is None:
        out.append({'role': ROLE_USER, 'content': words.text('tool_unavailable').format(
            tool=right['tool'] if right else '?')})
        return
    if any(existing['name'] == item['name'] for existing in declarations):
        return
    if not checked or tools_decl.allowed(ctx, agent_id, item['name']):
        declarations.append(item)


def _override(message, override, quirks, forms):
    if override == ROLE_SYSTEM and quirks.mid_system != 'native':
        return {'role': ROLE_USER, 'content': view.content(message, forms)}
    if override == ROLE_SYSTEM:
        return {'role': override, 'content': view.plain_text(message, forms)}
    return {'role': override, 'content': view.content(message, forms)}


def _assistant(ctx, messages, index, own_stamp, quirks, render, consumed, forms):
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
        text = view.chunk_text(chunk, forms)
        if text is not None:
            content.append(text)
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
        content = view.content(answer, forms, filenames=values.get(view.RECOGNIZER_TOOL_KEY) in FILE_READERS)
        result = {'role': ROLE_TOOL, 'tool_call_id': ids[str(values.get(view.RECOGNIZER_CALL_ID_KEY))],
                  'content': content}
        if values.get(view.RECOGNIZER_REFUSED_KEY) is True and quirks.tool_result_error_flag:
            result['is_error'] = True
        out.append(result)
    return out


def _text_result(message, values, words, forms):
    tool = values.get(view.RECOGNIZER_TOOL_KEY) or '?'
    args = values.get(view.RECOGNIZER_ARGS_KEY)
    prefix = words.text('tool_result_prefix').format(tool=tool, args=f' ({args})' if args else '')
    content = view.content(message, forms, filenames=tool in FILE_READERS)
    return {'role': ROLE_USER, 'content': view.joined(prefix, content, '\n')}


def _carry_tool_attachments(items):
    """Протокол семейства не несёт вложений в ответе тула: ответ тула — его текст (имена на местах), вложения подряд
    идущих ответов тулов — одной репликой пользователя сразу после них (арх §7.4; решение владельца 02.11)."""
    out = []
    carried = []
    for item in items:
        if item['role'] != ROLE_TOOL and carried:
            out.append({'role': ROLE_USER, 'content': carried})
            carried = []
        if item['role'] == ROLE_TOOL:
            text, attachments = view.split_attachments(item['content'])
            item = {**item, 'content': text}
            carried += attachments
        out.append(item)
    if carried:
        out.append({'role': ROLE_USER, 'content': carried})
    return out


def _merge_users(items):
    out = []
    for item in items:
        if out and item['role'] == ROLE_USER and out[-1]['role'] == ROLE_USER and len(item) == 2 and len(out[-1]) == 2:
            out[-1] = {'role': ROLE_USER, 'content': view.joined(out[-1]['content'], item['content'])}
        else:
            out.append(item)
    return out
