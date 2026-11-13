# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля защиты от зацикливаний (ТЗ `TZ_loop_guard_12_11` §13): настоящее ядро, настоящий инференс с
дамми-провайдером (поток порциями) и модуль `loop_guard` в одном мире. Генерация — сценарием дамми: ответ, который
поток пишет повтором, — петля; после лечения сценарий даёт следующий шаг (дамми считает шаги по ответам ассистента).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil

from kernel.activities import MessageNotFoundError
from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_SEMILOCAL

from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.stand.inference._support import InferenceStandCase, TESTER, as_module, module_set

INFERENCE = 'inference'
MODULE = 'loop_guard'
STAGE = 'loop_guard.stage'
COUNT = 'loop_incidents_count'
INCIDENT = 'loop_guard.incident'


class LoopGuardStandCase(InferenceStandCase):
    """Сценарий дамми пишется словами порциями: `chunk_tokens` — слов в порции."""
    OVERRIDES = {('generation', 'chunk_tokens'): 4}
    #: Замены значений в `settings.toml` копии loop_guard: `{('секция', 'ключ'): значение}`.
    GUARD = {}

    def load_modules(self):
        folder = self.tmp_dir('loop-guard-modules-')
        shutil.copytree(os.path.join(module_set(), INFERENCE), os.path.join(folder, INFERENCE))
        target = os.path.join(folder, MODULE)
        shutil.copytree(os.path.join(ROOT, 'modules', MODULE), target,
                        ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        if self.GUARD:
            _override(os.path.join(target, 'settings.toml'), self.GUARD)
        self.load_report = load_modules(self.kernel, folder, {INFERENCE: {'critical': True},
                                                              MODULE: {'critical': True}})
        self.guard_state = importlib.import_module(f'modules.{MODULE}.state')

    async def asyncTearDown(self):
        inference = importlib.import_module(f'modules.{INFERENCE}.state')
        guard = self.guard_state
        await self.wait_for(lambda: guard.CURING.get() == 0 and inference.TASKS.size() == 0, 10.0)  # лечение и
        # разбуженная пломбой генерация дорабатывают до выгрузки
        await super().asyncTearDown()

    def agent_meta(self, agent, key):
        found, value = self.acts.kernel_find_activity_atomic(agent).meta.find_visible(key)
        return value if found else None

    def stage(self, agent):
        return self.agent_meta(agent, STAGE)

    def fills(self, agent):
        return [m for m in self.feed(agent) if INCIDENT in self.meta_of(m)]

    def stopped(self):
        return self.notifications(self.kernel, 'loop_guard.stopped')

    def calibration(self):
        return self.notifications(self.kernel, 'loop_guard.calibration')

    def treated(self):
        """Были ли лечения или вердикты уровня «подтверждено» — журнал калибровки с решением open/escalate."""
        return [n for n in self.calibration() if 'решение open' in str(n.payload) or 'решение escalate' in str(n.payload)
                or 'было бы open' in str(n.payload)]

    def stream(self, agent, text, *, field='content', portion=5, finish=True):
        """Ответ агента потоком, как пишет инференс (`pipeline/answer.py`): сообщение с меткой «идёт поток», порции по
        `portion` символов склеиваются в хвостовой чанк поля, в конце метка снимается. Дамми режет поток по словам, а
        живая модель — по токенам: строка `────` без пробелов приходит кусками, и поток подолгу кончается на ней."""
        from kernel.entities.message import Message
        first = TextChunk(text[:portion])
        with as_module(INFERENCE):
            first.meta.set(AREA_SEMILOCAL, 'inference.field', field)
            message = Message((first,), author=agent)
            message.meta.set(AREA_SEMILOCAL, 'inference.token_receiving', True)
            message_id = self.acts.kernel_add_message_atomic(agent, message)
            for at in range(portion, len(text), portion):
                if not self.acts.kernel_activity_exists_atomic(agent):
                    return message_id
                try:
                    self.acts.kernel_append_chunk_atomic(agent, message_id, TextChunk(text[at:at + portion]),
                                                         concatenate=True)
                except MessageNotFoundError:
                    return message_id                    # ответ убрал страж (сверло) — поток кончился
            if finish:
                self.acts.kernel_get_message_atomic(agent, message_id).meta.set(
                    AREA_SEMILOCAL, 'inference.token_receiving', False)
        return message_id

    async def report(self, agent, pattern=None, severity='confirmed'):
        with as_module(TESTER):
            return await self.kernel.modules.kernel_call_module_function_async(MODULE, 'loop_guard_report_loop',
                                                                               agent, pattern, 'test', severity)


def _override(path, values):
    lines = []
    section = None
    values = dict(values)
    with open(path, encoding='utf-8') as stream:
        for line in stream.read().splitlines():
            if line.startswith('['):
                section = line.strip('[] ')
            key = line.split(' = ', 1)[0] if ' = ' in line and not line.startswith('#') else None
            if (section, key) in values:
                value = values.pop((section, key))
                line = f'{key} = {str(value).lower() if isinstance(value, bool) else repr(value)}'
                line = line.replace("'", '"')
            lines.append(line)
    if values:
        raise KeyError(f'в настройках loop_guard нет {sorted(values)}')
    with open(path, 'w', encoding='utf-8') as stream:
        stream.write('\n'.join(lines) + '\n')
