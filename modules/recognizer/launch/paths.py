# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пути вместо вложений: исправленная история и продолжение по заполнению штатных слотов.

Все переходы — под замком обработчика. План без секретов живёт в мете сообщения цели;
только утрачиваемые секреты — в оперативном словаре. Загрузка снимка обрывает план.
События: вставка чтений → обычный конвейер → слоты; пересылка меняет слот → последний
успех правит цель и вызывает тот же конвейер. Метка ожидания снимается ДО запуска цели:
свои правки и повторная доставка не вызывают второй запуск.
"""
from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from modules.recognizer import state, texts
from modules.recognizer.launch import answers, attachments, secret_args
from modules.recognizer.detector import loose_json
from modules.recognizer.launch.common import COMPRESS_DISABLE_KEY, mark_scanned
from modules.recognizer.scoring.outcome import EXECUTE

PENDING = 'recognizer.path_pending'
READ = 'recognizer.path_read'
SLOT = 'recognizer.path_slot'
READ_TOOL = 'read_binary_file'


def _get(message, key):
    return message.meta.find_visible(key)[1]


def _find(ctx, caller, message_id):
    if not ctx.kernel_activity_exists_atomic(caller):
        return None
    return next((message for identifier, message in ctx.kernel_find_messages_atomic(caller, PENDING)
                 if identifier.value == message_id and _get(message, PENDING)), None)


def _render(ctx, calls):
    printed = []
    for tool, arguments in calls:
        pairs = tuple((name, value if isinstance(value, str) else loose_json.dump([source for source, _ in value]))
                      for name, value in arguments)
        printed.append(ctx.kernel_generate_tool_call_text_atomic(tool, pairs))
    return '\n\n'.join(printed)


def _message(text, author):
    return Message((TextChunk(text),), author=author)


def _plan(turn, chain):
    calls, bindings, paths, secret_values = [], [], [], []
    for call_index, link in enumerate(chain):
        arguments = []
        hidden = dict(secret_args.masked_pairs(link.hidden, link.arguments))
        secret_values.append(tuple((name, value) for name, value in link.arguments
                             if link.hidden is not None and name in link.hidden.secrets))
        for name, value in link.arguments:
            if name not in link.chunks or (link.hidden and name in link.hidden.secrets):
                arguments.append((name, hidden[name] if isinstance(hidden[name], str) else loose_json.dump(hidden[name])))
                continue
            parts = []
            for position, part in enumerate(link.chunks[name]):
                visible = part.source
                if part.chunk is None:
                    bindings.append((call_index, name, position, len(paths)))
                    paths.append(part.source)
                    visible = attachments.pending_placeholder(len(paths))
                identifier = part.chunk.id.value if part.chunk is not None and not part.literal else None
                parts.append((visible, identifier))
            arguments.append((name, tuple(parts)))
        calls.append((link.tool.name, tuple(arguments)))
    return dict(calls=tuple(calls), bindings=tuple(bindings), results=tuple(None for _ in paths), slots=()), paths, tuple(secret_values)


def expand(turn, items, links):
    """До ответов исходного сообщения заменить первый исправимый вызов; остатки разбираются тем же конвейером."""
    if not state.SETTINGS.attachments.allow_paths_instead_of_chunks or _get(turn.message, PENDING):
        return False
    position = 0
    while position < len(items):
        item = items[position]
        position += 1
        if id(item) not in links:
            continue
        chain = [links[id(item)]]
        while chain[-1].wraps and position < len(items) and id(items[position]) in links \
                and items[position].zone == item.zone:
            chain.append(links[id(items[position])])
            position += 1
        if any(link.kind != EXECUTE for link in chain) or chain[-1].wraps \
                or len(chain) > state.SETTINGS.detector.max_chain_depth:
            continue
        if any(part.chunk is None for link in chain for parts in link.chunks.values() for part in parts):
            # Путь может быть во вложенном вызове, а запрещённый аргумент — у обёртки.
            for link in chain:
                if not link.chunks and link.arguments:
                    links[id(link.call)] = link.check_constraints(turn, {name for name, _ in link.arguments})
            if any(links[id(link.call)].kind != EXECUTE for link in chain):
                continue
            plan, paths, secret_values = _plan(turn, chain)
            shared = [link for link in links.values() if all(link is not part for part in chain) and
                      any((link.call.segment, link.call.span) == (part.call.segment, part.call.span) for part in chain)]
            if any(link.kind != EXECUTE for link in shared):
                continue                                # не превращать отказанный соседний вызов в исполненный
            _replace(turn, chain, plan, paths, secret_values, links)
            return True
    return False


def _replace(turn, chain, plan, paths, secret_values, links):
    from modules.recognizer.launch import pipeline
    ctx, caller, original = turn.ctx, turn.activity_id, turn.message
    first, last = chain[0].call, chain[-1].call
    chunks, start, end = _masked_source(ctx, original, links, first, last)
    ordered = list(links.values())
    first_index = next(index for index, link in enumerate(ordered) if link is chain[0])
    last_index = next(index for index, link in enumerate(ordered) if link is chain[-1])
    before_links, after_links = ordered[:first_index], ordered[last_index + 1:]
    before = list(chunks[:first.segment])
    prefix = chunks[first.segment].text[:start]
    if prefix.strip():
        before.append(TextChunk(prefix))
    for link in before_links:
        if (link.call.segment, link.call.span) == (first.segment, first.span):
            before.append(TextChunk(_printed_link(ctx, link)))
    after = [TextChunk(_printed_link(ctx, link)) for link in after_links
             if (link.call.segment, link.call.span) == (last.segment, last.span)]
    suffix = chunks[last.segment].text[end:]
    if suffix.strip():
        after.append(TextChunk(suffix))
    after.extend(chunks[last.segment + 1:])
    target = _message(_render(ctx, plan['calls']), original.author)
    target.meta.set(AREA_SEMILOCAL, PENDING, plan)
    target.meta.increment(AREA_GLOBAL, COMPRESS_DISABLE_KEY)
    reads = []
    for index, path in enumerate(paths):
        message = _message(ctx.kernel_generate_tool_call_text_atomic(READ_TOOL, (('path', path),)), original.author)
        message.meta.set(AREA_SEMILOCAL, READ, (target.id.value, index))
        reads.append(message)
    messages = ([Message(tuple(before), author=original.author)] if before else []) + reads + [target]
    if after:
        messages.append(Message(tuple(after), author=original.author))
    installed = False
    try:
        replacement = messages[0]
        # Исходный id сохраняется, ошибочный текст удаляется. Остальные сообщения встают до запуска чтений.
        ctx.kernel_replace_message_content_atomic(caller, original.id, replacement, 'merge_overwrite')
        turn.rewritten = True
        messages[0] = original
        anchor = original.id
        for message in messages[1:]:
            anchor = ctx.kernel_insert_message_after_atomic(caller, anchor, message)
        state.PATH_CALLERS.set(caller, True)
        if any(secret_values):
            state.PATH_SECRETS.set(target.id, (caller, secret_values))
        prefix_secrets = tuple(_secrets(link) for link in before_links)
        suffix_secrets = tuple(_secrets(link) for link in after_links)
        for message in messages:
            if message is target:
                continue
            values = prefix_secrets if before and message is original else suffix_secrets if after and message is messages[-1] else ()
            pipeline.handle(ctx, caller, message, secret_values=values)
            # Отказ права уже заполнен при вставке; события собственных вставок подавлены анти-эхом.
            if _get(message, READ):
                for _, answer in ctx.kernel_find_messages_atomic(caller, SLOT):
                    if _get(answer, SLOT)[0] == target.id.value:
                        answered(ctx, caller, answer)
        installed = True
    finally:
        if not installed:
            pending = _find(ctx, caller, target.id.value)
            if pending is not None:
                abort(ctx, caller, pending, 'paths.failed')


def tag_answer(ctx, caller, call, answer):
    """Слот/отказ искусственного чтения сохраняет связь с отложенной целью при штатной пересылке."""
    read = _get(call, READ)
    if read:
        answer.meta.set(AREA_SEMILOCAL, SLOT, read)
        target = _find(ctx, caller, read[0])
        if target is not None:
            plan = _get(target, PENDING)
            target.meta.set(AREA_SEMILOCAL, PENDING, dict(plan, slots=plan['slots'] + (answer.id.value,)))


def answered(ctx, caller, answer):
    relation = _get(answer, SLOT)
    if not relation or not answer.chunks_non_atomic():
        return
    target_id, index = relation
    target = _find(ctx, caller, target_id)
    if target is None:
        return
    plan = _get(target, PENDING)
    if plan['results'][index] is not None:
        return
    chunks = tuple(chunk for chunk in answer.chunks_non_atomic() if isinstance(chunk, BinaryChunk))
    if not chunks:
        abort(ctx, caller, target, 'paths.failed')
        return
    # read_binary_file выдаёт один файл одним чанком; несколько бинарных результатов неоднозначны.
    if len(chunks) != 1:
        abort(ctx, caller, target, 'paths.failed')
        return
    results = list(plan['results'])
    results[index] = (chunks[0].attachment_reference, chunks[0].id.value)
    plan = dict(plan, results=tuple(results))
    target.meta.set(AREA_SEMILOCAL, PENDING, plan)
    if all(result is not None for result in results):
        _complete(ctx, caller, target, plan)


def _close(target):
    target.meta.try_delete(AREA_SEMILOCAL, PENDING)
    target.meta.decrement(AREA_GLOBAL, COMPRESS_DISABLE_KEY)
    found, record = state.PATH_SECRETS.try_remove(target.id)
    return record[1] if found else ()


def _complete(ctx, caller, target, plan):
    from modules.recognizer.launch import pipeline
    if ''.join(chunk.text for chunk in target.chunks_non_atomic() if isinstance(chunk, TextChunk)) != \
            _render(ctx, plan['calls']):
        abort(ctx, caller, target, 'paths.changed')
        return
    arguments = [{name: list(value) if isinstance(value, tuple) else value for name, value in pairs}
                 for _, pairs in plan['calls']]
    for call_index, name, position, read_index in plan['bindings']:
        arguments[call_index][name][position] = plan['results'][read_index]
    calls = tuple((tool, tuple(values.items())) for (tool, _), values in zip(plan['calls'], arguments))
    secret_values = _close(target)
    ctx.kernel_replace_message_content_atomic(caller, target.id, _message(_render(ctx, calls), target.author), 'keep_meta')
    selected = tuple((tool, {name: parts for name, parts in values.items() if isinstance(parts, list)})
                     for (tool, _), values in zip(plan['calls'], arguments))
    pipeline.handle(ctx, caller, target, secret_values=secret_values, selected=selected)


def abort(ctx, caller, target, reason):
    plan = _get(target, PENDING)
    if not plan:
        return
    _close(target)
    if reason == 'paths.failed':
        # История содержит только состоявшиеся чтения и их ответы. Поздний ответ другого
        # чтения не найдёт план и не сможет воскресить цель. Секреты уже удалены выше.
        ctx.kernel_remove_message_atomic(caller, target.id)
        return
    mark_scanned(target)
    tool = plan['calls'][0][0]
    ctx.kernel_insert_message_after_atomic(caller, target.id,
        answers.refusal(caller, tool, 0, None, texts.text(reason, tool=tool, refill=reason != 'paths.unloaded')))


def abort_all(ctx, reason):
    """Закрыть ожидания загруженного мира/выгружаемого модуля; ничего не возобновлять."""
    state.PATH_SECRETS.clear()
    for caller in state.PATH_CALLERS.keys_snapshot():
        if ctx.kernel_activity_exists_atomic(caller):
            for _, target in ctx.kernel_find_messages_atomic(caller, PENDING):
                abort(ctx, caller, target, reason)
    state.PATH_CALLERS.clear()


def _secrets(link):
    return tuple((name, value) for name, value in link.arguments
                 if link.hidden is not None and name in link.hidden.secrets)


def _masked_source(ctx, message, links, first, last):
    """Маскировать ДО вставки частей: другие подписчики не должны увидеть секреты соседних вызовов."""
    chunks = list(message.chunks_non_atomic())
    edits = secret_args.edits_by_chunk(ctx, [link.hidden for link in links.values() if link.hidden is not None],
                                      chunks, [])
    def shifted(segment, position):
        return position + sum(len(value) - (end - start) for start, end, value in edits.get(segment, ())
                              if end <= position)
    start, end = shifted(first.segment, first.span[0]), shifted(last.segment, last.span[1])
    for index, changes in edits.items():
        text = chunks[index].text
        for left, right, value in sorted(changes, reverse=True):
            text = text[:left] + value + text[right:]
        chunks[index] = ctx.kernel_copy_chunk_atomic(chunks[index], content=text)
    return chunks, start, end


def removed(ctx, caller, message_id):
    """Удалённый слот не сможет завершить чтение: закрыть связанную подготовку."""
    state.PATH_SECRETS.try_remove(message_id)
    if not ctx.kernel_activity_exists_atomic(caller):
        return
    for _, target in ctx.kernel_find_messages_atomic(caller, PENDING):
        plan = _get(target, PENDING)
        if plan and message_id.value in plan['slots']:
            abort(ctx, caller, target, 'paths.changed')


def _printed_link(ctx, link):
    pairs = tuple((name, value if isinstance(value, str) else loose_json.dump(value))
                  for name, value in secret_args.masked_pairs(link.hidden, link.arguments))
    return ctx.kernel_generate_tool_call_text_atomic(link.tool.name, pairs)
