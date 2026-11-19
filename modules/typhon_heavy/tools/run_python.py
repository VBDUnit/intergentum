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

**Сроки — механика ядра**: таймаут тула берётся из `[limits].tool_timeout_sec`, оператор переопределяет его в
`[tool_timeouts]`. Библиотеке — `timeout=None`, а её собственные пределы в `init` — метка «без предела» (`host.NO_LIMIT`).

**Остановка защитой и падение исполнителя — одна нейтральная формулировка** (арх II.3.5): агент не должен вывести,
что за ними разные счётчики. Ошибка скрипта — текстом самой библиотеки (её тексты нейтральны, решение владельца
10.11), с лексемой скрипта на месте ошибки (`texts.script_error`); оператору — точная причина оповещением, текст
скрипта в оповещение не идёт (только длина и хеш, арх §14а Redaction). Остаток запаса и трасса в ленту не идут.

Вывод `print` пишется в ленту тула по мере поступления сообщениями с меткой `import` и дублируется в конец ответа с
потолком `[limits].max_console_chars` (арх II.8.4). Ответ — с меткой `import` целиком (арх §15) и напоминанием о
природе языка из банка вариантов (арх §7 «Напоминание»).

**Метка `script_output`** (письмо сессии графов 02.11; правило всех модулей исполнения кода): значение скрипта —
отдельным чанком `value` (ровно значение; байты — без метки), вывод `print` в ответе — чанком `stdout` (обрезанный
потолком); заголовки, пометка обрезки и напоминание — в чанках без метки. Текст агенту прежний: сборка инференса
склеивает чанки переводом строки, оформление отдаёт ему свой. **`inputs`** — YAML-словарь «имя: значение», ключи —
переменные скрипта; разбор — как у `calculate` TyphonLight (дверь YAML ядра, схема `core`)."""
import codecs
import hashlib
import keyword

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
#: Глобальный ключ меты чанка (без префикса модуля — письмо сессии графов 02.11) и его значения у этого тула.
SCRIPT_OUTPUT_KEY = 'script_output'
SCRIPT_VALUE = 'value'
SCRIPT_STDOUT = 'stdout'
STOPPED_KEY = 'typhon_heavy.stopped_by_guard'
PACKAGES_SEPARATOR = ';'
#: Остановка защитой и падение исполнителя — одна формулировка (арх II.3.5, II.8.3).
STOPPED_KINDS = frozenset((lib.ErrorKind.BURNOUT, lib.ErrorKind.TIMEOUT, lib.ErrorKind.WORKER_CRASHED))
BROKEN_KINDS = frozenset((lib.ErrorKind.PROTOCOL_VIOLATION, lib.ErrorKind.INTERNAL))

DESCRIPTION = {
    'en': 'Run a Python script. Everything is forbidden except: values (int, float, Decimal, str, bytes, bool, None, '
          'list, dict, set, tuple), if/elif/else, for, while, comprehensions, f-strings, top-level `def` called by '
          'name with defaults and keyword arguments, `dict(name=value)`, `dir(obj)`, `hasattr(obj, name)`, '
          '`try/except/else/finally`, `raise`, `assert`, the built-in functions, `math` and `tre` (regular expressions), `import` of what is here, `with`, '
          '`del`, `print` and `exit(value)`{{#if script_files}}, open() and os for files{{/if}}. The value of the last '
          'expression is returned; `print` output is returned too. In long scripts, use `print` for brief progress '
          'updates and important intermediate results. Print at the end of a stage or before a long operation. '
          'Avoid printing on every iteration of a hot loop. If you need to process many files or pages, '
          'split them into small batches and process each batch in a separate `run_python` call. '
          'Input data — the inputs argument (a YAML mapping): '
          'its keys arrive as variables. Import is allowed in module-level blocks, but not inside def (including '
          'eval/exec called there); it never loads host code. Missing modules raise ModuleNotFoundError.\n'
          '{{#lod}}{{language_prompt}}\n'
          '`import` and `from … import` work as in Python for what is here: `math`, `tre`{{#if script_files}}, `os`'
          '{{/if}} and the modules of the declared packages, e.g. `from PIL import Image`, `import docx`, '
          '`from openpyxl.styles import Font`; any other module is an error that names what is available. Package '
          'objects take `[]`, `len()`, `for`, `with`, `del` and operators as in their library, e.g. `ws["A1"] = 5`, '
          '`seg[:1000]`, `a + b`. Catch ordinary errors with try/except; execution stops and forbidden features '
          'cannot be caught. No classes, lambda, getattr or globals(). Member names beginning or ending in `_` '
          'are forbidden. dir/hasattr inspect only the declared interface; methods are not values. '
          '{{#if script_files}}Files: open() (text utf-8, or binary with "b"), `with open(...) as f`, os.listdir, '
          'os.makedirs, os.remove, os.rename, os.path.exists/isfile/isdir/join/basename/dirname/splitext/getsize — only '
          'in the folders below; catch FileNotFoundError for a missing file or check os.path.exists first. Package methods that take '
          'a file accept a path or a file opened with "b", e.g. Image.open(path), img.save(path), '
          '`with open(path, "rb") as f: Image.open(f)`.'
          '{{else}}The script itself has no file functions (no open()): files are read and written by package methods '
          'that take a path, e.g. Image.open(path), img.save(path).{{/if}}\n'
          '{{#or}}`import` and `from … import` work as in Python for `math`, `tre`{{#if script_files}}, `os`{{/if}} and '
          'the modules of the declared packages (`from PIL import Image`, `import docx`); other modules do not exist. '
          'Package objects take `[]`, `len()`, `for`, `with`, `del` and operators as in their library. '
          'Ordinary errors can be caught; forbidden features and execution stops cannot. No classes, lambda '
          'or member names beginning or ending in `_`. '
          '{{#if script_files}}Files: open(), `with open(...) as f`, os and os.path — only in the folders below; check '
          'os.path.exists first. Package methods take a path or a file opened with "b".'
          '{{else}}No open(): files go through package methods that take a path.{{/if}}\n'
          '{{#or}}`import` works for `math`, `tre` and the declared packages\' modules. Ordinary errors can be caught with try/except. '
          '{{#if script_files}}Files: open(), with, os, os.path in the folders below.'
          '{{else}}No open(): files go through package methods that take a path.{{/if}}\n{{/lod}}'
          'Libraries: everything is forbidden except the packages declared in the packages argument, under their '
          'usual names; in a package everything is forbidden except what its description lists.\n'
          '{{#if package_count}}Available packages ({{package_count}}):\n{{package_list}}\n'
          '{{#lod}}Declare every package the script uses, separated by `;`, e.g. packages: "Pillow". An undeclared '
          'package does not exist for the script, and neither do its modules. describe_package shows everything a '
          'package allows.'
          '{{#or}}Declare used packages in packages, `;`-separated; details via describe_package.{{/lod}}\n'
          '{{else}}No packages are connected yet: a skill may bring them — load the skill your task needs (load_skill), '
          'then check list_packages. Until then scripts can only compute.\n{{/if}}'
          'Files{{#if script_files}}{{else}} (for package methods that take a path){{/if}}: every path is forbidden '
          'except /mnt/feed — attachments of the caller\'s feed, read only, yours alone (other agents, including ones '
          'you spawned, do not see them, and you do not see theirs); /mnt/temp — scratch space for this run only; '
          '/mnt/results — what you put there returns to the caller; the font folder of the operating system — font '
          'files (.ttf, .otf, .ttc, .otc), read only; and the paths listed in the paths argument.\n'
          '{{#lod}}To pass data to another agent, attach a chunk to send_message; a file name means nothing to it. '
          'Two runs never see each other\'s folders, and the folders vanish when the script ends: to keep something, '
          'put it in /mnt/results, return it as the value, or write it to a declared path.'
          '{{#or}}Folders vanish after the run: keep results in /mnt/results, the value, or a declared path.'
          '{{#or}}{{/lod}}',
    'ru': 'Выполнить скрипт на Python. Запрещено всё, кроме: значений (int, float, Decimal, str, bytes, bool, None, '
          'list, dict, set, tuple), if/elif/else, for, while, включений, f-строк, `def` верхнего уровня с вызовом по '
          'имени с дефолтами и именованными аргументами, `dict(name=value)`, `dir(obj)`, `hasattr(obj, name)`, '
          '`try/except/else/finally`, `raise`, `assert`, встроенных функций, `math` и `tre` (регулярные выражения), `import` того, что здесь есть, `with`, '
          '`del`, `print` и `exit(значение)`{{#if script_files}}, open() и os для файлов{{/if}}. Возвращается '
          'значение последнего выражения и вывод `print`. Входные данные — аргументом inputs (YAML-словарь): ключи '
          'приходят переменными. Импорт разрешён в блоках модуля, но не внутри def (включая вызванные оттуда '
          'eval/exec); код хоста не загружается. Отсутствующий модуль даёт ModuleNotFoundError.\n'
          '{{#lod}}{{language_prompt}}\n'
          '`import` и `from … import` работают как в Python для того, что здесь есть: `math`, `tre`{{#if script_files}}'
          ', `os`{{/if}} и модули объявленных пакетов, например `from PIL import Image`, `import docx`, '
          '`from openpyxl.styles import Font`; любой другой модуль — ошибка с перечнем доступного. Объекты пакетов '
          'принимают `[]`, `len()`, `for`, `with`, `del` и операторы, как в их библиотеке, например `ws["A1"] = 5`, '
          '`seg[:1000]`, `a + b`. Обычные ошибки можно ловить через try/except; запреты и останов исполнения — нельзя. '
          'Нет классов, lambda, getattr и globals(). Имена членов с `_` в начале или конце запрещены. '
          'dir/hasattr проверяют объявленный интерфейс; методы не являются значениями. '
          '{{#if script_files}}Файлы: open() (текст utf-8 или двоичный с «b»), `with open(...) as f`, os.listdir, '
          'os.makedirs, os.remove, os.rename, os.path.exists/isfile/isdir/join/basename/dirname/splitext/getsize — '
          'только в папках ниже; отсутствие файла можно обработать через FileNotFoundError или проверить os.path.exists. Методы пакетов, '
          'принимающие файл, берут путь или файл, открытый с «b», например Image.open(path), img.save(path), '
          '`with open(path, "rb") as f: Image.open(f)`.'
          '{{else}}У самого скрипта нет функций для файлов (нет open()): файлы читают и пишут методы пакетов, '
          'принимающие путь, например Image.open(path), img.save(path).{{/if}}\n'
          '{{#or}}`import` и `from … import` работают как в Python для `math`, `tre`{{#if script_files}}, `os`{{/if}} и '
          'модулей объявленных пакетов (`from PIL import Image`, `import docx`); других модулей нет. Объекты пакетов '
          'принимают `[]`, `len()`, `for`, `with`, `del` и операторы, как в их библиотеке. Обычные ошибки '
          'перехватываются, запреты и останов исполнения — нет. Нет классов, lambda и членов с `_` по краям. '
          '{{#if script_files}}Файлы: open(), `with open(...) as f`, os и os.path — только в папках ниже; сначала '
          'проверь os.path.exists. Методы пакетов берут путь или файл, открытый с «b».'
          '{{else}}Нет open(): файлы — через методы пакетов, принимающие путь.{{/if}}\n'
          '{{#or}}`import` работает для `math`, `tre` и модулей объявленных пакетов. Обычные ошибки можно перехватывать через try/except. '
          '{{#if script_files}}Файлы: open(), with, os, os.path в папках ниже.'
          '{{else}}Нет open(): файлы — через методы пакетов, принимающие путь.{{/if}}\n{{/lod}}'
          'Библиотеки: запрещено всё, кроме пакетов, объявленных в аргументе packages, под их привычными именами; в '
          'пакете запрещено всё, кроме перечисленного в его описании.\n'
          '{{#if package_count}}Доступные пакеты ({{package_count}}):\n{{package_list}}\n'
          '{{#lod}}Объяви каждый пакет, который использует скрипт, через `;`, например packages: "Pillow". '
          'Необъявленного пакета для скрипта не существует, как и его модулей. Всё, что разрешает пакет, — '
          'describe_package.'
          '{{#or}}Используемые пакеты — в packages через `;`; подробности — describe_package.{{/lod}}\n'
          '{{else}}Пакеты ещё не подключены: их может дать навык — загрузи нужный задаче навык (load_skill), затем '
          'проверь list_packages. До тех пор скрипт может только вычислять.\n{{/if}}'
          'Файлы{{#if script_files}}{{else}} (для методов пакетов, принимающих путь){{/if}}: запрещены все пути, кроме '
          '/mnt/feed — вложения ленты вызвавшего, только чтение, только твои (другие агенты, включая порождённых тобой, '
          'их не видят, и ты не видишь их файлов); /mnt/temp — черновики только на этот запуск; /mnt/results — что '
          'положишь, вернётся вызвавшему; папки шрифтов операционной системы — файлы шрифтов (.ttf, .otf, .ttc, .otc), '
          'только чтение; и путей, перечисленных в аргументе paths.\n'
          '{{#lod}}Чтобы передать данные другому агенту, приложи чанк к send_message; имя файла ему ничего не даст. '
          'Два запуска не видят папок друг друга, и папки исчезают с концом скрипта: чтобы сохранить, положи в '
          '/mnt/results, верни значением или запиши по объявленному пути.'
          '{{#or}}Папки исчезают после запуска: сохраняй в /mnt/results, значением или по объявленному пути.'
          '{{#or}}{{/lod}}',
}

ADDITIONAL_MESSAGES = (
    'In run_python scripts everything is forbidden except: values (int, float, Decimal, str, bytes, bool, None, '
    'list, dict, set, tuple), if/elif/else, for, while, comprehensions, f-strings, top-level `def` called by name '
    'with defaults and keyword arguments, `dict(name=value)`, `dir(obj)`, `hasattr(obj, name)`, '
    '`try/except/else/finally`, `raise`, `assert`, the built-in functions, `math`, `tre`, `import` of what is here (the modules of the '
    'declared packages included), `with`, `del`, `print` and `exit(value)`. Libraries: everything is forbidden except '
    'the declared packages; in a package everything is forbidden except what its description lists.',
    'Files: every path is forbidden except three folders — /mnt/feed (attachments of the caller\'s feed, read only), '
    '/mnt/temp (drafts for this run), /mnt/results (what returns to the caller) — and the paths listed in the paths '
    'argument. The three /mnt folders hold files only, without subfolders: write files straight into them '
    '(os.makedirs there is refused). The working folder is open only when it is listed in paths, even though '
    'os.getcwd() prints it.',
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
        """Блок вывода отрезками для `_compose`: заголовок, вывод (`script_output = stdout`), пометка обрезки."""
        if not self._kept and not self.trimmed:
            return []
        return [texts.text('output_header') + '\n', (''.join(self._kept), SCRIPT_STDOUT),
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
            return None, texts.text('refused', reason=texts.text('unknown_package', name=name, known=known))
        if package not in found:
            found.append(package)
    return tuple(found), None


def _value_segments(value):
    """Значение отрезками: заголовок «Результат:» и само значение (`script_output = value`: строка как есть, иное —
    `repr`, как агент видел и прежде). Байты — тем же текстом `repr`, но без метки: узел графа шлёт только текст."""
    if value is None:
        return [texts.text('no_value')]
    if isinstance(value, (bytes, bytearray)):
        return [texts.text('value_header') + '\n' + repr(value)]
    return [texts.text('value_header') + '\n', (value if isinstance(value, str) else repr(value), SCRIPT_VALUE)]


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


def _name_taken(values, declared):
    """Ключ `inputs`, совпавший с именем точки входа объявленного пакета (библиотека такое отвергает: под одним именем
    не бывает и данных, и объекта) → имя, иначе `None`."""
    taken = {alias for package in declared for alias, _ in package.entries}
    return next((name for name in values if name in taken), None)


async def run_python(script, packages=None, attachments=None, paths=None, inputs=None, context=None):
    limits = state.SETTINGS.limits
    values_in, refusal = parse_inputs(inputs)
    if refusal is not None:
        return _imported([texts.text('refused', reason=refusal)])
    declared, refusal = _packages(packages)
    if refusal is not None:
        return _imported([refusal])
    taken = _name_taken(values_in or (), declared)
    if taken is not None:
        return _imported([texts.text('refused', reason=texts.text('inputs_name_taken', name=taken))])
    if attachments and len(attachments) > limits.max_attachments:
        return _imported([texts.text('refused', reason=texts.text(
            'too_many_attachments', count=len(attachments), limit=limits.max_attachments))])
    try:
        rules, base = access.rules_for(paths)
    except access.PathsError as error:
        reason = (texts.text('bad_paths', line=error.line) if error.line is not None
                  else texts.text(f'paths_builtin_{error.builtin_mode}', path=error.builtin) if error.builtin is not None
                  else texts.text('paths_rejected', reason=error.reason))
        return _imported([texts.text('refused', reason=reason)])
    # Тип называется парой «пакет/класс» (библиотека 0.11): классы одного имени бывают у двух пакетов одного прогона
    # (`Font` у Pillow и у Documents), и без имени пакета это ошибка настройки до старта.
    values = [lib.create(type_name, as_=alias, facade=package.name)
              for package in declared for alias, type_name in package.entries]
    output = _Output(state.CTX.kernel_get_current_activity_atomic(), limits.max_console_chars)
    try:
        result = await lib.run_async(
            script, serotonin=limits.serotonin, inputs=values_in, values=values or None, multiplier=limits.multiplier,
            cortisol_cap=limits.cortisol_cap_bytes, facade_module=[package.path for package in declared],
            core_module=state.CORE_PATH if rules else None, fs_rules=rules, fs_base=base if rules else None,
            link_mode=state.SETTINGS.links.mode if rules else 'deny',
            link_exceptions=access.link_exceptions() if rules else None,
            script_files=bool(rules) and state.SETTINGS.scripts.files,
            on_core_request=channel.serve if rules else None, timeout=None, on_output=output)
    except lib.TyphonError as error:
        # Отказ до отправки исполнителю (путь фасада или ядра вне белого списка) — тот же вид, исключением.
        if error.kind != lib.ErrorKind.HOST_SETUP:
            raise
        _report_host_setup(_describe_source(script), error)
        return _imported([texts.host_setup_error(None)])
    if not result.ok:
        _report(script, result)
    _report_files(result)
    segments, stopped = _answer_segments(script, result)
    # Прежний ответ — блоки «значение», «вывод», «напоминание» через пустую строку; теперь те же отрезки, разложенные
    # по чанкам (`_compose`): агент видит тот же текст, значение и вывод — в своих помеченных чанках.
    for block in (output.block(), [texts.variant('reminder')]):
        if block:
            segments += ['\n\n'] + block
    return _imported(_compose(segments), stopped=stopped)


TOOLS = ((build_descriptor, run_python),)
