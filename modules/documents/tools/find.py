# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Поиск в папке: список от files, адресные чанки от open, сопоставление текста в documents."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.modules import FUNCTION_ASYNC
from kernel.tools import ToolArgument
from modules.documents import engine, state, texts
from modules.documents.tools.common import COMPRESS, Refusal, argument_text, descriptor, flag, refusing

LIST_DIR = 'list_dir'
OPEN = 'open'
TYPHON = 'typhon_light'
FINDITER = 'typhon_regex_finditer'
LIST_DEPTH = 64
LIST_WIDTH = 16384
LIST_LIMIT_PER_FILE = 20


def _values(items):
    return {'assert': 'str.value_in', 'values': sorted(set(items)), 'case_sensitive': True}


def _budget_constraint(limit):
    return {'assert': 'bool.all', 'inners': [
        {'assert': 'str.chars_only_from', 'chars': '0123456789'},
        {'assert': 'str.as_number', 'inner': {'assert': 'num.in_range', 'min': 0, 'max': limit}},
    ]}


async def _grant(activity, tool, constraints):
    ctx = state.CTX
    found = ctx.kernel_find_tool_atomic(tool, False)
    if found is None:
        raise Refusal(texts.text('find_missing', tool=tool))
    if not ctx.kernel_module_exists_atomic('roles') or not any(
            item.name == 'roles_build_rights' and item.function_class == FUNCTION_ASYNC
            for item in ctx.kernel_get_module_public_functions_atomic('roles')):
        raise Refusal(texts.text('find_missing', tool='roles_build_rights'))
    arguments = {}
    for argument in found[0].arguments:
        tree = constraints.get(argument.name)
        if argument.default is not None:
            default = _values([argument.default])
            tree = default if tree is None else {'assert': 'bool.at_least_n', 'n': 1, 'inners': [tree, default]}
        if tree is not None:
            arguments[argument.name] = {'constraint': ctx.kernel_dump_strict_yaml_non_atomic(tree)}
    messages = await ctx.kernel_call_module_function_async(
        'roles', 'roles_build_rights', [{'tool': tool, 'arguments': arguments}], True)
    key = 'documents.find_right'
    for message in messages:
        message.meta.set(AREA_SEMILOCAL, key, tool)
    activity.feed.replace_messages_by_meta_atomic(key, messages, stop_when_key_not_found=False, meta_value=tool,
                                                  insert_at=1)


def _text(chunks):
    return '\n'.join(chunk.text for chunk in chunks if isinstance(chunk, TextChunk)).strip()


async def _call(activity, tool, arguments):
    ctx = state.CTX
    call = ctx.kernel_generate_tool_call_text_atomic(tool, arguments)
    call_id = activity.feed.add_message_atomic(Message((TextChunk(call),), author=activity.id))
    feed = activity.feed.snapshot_non_atomic().messages
    index = next((index for index, message in enumerate(feed) if message.id == call_id), -1)
    if index < 0 or index + 1 >= len(feed):
        raise Refusal(texts.text('find_missing', tool=tool))
    slot = feed[index + 1]
    meta = {key.name: value for key, value in slot.meta}
    if meta.get('answer') is not True or meta.get('recognizer.tool') != tool:
        raise Refusal(texts.text('find_missing', tool=tool))
    if not slot.chunks:
        await ctx.kernel_wait_activity_gone_async(slot.author)
    answer = activity.feed.get_message_atomic(slot.id)
    chunks = answer.chunks_non_atomic()
    if answer.meta.find_visible('recognizer.refused')[1] is True or not chunks:
        raise Refusal(_text(chunks) or texts.text('find_missing', tool=tool))
    return chunks


def _container_extensions():
    entries = state.CTX.kernel_find_effectors_atomic('analyzer_*_members', 1024)
    return {suffix for entry in entries if (field := entry.parameters.get('extensions')) is not None
            for suffix in field.default}


async def _paths(activity, directory, extensions, limit):
    args = {'path': directory, 'format': 'yaml', 'filter': '??only_files??', 'max_depth': str(LIST_DEPTH),
            'max_lines': str(limit * LIST_LIMIT_PER_FILE + 1 if extensions else limit + 1),
            'max_line_length': str(LIST_WIDTH)}
    await _grant(activity, LIST_DIR, {name: _values([value]) for name, value in args.items()})
    answer = _text(await _call(activity, LIST_DIR, args))
    try:
        listing = state.CTX.kernel_load_yaml_non_atomic(answer)
    except ValueError:
        raise Refusal(answer) from None
    if not isinstance(listing, dict) or 'entries' not in listing:
        raise Refusal(answer)
    allowed = extensions | _container_extensions() if extensions else ()
    paths = []
    partial = bool(listing.get('partial') or listing.get('depth_limit') or listing.get('cut_at'))
    stack = list(reversed(listing['entries']))
    while stack:
        entry = stack.pop()
        stack.extend(reversed(entry.get('entries', ())))
        if entry['kind'] != 'f':
            continue
        path = entry['path']
        _stem, separator, suffix = entry['name'].rpartition('.')
        if '[*path_was_clamped*]' in path:
            partial = True
        elif not allowed or separator and suffix.casefold() in allowed:
            paths.append(path)
            if len(paths) > limit:
                raise Refusal(texts.text('find_too_many', limit=limit, count=len(paths)))
    return paths, partial, listing['path']


def _fold(value):
    return value.replace('ё', 'е').replace('Ё', 'Е')


async def _regex(text, query, *, whole, case, fold):
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic(TYPHON) or not any(
            item.name == FINDITER and item.function_class == FUNCTION_ASYNC
            for item in ctx.kernel_get_module_public_functions_atomic(TYPHON)):
        raise Refusal(texts.text('find_regex_unavailable'))
    if fold:
        text, query = _fold(text), _fold(query)
    pattern = rf'\b(?:{query})\b' if whole else query
    try:
        return await ctx.kernel_call_module_function_async(
            TYPHON, FINDITER, pattern, text, 0 if case else 'IGNORECASE')
    except Exception as error:
        # TyphonLight сообщает вид и текст отказа публичным контрактом.
        if not isinstance(getattr(error, 'kind', None), str):
            raise
        raise Refusal(texts.text('failed', error=str(error))) from None


async def _matches(chunk, query, search, remaining, *, whole, case, fold, regex):
    body = chunk.text.replace('\n', ' ')
    if regex:
        for match in (await _regex(body, query, whole=whole, case=case, fold=fold))[:remaining]:
            start, stop = match['spans'][0]
            half = max(0, (search.snippet_chars - (stop - start)) // 2)
            yield body[max(0, start - half):stop + half].strip()
    else:
        for _, snippet in engine.search(body, query, whole_word=whole, match_case=case, fold_yo=fold,
                                        snippet=search.snippet_chars, limit=remaining):
            yield snippet.strip()


def _address(chunk):
    source = chunk.meta.find_visible('universal_access.content')[1]
    label = chunk.meta.find_visible('source.location')[1] or chunk.meta.find_visible('documents.source')[1]
    address = '!/'.join((source['path'], *source['members']))
    return f'{address} — {label}' if label else address


def _status(chunks):
    return (chunks[0].meta.find_visible('universal_access.result')[1] if chunks else None)


@refusing('read_failed')
async def find_documents(query, dir, extensions='', whole_word='false', match_case='false', fold_yo='true',
                         regex='false', context=''):
    if not query.strip():
        raise Refusal(texts.text('bad_argument', error='query: empty'))
    options = {'whole': flag(whole_word, 'whole_word'), 'case': flag(match_case, 'match_case'),
               'fold': flag(fold_yo, 'fold_yo')}
    is_regex = flag(regex, 'regex')
    if is_regex:
        await _regex('', query, **options)
    search = state.SETTINGS.search
    activity = state.CTX.kernel_get_current_activity_atomic()
    allowed = {item.strip().lstrip('.').casefold() for item in extensions.split(',') if item.strip()}
    filters = ','.join(sorted(allowed))
    paths, partial, root = await _paths(activity, dir, allowed, search.max_files)
    budget = search.max_unpacked_bytes
    if paths:
        path_check = {'assert': 'bool.all', 'inners': [_values(paths), {'assert': 'path.inside', 'dir': root}]}
        await _grant(activity, OPEN, {'path': path_check, 'source_sections': _values(['true']),
                                     'extensions': _values([filters]), 'max_unpacked_bytes': _budget_constraint(budget)})
    hits, issues = [], []
    if partial:
        issues.append(texts.text('find_listing_partial'))
    for path in paths:
        if len(hits) >= search.max_matches:
            issues.append(texts.text('find_hit_limit', limit=search.max_matches))
            break
        try:
            arguments = {'path': path, 'source_sections': 'true', 'extensions': filters,
                         'max_unpacked_bytes': str(budget)}
            chunks = await _call(activity, OPEN, arguments)
        except Refusal as refusal:
            issues.append(texts.text('find_issue', path=path, reason=str(refusal)))
            # Вызов без отчёта не подтверждает остаток бюджета.
            budget = 0
            continue
        status = _status(chunks)
        if not isinstance(status, dict) or not 0 <= status.get('unpacked_bytes', -1) <= budget:
            issues.append(texts.text('find_issue', path=path, reason=_text(chunks)))
            budget = 0
            continue
        budget -= status['unpacked_bytes']
        if not status['complete']:
            notices = tuple(chunk for chunk in chunks[1:] if not chunk.meta.find_visible('universal_access.content')[0])
            if notices:
                issues.append(texts.text('find_issue', path=path, reason=_text(notices)))
        for chunk in chunks[1:]:
            if not isinstance(chunk, TextChunk) or not chunk.meta.find_visible('universal_access.content')[0]:
                continue
            address = _address(chunk)
            refusal = chunk.meta.find_visible('documents.refusal')[1]
            if refusal:
                key, args = refusal
                issues.append(texts.text('find_issue', path=address, reason=texts.text(key, **args)))
                continue
            if chunk.meta.find_visible('source.refusal')[1] is True:
                issues.append(texts.text('find_section_refused', path=address))
                continue
            left = search.max_matches - len(hits)
            async for snippet in _matches(chunk, query, search, left + 1, regex=is_regex, **options):
                if len(hits) == search.max_matches:
                    issues.append(texts.text('find_hit_limit', limit=search.max_matches))
                    break
                hits.append(f'{address} — …{snippet}…')
            if len(hits) >= search.max_matches:
                # Остальные фрагменты этого же файла тоже могли содержать совпадения.
                if any(item is not chunk and item.meta.find_visible('universal_access.content')[0]
                       for item in chunks[chunks.index(chunk) + 1:]):
                    issues.append(texts.text('find_hit_limit', limit=search.max_matches))
                break
    lines = ([texts.text('matches', count=len(hits), more=''), *hits] if hits else
             [texts.text('find_no_confirmed_matches' if issues else 'no_matches')])
    if not issues:
        return '\n'.join(lines)
    lines.extend((texts.text('find_partial'), *dict.fromkeys(issues)))
    result = Message((TextChunk('\n'.join(lines)),))
    result.meta.set(AREA_SEMILOCAL, 'documents.search_incomplete', True)
    return result


def tools(settings):
    args = [ToolArgument('query', 'text', argument_text('что искать', 'text or pattern to find')),
            ToolArgument('dir', 'text', argument_text('в какой папке искать', 'directory to search'))]
    args.extend(ToolArgument(name, 'text', argument_text(ru, en), optional=True, default=default)
                for name, ru, en, default in (
                    ('extensions', 'расширения через запятую', 'comma-separated extensions', ''),
                    ('whole_word', 'слово целиком', 'whole word', 'false'),
                    ('match_case', 'учитывать регистр', 'match case', 'false'),
                    ('fold_yo', 'считать е и ё одной буквой', 'treat Cyrillic е and ё as equal', 'true'),
                    ('regex', 'поиск регулярным выражением', 'regular expression search', 'false'),
                    ('context', 'цель поиска для сжатия ответа', 'purpose of the search for answer compression', ''),
                ))
    return ((descriptor('find_documents', argument_text(
        'Искать в тексте файлов папки и выбранных файлов в архивах. Возвращает путь, место и фрагмент совпадения.',
        'Search text in a directory and in selected files inside archives. Returns each path, location and snippet.'),
        args, timeout=600, meta=COMPRESS), find_documents),)
