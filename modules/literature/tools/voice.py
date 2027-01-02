# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Read declared paths via files. A checked edition describes exactly the ordered inputs at call time."""
from kernel.modules.model import FUNCTION_ASYNC
from modules.literature import voice_report
from modules.literature.voices import LIMIT, Page, coverage, digest, require, turns

READ = 'read_binary_file_pf_async'
WRITE = 'write_binary_file_pf_async'
MAX_UNITS = 256
MAX_BOOK = 12 * 1024 * 1024
FORMAT = 'literature-speech-1'


def _check_api(ctx, *names):
    require(ctx.kernel_module_exists_atomic('files'), 'The files module is unavailable.')
    available = {fn.name for fn in ctx.kernel_get_module_public_functions_atomic('files')
                 if fn.function_class == FUNCTION_ASYNC}
    require(set(names) <= available, 'The required files functions are unavailable.')


def _path(path):
    # Path location is checked by path.inside in the grants, including every explicit manifest line.
    require(0 < len(path) <= 4096 and path == path.strip() and len(path.splitlines()) == 1
            and '{{' not in path and '\x00' not in path, 'Use literal paths, one per line, without outer spaces.')
    return path


async def _read(ctx, path):
    chunk = await ctx.kernel_call_module_function_async('files', READ, _path(path))
    require(chunk.size <= LIMIT, f'Over 256 KiB: {path}. Split into shorter units.')
    return bytes(await chunk.read_all_async(limit=LIMIT))


async def page(ctx, manuscript, brief, start='L1'):
    _check_api(ctx, READ)
    current = Page(await _read(ctx, manuscript), await _read(ctx, brief))
    return current.window(start)


def _card(current, record):
    parts, rows = turns(current, record)
    return dict(format=FORMAT, unit=current.unit, source=current.text_id, brief=current.brief_id,
                record=record, spans=parts), rows


def _pin(unit, raw):
    return unit + '@' + digest(raw)[:16]


async def submit(ctx, manuscript, brief, revision, record, card):
    _check_api(ctx, READ, WRITE)
    require(_path(card).endswith('.yaml'), 'Give a new private .yaml card path.')
    current = Page(await _read(ctx, manuscript), await _read(ctx, brief))
    require(revision == current.revision, 'Stale draft or brief. Check the current page before submitting.')
    require(len(record) <= 32000, 'Split the unit or declare partial coverage.')
    data, rows = _card(current, ctx.kernel_load_yaml_non_atomic(record))
    raw = ctx.kernel_dump_yaml_non_atomic(data).encode('utf-8')
    require(len(raw) <= LIMIT, 'Card over 256 KiB. Split this unit.')
    # The only write is an atomic create. Restart after a snapshot may repeat the exact same call.
    chunk = ctx.kernel_create_binary_chunk_from_bytes_atomic(raw, extension='yaml')
    try:
        await ctx.kernel_call_module_function_async('files', WRITE, chunk, card, False)
    except FileExistsError:
        require(await _read(ctx, card) == raw, 'Card exists. Keep it and use a new version path.')
    note = data['record']
    return dict(receipt=_pin(current.unit, raw), revision=current.revision, card=card,
                coverage=coverage(rows), gaps=note.get('gaps'), at=note['at'],
                choice=note['choice'], exit=note['exit'], next=note['next'])


def _check(current, raw, expected, ctx):
    data = ctx.kernel_load_yaml_non_atomic(raw)
    require(isinstance(data, dict) and data.get('format') == FORMAT, 'Invalid card format.')
    require(current.unit == data.get('unit') and current.brief_id == data.get('brief'), 'Stale brief or unit.')
    require(current.text_id == data.get('source'), 'Edited or substituted manuscript.')
    require(expected == _pin(current.unit, raw), 'Wrong order, changed card or incorrect receipt.')
    rebuilt, rows = _card(current, data.get('record'))
    require(data == rebuilt, 'Changed speech boundaries. Recheck the page before resubmitting.')
    return rows, data['record'].get('gaps')


def _manifest_matches(raw, path, sources):
    """The manifest never grants read access. Compare only with explicit, authorised path arguments."""
    parent, _, name = path.replace('\\', '/').rpartition('/')
    lines = str(raw, 'utf-8-sig').splitlines()
    if name != 'manifest.md' or not parent.endswith('/press') or lines.count('## Sources') != 1:
        return False
    expected = []
    for line in lines[lines.index('## Sources')+1:]:
        if line.startswith('## '):
            break
        if not line.strip():
            continue
        file = line[2:]
        if (not line.startswith('- ') or not file.endswith('.md') or file != file.strip()
                or '/' in file or '\\' in file or file in ('manifest.md', 'design.md')):
            return False
        expected.append(parent + '/' + file)
    return len(set(expected)) == len(expected) and expected == [s.replace('\\', '/') for s in sources]


async def check(ctx, files, order, focus=None, manifest=None):
    _check_api(ctx, READ)
    pins = order.split()
    paths = files.replace('\r\n', '\n').rstrip('\n').split('\n')
    require(1 <= len(pins) <= MAX_UNITS and len(paths) == len(pins)*3, 'Expected one source, brief and card per receipt, one path per line.')
    units = [pin.split('@')[0] for pin in pins]
    require(len(set(units)) == len(units) and len({u.split('.')[0] for u in units}) == 1,
            'Use unique units from a single book.')
    release = {}
    if manifest:
        raw = await _read(ctx, manifest)
        if not _manifest_matches(raw, manifest, paths[::3]):
            return dict(status='unchecked', reason='Supply each source exactly once in press/manifest.md Sources order.')
        release['edition'] = digest((digest(raw) + ' ' + ' '.join(pins)).encode('utf-8'))
    rows, errors, gaps, roster = [], [], [], set()
    seen = set()
    language = None
    size = 0
    for i, pin in enumerate(pins):
        source, brief, card = paths[i*3:i*3+3]
        try:
            require(source not in seen, 'Duplicate manuscript path.')
            seen.add(source)
            bodies = [await _read(ctx, path) for path in (source, brief, card)]
            size += sum(map(len, bodies))
            if size > MAX_BOOK:
                return dict(status='unchecked', reason='Over 12 MiB. Check smaller batches and report separate coverage.')
            current = Page(*bodies[:2])
            require(language is None or language == current.language, 'Mixed languages.')
            language = current.language
            items, gap = _check(current, bodies[2], pin, ctx)
            if len(rows) + len(items) > 50000:
                return dict(status='unchecked', reason='Over 50000 turns. Check batches separately.')
            roster.update(current.cast)
            if len(roster) > 1024:
                return dict(status='unchecked', reason='Over 1024 distinct speakers. Check smaller batches.')
            rows.extend(items)
            if gap:
                gaps.append([current.unit, gap[:100]])
        except (ValueError, OSError) as exc:
            errors.append([i+1, units[i][:48], str(exc)[:155]])
    if errors:
        return dict(status='unchecked', invalid=len(errors), first_errors=errors[:12])
    require(not focus or focus in roster, 'Focus must name a character from the current roster.')
    counts = coverage(rows)
    return dict(status='matched', units=len(pins), language=language, **release,
                scope='manifest' if manifest else 'batch only',
                evidence='Declared speech only. Readability requires a clean read.',
                coverage=counts, partial=bool(gaps or counts['unresolved']), gap_units=len(gaps),
                gaps=gaps[:6], **voice_report.describe(rows, roster, focus))
