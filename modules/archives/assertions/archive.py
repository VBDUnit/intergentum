# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждения об архивах для движка правил (арх §11): распознавание по байтам, свойства, члены и их содержимое.

Аргумент — чанк (или набор чанков: тогда верно для каждого). Проверяются байты, а не подсказка типа. Синхронные
(`archive.is_content`, `archive.is_supported`, `archive.type_in`) читают только шапку. Всё остальное глубже шапки:
оглавление zip — в хвосте, tar и cpio читаются проходом, — асинхронно, анализаторами модуля в пуле воркеров (тот же
код, что у тулов и анализаторов: `analyzer_archive_structure`); содержимое члена достаёт конвертер извлечения, и
только у тех членов, что прошли фильтры имени и размера. У проверок членов — глубина `depth`: `top_only` |
`recursive` | `recursive_into_archives`. Кэпов на вход нет — ресурсы стережёт либа; в прозе механизм не называется.

Архив не открыть (не архив, нужен пароль, битый) — ошибка проверки, а не провал: ответа о членах нет."""
from kernel.entities.chunks import TextChunk
from kernel.rules import AssertionParameter
from kernel.rules.kit import NOT_READY, fail, fetch
from modules.archives import engine, formats, state

P = AssertionParameter
LOW, HIGH = 0, 2 ** 63 - 1
KINDS = ('file', 'dir', 'any')
DEPTH = P('depth', 'choice', engine.RECURSIVE, engine.DEPTHS)


def _shown(value):
    return ', '.join(str(item) for item in value) if isinstance(value, (list, tuple, set)) else value


def _prose(ru, en):
    """Прозы — ручные фразы о проверяемом архиве (их читает модель в правах ролей)."""
    return {'ru': lambda params: ru.format_map({key: _shown(value) for key, value in params.items()}),
            'en': lambda params: en.format_map({key: _shown(value) for key, value in params.items()})}


def _chunks(argument):
    if hasattr(argument, 'try_read') or isinstance(argument, TextChunk):
        return (argument,)
    if isinstance(argument, (list, tuple)) and argument and all(hasattr(item, 'try_read') or
                                                                isinstance(item, TextChunk) for item in argument):
        return tuple(argument)
    return None


def _not_chunk(argument, ctx):
    return fail(ctx, f'аргумент не чанк: {type(argument).__name__}',
                f'the argument is not a chunk: {type(argument).__name__}')


def _head_format(chunk):
    if isinstance(chunk, TextChunk):
        return None
    head = formats.head_of(chunk)
    if head is None:
        raise ValueError(f'{chunk.visible_name}: the head is not in memory; check it asynchronously')
    return formats.recognize(head)


# --- распознавание: синхронно по шапке ---

def is_content(argument, ctx=None):
    chunks = _chunks(argument)
    if chunks is None:
        return _not_chunk(argument, ctx)
    for chunk in chunks:
        if _head_format(chunk) is None:
            return fail(ctx, f'{chunk.visible_name} — не архив', f'{chunk.visible_name} is not an archive')
    return True


def is_supported(argument, ctx=None):
    chunks = _chunks(argument)
    if chunks is None:
        return _not_chunk(argument, ctx)
    for chunk in chunks:
        if _head_format(chunk) is None:
            return fail(ctx, f'{chunk.visible_name} — не архив поддерживаемого формата',
                        f'{chunk.visible_name} is not an archive in a supported format')
    return True


def type_in(argument, set, ctx=None):
    unknown = [name for name in set if name not in formats.BY_NAME]
    if unknown:
        raise ValueError(f'set: formats are {", ".join(formats.BY_NAME)}; unknown {", ".join(unknown)}')
    chunks = _chunks(argument)
    if chunks is None:
        return _not_chunk(argument, ctx)
    for chunk in chunks:
        fmt = _head_format(chunk)
        if fmt is None or fmt.name not in set:
            found = 'не архив' if fmt is None else f'архив {fmt.name}'
            found_en = 'not an archive' if fmt is None else f'a {fmt.name} archive'
            return fail(ctx, f'{chunk.visible_name} — {found}, а нужен один из: {_shown(set)}',
                        f'{chunk.visible_name} is {found_en}, one of {_shown(set)} is required')
    return True


# --- асинхронное: анализаторы модуля в пуле ---

async def _analyze(chunk, effector, parameters=None):
    if isinstance(chunk, TextChunk):
        raise ValueError(f'{chunk.visible_name} is not an archive')
    found = await state.CTX.kernel_get_effector_atomic(effector).invoke_async(chunk, parameters or {})
    if found.get('error') is not None:
        raise ValueError(f'{chunk.visible_name}: the archive cannot be read ({found.get("error")})')
    return found['value']


async def _members(chunk, depth):
    return (await _analyze(chunk, 'analyzer_archive_structure', {'depth': depth}))['members']


def _never(argument, **params):
    return False


def _unreachable(argument, ctx=None, **params):
    raise RuntimeError('this assertion runs asynchronously only: the archive has to be read')


async def is_encrypted_async(argument, ctx=None):
    chunks = _chunks(argument)
    if chunks is None:
        return _not_chunk(argument, ctx)
    for chunk in chunks:
        if not await _analyze(chunk, 'analyzer_archive_encrypted'):
            return fail(ctx, f'{chunk.visible_name} не зашифрован', f'{chunk.visible_name} is not encrypted')
    return True


async def listable_without_extract_async(argument, ctx=None):
    chunks = _chunks(argument)
    if chunks is None:
        return _not_chunk(argument, ctx)
    for chunk in chunks:
        if isinstance(chunk, TextChunk):
            return fail(ctx, f'{chunk.visible_name} — не архив', f'{chunk.visible_name} is not an archive')
        found = await state.CTX.kernel_get_effector_atomic('analyzer_archive_structure').invoke_async(
            chunk, {'depth': engine.TOP_ONLY})
        if found.get('error') is not None:
            return fail(ctx, f'содержимое {chunk.visible_name} без распаковки не видно ({found.get("error")})',
                        f'the contents of {chunk.visible_name} cannot be listed without extraction ({found.get("error")})')
    return True


async def member_count_in_range_async(argument, min=LOW, max=HIGH, depth=engine.RECURSIVE, ctx=None):
    chunks = _chunks(argument)
    if chunks is None:
        return _not_chunk(argument, ctx)
    for chunk in chunks:
        count = await _analyze(chunk, 'analyzer_archive_member_count', {'depth': depth})
        if not min <= count <= max:
            return fail(ctx, f'в {chunk.visible_name} {count} файлов, нужно от {min} до {max}',
                        f'{chunk.visible_name} has {count} files, expected {min}..{max}')
    return True


# --- над членами: тела-генераторы, значение — вложенному ---

def _wanted(member, kind):
    return kind == 'any' or (kind == 'dir') == member['is_dir']


def _count_matches(members, inner, take):
    passed = 0
    for member in members:
        result = yield inner(take(member))
        if result is True:
            passed += 1
    return passed


def total_size_body(argument, inner, depth=engine.RECURSIVE, ctx=None):
    chunks = _chunks(argument)
    if chunks is None:
        return _not_chunk(argument, ctx)
    for chunk in chunks:
        total = yield fetch(lambda: NOT_READY, lambda chunk=chunk: _analyze(
            chunk, 'analyzer_archive_total_size', {'depth': depth}), 'archive total size')
        result = yield inner(total)
        if result is not True:
            return result
    return True


def _every(take, kind_of):
    def body(argument, inner, depth=engine.RECURSIVE, ctx=None, **params):
        kind = kind_of(params)
        chunks = _chunks(argument)
        if chunks is None:
            return _not_chunk(argument, ctx)
        for chunk in chunks:
            members = yield fetch(lambda: NOT_READY, lambda chunk=chunk: _members(chunk, depth), 'archive members')
            for member in members:
                if not _wanted(member, kind):
                    continue
                result = yield inner(take(member))
                if result is not True:
                    return fail(ctx, f'в {chunk.visible_name} член {member["name"]} не подходит',
                                f'member {member["name"]} of {chunk.visible_name} does not satisfy') \
                        if result is False else result
        return True
    return body


def _count_in_range(take, kind_of):
    def body(argument, inner, min=LOW, max=HIGH, depth=engine.RECURSIVE, ctx=None, **params):
        kind = kind_of(params)
        chunks = _chunks(argument)
        if chunks is None:
            return _not_chunk(argument, ctx)
        for chunk in chunks:
            members = yield fetch(lambda: NOT_READY, lambda chunk=chunk: _members(chunk, depth), 'archive members')
            selected = [member for member in members if _wanted(member, kind)]
            passed = yield from _count_matches(selected, inner, take)
            if not min <= passed <= max:
                return fail(ctx, f'в {chunk.visible_name} подходящих членов {passed}, нужно от {min} до {max}',
                            f'{chunk.visible_name} has {passed} matching members, expected {min}..{max}')
        return True
    return body


def _name(member):
    return member['name']


def _size(member):
    return member['size']


def _kind(params):
    kind = params.get('kind', 'any')
    if kind not in KINDS:
        raise ValueError(f'kind is one of {", ".join(KINDS)}, got {kind!r}')
    return kind


def _files_only(params):
    return 'file'


async def _content(chunk, name):
    fmt = await formats.recognize_chunk(chunk)
    if fmt is None:
        raise ValueError(f'{chunk.visible_name} is not an archive')
    extractor = state.CTX.kernel_get_effector_atomic(
        f'converter_{state.CTX.kernel_normalize_type_hint_atomic(fmt.hint)}_extract')
    made = await extractor.invoke_async(chunk, {'members': [name], 'source': chunk.visible_name})
    return made[0] if isinstance(made, (list, tuple)) else made


def _matching_contents(chunk, members, name_inner, size_inner):
    """Члены-файлы, прошедшие фильтры имени и размера, — их содержимое (чанком) по одному."""
    for member in members:
        if member['is_dir'] or member['kind'] != 'file':
            continue
        if (yield name_inner(member['name'])) is not True:
            continue
        if (yield size_inner(member['size'])) is not True:
            continue
        content = yield fetch(lambda: NOT_READY, lambda name=member['name']: _content(chunk, name), 'member content')
        yield ('content', member['name'], content)


def every_content_body(argument, name_inner, size_inner, content_inner, depth=engine.RECURSIVE, ctx=None):
    chunks = _chunks(argument)
    if chunks is None:
        return _not_chunk(argument, ctx)
    for chunk in chunks:
        members = yield fetch(lambda: NOT_READY, lambda chunk=chunk: _members(chunk, depth), 'archive members')
        for name, content in (yield from _collect(chunk, members, name_inner, size_inner)):
            result = yield content_inner(content)
            if result is not True:
                return fail(ctx, f'содержимое {name} в {chunk.visible_name} не подходит',
                            f'the contents of {name} in {chunk.visible_name} do not satisfy') \
                    if result is False else result
    return True


def content_count_body(argument, name_inner, size_inner, content_inner, min=LOW, max=HIGH, if_none=False,
                       depth=engine.RECURSIVE, ctx=None):
    chunks = _chunks(argument)
    if chunks is None:
        return _not_chunk(argument, ctx)
    for chunk in chunks:
        members = yield fetch(lambda: NOT_READY, lambda chunk=chunk: _members(chunk, depth), 'archive members')
        contents = yield from _collect(chunk, members, name_inner, size_inner)
        if not contents:
            if if_none:
                continue
            return fail(ctx, f'в {chunk.visible_name} нет подходящих файлов',
                        f'{chunk.visible_name} has no matching files')
        passed = 0
        for _, content in contents:
            if (yield content_inner(content)) is True:
                passed += 1
        if not min <= passed <= max:
            return fail(ctx, f'в {chunk.visible_name} файлов с подходящим содержимым {passed}, нужно от {min} до {max}',
                        f'{chunk.visible_name} has {passed} files with matching contents, expected {min}..{max}')
    return True


def _collect(chunk, members, name_inner, size_inner):
    """Содержимое подходящих файлов списком `(имя, чанк)`; фильтры имени и размера — до чтения содержимого."""
    found = []
    walk = _matching_contents(chunk, members, name_inner, size_inner)
    sent = None
    while True:
        try:
            step = walk.send(sent)
        except StopIteration:
            return found
        if isinstance(step, tuple) and step and step[0] == 'content':
            found.append((step[1], step[2]))
            sent = None
            continue
        sent = yield step


def _sync(name, body, schema, ru, en, description):
    return dict(name=name, body=body, schema=schema, sync_allowed=True, description=description, prose=_prose(ru, en))


def _async(name, body_async, schema, ru, en, description):
    return dict(name=name, body=_unreachable, schema=schema, sync_allowed=False, description=description,
                can_run_sync=_never, body_async=body_async, prose=_prose(ru, en))


def _awaits(name, body, schema, ru, en, description):
    return dict(name=name, body=body, schema=schema, sync_allowed=False, awaits=True, description=description,
                prose=_prose(ru, en))


def assertions():
    """Описания регистраций (порядок канона §11: распознавание → свойства → члены → содержимое)."""
    kind = P('kind', 'choice', 'any', KINDS)
    span = (P('min', 'int', LOW), P('max', 'int', HIGH))
    inner = P('inner', 'assertion')
    content = (P('name_inner', 'assertion'), P('size_inner', 'assertion'), P('content_inner', 'assertion'))
    return [
        _sync('archive.is_content', is_content, (), 'это архив', 'is an archive',
              'чанк хранит архив — по сигнатуре первых байтов'),
        _sync('archive.is_supported', is_supported, (), 'это архив поддерживаемого формата',
              'is an archive in a supported format', 'архив, и его формат поддержан библиотекой модуля'),
        _sync('archive.type_in', type_in, (P('set', 'str_list'),), 'это архив одного из форматов: {set}',
              'is an archive of one of: {set}', 'архив одного из форматов (zip, tar, 7z, rar, gzip, bzip2, xz, cpio, ar)'),
        _async('archive.is_encrypted', is_encrypted_async, (), 'архив зашифрован', 'the archive is encrypted',
               'архив или его члены зашифрованы'),
        _async('archive.listable_without_extract', listable_without_extract_async, (),
               'содержимое архива видно без распаковки', 'the archive contents can be listed without extraction',
               'список членов доступен без распаковки и без пароля'),
        _async('archive.member_count_in_range', member_count_in_range_async, (*span, DEPTH),
               'в архиве от {min} до {max} файлов', 'the archive has {min}–{max} files', 'число файлов в диапазоне'),
        _awaits('archive.total_size_matches', total_size_body, (inner, DEPTH),
                'для суммарного размера архива верно: {inner}', 'for the total size of the archive: {inner}',
                'для суммарного размера распакованного верно вложенное'),
        _awaits('archive.every_name_matches', _every(_name, _kind), (kind, inner, DEPTH),
                'для имени каждого члена архива верно: {inner}', 'for every member name of the archive: {inner}',
                'для имени каждого члена верно вложенное'),
        _awaits('archive.name_match_count_in_range', _count_in_range(_name, _kind), (*span, kind, inner, DEPTH),
                'в архиве от {min} до {max} членов с именем, для которого верно: {inner}',
                'the archive has {min}–{max} members whose name satisfies: {inner}',
                'число членов, для имени которых верно вложенное, в диапазоне'),
        _awaits('archive.every_size_matches', _every(_size, _files_only), (inner, DEPTH),
                'для размера каждого файла архива верно: {inner}', 'for every file size in the archive: {inner}',
                'для размера каждого файла верно вложенное'),
        _awaits('archive.size_match_count_in_range', _count_in_range(_size, _files_only), (*span, inner, DEPTH),
                'в архиве от {min} до {max} файлов с размером, для которого верно: {inner}',
                'the archive has {min}–{max} files whose size satisfies: {inner}',
                'число файлов, для размера которых верно вложенное, в диапазоне'),
        _awaits('archive.every_content_matches', every_content_body, (*content, DEPTH),
                'для содержимого каждого подходящего файла архива верно: {content_inner}',
                'for the contents of every matching file in the archive: {content_inner}',
                'для содержимого каждого файла, прошедшего фильтры имени и размера, верно вложенное'),
        _awaits('archive.content_match_count_in_range', content_count_body,
                (*content, *span, P('if_none', 'bool', False), DEPTH),
                'в архиве от {min} до {max} подходящих файлов с содержимым, для которого верно: {content_inner}',
                'the archive has {min}–{max} matching files whose contents satisfy: {content_inner}',
                'число подходящих файлов, для содержимого которых верно вложенное, в диапазоне'),
    ]
