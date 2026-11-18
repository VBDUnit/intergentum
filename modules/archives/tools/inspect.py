# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы просмотра без распаковки (арх §7): `archive_list` — плоский перечень со свойствами членов, `archive_tree` —
структура деревом, `archive_test` — целостность. Все читают оглавление анализаторами модуля в пуле; мир не меняют —
восстановление после снимка рестартом. Кэп вывода — `[list].max_members_in_answer`, остальное — числом."""
import datetime

from kernel.tools import ToolArgument
from modules.archives import engine, state, texts
from modules.archives.effectors.inspect import INTEGRITY_STEPS
from modules.archives.tools.common import (analysis_value, archive, argument_text, descriptor, effector, flag, integer, notify,
                                           refusing, size_text, structure, unsafe_members)
from modules.archives.tools.progress import Progress

ARCHIVE = ToolArgument('archive_path', 'chunks', argument_text('архив вложением (имя файла из ленты)',
                                                               'the archive as an attachment (its file name)'))
PASSWORD = ToolArgument('password', 'text', argument_text('пароль, если архив зашифрован',
                                                          'the password if the archive is encrypted'),
                        optional=True, secret=True)
RECURSIVE = ToolArgument('recursive', 'text', argument_text(
    'true — заглядывать во вложенные архивы; включайте, когда верхнего уровня не хватило',
    'true looks into nested archives; turn it on when the top level was not enough'), optional=True, default='false')


def _when(mtime):
    if not mtime:
        return '-'
    return datetime.datetime.fromtimestamp(mtime, datetime.timezone.utc).strftime('%Y-%m-%d %H:%M')


def _header(chunk, members, about):
    files = [m for m in members if not m['is_dir']]
    return texts.text('header', name=chunk.visible_name, format=about['format'], files=len(files),
                      dirs=len(members) - len(files), size=size_text(sum(m['size'] or 0 for m in files)),
                      solid=texts.text('solid') if about['is_solid'] else '',
                      hidden=texts.text('hidden_headers') if about['headers_encrypted'] else '')


def _unsafe(members):
    found = unsafe_members(members)
    if not found:
        return []
    return ['', texts.text('unsafe_title')] + [texts.text('unsafe_line', name=name, reason=reason)
                                                for name, reason in found]


def _line(member):
    if member['is_dir']:
        return f'{member["name"].rstrip("/")}/'
    parts = [member['name'], size_text(member['size']), size_text(member['packed']), member['kind'],
             _when(member['mtime']), member['method'] or '-']
    if member['encrypted']:
        parts.append(texts.text('encrypted_mark'))
    if member['link_target']:
        parts.append(f'-> {member["link_target"]}' + (' (!)' if member['link_suspicious'] else ''))
    return ' | '.join(parts)


@refusing
async def archive_list(archive_path, password=None, recursive='false'):
    chunk, _fmt = await archive(archive_path)
    depth = engine.INTO_ARCHIVES if flag(recursive, 'recursive') else engine.RECURSIVE
    members, about = await structure(chunk, password, depth)
    if not members:
        return texts.text('empty', name=chunk.visible_name)
    limit = state.SETTINGS.list.max_members_in_answer
    out = [_header(chunk, members, about), '', 'name | size | packed | kind | time (UTC) | method']
    out += [_line(member) for member in members[:limit]]
    if len(members) > limit:
        out.append(texts.text('folded', count=len(members) - limit, total=len(members)))
    return '\n'.join(out + _unsafe(members))


def _tree(members, max_depth, dirs_only):
    """Дерево из путей членов: папки — из префиксов путей; член вложенного архива — под ним (`имя!`)."""
    root = {}
    for member in members:
        parts = [part for part in member['name'].split('/') if part]      # `внутр.zip!` — узел вложенного архива
        node = root
        for index, part in enumerate(parts):
            last = index == len(parts) - 1
            if last and not member['is_dir']:
                if not dirs_only:
                    node.setdefault(part, None)
                break
            child = node.get(part)
            if not isinstance(child, dict):
                child = node[part] = {}
            node = child
    lines = []

    def walk(node, level):
        for name in sorted(node, key=lambda key: (not isinstance(node[key], dict), key.casefold())):
            child = node[name]
            folder = isinstance(child, dict)
            shown = (name[:-1] + ' [archive]') if name.endswith('!') else name
            lines.append('  ' * level + shown + ('/' if folder and not name.endswith('!') else ''))
            if folder and (max_depth is None or level + 1 < max_depth):
                walk(child, level + 1)
    walk(root, 0)
    return lines


@refusing
async def archive_tree(archive_path, password=None, max_depth='', dirs_only='false', recursive='false'):
    chunk, _fmt = await archive(archive_path)
    depth = engine.INTO_ARCHIVES if flag(recursive, 'recursive') else engine.RECURSIVE
    levels = integer(max_depth, 'max_depth', 1) if (max_depth or '').strip() else None
    members, about = await structure(chunk, password, depth)
    if not members:
        return texts.text('empty', name=chunk.visible_name)
    lines = _tree(members, levels, flag(dirs_only, 'dirs_only'))
    limit = state.SETTINGS.list.max_members_in_answer
    out = [_header(chunk, members, about), '', texts.text('tree_title', name=chunk.visible_name,
                                                          format=about['format'])]
    out += lines[:limit]
    if len(lines) > limit:
        out.append(texts.text('folded', count=len(lines) - limit, total=len(lines)))
    return '\n'.join(out)


def _names(pairs):
    return ', '.join(name for name, _ in pairs)


@refusing
async def archive_test(archive_path, password=None):
    chunk, _fmt = await archive(archive_path)
    progress = Progress()
    found = {outcome: [] for outcome in engine.INTEGRITY_OUTCOMES}
    count = 0
    async with effector(INTEGRITY_STEPS).session_async(chunk, {'password': password or ''}) as session:
        total = analysis_value(chunk, await anext(session))
        if total:
            progress.show('test_progress', stage=True, done=0, total=total)
        async for step in session:
            outcome, value = analysis_value(chunk, step)
            found[outcome].append(value)
            count += 1
            progress.show('test_progress', done=count, total=total)
        if count != total:
            raise RuntimeError('archive integrity session ended before checking every file')
    if count == len(found['ok']):
        return texts.text('test_ok', name=chunk.visible_name, count=count)
    out = [texts.text('test_report', name=chunk.visible_name, ok=len(found['ok']), count=count)]
    if found['broken']:
        notify('archives.broken_member', count=len(found['broken']))
        out.append(texts.text('test_broken', names=_names(found['broken'])))
    if found['password']:
        out.append(texts.text('test_password', names=_names(found['password'])))
    if found['bad_password']:
        out.append(texts.text('test_bad_password', names=_names(found['bad_password'])))
    if found['unsupported']:
        out.append(texts.text('test_unsupported', names=_names(found['unsupported'])))
    return '\n'.join(out)


def tools(settings):
    return (
        (descriptor('archive_list', {
            'ru': 'Посмотреть содержимое архива без распаковки: плоский перечень членов с размером (распакованным и '
                  'сжатым), видом (файл, папка, ссылка), временем, методом сжатия и шифрованием. Брать, когда нужны '
                  'свойства членов; «что это вообще» быстрее показывает archive_tree. Ответ называет и члены, которые '
                  'на диск не запишутся (опасное имя или вид). Архивы: zip, tar (.gz/.bz2/.xz), 7z, rar, gzip, bzip2, '
                  'xz, cpio, ar.',
            'en': 'Look inside an archive without extracting: a flat list of members with size (unpacked and packed), '
                  'kind (file, folder, link), time, compression method and encryption. Use it when member details '
                  'matter; archive_tree shows "what is this" faster. The answer also names members that will not be '
                  'written to disk (dangerous name or kind). Archives: zip, tar (.gz/.bz2/.xz), 7z, rar, gzip, bzip2, '
                  'xz, cpio, ar.'},
            (ARCHIVE, PASSWORD, RECURSIVE)), archive_list),
        (descriptor('archive_tree', {
            'ru': 'Показать структуру архива деревом: где что лежит, сколько уровней, что за проект внутри. Хороший '
                  'первый шаг, чтобы понять, что в архиве. max_depth — сколько уровней папок, dirs_only=true — только '
                  'папки. Сначала посмотрите каркас, потом вынимайте нужное archive_extract.',
            'en': 'Show the structure of an archive as a tree: where things are, how many levels, what kind of project '
                  'is inside. A good first step to see what an archive holds. max_depth limits folder levels, '
                  'dirs_only=true shows folders only. Look at the outline first, then take what you need with '
                  'archive_extract.'},
            (ARCHIVE, PASSWORD,
             ToolArgument('max_depth', 'text', argument_text('уровней папок; пусто — все', 'folder levels; empty — '
                                                                                          'all'),
                          optional=True, default=''),
             ToolArgument('dirs_only', 'text', argument_text('true — только папки', 'true — folders only'),
                          optional=True, default='false'),
             RECURSIVE)), archive_tree),
        (descriptor('archive_test', {
            'ru': 'Проверить целостность архива: прочитать все файлы до конца и сверить контрольные суммы. Ответ — '
                  'целы ли, какие битые, каким нужен пароль. Ничего не распаковывает.',
            'en': 'Check the integrity of an archive: read every file to the end and verify checksums. The answer says '
                  'whether all are intact, which are damaged and which need a password. Extracts nothing.'},
            (ARCHIVE, PASSWORD)), archive_test),
    )
