# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тул `run_shell_command` (арх §7): одна строка безопасной оболочки за вызов → вывод, диагностика, код завершения.

Флаг внешнего взаимодействия — обязателен: команды обращаются к файлам актами. Метки потоков — `external_code` и
`filesystem` в обе стороны: данные прошли через код команд, и способ их получения оболочке неизвестен по построению.
`commands` обязателен: «не указал — можно всё» было бы незаметной дырой; пустой перечень законен и значит «ничего».

Описание собирается подстановкой (арх §8в): ключи `{{commands}}`, `{{command_count}}`, `{{syntax_notes}}` отдаёт
функция-резолвер модуля (`public/api.py`) — состав команд меняется от установленных модулей. Фраза про лентовые точки
— общая у всех тулов запуска, дословно."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.notifications import SEVERITY_WARNING
from kernel.tools import ToolArgument
from modules.safe_shell import shell, state, texts
from modules.safe_shell.lib.safeshell.host import WorkerDied
from modules.safe_shell.lib.safeshell.parser import inspect
from modules.safe_shell.progress import CURRENT, RunProgress

NAME = 'run_shell_command'
GROUP = 'shell'
MODULE = 'safe_shell'
MARKS = ('external_code', 'filesystem')
META = (('auto_export_mark', MARKS), ('auto_import_mark', MARKS))
IMPORT_KEY = 'import'
#: Глобальный ключ меты чанка (без префикса модуля — письмо сессии графов 02.11; правило всех модулей исполнения кода):
#: помеченный чанк — ровно вывод строки, без заголовков и кода завершения; оформление — в чанках без метки.
SCRIPT_OUTPUT_KEY = 'script_output'
SCRIPT_STDOUT = 'stdout'
SCRIPT_STDERR = 'stderr'
EXIT_CODE_KEY = 'safe_shell.exit_code'
COMMANDS_USED_KEY = 'safe_shell.commands_used'
COMMANDS_SEPARATOR = ','
TEXT_ENCODING = 'utf-8'

DESCRIPTION = {
    'ru': 'Выполнить строку в командной оболочке. Запрещено всё, кроме команд из перечня ниже, и в каждой команде '
          'запрещено всё, кроме сказанного в её описании. Вернёт вывод, диагностику и код завершения. В аргументе '
          'commands перечисли команды, которые понадобятся.\n'
          'Доступные команды ({{command_count}}):\n{{commands}}\n'
          '{{#lod}} Правила синтаксиса: {{syntax_notes}}{{#or}} {{syntax_notes}}{{#or}}{{/lod}}\n'
          'Файлы: /mnt/feed — вложения ленты вызвавшего, только чтение; /mnt/temp — своя рабочая папка, пропадёт '
          'вместе с прогоном; /mnt/results — что положишь, вернётся вызвавшему; папка шрифтов операционной системы — '
          'файлы шрифтов (.ttf, .otf, .ttc, .otc), только чтение. Пути пиши прямой чертой (C:/data/x.txt) или в кавычках: '
          'обратная черта без кавычек экранирует следующий знак, как в любой оболочке.',
    'en': 'Run a line in a command shell. Everything is forbidden except the commands listed below, and in each command '
          'everything is forbidden except what its description says. Returns the output, the diagnostics and the exit '
          'code. List the commands you will need in the commands argument.\n'
          'Available commands ({{command_count}}):\n{{commands}}\n'
          '{{#lod}} Syntax rules: {{syntax_notes}}{{#or}} {{syntax_notes}}{{#or}}{{/lod}}\n'
          'Files: /mnt/feed — attachments of the caller\'s feed, read only; /mnt/temp — your own working folder, gone '
          'with the run; /mnt/results — what you put there returns to the caller; the font folder of the operating '
          'system — font files (.ttf, .otf, .ttc, .otc), read only. Write paths with forward slashes (C:/data/x.txt) or in '
          'quotes: an unquoted backslash escapes the next character, as in any shell.',
}


def _argument(name, ru, en, *, optional=False):
    return ToolArgument(name, 'text', {'ru': ru, 'en': en}, optional=optional)


ARGUMENTS = (
    _argument('line', 'строка оболочки, можно многострочную', 'the shell line, possibly multi-line'),
    _argument('commands', 'имена команд через запятую — какие понадобятся (пусто — ни одной)',
              'comma-separated command names you will need (empty — none)'),
    _argument('paths', 'реальные пути, нужные командам: по строке «путь режим», режим r, w или rw',
              'real paths the commands need: one «path mode» per line, mode r, w or rw', optional=True),
    _argument('context', 'зачем — что хотим узнать (для сжатия больших ответов)',
              'why — what we want to learn (used to compress large answers)', optional=True),
)


def build_descriptor():
    return dict(name=NAME, description=DESCRIPTION, arguments=ARGUMENTS, group=GROUP, external=True, meta=META,
                required=True, default_timeout=state.SETTINGS.limits.tool_timeout_sec)


def _allowed(commands):
    return frozenset(name.strip() for name in (commands or '').split(COMMANDS_SEPARATOR) if name.strip())


def _answer(parts, code, used):
    """Ответ тула с метками: `import` — продукт кода команд, на всё сообщение целиком (арх §15); код и имена команд."""
    chunks = tuple(TextChunk(part) if isinstance(part, str) else part for part in parts)
    message = Message(chunks)
    message.meta.set(AREA_GLOBAL, IMPORT_KEY, MODULE)
    message.meta.set(AREA_SEMILOCAL, EXIT_CODE_KEY, code)
    message.meta.set(AREA_SEMILOCAL, COMMANDS_USED_KEY, list(used))
    return message


def _script_output(text, kind):
    """Текстовый чанк вывода строки с глобальной меткой `script_output` = `kind` (`stdout` / `stderr`): ровно вывод."""
    chunk = TextChunk(text)
    chunk.meta.set(AREA_GLOBAL, SCRIPT_OUTPUT_KEY, kind)
    return chunk


def _output_parts(outcome):
    """Вывод строки → части ответа. Текстовый вывод — чанком `script_output = stdout`; двоичный — пометкой и бинарным
    чанком, без метки (узел графа шлёт только текст). Диагностика — заголовком «[диагностика]» и чанком `stderr` (агент
    видит прежний текст: сборка инференса склеивает чанки переводом строки)."""
    parts = []
    value = outcome.value or b''
    if value:
        try:
            parts.append(_script_output(value.decode(TEXT_ENCODING), SCRIPT_STDOUT))
        except UnicodeDecodeError:
            parts.append(texts.text('binary_output'))
            parts.append(state.CTX.kernel_create_binary_chunk_from_bytes_atomic(
                value, type_hint=outcome.hint, extension='bin'))
    if outcome.error:
        parts.append(texts.text('refused', text=outcome.error.get('text', '')))
    diagnostic = (outcome.diagnostic or b'').decode(TEXT_ENCODING, 'replace')
    if diagnostic:
        parts.append(texts.text('diagnostic_header'))
        parts.append(_script_output(diagnostic, SCRIPT_STDERR))
    return parts


def _report_failures(outcome):
    """Падения команд необъявленным исключением — оператору: только род ошибки и их число, не строка и не вывод
    (Redaction арх §14а)."""
    if outcome.failures:
        kinds = sorted({trace.strip().splitlines()[-1].split(':', 1)[0] for trace in outcome.failures if trace.strip()})
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'safe_shell.command_failed',
                                       {'count': len(outcome.failures), 'kinds': kinds})


def _report_worker_died(used, error):
    """Исполнитель строки умер — оператору с причиной (`detail`: текст либы — почему умер и последние слова процесса из
    его потока ошибок; трасса 09.11 `marrow`: без причины смерть на Windows было не разобрать). Агенту — прежняя фраза:
    в причине бывают пути машины. Недоверенный текст едет строкой в нагрузке, не разметкой."""
    state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'safe_shell.worker_died',
                                   {'commands': list(used), 'detail': str(error)})


async def run_shell_command(line, commands, paths=None, context=None):
    used = inspect(line, state.HOST.limits).command_names
    try:
        rules, place = shell.rules_for(paths)
    except shell.PathsError as error:
        refusal = (texts.text('bad_paths', line=error.line) if error.line is not None
                   else texts.text(f'paths_builtin_{error.builtin_mode}', path=error.builtin) if error.builtin is not None
                   else texts.text('paths_twice', path=error.twice) if error.twice is not None
                   else texts.text('paths_rejected', reason=error.reason))
        return _answer([refusal], None, used)
    try:
        progress = RunProgress(state.CTX, used)
        token = CURRENT.set(progress)
        watcher = state.CTX.kernel_spawn_task_non_atomic(progress.watch, name='safe_shell progress')
        try:
            outcome = await shell.run_line(line, _allowed(commands), rules, place)
        finally:
            progress.closed = True
            watcher.cancel()
            CURRENT.reset(token)
    except WorkerDied as error:
        _report_worker_died(used, error)
        return _answer([texts.variant('worker_died')], None, used)
    _report_failures(outcome)
    parts = _output_parts(outcome)
    parts.append(texts.text('exit_code', code=outcome.code))
    return _answer(parts, outcome.code, used)


TOOLS = ((build_descriptor, run_shell_command),)
