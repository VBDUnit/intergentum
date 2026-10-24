# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тул `run_python` (арх §7, II.8.2): исполнить скрипт на Typhon в процессе-песочнице.

Порядок тела (арх II.8.2): развернуть объявленные пакеты в пути фасадов по каталогу (неизвестное имя — отказ с
перечнем доступных) → построить правила доступа → собрать параметры запуска → запустить и дождаться → написать ответ.
Монтировать и удерживать нечего: лентовые точки — затенённые файловые акты модуля работы с файлами (арх II.7.2), они
видны скрипту через ядро ФС песочницы и наш обработчик канала. Собрать содержимое `/mnt/results` — дело пересылки по
метке, не наше.

**Библиотеку тело зовёт напрямую** (не задачей модуля, как TyphonLight): обработчик канала исполняется изнутри
ожидания результата, то есть в контексте этого тела, — затенённый файловый акт знает, чья это лента. Воркеры пула
принадлежат модулю: тела тулов модуля действуют от его имени, насосы потоков — задачи модуля.

**Сроки — механика ядра** (вердикт архитектора 20.10): таймаут тула (по умолчанию 3600 с, оператор переопределяет в
`[tool_timeouts]`); библиотеке — `timeout=None`, а её собственные пределы в `init` — метка «без предела» (`host.NO_LIMIT`).

**В ленту — ни одного текста библиотеки** (арх II.3.5): остановка защитой и падение исполнителя — одна нейтральная
формулировка на все причины (агент не должен вывести, что за ними разные счётчики); ошибка скрипта — своими словами
по-английски, с лексемой скрипта на месте ошибки (`texts.script_error`); оператору — точная причина оповещением, текст
скрипта в оповещение не идёт (только длина и хеш, арх §14а Redaction). Остаток запаса и трасса в ленту не идут.

Вывод `print` пишется в ленту тула по мере поступления сообщениями с меткой `import` и дублируется в конец ответа с
потолком `[limits].max_console_chars` (арх II.8.4). Ответ — с меткой `import` целиком (арх §15) и напоминанием о
природе языка из банка вариантов (арх §7 «Напоминание»)."""
import codecs
import hashlib

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.notifications import SEVERITY_ERROR, SEVERITY_INFO, SEVERITY_WARNING
from kernel.tools import ToolArgument
from modules.typhon_heavy import access, channel, state, texts
from modules.typhon_heavy.lib import typhon_heavy as lib

NAME = 'run_python'
MODULE = 'typhon_heavy'
#: Метки потоков (арх §7): наружу — текст скрипта и объявленные пути, внутрь — результат и содержимое файлов.
MARKS = ('process', 'filesystem')
META = (('auto_export_mark', MARKS), ('auto_import_mark', MARKS))
IMPORT_KEY = 'import'
STOPPED_KEY = 'typhon_heavy.stopped_by_guard'
PACKAGES_SEPARATOR = ';'
#: Остановка защитой и падение исполнителя — одна формулировка (арх II.3.5, II.8.3).
STOPPED_KINDS = frozenset((lib.ErrorKind.BURNOUT, lib.ErrorKind.TIMEOUT, lib.ErrorKind.WORKER_CRASHED))
BROKEN_KINDS = frozenset((lib.ErrorKind.PROTOCOL_VIOLATION, lib.ErrorKind.INTERNAL))

DESCRIPTION = {
    'en': 'Run a Python script. Everything is forbidden except: values (int, float, Decimal, str, bytes, bool, None, '
          'list, dict, set, tuple), if/elif/else, for, while, comprehensions, f-strings, top-level `def` called by '
          'name, the built-in functions, `math` and `tre` (regular expressions) ready without import, `print` and '
          '`exit(value)`. The value of the last expression is returned; `print` output is returned too.\n'
          'Libraries: everything is forbidden except the packages declared in the packages argument, under their '
          'usual names; in a package everything is forbidden except what its description lists.\n'
          '{{#if package_count}}Available packages ({{package_count}}):\n{{package_list}}\n'
          '{{#lod}}Declare every package the script uses, separated by `;`, e.g. packages: "Pillow". An undeclared '
          'package does not exist for the script. describe_package shows everything a package allows.'
          '{{#or}}Declare used packages in packages, `;`-separated; details via describe_package.{{/lod}}\n'
          '{{else}}No packages are installed: scripts can only compute.\n{{/if}}'
          'Files: every path is forbidden except /mnt/feed — attachments of the caller\'s feed, read only, yours '
          'alone (other agents, including ones you spawned, do not see them, and you do not see theirs); /mnt/temp — '
          'scratch space for this run only; /mnt/results — what you put there returns to the caller; and the paths '
          'listed in the paths argument.\n'
          '{{#lod}}To pass data to another agent, attach a chunk to send_message; a file name means nothing to it. '
          'Two runs never see each other\'s folders, and the folders vanish when the script ends: to keep something, '
          'put it in /mnt/results, return it as the value, or write it to a declared path.'
          '{{#or}}Folders vanish after the run: keep results in /mnt/results, the value, or a declared path.'
          '{{#or}}{{/lod}}',
    'ru': 'Выполнить скрипт на Python. Запрещено всё, кроме: значений (int, float, Decimal, str, bytes, bool, None, '
          'list, dict, set, tuple), if/elif/else, for, while, включений, f-строк, `def` верхнего уровня с вызовом по '
          'имени, встроенных функций, `math` и `tre` (регулярные выражения) без импорта, `print` и `exit(значение)`. '
          'Возвращается значение последнего выражения и вывод `print`.\n'
          'Библиотеки: запрещено всё, кроме пакетов, объявленных в аргументе packages, под их привычными именами; в '
          'пакете запрещено всё, кроме перечисленного в его описании.\n'
          '{{#if package_count}}Доступные пакеты ({{package_count}}):\n{{package_list}}\n'
          '{{#lod}}Объяви каждый пакет, который использует скрипт, через `;`, например packages: "Pillow". '
          'Необъявленного пакета для скрипта не существует. Всё, что разрешает пакет, — describe_package.'
          '{{#or}}Используемые пакеты — в packages через `;`; подробности — describe_package.{{/lod}}\n'
          '{{else}}Пакетов нет: скрипт может только вычислять.\n{{/if}}'
          'Файлы: запрещены все пути, кроме /mnt/feed — вложения ленты вызвавшего, только чтение, только твои (другие '
          'агенты, включая порождённых тобой, их не видят, и ты не видишь их файлов); /mnt/temp — черновики только на '
          'этот запуск; /mnt/results — что положишь, вернётся вызвавшему; и путей, перечисленных в аргументе '
          'paths.\n'
          '{{#lod}}Чтобы передать данные другому агенту, приложи чанк к send_message; имя файла ему ничего не даст. '
          'Два запуска не видят папок друг друга, и папки исчезают с концом скрипта: чтобы сохранить, положи в '
          '/mnt/results, верни значением или запиши по объявленному пути.'
          '{{#or}}Папки исчезают после запуска: сохраняй в /mnt/results, значением или по объявленному пути.'
          '{{#or}}{{/lod}}',
}

ADDITIONAL_MESSAGES = (
    'In run_python scripts everything is forbidden except: values (int, float, Decimal, str, bytes, bool, None, '
    'list, dict, set, tuple), if/elif/else, for, while, comprehensions, f-strings, top-level `def` called by name '
    '(call depth is limited), the built-in functions, `math`, `tre`, `print` and `exit(value)`. Libraries: everything '
    'is forbidden except the declared packages; in a package everything is forbidden except what its description '
    'lists.',
    'Files: every path is forbidden except three folders — /mnt/feed (attachments of the caller\'s feed, read only), '
    '/mnt/temp (drafts for this run), /mnt/results (what returns to the caller) — and the paths listed in the paths '
    'argument.',
    'The inputs folder is private both ways: files there are yours, other agents do not see them, and you do not see '
    'theirs — including agents you spawned. To hand data to another agent, attach a chunk to send_message.',
    'Folders are private to the run: two parallel scripts do not see each other\'s files, and the folders vanish when '
    'the script ends. To keep something: put it in /mnt/results, return it as the value, or write it to a declared '
    'path.',
    'The only difference between /mnt/temp and /mnt/results is whether the file comes back: drafts go to /mnt/temp, '
    'results to /mnt/results. No guessing: what you put in /mnt/results is what returns.',
)


def _argument(name, kind, ru, en, *, optional=False):
    return ToolArgument(name, kind, {'ru': ru, 'en': en}, optional=optional)


ARGUMENTS = (
    _argument('script', 'text', 'код скрипта на Python', 'the Python script code'),
    _argument('packages', 'text', 'пакеты, которые использует скрипт, через `;`',
              'packages the script uses, separated by `;`', optional=True),
    _argument('attachments', 'chunks', 'вложения своей ленты, нужные скрипту', 'attachments of your feed the script needs',
              optional=True),
    _argument('paths', 'text', 'реальные пути, нужные скрипту: по строке «путь режим», режим r, w или rw',
              'real paths the script needs: one «path mode» per line, mode r, w or rw', optional=True),
    _argument('context', 'text', 'зачем запускается — что хотим узнать (для сжатия больших ответов)',
              'why it is run — what we want to learn (used to compress large answers)', optional=True),
)


def build_descriptor():
    meta = META + (('additionalmessages', ADDITIONAL_MESSAGES),)
    return dict(name=NAME, description=DESCRIPTION, arguments=ARGUMENTS, external=True, meta=meta, required=True,
                default_timeout=state.SETTINGS.limits.tool_timeout_sec)


def _imported(parts, stopped=False):
    """Сообщение с меткой `import` целиком (арх §15): продукт скрипта, даже если часть текста написана нами."""
    message = Message(tuple(TextChunk(part) for part in parts if part))
    message.meta.set(AREA_GLOBAL, IMPORT_KEY, MODULE)
    if stopped:
        message.meta.set(AREA_SEMILOCAL, STOPPED_KEY, True)
    return message


def _describe_source(script):
    digest = hashlib.sha256(script.encode('utf-8', 'surrogatepass')).hexdigest()[:16]
    return {'length': len(script), 'sha256': digest}


class _Output:
    """Вывод `print`: в ленту тула по мере поступления, в ответ — голова с пометкой обрезки (полный — в ленте).
    Библиотека отдаёт печать кадрами байт UTF-8; кадр может разрезать символ — декодер инкрементальный, битое —
    заменой. Зовётся библиотекой синхронно, из сборщика потока ошибок воркера."""

    def __init__(self, activity, limit):
        self._activity = activity
        self._limit = max(limit, 0)
        self._decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        self._kept = []
        self._size = 0
        self.trimmed = False

    def __call__(self, data):
        piece = self._decoder.decode(bytes(data))
        if not piece:
            return
        self._activity.feed.add_message_atomic(_imported([piece]))
        room = self._limit - self._size
        if len(piece) > room:
            self.trimmed = True
            piece = piece[:max(room, 0)]
        if piece:
            self._kept.append(piece)
            self._size += len(piece)

    def block(self):
        if not self._kept and not self.trimmed:
            return ''
        body = ''.join(self._kept) + (texts.text('output_trimmed') if self.trimmed else '')
        return texts.text('output_header') + '\n' + body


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


def _value_text(value):
    if value is None:
        return texts.text('no_value')
    return texts.text('value_header') + '\n' + (value if isinstance(value, str) else repr(value))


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


def _report_files(result):
    """Отказы в путях — оператору (арх §7 «files_touched»: одна — опечатка, сотня — перебор); в ленту не идут."""
    denied = list((result.files_touched or {}).get('denied') or ())
    if denied:
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'typhon_heavy.paths_denied',
                                       {'count': len(denied), 'denied': [list(item) if isinstance(item, (list, tuple))
                                                                         else item for item in denied[:32]]})


def _answer_parts(script, result):
    if result.ok:
        return [_value_text(result.value)], False
    error = result.error
    if error.kind in STOPPED_KINDS:
        return [texts.variant('stopped')], True
    if error.kind in BROKEN_KINDS:
        return [texts.variant('internal')], False
    return [texts.script_error(script, error.kind, error.position, error.mismatch)], False


async def run_python(script, packages=None, attachments=None, paths=None, context=None):
    limits = state.SETTINGS.limits
    declared, refusal = _packages(packages)
    if refusal is not None:
        return _imported([refusal])
    if attachments and len(attachments) > limits.max_attachments:
        return _imported([texts.text('refused', reason=texts.text(
            'too_many_attachments', count=len(attachments), limit=limits.max_attachments))])
    try:
        rules, base = access.rules_for(paths)
    except access.PathsError as error:
        reason = (texts.text('bad_paths', line=error.line) if error.line is not None
                  else texts.text('paths_rejected', reason=error.reason))
        return _imported([texts.text('refused', reason=reason)])
    values = [lib.create(type_name, as_=alias) for package in declared for alias, type_name in package.entries]
    output = _Output(state.CTX.kernel_get_current_activity_atomic(), limits.max_console_chars)
    result = await lib.run_async(
        script, serotonin=limits.serotonin, values=values or None, multiplier=limits.multiplier,
        cortisol_cap=limits.cortisol_cap_bytes, facade_module=[package.path for package in declared],
        core_module=state.CORE_PATH if rules else None, fs_rules=rules, fs_base=base if rules else None,
        on_core_request=channel.serve if rules else None, timeout=None, on_output=output)
    if not result.ok:
        _report(script, result)
    _report_files(result)
    parts, stopped = _answer_parts(script, result)
    parts.append(output.block())
    parts.append(texts.variant('reminder'))
    return _imported(['\n\n'.join(part for part in parts if part)], stopped=stopped)


TOOLS = ((build_descriptor, run_python),)
