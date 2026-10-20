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

NAME = 'run_shell_command'
GROUP = 'shell'
MODULE = 'safe_shell'
MARKS = ('external_code', 'filesystem')
META = (('auto_export_mark', MARKS), ('auto_import_mark', MARKS))
IMPORT_KEY = 'import'
EXIT_CODE_KEY = 'safe_shell.exit_code'
COMMANDS_USED_KEY = 'safe_shell.commands_used'
COMMANDS_SEPARATOR = ','
TEXT_ENCODING = 'utf-8'

DESCRIPTION = {
    'ru': 'Выполнить строку в безопасной оболочке: знакомые команды и конвейеры (`|`, `>`, `$(…)`, `&&`), но за каждым '
          'именем стоит своя реализация, а не системная программа, и запускать программы нельзя. Вернёт вывод, '
          'диагностику и код завершения. В аргументе commands перечисли команды, которые понадобятся.\n'
          'Доступные команды ({{command_count}}):\n{{commands}}\n'
          '{{#lod}} Отличия от привычной оболочки: {{syntax_notes}}{{#or}} {{syntax_notes}}{{#or}}{{/lod}}\n'
          'Вложения сообщений доступны как файлы: /mnt/feed — лента вызвавшего, только чтение; /mnt/temp — своя '
          'рабочая, пропадёт вместе с прогоном; /mnt/results — что положишь, вернётся вызвавшему. Это не настоящие '
          'файлы, а вложения, с которыми можно обращаться как с файлами.',
    'en': 'Run a line in a safe shell: familiar commands and pipelines (`|`, `>`, `$(…)`, `&&`), but each name is its '
          'own implementation, not a system program, and programs cannot be launched. Returns the output, the '
          'diagnostics and the exit code. List the commands you will need in the commands argument.\n'
          'Available commands ({{command_count}}):\n{{commands}}\n'
          '{{#lod}} Differences from a usual shell: {{syntax_notes}}{{#or}} {{syntax_notes}}{{#or}}{{/lod}}\n'
          'Message attachments are available as files: /mnt/feed — the caller\'s feed, read only; /mnt/temp — your own '
          'scratch space, gone with the run; /mnt/results — what you put there returns to the caller. These are not '
          'real files but attachments you can treat as files.',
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


def _output_parts(outcome):
    parts = []
    value = outcome.value or b''
    if value:
        try:
            parts.append(value.decode(TEXT_ENCODING))
        except UnicodeDecodeError:
            parts.append(texts.text('binary_output'))
            parts.append(state.CTX.kernel_create_binary_chunk_from_bytes_atomic(
                value, type_hint=outcome.hint, extension='bin'))
    if outcome.error:
        parts.append(texts.text('refused', text=outcome.error.get('text', '')))
    diagnostic = (outcome.diagnostic or b'').decode(TEXT_ENCODING, 'replace')
    if diagnostic:
        parts.append(texts.text('diagnostic', text=diagnostic))
    return parts


def _report_failures(outcome):
    """Падения команд необъявленным исключением — оператору: только род ошибки и их число, не строка и не вывод
    (Redaction арх §14а)."""
    if outcome.failures:
        kinds = sorted({trace.strip().splitlines()[-1].split(':', 1)[0] for trace in outcome.failures if trace.strip()})
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'safe_shell.command_failed',
                                       {'count': len(outcome.failures), 'kinds': kinds})


async def run_shell_command(line, commands, paths=None, context=None):
    used = inspect(line, state.HOST.limits).command_names
    try:
        rules, place = shell.rules_for(paths)
    except shell.PathsError as error:
        refusal = (texts.text('bad_paths', line=error.line) if error.line is not None
                   else texts.text('paths_rejected', reason=error.reason))
        return _answer([refusal], None, used)
    try:
        outcome = await shell.run_line(line, _allowed(commands), rules, place)
    except WorkerDied:
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'safe_shell.worker_died', {'commands': list(used)})
        return _answer([texts.variant('worker_died')], None, used)
    _report_failures(outcome)
    parts = _output_parts(outcome)
    parts.append(texts.text('exit_code', code=outcome.code))
    return _answer(parts, outcome.code, used)


TOOLS = ((build_descriptor, run_shell_command),)
