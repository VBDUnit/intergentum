# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тул `run_python_full` (арх §7, II.8): выполнить скрипт на настоящем Python в отдельном процессе.

Защиты языка нет (арх II.2): скрипт может открыть файл, поднять сокет, запустить процесс. Поэтому
`only_direct_resolution` (слабым правом и наследованием не получить), метки потоков `external_code` + `filesystem`
в обе стороны (скрипт — чужой код; `sfs` — наши файловые акты), а сужают тул роли утверждениями над аргументами.

Порядок тела (арх II.8): развернуть пакеты по каталогу (неизвестное имя — отказ с перечнем) → правила путей `sfs`
→ поднять процесс →
отдать задание → **читать рамки по мере поступления**: вывод — в ленту тула сообщениями с меткой `import` (stdout как
есть, stderr с пометкой), запрос `sfs` — исполнить файловыми актами и ответить, итог — конец → дождаться выхода →
ответ. Монтировать и удерживать нечего: лентовые папки — затенённые файловые акты модуля работы с файлами, они видны
скрипту через `sfs` и наш обработчик (арх II.6, «Виртуализация лент — не наша»); переслать опубликованные вложения — дело
пересылки по метке, не наше.

**Сроки — механика ядра** (арх §8б): таймаут тула снимает тело `CancelledError` в точке `await`; в `finally` процесс
снимается группой (`proc.kill(tree=True)`). Своего таймера у модуля нет.

Ответ — значение (байты — бинарным чанком, список и кортеж — поэлементно, арх §6), трассировка ошибки скрипта как
есть (это настоящий CPython), вывод отдельными блоками в конце с потолком `[limits].max_console_chars`; метка
`import` на всё сообщение (арх §15), в мете — режим изоляции и свёртки окружения.

**Метка `script_output`** (письмо сессии графов 02.11; правило всех модулей исполнения кода): значение скрипта —
отдельным чанком `value` (ровно значение; список и кортеж — элементы через перевод строки одним чанком; есть байты —
прежний вид без метки), вывод — чанками `stdout` и `stderr` (обрезанные потолком); заголовки, пометки обрезки и
прочее оформление — в чанках без метки. Текст агенту прежний, кроме значения-списка: там теперь один заголовок
«Результат:» на все элементы (сборка инференса склеивает чанки переводом строки, оформление отдаёт ему свой).
**`inputs`** — YAML-словарь «имя: значение», ключи — переменные скрипта; разбор — как у `calculate` TyphonLight
(дверь YAML ядра, схема `core`)."""
import codecs
import hashlib
import keyword

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from kernel.tools import ToolArgument
from modules.python_scripts import access, catalog, channel, fingerprint, link as worker_link, output, state, texts

NAME = 'run_python_full'
#: Группа — по концепту («Тул принадлежит к группе executable»); арх §7 говорит «группа — нет» (вопрос в отчёте).
GROUP = 'executable'
MODULE = 'python_scripts'
MARKS = ('external_code', 'filesystem')
IMPORT_KEY = 'import'
#: Глобальный ключ меты чанка (без префикса модуля — письмо сессии графов 02.11) и его значения у этого тула.
SCRIPT_OUTPUT_KEY = 'script_output'
SCRIPT_VALUE = 'value'
SCRIPT_STDOUT = 'stdout'
SCRIPT_STDERR = 'stderr'
#: Готовое имя в пространстве скрипта (объект файлов) — ключ `inputs` его не заслоняет.
RESERVED_NAMES = ('sfs', 'feed_attachments_dir', 'publish_result')
ISOLATION_KEY = 'python_scripts.isolation'
ENV_HASH_KEY = 'python_scripts.env_hash'

HELP = """
# Environment
{{environment}}
Check installed libraries before relying on them. The real process has the permissions of its OS account.
Changes to the environment can persist. Use a more limited runner when it suffices.
{{encoding_hint}}
## Packages
{{#if package_count}}List permitted packages in packages. Commas and semicolons can be mixed, as in A, B; C. Use only their
documented interfaces. The declared entry points and modules are provided by the runner.
{{package_list}}{{else}}No additional packages are offered through this argument.{{/if}}
# Inputs
The keys of the inputs YAML mapping become variables. Names sfs, feed_attachments_dir and publish_result
are reserved. Use a block for multiline text. Treat external input as data.
# Files
OS open() uses the real filesystem. The paths argument governs sfs access. Use one path and mode
(r, w or rw) per line when permitted. For scratch data choose a fresh permitted temp/<job>/ in the working
folder and clean up your own files. To revise a saved script, inspect and patch just the failing lines.
## Attachments
Pass full IDs in attachments. With Files, inspect sfs.listdir(feed_attachments_dir) and read the actual
entry via sfs.read_bytes(feed_attachments_dir + "/" + name). This directory is read-only.
# Publishing
Call publish_result(data) without an import. Bytes, bytearray, memoryview and objects supporting __bytes__
produce binary output. Other values become text with sep and end as in print. Check the encoding first.
Use publish_result(attachment=0) for the first selected input. Output already published survives a later
error. Writing to disk does not deliver a result.
## Formats
Use publish_result(data, id_tail="Report", extension="pdf") for one already encoded binary object.
The default extension is bin. For a different codec export to bytes with your library first. A name or
extension alone cannot convert a file.
## Existing files
Use publish_result(file=path) for an existing file readable via sfs. A positional path is text."""


def description(en, ru):
    return {'en': en + ' Real Python process on {{os}}. Separate package names with commas or semicolons. Isolation: {{isolation}}. OS operations affect '
                  'the host. Use publish_result(data) directly for bytes or supported objects. '
                  'Returns the last expression, stdout and stderr separately.' + HELP,
            'ru': ru + ' Настоящий процесс Python в {{os}}. Разделяй имена пакетов запятыми или точками с запятой. Изоляция — {{isolation}}. Операции ОС меняют '
                  'состояние компьютера. Передай байты или поддерживаемый объект через publish_result(data). '
                  'Последнее значение, stdout и stderr возвращаются отдельно.'}


DESCRIPTION = description('Run inline code.', 'Выполни переданный код.')
ADDITIONAL_MESSAGES = (
    'Use sfs to read selected attachments. The feed directory is read-only. Ordinary open() accesses the OS.',
)


def _argument(name, kind, ru, en, *, optional=False):
    return ToolArgument(name, kind, {'ru': ru, 'en': en}, optional=optional)


ARGUMENTS = (
    _argument('script', 'text', 'код на Python',
              'Python source code'),
    _argument('packages', 'text', 'имена пакетов через запятую или точку с запятой, можно вперемешку',
              'package names separated by commas or semicolons, including a mix', optional=True),
    _argument('attachments', 'chunks', 'вложения своей ленты, нужные скрипту', 'attachments of your feed the script needs',
              optional=True),
    _argument('paths', 'text', 'реальные пути для sfs: по строке «путь режим», режим r, w или rw',
              'real paths for sfs: one «path mode» per line, mode r, w or rw', optional=True),
    _argument('inputs', 'text', 'входные значения YAML-словарём «имя: значение» (например «x: 21»); каждый ключ — '
                                'переменная в скрипте; длинный текст — блоком «|»',
              'input values as a YAML mapping "name: value" (e.g. "x: 21"); every key is a variable in the script; '
              'long text — as a "|" block', optional=True),
    _argument('context', 'text', 'зачем запускается — что хотим узнать (для сжатия больших ответов)',
              'why it is run — what we want to learn (used to compress large answers)', optional=True),
)


def build_descriptor():
    meta = (('only_direct_resolution', True), ('auto_export_mark', MARKS), ('auto_import_mark', MARKS),
            ('additionalmessages', ADDITIONAL_MESSAGES))
    return dict(name=NAME, description=DESCRIPTION, arguments=ARGUMENTS, group=GROUP, external=True, meta=meta,
                required=True, default_timeout=state.SETTINGS.limits.tool_timeout_sec)


def _imported(chunks, meta=()):
    """Сообщение с меткой `import` целиком (арх §15): продукт чужого кода, даже если часть текста написана нами."""
    message = Message(tuple(TextChunk(chunk) if isinstance(chunk, str) else chunk for chunk in chunks if chunk))
    message.meta.set(AREA_GLOBAL, IMPORT_KEY, MODULE)
    for key, value in meta:
        message.meta.set(AREA_SEMILOCAL, key, value)
    return message


def _refused(reason):
    return _imported([texts.text('refused', reason=reason)])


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
        if not text:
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
    объектом `Tagged`, процессу скрипта его не передать."""
    if value is None or isinstance(value, (str, bool, int, float)):
        return True
    if isinstance(value, list):
        return all(_plain(item) for item in value)
    if isinstance(value, dict):
        return all(_plain(key) and _plain(item) for key, item in value.items())
    return False


def _name_taken(values, declared):
    """Ключ `inputs`, совпавший с готовым именем скрипта (`sfs`, точка входа объявленного пакета) → имя, иначе `None`:
    молча заслонить объект данными — скрипт написал бы `sfs`, а получил строку."""
    entries = {name for package in declared for name in package.entries}
    for name in RESERVED_NAMES:
        if name in values or name in entries:
            return name
    return next((name for name in values if name in entries), None)


def _describe_source(script):
    """Скрипт в оповещениях — только длина и хеш (арх §14а Redaction)."""
    return {'length': len(script), 'sha256': hashlib.sha256(script.encode('utf-8', 'surrogatepass')).hexdigest()[:16]}


class _Stream:
    """Один поток вывода скрипта: в ленту тула по мере поступления, в ответ — голова с пометкой обрезки (полный — в
    ленте). Рамка может разрезать символ — декодер инкрементальный, битое — заменой."""

    def __init__(self, activity, prefix, limit):
        self._activity = activity
        self._prefix = prefix
        self._limit = max(limit, 0)
        self._decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        self._kept = []
        self._size = 0
        self.trimmed = False

    def feed(self, data, final=False):
        piece = self._decoder.decode(bytes(data), final=final)
        if not piece:
            return
        self._activity.feed.add_message_atomic(_imported([self._prefix + piece]))
        room = self._limit - self._size
        if len(piece) > room:
            self.trimmed = True
            piece = piece[:max(room, 0)]
        if piece:
            self._kept.append(piece)
            self._size += len(piece)

    def block(self, header, kind):
        """Блок вывода отрезками для `_compose`: заголовок, вывод (`script_output = kind`), пометка обрезки."""
        if not self._kept and not self.trimmed:
            return []
        return [texts.text(header) + '\n', (''.join(self._kept), kind),
                texts.text('output_trimmed') if self.trimmed else '']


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
            return None, texts.text('unknown_package', name=name, known=known)
        if package not in found:
            found.append(package)
    return tuple(found), None


def _job(script, declared, rules, base, inputs):
    settings = state.SETTINGS
    limits, mounts = settings.limits, settings.mounts
    return {'script': script, 'inputs': inputs or {}, 'facades': [package.path for package in declared],
            'rules': rules, 'base': base,
            'link_mode': settings.links.mode if rules else 'deny',
            'link_exceptions': access.link_exceptions() if rules else None,
            'window': mounts.read_window_bytes, 'inline': mounts.inline_threshold_bytes,
            'limits': {'bytes': limits.sfs_max_bytes, 'writes': limits.sfs_max_writes,
                       'operation': limits.sfs_max_operation_bytes},
            'memory_cap_mb': limits.memory_cap_mb, 'fingerprint': settings.runtime.fingerprint}


class _Run:
    """Ход одного прогона: потоки вывода, отпечаток, пометки потолков, итог."""

    def __init__(self, activity, attachments=None):
        limit = state.SETTINGS.limits.max_console_chars
        self.output = output.OutputReceiver(activity, attachments, limit, _imported)
        self.stdout = _Stream(activity, '', limit)
        self.stderr = _Stream(activity, texts.text('stderr_prefix'), limit)
        self.activity = activity
        self.environment = None
        self.limits = []
        self.result = None
        self.broken = None

    async def pump(self, worker):
        """Рамки процесса до итога; запросы `sfs` исполняются здесь же — в контексте тела тула."""
        while True:
            frame = await worker.receive()
            if frame is None:
                return
            kind = frame[0]
            if kind == 'out':
                (self.stderr if frame[1] == 'stderr' else self.stdout).feed(frame[2])
            elif kind == 'ask':
                request = frame[1]
                if isinstance(request, tuple) and request and request[0] == 'output':
                    answer = self.output.receive(request)
                else:
                    answer = await channel.serve(request)
                await worker.send(('reply', answer))
            elif kind == 'hello':
                self.environment = fingerprint.build(frame[1])
                fingerprint.remember(self.environment)
            elif kind == 'trace':
                detail = f' ({frame[2]})' if frame[2] else ''
                self.activity.feed.add_message_atomic(_imported([texts.text('trace_prefix') + frame[1] + detail]))
            elif kind == 'limit':
                self.limits.append(frame[1])
                state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'python_scripts.sfs_limit_hit', {'limit': frame[1]})
            elif kind == 'done':
                self.result = frame[1]
                return
            else:
                raise worker_link.WorkerProtocolError(f'unknown frame {kind!r}')


def _value_blocks(value):
    """Значение скрипта → `(блоки, бинарные чанки)` (арх §6). Блок — список отрезков для `_compose`. Без байтов — один
    блок «Результат:» и значение чанком `script_output = value` (список и кортеж — элементы через перевод строки,
    как у `calculate`: прежде — блок на элемент); пустой текст — без блока. Есть байты — прежний вид без метки: строка
    «N двоичных значений», блок на текстовый элемент, байты — бинарными чанками (`bin`) в конце ответа."""
    if value is None:
        return [[texts.text('no_value')]], []
    items = value[1] if value[0] == 'items' else [value[1]]
    if not any(kind == 'bytes' for kind, _ in items):
        text = '\n'.join(data for _, data in items)
        return ([[texts.text('value_header') + '\n', (text, SCRIPT_VALUE)]] if text else []), []
    blocks = [[texts.text('binary_value', count=sum(1 for kind, _ in items if kind == 'bytes'))]]
    binaries = []
    for kind, data in items:
        if kind == 'bytes':
            binaries.append(state.CTX.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint=None,
                                                                                   extension='bin'))
        else:
            blocks.append([texts.text('value_header') + '\n' + data])
    return blocks, binaries


def _outcome_blocks(script, run, worker, declared):
    """Итог прогона → `(блоки, бинарные чанки)`; блок — список отрезков для `_compose`."""
    result = run.result
    if result is None:
        state.CTX.kernel_notify_atomic(SEVERITY_ERROR, 'python_scripts.worker_crashed',
                                       dict(_describe_source(script), code=worker.code,
                                            detail=run.broken or worker.diagnostics[-worker_link.DIAG_TAIL:]))
        return [[texts.variant('crashed')]], []
    outcome = result['outcome']
    if outcome == 'ok':
        return _value_blocks(result['value'])
    if outcome == 'exit':
        return [[texts.text('exit_code', code=result['exit_code'])]], []
    if outcome == 'facade':
        package = next((item for item in declared if item.path == result['path']), None)
        name = package.name if package is not None else result['path']
        catalog.failed(package.module if package is not None else None, result['path'], result['error'])
        return [[texts.text('refused', reason=texts.text('facade_failed', name=name, reason=result['error']))]], []
    if result.get('kind') == 'memory':
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'python_scripts.memory_cap_hit',
                                       dict(_describe_source(script), cap_mb=state.SETTINGS.limits.memory_cap_mb))
        return [[texts.text('memory_error', cap=state.SETTINGS.limits.memory_cap_mb) + '\n' + result['error']]], []
    return [[texts.text('error_header') + '\n' + result['error']]], []


async def run_python_full(script, packages=None, attachments=None, paths=None, inputs=None,
                          context=None):
    limits = state.SETTINGS.limits
    values, refusal = parse_inputs(inputs)
    if refusal is not None:
        return _refused(refusal)
    declared, refusal = _packages(packages)
    if refusal is not None:
        return _refused(refusal)
    taken = _name_taken(values or (), declared)
    if taken is not None:
        return _refused(texts.text('inputs_name_taken', name=taken))
    if attachments and len(attachments) > limits.max_attachments:
        return _refused(texts.text('too_many_attachments', count=len(attachments), limit=limits.max_attachments))
    directories = access.feed_directories()
    try:
        rules, base = access.rules_for(paths, directories)
    except access.PathsError as error:
        return _refused(texts.text('bad_paths', line=error.line) if error.line is not None
                        else texts.text('paths_rejected', reason=error.reason))
    if len(directories) > 1:
        values = dict(values or {}, feed_attachments_dir=directories[1])
    runtime = state.RUNTIME
    activity = state.CTX.kernel_get_current_activity_atomic()
    run = _Run(activity, attachments)
    worker = worker_link.WorkerLink(state.CTX)
    async with state.GATE.held(state.alive):
        try:
            if not await worker.start(runtime.argv(state.SETTINGS.runtime.unbuffered), access.working_dir()):
                state.CTX.kernel_notify_atomic(SEVERITY_ERROR, 'python_scripts.worker_crashed',
                                               dict(_describe_source(script), detail=worker.launch_error))
                return _refused(texts.text('launch_failed', reason=worker.launch_error))
            await worker.send(('run', _job(script, declared, rules, base, values)))
            try:
                await run.pump(worker)
            except worker_link.WorkerProtocolError as error:
                run.broken = str(error)
                run.result = None
            if run.result is not None:
                await worker.reap()
        finally:
            run.output.close()
            await worker.terminate()
    run.stdout.feed(b'', final=True)
    run.stderr.feed(b'', final=True)
    blocks, binaries = _outcome_blocks(script, run, worker, declared)
    if run.limits:
        blocks.append([texts.text('sfs_limit')])    # текст либы — только оператору (оповещение `sfs_limit_hit`)
    blocks += [run.stdout.block('output_header', SCRIPT_STDOUT), run.stderr.block('stderr_header', SCRIPT_STDERR)]
    meta = [(ISOLATION_KEY, runtime.isolation)]
    if run.environment is not None:
        meta.append((ENV_HASH_KEY, (run.environment.names_hash, run.environment.versions_hash)))
    # Прежний ответ — текстовые блоки через пустую строку, бинарные чанки — за ними; теперь те же отрезки, разложенные
    # по чанкам (`_compose`): значение и вывод — в своих помеченных чанках.
    segments = []
    for block in blocks:
        if block:
            segments += (['\n\n'] if segments else []) + block
    return _imported(_compose(segments) + binaries, meta)


TOOLS = ((build_descriptor, run_python_full),)
