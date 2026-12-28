# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тул `run_python` (арх §7, II.8.2): исполнить скрипт на Typhon в процессе-песочнице.

Порядок тела (арх II.8.2): развернуть объявленные пакеты в пути фасадов по каталогу (неизвестное имя — отказ с
перечнем доступных) → построить правила доступа → собрать параметры запуска → запустить и дождаться → написать ответ.
Монтировать и удерживать нечего: лентовые точки — затенённые файловые акты модуля работы с файлами (арх II.7.2), они
видны скрипту через ядро ФС песочницы и наш обработчик канала. Переслать опубликованные файлы — дело пересылки по
метке, не наше.

**Библиотеку тело зовёт напрямую** (не задачей модуля, как TyphonLight): обработчик канала исполняется изнутри
ожидания результата, то есть в контексте этого тела, — затенённый файловый акт знает, чья это лента. Воркеры пула
принадлежат модулю: тела тулов модуля действуют от его имени, насосы потоков — задачи модуля.

**Сроки — механика ядра**: таймаут тула берётся из `[limits].tool_timeout_sec`, оператор переопределяет его в
`[tool_timeouts]`. Библиотеке — `timeout=None`, а её собственные пределы в `init` — метка «без предела» (`host.NO_LIMIT`).

**Остановка защитой и падение исполнителя — одна нейтральная формулировка** (арх II.3.5): агент не должен вывести,
что за ними разные счётчики. Ошибка скрипта — текстом самой библиотеки (её тексты нейтральны, решение владельца
10.11), с лексемой скрипта на месте ошибки (`texts.script_error`); оператору — точная причина оповещением, текст
скрипта в оповещение не идёт (только длина и хеш, арх §14а Redaction). Остаток запаса и трасса в ленту не идут.

Вывод `print` остаётся в собственной ленте. В общую группу ответа идут законченные части `publish_result`.
`script_output = value` принадлежит только программному значению скрипта. При отмене без публикации сохраняется
одна последняя отметка выполнения. **`inputs`** — YAML-словарь «имя: значение», ключи —
переменные скрипта; разбор — как у `calculate` TyphonLight (дверь YAML ядра, схема `core`)."""
import asyncio
import hashlib
import keyword
from collections import deque

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.notifications import SEVERITY_ERROR, SEVERITY_INFO, SEVERITY_WARNING
from kernel.tools import ToolArgument
from modules.typhon_heavy import access, channel, state, texts
from modules.typhon_heavy.handlers import stopped as stop_delivery
from modules.typhon_heavy.output import OutputReceiver
from modules.typhon_heavy.lib import typhon_heavy as lib
from modules.typhon_heavy.lib.path_access import ParseError
from modules.typhon_heavy.lib.path_access.tree import DeclarationError

NAME = 'run_python'
MODULE = 'typhon_heavy'
#: Метки потоков (арх §7): наружу — текст скрипта и объявленные пути, внутрь — результат и содержимое файлов.
MARKS = ('process', 'filesystem')
META = (('auto_export_mark', MARKS), ('auto_import_mark', MARKS))
IMPORT_KEY = 'import'
#: Глобальный ключ меты чанка (без префикса модуля — письмо сессии графов 02.11) и его значения у этого тула.
SCRIPT_OUTPUT_KEY = 'script_output'
SCRIPT_VALUE = 'value'
SCRIPT_STDOUT = 'stdout'
STOPPED_KEY = 'typhon_heavy.stopped_by_guard'
PACKAGES_SEPARATOR = ';'
#: Остановка защитой и падение исполнителя — одна формулировка (арх II.3.5, II.8.3).
STOPPED_KINDS = frozenset((lib.ErrorKind.BURNOUT, lib.ErrorKind.TIMEOUT, lib.ErrorKind.WORKER_CRASHED))
BROKEN_KINDS = frozenset((lib.ErrorKind.PROTOCOL_VIOLATION, lib.ErrorKind.INTERNAL))

ATTACHMENT_HELP = (
    'Pass full IDs in attachments. In the script, attachments is a list in the same order, including repeats. '
    'Each item has "id" and either "path" for a file or "text" for a text input. '
    'Read text with attachments[0]["text"]. '
    '{{#if feed_files}}If the first input is a file, use open(attachments[0]["path"], "rb"). '
    'attachment_filenames maps each distinct binary ID to its filename under feed_attachments_dir. {{/if}}'
)

OUTPUT_HELP = (
    'Use print(...) for local progress. Use publish_result("Report", data, sep="\\n", end="") for the caller. '
    'Bytes stay binary. Direct package objects can export themselves when their type supports it. '
    'Use publish_result(attachment=0) for the first selected input. '
    '{{#if script_files}}Use publish_result(file=path) to send a readable file with its original filename. '
    'Names without an extension get .bin. Rename invalid attachment names before retrying. '
    'A positional path is text. {{/if}}'
    '{{#if feed_files}}Use feed_attachments_dir + "/temp/name.bin" for a private draft during this run. '
    'For a persistent file, write to an explicitly chosen, permitted disk path. {{/if}}'
    'Completed parts survive later errors. The last expression or exit(value) returns the program value. '
    'Binary values show a size summary. Use publish_result(obj) to deliver a supported object as a file. '
)

_DESCRIPTION = (
    'For the rare short, one-off check that needs no saved file, you can run code inline here. '
    'For scripts, save a .py file and use run_python_file. Everything is forbidden except: values (int, float, Decimal, str, bytes, bool, None, '
    'list, dict, set, tuple), if/elif/else, for, while (including loop else), comprehensions, adjacent string literals, f-strings, top-level `def` called by '
    'name with defaults and keyword arguments, `dict(name=value)`, `dir(obj)`, `hasattr(obj, name)`, '
    '`getattr(obj, name[, default])` for declared readable members, '
    '`try/except/else/finally`, `raise`, `assert`, the built-in functions, `math`, `re` (regular expressions), '
    '`tre` (compatibility), `import` of what is here, `with`, '
    '`del`, `print`, `publish_result` and `exit(value)`{{#if script_files}}, open() and os for files{{/if}}. '
    + OUTPUT_HELP +
    'Avoid printing on every iteration of a hot loop. If an inline script needs revision, save it in your writable '
    'temporary folder, edit it with apply_diff and rerun it with run_python_file. If you need to process many files or pages, '
    'split them into small batches and process each batch in a separate run of the saved script. '
    'Use `import re` at module level for regular expressions. In calls, `f(*items, **options)` expands positional '
    'arguments and named arguments from a dict with string keys. You can unpack items and dicts into collection '
    'literals. Merge two dictionaries with `defaults | overrides`. Update in place with `d |= pairs`. Replace list slices with `a[1:3] = items`. '
    'In `def draw(*points, color, **options)`, points is a tuple, color is required by name, and options holds other named arguments. Use `a @ b` when a '
    'declared package documents matrix multiplication for those types. '
    'Use `dir(obj)` to list declared members and `hasattr(obj, name)` to check a declaration. '
    'Read a declared value with `getattr(obj, name, default)`. Call methods with `obj.method(...)`. '
    'Declare the packages you use in `packages`. {{#if system_font_dir}}System fonts in {{system_font_dir}} are available for reading without a paths entry. {{/if}}Omit `paths` for permitted working-folder access when enabled. '
    'Write one path per line, ending in `r`, `w`, or `rw`. Keep spaces inside path names. '
    + ATTACHMENT_HELP +
    '{{#if feed_files}}Save deliverables in feed_attachments_dir and drafts in its temp/ subfolder. '
    'output_dir is an alias for feed_attachments_dir. For a workspace input use its permitted disk path. '
    '{{/if}}Input data — the inputs argument (a YAML mapping): '
    'its keys arrive as variables. Import is allowed in module-level blocks, but not inside def (including '
    'eval/exec called there). Missing modules raise ModuleNotFoundError.\n'
    '{{#if script_files}}Use `open(path, newline="")` to preserve line endings on read. The default normalizes '
    'line endings to LF on read and uses the system line ending on write. To write LF or CRLF explicitly, '
    'use `newline="\\n"` or `newline="\\r\\n"`.\n{{/if}}'
    '{{#lod}}{{language_prompt}}\n'
    '`import` and `from … import` work for `math`, `re`, `tre`{{#if script_files}}, `os`'
    '{{/if}} and the modules of the declared packages, e.g. `from PIL import Image`, `import docx`, '
    '`from openpyxl.styles import Font`; any other module is an error that names what is available. Package '
    'objects take `[]`, `len()`, `for`, `with`, `del` and operators as in their library, e.g. `ws["A1"] = 5`, '
    '`seg[:1000]`, `a + b`. Catch ordinary errors with try/except; execution stops and forbidden features '
    'cannot be caught. No classes, lambda or globals(). Member names beginning or ending in `_` '
    'are forbidden. Use `getattr(obj, name, default)` to supply a fallback for a missing member. '
    'Declare paths like `FLUX3_Klein r; FLUX3_Klein/jpg_512 rw`. Quote a literal name like `"shots r, final" r`. '
    '{{#if script_files}}Files: open() (text utf-8, or binary with "b"), `with open(...) as f`, os.listdir, '
    'os.chdir, os.walk, os.makedirs, os.remove, os.rename, os.path.abspath/normpath/isabs/exists/isfile/isdir/join/basename/dirname/splitext/getsize — only '
    'in the folders below; catch FileNotFoundError for a missing file or check os.path.exists first. Package methods that take '
    'a file accept a path or a file opened with "b", e.g. Image.open(path), img.save(path), '
    '`with open(path, "rb") as f: Image.open(f)`.'
    '{{else}}The script itself has no file functions (no open()): files are read and written by package methods '
    'that take a path, e.g. Image.open(path), img.save(path).{{/if}}\n'
    '{{#or}}`import` and `from … import` work for `math`, `re`, `tre`{{#if script_files}}, `os`{{/if}} and '
    'the modules of the declared packages (`from PIL import Image`, `import docx`); other modules do not exist. '
    'Package objects take `[]`, `len()`, `for`, `with`, `del` and operators as in their library. '
    'Ordinary errors can be caught; forbidden features and execution stops cannot. No classes, lambda '
    'or member names beginning or ending in `_`. '
    '{{#if script_files}}Files: open(), `with open(...) as f`, os and os.path — only in the folders below; check '
    'os.path.exists first. Package methods take a path or a file opened with "b".'
    '{{else}}No open(): files go through package methods that take a path.{{/if}}\n'
    '{{#or}}`import` works for `math`, `re`, `tre` and the declared packages\' modules. Ordinary errors can be '
    'caught with try/except. '
    '{{#if script_files}}Files: open(), with, os, os.path in the folders below.'
    '{{else}}No open(): files go through package methods that take a path.{{/if}}\n{{/lod}}\n'
    'Libraries: everything is forbidden except the packages declared in the packages argument, under their '
    'usual names; in a package everything is forbidden except what its description lists.\n'
    '{{#if package_count}}Available packages ({{package_count}}):\n{{package_list}}\n'
    '{{#lod}}Declare every package the script uses, separated by `;`, e.g. packages: "Pillow". An undeclared '
    'package does not exist for the script, and neither do its modules. describe_package shows everything a '
    'package allows.'
    '{{#or}}Declare used packages in packages, `;`-separated; details via describe_package.{{/lod}}\n'
    '{{else}}No packages are available under this right. Load the matching content skill, then use '
    '`describe_package` if that skill grants it.{{/if}}'
)
DESCRIPTION = dict.fromkeys(('en', 'ru'), _DESCRIPTION)

ADDITIONAL_MESSAGES = (
    'In run_python scripts everything is forbidden except: values (int, float, Decimal, str, bytes, bool, None, '
    'list, dict, set, tuple), if/elif/else, for, while (including loop else), comprehensions, adjacent string literals, f-strings, top-level `def` called by name '
    'with defaults, keyword-only parameters, `*rest` and `**options`, dict union, list slice assignment, calls and collections with unpacking, `dict(name=value)`, '
    '`dir(obj)`, `hasattr(obj, name)`, '
    '`getattr(obj, name[, default])` for declared readable members, '
    '`try/except/else/finally`, `raise`, `assert`, the built-in functions, `math`, `import re` (or `tre` for '
    'compatibility), `import` of what is here (the modules of the declared packages included), `with`, `del`, '
    '`print` (local), `publish_result` (for the caller) and `exit(value)`. In each declared package, everything is forbidden except what its description lists.',
    'When paths is omitted, the installation can enable working-folder access within your tool rights.',

)


def _argument(name, kind, ru, en, *, optional=False):
    return ToolArgument(name, kind, {'ru': ru, 'en': en}, optional=optional)


ARGUMENTS = (
    _argument('script', 'text', 'код скрипта на Python', 'the Python script code'),
    _argument('packages', 'text', 'пакеты, которые использует скрипт, через `;`',
              'packages the script uses, separated by `;`', optional=True),
    _argument('attachments', 'chunks', 'полные ID в порядке входов, повторы сохраняются в списке attachments',
              'Full attachment IDs in order. The script receives attachments with repeats.',
              optional=True),
    _argument('paths', 'text', 'Декларации от рабочей папки: путь и режим r, w или rw. Разделяй записи переводом строки, '
              'запятой или точкой с запятой после режима. Пример: project r; project/out rw. '
              'Для буквального имени: "shots r, final" r. Кавычку внутри удвой.',
              'Omit paths to use permitted working-folder access when enabled. System fonts are read-only and available automatically when enabled. '
              'Disk paths may be relative or absolute. End each entry with r, w or rw. '
              'Separate entries with newlines, commas or semicolons after the mode: project r; project/out rw. '
              'For a literal name use "shots r, final" r. Double a quote inside a quoted name.', optional=True),
    _argument('inputs', 'text', 'входные значения YAML-словарём «имя: значение» (например «x: 21»); каждый ключ — '
                                'переменная в скрипте; длинный текст — блоком «|»',
              'input values as a YAML mapping "name: value" (e.g. "x: 21"); every key is a variable in the script; '
              'long text — as a "|" block', optional=True),
    _argument('context', 'text', 'зачем запускается — что хотим узнать (для сжатия больших ответов)',
              'why it is run — what we want to learn (used to compress large answers)', optional=True),
)


def build_descriptor():
    meta = META + (('additionalmessages', ADDITIONAL_MESSAGES),)
    return dict(name=NAME, description=DESCRIPTION, arguments=ARGUMENTS, external=True, meta=meta, required=True,
                default_timeout=state.SETTINGS.limits.tool_timeout_sec)


def _imported(parts, stopped=False):
    """Сообщение с меткой `import` целиком (арх §15): продукт скрипта, даже если часть текста написана нами. Части —
    строки или готовые чанки (помеченные `script_output`)."""
    message = Message(tuple(TextChunk(part) if isinstance(part, str) else part for part in parts if part))
    message.meta.set(AREA_GLOBAL, IMPORT_KEY, MODULE)
    if stopped:
        message.meta.set(AREA_SEMILOCAL, STOPPED_KEY, True)
    return message


def _script_output(text, kind):
    chunk = TextChunk(text)
    chunk.meta.set(AREA_GLOBAL, SCRIPT_OUTPUT_KEY, kind)
    return chunk


def _compose(segments):
    """Ответ из отрезков → части сообщения так, чтобы агент видел прежний текст. Отрезок — строка оформления или пара
    `(текст, вид)` продукта скрипта; прежний ответ — склейка всех отрезков подряд. Помеченный отрезок — свой чанк
    `script_output` ровно с содержимым; соседнее оформление сливается в один чанк. Сборка инференса склеивает чанки
    сообщения переводом строки — поэтому оформление на каждом стыке отдаёт ему по одному своему переводу строки."""
    groups = []
    for segment in segments:
        text, kind = (segment, None) if isinstance(segment, str) else segment
        # An empty program value is still a result. Only unmarked formatting can be discarded.
        if kind is None and not text:
            continue
        if kind is None and groups and groups[-1][1] is None:
            groups[-1][0] += text
        else:
            groups.append([text, kind])
    parts = []
    for index, (text, kind) in enumerate(groups):
        if kind is not None:
            parts.append(_script_output(text, kind))
            continue
        if index > 0 and text.startswith('\n'):
            text = text[1:]
        if index < len(groups) - 1 and text.endswith('\n'):
            text = text[:-1]
        if text:
            parts.append(text)
    return parts


def parse_inputs(text):
    """Текст аргумента `inputs` → `(словарь | None, None)` либо `(None, текст отказа)`: тот же разбор, что у `calculate`
    TyphonLight (письмо сессии графов 02.11) — дверь YAML ядра, схема `core`, ключи — имена переменных."""
    if text is None or not text.strip():
        return None, None
    try:
        value = state.CTX.kernel_load_yaml_non_atomic(text, schema='core')
    except ValueError as error:                      # YamlError — ValueError: строка и позиция в тексте ошибки
        return None, texts.text('inputs_bad_yaml', error=error)
    if not isinstance(value, dict):
        return None, texts.text('inputs_not_mapping', kind=type(value).__name__ if value is not None else 'empty')
    for name, item in value.items():
        if not isinstance(name, str) or not name.isidentifier() or keyword.iskeyword(name):
            return None, texts.text('inputs_bad_name', name=name)
        if not _plain(item):
            return None, texts.text('inputs_bad_value', name=name)
    return value, None


def _plain(value):
    """Значение YAML из простых типов (строки, числа, логические, пусто, списки, словари): тег YAML разбор отдаёт
    объектом `Tagged`, песочнице его не передать."""
    if value is None or isinstance(value, (str, bool, int, float)):
        return True
    if isinstance(value, list):
        return all(_plain(item) for item in value)
    if isinstance(value, dict):
        return all(_plain(key) and _plain(item) for key, item in value.items())
    return False


def _describe_source(script):
    digest = hashlib.sha256(script.encode('utf-8', 'surrogatepass')).hexdigest()[:16]
    return {'length': len(script), 'sha256': digest}


class _Output:
    """Последняя строка для диагностики отмены. Промежуточный журнал не хранится."""

    def __init__(self, limit, stop_limit):
        self._limit = max(limit, 0)
        self._stop_limit = min(self._limit, max(stop_limit, 0))
        # Один дополнительный символ нужен, чтобы отличить CRLF на границе кадров от обрезки строки.
        self._tail = deque(maxlen=self._stop_limit + 1)
        self._tail_nonblank = False
        self._tail_overflow = False
        self._last_line = None

    def record(self, piece):
        if not self._stop_limit:
            return
        start = 0
        capacity = self._tail.maxlen
        while start < len(piece):
            newline = piece.find('\n', start)
            end = len(piece) if newline < 0 else newline
            if not self._tail_nonblank:
                self._tail_nonblank = any(not piece[index].isspace() for index in range(start, end))
            if len(self._tail) + end - start > capacity:
                self._tail_overflow = True
            self._tail.extend(piece[max(start, end - capacity):end])
            if newline < 0:
                return
            if self._tail_nonblank:
                self._last_line = self._stopped_line(complete=True)
            self._tail.clear()
            self._tail_nonblank = self._tail_overflow = False
            start = newline + 1

    def _stopped_line(self, *, complete):
        text = ''.join(self._tail)
        if complete:
            text = text.removesuffix('\r')
        trimmed = self._tail_overflow or len(text) > self._stop_limit
        if trimmed:
            room = self._stop_limit - len('…\n')
            text = text[-room:] if room > 0 else ''
        return text, trimmed

    def stop_block(self):
        line = self._last_line
        if line is None and self._tail_nonblank:
            line = self._stopped_line(complete=False)
        if line is None:
            return []
        text, trimmed = line
        parts = ['…\n' if text else '…'] if trimmed else []
        if text:
            parts.append((text, SCRIPT_STDOUT))
        return parts


def _packages(text):
    """Объявленные пакеты → `(пакеты, None)` либо `(None, текст отказа)`."""
    names = [name.strip() for name in (text or '').split(PACKAGES_SEPARATOR) if name.strip()]
    if not names:
        return (), None
    catalog = state.CATALOG
    if catalog is None:
        return None, texts.text('catalog_not_ready')
    found = []
    for name in names:
        package = catalog.find(name)
        if package is None:
            known = ', '.join(catalog.names()) or texts.text('no_packages_known')
            return None, texts.text('refused', reason=texts.text('unknown_package', name=name, known=known))
        if package not in found:
            found.append(package)
    return tuple(found), None


def _binary_size(value, *, inline_limit=0):
    """Обойти результат до repr. Общие контейнеры, включая циклы, учитывать один раз.

    На этой границе и снимок, и обычный кортеж скрипта уже просто значения.
    Наличие байтов не даёт разрешения публиковать вложение или угадывать его тип.
    """
    # Короткие списки сырых байтов (например, полезная нагрузка QR) раньше
    # отображались целиком. Для разделяемых поддеревьев их repr может расти
    # экспоненциально. Тройки с телом показываем кратко независимо от размера.
    summarize = isinstance(value, (bytes, bytearray))
    total = None
    seen = set()
    stack = [iter((value,))]
    while stack:
        try:
            item = next(stack[-1])
        except StopIteration:
            stack.pop()
            continue
        if isinstance(item, (bytes, bytearray)):
            total = (total or 0) + len(item)
        elif isinstance(item, (list, tuple, dict, set)):
            if id(item) in seen:
                summarize = True
                continue
            if isinstance(item, tuple) and len(item) == 3 and isinstance(item[0], (bytes, bytearray)):
                summarize = True
            seen.add(id(item))
            if isinstance(item, dict):
                stack.append(iter(item.values()))
            stack.append(iter(item))
    # В repr байт может занять четыре символа (обратная косая, x и две цифры).
    if not summarize and total is not None and 4 * total < inline_limit:
        return None
    return total


def _value_segments(value):
    """Только текст программного значения получает метку для узла графа."""
    if value is None:
        return [texts.text('no_value')]
    size = _binary_size(value, inline_limit=state.SETTINGS.limits.max_console_chars)
    header = texts.text('value_header') + '\n'
    if size is not None:
        return [header + texts.text('binary_value', size=size)]
    return [header, (value if isinstance(value, str) else repr(value), SCRIPT_VALUE)]


def _report(script, result):
    """Оповещения оператору: точная причина (текст библиотеки, вид, остаток) — только сюда, не в ленту."""
    error = result.error
    source = _describe_source(script)
    if error.kind == lib.ErrorKind.WORKER_CRASHED:
        state.CTX.kernel_notify_atomic(SEVERITY_ERROR, 'typhon_heavy.worker_crashed',
                                       dict(source, detail=error.message))
    elif error.kind in STOPPED_KINDS:
        state.CTX.kernel_notify_atomic(SEVERITY_INFO, 'typhon_heavy.script_stopped',
                                       dict(source, kind=error.kind, detail=error.message,
                                            serotonin_remaining=result.serotonin_remaining))
    elif error.kind in BROKEN_KINDS:
        state.CTX.kernel_notify_atomic(SEVERITY_ERROR, 'typhon_heavy.worker_crashed',
                                       dict(source, kind=error.kind, detail=error.message))
    elif error.kind == lib.ErrorKind.HOST_SETUP:
        _report_host_setup(source, error)
    else:
        state.CTX.kernel_notify_atomic(SEVERITY_INFO, 'typhon_heavy.script_error',
                                       dict(source, kind=error.kind, detail=error.message))


def _report_host_setup(source, error):
    """Ошибка настройки хоста — оператору с причиной (`debug`, только у этого вида; недоверенный текст: в нём бывают
    имена, названные скриптом, — едет строкой в нагрузке, не разметкой)."""
    state.CTX.kernel_notify_atomic(SEVERITY_ERROR, 'typhon_heavy.host_setup',
                                   dict(source, detail=str(getattr(error, 'debug', '') or error.message)))


def _report_files(result):
    """Отказы в путях — оператору (арх §7 «files_touched»: одна — опечатка, сотня — перебор); в ленту не идут."""
    denied = list((result.files_touched or {}).get('denied') or ())
    if denied:
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'typhon_heavy.paths_denied',
                                       {'count': len(denied), 'denied': [list(item) if isinstance(item, (list, tuple))
                                                                         else item for item in denied[:32]]})


def _answer_segments(script, result):
    if result.ok:
        return _value_segments(result.value), False
    error = result.error
    if error.kind in STOPPED_KINDS:
        return [texts.variant('stopped')], True
    if error.kind in BROKEN_KINDS:
        return [texts.variant('internal')], False
    if error.kind == lib.ErrorKind.HOST_SETUP:
        return [texts.host_setup_error(error.position)], False
    return [texts.script_error(script, error.kind, error.position, error.mismatch, error.message)], False


FEED_VARIABLES = ('feed_attachments_dir', 'output_dir', 'attachment_filenames')


def _attachment_inputs(selected, directories):
    names = access.checked_input_filenames(selected)
    if names and len(directories) < 2:
        raise access.AttachmentProjectionError('Files cannot provide the selected attachment directory')
    # Typhon preserves shared containers across processes. Send one record per ID, even for long text.
    records = {}
    ordered = []
    for chunk in selected:
        if chunk.id not in records:
            ref = chunk.attachment_reference
            if isinstance(chunk, TextChunk):
                records[chunk.id] = {'id': ref, 'text': chunk.text}
            else:
                records[chunk.id] = {'id': ref, 'path': directories[1] + '/' + names[ref]}
        ordered.append(records[chunk.id])
    values = {'attachments': ordered} if selected else {}
    if len(directories) > 1:
        values.update(output_dir=directories[1], feed_attachments_dir=directories[1], attachment_filenames=names)
    return values


def _name_taken(values, aliases, projected, selected):
    reserved = FEED_VARIABLES if projected else ()
    if selected:
        reserved += ('attachments',)
    collision = next((name for name in reserved if name in values or name in aliases),
                     'output_dir' if 'output_dir' in values else None)
    if collision is not None:
        return texts.text('feed_name_taken', name=collision)
    name = next((name for name in values if name in aliases), None)
    return texts.text('inputs_name_taken', name=name) if name is not None else None


async def run_python(script, packages=None, attachments=None, paths=None, inputs=None, context=None):
    limits = state.SETTINGS.limits
    values_in, refusal = parse_inputs(inputs)
    if refusal is not None:
        return _imported([texts.text('refused', reason=refusal)])
    declared, refusal = _packages(packages)
    if refusal is not None:
        return _imported([refusal])
    directories = access.feed_directories()
    aliases = {alias for package in declared for alias, _ in package.entries}
    taken = _name_taken(values_in or (), aliases, len(directories) > 1, bool(attachments))
    if taken is not None:
        return _imported([texts.text('refused', reason=taken)])
    if attachments and len(attachments) > limits.max_attachments:
        return _imported([texts.text('refused', reason=texts.text(
            'too_many_attachments', count=len(attachments), limit=limits.max_attachments))])
    activity = state.CTX.kernel_get_current_activity_atomic()
    caller = activity.emitter_id
    parent = state.CTX.kernel_find_activity_atomic(caller) if caller is not None else None
    wrapped = getattr(parent, 'tool_owner', None) == 'typhon_heavy' and parent.tool_name == 'run_python_file'
    requested_paths = dict(parent.arguments).get('paths') if wrapped else paths
    # The file runner has already checked both calls, including a possible refusal.
    if paths is None and caller is not None and not wrapped and state.SETTINGS.scripts.auto_working_dir:
        args = dict(script=script, packages=packages, attachments=attachments, inputs=inputs, context=context)
        paths = await access.automatic_paths(((caller, 'run_python', args),))
    try:
        rules, base = access.rules_for(paths, directories)
    except (ParseError, DeclarationError) as error:
        return _imported([texts.text('refused', reason=error.message(texts.language()))])
    except access.FontWriteError as error:
        return _imported([texts.text('refused', reason=str(error))])
    except access.PathsError:
        reason = texts.text('too_many_paths', limit=access.MAX_EFFECTIVE_RULES)
        return _imported([texts.text('refused', reason=reason)])
    # Тип называется парой «пакет/класс» (библиотека 0.11): классы одного имени бывают у двух пакетов одного прогона
    # (`Font` у Pillow и у Documents), и без имени пакета это ошибка настройки до старта.
    values = [lib.create(type_name, as_=alias, facade=package.name)
              for package in declared for alias, type_name in package.entries]
    try:
        values_in = dict(values_in or {}, **_attachment_inputs(attachments or (), directories))
    except access.AttachmentProjectionError as error:
        return _imported([texts.text('refused', reason=str(error))])
    # With no selected inputs, keep any existing user variable or package of this name.
    if 'attachments' not in aliases:
        values_in.setdefault('attachments', [])
    progress = _Output(limits.max_console_chars, limits.max_stop_console_chars)
    output = OutputReceiver(activity, attachments, limits.max_console_chars, _imported, progress.record)
    file_effects = channel.FileEffects()

    async def core_request(request):
        return await channel.serve(request, file_effects, output)

    try:
        result = await lib.run_async(
            script, serotonin=limits.serotonin, inputs=values_in, values=values or None, multiplier=limits.multiplier,
            cortisol_cap=limits.cortisol_cap_bytes, facade_module=[package.path for package in declared],
            core_module=state.CORE_PATH if rules else None, fs_rules=rules, fs_base=base if rules else None,
            link_mode=state.SETTINGS.links.mode if rules else 'deny',
            link_exceptions=access.link_exceptions() if rules else None,
            script_files=bool(rules) and state.SETTINGS.scripts.files,
            on_core_request=core_request if rules else None, timeout=None)
    except asyncio.CancelledError:
        segments = [] if output.published else progress.stop_block()
        group = 'Last script output' if segments else 'File changes'
        if file_effects.possible:
            segments += ['\n\n' if segments else '', texts.text('file_effects')]
        if segments:
            stop_delivery.remember(activity, _imported(_compose(segments)), group)
        raise
    except lib.TyphonError as error:
        # Отказ до отправки исполнителю (путь фасада или ядра вне белого списка) — тот же вид, исключением.
        if error.kind != lib.ErrorKind.HOST_SETUP:
            raise
        _report_host_setup(_describe_source(script), error)
        return _imported([texts.host_setup_error(None)])
    finally:
        output.close()
    if not result.ok:
        _report(script, result)
    _report_files(result)
    segments, stopped = _answer_segments(script, result)
    if requested_paths is None and values_in and 'paths' in values_in:
        segments += ['\n\n', 'inputs.paths is a script variable. To declare filesystem access, place paths alongside packages.']
    if not result.ok and result.error.kind == lib.ErrorKind.FILE:
        segments += ['\n\n', texts.text('file_paths_hint')]
    if not result.ok and file_effects.possible:
        segments += ['\n\n', texts.text('file_effects')]
    if (not result.ok and result.error.kind in (lib.ErrorKind.FILE, lib.ErrorKind.FACADE, lib.ErrorKind.VALUE)
            and result.files_touched.get('denied')
            and not (paths or '').strip() and any(package.name == 'Archives' for package in declared)):
        segments += ['\n\n', texts.text('archives_no_paths')]
    segments += ['\n\n', texts.variant('reminder')]
    return _imported(_compose(segments), stopped=stopped)


TOOLS = ((build_descriptor, run_python),)
