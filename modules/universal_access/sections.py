# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Адресное извлечение для вызывающего тула. Вложения контейнера проходят тот же выбор извлекателя."""
from dataclasses import dataclass, field

from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.multimodal import EffectorExecutionError
from modules.universal_access import extract, state, texts

CONTENT = 'universal_access.content'
RESULT = 'universal_access.result'
MEMBER = 'container.member'
EXTRACTION = 'container.extract'


@dataclass
class Scan:
    extensions: frozenset
    member_limit: int
    remaining: int
    used: int = 0
    notes: list = field(default_factory=list)

    def debit(self, used):
        if type(used) is not int or not 0 <= used <= self.remaining:
            raise ValueError('invalid container unpacked byte count')
        self.used += used
        self.remaining -= used

    def skip(self, location, reason):
        if reason == 'unpack_limit':
            reason = texts.text('container_budget')
        elif reason == 'unpack_block_unbounded':
            reason = texts.text('container_block_unbounded')
        self.notes.append(texts.text('section_skipped', location='!/'.join(location), reason=reason))


def _index_name(content_type):
    normalized = state.CTX.kernel_normalize_type_hint_atomic(content_type)
    return f'analyzer_{normalized}_members'


def _container_extensions():
    entries = state.CTX.kernel_find_effectors_atomic('analyzer_*_members', 1024)
    return {suffix for entry in entries if (field := entry.parameters.get('extensions')) is not None
            for suffix in field.default}


def _extension(name):
    basename = name.rsplit('/', 1)[-1]
    return basename.rpartition('.')[2].casefold() if '.' in basename else ''


async def _children(chunk, indexer, content_type, scan, location):
    if not scan.remaining or len(location) > state.SETTINGS.limits.max_container_depth:
        scan.skip(location, texts.text('container_budget'))
        return ()
    try:
        listed = await indexer.invoke_async(chunk, {'max_unpacked_bytes': scan.remaining})
        scan.debit(listed['unpacked_bytes'])
        if listed['error']:
            scan.skip(location, listed['error'])
            return ()
        allowed = scan.extensions | _container_extensions() if scan.extensions else ()
        members = []
        for item in listed['value']:
            name, size = item['name'], item['size']
            if allowed and _extension(name) not in allowed:
                continue
            if size is not None and size > min(scan.member_limit, scan.remaining):
                scan.skip((*location, name), texts.text('container_budget'))
                continue
            members.append(name)
        if not members:
            return ()
        name = extract.extractor_name(content_type)
        made, error = await extract._run(name, chunk, content_type, {
            'members': members, 'max_member_bytes': scan.member_limit,
            'max_unpacked_bytes': scan.remaining, 'source': '!/'.join(location),
        })
        if error is not None:
            raise error
        summaries = [value for item in made if (value := item.meta.try_get(AREA_SEMILOCAL, EXTRACTION)[1]) is not None]
        if len(summaries) != 1:
            raise ValueError('container extractor did not return its budget report')
        result = summaries[0]
        scan.debit(result['unpacked_bytes'])
        if result['error']:
            scan.skip(location, result['error'])
        for member, reason in result['skipped']:
            scan.skip((*location, member), reason)
        return [(item, value) for item in made if (value := item.meta.try_get(AREA_SEMILOCAL, MEMBER)[1]) is not None]
    except (EffectorExecutionError, ValueError) as error:
        # При недоставленном отчёте неизвестен фактический расход воркера.
        scan.debit(scan.remaining)
        scan.skip(location, str(error))
        return ()


async def read(chunk, cap, scan, location):
    """Содержимое с цепочкой адресов. Только заявленные контейнеры запускают проход по членам."""
    identified = await extract.content_type_of(chunk)
    content_type, _recognized = identified
    indexer = state.CTX.kernel_get_effector_atomic(_index_name(content_type)) if content_type else None
    if indexer is not None:
        out = []
        for member, name in await _children(chunk, indexer, content_type, scan, location):
            out.extend(await read(member, cap, scan, (*location, name)))
        return out
    if scan.extensions and _extension(location[-1]) not in scan.extensions:
        return []
    made, notes = await extract.extract(chunk, False, cap, source_sections=True, identified=identified)
    for note in notes:
        scan.skip(location, note)
    out = []
    for item in made:
        if isinstance(item, TextChunk):
            copy = state.CTX.kernel_copy_chunk_atomic(item)
            copy.meta.set(AREA_SEMILOCAL, CONTENT, {'path': location[0], 'members': list(location[1:])})
            out.append(copy)
    if not out and not notes and any(isinstance(item, BinaryChunk) for item in made):
        scan.skip(location, texts.text('section_no_text'))
    return out
