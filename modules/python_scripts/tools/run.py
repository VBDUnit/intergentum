# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тул `run_python_full` (арх §7, II.8): выполнить скрипт на настоящем Python в отдельном процессе.

Защиты языка нет (арх II.2): скрипт может открыть файл, поднять сокет, запустить процесс. Поэтому
`only_direct_resolution` (слабым правом и наследованием не получить), метки потоков `external_code` + `filesystem`
в обе стороны (скрипт — чужой код; `sfs` — наши файловые акты), а сужают тул роли утверждениями над аргументами.

Порядок тела (арх II.8): развернуть пакеты по каталогу (неизвестное имя — отказ с перечнем) → правила путей `sfs`
→ (при `file_hash`) прочитать файл-скрипт и сверить хеш тех самых байт, что уйдут на исполнение → поднять процесс →
отдать задание → **читать рамки по мере поступления**: вывод — в ленту тула сообщениями с меткой `import` (stdout как
есть, stderr с пометкой), запрос `sfs` — исполнить файловыми актами и ответить, итог — конец → дождаться выхода →
ответ. Монтировать и удерживать нечего: лентовые папки — затенённые файловые акты модуля работы с файлами, они видны
скрипту через `sfs` и наш обработчик (арх II.6, «Виртуализация лент — не наша»); собрать `/mnt/results` — дело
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

from kernel.acts import names as act_names
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from kernel.tools import ToolArgument
from modules.python_scripts import access, catalog, channel, fingerprint, link as worker_link, state, texts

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
SFS_NAME = 'sfs'
ISOLATION_KEY = 'python_scripts.isolation'
ENV_HASH_KEY = 'python_scripts.env_hash'
PACKAGES_SEPARATOR = ';'

DESCRIPTION = {
    'en': 'Run a Python script in a separate process on {{os}}. Isolation: {{isolation}}. The whole language and any '
          'installed library are allowed. The value of the last expression is returned; stdout and stderr are '
          'returned too, marked apart. Whenever run_python can do the job, use run_python instead.\n'
          'The script gets an object `sfs` (safe file system): attachments of the caller\'s feed in /mnt/feed (read '
          'only, private to you), drafts in /mnt/temp, results in /mnt/results (they return to the caller), plus real '
          'paths listed in the paths argument. Ordinary Python means (open, os, sockets, subprocess) work too, but go '
          'around accounting and around the declared paths.\n'
          '{{#lod}}`sfs` is the preferred door because everything through it is accounted and attachments are reachable '
          'only through it; plain open() cannot see /mnt/feed. Example: data = sfs.read_bytes("/mnt/feed/report.csv"); '
          'sfs.write_bytes("/mnt/results/out.png", png).'
          '{{#or}}`sfs` is the preferred door; ordinary means bypass it and cannot see /mnt/feed.{{/lod}}\n'
          '{{#if package_count}}Packages ({{package_count}}), the same as in run_python under the same names — declare '
          'them in packages separated by `;`; their entry points appear as ready objects in the script and as a '
          'module named after the package; in a package everything is forbidden except what its description '
          'lists:\n{{package_list}}\n{{/if}}'
          'Environment: {{environment}}. Libraries are installed with an ordinary console tool; what is installed '
          'persists between runs but may change — check in the script rather than rely on memory.\n'
          'Pass file_hash to run a file: then script is a path to a .py file, its hash is checked before the run.\n'
          'Input data — the inputs argument (a YAML mapping): its keys arrive as variables.\n'
          '{{encoding_hint}}',
    'ru': 'Выполнить скрипт на Python в отдельном процессе на {{os}}. Изоляция: {{isolation}}. Разрешён весь язык '
          'и любые установленные библиотеки. Возвращается значение последнего выражения, а также stdout и stderr '
          'с различимой пометкой. Если задачу решает run_python — используй run_python.\n'
          'Скрипт получает объект `sfs` (safe file system): вложения ленты вызвавшего в /mnt/feed (только чтение, '
          'приватны), черновики в /mnt/temp, результаты в /mnt/results (вернутся вызвавшему), плюс реальные пути из '
          'аргумента paths. Обычные средства Python (open, os, сокеты, subprocess) тоже работают, но идут мимо учёта и '
          'мимо объявленных путей.\n'
          '{{#lod}}`sfs` предпочтителен, потому что всё через него идёт под учётом, а вложения доступны только через '
          'него: обычный open() не видит /mnt/feed. Пример: data = sfs.read_bytes("/mnt/feed/report.csv"); '
          'sfs.write_bytes("/mnt/results/out.png", png).'
          '{{#or}}`sfs` — предпочтительная дверь; обычные средства идут мимо неё и не видят /mnt/feed.{{/lod}}\n'
          '{{#if package_count}}Пакеты ({{package_count}}) — те же, что в run_python, под теми же именами; объяви их в '
          'packages через `;` — их точки входа появятся в скрипте готовыми объектами и модулем с именем пакета; в '
          'пакете запрещено всё, кроме перечисленного в его описании:\n{{package_list}}\n{{/if}}'
          'Окружение: {{environment}}. Библиотеки ставятся обычной консольной утилитой; установленное живёт между '
          'запусками, но может измениться — проверяй в скрипте, а не полагайся на память.\n'
          'Передай file_hash, чтобы запустить файл: тогда script — путь к .py-файлу, его хеш сверяется до запуска.\n'
          'Входные данные — аргументом inputs (YAML-словарь): ключи приходят переменными.\n'
          '{{encoding_hint}}',
}

ADDITIONAL_MESSAGES = (
    'Instead of a file system the script sees the object `sfs`: attachments of the feed, declared paths and virtual '
    'drives, all through the system\'s accounting. Ordinary Python means also work, but they go around accounting '
    'and around the declared limits.',
    'The inputs folder is private both ways: files there are yours, other agents do not see them, and you do not see '
    'theirs. To hand data to another agent, attach a chunk to a message rather than name a file.',
    'The results folder is what returns to the caller: drafts go to /mnt/temp, finished results to /mnt/results. An '
    'attachment changes address on the way: put into /mnt/results it is in your own feed; once forwarded to the '
    'caller, the next tool sees it in /mnt/feed.',
    'Packages come under the usual names of their libraries; in a package everything is forbidden except what its '
    'description lists.',
)


def _argument(name, kind, ru, en, *, optional=False):
    return ToolArgument(name, kind, {'ru': ru, 'en': en}, optional=optional)


ARGUMENTS = (
    _argument('script', 'text', 'код на Python (или путь к .py-файлу, если задан file_hash)',
              'Python code (or a path to a .py file if file_hash is given)'),
    _argument('packages', 'text', 'пакеты, которые использует скрипт, через `;`',
              'packages the script uses, separated by `;`', optional=True),
    _argument('attachments', 'chunks', 'вложения своей ленты, нужные скрипту', 'attachments of your feed the script needs',
              optional=True),
    _argument('paths', 'text', 'реальные пути для sfs: по строке «путь режим», режим r, w или rw',
              'real paths for sfs: one «path mode» per line, mode r, w or rw', optional=True),
    _argument('file_hash', 'text', 'хеш файла-скрипта: сверить до запуска; script тогда — путь к файлу',
              'hash of the script file: verify before the run; script is then a path to the file', optional=True),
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
    taken = {SFS_NAME} | {name for package in declared for name in package.entries}
    return next((name for name in values if name in taken), None)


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
            return None, texts.text('unknown_package', name=name, known=known)
        if package not in found:
            found.append(package)
    return tuple(found), None


async def _script_from_file(path, file_hash):
    """Файл-скрипт под защитой хеша (концепт «Защита запускаемого файла хэшем») → `(текст, None)` либо `(None,
    отказ)`. Хеш считается по тем самым байтам, что уйдут на исполнение: подменить файл между сверкой и запуском
    нельзя. Размер проверяется до чтения."""
    settings = state.SETTINGS.hash
    act = state.CTX.kernel_get_act_atomic
    try:
        details = (await act(act_names.async_twin(act_names.FS_FILE_INFO_ACT_NAME)).run_async(path)).value
    except FileNotFoundError:
        return None, texts.text('hash_file_missing', path=path)
    if details.size > settings.max_file_bytes:
        return None, texts.text('hash_too_big', path=path, limit=settings.max_file_bytes)
    data = (await act(act_names.async_twin(act_names.FS_FILE_READ_ACT_NAME)).run_async(path)).value
    if hashlib.new(settings.algorithm, data).hexdigest().lower() != file_hash.strip().lower():
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'python_scripts.hash_mismatch', {'path': path})
        return None, texts.text('hash_mismatch', path=path)
    return data.decode('utf-8', 'replace'), None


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

    def __init__(self, activity):
        limit = state.SETTINGS.limits.max_console_chars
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
                await worker.send(('reply', await channel.serve(frame[1])))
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


async def run_python_full(script, packages=None, attachments=None, paths=None, file_hash=None, inputs=None,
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
    try:
        rules, base = access.rules_for(paths)
    except access.PathsError as error:
        return _refused(texts.text('bad_paths', line=error.line) if error.line is not None
                        else texts.text('paths_rejected', reason=error.reason))
    if file_hash:
        script, refusal = await _script_from_file(script.strip(), file_hash)
        if refusal is not None:
            return _refused(refusal)
    runtime = state.RUNTIME
    activity = state.CTX.kernel_get_current_activity_atomic()
    run = _Run(activity)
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
