# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы правки по тексту (арх §7, группа `file_writing`): `edit_file` (кусок → кусок или строки → текст),
`apply_diff` (блоки SEARCH/REPLACE), `apply_patch` (unified / git / Codex, несколько файлов), `insert_into_file`.

Движок — либа `patchlib` (копия в `lib/`): разбор форматов, ступени 1–4 лестницы нечёткого попадания, «всё или
ничего», сохранение переводов строк и BOM. Ступени 0, 5, 6 — `fuzzy_edit` поверх разобранной правки: не легший ханк
переписывается строками файла и прогоняется снова. Кодировку файла определяет модуль (канон кодировок, детект ядра) и
отдаёт движку явно — либа сама различает только UTF-8 и cp1251.

Цели читаются и пишутся под замками файлов модуля одной операцией: сверка `expect`, разбор, запись — без окна. Тяжёлое
(поиск по лестнице) — в пуле потоков слоя. Восстановление после снимка (арх §16): `apply_diff`, `apply_patch`,
`insert_into_file` — ОБРЫВ; у `edit_file` судьба зависит от формы вызова — контракт РЕСТАРТ, и текстовая форма при
повторе (`RESTARTED`) отвечает обрывом сама, строчная повторяется."""
import dataclasses
import difflib

from kernel.acts import names as act_names
from modules.files import fuzzy_edit, state, texts, textio
from modules.files.lib import patchlib
from modules.files.tools import paths as pathing
from modules.files.tools import textfile
from modules.files.tools.common import (ABORT, GROUP_WRITING, RESTART, RESTARTED, argument, as_bool, as_int, joined,
                                        locked, refuse, tool)
from sync.threads import run_blocking

#: Исходы ханка движка, после которых модуль пробует свои ступени (остальное — двусмысленность, перекрытие… — честный
#: отказ движка).
NOT_LANDED = ('not-found', 'context-not-found')
#: Ступени модуля по порядку на один ханк.
STEPS = ('unescape', 'levenshtein')
DIFF_CONTEXT = 3


@dataclasses.dataclass
class _Target:
    path: str
    data: bytes | None
    decoded: textio.Decoded | None
    found: object


async def _read_target(path, encoding, expect=None):
    """Цель правки под замком: байты, вид текста (кодек для движка), сведения; бинарный — отказ."""
    found = await textfile.info(path)
    if found is not None and found.is_dir:
        raise refuse('not_a_file', path=path)
    textfile.check_expect(path, found, expect)
    if found is None:
        return _Target(path, None, None, None)
    decoded, found = await textfile.read_text(path, encoding, for_modify=True)
    data = await textfile.read_window(path, 0, found.size)
    return _Target(path, data, decoded, found)


def _options(targets, fuzz=0):
    """Опции движка: кодировка — модулем (одна на правку: у целей с разными — по файлу, через `encoding` нельзя)."""
    codecs = {target.decoded.codec for target in targets if target.decoded is not None}
    encoding = codecs.pop() if len(codecs) == 1 else None
    return patchlib.make_options('careful', max_fuzz=fuzz, encoding=encoding,
                                 new_file_encoding=textio.resolve_codec(state.SETTINGS.encoding.write_new)[0])


def _file_lines(target):
    if target.decoded is None:
        return []
    return target.decoded.text.replace('\r\n', '\n').replace('\r', '\n').split('\n')


def _ladder(patch, targets, options):
    """Движок + ступени модуля (синхронно, в пуле): → (исход движка, правка, посадки модуля, причины отказов)."""
    landings = []
    for file_index, op in enumerate(patch.files):
        for hunk_index, hunk in enumerate(op.hunks):
            stripped = fuzzy_edit.strip_numbers(hunk)
            if stripped is not None:
                patch = fuzzy_edit.replace_hunk(patch, file_index, hunk_index, stripped)
                landings.append(fuzzy_edit.Landing(hunk.index, 'numbers'))
    files = {path: target.data for path, target in targets.items()}
    result = patchlib.apply(patch, files, options)
    tried = {}
    fuzzy_settings = state.SETTINGS.fuzzy
    while not result.ok:
        progressed = False
        for file_index, (op, plan) in enumerate(zip(patch.files, result.files)):
            target = targets.get(op.path)
            if target is None or target.decoded is None:
                continue
            outcome = {hunk_result.index: hunk_result.status for hunk_result in plan.hunks}
            for hunk_index, hunk in enumerate(op.hunks):
                if outcome.get(hunk.index) not in NOT_LANDED:
                    continue
                done = tried.setdefault((file_index, hunk.index), set())
                for step in STEPS:
                    if step in done:
                        continue
                    done.add(step)
                    if step == 'unescape':
                        changed, landing = fuzzy_edit.unescape(hunk, target.decoded.text), \
                            fuzzy_edit.Landing(hunk.index, 'unescape')
                    else:
                        changed, landing = fuzzy_edit.levenshtein(hunk, _file_lines(target), fuzzy_settings.threshold,
                                                                  fuzzy_settings.margin)
                    if changed is not None:
                        patch = fuzzy_edit.replace_hunk(patch, file_index, hunk_index, changed)
                        landings.append(landing)
                        progressed = True
                        break
        if not progressed:
            break
        result = patchlib.apply(patch, files, options)
    return result, patch, landings


def _landing_notes(landings):
    notes = []
    for landing in landings:
        if landing.step == 'numbers':
            notes.append(texts.text('edit_numbers', hunk=landing.hunk))
        elif landing.step == 'unescape':
            notes.append(texts.text('edit_unescape', hunk=landing.hunk))
        else:
            notes.append(texts.text('edit_fuzzy', hunk=landing.hunk, percent=int(landing.similarity * 100),
                                    first=landing.first, last=landing.last))
    return notes


def _decode_output(data, target):
    codec = target.decoded.codec if target.decoded is not None else 'utf-8'
    bom = target.decoded.bom if target.decoded is not None else b''
    body = data[len(bom):] if bom and data.startswith(bom) else data
    return body.decode(codec, errors='replace')


def _report(result, targets, dry_run):
    """Отчёт: текст движка, на каждый изменённый файл — фрагменты вокруг правок (или дифф при `dry_run`)."""
    parts = [result.message]
    for plan in result.files:
        path = plan.new_path or plan.path
        data = result.outputs.get(path, result.outputs.get(plan.path))
        target = targets.get(plan.path)
        if data is None or target is None:
            continue
        new_text = _decode_output(data, target)
        if dry_run:
            old_lines = _file_lines(target)
            diff = difflib.unified_diff(old_lines, new_text.replace('\r\n', '\n').replace('\r', '\n').split('\n'),
                                        plan.path, path, n=DIFF_CONTEXT, lineterm='')
            parts.append('\n'.join(diff))
            continue
        lines = textfile.split_lines(new_text)
        for hunk in plan.hunks:
            if hunk.new_line is None or hunk.status != 'applied':
                continue
            last = hunk.end_line if hunk.end_line is not None else hunk.new_line
            parts.append(textfile.snippet(lines, hunk.new_line - 1, max(hunk.new_line, last) - 1))
    return '\n'.join(part for part in parts if part)


async def _write_outputs(result):
    """Новые байты целей, затем удаления (у переименования движок отдаёт новое имя с байтами и старое — `None`)."""
    for path, data in result.outputs.items():
        if data is not None:
            await textfile.write_bytes(path, data)
    for path, data in result.outputs.items():
        if data is None:
            await textfile.run(act_names.FS_FILE_DELETE_ACT_NAME, path)


async def _apply(patch, targets, dry_run, fuzz=0):
    options = _options(targets.values(), fuzz)
    result, _patch, landings = await run_blocking(_ladder, patch, targets, options, sanity=state.alive)
    if result.ok and not dry_run:
        await _write_outputs(result)
    return joined(*_landing_notes(landings), _report(result, targets, dry_run))


# --- edit_file ---

def _first(*values):
    return next((value for value in values if value is not None), None)


async def edit_file(path, old_text=None, new_text=None, replace_all=None, expected_count=None, from_line=None,
                    to_line=None, text=None, dry_run=None, expect=None, encoding=None, old_str=None, old_string=None,
                    search=None, new_str=None, new_string=None, replace=None, expected_replacements=None):
    old = _first(old_text, old_str, old_string, search)
    new = _first(new_text, new_str, new_string, replace)
    textual = old is not None or new is not None
    by_lines = from_line is not None or to_line is not None or text is not None
    if textual == by_lines:
        raise refuse('edit_forms')
    dry = as_bool('dry_run', dry_run) if dry_run is not None else False
    if by_lines:
        return await _edit_lines(path, from_line, to_line, text, dry, expect, encoding)
    if RESTARTED.get():
        return texts.text('aborted')            # текстовая форма — ОБРЫВ (арх §16): повтор лёг бы второй раз
    if old is None or new is None:
        raise refuse('edit_pair')
    if old == '':
        raise refuse('edit_old_empty')
    every = as_bool('replace_all', replace_all) if replace_all is not None else False
    count_text = _first(expected_count, expected_replacements)
    count = as_int('expected_count', count_text, low=1) if count_text is not None else None
    target_path = (await pathing.locate_async(path, pathing.EXISTING, 'path')).path
    async with locked(target_path):
        target = await _read_target(target_path, encoding, expect)
        seed = patchlib.str_replace(target_path, target.data, old, new, replace_all=every, expected=count,
                                    options=_options((target,)), dry_run=True)
        if seed.patch is None or seed.patch.errors:
            return seed.message
        return await _apply(seed.patch, {target_path: target}, dry)


async def _edit_lines(path, from_line, to_line, text, dry, expect, encoding):
    """Строчная форма: строки `from_line`..`to_line` (с единицы) → `text`."""
    if from_line is None or to_line is None or text is None:
        raise refuse('edit_forms')
    first = as_int('from_line', from_line, low=1)
    last = as_int('to_line', to_line, low=first)
    target_path = (await pathing.locate_async(path, pathing.EXISTING, 'path')).path
    async with locked(target_path):
        target = await _read_target(target_path, encoding, expect)
        lines = textfile.split_lines(target.decoded.text)
        if last > len(lines):
            raise refuse('lines_none', total=len(lines), first=last)
        body = textfile.agent_lines(text, textfile.newline_of(target.decoded))
        if last == len(lines) and not lines[-1].endswith(('\n', '\r')) and body:
            body[-1] = body[-1].rstrip('\r\n')  # у файла не было перевода строки в конце — и не будет
        changed = lines[:first - 1] + body + lines[last:]
        if dry:
            diff = difflib.unified_diff([line.rstrip('\r\n') for line in lines],
                                        [line.rstrip('\r\n') for line in changed], target_path, target_path,
                                        n=DIFF_CONTEXT, lineterm='')
            return '\n'.join(diff) or texts.text('diff_same')
        data, _codec = textfile.encoded(''.join(changed), target.decoded)
        await textfile.write_bytes(target_path, data)
    end = first + max(len(body), 1) - 1
    return joined(texts.text('edited_lines', path=target_path, first=first, last=last, new_first=first, new_last=end),
                  textfile.snippet(changed, first - 1, end - 1), texts.text('lines_shift'))


# --- apply_diff ---

async def apply_diff(path, diff, dry_run=None, expect=None, encoding=None):
    dry = as_bool('dry_run', dry_run) if dry_run is not None else False
    target_path = (await pathing.locate_async(path, pathing.EXISTING, 'path')).path
    patch = patchlib.parse(str(diff), 'search-replace', path=target_path)
    if patch.errors:
        return patchlib.apply(patch, {target_path: None}).message
    foreign = {op.path for op in patch.files} - {target_path}
    if foreign:
        raise refuse('diff_one_file', path=target_path, other=', '.join(sorted(foreign)))
    async with locked(target_path):
        target = await _read_target(target_path, encoding, expect)
        return await _apply(patch, {target_path: target}, dry)


# --- apply_patch ---

def patch_target_text(base, path, flags):
    """Путь из патча → путь цели до канонизации: абсолютный — как есть, иначе от `base`. Пустой или с управляющими
    символами — отказ. Одна правда для тула и утверждения `patch.each_target`."""
    if 'empty' in flags or 'control-chars' in flags:
        raise refuse('path_invalid', path=path, reason='empty or control characters')
    return path if 'absolute' in flags else base.rstrip('/') + '/' + path


def patch_target_texts(parsed, base):
    """Все цели разобранного патча (и обе стороны переименования) → пути до канонизации."""
    out = []
    for op in parsed.files:
        out.append(patch_target_text(base, op.path, op.path_flags))
        if op.new_path is not None:
            out.append(patch_target_text(base, op.new_path, op.new_path_flags))
    return out


async def _patch_target(base, path, flags, mode):
    """Путь из патча → канонический путь цели; без нечёткого попадания (вид `EXISTING` / `NEW`). Права на цели
    проверяет распознаватель до запуска — утверждением `patch.each_target` на аргументе `patch` (арх §11)."""
    return (await pathing.locate_async(patch_target_text(base, path, flags), mode, None)).path


async def apply_patch(patch, strip=None, base=None, fuzz=None, dry_run=None, expect=None, diff=None, input=None):
    text = _first(patch, diff, input)
    if text is None:
        raise refuse('patch_empty')
    dry = as_bool('dry_run', dry_run) if dry_run is not None else False
    strip_count = as_int('strip', strip, low=0) if strip is not None else None
    fuzz_count = as_int('fuzz', fuzz if fuzz is not None else state.SETTINGS.tools.patch_fuzz, low=0, high=3)
    base_path = await pathing.canonical_async(base if base is not None else '.')
    parsed = patchlib.parse(str(text), strip=strip_count)
    if parsed.errors:
        return patchlib.apply(parsed, {}).message
    ops = []
    for op in parsed.files:
        mode = pathing.NEW if op.kind in ('create', 'copy') else pathing.EXISTING
        target = await _patch_target(base_path, op.path, op.path_flags, pathing.EXISTING if op.kind == 'copy'
                                     else mode)
        new_target = None
        if op.new_path is not None:
            new_target = await _patch_target(base_path, op.new_path, op.new_path_flags, pathing.NEW)
        ops.append(dataclasses.replace(op, path=target, new_path=new_target))
    canonical_patch = dataclasses.replace(parsed, files=ops)
    paths = sorted({op.path for op in ops} | {op.new_path for op in ops if op.new_path})
    if expect is not None and len({op.path for op in ops}) != 1:
        raise refuse('expect_one')
    async with locked(*paths):
        targets = {}
        for op in ops:
            if op.path not in targets:
                targets[op.path] = await _read_target(op.path, None, expect)
            if op.new_path and op.new_path not in targets:
                targets[op.new_path] = await _read_target(op.new_path, None)   # занятость цели решит движок
        return await _apply(canonical_patch, targets, dry, fuzz_count)


# --- insert_into_file ---

async def insert_into_file(path, after_line=None, text=None, expect=None, encoding=None, insert_line=None, line=None,
                           new_str=None, content=None):
    where_text = _first(after_line, insert_line, line)
    body = _first(text, new_str, content)
    if where_text is None or body is None:
        raise refuse('insert_args')
    where = as_int('after_line', where_text, low=0)
    target_path = (await pathing.locate_async(path, pathing.EXISTING, 'path')).path
    async with locked(target_path):
        target = await _read_target(target_path, encoding, expect)
        total = len(textfile.split_lines(target.decoded.text))
        if where > total:
            raise refuse('lines_none', total=total, first=where)
        result = patchlib.insert(target_path, target.data, where, str(body), options=_options((target,)))
        if result.ok:
            await _write_outputs(result)
        return _report(result, {target_path: target}, False)


PATH_RU = 'путь (относительный — от рабочей папки)'
PATH_EN = 'path (a relative one is taken from the working folder)'


def _expect():
    return argument('expect', 'штамп файла из read_file (stamp=true) или get_file_info: не совпал — файл не тронут',
                    'the file stamp from read_file (stamp=true) or get_file_info: a mismatch leaves the file untouched',
                    optional=True)


def _encoding():
    return argument('encoding', 'кодировка файла (не указана — определяется сама)',
                    'file encoding (detected when not given)', optional=True)


def _dry():
    return argument('dry_run', 'true — не писать, показать дифф', 'true — do not write, show the diff',
                    optional=True, default=False)


def _alias(name, of):
    return argument(name, f'то же, что {of}', f'same as {of}', optional=True)


def descriptors():
    path = argument('path', PATH_RU, PATH_EN)
    return (
        tool(edit_file, GROUP_WRITING, 'Изменить текстовый файл: заменить кусок old_text на new_text (кусок ищется '
             'и при неточной копии — отступы, кавычки, опечатки; куда попал — в ответе) или строки from_line..to_line '
             'на text (номера ниже правки сдвигаются). Ровно одна форма. Подписи номеров «12→» из чтения не копируй.',
             'Change a text file: replace the old_text piece with new_text (found even from an inexact copy — '
             'indents, quotes, typos; where it landed is in the answer) or lines from_line..to_line with text (lines '
             'below shift). Exactly one form. Do not copy the «12→» number labels from reading.',
             (path, argument('old_text', 'что заменить (кусок файла)', 'what to replace (a piece of the file)',
                             optional=True),
              argument('new_text', 'на что', 'with what', optional=True),
              argument('replace_all', 'заменить все вхождения: true или false',
                       'replace every occurrence: true or false', optional=True, default=False),
              argument('expected_count', 'сколько вхождений ожидается', 'how many occurrences are expected',
                       optional=True),
              argument('from_line', 'первая строка (строчная форма)', 'first line (the line form)', optional=True),
              argument('to_line', 'последняя строка (строчная форма)', 'last line (the line form)', optional=True),
              argument('text', 'замена строк (строчная форма)', 'replacement of the lines (the line form)',
                       optional=True),
              _dry(), _expect(), _encoding(),
              _alias('old_str', 'old_text'), _alias('old_string', 'old_text'), _alias('search', 'old_text'),
              _alias('new_str', 'new_text'), _alias('new_string', 'new_text'), _alias('replace', 'new_text'),
              _alias('expected_replacements', 'expected_count')),
             reading=False, contract=RESTART),
        tool(apply_diff, GROUP_WRITING, 'Применить к файлу блоки SEARCH/REPLACE (<<<<<<< SEARCH … ======= … '
             '>>>>>>> REPLACE, строка :start_line:N — подсказка) по порядку, всё или ничего.',
             'Apply SEARCH/REPLACE blocks (<<<<<<< SEARCH … ======= … >>>>>>> REPLACE, a :start_line:N line is a '
             'hint) to a file in order, all or nothing.',
             (path, argument('diff', 'блоки SEARCH/REPLACE', 'SEARCH/REPLACE blocks'), _dry(), _expect(),
              _encoding()), reading=False, contract=ABORT),
        tool(apply_patch, GROUP_WRITING, 'Применить unified diff (git diff, формат Codex *** Begin Patch) к одному или '
             'нескольким файлам: всё или ничего; создание, удаление, переименование.',
             'Apply a unified diff (git diff, the Codex *** Begin Patch format) to one or several files: all or '
             'nothing; creation, deletion, renaming.',
             (argument('patch', 'патч', 'the patch', optional=True),
              argument('strip', 'сколько компонентов пути отбросить, как patch -p',
                       'how many path components to strip, like patch -p', optional=True),
              argument('base', 'относительно чего пути в патче (по умолчанию — рабочая папка)',
                       'what the patch paths are relative to (the working folder by default)', optional=True),
              argument('fuzz', 'сколько крайних строк контекста ханка можно не совпасть, 0–3',
                       'how many outer context lines of a hunk may mismatch, 0–3', optional=True,
                       default=state.SETTINGS.tools.patch_fuzz),
              _dry(), _expect(), _alias('diff', 'patch'), _alias('input', 'patch')),
             reading=False, contract=ABORT),
        tool(insert_into_file, GROUP_WRITING, 'Вставить текст после строки after_line; 0 — в самое НАЧАЛО файла '
             '(конец — append_to_file).', 'Insert text after line after_line; 0 is the very BEGINNING of the file '
             '(the end — append_to_file).',
             (path, argument('after_line', 'после какой строки; 0 — в начало', 'after which line; 0 — at the top',
                             optional=True),
              argument('text', 'что вставить', 'what to insert', optional=True), _expect(), _encoding(),
              _alias('insert_line', 'after_line'), _alias('line', 'after_line'), _alias('new_str', 'text'),
              _alias('content', 'text')),
             reading=False, contract=ABORT),
    )
