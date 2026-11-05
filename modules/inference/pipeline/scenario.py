# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ход сценарного провайдера (арх §8.3, канон v26.178): текст запроса → скрипт TyphonLight → текст реплики.

Скрипт — файл сценария, путь — `extra.script` провайдера; читается при каждом ходе (актом файлов: правка сценария видна
сразу). Исполняет его эффектор-обработчик TyphonLight `processor_any_typhon_code` (код публичной функцией TyphonLight не
исполняется — арх TyphonLight §8; эффектор — законная дверь) по обязательной процедуре: эффектор есть → вызов. В код
дописывается точка входа агента — `agent(value)`, где `value` — текст запроса; результат — значение последнего
выражения. Детерминизм и песочница — свойства TyphonLight.

Ошибка (нет пути, нет файла, нет эффектора, исключение или обрыв защитой) — не молчание: реплика
`SCENARIO_ERROR: <причина>` и WARNING `inference.scenario_script_failed`."""
from kernel.acts import names as act_names
from kernel.entities.chunks import TextChunk
from kernel.notifications import SEVERITY_WARNING

EFFECTOR = 'processor_any_typhon_code'
ENTRY = '\n\nagent(value)\n'
MARKER = 'SCENARIO_ERROR: '
FAILED = 'inference.scenario_script_failed'
_READ = act_names.async_twin(act_names.FS_FILE_READ_ACT_NAME)


class ScenarioError(Exception):
    """Скрипт сценария не дал реплику; причина — словами."""


async def _script(ctx, provider):
    path = (provider.extra or {}).get('script')
    if not isinstance(path, str) or not path:
        raise ScenarioError(f'the provider «{provider.name}» has no extra.script — the path of the scenario script')
    try:
        data = (await ctx.kernel_get_act_atomic(_READ).run_async(path)).value
    except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
        raise ScenarioError(f'there is no scenario script {path}') from None
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        raise ScenarioError(f'the scenario script {path} is not UTF-8 text') from None


def _text_of(result):
    chunks = result if isinstance(result, (list, tuple)) else (result,)
    return ''.join(chunk.text for chunk in chunks if isinstance(chunk, TextChunk))


async def reply_async(ctx, agent_id, provider, request_text):
    """Реплика агента по сценарию; сбой — реплика-маркер и WARNING."""
    try:
        source = await _script(ctx, provider)
        if not ctx.kernel_effector_exists_atomic(EFFECTOR):
            raise ScenarioError(f'there is no effector {EFFECTOR}: the TyphonLight module is not loaded')
        effector = ctx.kernel_get_effector_atomic(EFFECTOR)
        try:
            result = await effector.invoke_async(TextChunk(request_text), {'code': source + ENTRY})
        # Граница чужого кода: ядро на своей границе эффектора уже доложило `effector_error` и отдаёт исключение
        # тела как есть; класс ошибки TyphonLight — его модуля (инференсу закрыт). Реакцию задаёт канон (арх §8.3):
        # любой сбой скрипта — реплика-маркер и WARNING, не падение хода.
        except Exception as error:
            raise ScenarioError(f'the scenario script failed: {type(error).__name__}: {error}') from None
        return _text_of(result)
    except ScenarioError as error:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, FAILED, {'text': f'сценарий агента {agent_id.value}: {error}',
                                                            'activity': agent_id.value, 'provider': provider.name})
        return f'{MARKER}{error}'
