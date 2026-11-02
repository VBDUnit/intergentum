# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тул `run_process`: запустить программу напрямую, без оболочки (письмо сессии графов 02.11).

Зачем отдельный тул: чужой текст (параметры из письма узла графа) в строку оболочки безопасно не вклеить —
экранирование у bash, cmd и PowerShell своё, у `cmd.exe` надёжного нет вовсе. Здесь строку не разбирает никто: список
`[path, *arguments]` уходит прямо в акт `proc.spawn`; на Windows командную строку из списка по правилам
`CreateProcess` собирает акт ядра — своего экранирования у модуля нет и быть не должно.

`arguments` — по одному на строку, строка целиком — один аргумент как есть (`process_arguments.split`, та же функция
у утверждений ролей). Всё остальное — флаги, метки потоков, группа, ответ с метками вывода, вход `stdin`, таймаут,
снятие группы процессов, семафор и потолки — общее с `run_shell_command_full` (`run.execute`, `run.META`, …): тулы
различаются только сборкой argv. Восстановление после снимка — тот же обрыв (`snapshot.py`)."""
from modules.shell_commands import process_arguments, state, texts
from modules.shell_commands.tools import run

NAME = 'run_process'
#: Нулевой символ ОС в аргументе процесса не передаёт (акт отказал бы ошибкой значения) — внятный отказ заранее.
NUL = '\x00'


def _description():
    ru = ('Запустить программу напрямую, БЕЗ оболочки, в отдельном процессе и вернуть вывод, диагностику и код '
          'завершения. path — сама программа (исполняемый файл, bat, скрипт с shebang — то, что ОС запускает сама), '
          'а не строка оболочки: конвейеры, перенаправления, переменные и маски здесь не работают. Аргументы — '
          'по одному на строку: строка целиком — один аргумент как есть, пробелы и кавычки внутри — его часть, '
          'ничего не экранируется и не раскрывается. Программа исполняется с правами агентной системы. Вложения ленты '
          '(/mnt/feed, /mnt/temp, /mnt/results) этому процессу НЕ видны — чтобы отдать вложение программе, сначала '
          'запиши его файлом (write_binary_file) и передай путь.\n{{#lod}} Рабочий каталог — аргумент '
          'working_directory (по умолчанию рабочая папка). Текст аргумента stdin уходит программе на вход, затем вход '
          'закрывается; без него вход закрыт сразу.{{#or}}{{#or}}{{/lod}}')
    en = ('Run a program directly, WITHOUT a shell, in a separate process and return the output, the diagnostics and '
          'the exit code. path is the program itself (an executable, a bat file, a script with a shebang — what the OS '
          'launches by itself), not a shell line: pipelines, redirections, variables and wildcards do not work here. '
          'Arguments go one per line: a whole line is one argument as is, spaces and quotes inside are part of it, '
          'nothing is escaped or expanded. The program runs with the agent system\'s rights. Message attachments '
          '(/mnt/feed, /mnt/temp, /mnt/results) are NOT visible to this process — to give an attachment to the '
          'program, first write it to a file (write_binary_file) and pass the path.\n{{#lod}} The working directory '
          'is the working_directory argument (the working folder by default). The text of the stdin argument goes to '
          'the program\'s input, then the input is closed; without it the input is closed at once.'
          '{{#or}}{{#or}}{{/lod}}')
    return {'ru': ru, 'en': en}


def build_descriptor():
    arguments = (
        run.argument('path', 'путь к программе (сама программа, не строка оболочки)',
                     'the path to the program (the program itself, not a shell line)'),
        run.argument('arguments', 'аргументы программы, по одному на строку; строка целиком — один аргумент как есть',
                     'the program arguments, one per line; a whole line is one argument as is', optional=True),
        run.STDIN_ARGUMENT,
        run.WORKING_DIRECTORY_ARGUMENT,
        run.CONTEXT_ARGUMENT,
    )
    return dict(name=NAME, description=_description(), arguments=arguments, group=run.GROUP, external=True,
                meta=run.META, required=True, default_timeout=state.SETTINGS.limits.tool_timeout_sec)


async def run_process(path, arguments=None, stdin=None, working_directory=None, context=None):
    program = path.strip()      # края пути — не часть имени программы (перенос строки после пути от модели)
    if not program:
        return run.answer([texts.text('no_program')], None, None)
    argv = [program, *process_arguments.split(arguments)]
    if any(NUL in item for item in argv):
        return run.answer([texts.text('nul_in_argument')], None, None)
    return await run.execute(argv, working_directory, stdin, program, None)


TOOLS = ((build_descriptor, run_process),)
