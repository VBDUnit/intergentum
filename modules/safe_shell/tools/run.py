# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тул `run_shell_command` (арх §7): одна строка безопасной оболочки за вызов → вывод, диагностика, код завершения.

Флаг внешнего взаимодействия — обязателен: команды обращаются к файлам актами. Метки потоков — `external_code` и
`filesystem` в обе стороны: данные прошли через код команд, и способ их получения оболочке неизвестен по построению.
Пустой или опущенный `commands` оставляет только базовые команды из настроек модуля.

Описание собирается подстановкой (арх §8в): ключи `{{commands}}`, `{{command_count}}`, `{{syntax_notes}}` отдаёт
функция-резолвер модуля (`public/api.py`) — состав команд меняется от установленных модулей. Фраза про лентовые точки
— общая у всех тулов запуска, дословно."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.notifications import SEVERITY_WARNING
from kernel.tools import ToolArgument
from modules.safe_shell import schema, shell, state, texts
from modules.safe_shell.lib.path_access import Corrections, ParseError
from modules.safe_shell.lib.path_access.tree import DeclarationError
from modules.safe_shell.lib.safeshell.host import WorkerDied
from modules.safe_shell.lib.safeshell.parser import inspect
from modules.safe_shell.output import MAX_INPUTS, Output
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
TEXT_ENCODING = 'utf-8'

DESCRIPTION = {
    'ru': 'Выполни командную строку. Доступны {{baseline_commands}} и разрешённые команды, указанные в commands через запятую или точку с запятой. '
          'Объяви доступ к файлам. echo печатает локально. Для отправки результата укажи publish_result в commands, '
          'если разрешено. Возвращаются вывод, диагностика и код завершения.',
    'en': """Run a shell line. Only {{baseline_commands}} and permitted commands declared in commands are available. Separate names with commas or semicolons. Declare file access as needed. Plain echo is local. For delivery include publish_result in commands if allowed. Returns output, diagnostics and exit code.
# Commands
Configured baseline: {{baseline_commands}}. In commands you can mix commas and semicolons, as in A; B, C. Only documented
options are available. Consult the commands argument for restrictions.
{{#if command_count}}Matching commands ({{command_count}}):
{{commands}}{{/if}}
# Files
Relative paths in paths start at the working folder. Omit only for enabled automatic access. Write one
path and mode per line. A comma or semicolon after the mode also separates entries. Quote a literal
name like "shots r, final" r. Double a quote inside a quoted name.
The command may start elsewhere. Check pwd and use an absolute operand for a single authorized file.
Quote spaces again in line. Prefer forward slashes. For scratch files use a fresh permitted temp/<job>/
in the working folder and remove only your own files.
{{#if system_font_dir}}Fonts under {{system_font_dir}} are readable without a paths entry.{{/if}}
## Attachments
Pass full IDs in attachments. echo --input 1 reads the first selection without adding a newline.
publish_result --input 1 delivers it. The selection preserves order and repeats. "$FEED_ATTACHMENTS_DIR"
is read-only. A synchronous read there can report EAGAIN for unloaded data. Prefer the selected input.
# Publishing
Declare publish_result when permitted. Use publish_result --file PATH to deliver a readable file, or
pipe bytes to publish_result --name report.zip. A name does not convert formats. Earlier publications
survive later errors.
## Pipes and redirection
echo --input 1 | publish_result --name example.bin sends the selected bytes. Redirecting echo to a permitted
disk path saves them there instead. A file write alone does not deliver an attachment.
# Syntax
{{syntax_notes}}
# Errors
Check the exit code and diagnostics. On a missing file compare pwd, the absolute operand and the declared
access. For an unavailable command check its spelling, case and the commands argument.""",
}


def _argument(name, ru, en, *, optional=False):
    return ToolArgument(name, 'text', {'ru': ru, 'en': en}, optional=optional)


ARGUMENTS = (
    _argument('line', 'строка оболочки, можно многострочную', 'the shell line, possibly multi-line'),
    _argument('commands', 'дополнительные команды через запятую или точку с запятой, можно вперемешку. Базовые уже включены',
              'additional commands separated by commas or semicolons, including a mix. Baseline commands are enabled', optional=True),
    _argument('paths', 'Путь от рабочей папки и режим r, w или rw. По одной записи в строке, например report.xlsx w. '
              'Проверь pwd.',
              'One working-folder path and mode (r, w or rw) per line, e.g. report.xlsx w. Check pwd for command operands.',
              optional=True),
    _argument('context', 'зачем — что хотим узнать (для сжатия больших ответов)',
              'why — what we want to learn (used to compress large answers)', optional=True),
    ToolArgument('attachments', 'chunks', {
        'ru': 'От 1 до 16 текстовых или бинарных вложений по порядку. Только echo и publish_result выбирают '
              'вложение по номеру через --input N. Нумерация с 1.',
        'en': 'Select 1–16 text or binary attachments in order. Only echo and publish_result select an attachment '
              'with --input N. Numbering starts at 1.',
    }, optional=True),
)


def build_descriptor():
    return dict(name=NAME, description=DESCRIPTION, arguments=ARGUMENTS, group=GROUP, external=True, meta=META,
                required=True, default_timeout=state.SETTINGS.limits.tool_timeout_sec)


def _allowed(commands):
    return frozenset(name.strip() for name in schema.COMMAND_SEPARATOR.split(commands or '') if name.strip())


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


async def run_shell_command(line, commands=None, paths=None, context=None, attachments=None):
    requested = _allowed(commands)
    baseline = frozenset(state.SETTINGS.commands.always_available)
    used = inspect(line, state.HOST.limits).command_names
    if attachments is not None and not 1 <= len(attachments) <= MAX_INPUTS:
        return _answer([texts.text('input_count')], None, used)
    activity = state.CTX.kernel_get_current_activity_atomic()
    if paths is None and state.SETTINGS.paths.auto_working_dir:
        caller = activity.emitter_id
        args = dict(line=line, commands=commands, context=context, attachments=attachments)
        paths = await shell.automatic_paths(((caller, NAME, args),))
    directories = shell.feed_directories()
    corrections = Corrections()
    try:
        rules, place = shell.rules_for(paths, directories, corrections=corrections)
    except (ParseError, DeclarationError) as error:
        return _answer([texts.text('paths_rejected', reason=error.message(texts.language()))], None, used)
    except shell.FontWriteError as error:
        return _answer([texts.text('paths_rejected', reason=str(error))], None, used)
    except shell.PathsError:
        refusal = texts.text('path_rules_rejected')
        return _answer([refusal], None, used)
    notes = corrections.notes(texts.language())
    try:
        progress = RunProgress(state.CTX, used)
        output = Output(activity, attachments, state.SETTINGS.limits)
        token = CURRENT.set(progress)
        watcher = state.CTX.kernel_spawn_task_non_atomic(progress.watch, name='safe_shell progress')
        try:
            outcome = await shell.run_line(line, requested | baseline, rules, place, output=output,
                                           feed_attachments_dir=directories[1] if len(directories) > 1 else None)
        finally:
            output.close()
            progress.closed = True
            watcher.cancel()
            CURRENT.reset(token)
    except WorkerDied as error:
        _report_worker_died(used, error)
        return _answer([texts.variant('worker_died'), *notes], None, used)
    _report_failures(outcome)
    parts = _output_parts(outcome)
    automatic = sorted((set(outcome.executed) & baseline) - requested)
    if outcome.ok and outcome.code == 0 and automatic:
        parts.append(', '.join(automatic) + ' — ' + texts.variant('baseline_used'))
    parts.extend(notes)
    parts.append(texts.text('exit_code', code=outcome.code))
    return _answer(parts, outcome.code, used)


TOOLS = ((build_descriptor, run_shell_command),)
