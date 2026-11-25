# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`archive_extract` (арх §7): распаковать целиком или выборочно — по умолчанию чанками в ленту (штатный путь
множественного результата), `dest` — файлами на настоящий диск.

В ленту: план и готовые члены сохраняются сообщениями состояния, после загрузки извлечение продолжается.
На диск: безопасность путей — scan_name и canonize_path модуля файлов; запись его публичными функциями.
После загрузки снимка выполнение с dest прерывается. Обе ветки пишут ход работы в собственную ленту."""
from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.identifiers import ChunkId, check_custom_tail, new_identifier_with_custom_tail
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.multimodal import EffectorInputError
from kernel.tools import ToolArgument
from modules.archives import engine, state, texts
from modules.archives.effectors.common import refusal_code
from modules.archives.effectors.pack import EXTRACT_STEPS, EXTRACTED_FROM
from modules.archives.tools import extraction_state
from modules.archives.tools.common import (REFUSAL_CODES, Refusal, archive, argument_text, canonize, create_directory,
                                           descriptor, destination, effector, extractor, flag, lines, notify, refuse,
                                           refusing, run_effector, single, structure, write_file, write_path_key)
from modules.archives.tools.inspect import ARCHIVE, PASSWORD
from modules.archives.tools.progress import Progress

UNSAFE_FOUND = 'archives.unsafe_found'


def _matches(name, masks):
    if not masks:
        return True
    match = state.CTX.kernel_match_wildcard_atomic
    plain = name.rstrip('/')
    for mask in masks:
        bare = mask.rstrip('/')
        if plain == bare or plain.startswith(bare + '/') or match(mask, plain):
            return True
    return False


def _identifier(name):
    """Идентификатор с хвостом — имя члена без расширения; имя не годится для хвоста — без хвоста (полный id)."""
    stem, _extension = engine.split_name(name)
    try:
        check_custom_tail(stem)                 # имя члена, негодное в хвост (арх 005), — без хвоста
    except ValueError:
        return ChunkId.generate().value
    return new_identifier_with_custom_tail(ChunkId, stem).value


def _answer(text, unsafe):
    chunk = TextChunk(text)
    if unsafe:
        chunk.meta.set(AREA_SEMILOCAL, UNSAFE_FOUND, True)
    return chunk


def _unsafe_lines(unsafe):
    if not unsafe:
        return ''
    notify('archives.unsafe_member_rejected', count=len(unsafe))
    lines = [texts.text('unsafe_title')]
    lines.extend(texts.text('unsafe_line', name=name, reason=texts.reason(reason)) for name, reason in unsafe)
    return '\n\n' + '\n'.join(lines)


def _reason(member):
    return engine.unsafe_reason(member['name']) or engine.kind_reason(member)


async def _to_feed(chunk, plan, password, progress, resumed=False):
    ctx = state.CTX
    names, completed = plan.names, plan.completed
    total, start = len(names), len(completed)
    if total:
        progress.show('extract_resume' if resumed else 'extract_progress', stage=True, done=start, total=total)
    if start < total:
        parameters = {'password': password or '', 'members': names, 'start': start, 'source': chunk.visible_name}
        try:
            async with effector(EXTRACT_STEPS).session_async(chunk, parameters) as session:
                for _ in range(start):
                    if not isinstance(await anext(session, None), TextChunk):
                        raise RuntimeError('archive extraction did not replay a saved member')
                async for item in session:
                    position = len(completed)
                    if position >= total or not isinstance(item, BinaryChunk):
                        raise RuntimeError('archive extraction yielded an unexpected member')
                    report = progress.message('extract_progress', done=position + 1, total=total)
                    extraction_state.write_member(progress.activity, position, item, report)
                    completed.append(item)
        except EffectorInputError as error:
            code, detail = refusal_code(error.text)
            if code in REFUSAL_CODES:
                raise refuse(code, chunk, detail) from error
            raise
    if len(completed) != total:
        raise RuntimeError('archive extraction ended before completing the plan')
    made = tuple(ctx.kernel_copy_chunk_atomic(item, identifier=ChunkId.parse(_identifier(name)))
                 for name, item in zip(names, completed))
    shown = '\n'.join(f'  {name} → {item.visible_name}' for name, item in zip(names, made))
    text = texts.text('extracted_feed', count=total, lines=shown) + _unsafe_lines(plan.unsafe)
    return (_answer(text, plan.unsafe),) + made


def _prefix_parts(value):
    parts = value.removesuffix('/').split('/')
    if (len(value) > 4096 or '\\' in value or any(not part or len(part) > 255 or part == '.' for part in parts)
            or engine.unsafe_reason(value) is not None):
        raise Refusal(texts.text('strip_prefix_invalid'))
    return engine.safe_name(value).split('/')


def _target(root, member, prefix):
    name = member['name']
    parts = engine.safe_name(name).split('/')
    if parts[:len(prefix)] != prefix or (parts == prefix and not member['is_dir']):
        raise Refusal(texts.text('strip_prefix_mismatch', member=name, prefix='/'.join(prefix)))
    rest = parts[len(prefix):]
    return canonize(root, '/'.join(rest)) if rest else root


def _check_targets(planned):
    explicit, parents = {}, {}
    for member, path in planned:
        key = write_path_key(path)
        name = member['name'] + '/' if member['is_dir'] and not member['name'].endswith('/') else member['name']
        existing = explicit.get(key)
        conflict = existing[0] if existing is not None else None
        if conflict is None and not member['is_dir']:
            conflict = parents.get(key)
        if conflict is not None:
            raise Refusal(texts.text('strip_prefix_collision', first=conflict, second=name, target=path))
        for depth in range(1, len(key)):
            parent = key[:depth]
            ancestor = explicit.get(parent)
            if ancestor is not None:
                ancestor_name, is_dir, ancestor_path = ancestor
                if not is_dir:
                    raise Refusal(texts.text('strip_prefix_collision', first=ancestor_name, second=name,
                                             target=ancestor_path))
            parents.setdefault(parent, name)
        explicit[key] = (name, member['is_dir'], path)


async def _disk_plan(root, files, directories, prefix, unsafe):
    targets = []
    folders = []
    for members, planned in ((files, targets), (directories, folders)):
        for member in members:
            await state.CTX.kernel_wait_world_resumed_async()
            try:
                planned.append((member, _target(root, member, prefix)))
            except ValueError:
                unsafe.append((member['name'], 'escape_realpath'))
    if prefix:
        _check_targets(targets + folders)
    return targets, folders


async def _make_directories(root, folders, unsafe):
    ctx = state.CTX
    await ctx.kernel_wait_world_resumed_async()
    await create_directory(root)
    dirs = 0
    for member, path in folders:
        try:
            if path != root:
                await ctx.kernel_wait_world_resumed_async()
                await create_directory(path)
            dirs += 1
        except ValueError:
            unsafe.append((member['name'], 'escape_realpath'))
    return dirs


def _batch_problem(names, chunks, source):
    if len(names) != len(chunks):
        return 'count', 0
    for position, (name, item) in enumerate(zip(names, chunks), 1):
        if not isinstance(item, BinaryChunk):
            return 'type', position
        found, origin = item.meta.try_get(AREA_SEMILOCAL, EXTRACTED_FROM)
        if not found or origin != {'archive': source, 'member': name}:
            return 'origin', position
    return None


async def _to_disk(chunk, fmt, members, files, dest, prefix, password, overwrite, unsafe, progress):
    ctx = state.CTX
    await ctx.kernel_wait_world_resumed_async()
    batch_size = state.SETTINGS.extract.disk_batch_size
    root = destination(dest)
    directories = [member for member in members
                   if member['is_dir'] and not member['archive'] and _reason(member) is None]
    targets, folders = await _disk_plan(root, files, directories, prefix, unsafe)
    dirs = 0
    written, skipped = 0, []
    failed = False
    if targets:
        progress.show('disk_progress', stage=True, done=0, total=len(targets), skipped=0)
    else:
        dirs = await _make_directories(root, folders, unsafe)
    for start in range(0, len(targets), batch_size):
        await ctx.kernel_wait_world_resumed_async()
        batch = targets[start:start + batch_size]
        names = [member['name'] for member, _ in batch]
        source = chunk.visible_name
        made = await run_effector(chunk, extractor(fmt), chunk, {
            'password': password or '', 'members': names, 'identifiers': [], 'source': source})
        made = list(made) if isinstance(made, (list, tuple)) else [made]
        problem = _batch_problem(names, made, source)
        if problem is not None:
            reason, position = problem
            notify('archives.extract_batch_mismatch', reason=reason, position=position, start=start,
                   expected=len(batch), received=len(made))
            failed = True
            break
        if start == 0:
            dirs = await _make_directories(root, folders, unsafe)
        for (member, target), item in zip(batch, made):
            await ctx.kernel_wait_world_resumed_async()
            try:
                await write_file(item, target, overwrite)
                written += 1
            except FileExistsError:
                skipped.append(member['name'])
            progress.show('disk_progress', done=written, total=len(targets), skipped=len(skipped))
    report = 'extract_batch_stopped' if failed else 'extracted_disk'
    text = texts.text(report, dest=root, count=written, dirs=dirs)
    if skipped:
        text += '\n' + texts.text('skipped_existing', names=', '.join(skipped))
    return _answer(text + _unsafe_lines(unsafe), unsafe)


@refusing
async def archive_extract(archive_path, members='', dest='', password=None, overwrite=None, strip_prefix=''):
    progress = Progress()
    to_disk = bool((dest or '').strip())
    if strip_prefix and not to_disk:
        raise Refusal(texts.text('strip_prefix_needs_dest'))
    prefix = _prefix_parts(strip_prefix) if strip_prefix else []
    if not to_disk:
        source = single(archive_path)
        if isinstance(source, BinaryChunk) and source.is_corrupted:
            raise Refusal(texts.text('checkpoint_body_missing'))
        plan = await extraction_state.read_state(progress.activity, source)
        if plan is not None:
            return await _to_feed(source, plan, password, progress, resumed=True)
    chunk, fmt = await archive(archive_path)
    listed, _about = await structure(chunk, password, engine.RECURSIVE)
    masks = lines(members)
    selected = [member for member in listed if _matches(member['name'], masks)]
    if masks and not selected:
        raise Refusal(texts.text('no_match', name=chunk.visible_name, members=', '.join(masks)))
    unsafe, files = [], []
    for member in selected:
        if member['is_dir']:
            continue
        if member['kind'] != 'file':
            unsafe.append((member['name'], engine.kind_reason(member) or 'unsafe_type'))
            continue
        if to_disk:
            reason = _reason(member)
            if reason is not None:
                unsafe.append((member['name'], reason))
                continue
        files.append(member)
    if not to_disk:
        limit = state.SETTINGS.extract.max_chunks_per_call
        if len(files) > limit:
            raise Refusal(texts.text('too_many', count=len(files), limit=limit))
        plan = extraction_state.ExtractionState([member['name'] for member in files], unsafe, [])
        extraction_state.write_plan(progress.activity, chunk, plan)
        return await _to_feed(chunk, plan, password, progress)
    write_over = flag(overwrite, 'overwrite', state.SETTINGS.extract.default_overwrite)
    return await _to_disk(chunk, fmt, selected, files, dest.strip(), prefix, password, write_over, unsafe, progress)


_DESCRIPTION = (
    'Extract an archive whole or in part. Use archive_tree or archive_list first and take only what you need. '
    'Set members to names or masks, one per line ("docs/*.pdf", a folder "src/"), or leave it empty for all files. '
    'Without dest, files come back as attachments of their own types. To save files on disk, set dest to a new or '
    'existing folder. Relative paths start in the working folder. Member paths are preserved under dest. '
    'With overwrite=false, the answer lists existing files that were skipped. '
    'Set overwrite=true only if the user wants to replace them. With dest, use strip_prefix to remove a shared '
    'internal folder. For example, strip_prefix=04-shatter-camera/ writes 04-shatter-camera/0000.png to dest/0000.png. '
    'Select members within that folder. The answer lists skipped links and members with unsafe paths.'
)


def tools(settings):
    return (
        (descriptor('archive_extract', dict.fromkeys(('en', 'ru'), _DESCRIPTION),
            (ARCHIVE,
             ToolArgument('members', 'text', argument_text('имена или маски по одному на строку; пусто — все',
                                                           'names or masks, one per line; empty — all'),
                          optional=True, default=''),
             ToolArgument('dest', 'text', argument_text('папка на диске; пусто — вложениями к ответу',
                                                        'a folder on disk; empty — attachments to the answer'),
                          optional=True, default=''),
             PASSWORD,
             ToolArgument('overwrite', 'text', argument_text('true — перезаписывать существующие файлы в dest',
                                                             'true overwrites existing files in dest'),
                          optional=True, default=settings.extract.default_overwrite),
             ToolArgument('strip_prefix', 'text', argument_text('общий относительный каталог внутри архива; нужен dest',
                                                                'shared relative folder inside the archive; requires dest'),
                          optional=True, default=''))), archive_extract),
    )
