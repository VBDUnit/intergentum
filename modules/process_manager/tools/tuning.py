# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настройка процессов (арх §7, II.6.1): `set_priority` и `set_affinity` — ветки одной функции `_tune`.

На «свои» и «любые» не разведены: поменять приоритет чужому процессу неприятно, но не разрушительно, и ограничение
«только свои» выражается утверждением над аргументом. Платформа не умеет — явный отказ: агент просил именно эту
настройку, и молчаливое «как будто получилось» построило бы его дальнейшие действия на неправде."""
from kernel.acts import names as act_names
from kernel.acts.errors import ActRefusedRuntimeError
from kernel.acts.results import PRIORITY_LEVELS
from modules.process_manager import handle, texts, tree
from modules.process_manager.tools.common import ACT_META, CONTEXT, PROCESS, argument, descriptor, reason_of, resolve

CORES_SEPARATOR = ','


def _level(value):
    level = (value or '').strip().casefold().replace('-', '_').replace(' ', '_')
    return level if level in PRIORITY_LEVELS else None


def _cores(value):
    total = tree.act(act_names.CPU_COUNT_ACT_NAME).run().value
    parts = [part.strip() for part in (value or '').split(CORES_SEPARATOR) if part.strip()]
    if not parts or not all(part.isdigit() for part in parts):
        return None, total
    cores = tuple(sorted({int(part) for part in parts}))
    return (cores if cores[-1] < total else None), total


async def _tune(process, act_name, argument_value, done_text):
    target, answer = resolve(process)
    if answer is not None:
        return answer
    try:
        outcome = await tree.act(act_names.async_twin(act_name)).run_async(target.pid, target.start_token,
                                                                          argument_value)
    except ActRefusedRuntimeError:
        return texts.text('tune_failed', reason=texts.text('platform_cannot'))      # macOS — привязки к ядрам нет
    except OSError as error:
        return texts.text('tune_failed', reason=reason_of(error))
    return done_text(handle.to_text(target)) if outcome.value else texts.variant('already_gone')


async def set_priority(process, priority, context=None):
    level = _level(priority)
    if level is None:
        return texts.text('bad_level', value=priority, known=', '.join(PRIORITY_LEVELS))
    return await _tune(process, act_names.PROC_PRIORITY_ACT_NAME, level,
                       lambda text: texts.text('priority_set', handle=text, level=level))


async def set_affinity(process, cores, context=None):
    chosen, total = _cores(cores)
    if chosen is None:
        return texts.text('bad_cores', value=cores, last=total - 1)
    return await _tune(process, act_names.PROC_AFFINITY_ACT_NAME, list(chosen),
                       lambda text: texts.text('affinity_set', handle=text, cores=', '.join(map(str, chosen))))


PRIORITY = argument('priority', 'уровень: ' + ', '.join(PRIORITY_LEVELS),
                    'level: ' + ', '.join(PRIORITY_LEVELS))
CORES = argument('cores', 'номера ядер процессора через запятую, с нуля', 'comma-separated processor core numbers, from zero')

TOOLS = (
    descriptor(set_priority,
               'Изменить приоритет любого процесса на машине (своего или чужого) именованным уровнем. Поднять выше '
               'обычного ОС обычно разрешает только администратору.',
               'Change the priority of any process on the machine (own or foreign) to a named level. Raising it above '
               'normal is usually allowed by the OS only to an administrator.',
               (PROCESS, PRIORITY, CONTEXT), ACT_META),
    descriptor(set_affinity,
               'Привязать любой процесс на машине (свой или чужой) к выбранным ядрам процессора.',
               'Bind any process on the machine (own or foreign) to the chosen processor cores.',
               (PROCESS, CORES, CONTEXT), ACT_META),
)
