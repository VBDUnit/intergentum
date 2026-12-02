# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждения модуля работы с файлами для движка правил (арх §11): пути (`path.*`), файлы (`file.*`, `binary.*`) и
цели патча (`patch.each_target` — права `apply_patch` на каждый файл патча до запуска, решение владельца 23.10).

Аргумент обычно содержит путь текстом. Проверки места канонизируют путь (`canonize_path` от базы: параметр `base`,
по умолчанию рабочая папка), а `path.access_within` сравнивает текстовые границы файловых деклараций запуска.
Канонизация и всё, что смотрит
на файл, ходят актами — это внешний мир, поэтому такие утверждения асинхронного вида (`can_run_sync` — «нет», работа
— в `body_async`, синхронное тело недостижимо), `sync_allowed=False`. Синхронны только чисто строковые
(`path.ext_in`, `path.matches_glob`). У `path.each_access` разбор синхронный, а сама проверка зависит от вложенного
дерева. Каждому вложенному дереву передаются путь и режим одной декларации.

Путь, который не канонизируется (выход за базу, неоднозначность Windows, петля ссылок), — провал с причиной, не
ошибка: это свойство значения. Ответ мира при чтении файла (нет файла, нет прав) — тоже провал с причиной.

Имена — `<пространство>.<проверка>` (арх §11, канон v26.75). `binary.content_type_is` спрашивает ручку менеджера
мультимодальности (043 §7а) по шапке файла: форматы знают контент-модули, модуль файлов — нет."""
import zlib

from kernel.acts import names as act_names
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.rules import NOT_PROVIDED, AssertionParameter
from kernel.rules import kit
from kernel.tools import NotInToolBodyError
from modules.files import globbing, router, state, textio
from modules.files.public import api
from modules.files.lib import patchlib
from modules.files.lib.path_access import BASE_KEY, ParseError, parse
from modules.files.lib.path_access.tree import DeclarationError, declarations, excess, spell_absolute
from modules.files.public import binary
from modules.files.tools import editing
from modules.files.tools import paths as pathing
from modules.files.tools import textfile
from modules.files.tools.common import Refusal
from sync.threads import run_blocking

VALUE_BASE = AssertionParameter('base', 'str', default='')
CASES = ('auto', 'sensitive', 'insensitive', 'авто', 'важен', 'не важен')
CASE = AssertionParameter('case', 'choice', default='auto', choices=CASES)
SENSITIVE = ('sensitive', 'важен')
INSENSITIVE = ('insensitive', 'не важен')


def never(argument, **params):
    """`can_run_sync` листьев с внешним миром: мгновенного ответа без актов не бывает."""
    return False


def unreachable(argument, ctx=None, **params):
    raise RuntimeError('a synchronous run of a files assertion is unreachable: can_run_sync always answers no')


def not_ready():
    return kit.NOT_READY


#: База по умолчанию в прозе (параметр не задан — рабочая папка).
DEFAULT_BASE = {'ru': 'рабочей папки', 'en': 'the working folder'}


def _filled(params, language):
    values = dict(params)
    if not values.get('base'):
        values['base'] = DEFAULT_BASE[language]
    return values


def _prose(ru, en):
    return {'ru': lambda params: ru.format_map(_filled(params, 'ru')),
            'en': lambda params: en.format_map(_filled(params, 'en'))}


def _case_sensitive(case):
    if case in SENSITIVE:
        return True
    if case in INSENSITIVE:
        return False
    return state.PLATFORM not in ('win32', 'darwin')


class _Bad(Exception):
    """Путь не канонизируется — причина провала (ru, en)."""

    def __init__(self, ru, en):
        super().__init__(en)
        self.ru = ru
        self.en = en


def _canonize(value, base):
    """Синхронно (в пуле): путь → канонический абсолютный от базы; неканонизируемый — `_Bad`."""
    if not isinstance(value, str) or not value.strip():
        raise _Bad('путь пуст или не текст', 'the path is empty or not text')
    rendered, _clean = router.normalize(value)
    root = base if base else api.working_dir()
    try:
        return api.canonize_path(root, rendered)
    except api.PathEscapesBase:
        raise _Bad(f'путь {value!r} выходит за базу {root!r}', f'the path {value!r} leaves the base {root!r}') from None
    except api.LinkDepthExceeded:
        raise _Bad(f'путь {value!r}: петля ссылок', f'the path {value!r}: a link loop') from None
    except api.PathInvalid as error:
        raise _Bad(f'путь {value!r} неоднозначен: {error}', f'the path {value!r} is ambiguous: {error}') from None


async def _canonical(value, base, ctx):
    """→ (канонический путь, None) либо (None, причина провала)."""
    if not base:
        captured, pinned = _bound_working_dir(ctx)
        if captured:
            base = pinned
    try:
        return await run_blocking(_canonize, value, base, sanity=state.alive), None
    except _Bad as bad:
        return None, kit.fail(ctx, bad.ru, bad.en)


def _starts(path, prefix, sensitive):
    if not sensitive:
        path, prefix = path.casefold(), prefix.casefold()
    return path == prefix.rstrip('/') or path.startswith(prefix.rstrip('/') + '/')


def _bound_working_dir(ctx):
    if ctx is not None and ctx.context.prospective:
        if ctx.call_id is None:
            return False, None  # будущий вызов получит текущую рабочую папку при создании
        activity = state.CTX.kernel_get_activity_atomic(ctx.call_id)
    else:
        try:
            activity = state.CTX.kernel_get_current_activity_atomic()
        except NotInToolBodyError:
            return False, None
    return activity.meta.try_get(AREA_SEMILOCAL, BASE_KEY)


# --- пути ---

def canonical_assert_body(argument, inner, ctx, base=''):
    """Составное: канонический путь проверяется вложенным деревом."""
    async def canon():
        return await _canonical(argument, base, ctx)
    path, reason = yield kit.fetch(not_ready, canon, 'канонический путь')
    if path is None:
        return reason
    return (yield from kit.transform(path, inner, ctx, ('канонического пути', 'the canonical path')))


def _access_items(entries, inner, ctx):
    for path, mode, line, column in entries:
        label = ctx.text(f'строка {line}, столбец {column}', f'line {line}, column {column}')
        yield label, inner, {'path': path, 'mode': mode}


def each_in_list_body(argument, inner, ctx):
    try:
        paths = pathing.batch_paths(argument)
    except Refusal as refusal:
        return kit.fail(ctx, refusal.text, refusal.text)
    items = ((ctx.text(f'путь №{index}', f'path #{index}'), inner, path)
             for index, path in enumerate(paths, 1))
    return (yield from kit.quantify(items, inner, kit.EACH, 0, ctx, ('путей', 'paths')))


def each_access_body(argument, inner, ctx):
    if argument is NOT_PROVIDED:
        return True
    entries = []
    try:
        for entry in parse(argument):
            entries.append(entry)
            kit.limited(entries, 'paths')
    except ParseError as error:
        return kit.fail(ctx, error.message('ru'), error.message('en'))
    return (yield from kit.quantify(_access_items(entries, inner, ctx), inner, kit.EACH, 0, ctx,
                                    ('деклараций доступа', 'path access entries')))


def access_within(argument, allowed, ctx=None):
    """Сравнить итоговые режимы заявки и предела на всех границах обоих деревьев."""
    if argument is NOT_PROVIDED or argument is None or argument == '':
        return True
    captured, base = _bound_working_dir(ctx)
    if not captured:
        found, value = state.CTX.kernel_global_try_get_atomic('working_dir')
        base = value if found and isinstance(value, str) and value else None
    system = state.CTX
    fold = state.PLATFORM == 'win32'

    def normalize(entry):
        return spell_absolute(entry, base, system.kernel_is_absolute_path_atomic, system.kernel_sanitize_path_atomic)

    try:
        requested = declarations(argument, normalize, fold=fold, literal=True)
    except (ParseError, DeclarationError) as error:
        return kit.fail(ctx, error.message('ru'), error.message('en'))
    try:
        limit = declarations(allowed, normalize, fold=fold, policy=True, literal=True)
    except (ParseError, DeclarationError) as error:
        line = error.line if isinstance(error, ParseError) else error.entry.line
        return kit.fail(ctx, f'в праве на paths недопустимая строка {line}',
                        f'the paths right contains an invalid entry on line {line}')
    crossing = excess(requested, limit)
    if crossing is None:
        return True
    entry, missing, at_requested_root = crossing
    ru_operation, en_operation = {1: ('чтение', 'read'), 2: ('запись', 'write'),
                                  3: ('чтение и запись', 'read and write')}[missing]
    ru_scope, en_scope = ('на этом пути', 'at this path') if at_requested_root else (
        'в части этого поддерева', 'in part of this subtree')
    return kit.fail(ctx, f'paths, строка {entry.line}, столбец {entry.column}: {entry.path!r} '
                    f'запрашивает {ru_operation}, право не разрешает его {ru_scope}',
                    f'paths, line {entry.line}, column {entry.column}: {entry.path!r} '
                    f'requests {en_operation} access that the right does not allow {en_scope}')


def _patch_targets(text, strip, base):
    """Патч → пути целей до канонизации либо причина `_Bad` (патч не разобрался, путь пустой)."""
    try:
        count = int(strip) if strip is not None and str(strip).strip() else None
    except ValueError:
        raise _Bad(f'strip {strip!r} — не число', f'strip {strip!r} is not a number') from None
    parsed = patchlib.parse(str(text), strip=count)
    if parsed.errors:
        raise _Bad(f'патч не разобрался: {parsed.errors[0]}', f'the patch does not parse: {parsed.errors[0]}')
    root = _canonize(base or '.', '')       # параметр из `uses` бывает None — аргумента у вызова нет
    try:
        return [_canonize(target, '') for target in editing.patch_target_texts(parsed, root)]
    except Refusal as refusal:
        raise _Bad(str(refusal), str(refusal)) from None


def each_target_body(argument, inner, ctx, base='', strip=''):
    """Составное: каждая цель патча (канонический путь, обе стороны переименования) проверяется вложенным деревом."""
    async def targets():
        try:
            return await run_blocking(_patch_targets, argument, strip, base, sanity=state.alive), None
        except _Bad as bad:
            return None, kit.fail(ctx, bad.ru, bad.en)
    paths, reason = yield kit.fetch(not_ready, targets, 'цели патча')
    if paths is None:
        return reason
    if not paths:
        return kit.fail(ctx, 'в патче нет ни одного файла', 'the patch names no file')
    return (yield from kit.quantify(((path, inner, path) for path in dict.fromkeys(paths)), inner, kit.EACH, 0, ctx,
                                    ('целей патча', 'patch targets')))


async def starts_with_async(argument, prefix, ctx=None, base='', case='auto'):
    path, reason = await _canonical(argument, base, ctx)
    if path is None:
        return reason
    prefix_path, reason = await _canonical(prefix, base, ctx)
    if prefix_path is None:
        return reason
    if _starts(path, prefix_path, _case_sensitive(case)):
        return True
    return kit.fail(ctx, f'путь {path} не начинается с {prefix_path}', f'the path {path} does not start with {prefix_path}')


async def _twins(path):
    """Регистровый двойник по компонентам пути (`paths.case_twin` — листинги актами, в пуле)."""
    return await run_blocking(pathing.case_twin, path, sanity=state.alive)


async def no_case_twins_async(argument, ctx=None, base=''):
    path, reason = await _canonical(argument, base, ctx)
    if path is None:
        return reason
    twin = await _twins(path)
    if twin is None:
        return True
    return kit.fail(ctx, f'у компонента {twin[0]!r} пути {path} есть регистровый двойник {twin[1]!r}',
                    f'the component {twin[0]!r} of the path {path} has a case twin {twin[1]!r}')


async def inside_async(argument, dir, ctx=None, case='auto'):
    folder, reason = await _canonical(dir, None, ctx)
    if folder is None:
        return reason
    # аргумент — от рабочей папки, как его разрешит тул: право судит фактический путь (иначе при `dir` = подпапке
    # относительный путь прошёл бы как `dir/x`, а тул записал бы `рабочая/x`)
    path, reason = await _canonical(argument, None, ctx)
    if path is None:
        return reason
    if not _starts(path, folder, _case_sensitive(case)):
        return kit.fail(ctx, f'путь {path} не внутри {folder}', f'the path {path} is not inside {folder}')
    if state.SETTINGS.real_fs.deny_case_twins:
        twin = await _twins(path)
        if twin is not None:
            return kit.fail(ctx, f'у компонента {twin[0]!r} пути {path} есть регистровый двойник {twin[1]!r}',
                            f'the component {twin[0]!r} of the path {path} has a case twin {twin[1]!r}')
    return True


async def _info(argument, base, ctx):
    path, reason = await _canonical(argument, base, ctx)
    if path is None:
        return None, None, reason
    try:
        return path, await textfile.info(path), None
    except PermissionError:
        return path, None, kit.fail(ctx, f'нет доступа к {path}', f'no access to {path}')


async def exists_async(argument, ctx=None, base=''):
    path, found, reason = await _info(argument, base, ctx)
    if reason is not None:
        return reason
    return True if found is not None else kit.fail(ctx, f'пути {path} нет', f'the path {path} does not exist')


async def is_file_async(argument, ctx=None, base=''):
    path, found, reason = await _info(argument, base, ctx)
    if reason is not None:
        return reason
    if found is not None and not found.is_dir:
        return True
    return kit.fail(ctx, f'{path} — не файл', f'{path} is not a file')


async def is_dir_async(argument, ctx=None, base=''):
    path, found, reason = await _info(argument, base, ctx)
    if reason is not None:
        return reason
    if found is not None and found.is_dir:
        return True
    return kit.fail(ctx, f'{path} — не папка', f'{path} is not a folder')


def _extension(value):
    name = str(value).replace('\\', '/').rsplit('/', 1)[-1]
    stem, dot, extension = name.rpartition('.')
    return extension if dot and stem else ''


def ext_in(argument, list, ctx=None):
    """Расширение имени (без точки, регистр не важен) — из `;`-списка; у имени без расширения — пустое."""
    if not isinstance(argument, str):
        return kit.fail(ctx, 'путь не текст', 'the path is not text')
    allowed = {item.strip().lstrip('.').casefold() for item in str(list).split(';') if item.strip()}
    extension = _extension(argument)
    if extension.casefold() in allowed:
        return True
    return kit.fail(ctx, f'расширение {extension!r} не из списка {list!r}',
                    f'the extension {extension!r} is not in the list {list!r}')


#: Символы, которых нет в строке пути (полный набор «однострочного значения»): управляющие C0 с переводом строки, DEL,
#: невидимые и иные пробельные (NEL, неразрывный, огам, U+2000…U+200A, нулевой ширины, разделители строк и абзацев,
#: узкий неразрывный, математический, соединитель слов, идеографический), bidi-переключатели, BOM. Обычный пробел
#: внутри пути законен (`файл с пробелом.mp3`), по краям — нет. Одна правда для прав всех модулей: прежде этот набор
#: (~70 символов, ~700 знаков YAML) расписывался деревом `str.contains_none_of_chars` в каждом поле пути каждого права
#: генераторов `tools/rights_trees/` (трасса coral 12.11: блок прав навыка — сотни тысяч знаков).
PLAIN_FORBIDDEN = frozenset(
    [chr(code) for code in range(0x20)] + ['\x7f', '\x85', '\xa0', '\u1680']
    + [chr(code) for code in range(0x2000, 0x2010)] + ['\u2028', '\u2029']
    + [chr(code) for code in range(0x202a, 0x2030)] + ['\u205f', '\u2060', '\u2066', '\u2067', '\u2068', '\u2069',
                                                       '\u3000', '\ufeff'])


def is_plain_text(argument, max_length, ctx=None):
    """Строка пути: от 1 до `max_length` символов, без управляющих и невидимых (`PLAIN_FORBIDDEN`), без пробела по
    краям. Это форма строки, а не место: куда ведёт путь — `path.inside`, `path.on_virtual` и прочие."""
    if not isinstance(argument, str):
        return kit.fail(ctx, 'путь не текст', 'the path is not text')
    if not 1 <= len(argument) <= max_length:
        return kit.fail(ctx, f'длина пути {len(argument)}, допустимо от 1 до {max_length}',
                        f'the path length is {len(argument)}, allowed 1 to {max_length}')
    bad = next((char for char in argument if char in PLAIN_FORBIDDEN), None)
    if bad is not None:
        return kit.fail(ctx, f'в пути управляющий или невидимый символ U+{ord(bad):04X}',
                        f'the path has a control or invisible character U+{ord(bad):04X}')
    if argument[0] == ' ' or argument[-1] == ' ':
        return kit.fail(ctx, 'путь начинается или кончается пробелом', 'the path starts or ends with a space')
    return True


def matches_glob(argument, glob, ctx=None, case='auto'):
    """Имя (последний компонент пути) — под маску `*` `?` `[..]` (своя, без регулярок)."""
    if not isinstance(argument, str):
        return kit.fail(ctx, 'путь не текст', 'the path is not text')
    name = argument.replace('\\', '/').rstrip('/').rsplit('/', 1)[-1]
    if globbing.matches(name, glob, _case_sensitive(case)):
        return True
    return kit.fail(ctx, f'имя {name!r} не подходит под маску {glob!r}',
                    f'the name {name!r} does not match the mask {glob!r}')


async def _virtual(argument, ctx):
    path, reason = await _canonical(argument, None, ctx)
    if path is None:
        return None, None, reason
    return path, router.target_of(path).virtual, None


async def on_virtual_async(argument, ctx=None):
    path, virtual, reason = await _virtual(argument, ctx)
    if reason is not None:
        return reason
    return True if virtual else kit.fail(ctx, f'{path} — на реальном носителе', f'{path} is on a real medium')


async def on_real_async(argument, ctx=None):
    path, virtual, reason = await _virtual(argument, ctx)
    if reason is not None:
        return reason
    return True if not virtual else kit.fail(ctx, f'{path} — на виртуальном носителе', f'{path} is on a virtual medium')


# --- файлы ---

async def _file(argument, ctx):
    """Существующий файл → (путь, сведения, None) либо (…, причина)."""
    path, found, reason = await _info(argument, None, ctx)
    if reason is not None:
        return None, None, reason
    if found is None or found.is_dir:
        return None, None, kit.fail(ctx, f'{path} — не файл', f'{path} is not a file')
    return path, found, None


async def size_le_async(argument, max, ctx=None):
    path, found, reason = await _file(argument, ctx)
    if reason is not None:
        return reason
    if found.size <= max:
        return True
    return kit.fail(ctx, f'{path}: {found.size} байт — больше {max}', f'{path}: {found.size} bytes — more than {max}')


async def signature_matches_async(argument, signature, ctx=None):
    path, found, reason = await _file(argument, ctx)
    if reason is not None:
        return reason
    head = await textfile.read_window(path, 0, len(signature))
    if bytes(head) == bytes(signature):
        return True
    return kit.fail(ctx, f'первые байты {path} — {bytes(head).hex()}, а не {bytes(signature).hex()}',
                    f'the first bytes of {path} are {bytes(head).hex()}, not {bytes(signature).hex()}')


async def contains_signature_async(argument, signature, ctx=None):
    path, found, reason = await _file(argument, ctx)
    if reason is not None:
        return reason
    hits = await textfile.run(act_names.FS_BINARY_SCAN_SIGNATURE_ACT_NAME, path, bytes(signature), 1, True, 0, None)
    if hits:
        return True
    return kit.fail(ctx, f'в {path} нет {bytes(signature).hex()}', f'{path} does not contain {bytes(signature).hex()}')


async def content_type_is_async(argument, type, ctx=None):
    """Тип по ручке менеджера равен `type` или принадлежит семейству `type` (`image` ⊇ `image/png`)."""
    path, found, reason = await _file(argument, ctx)
    if reason is not None:
        return reason
    detection = await binary.content_type(path, found)
    wanted = type.strip().casefold()
    detected = detection.content_type
    if detected is not None and (detected == wanted or ('/' not in wanted and detected.split('/', 1)[0] == wanted)):
        return True
    if detection.ambiguous:
        variants = ', '.join(sorted({c.content_type for c in detection.candidates}))
        return kit.fail(ctx, f'тип {path} неоднозначен: {variants}', f'the type of {path} is ambiguous: {variants}')
    if detected is None:
        return kit.fail(ctx, f'тип {path} не распознан', f'the type of {path} is not recognized')
    return kit.fail(ctx, f'тип {path} — {detected}, а не {wanted}', f'the type of {path} is {detected}, not {wanted}')


async def head_contains_signature_async(argument, head_bytes, signature, ctx=None):
    path, found, reason = await _file(argument, ctx)
    if reason is not None:
        return reason
    head = bytes(await textfile.read_window(path, 0, head_bytes))
    if bytes(signature) in head:
        return True
    return kit.fail(ctx, f'в первых {head_bytes} байтах {path} нет {bytes(signature).hex()}',
                    f'the first {head_bytes} bytes of {path} do not contain {bytes(signature).hex()}')


async def filled_with_async(argument, ctx=None, byte_value=0):
    path, found, reason = await _file(argument, ctx)
    if reason is not None:
        return reason
    if await textfile.run(act_names.FS_BINARY_CHECK_FILLED_ACT_NAME, path, byte_value):
        return True
    return kit.fail(ctx, f'не все байты {path} равны {byte_value}', f'not every byte of {path} equals {byte_value}')


def _crc_value(crc):
    text = str(crc).strip().lower()
    if text.startswith('0x'):
        return int(text, 16)
    if text.isdigit() and not any(char in 'abcdef' for char in text) and len(text) != 8:
        return int(text)
    return int(text, 16)


async def crc32_equals_async(argument, crc, ctx=None):
    try:
        wanted = _crc_value(crc)
    except ValueError:
        return kit.fail(ctx, f'CRC {crc!r} — не число', f'the CRC {crc!r} is not a number')
    path, found, reason = await _file(argument, ctx)
    if reason is not None:
        return reason
    value = 0
    window = state.SETTINGS.feed_io.window_bytes
    for offset in range(0, found.size, window):
        value = zlib.crc32(await textfile.read_window(path, offset, window), value)
    if value == wanted:
        return True
    return kit.fail(ctx, f'CRC32 {path} — {value:08x}, а не {wanted:08x}', f'the CRC32 of {path} is {value:08x}, not '
                    f'{wanted:08x}')


async def _binary(argument, ctx):
    path, found, reason = await _file(argument, ctx)
    if reason is not None:
        return None, reason
    sample = await textfile.read_window(path, 0, state.SETTINGS.binary.probe_size)
    return (path, textio.looks_binary(bytes(sample))), None


async def is_binary_async(argument, ctx=None):
    verdict, reason = await _binary(argument, ctx)
    if reason is not None:
        return reason
    path, binary = verdict
    return True if binary else kit.fail(ctx, f'{path} — текстовый', f'{path} is a text file')


async def is_text_async(argument, ctx=None):
    verdict, reason = await _binary(argument, ctx)
    if reason is not None:
        return reason
    path, binary = verdict
    return True if not binary else kit.fail(ctx, f'{path} — бинарный', f'{path} is a binary file')


def _leaf(name, body_async, schema, ru, en, description):
    return dict(name=name, body=unreachable, schema=schema, sync_allowed=False, description=description,
                prose=_prose(ru, en), can_run_sync=never, body_async=body_async)


def _sync(name, body, schema, ru, en, description):
    return dict(name=name, body=body, schema=schema, sync_allowed=True, description=description, prose=_prose(ru, en))


VALUE_DIR = AssertionParameter('dir', 'str')
SIGNATURE = AssertionParameter('signature', 'bytes')
ASSERTIONS = (
    dict(name='path.each_in_list', body=each_in_list_body, schema=(AssertionParameter('inner', 'assertion'),),
         sync_allowed=True, description='каждый путь из списка чтения проверяется вложенным деревом',
         prose=_prose('для каждого пути в списке верно: {inner}', 'every path in the list satisfies: {inner}')),
    _sync('path.access_within', access_within, (AssertionParameter('allowed', 'str'),),
          'декларации доступа в пределах установленного дерева', 'path access within the configured rule tree',
          'итоговые операции каждой области заявки входят в предел, заданный деревом доступа'),
    dict(name='path.each_access', body=each_access_body, schema=(AssertionParameter('inner', 'assertion'),),
         sync_allowed=True, description='каждая декларация доступа проверяется как словарь {path, mode}',
         prose=_prose('для каждой пары пути и режима верно: {inner}', 'every path and access mode pair satisfies: {inner}')),
    dict(name='path.canonical_assert', body=canonical_assert_body,
         schema=(AssertionParameter('inner', 'assertion'), VALUE_BASE), sync_allowed=False, awaits=True,
         description='канонический путь (от базы) проверяется вложенным деревом',
         prose=_prose('путь, канонизированный от {base}, удовлетворяет: {inner}',
                      'the path canonized from the base {base} satisfies: {inner}')),
    dict(name='patch.each_target', body=each_target_body,
         schema=(AssertionParameter('inner', 'assertion'), VALUE_BASE, AssertionParameter('strip', 'str', default='')),
         sync_allowed=False, awaits=True,
         description='каждая цель патча (канонический путь; у переименования — обе стороны) проверяется вложенным',
         prose=_prose('у каждого файла патча (от {base}, strip {strip}): {inner}',
                      'every file of the patch (from {base}, strip {strip}): {inner}')),
    _leaf('path.starts_with', starts_with_async, (AssertionParameter('prefix', 'str'), VALUE_BASE, CASE),
          'путь, приведённый к абсолютному от {base}, начинается с {prefix}',
          'the path made absolute from the base {base} starts with {prefix}',
          'канонический путь начинается с канонического префикса'),
    _leaf('path.no_case_twins', no_case_twins_async, (VALUE_BASE,),
          'на всём протяжении канонизированного пути нет регистровых двойников',
          'no component of the canonized path has a case twin', 'у компонентов пути нет регистровых двойников'),
    _leaf('path.inside', inside_async, (VALUE_DIR, CASE), 'путь внутри папки {dir}', 'the path is inside the folder {dir}',
          'канонический путь внутри канонической папки (и без регистровых двойников при deny_case_twins)'),
    _leaf('path.exists', exists_async, (VALUE_BASE,), 'путь существует', 'the path exists', 'путь существует'),
    _leaf('path.is_file', is_file_async, (VALUE_BASE,), 'путь — файл', 'the path is a file', 'путь — файл'),
    _leaf('path.is_dir', is_dir_async, (VALUE_BASE,), 'путь — папка', 'the path is a folder', 'путь — папка'),
    _sync('path.ext_in', ext_in, (AssertionParameter('list', 'str'),), 'расширение файла входит в список {list}',
          'the file extension is in the list {list}', 'расширение имени из «;»-списка'),
    _sync('path.is_plain_text', is_plain_text, (AssertionParameter('max_length', 'int'),),
          'путь: от 1 до {max_length} символов, без управляющих и невидимых символов и без пробела по краям',
          'a path: 1 to {max_length} characters, no control or invisible characters, no spaces at the ends',
          'форма строки пути (длина, нет управляющих и невидимых символов, нет пробела по краям); место — другими '
          'утверждениями path.*'),
    _sync('path.matches_glob', matches_glob, (AssertionParameter('glob', 'str'), CASE),
          'имя соответствует маске {glob}', 'the name matches the mask {glob}', 'имя под маску * ? [..]'),
    _leaf('path.on_virtual', on_virtual_async, (), 'путь на виртуальном носителе', 'the path is on a virtual medium',
          'путь ведёт на виртуальный носитель (лентовые точки, тома в ОЗУ)'),
    _leaf('path.on_real', on_real_async, (), 'путь на реальном носителе', 'the path is on a real medium',
          'путь ведёт на реальный носитель'),
    _leaf('file.size_le', size_le_async, (AssertionParameter('max', 'int'),), 'размер файла не больше {max} байт',
          'the file size is at most {max} bytes', 'размер файла не больше'),
    _leaf('binary.signature_matches', signature_matches_async, (SIGNATURE,),
          'первые байты файла совпадают с сигнатурой {signature}', 'the first bytes of the file match {signature}',
          'шапка файла — сигнатура'),
    _leaf('binary.contains_signature', contains_signature_async, (SIGNATURE,),
          'в файле встречается сигнатура {signature}', 'the file contains the signature {signature}',
          'сигнатура где-то в файле'),
    _leaf('binary.head_contains_signature', head_contains_signature_async,
          (AssertionParameter('head_bytes', 'int'), SIGNATURE),
          'в первых {head_bytes} байтах файла встречается сигнатура {signature}',
          'the first {head_bytes} bytes of the file contain the signature {signature}', 'сигнатура в шапке'),
    _leaf('binary.content_type_is', content_type_is_async, (AssertionParameter('type', 'str'),),
          'тип контента файла — {type}', 'the content type of the file is {type}',
          'тип по ручке менеджера (043 §7а): равен или формат семейства'),
    _leaf('binary.filled_with', filled_with_async, (AssertionParameter('byte_value', 'int', default=0),),
          'все байты файла равны {byte_value}', 'every byte of the file equals {byte_value}', 'файл из одного байта'),
    _leaf('file.crc32_equals', crc32_equals_async, (AssertionParameter('crc', 'str'),), 'CRC32 файла равен {crc}',
          'the CRC32 of the file equals {crc}', 'CRC32 файла'),
    _leaf('file.is_binary', is_binary_async, (), 'файл бинарный', 'the file is binary', 'файл бинарный (по шапке)'),
    _leaf('file.is_text', is_text_async, (), 'файл текстовый', 'the file is text', 'файл текстовый (по шапке)'),
)
