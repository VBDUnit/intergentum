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
from modules.typhon_heavy import access, catalog, channel, state, texts
from modules.typhon_heavy.handlers import stopped as stop_delivery
from modules.typhon_heavy.output import OutputReceiver
from modules.typhon_heavy.lib import typhon_heavy as lib
from modules.typhon_heavy.lib.path_access import Corrections, ParseError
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
#: Остановка защитой и падение исполнителя — одна формулировка (арх II.3.5, II.8.3).
STOPPED_KINDS = frozenset((lib.ErrorKind.BURNOUT, lib.ErrorKind.TIMEOUT, lib.ErrorKind.WORKER_CRASHED))
BROKEN_KINDS = frozenset((lib.ErrorKind.PROTOCOL_VIOLATION, lib.ErrorKind.INTERNAL))

# Оба способа запуска читают один справочник. Имена разделов статичны, данные готовит владелец.
HELP = """
# Language
{{language_syntax}}
## Builtins
{{language_builtins}}
## Imports
{{language_imports}}
## Functions
{{language_calls}}
## Types
{{language_types}}
## Restrictions
{{language_limits}}
## Context managers
{{language_with}}
# Packages
Declare the packages for this run in packages. Commas and semicolons can be mixed, as in A, B; C.
Import the listed modules by their library names. Only the documented interface is available. If granted, use describe_package
with package and, optionally, section for the exact API.
{{#if package_count}}Available packages ({{package_count}}):
{{package_list}}{{else}}No package list confirmed here. Check packages and your content skills.{{/if}}
# Inputs
Pass a YAML mapping. For example, count: 3 makes count a variable. Use a block for multiline text.
Keep data separate from code. Do not shadow publish_result, attachments or the feed variables.
# Files
Paths are relative to the working folder unless absolute. Omit paths only for enabled automatic access.
For explicit access, put one entry per line ending in r, w or rw. A comma or semicolon after the mode
also separates entries. Quote a literal name like "shots r, final" r. Double a quote inside a quoted name.
Use a fresh permitted temp/<job>/ in the working folder for scratch files. Remove only your own files.
{{#if system_font_dir}}Fonts in {{system_font_dir}} are readable without a paths entry.{{/if}}
## Attachments
Pass the full IDs in attachments. The list preserves order and repeats. Each record has "id" and either
"text" or "path". For a text input read attachments[0]["text"]. For a binary input use the selected path.
{{#if feed_files}}feed_attachments_dir is read-only. attachment_filenames maps each distinct binary ID to a
filename. Use the actual name, not a guessed tail.{{/if}}
{{#if script_files}}With read access use open(attachments[0]["path"], "rb") for a file.{{else}}Use a
declared package method that accepts the input path.{{/if}}
## File operations
{{#if script_files}}With file access, open(path, newline="") preserves line endings. Default text reads
normalize them to LF. Package methods may also take a path or a binary file.
{{language_files}}{{else}}No open() or os here. Use a package method that accepts a permitted path.{{/if}}
# Publishing
Call publish_result(image) to send a supported object directly. Its exporter chooses the format.
For one object you can pass id_tail="Cover". The system generates the full ID. For several objects
use separate arguments without naming options. publish_result(attachment=0) republishes the first
selected input. Completed publications survive a later error. A disk write alone does not deliver a result.
## Bytes and formats
For ready bytes use publish_result(data, id_tail="Report", extension="pdf"). The default is bin.
To change codec, encode first using a documented method. Changing the extension cannot convert bytes.
## Existing files
Use publish_result(file=path) for an existing readable file or an exact encoded version when permitted.
A positional path is text. Keep a file only for a requested disk copy or another file-based step.
## Program value
A returned binary value shows a size summary. Use publication to deliver its contents.
{{language_result}}
# Errors
{{language_errors}}
For revisions use a permitted saved script. Inspect the failing lines with read_file_lines and apply_diff
when available. Rerun the same path. Split large inputs into batches.
## Long runs
{{language_speed}}"""


def description(en, ru):
    return {'en': en + ' Separate package names with commas or semicolons. Declare file access as needed. Only documented features are available. '
                  'Use publish_result(obj) to deliver a supported object. print is local. The last expression '
                  'or exit(value) returns a value.' + HELP,
            'ru': ru + ' Разделяй имена пакетов запятыми или точками с запятой. Укажи доступ к файлам. Доступны только описанные возможности. '
                  'Передай готовый объект через publish_result(obj). Вывод print локальный. Последнее '
                  'выражение или exit(value) возвращает значение.'}


DESCRIPTION = description('Run a short inline Python script.', 'Выполни короткий скрипт Python из аргумента script.')


def _argument(name, kind, ru, en, *, optional=False):
    return ToolArgument(name, kind, {'ru': ru, 'en': en}, optional=optional)


ARGUMENTS = (
    _argument('script', 'text', 'код скрипта на Python', 'the Python script code'),
    _argument('packages', 'text', 'имена пакетов через запятую или точку с запятой, можно вперемешку',
              'package names separated by commas or semicolons, including a mix', optional=True),
    _argument('attachments', 'chunks', 'полные ID в порядке входов, повторы сохраняются в списке attachments',
              'Full attachment IDs in order. The script receives attachments with repeats.',
              optional=True),
    _argument('paths', 'text', 'Путь от рабочей папки и режим r, w или rw. По одной записи в строке, например report.xlsx w.',
              'One working-folder path and mode (r, w or rw) per line, e.g. report.xlsx w. '
              'Omit for automatic access when enabled.',
              optional=True),
    _argument('inputs', 'text', 'входные значения YAML-словарём «имя: значение» (например «x: 21»); каждый ключ — '
                                'переменная в скрипте; длинный текст — блоком «|»',
              'input values as a YAML mapping "name: value" (e.g. "x: 21"); every key is a variable in the script; '
              'long text — as a "|" block', optional=True),
    _argument('context', 'text', 'зачем запускается — что хотим узнать (для сжатия больших ответов)',
              'why it is run — what we want to learn (used to compress large answers)', optional=True),
)


def build_descriptor():
    notes = ('Omitting paths only grants working-folder access when enabled and permitted.',)
    meta = META + (('additionalmessages', notes),)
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
    names = [name.strip() for name in catalog.PACKAGE_SEPARATOR.split(text or '') if name.strip()]
    if not names:
        return (), None
    available = state.CATALOG
    if available is None:
        return None, texts.text('catalog_not_ready')
    found = []
    for name in names:
        package = available.find(name)
        if package is None:
            known = ', '.join(available.names()) or texts.text('no_packages_known')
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


FEED_VARIABLES = ('feed_attachments_dir', 'attachment_filenames')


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
        values.update(feed_attachments_dir=directories[1], attachment_filenames=names)
    return values


def _name_taken(values, aliases, projected, selected):
    reserved = ('publish_result',) + (FEED_VARIABLES if projected else ())
    if selected:
        reserved += ('attachments',)
    collision = next((name for name in reserved if name in values or name in aliases), None)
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
    corrections = Corrections()
    try:
        rules, base = access.rules_for(paths, directories, corrections=corrections)
    except (ParseError, DeclarationError) as error:
        return _imported([texts.text('refused', reason=error.message(texts.language()))])
    except access.FontWriteError as error:
        return _imported([texts.text('refused', reason=str(error))])
    except access.PathsError:
        reason = texts.text('too_many_paths', limit=access.MAX_EFFECTIVE_RULES)
        return _imported([texts.text('refused', reason=reason)])
    notes = corrections.notes(texts.language())
    # Тип называется парой «пакет/класс» (библиотека 0.11): классы одного имени бывают у двух пакетов одного прогона
    # (`Font` у Pillow и у Documents), и без имени пакета это ошибка настройки до старта.
    values = [lib.create(type_name, as_=alias, facade=package.name)
              for package in declared for alias, type_name in package.entries]
    try:
        values_in = dict(values_in or {}, **_attachment_inputs(attachments or (), directories))
    except access.AttachmentProjectionError as error:
        return _imported([texts.text('refused', reason=str(error)), *notes])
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
            stop_delivery.remember(activity, _imported([*_compose(segments), *notes]), group)
        raise
    except lib.TyphonError as error:
        # Отказ до отправки исполнителю (путь фасада или ядра вне белого списка) — тот же вид, исключением.
        if error.kind != lib.ErrorKind.HOST_SETUP:
            raise
        _report_host_setup(_describe_source(script), error)
        return _imported([texts.host_setup_error(None), *notes])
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
    return _imported([*_compose(segments), *notes], stopped=stopped)


TOOLS = ((build_descriptor, run_python),)
