# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тул `run_smoke_scenario` (арх §7; ТЗ `TZ_module_smoke` §3): прогнать сценарий на отдельной копии системы и вернуть
сводку. Тело — шаги по порядку; части — в модулях `scenario`, `folder`, `templates`, `instance`, `human`, `summary`.

1. Сценарий: разбор `scenario.toml`, проверка `script.ty`.
2. Первая реплика человека — `human("")`: сломанный скрипт — отказ до того, как появится папка прогона.
3. Папка прогона: копии сценария, настройки и табель копии.
4. Запуск копии; разговор до конца; снос в `finally` (отмена тела на любом шаге после запуска сносит копию).
5. Сводка — `summary.md` в папке прогона и ответ тула.

Срок прогона и ожидания — секундомером ядра: пауза мира их замораживает; на паузе реплики человека не уходят
(арх §8б)."""
import os

from kernel.acts import names as act_names
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from kernel.tools import ToolArgument
from modules.diag_smoke import folder as run_folder
from modules.diag_smoke import human, schema, state, summary
from modules.diag_smoke.instance import Instance
from modules.diag_smoke.scenario import SCENARIO_FILE, ScenarioError, check_script, parse
from modules.diag_smoke.templates import INFERENCE, TemplateError

NAME = 'run_smoke_scenario'
WORKING_DIR_VARIABLE = 'working_dir'
LANGUAGE_VARIABLE = 'kernel_language'
MARK = ('external_code', 'filesystem')
META = (('auto_export_mark', MARK), ('auto_import_mark', MARK))
#: Ядерный таймаут тула — 0: у прогона свой срок (`timeout_sec` сценария), он и снимает копию (арх §7).
DEFAULT_TIMEOUT = 0
_LOCAL_TIME = act_names.LOCAL_TIME_ACT_NAME
_EXECUTABLE = act_names.EXECUTABLE_ACT_NAME


def _language(ctx):
    found, value = ctx.kernel_global_try_get_atomic(LANGUAGE_VARIABLE)
    return value if found and value in summary.WORDS else 'en'


def _stamp(ctx):
    year, month, day, hour, minute, second, *_rest = ctx.kernel_get_act_atomic(_LOCAL_TIME).run().value
    return f'{year:04d}{month:02d}{day:02d}-{hour:02d}{minute:02d}{second:02d}'


def _notify(ctx, severity, code, scenario, **payload):
    ctx.kernel_notify_atomic(severity, code, {'scenario': scenario, **payload})


async def _load(ctx, files, path):
    """Папка сценария → `(Scenario, текст скрипта)` либо `ScenarioError`."""
    if not isinstance(path, str) or not ctx.kernel_is_absolute_path_atomic(path):
        raise ScenarioError(f'the scenario must be an absolute path of a scenario folder, got {path!r}')
    path = ctx.kernel_sanitize_path_atomic(path).rstrip(os.sep) or os.sep
    try:
        data = await files.read(os.path.join(path, SCENARIO_FILE))
    except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
        raise ScenarioError(f'there is no {SCENARIO_FILE} in {path}') from None
    scenario = parse(path, data, state.SETTINGS.run.default_timeout_sec)
    try:
        source = (await files.read(scenario.script_path)).decode('utf-8')
    except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
        raise ScenarioError(f'there is no script {scenario.script_path}') from None
    except UnicodeDecodeError:
        raise ScenarioError(f'the script {scenario.script_path} is not UTF-8 text') from None
    check_script(source)
    return scenario, source


def _table_source(config):
    """Табель, с которым запущена система: ключ `--modules_table` либо `modules_table.toml` рядом с папкой модулей —
    то же правило, что у запуска (`launch/main.py`)."""
    if config.modules_table_path is not None:
        return config.modules_table_path
    return os.path.join(os.path.dirname(config.modules_dir), 'modules_table.toml')


def _command(ctx, config, folder, language):
    argv = [ctx.kernel_get_act_atomic(_EXECUTABLE).run().value, '-m', 'launch.main',
            f'--modules={config.modules_dir}', f'--settings_dir={folder.settings}',
            f'--modules_table={folder.table}', f'--bootlog={folder.bootlog}', f'--kernel_language={language}']
    if config.kernel_table_path is not None:
        argv.append(f'--kernel_table={config.kernel_table_path}')
    if config.error_processing_path is not None:
        argv.append(f'--error_processing={config.error_processing_path}')
    return argv


async def _prepare(ctx, files, scenario, source, source_kind):
    found, base = ctx.kernel_global_try_get_atomic(WORKING_DIR_VARIABLE)
    if not found or not isinstance(base, str) or not ctx.kernel_is_absolute_path_atomic(base):
        raise ScenarioError('this system has no working folder: there is nowhere to put the run folder')
    config = ctx.kernel_get_launch_configuration_atomic()
    if config is None or config.modules_dir is None:
        raise ScenarioError('this system was started without a modules folder: the copy has nothing to load')
    user_dir = ctx.kernel_get_settings_dir_atomic()
    if source_kind == schema.SETTINGS_USER and user_dir is None:
        raise ScenarioError('this system has no user settings folder: the copy cannot take its settings')
    folder = await run_folder.create(files, os.path.join(base, state.SETTINGS.run.runs_dir), scenario.name,
                                     _stamp(ctx))
    budget = [state.SETTINGS.run.max_copy_bytes, state.SETTINGS.run.max_copy_files]
    await run_folder.copy_scenario(files, scenario, folder, budget, source)
    if source_kind == schema.SETTINGS_USER:
        await run_folder.copy_user_settings(files, user_dir, folder)
    providers = (await ctx.kernel_read_default_settings_async(INFERENCE)).get('providers', {})
    try:
        await run_folder.write_managed(files, scenario, folder, tuple(providers))
        await run_folder.write_table(files, _table_source(config), folder)
    except TemplateError as error:
        raise ScenarioError(f'the copy cannot be set up: {error}') from None
    return folder, config


async def _converse(ctx, instance, source, turns, answered, deadline):
    """Разговор до конца вывода копии → `(исход | None, причина)`; `None` — вывод кончился, исход решают код выхода и
    ожидания. В `answered` — номера строк системы, на которые человек ответил (не `WAIT`)."""
    closed = False
    while True:
        if deadline.expired:
            return summary.TIMED_OUT, ''
        lines = await instance.lines_async()
        turns.extend((human.SPEAKER_SYSTEM, line) for line in lines)
        if instance.output_ended:
            return None, ''
        if not lines or closed:
            continue
        if ctx.kernel_is_world_paused_atomic():
            await ctx.kernel_wait_world_resumed_async()
        try:
            reply = await human.ask_async(ctx, source, turns)
        except ScenarioError as error:
            return summary.SCENARIO_ERROR, str(error)
        if reply != human.WAIT:
            answered.add(len(turns) - 1)
        if reply == human.CLOSE:
            await instance.close_input_async()
            closed = True
        elif reply != human.WAIT:
            await instance.say_async(reply)
            turns.append((human.SPEAKER_HUMAN, reply))


async def run_smoke_scenario(scenario, settings=None):
    """Прогонов одновременно — не больше `[run].max_parallel` (решение владельца 05.11): лишний вызов — отказ."""
    limit = state.SETTINGS.run.max_parallel
    if not state.enter_run(limit):
        return (f'{limit} smoke runs are going on already — the limit of the smoke module ([run].max_parallel); '
                f'call again when one of them finishes')
    try:
        return await _run(scenario, settings)
    finally:
        state.leave_run()


async def _run(scenario, settings):
    ctx, config = state.CTX, state.SETTINGS
    source_kind = settings or config.run.default_settings
    files = run_folder.Files(ctx)
    language = _language(ctx)
    try:
        if source_kind not in schema.SETTINGS_SOURCES:
            raise ScenarioError(f'settings must be one of {", ".join(schema.SETTINGS_SOURCES)}, got {source_kind!r}')
        loaded, source = await _load(ctx, files, scenario)
        first = await human.ask_async(ctx, source, [])
        if first in (human.WAIT, human.CLOSE):
            raise ScenarioError('human("") must return the first line of the human — the task of the root')
        folder, launch = await _prepare(ctx, files, loaded, source, source_kind)
    except ScenarioError as error:
        _notify(ctx, SEVERITY_WARNING, 'diag_smoke.scenario_failed', scenario, reason=str(error))
        return f'{summary.WORDS[language][summary.SCENARIO_ERROR]}: {error}'
    turns = [(human.SPEAKER_HUMAN, first)]
    answered = set()
    facts = summary.Facts(loaded.title, folder.path, os.path.join(folder.workdir, run_folder.RECORDINGS))
    instance = Instance(ctx, config.summary.stderr_tail_chars)
    clock = ctx.kernel_create_stopwatch_atomic()
    try:
        await instance.start_async(_command(ctx, launch, folder, language), os.path.dirname(launch.modules_dir))
        _notify(ctx, SEVERITY_INFO, 'diag_smoke.run_started', loaded.name, folder=folder.path, pid=instance.pid)
        await instance.say_async(first)
        outcome, reason = await _converse(ctx, instance, source, turns, answered,
                                          ctx.kernel_create_stopwatch_atomic(loaded.timeout_sec))
        if outcome is None:
            facts.exit_code = await instance.wait_exit_async(config.run.eof_grace_sec)
    except OSError as error:
        outcome, reason = summary.FAILED, f'the copy failed to start or to talk: {error}'
    finally:
        if not await instance.demolish_async(config.run.eof_grace_sec, config.run.terminate_grace_sec):
            _notify(ctx, SEVERITY_WARNING, 'diag_smoke.kill_failed', loaded.name, folder=folder.path, pid=instance.pid)
    facts.exit_code = instance.code
    facts.seconds = clock.elapsed
    facts.turns = turns
    facts.shown = summary.shown(turns, answered)
    facts.stderr = instance.stderr_tail
    facts.files = await run_folder.workdir_files(files, folder.workdir, config.summary.max_files)
    present = {path for path, _size in facts.files}
    last = next((text for speaker, text in reversed(turns) if speaker == human.SPEAKER_SYSTEM), None)
    facts.expectations = summary.expectations(loaded, present, last)
    try:
        boot = (await files.read(folder.bootlog)).decode('utf-8', 'replace')
    except FileNotFoundError:
        boot = ''
    facts.warnings = summary.bootlog_warnings(boot, config.summary.max_warnings)
    facts.outcome = outcome if outcome is not None else summary.outcome_of(facts.exit_code, facts.expectations)
    facts.reason = reason
    runs = os.path.dirname(folder.path)
    facts.runs_dir, facts.run_bytes, facts.all_bytes = runs, await run_folder.size_of(files, folder.path), \
        await run_folder.size_of(files, runs)
    if facts.outcome == summary.TIMED_OUT:
        _notify(ctx, SEVERITY_WARNING, 'diag_smoke.run_timed_out', loaded.name, folder=folder.path)
    elif facts.outcome == summary.SCENARIO_ERROR:
        _notify(ctx, SEVERITY_WARNING, 'diag_smoke.scenario_failed', loaded.name, folder=folder.path, reason=reason)
    text = summary.render(facts, language, config.summary.line_chars)
    await files.write_text(folder.summary, text)
    await files.write_text(folder.at(summary.CONVERSATION), summary.conversation_text(turns, language))
    _notify(ctx, SEVERITY_INFO, 'diag_smoke.run_finished', loaded.name, folder=folder.path, outcome=facts.outcome,
            exit_code=facts.exit_code)
    return text


def _argument(name, ru, en, *, optional=False):
    return ToolArgument(name, 'text', {'ru': ru, 'en': en}, optional=optional)


TOOL = dict(
    name=NAME,
    description={
        'ru': 'Прогнать смоук-сценарий на отдельной копии системы: те же роли, навыки и права, но реплики каждому агенту '
              'и человеку даёт скрипт сценария. Возвращает короткую сводку и путь к папке прогона с трассой.',
        'en': 'Run a smoke scenario on a separate copy of the system: the same roles, skills and rights, but every '
              'agent and the human are played by the scenario script. Returns a short summary and the path to the '
              'run folder with the trace.'},
    arguments=(
        _argument('scenario', 'абсолютный путь к папке сценария (scenario.toml, script.ty, workdir/, roles/)',
                  'absolute path of the scenario folder (scenario.toml, script.ty, workdir/, roles/)'),
        _argument('settings', 'настройки копии: stock — умолчания поставки, user — настройки этого пользователя; '
                              'по умолчанию — из настроек модуля', 'settings of the copy: stock — the defaults of the '
                              'distribution, user — the settings of this user; the default comes from the module '
                              'settings', optional=True)),
    group=None, external=True, meta=META, required=False, default_timeout=DEFAULT_TIMEOUT)

TOOLS = ((TOOL, run_smoke_scenario),)
