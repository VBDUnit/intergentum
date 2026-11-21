# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля инференса (ТЗ 2.2 §7.2): настоящее ядро с менеджером тулов и снимками, настоящий модуль
`modules/inference`, загруженный явной дверью из набора одного модуля (копия папки — одна на процесс тестов). Провайдер —
дамми в сценарном режиме: сценарий пишется в `settings.toml` копии перед каждым ядром (`write_settings`).
Распознавателя и пересылки нет: слот ставит тест от имени «распознавателя» (форма канона 110 §1), а заполняет его
заглушка пересылки — синхронный обработчик «перед удалением» тестового модуля, той же дверью, что пересылка
(`kernel_replace_or_add_message_atomic`). Запрос провайдеру тест видит событием «перед асинхронным актом»
`inference.generation.begin` (аргументы акта; токен — заглушкой).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import shutil
import tempfile

from kernel.entities.activity import AgentActivityParams
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.entities.predicates import COND_EQUALS, KIND_EMPTY, KIND_NON_EMPTY, MessagePredicate, SearchOptions
from kernel.events import FORM_SYNC
from kernel.launch_config import LaunchConfiguration
from tests._support.module_packages import load_modules
from tests._support.frames import as_module
from tests._support.settings import current_settings_path
from tests.base import ROOT
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase
from tests.contract.kernel.tools_manager._support import A, as_activity

__all__ = ('InferenceStandCase', 'A', 'as_module', 'as_activity', 'MODULE', 'TESTER', 'RECOGNIZER', 'toml_value',
           'settings_text', 'BEGIN_ACT', 'add_dialect')

MODULE = 'inference'
TESTER = 'tester'
RECOGNIZER = 'recognizer'
BEGIN_ACT = 'inference.generation.begin'
MODELS_ACT = 'inference.models.list'
FINISH_ACT = 'inference.generation.finish'
ASYNC_ACT_BEFORE = 'async_act_run_before_non_atomic'
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
SOURCE_DIR = os.path.join(ROOT, 'modules', MODULE)
#: Период грубых часов ядра в стенде: сторож и секундомеры тикают быстро.
CLOCK_PERIOD_MS = 50
_SET = []


def module_set():
    """Папка набора с копией модуля инференса — одна на процесс тестов."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-inference-')
        atexit.register(shutil.rmtree, folder, True)
        shutil.copytree(SOURCE_DIR, os.path.join(folder, MODULE), ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        with open(os.path.join(folder, MODULE, 'settings.toml'), encoding='utf-8') as stream:
            _SET.append((folder, stream.read()))
    return _SET[0][0]


def stock_settings():
    """Текст стокового `settings.toml` модуля (как в поставке)."""
    module_set()
    return _SET[0][1]


def settings_path():
    return os.path.join(module_set(), MODULE, 'settings.toml')


def add_dialect(name, **quirks):
    """Тестовый диалект в таблице копии модуля (данные, не код; одна копия на процесс — строка дописывается раз)."""
    path = os.path.join(module_set(), MODULE, 'data', 'dialects.toml')
    with open(path, encoding='utf-8') as stream:
        text = stream.read()
    if f'[{name}]' in text:
        return
    body = '\n'.join(f'{key} = {toml_value(value)}' for key, value in quirks.items())
    with open(path, 'a', encoding='utf-8') as stream:
        stream.write(f'\n[{name}]\n{body}\n')


def add_card(match, source='https://example.org/stand-card', **fields):
    """Тестовая карточка в конце встроенной базы копии модуля (`data/models.toml`; одна копия на процесс — карточка с
    теми же шаблонами дописывается раз). `fields` — прочие поля карточки (`sampling`, `note`)."""
    path = os.path.join(module_set(), MODULE, 'data', 'models.toml')
    with open(path, encoding='utf-8') as stream:
        text = stream.read()
    head = f'match = {toml_value(list(match))}'
    if head in text:
        return
    body = '\n'.join(f'{key} = {toml_value(value)}' for key, value in {'source': source, **fields}.items())
    with open(path, 'a', encoding='utf-8') as stream:
        stream.write(f'\n[[cards]]\n{head}\n{body}\n')


def toml_value(value):
    """Значение TOML одной строкой (строки, числа, логика, списки, словари — встроенными таблицами)."""
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return '"' + value.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n') + '"'
    if isinstance(value, (list, tuple)):
        return '[' + ', '.join(toml_value(item) for item in value) + ']'
    if isinstance(value, dict):
        return '{ ' + ', '.join(f'{key} = {toml_value(item)}' for key, item in value.items()) + ' }'
    raise TypeError(f'значение TOML: {type(value).__name__}')


def settings_text(script=(), *, dialect='dummy', model='dummy-model', extra=None, providers_extra='',
                  default='dummy', tail='', overrides=None, provider=''):
    """Настройки копии: стоковый файл без стоковых провайдеров-умолчаний не трогается — дописывается дамми-провайдер
    со сценарием и выбирается умолчанием (стоковый `default_provider` переписывается). `overrides` —
    `{('секция', 'ключ'): значение}`: замена значения стоковой секции по месту (дописать вторую секцию TOML не даст);
    `provider` — строки, дописанные в секцию `[providers.dummy]`."""
    overrides = dict(overrides or {})
    lines = []
    section = None
    for line in stock_settings().splitlines():
        if line.startswith('default_provider = '):
            line = f'default_provider = {toml_value(default)}'
        if line.startswith('['):
            section = line.strip('[] ')
        key = line.split(' = ', 1)[0] if ' = ' in line and not line.startswith('#') else None
        if (section, key) in overrides:
            line = f'{key} = {toml_value(overrides.pop((section, key)))}'
        lines.append(line)
    if overrides:
        raise KeyError(f'в стоковых настройках нет ключей {sorted(overrides)}')
    options = {'mode': 'script', 'script': [list(step) for step in script]}
    options.update(extra or {})
    lines += ['', '[providers.dummy]', 'family = "DUMMY"', f'dialect = {toml_value(dialect)}', 'placement = "local"',
              f'default_model = {toml_value(model)}', f'extra = {toml_value(options)}', provider, providers_extra, tail]
    return '\n'.join(lines) + '\n'


class InferenceStandCase(SnapshotsAsyncContractCase):
    #: Сценарий дамми по умолчанию: ответ «ok» на любой ход.
    SCRIPT = ([{'content': 'ok'}],)
    #: Язык системы ядра стенда (`kernel_language`); по умолчанию — как у каркаса тулов (en).
    KERNEL_LANGUAGE = 'en'
    KERNEL_CLOCK_PERIOD_MS = CLOCK_PERIOD_MS
    EXTRA = None
    SETTINGS_TAIL = ''
    #: Замены значений стоковых секций `{('секция', 'ключ'): значение}`; строки секции `[providers.dummy]`.
    OVERRIDES = None
    PROVIDER = ''
    #: Модель провайдера по умолчанию (`default_model` дамми).
    MODEL = 'dummy-model'
    #: Тестовые диалекты: имя → поля `DialectQuirks`.
    DIALECTS = {}
    #: Текущий файл настроек модуля в папке настроек до загрузки (то, что вписал человек; секреты — только сюда:
    #: вписанное в файл умолчаний ядро не использует).
    CURRENT = ''
    #: Тестовые карточки встроенной базы: словари аргументов `add_card`, по порядку (частное — выше общего).
    CARDS = ()

    async def asyncSetUp(self):
        await super().asyncSetUp()
        for name, quirks in self.DIALECTS.items():
            add_dialect(name, **quirks)
        for card in self.CARDS:
            add_card(**card)
        self.write_settings(self.SCRIPT, extra=self.EXTRA, tail=self.SETTINGS_TAIL, overrides=self.OVERRIDES,
                            provider=self.PROVIDER, model=self.MODEL)
        self.settings_dir = self.tmp_dir('inference-settings-')
        if self.CURRENT:
            current = current_settings_path(self.settings_dir, MODULE)
            os.makedirs(os.path.dirname(current))
            with open(current, 'w', encoding='utf-8') as stream:
                stream.write(self.CURRENT)
        self.kernel = self.make_snapshot_kernel(kernel_clock_period_ms=self.KERNEL_CLOCK_PERIOD_MS,
                                                launch=LaunchConfiguration(settings_dir=self.settings_dir),
                                                kernel_language=self.KERNEL_LANGUAGE)
        self.acts = self.kernel.activities
        self.requests = []
        self.listings = []                               # опросы моделей поставщика (аргументы акта)
        self.finishes = []                               # завершающие акты потоков (аргументы: талон, режим)
        self.subscribe(self.kernel, ASYNC_ACT_BEFORE, self._keep_request, module='watcher')
        self.subscribe(self.kernel, BEFORE_DELETE, self._forward_stub, module='forwarding')
        self.load_modules()
        self.room_id, self.root = self.room(self.kernel)

    def load_modules(self):
        load_modules(self.kernel, module_set(), {MODULE: {'critical': True}})

    @staticmethod
    def write_settings(script=(), **kwargs):
        with open(settings_path(), 'w', encoding='utf-8') as stream:
            stream.write(settings_text(script, **kwargs))

    def _keep_request(self, payload):
        if payload.act == BEGIN_ACT:
            self.requests.append(payload.arguments)
        elif payload.act == MODELS_ACT:
            self.listings.append(payload.arguments)
        elif payload.act == FINISH_ACT:
            self.finishes.append(payload.arguments)
        return None

    def request(self, index=-1):
        """Запрос дамми-провайдеру из аргументов `begin`: `(family, dialect, base_url, model, request, options, token)`."""
        return self.requests[index][4]

    # --- заглушка пересылки: слот у эмиттера заполняется последним непустым умирающей (канон пересылки) ---

    def _forward_stub(self, payload):
        if payload.is_root:
            return None
        dying = payload.activity_id
        with as_module('forwarding'):
            last = self.acts.kernel_find_message_ascending_atomic(
                dying, MessagePredicate(kind=KIND_NON_EMPTY), SearchOptions(stop_at_start=True, backwards=True))
            slot = self.acts.kernel_find_message_ascending_atomic(
                dying, MessagePredicate(author=dying, meta_key='answer', meta_condition=COND_EQUALS, meta_value=True,
                                        kind=KIND_EMPTY),
                SearchOptions(skip_start=True, stop_at_emitter=True, backwards=True))
            if slot is None or last is None:
                return None
            emitter_id, message = slot
            source = Message(tuple(last[1].chunks_non_atomic()), author=dying)
            self.acts.kernel_replace_or_add_message_atomic(emitter_id, message.id, source)
        return None

    # --- сущности ---

    def agent(self, room_id=None, meta=(), start_messages=(), adjust=None):
        """Агент; `adjust` — его индивидуальные параметры регулировкой инференса (канон v26.57: не мета агента)."""
        with as_module(TESTER):
            agent = self.acts.kernel_create_agent_activity_atomic(
                room_id or self.room_id, AgentActivityParams(meta, start_messages=start_messages))
        if adjust:
            self.regulate(agent, adjust)
        return agent

    def regulate(self, agent, changes):
        """Регулировка агента публичной функцией инференса → id сообщения."""
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_atomic(MODULE, 'inference_adjust', agent, changes)

    def add(self, activity_id, text='hello', *, author=None, meta=(), chunks=None, module=TESTER):
        """Сообщение в ленту; `meta` — тройки (область, ключ, значение)."""
        message = Message(tuple(chunks) if chunks is not None else (TextChunk(text),), author=author)
        with as_module(module):
            for area, key, value in meta:
                message.meta.set(area, key, value)
            return self.acts.kernel_add_message_atomic(activity_id, message)

    def put_slot(self, emitter_id, author_id, *, tool='t', call_id=None, index=0, args=None, chunks=(), refused=False):
        """Сообщение-ответ тула, как его ставит распознаватель (110 §1; концепт распознавателя v26.55)."""
        message = Message(tuple(chunks), author=author_id)
        with as_module(RECOGNIZER):
            message.meta.set(AREA_SEMILOCAL, 'answer', True)
            message.meta.set(AREA_GLOBAL, 'inference.author_override', 'tool')
            message.meta.set(AREA_SEMILOCAL, 'recognizer.tool', tool)
            message.meta.set(AREA_SEMILOCAL, 'recognizer.call_index', index)
            if call_id is not None:
                message.meta.set(AREA_SEMILOCAL, 'recognizer.call_id', call_id)
            if args is not None:
                message.meta.set(AREA_SEMILOCAL, 'recognizer.args', args)
            if refused:
                message.meta.set(AREA_SEMILOCAL, 'recognizer.refused', True)
            if not chunks:
                message.meta.set(AREA_GLOBAL, 'compress.disable', 1)
            return self.acts.kernel_add_message_atomic(emitter_id, message)

    def launch(self, emitter_id, name, arguments=()):
        from kernel.entities.activity import ToolLaunchParams
        with as_module(RECOGNIZER):
            return self.acts.kernel_create_tool_activity_atomic(emitter_id, ToolLaunchParams(name, arguments))

    def register_tool(self, name, body=None, arguments=(), module=TESTER, **extra):
        async def _instant(**kwargs):
            return 'done'
        with as_module(module):
            return self.kernel.tools.kernel_register_tool_atomic(
                name, body or _instant, {'ru': f'тул {name}', 'en': f'tool {name}'}, arguments, default_timeout=0, **extra)

    # --- чтения ---

    def feed(self, activity_id):
        return self.acts.kernel_get_feed_snapshot_non_atomic(activity_id).messages

    def answers(self, activity_id):
        """Ответы генераций агента: его сообщения, рождённые конвейером (несут `inference.token_receiving`).

        Реплики, которые тест кладёт от имени агента, ответами не считаются."""
        return [m for m in self.feed(activity_id)
                if m.author == activity_id and 'inference.token_receiving' in self.meta_of(m)]

    @staticmethod
    def text_of(message):
        return ''.join(chunk.text for chunk in message.chunks if hasattr(chunk, 'text'))

    @staticmethod
    def meta_of(message):
        return {key.name: value for key, value in message.meta}

    @staticmethod
    def field_of(chunk):
        found, value = chunk.meta.try_get(AREA_SEMILOCAL, 'inference.field')
        return value if found else None

    @staticmethod
    def chunk_meta(chunk, key):
        found, value = chunk.meta.try_get(AREA_SEMILOCAL, key)
        return value if found else None

    async def settle(self, activity_id, answers=1, seconds=5.0):
        """Дождаться `answers` завершённых ответов агента (стрим кончился: `inference.token_receiving` = false)."""
        def done():
            mine = self.answers(activity_id)
            return len(mine) >= answers and all(self.meta_of(m).get('inference.token_receiving') is False for m in mine)
        ok = await self.wait_for(done, seconds)
        self.assertTrue(ok, f'ответов агента {len(self.answers(activity_id))} из {answers}: {self.dump(activity_id)}')

    async def quiet(self, seconds=0.3):
        """Дать конвейеру время: проверка «генерации не было» ждёт, а не верит на слово."""
        await self.wait_for(lambda: False, seconds)

    def dump(self, activity_id):
        return [(m.author.value if hasattr(m.author, 'value') else m.author, self.text_of(m), self.meta_of(m))
                for m in self.feed(activity_id)]
