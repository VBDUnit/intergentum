# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тул `run_shell_command_full` (арх §7): выполнить команду настоящей системной оболочки в отдельном процессе.

Самый опасный тул системы: команда может сделать с машиной что угодно. Поэтому `only_direct_resolution` (слабым правом
и наследованием не получить), метки потоков `external_code` + `filesystem` в обе стороны (команда — чужой код, плюс
модуль читает файл для проверки хеша), а сужают его роли утверждениями над строкой (`assertions/command_shape.py`).

Описание собирается **статически в `init`** (`build_descriptor`): платформа и перечень найденных оболочек не меняются
за жизнь процесса, подстановок в описании нет (отступление от арх §8в — вопрос в отчёте захода). Аргумент `shell`
появляется, только если оболочек больше одной. При заданном `file_hash` аргумент `command` целиком — путь к скрипту:
хеш файла проверяется до запуска, скрипт запускается этой оболочкой, аргументы ему не передаются (вердикт 20.10).

Исполнение и ответ (`execute`) — общие с тулом `run_process` (`tools/process.py`): тот же запуск в группе, вход
(`stdin`), семафор числа процессов, таймаут, потолки и метки вывода; тулы различаются только тем, как собран argv.
Вывод в ответе — меченными чанками (письмо сессии графов 02.11, решение владельца): stdout — текстовый чанк с
глобальной метой `script_output = "stdout"`, stderr — `"stderr"`; заголовок потока ошибок, пометка обрезки и код
завершения — своими чанками без метки; обрезан потолком — метка на голове и хвосте, пометка между ними; нет вывода —
нет чанка."""
import os

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.notifications import SEVERITY_ERROR, SEVERITY_INFO, SEVERITY_WARNING
from kernel.tools import ToolArgument
from modules.shell_commands import environment, launch, state, texts

NAME = 'run_shell_command_full'
GROUP = 'executable'
MODULE = 'shell_commands'
MARKS = ('external_code', 'filesystem')
META = (('only_direct_resolution', True), ('auto_export_mark', MARKS), ('auto_import_mark', MARKS),
        ('roles.conditional_optional_arguments', ('shell',)))
IMPORT_KEY = 'import'
EXIT_CODE_KEY = 'shell_commands.exit_code'
SHELL_KEY = 'shell_commands.shell'
WORKING_DIR_VARIABLE = 'working_dir'
#: Глобальный ключ меты чанка «это ровно вывод программы» (без префикса модуля: ставят все модули исполнения кода,
#: читают узлы графов; строку в реестр 120 вносит сессия графов — письмо 02.11).
SCRIPT_OUTPUT_KEY = 'script_output'
STDOUT = 'stdout'
STDERR = 'stderr'


def argument(name, ru, en, *, optional=False):
    return ToolArgument(name, 'text', {'ru': ru, 'en': en}, optional=optional)


#: Аргументы, общие с `run_process`: одинаковые слова в обоих описаниях (узлы графов берут их слово в слово).
STDIN_ARGUMENT = argument('stdin', 'текст на вход процессу; после него вход закрывается (нет — вход закрыт сразу)',
                          'text for the process input; the input is closed after it (none — closed at once)',
                          optional=True)
WORKING_DIRECTORY_ARGUMENT = argument('working_directory', 'рабочий каталог; по умолчанию рабочая папка',
                                      'the working directory; the working folder by default', optional=True)
CONTEXT_ARGUMENT = argument('context', 'зачем — что хотим узнать (для сжатия больших ответов)',
                            'why — what we want to learn (used to compress large answers)', optional=True)


def _description(env):
    """Статическое описание для LLM: платформа, оболочка по умолчанию, перечень (если их больше одной), WSL-оговорка
    вне блоков детализации (самая дорогая ошибка), напоминание про вложения ленты."""
    multi = len(env.shells) > 1
    wsl_ru = (' Внимание: bash идёт через WSL — у него линуксовые пути (/mnt/c/…), виндовые пути не сработают.'
              if env.wsl_present else '')
    wsl_en = (' Note: bash goes through WSL — its paths are Linux ones (/mnt/c/…), Windows paths will not work.'
              if env.wsl_present else '')
    choices_ru = (f' Доступные оболочки: {", ".join(env.names())} — выбрать аргументом shell.' if multi else '')
    choices_en = (f' Available shells: {", ".join(env.names())} — choose with the shell argument.' if multi else '')
    ru = (f'Выполнить команду настоящей системной оболочки (ОС: {env.system}; по умолчанию {env.default}) в отдельном '
          f'процессе и вернуть вывод, диагностику и код завершения. Команда исполняется с правами агентной системы — '
          f'это самый прямой доступ к машине.{wsl_ru} Вложения ленты (/mnt/attachments_in_feed_as_files) этому '
          f'процессу НЕ видны — чтобы отдать вложение команде, сначала запиши его файлом (write_binary_file) и передай '
          f'путь.\n{{{{#lod}}}}{choices_ru} Рабочий каталог — аргумент working_directory (по умолчанию рабочая папка). '
          f'Текст аргумента stdin уходит команде на вход, затем вход закрывается; без него вход закрыт сразу. '
          f'Можно передать file_hash: тогда command — путь к скрипту, он проверяется по хешу и запускается.'
          f'{{{{#or}}}}{choices_ru}{{{{#or}}}}{{{{/lod}}}}')
    en = (f'Run a command of a real system shell (OS: {env.system}; default {env.default}) in a separate process and '
          f'return the output, the diagnostics and the exit code. The command runs with the agent system\'s rights — '
          f'the most direct access to the machine.{wsl_en} Message attachments (/mnt/attachments_in_feed_as_files) are '
          f'NOT visible to this process — to give an attachment to a command, first write it to a file '
          f'(write_binary_file) and pass the path.\n{{{{#lod}}}}{choices_en} The working directory is the '
          f'working_directory argument (the working folder by default). The text of the stdin argument goes to the '
          f'command\'s input, then the input is closed; without it the input is closed at once. You may pass '
          f'file_hash: then command is a path to a script, it is checked by hash and launched.{{{{#or}}}}{choices_en}{{{{#or}}}}{{{{/lod}}}}')
    return {'ru': ru, 'en': en}


def build_descriptor():
    env = state.ENVIRONMENT
    arguments = [argument('command', 'строка команды оболочки (или путь к скрипту, если задан file_hash)',
                          'the shell command line (or a path to a script if file_hash is given)')]
    if len(env.shells) > 1:
        arguments.append(argument('shell', f'какой оболочкой: одно из {", ".join(env.names())}; по умолчанию {env.default}',
                                  f'which shell: one of {", ".join(env.names())}; default {env.default}', optional=True))
    arguments.append(WORKING_DIRECTORY_ARGUMENT)
    arguments.append(STDIN_ARGUMENT)
    arguments.append(argument('file_hash', 'хеш файла-скрипта: сверить до запуска; command тогда — путь к скрипту',
                              'hash of the script file: verify before launch; command is then a path to the script',
                              optional=True))
    arguments.append(CONTEXT_ARGUMENT)
    return dict(name=NAME, description=_description(env), arguments=tuple(arguments), group=GROUP, external=True,
                meta=META, required=True, default_timeout=state.SETTINGS.limits.tool_timeout_sec)


def answer(parts, code, shell_kind):
    """Ответ тула: `import` — продукт чужого кода на всё сообщение (арх §15); код завершения и оболочка — в мете."""
    chunks = tuple(TextChunk(part) if isinstance(part, str) else part for part in parts)
    message = Message(chunks)
    message.meta.set(AREA_GLOBAL, IMPORT_KEY, MODULE)
    if code is not None:
        message.meta.set(AREA_SEMILOCAL, EXIT_CODE_KEY, code)
    if shell_kind is not None:
        message.meta.set(AREA_SEMILOCAL, SHELL_KEY, shell_kind)
    return message


def _resolve_cwd(working_directory):
    """Рабочий каталог: аргумент (абсолютный — как есть; относительный — от глобальной `working_dir`), иначе глобальная
    `working_dir`, иначе `None` — процесс наследует каталог системы (В9, мягкая зависимость от модуля файлов)."""
    found, base = state.CTX.kernel_global_try_get_atomic(WORKING_DIR_VARIABLE)
    is_absolute = state.CTX.kernel_is_absolute_path_atomic       # одно определение с ядром: `C:\\…` — абсолютный
    base = base if (found and isinstance(base, str) and is_absolute(base)) else None
    if working_directory:
        if is_absolute(working_directory):
            return working_directory
        return os.path.join(base, working_directory) if base else working_directory
    return base


async def _check_hash(ctx, path, file_hash):
    """Проверка хеша файла-скрипта до запуска (арх §II.4) → текст отказа или `None` (совпал)."""
    from kernel.acts import names as act_names
    settings = state.SETTINGS.hash
    try:
        details = (await ctx.kernel_get_act_atomic(act_names.async_twin(act_names.FS_FILE_INFO_ACT_NAME))
                   .run_async(path)).value
    except FileNotFoundError:
        return texts.text('hash_file_missing', path=path)
    if details.size > settings.max_file_bytes:
        return texts.text('hash_too_big', path=path, limit=settings.max_file_bytes)
    digest = (await ctx.kernel_get_act_atomic(act_names.async_twin(act_names.FS_BINARY_HASH_ACT_NAME))
              .run_async(path, settings.algorithm)).value
    if digest.lower() != file_hash.strip().lower():
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'shell_commands.hash_mismatch', {'path': path})
        return texts.text('hash_mismatch', path=path)
    return None


def _labelled(text, stream):
    chunk = TextChunk(text)
    chunk.meta.set(AREA_GLOBAL, SCRIPT_OUTPUT_KEY, stream)
    return chunk


def _stream_parts(accumulator, stream, marker):
    """Части ответа одного потока: меченые чанки вывода; обрезан — пометка между головой и хвостом (или после
    единственного куска / вместо вывода при нулевом потолке)."""
    pieces, cut = accumulator.pieces()
    parts = []
    for index, piece in enumerate(pieces):
        if index:
            parts.append(marker)
        parts.append(_labelled(piece, stream))
    if cut and len(pieces) < 2:
        parts.append(marker)
    return parts, cut


def _build_answer(execution, subject, shell_kind):
    marker = texts.text('output_truncated', limit=state.SETTINGS.limits.max_output_chars)
    parts, out_cut = _stream_parts(execution.out, STDOUT, marker)
    err_parts, err_cut = _stream_parts(execution.err, STDERR, marker)
    if err_parts:
        parts.append(texts.text('stderr_header'))
        parts.extend(err_parts)
    if out_cut or err_cut:
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'shell_commands.output_truncated',
                                       {'limit': state.SETTINGS.limits.max_output_chars})
    code = execution.code
    parts.append(texts.text('exit_code', code=code))
    if execution.natural_exit and code is not None and code < 0:
        # завершился сигналом ОС сам (не снят нами) — падение процесса (арх §14а)
        state.CTX.kernel_notify_atomic(SEVERITY_ERROR, 'shell_commands.process_crashed',
                                       {'command': subject, 'code': code})
    elif code:
        state.CTX.kernel_notify_atomic(SEVERITY_INFO, 'shell_commands.nonzero_exit', {'command': subject, 'code': code})
    return answer(parts, code, shell_kind)


async def execute(argv, working_directory, stdin, subject, shell_kind):
    """Исполнить готовый argv и собрать ответ — общее тело обоих тулов модуля. `subject` — что назвать в оповещениях
    (строка команды или путь программы); `shell_kind` — оболочка для меты ответа (`None` — без оболочки)."""
    ctx = state.CTX
    activity_id = ctx.kernel_get_current_activity_atomic().id
    encoding = launch.locale_encoding(ctx)
    stdin_data = None
    if stdin:
        try:
            stdin_data = stdin.encode(encoding)
        except UnicodeEncodeError as error:
            # не молча портить вход заменой символов: процесс получил бы не то, что прислали
            return answer([texts.text('stdin_not_encodable', encoding=encoding, reason=error.reason)], None, shell_kind)
    execution = launch.Execution(ctx, activity_id, argv, _resolve_cwd(working_directory), encoding,
                                 state.SETTINGS.limits.max_output_chars, stdin_data)
    async with state.GATE.held(state.alive):
        try:
            if not execution.start():
                ctx.kernel_notify_atomic(SEVERITY_ERROR, 'shell_commands.process_crashed',
                                         {'command': subject, 'reason': execution.launch_error})
                return answer([texts.text('launch_failed', reason=execution.launch_error)], None, shell_kind)
            await execution.wait()
        finally:
            await execution.terminate()
    return _build_answer(execution, subject, shell_kind)


async def run_shell_command_full(command, shell=None, working_directory=None, stdin=None, file_hash=None,
                                 context=None):
    ctx = state.CTX
    env = state.ENVIRONMENT
    chosen = env.shell(shell) if shell else env.default_shell()
    if chosen is None:
        return answer([texts.text('no_shell', shell=shell, available=', '.join(env.names()))], None, shell)
    if file_hash:
        path = command.strip()
        refusal = await _check_hash(ctx, path, file_hash)
        if refusal is not None:
            return answer([refusal], None, chosen.kind)
        argv = chosen.argv_for_file(path)
    else:
        argv = chosen.argv_for_command(command)
    return await execute(argv, working_directory, stdin, command, chosen.kind)


TOOLS = ((build_descriptor, run_shell_command_full),)
