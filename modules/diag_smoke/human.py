# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""«Человек» смоук-прогона (арх §II.3; ТЗ `TZ_module_smoke` §7): вторая точка входа того же скрипта сценария —
`human(conversation)` — исполняется у запускающей системы эффектором TyphonLight `processor_any_typhon_code` по
обязательной процедуре (эффектор есть → вызов), тем же путём, что ход агента у сценарного провайдера в копии.

Разговор — текст блоками `human:` / `system:` по порядку; пустой разговор — `""`. Ответ скрипта: строка в одну
строку — реплика в stdin копии; `WAIT` — ждать следующей строки системы; `CLOSE` — закрыть разговор (EOF). Иное
(пусто, несколько строк, несколько значений) и любой сбой скрипта — `ScenarioError`: конец прогона «ошибка
сценария»."""
from kernel.entities.chunks import TextChunk
from modules.diag_smoke.scenario import ScenarioError

EFFECTOR = 'processor_any_typhon_code'
ENTRY = '\n\nhuman(value)\n'
SPEAKER_HUMAN = 'human'
SPEAKER_SYSTEM = 'system'
WAIT = 'WAIT'
CLOSE = 'CLOSE'


def conversation(turns):
    """Пары «кто, текст» по порядку → текст разговора для скрипта."""
    return ''.join(f'{speaker}:\n{text}\n\n' for speaker, text in turns)


def reply_of(result):
    """Результат эффектора → реплика, `WAIT` или `CLOSE`; иное — `ScenarioError`."""
    chunks = result if isinstance(result, (list, tuple)) else (result,)
    texts = [chunk.text for chunk in chunks if isinstance(chunk, TextChunk)]
    if len(texts) != 1 or len(texts) != len(chunks):
        raise ScenarioError(f'human() must return one string, got {len(chunks)} value(s)')
    text = texts[0]
    if not text.strip():
        raise ScenarioError('human() returned an empty string: return a line, WAIT or CLOSE')
    if '\n' in text or '\r' in text:
        raise ScenarioError('human() returned several lines: a line of the human is one line')
    return text


async def ask_async(ctx, source, turns):
    """Спросить скрипт, что ответит человек."""
    if not ctx.kernel_effector_exists_atomic(EFFECTOR):
        raise ScenarioError(f'there is no effector {EFFECTOR}: the TyphonLight module is not loaded in this system')
    effector = ctx.kernel_get_effector_atomic(EFFECTOR)
    try:
        result = await effector.invoke_async(TextChunk(conversation(turns)), {'code': source + ENTRY})
    # Граница чужого кода: ядро на своей границе эффектора уже доложило `effector_error` и отдаёт исключение тела как
    # есть; класс ошибки TyphonLight — его модуля (смоуку закрыт). Любой сбой скрипта — «ошибка сценария» (арх §II.3).
    except Exception as error:
        raise ScenarioError(f'human() failed: {type(error).__name__}: {error}') from None
    return reply_of(result)
