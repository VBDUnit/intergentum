# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сводка смоук-прогона (арх §II.5; ТЗ `TZ_module_smoke` §9) — чистые функции: исход по фактам и текст сводки на
языке системы. Тот же текст — `summary.md` в папке прогона и ответ тула."""
import dataclasses

PASSED = 'passed'
FAILED = 'failed'
TIMED_OUT = 'timed_out'
SCENARIO_ERROR = 'scenario_error'
CANCELLED = 'cancelled'
#: Поля строки журнала старта: время | источник | уровень | код | текст.
BOOTLOG_SEPARATOR = ' | '
LOUD = frozenset(('WARNING', 'ERROR', 'CRITICAL'))
#: Весь разговор — файлом в папке прогона: стартовая лента корня (права, проза роли) — десятки килобайт, сводке и
#: ответу агенту они ни к чему.
CONVERSATION = 'conversation.md'

WORDS = {
    'ru': {PASSED: 'прошёл', FAILED: 'не прошёл', TIMED_OUT: 'не дождались', SCENARIO_ERROR: 'ошибка сценария',
           CANCELLED: 'прерван', 'title': 'Смоук-прогон', 'outcome': 'Итог', 'exit': 'код выхода копии',
           'no_exit': 'копия не вышла сама', 'seconds': 'длительность, с', 'reason': 'Причина',
           'conversation': 'Разговор', 'human': 'человек', 'system': 'система', 'files': 'Файлы рабочей папки в конце',
           'none': '(нет)', 'warnings': 'Предупреждения загрузки ядра', 'expect': 'Ожидания', 'done': 'выполнено',
           'not_done': 'не выполнено', 'file': 'файл', 'phrase': 'фраза в последней строке системы',
           'stderr': 'Хвост stderr копии', 'paths': 'Пути', 'folder': 'папка прогона',
           'trace': 'трасса', 'cut': '… (обрезано)', 'more': '… и ещё',
           'omitted': 'строк системы без ответа человека (стартовая лента и прочее) — в conversation.md:',
           'whole': 'весь разговор', 'disk': 'Место на диске',
           'disk_line': 'новый прогон занимает {run} МБ; все прогоны в {where} вместе — {all} МБ'},
    'en': {PASSED: 'passed', FAILED: 'failed', TIMED_OUT: 'timed out', SCENARIO_ERROR: 'scenario error',
           CANCELLED: 'cancelled', 'title': 'Smoke run', 'outcome': 'Outcome', 'exit': 'exit code of the copy',
           'no_exit': 'the copy did not exit by itself', 'seconds': 'duration, s', 'reason': 'Reason',
           'conversation': 'Conversation', 'human': 'human', 'system': 'system',
           'files': 'Working folder files at the end', 'none': '(none)', 'warnings': 'Kernel boot warnings',
           'expect': 'Expectations', 'done': 'met', 'not_done': 'not met', 'file': 'file',
           'phrase': 'phrase in the last system line', 'stderr': 'Tail of the copy stderr', 'paths': 'Paths',
           'folder': 'run folder', 'trace': 'trace', 'cut': '… (cut)', 'more': '… and more',
           'omitted': 'system lines the human did not answer (the start feed and the like) are in conversation.md:',
           'whole': 'the whole conversation', 'disk': 'Disk space',
           'disk_line': 'the new run takes {run} MB; all runs in {where} together take {all} MB'},
}


@dataclasses.dataclass
class Facts:
    """Что известно о прогоне к концу."""
    scenario_title: str
    folder: str
    trace: str
    outcome: str = PASSED
    reason: str = ''
    exit_code: int | None = None
    seconds: float = 0.0
    turns: list = dataclasses.field(default_factory=list)
    #: Номера реплик разговора, которые идут в сводку (прочее — в `conversation.md`): реплики человека, строки
    #: системы, на которые человек ответил, и последняя строка системы.
    shown: frozenset = frozenset()
    files: tuple = ()
    warnings: tuple = ()
    expectations: tuple = ()
    stderr: str = ''
    #: Место на диске: папка этого прогона и все папки прогонов вместе (решение владельца 05.11: чтобы агент видел,
    #: что прогоны копятся).
    run_bytes: int = 0
    all_bytes: int = 0
    runs_dir: str = ''


def bootlog_warnings(text, limit):
    """Строки журнала старта уровня WARNING и выше (поле «уровень» — третье), не больше `limit`."""
    out = []
    for line in text.splitlines():
        fields = line.split(BOOTLOG_SEPARATOR)
        if len(fields) >= 5 and fields[2].strip() in LOUD:
            out.append(line)
            if len(out) >= limit:
                break
    return tuple(out)


def expectations(scenario, present_files, last_system_line):
    """Ожидания сценария → кортеж `(вид, что, выполнено)`; вид — `file` или `phrase`."""
    out = [('file', path, path in present_files) for path in scenario.expect_files]
    if scenario.expect_phrase is not None:
        out.append(('phrase', scenario.expect_phrase,
                    last_system_line is not None and scenario.expect_phrase in last_system_line))
    return tuple(out)


def outcome_of(exit_code, checks):
    """Исход прогона, который дошёл до конца разговора: код выхода и ожидания."""
    return PASSED if exit_code == 0 and all(done for _kind, _what, done in checks) else FAILED


def _megabytes(size):
    return f'{size / 1048576:.1f}'


def _short(text, limit, words):
    return text if len(text) <= limit else text[:limit] + words['cut']


def shown(turns, answered):
    """Какие реплики идут в сводку: все реплики человека, строки системы с номерами из `answered` (на них человек
    ответил) и последняя строка системы."""
    out = {index for index, (speaker, _text) in enumerate(turns) if speaker == 'human'} | set(answered)
    last = next((index for index in range(len(turns) - 1, -1, -1) if turns[index][0] == 'system'), None)
    if last is not None:
        out.add(last)
    return frozenset(out)


def conversation_text(turns, language):
    words = WORDS.get(language, WORDS['en'])
    return ''.join(f'## {words[speaker]}\n\n{text}\n\n' for speaker, text in turns)


def render(facts, language, line_chars):
    words = WORDS.get(language, WORDS['en'])
    lines = [f'# {words["title"]}: {facts.scenario_title}', '',
             f'**{words["outcome"]}:** {words[facts.outcome]}']
    exit_text = words['no_exit'] if facts.exit_code is None else f'{words["exit"]} {facts.exit_code}'
    lines.append(f'{exit_text}; {words["seconds"]} {facts.seconds:.1f}')
    if facts.reason:
        lines += ['', f'**{words["reason"]}:** {facts.reason}']
    lines += ['', f'## {words["conversation"]}']
    for index, (speaker, text) in enumerate(facts.turns):
        if index in facts.shown:
            lines.append(f'- **{words[speaker]}:** {_short(text, line_chars, words)}')
    omitted = len(facts.turns) - len(facts.shown)
    if omitted:
        lines.append(f'- {words["omitted"]} {omitted}')
    if not facts.turns:
        lines.append(words['none'])
    lines += ['', f'## {words["files"]}']
    lines += [f'- `{path}` — {size}' for path, size in facts.files] or [words['none']]
    if facts.expectations:
        lines += ['', f'## {words["expect"]}']
        lines += [f'- {words[kind]} «{what}»: {words["done"] if done else words["not_done"]}'
                  for kind, what, done in facts.expectations]
    lines += ['', f'## {words["warnings"]}']
    lines += [f'- {line}' for line in facts.warnings] or [words['none']]
    if facts.stderr and facts.exit_code not in (0, None):
        lines += ['', f'## {words["stderr"]}', '```', facts.stderr, '```']
    lines += ['', f'## {words["paths"]}', f'- {words["folder"]}: `{facts.folder}`', f'- {words["trace"]}: `{facts.trace}`',
              f'- {words["whole"]}: `{facts.folder}/{CONVERSATION}`']
    if facts.runs_dir:
        lines += ['', f'## {words["disk"]}',
                  words['disk_line'].format(run=_megabytes(facts.run_bytes), all=_megabytes(facts.all_bytes),
                                            where=f'`{facts.runs_dir}`')]
    return '\n'.join(lines) + '\n'
