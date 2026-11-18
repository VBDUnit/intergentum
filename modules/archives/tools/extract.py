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
from modules.archives.effectors.pack import EXTRACT_STEPS
from modules.archives.tools import extraction_state
from modules.archives.tools.common import (REFUSAL_CODES, Refusal, archive, argument_text, canonize, create_directory,
                                           descriptor, destination, effector, extractor, flag, lines, notify, refuse,
                                           refusing, run_effector, single, structure, write_file)
from modules.archives.tools.inspect import ARCHIVE, PASSWORD
from modules.archives.tools.progress import Progress

UNSAFE_FOUND = 'archives.unsafe_found'
#: Сколько членов вынимать за один заход в пул при распаковке на диск: память воркера — пачка, не весь архив.
DISK_BATCH = 16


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


async def _to_disk(chunk, fmt, members, files, dest, password, overwrite, unsafe, progress):
    ctx = state.CTX
    root = destination(dest)
    await ctx.kernel_wait_world_resumed_async()
    await create_directory(root)
    targets = []
    for member in files:
        try:
            targets.append((member, canonize(root, engine.safe_name(member['name']))))
        except ValueError:
            unsafe.append((member['name'], 'escape_realpath'))
    dirs = 0
    for member in members:
        if member['is_dir'] and not member['archive'] and _reason(member) is None:
            try:
                await ctx.kernel_wait_world_resumed_async()
                await create_directory(canonize(root, engine.safe_name(member['name'])))
                dirs += 1
            except ValueError:
                unsafe.append((member['name'], 'escape_realpath'))
    written, skipped = 0, []
    if targets:
        progress.show('disk_progress', stage=True, done=0, total=len(targets), skipped=0)
    for start in range(0, len(targets), DISK_BATCH):
        batch = targets[start:start + DISK_BATCH]
        made = await run_effector(chunk, extractor(fmt), chunk, {
            'password': password or '', 'members': [member['name'] for member, _ in batch], 'identifiers': [],
            'source': chunk.visible_name})
        made = list(made) if isinstance(made, (list, tuple)) else [made]
        for (member, target), item in zip(batch, made):
            await ctx.kernel_wait_world_resumed_async()
            try:
                await write_file(item, target, overwrite)
                written += 1
            except FileExistsError:
                skipped.append(member['name'])
            progress.show('disk_progress', done=written, total=len(targets), skipped=len(skipped))
    text = texts.text('extracted_disk', dest=root, count=written, dirs=dirs)
    if skipped:
        text += '\n' + texts.text('skipped_existing', names=', '.join(skipped))
    return _answer(text + _unsafe_lines(unsafe), unsafe)


@refusing
async def archive_extract(archive_path, members='', dest='', password=None, overwrite=None):
    progress = Progress()
    to_disk = bool((dest or '').strip())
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
    return await _to_disk(chunk, fmt, selected, files, dest.strip(), password, write_over, unsafe, progress)


def tools(settings):
    return (
        (descriptor('archive_extract', {
            'ru': 'Распаковать архив целиком или выборочно. members — имена или маски членов по одному на строку '
                  '(«docs/*.pdf», папка «src/»); пусто — все файлы. Без dest файлы приходят вложениями к ответу — '
                  'каждый своего типа (docx — документом, png — картинкой, вложенный архив — архивом) и открываются '
                  'их собственными тулами. dest — папка на диске (от рабочей папки), когда файлы должны пережить '
                  'беседу: новая или существующая папка; файлы, которые там уже есть, не перезаписываются (их '
                  'назовёт ответ), перезапись — overwrite=true, только если её просили. Члены с опасными именами '
                  '(выход из папки, абсолютные пути) и ссылки не распаковываются — ответ их назовёт. Сначала '
                  'посмотрите archive_tree или archive_list и берите только нужное.',
            'en': 'Extract an archive whole or in part. members are member names or masks, one per line ("docs/*.pdf", '
                  'a folder "src/"); empty means all files. Without dest the files come back as attachments to the '
                  'answer, each of its own type (a docx as a document, a png as an image, a nested archive as an '
                  'archive), and are opened by their own tools. dest is a folder on disk (relative to the working '
                  'folder) when the files must outlive the conversation: a new or an existing folder; files already '
                  'there are not overwritten (the answer names them), overwrite=true replaces them — only when that '
                  'was asked. Members with dangerous names (leaving the folder, absolute paths) and links are not '
                  'extracted — the answer names them. Look with archive_tree or archive_list first and take only '
                  'what you need.'},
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
                          optional=True, default=settings.extract.default_overwrite))), archive_extract),
    )
