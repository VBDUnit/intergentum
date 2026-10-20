# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тул `run_shell_command_unsandboxed` (арх §7): выполнить команду настоящей системной оболочки в отдельном процессе.

Самый опасный тул системы: команда может сделать с машиной что угодно. Поэтому `only_direct_resolution` (слабым правом
и наследованием не получить), метки потоков `external_code` + `filesystem` в обе стороны (команда — чужой код, плюс
модуль читает файл для проверки хеша), а сужают его роли утверждениями над строкой (`assertions/command_shape.py`).

Описание собирается **статически в `init`** (`build_descriptor`): платформа и перечень найденных оболочек не меняются
за жизнь процесса, подстановок в описании нет (отступление от арх §8в — вопрос в отчёте захода). Аргумент `shell`
появляется, только если оболочек больше одной. При заданном `file_hash` аргумент `command` целиком — путь к скрипту:
хеш файла проверяется до запуска, скрипт запускается этой оболочкой, аргументы ему не передаются (вердикт 20.10)."""
import os

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.notifications import SEVERITY_ERROR, SEVERITY_INFO, SEVERITY_WARNING
from kernel.tools import ToolArgument
from modules.shell_commands import environment, launch, state, texts

NAME = 'run_shell_command_unsandboxed'
GROUP = 'executable'
MODULE = 'shell_commands'
MARKS = ('external_code', 'filesystem')
META = (('only_direct_resolution', True), ('auto_export_mark', MARKS), ('auto_import_mark', MARKS))
IMPORT_KEY = 'import'
EXIT_CODE_KEY = 'shell_commands.exit_code'
SHELL_KEY = 'shell_commands.shell'
WORKING_DIR_VARIABLE = 'working_dir'


def _argument(name, ru, en, *, optional=False):
    return ToolArgument(name, 'text', {'ru': ru, 'en': en}, optional=optional)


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
          f'это самый прямой доступ к машине.{wsl_ru} Вложения ленты (/mnt/feed, /mnt/temp, /mnt/results) этому '
          f'процессу НЕ видны — чтобы отдать вложение команде, сначала запиши его файлом (write_binary_file) и передай '
          f'путь.\n{{{{#lod}}}}{choices_ru} Рабочий каталог — аргумент working_directory (по умолчанию рабочая папка). '
          f'Можно передать file_hash: тогда command — путь к скрипту, он проверяется по хешу и запускается.'
          f'{{{{#or}}}}{choices_ru}{{{{#or}}}}{{{{/lod}}}}')
    en = (f'Run a command of a real system shell (OS: {env.system}; default {env.default}) in a separate process and '
          f'return the output, the diagnostics and the exit code. The command runs with the agent system\'s rights — '
          f'the most direct access to the machine.{wsl_en} Message attachments (/mnt/feed, /mnt/temp, /mnt/results) are '
          f'NOT visible to this process — to give an attachment to a command, first write it to a file '
          f'(write_binary_file) and pass the path.\n{{{{#lod}}}}{choices_en} The working directory is the '
          f'working_directory argument (the working folder by default). You may pass file_hash: then command is a path '
          f'to a script, it is checked by hash and launched.{{{{#or}}}}{choices_en}{{{{#or}}}}{{{{/lod}}}}')
    return {'ru': ru, 'en': en}


def build_descriptor():
    env = state.ENVIRONMENT
    arguments = [_argument('command', 'строка команды оболочки (или путь к скрипту, если задан file_hash)',
                           'the shell command line (or a path to a script if file_hash is given)')]
    if len(env.shells) > 1:
        arguments.append(_argument('shell', f'какой оболочкой: одно из {", ".join(env.names())}; по умолчанию {env.default}',
                                   f'which shell: one of {", ".join(env.names())}; default {env.default}', optional=True))
    arguments.append(_argument('working_directory', 'рабочий каталог команды; по умолчанию рабочая папка',
                               'the working directory of the command; the working folder by default', optional=True))
    arguments.append(_argument('file_hash', 'хеш файла-скрипта: сверить до запуска; command тогда — путь к скрипту',
                               'hash of the script file: verify before launch; command is then a path to the script',
                               optional=True))
    arguments.append(_argument('context', 'зачем — что хотим узнать (для сжатия больших ответов)',
                               'why — what we want to learn (used to compress large answers)', optional=True))
    return dict(name=NAME, description=_description(env), arguments=tuple(arguments), group=GROUP, external=True,
                meta=META, required=True, default_timeout=state.SETTINGS.limits.tool_timeout_sec)


def _answer(parts, code, shell_kind):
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
    base = base if (found and isinstance(base, str) and base.startswith('/')) else None
    if working_directory:
        if os.path.isabs(working_directory):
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


def _build_answer(execution, shell, command):
    marker = texts.text('output_truncated', limit=state.SETTINGS.limits.max_output_chars)
    out_text, out_cut = execution.out.render(marker)
    err_text, err_cut = execution.err.render(marker)
    parts = []
    if out_text:
        parts.append(out_text)
    if err_text:
        parts.append(texts.text('stderr_block', text=err_text))
    if out_cut or err_cut:
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'shell_commands.output_truncated',
                                       {'limit': state.SETTINGS.limits.max_output_chars})
    code = execution.code
    parts.append(texts.text('exit_code', code=code))
    if execution.natural_exit and code is not None and code < 0:
        # завершился сигналом ОС сам (не снят нами) — падение процесса оболочки (арх §14а)
        state.CTX.kernel_notify_atomic(SEVERITY_ERROR, 'shell_commands.process_crashed',
                                       {'command': command, 'code': code})
    elif code:
        state.CTX.kernel_notify_atomic(SEVERITY_INFO, 'shell_commands.nonzero_exit', {'command': command, 'code': code})
    return _answer(parts, code, shell.kind)


async def run_shell_command_unsandboxed(command, shell=None, working_directory=None, file_hash=None, context=None):
    ctx = state.CTX
    env = state.ENVIRONMENT
    activity_id = ctx.kernel_get_current_activity_atomic().id
    chosen = env.shell(shell) if shell else env.default_shell()
    if chosen is None:
        return _answer([texts.text('no_shell', shell=shell, available=', '.join(env.names()))], None, shell)
    if file_hash:
        path = command.strip()
        refusal = await _check_hash(ctx, path, file_hash)
        if refusal is not None:
            return _answer([refusal], None, chosen.kind)
        argv = chosen.argv_for_file(path)
    else:
        argv = chosen.argv_for_command(command)
    execution = launch.Execution(ctx, activity_id, argv, _resolve_cwd(working_directory),
                                 launch.locale_encoding(ctx), state.SETTINGS.limits.max_output_chars)
    async with state.GATE.held(state.alive):
        try:
            if not await execution.start():
                ctx.kernel_notify_atomic(SEVERITY_ERROR, 'shell_commands.process_crashed',
                                         {'command': command, 'reason': execution.launch_error})
                return _answer([texts.text('launch_failed', reason=execution.launch_error)], None, chosen.kind)
            await execution.wait()
        finally:
            await execution.terminate()
    return _build_answer(execution, chosen, command)


TOOLS = ((build_descriptor, run_shell_command_unsandboxed),)
