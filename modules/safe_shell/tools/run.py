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
from modules.safe_shell import shell, state, texts
from modules.safe_shell.lib.path_access import ParseError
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
COMMANDS_SEPARATOR = ','
TEXT_ENCODING = 'utf-8'

DESCRIPTION = {
    'ru': 'Выполнить строку в командной оболочке. Запрещено всё, кроме команд из перечня ниже, и в каждой команде '
          'запрещено всё, кроме сказанного в её описании. Вернёт вывод, диагностику и код завершения. В аргументе '
          'commands перечисли дополнительные команды. Уже включены (их можно опустить в commands): {{baseline_commands}}.\n'
          'echo без трубы или перенаправления печатает локально. echo --input 1 берёт первое выбранное вложение. '
          'Для передачи результата включи publish_result в commands, если он разрешён. '
          'Доступные команды ({{command_count}}):\n{{commands}}\n'
          '{{#lod}} Правила синтаксиса: {{syntax_notes}}{{#or}} {{syntax_notes}}{{#or}}{{/lod}}\n'
          'Читай вложения вызвавшего агента из /mnt/attachments_in_feed_as_files/<id агента>/. '
          '"$FEED_ATTACHMENTS_DIR" — папка вложений запуска только для чтения. Передавай данные по трубе в '
          'publish_result --name report.txt, готовый файл через publish_result --file PATH. Для черновиков '
          'создай отдельную разрешённую подпапку temp/<задача>/ в рабочей папке. Убери за собой. '
          '{{#if system_font_dir}}Шрифты в {{system_font_dir}} можно читать без декларации пути.{{/if}} Пути пиши прямой чертой (C:/data/x.txt) или в кавычках.',
    'en': 'Run a line in a command shell. Everything is forbidden except the commands listed below, and in each command '
          'everything is forbidden except what its description says. Returns the output, the diagnostics and the exit '
          'code. Use commands for additional commands. Already enabled (omit these from commands): {{baseline_commands}}.\n'
          'Omit paths for permitted working-folder access when enabled. To select specific paths, use e.g. FLUX3_Klein r; FLUX3_Klein/jpg_512 rw. '
          'If a file is unavailable, check the name, declared access and command location. '
          'Plain echo previews locally. echo --input 1 copies the first selected input without a newline. '
          'If allowed, list publish_result in commands to share results. Use publish_result --file report.zip '
          'or pipe bytes to publish_result --name report.zip. '
          'Available commands ({{command_count}}):\n{{commands}}\n'
          '{{#lod}} Syntax rules: {{syntax_notes}}{{#or}} {{syntax_notes}}{{#or}}{{/lod}}\n'
          'Read the calling agent’s attachments under /mnt/attachments_in_feed_as_files/<agent id>/. '
          '"$FEED_ATTACHMENTS_DIR" is the read-only directory of this call. For scratch files, use a fresh '
          'permitted temp/<job>/ under the working folder. Clean up only your own temporary files. '
          '{{#if system_font_dir}}System fonts in {{system_font_dir}} are available for reading without a paths entry. {{/if}}Use forward slashes for paths (C:/data/x.txt) or quote them.',
}


def _argument(name, ru, en, *, optional=False):
    return ToolArgument(name, 'text', {'ru': ru, 'en': en}, optional=optional)


ARGUMENTS = (
    _argument('line', 'строка оболочки, можно многострочную', 'the shell line, possibly multi-line'),
    _argument('commands', 'дополнительные команды через запятую; базовые команды уже включены',
              'additional command names separated by commas; configured baseline commands are already enabled', optional=True),
    _argument('paths', 'Декларации от рабочей папки: путь и режим r, w или rw. Разделяй записи переводом строки, '
              'запятой или точкой с запятой после режима. Пример: project r; project/out rw. '
              'Для буквального имени: "shots r, final" r. Кавычку внутри удвой.',
              'Omit paths to use permitted working-folder access when enabled. System fonts are read-only and available automatically when enabled. '
              'Disk paths may be relative or absolute. End each entry with r, w or rw. '
              'Separate entries with newlines, commas or semicolons after the mode: project r; project/out rw. '
              'For a literal name use "shots r, final" r. Double a quote inside a quoted name. '
              'Quote operands with spaces separately in the shell line. Its starting directory can differ.', optional=True),
    _argument('context', 'зачем — что хотим узнать (для сжатия больших ответов)',
              'why — what we want to learn (used to compress large answers)', optional=True),
    ToolArgument('attachments', 'chunks', {
        'ru': 'От 1 до 16 выбранных входов в порядке --input 1, --input 2 и далее.',
        'en': 'Select 1–16 text or binary inputs in order. Use --input 1 for the first, --input 2 for the second.',
    }, optional=True),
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
    try:
        rules, place = shell.rules_for(paths, directories)
    except (ParseError, DeclarationError) as error:
        return _answer([texts.text('paths_rejected', reason=error.message(texts.language()))], None, used)
    except shell.FontWriteError as error:
        return _answer([texts.text('paths_rejected', reason=str(error))], None, used)
    except shell.PathsError:
        refusal = texts.text('path_rules_rejected')
        return _answer([refusal], None, used)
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
        return _answer([texts.variant('worker_died')], None, used)
    _report_failures(outcome)
    parts = _output_parts(outcome)
    automatic = sorted((set(outcome.executed) & baseline) - requested)
    if outcome.ok and outcome.code == 0 and automatic:
        parts.append(', '.join(automatic) + ' — ' + texts.variant('baseline_used'))
    parts.append(texts.text('exit_code', code=outcome.code))
    return _answer(parts, outcome.code, used)


TOOLS = ((build_descriptor, run_shell_command),)
