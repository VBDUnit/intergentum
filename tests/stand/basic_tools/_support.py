# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля базовых тулов (ТЗ 2.6 часть II §5): настоящее ядро с менеджером тулов и снимками, настоящий
модуль `modules/basic_tools`, загруженный явной дверью из набора одного модуля (копия папки — одна на процесс тестов:
пакет `modules.basic_tools` живёт в процессе один раз, правило менеджера модулей). Инференса, распознавателя и
пересылки нет: тулы запускает сам тест от имени «распознавателя», ответ тула стенд снимает в момент смерти его
активности (последнее сообщение собственной ленты — то, что пересылка понесла бы вызвавшему).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import collections
import os
import shutil
import tempfile

from kernel.entities.activity import AgentActivityParams
from kernel.launch_config import LaunchConfiguration
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.tools import OUTCOME_ERROR, OUTCOME_RESULT, OUTCOME_STOPPED, TOOL_FINISHED
from tests._support.module_packages import load_modules
from tests._support.frames import as_module
from tests.base import ROOT
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase
from tests.contract.kernel.tools_manager._support import A, as_activity

__all__ = ('BasicToolsStandCase', 'A', 'as_module', 'as_activity', 'MODULE', 'SECRET_OWNER', 'TESTER', 'BEFORE_DELETE', 'OUTCOME_RESULT',
           'OUTCOME_ERROR', 'OUTCOME_STOPPED', 'TOOL_FINISHED', 'Outcome')

MODULE = 'basic_tools'
TESTER = 'tester'
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
SOURCE_DIR = os.path.join(ROOT, 'modules', MODULE)
#: Модуль-фикстура с секретными полями в `settings.toml` — адресат тула `write_secret_setting`; своё имя пакета: пакет
#: модуля живёт в процессе один раз, а фикстуру contract-тестов менеджера модулей грузят из другой папки.
SECRET_OWNER = 'stand_secrets'
SECRET_OWNER_DIR = os.path.join(ROOT, 'tests', '_dummies', 'basic_tools_stand', SECRET_OWNER)
#: Период грубых часов ядра в стенде: секундомеры ожиданий тикают быстро, тест видит каждый такт.
CLOCK_PERIOD_MS = 50
_SET = []

Outcome = collections.namedtuple('Outcome', 'activity_id outcome error_text text message')


def module_set():
    """Папка набора с копией модуля базовых тулов — одна на процесс тестов."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-basic-tools-')
        atexit.register(shutil.rmtree, folder, True)
        shutil.copytree(SOURCE_DIR, os.path.join(folder, MODULE), ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _add_stand_guard(os.path.join(folder, MODULE, 'settings.toml'))
        shutil.copytree(SECRET_OWNER_DIR, os.path.join(folder, SECRET_OWNER), ignore=shutil.ignore_patterns('__pycache__'))
        _blank_typed_secrets(os.path.join(folder, SECRET_OWNER, 'settings.toml'))
        _SET.append(folder)
    return _SET[0]


def _blank_typed_secrets(path):
    """В умолчаниях фикстуры секрет вписан нарочно (тест ядра: ERROR, не используется); стенду базовых тулов нужен
    модуль с секретными полями без этого шума — в копии значения стёрты."""
    with open(path, encoding='utf-8') as stream:
        lines = stream.read().splitlines()
    with open(path, 'w', encoding='utf-8') as stream:
        stream.write('\n'.join('token = ""' if line.startswith('token = "sk-') else line for line in lines) + '\n')


#: Ключ меты стенда с флагом «только пустое» — дописывается в список защищённых копии (в поставке флага нет ни у кого).
STAND_GUARD = 'stand_guard'


def _add_stand_guard(path):
    with open(path, encoding='utf-8') as stream:
        lines = stream.read().splitlines()
    out = []
    for line in lines:
        if line.startswith('meta_keys = [') and line.rstrip().endswith(']'):
            line = line.rstrip()[:-1] + f', {{ key = "{STAND_GUARD}", only_if_empty = true }}]'
        out.append(line)
    with open(path, 'w', encoding='utf-8') as stream:
        stream.write('\n'.join(out) + '\n')


def defaults_path(name=MODULE):
    """Путь к файлу умолчаний `settings.toml` загруженной копии модуля (ядро его не пишет)."""
    return os.path.join(module_set(), name, 'settings.toml')


class BasicToolsStandCase(SnapshotsAsyncContractCase):
    #: Политики ошибок ядра стенда (`None` — умолчания 080: падение тела у критического модуля — останов системы).
    ERROR_POLICIES = None
    #: Табель: модуль критический, как в поставке.
    TABLE = {MODULE: {'critical': True}}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        #: Папка настроек пользователя — своя на тест: текущие файлы ядра и модулей пишутся сюда, не в поставку.
        self.settings_dir = self.tmp_dir('basic-tools-settings-')
        self.kernel = self.make_snapshot_kernel(kernel_clock_period_ms=CLOCK_PERIOD_MS, error_policies=self.ERROR_POLICIES,
                                                launch=LaunchConfiguration(settings_dir=self.settings_dir))
        self.acts = self.kernel.activities
        self.tools = self.kernel.tools
        load_modules(self.kernel, module_set(), self.TABLE)
        self.room_id, self.root = self.room(self.kernel)
        self._last = {}
        self._finished = {}
        self.subscribe(self.kernel, BEFORE_DELETE, self._keep_last, module='stand-last')
        self.subscribe(self.kernel, TOOL_FINISHED, self._keep_finished, module='stand-finished')
        self.gate = []

        async def waiting(answer='released'):
            while not self.gate:
                await self.wait_for(lambda: self.gate, 0.05)
            return answer

        async def instant(answer='done'):
            return answer

        self.register(self.kernel, 'waiting', waiting, (A('answer', optional=True),))
        self.register(self.kernel, 'instant', instant, (A('answer', optional=True),))

    def _keep_last(self, payload):
        # Последняя по времени запись: загрузка снимка пересоздаёт активности с теми же id, их первая смерть — не финал.
        if payload.last_message is not None:
            self._last[payload.activity_id] = payload.last_message
        return None

    def _keep_finished(self, payload):
        self._finished[payload.activity_id] = payload
        return None

    def current_path(self, name=MODULE):
        """Текущий файл настроек модуля (`None` — ядра) в папке настроек теста."""
        if name is None:
            return os.path.join(self.settings_dir, 'kernel', 'settings.toml')
        return os.path.join(self.settings_dir, 'modules', name, 'settings.toml')

    def open_gate(self):
        self.gate.append(True)

    # --- запуск тулов модуля ---

    def start(self, emitter_id, name, arguments=(), **params):
        """Запустить тул от имени «распознавателя» (как это делает распознаватель) → id активности."""
        return self.launch(self.kernel, emitter_id, name, arguments, **params)

    async def call(self, emitter_id, name, arguments=(), **params):
        """Запустить тул и дождаться его смерти → исход: событие финала и последнее сообщение его ленты (ответ)."""
        activity_id = self.start(emitter_id, name, arguments, **params)
        return await self.finished(activity_id)

    async def finished(self, activity_id):
        await self.wait_gone(self.kernel, activity_id)
        payload = self._finished[activity_id]
        message = self._last.get(activity_id)
        return Outcome(activity_id, payload.outcome, payload.error_text, self.text_of(message) if message else '', message)

    async def ok(self, emitter_id, name, arguments=(), **params):
        """Вызов, который обязан завершиться результатом (не ошибкой тела) → текст ответа."""
        outcome = await self.call(emitter_id, name, arguments, **params)
        self.assertEqual((outcome.outcome, outcome.error_text), (OUTCOME_RESULT, None), outcome.text)
        return outcome.text

    # --- мир ---

    def agent(self, room_id=None, emitter=None):
        """Агентная активность в комнате (по умолчанию — в комнате стенда); `emitter` — чья она (родословная), как
        её создал бы тул `create_agent` модуля ролей из своего тела."""
        room_id = room_id or self.room_id
        if emitter is None:
            with as_module(TESTER):
                return self.acts.kernel_create_agent_activity_atomic(room_id, AgentActivityParams())
        with as_activity(TESTER, emitter, room_id):
            return self.acts.kernel_create_agent_activity_atomic(room_id, AgentActivityParams())

    def delete(self, activity_id):
        with as_module(TESTER):
            self.acts.kernel_delete_activity_atomic(activity_id)

    def add_text(self, activity_id, text, *, author=None, meta=(), module=TESTER):
        """Сообщение в ленту от имени модуля `module`; `meta` — пары (область, ключ, значение)."""
        message = Message((TextChunk(text),), author=author)
        with as_module(module):
            for area, key, value in meta:
                message.meta.set(area, key, value)
            return self.acts.kernel_add_message_atomic(activity_id, message)

    def feed(self, activity_id):
        return self.acts.kernel_get_feed_snapshot_non_atomic(activity_id).messages

    def message(self, activity_id, message_id):
        for item in self.feed(activity_id):
            if item.id == message_id:
                return item
        return None

    def last(self, activity_id):
        return self.feed(activity_id)[-1]

    def texts(self, activity_id):
        return [self.text_of(item) for item in self.feed(activity_id)]

    @staticmethod
    def text_of(message):
        chunks = message.chunks if hasattr(message, 'chunks') and not callable(message.chunks) else message.chunks_non_atomic()
        return ''.join(chunk.text for chunk in chunks if hasattr(chunk, 'text'))

    @staticmethod
    def meta_of(message):
        """Мета снимка сообщения парами «имя → значение» без областей."""
        return {key.name: value for key, value in message.meta}

    @staticmethod
    def meta_owners(message):
        """Мета снимка сообщения: имя → (область, владелец)."""
        return {key.name: (key.area, key.owner) for key, _ in message.meta}

    def delivered(self, activity_id, text):
        """Сообщения ленты с данным текстом (доставки; у письма — текст без строки «от:» и вариантов)."""
        return [item for item in self.feed(activity_id)
                if self.text_of(item) == text or (self.letter(item) or {}).get('text') == text]

    def letter(self, message):
        """Разбор письма публичной функцией модуля → `{from, text, variants}` либо `None`."""
        from modules.basic_tools.public.api import basic_tools_read_letter
        return basic_tools_read_letter(message)

    def marks(self, activity_id):
        """Сообщения-отметки `tool_state` в ленте."""
        return [item for item in self.feed(activity_id) if 'tool_state' in self.meta_of(item)]
