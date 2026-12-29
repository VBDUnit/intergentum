# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля ролей (ТЗ 2.5 §7): настоящее ядро с менеджером тулов, настоящий модуль `modules/roles` и
модуль-полка `role_shelf` с папкой `.roles`, поддельный инференс (`inference_adjust`) и копия настоящего
распознавателя (разбор права) — их загружают явной дверью из набора (копии папок — одна на процесс
тестов: пакет `modules.roles` живёт в процессе один раз, правило менеджера модулей). Файлы ролей тест пишет в полку и в
рабочую папку сам: поиск ролей читает диск заново при каждом вызове.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import collections
import importlib
import os
import shutil
import tempfile

from tests._support.module_packages import load_modules
from tests._support.frames import as_module
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import TOOL_FINISHED, A, ToolsAsyncContractCase, as_activity

__all__ = ('RolesStandCase', 'A', 'as_module', 'as_activity', 'MODULE', 'SHELF', 'TESTER', 'role_text', 'Outcome')

#: Исход вызова тула: id активности, исход ядра, текст ошибки тела, текст и само последнее сообщение ленты (ответ).
Outcome = collections.namedtuple('Outcome', 'activity_id outcome error_text text message')
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'

MODULE = 'roles'
SHELF = 'role_shelf'
TESTER = 'tester'
SOURCE_DIR = os.path.join(ROOT, 'modules', MODULE)
_SET = []

_SHELF_MAIN = '''# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль-полка стенда ролей: носит папку `.roles`, регистрирует тулы с ключами `{{…}}` в описаниях и резолвер
описаний `get_tool_description_variable_value` (запоминает вызовы — тест их читает)."""
from kernel.modules import FUNCTION_NON_ATOMIC
from kernel.tools import ToolArgument

CALLS = []
VALUES = {'shelf.count': 7, 'shelf.root': '/data'}
SLASHES = 'Paths use forward slashes.'
SLOW = 'The network is slow.'


async def body(**arguments):
    return None


def get_tool_description_variable_value(keys, tool_name, argument_name, argument_constraints):
    CALLS.append((tuple(keys), tool_name, argument_name, argument_constraints))
    out = {key: VALUES[key] for key in keys if key in VALUES}
    if 'shelf.allowed' in keys:                 # значение зависит от прав: проза ограничения пути
        tree = argument_constraints.get('path') if argument_constraints else None
        out['shelf.allowed'] = tree.prose('en') if tree is not None else 'nothing'
    return out


TOOLS = (
    dict(name='shelf_read', description={'en': 'Read a file. Known files: {{shelf.count}}.',
                                         'ru': 'Прочитать файл. Известно файлов: {{shelf.count}}.'},
         arguments=(ToolArgument('path', description={'en': 'Path under {{shelf.root}}.', 'ru': 'Путь в {{shelf.root}}.'}),
                    ToolArgument('mode', optional=True, description={'en': 'Read mode.', 'ru': 'Режим.'})),
         meta=(('additionalmessages', (SLASHES,)),)),
    dict(name='shelf_net', description={'en': 'Fetch a page.', 'ru': 'Скачать страницу.'}, external=True,
         arguments=(ToolArgument('url', description={'en': 'Address.', 'ru': 'Адрес.'}),),
         meta=(('additionalmessages', (SLASHES, SLOW)),)),
    dict(name='shelf_plain', aliases=('shelf_alias',), description={'en': 'Do nothing.', 'ru': 'Ничего.'}),
    dict(name='shelf_scope', description={'en': 'Read under {{#lod}}these folders, in full: {{shelf.allowed}}{{#or}}{{shelf.allowed}}{{/lod}}.',
                                          'ru': 'Читать в {{#lod}}этих папках, полностью: {{shelf.allowed}}{{#or}}{{shelf.allowed}}{{/lod}}.'},
         arguments=(ToolArgument('path', description={'en': 'Path ({{shelf.allowed}}).', 'ru': 'Путь ({{shelf.allowed}}).'}),)),
    dict(name='shelf_lod', description={'en': 'Look {{#lod}}very closely at everything{{#or}}closely{{/lod}}.',
                                        'ru': 'Смотреть {{#lod}}очень внимательно на всё{{#or}}внимательно{{/lod}}.'}),
    #: Тул с секретным аргументом: на него смотрит напоминание, которое модуль дописывает в описание права
    #: (`build/rights.py`; концепт «Секретные аргументы тулов»). Ключ `{{shelf.allowed}}` в описании аргумента —
    #: чтобы пересборка права после расширения ограничения была видна в тексте (тот же приём, что у `shelf_scope`).
    dict(name='shelf_secret', description={'en': 'Open a vault file.', 'ru': 'Открыть файл хранилища.'},
         arguments=(ToolArgument('path', description={'en': 'Vault path under {{shelf.allowed}}.',
                                                      'ru': 'Путь к хранилищу в {{shelf.allowed}}.'}),
                    ToolArgument('password', secret=True,
                                 description={'en': 'Vault password.', 'ru': 'Пароль хранилища.'}))),
)


def init(ctx):
    CALLS.clear()
    for tool in TOOLS:
        ctx.kernel_register_tool_non_atomic(body=body, default_timeout=60, **tool)
    ctx.kernel_register_public_function_atomic('get_tool_description_variable_value',
                                               get_tool_description_variable_value, 'резолвер описаний тулов полки',
                                               FUNCTION_NON_ATOMIC)
    return None


def unload(ctx):
    ctx.kernel_unregister_public_function_atomic('get_tool_description_variable_value')
    for tool in TOOLS:
        ctx.kernel_delete_tool_atomic(tool['name'])
    return None


def get_i_state(ctx, capture, tool_activities):
    return None


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    return None
'''


_FAKE_INFERENCE = '''# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Поддельный модуль инференса стенда ролей: `inference_adjust` (атомарно-быстрая) запоминает вызовы, параметр
`bad` — отказ `ValueError`, как у настоящего; `inference_get_provider_count` / `inference_get_provider_list` отдают
`PROVIDERS` (тест кладёт свои), `drop_provider_functions()` снимает обе — «инференс без функций провайдеров»;
`inference_get_context_window` / `inference_get_child_context_window` отдают `WINDOW[0]` (пусто — `ValueError`, как у
настоящего без провайдера) и запоминают вопросы в `WINDOW_ASKED`."""
from kernel.modules import FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC

ADJUSTED = []
PROVIDERS = []
WINDOW = []
WINDOW_ASKED = []
#: Контекст, пока функции провайдеров зарегистрированы (пусто — сняты `drop_provider_functions`).
CTX = []
PROVIDER_FUNCTIONS = ('inference_get_provider_count', 'inference_get_provider_list')


def inference_adjust(activity_id, changes):
    if 'bad' in changes:
        raise ValueError('регулировки «bad» нет')
    ADJUSTED.append((activity_id, dict(changes)))
    return None


def inference_get_provider_count():
    return len(PROVIDERS)


def inference_get_provider_list():
    return tuple(dict(provider) for provider in PROVIDERS)


def _window():
    if not WINDOW:
        raise ValueError('окно контекста не определить: провайдер не выбран')
    return WINDOW[0]


def inference_get_context_window(activity_id):
    WINDOW_ASKED.append(('agent', activity_id))
    return _window()


def inference_get_child_context_window(parent_activity_id, adjustments):
    WINDOW_ASKED.append(('child', parent_activity_id, dict(adjustments)))
    return _window()


def drop_provider_functions():
    for name in PROVIDER_FUNCTIONS:
        CTX[0].kernel_unregister_public_function_atomic(name)
    CTX[:] = []


def init(ctx):
    ADJUSTED.clear()
    PROVIDERS.clear()
    WINDOW.clear()
    WINDOW_ASKED.clear()
    CTX[:] = [ctx]
    ctx.kernel_register_public_function_atomic('inference_adjust', inference_adjust, 'регулировка агента (подделка)',
                                               FUNCTION_ATOMIC)
    ctx.kernel_register_public_function_atomic('inference_get_provider_count', inference_get_provider_count,
                                               'число провайдеров для анонса (подделка)', FUNCTION_ATOMIC)
    ctx.kernel_register_public_function_atomic('inference_get_provider_list', inference_get_provider_list,
                                               'провайдеры для анонса (подделка)', FUNCTION_ATOMIC)
    for name, function in (('inference_get_context_window', inference_get_context_window),
                           ('inference_get_child_context_window', inference_get_child_context_window)):
        ctx.kernel_register_public_function_atomic(name, function, 'окно контекста (подделка)', FUNCTION_NON_ATOMIC)
    return None


def unload(ctx):
    ctx.kernel_unregister_public_function_atomic('inference_adjust')
    for name in ('inference_get_context_window', 'inference_get_child_context_window'):
        ctx.kernel_unregister_public_function_atomic(name)
    if CTX:                                       # функции провайдеров не сняты тестом
        for name in PROVIDER_FUNCTIONS:
            ctx.kernel_unregister_public_function_atomic(name)
    return None


def get_i_state(ctx, capture, tool_activities):
    return None


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    return None
'''
INFERENCE = 'inference'
RECOGNIZER = 'recognizer'
BASIC_TOOLS = 'basic_tools'
NET = 'net'
GUI = 'gui'


def module_set():
    """Папка набора: копия модуля ролей и модуль-полка — одна на процесс тестов."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-roles-')
        atexit.register(shutil.rmtree, folder, True)
        shutil.copytree(SOURCE_DIR, os.path.join(folder, MODULE), ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        # Настоящий распознаватель: разбор права — его публичная функция (вкладка «Права»; решение 22.10).
        shutil.copytree(os.path.join(ROOT, 'modules', RECOGNIZER), os.path.join(folder, RECOGNIZER),
                        ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        # Базовые тулы: утверждения родства (`activity.is_nearest_*_agent_of_caller`) стоят в правах стоковых ролей;
        # грузит их только тот стенд, кому они нужны (`TABLE` с BASIC_TOOLS).
        shutil.copytree(os.path.join(ROOT, 'modules', BASIC_TOOLS), os.path.join(folder, BASIC_TOOLS),
                        ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        # Окно и сеть под ним: утверждение «вызов разрешил человек» (`gui.user_confirmed`) стоит в правах консьержа;
        # грузит их только тот стенд, кому они нужны (`TABLE` с GUI).
        for name in (NET, GUI):
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests', 'node_modules'))
        shelf = os.path.join(folder, SHELF)
        os.makedirs(os.path.join(shelf, '.roles'))
        with open(os.path.join(shelf, 'main.py'), 'w', encoding='utf-8') as handle:
            handle.write(_SHELF_MAIN)
        os.makedirs(os.path.join(folder, INFERENCE))
        with open(os.path.join(folder, INFERENCE, 'main.py'), 'w', encoding='utf-8') as handle:
            handle.write(_FAKE_INFERENCE)
        _SET.append(folder)
    return _SET[0]


def role_text(name, *, titles=None, description=None, tools=None, deny=None, extra='', prose='You are a test role.\n'):
    """Текст файла роли: шапка строгим YAML между `---` и проза."""
    titles = titles or {'ru': f'Роль {name}', 'en': f'Role {name}'}
    description = description or {'ru': f'Описание {name}', 'en': f'Description of {name}'}
    lines = ['---', f'name: {name}', 'titles:']
    lines += [f'  {language}: {text}' for language, text in titles.items()]
    lines.append('description:')
    lines += [f'  {language}: {text}' for language, text in description.items()]
    if tools is not None:
        lines.append(tools.rstrip('\n'))
    if deny:
        lines.append('deny:')
        lines += [f'  - {name_}' for name_ in deny]
    if extra:
        lines.append(extra.rstrip('\n'))
    lines.append('---')
    return '\n'.join(lines) + '\n' + prose


class RolesStandCase(ToolsAsyncContractCase):
    TABLE = {MODULE: {'critical': True}}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.shelf = os.path.join(module_set(), SHELF, '.roles')
        self.own_shelf = os.path.join(module_set(), MODULE, '.roles')
        for shelf in (self.shelf, self.own_shelf):
            if os.path.isdir(shelf):
                shutil.rmtree(shelf)
            os.makedirs(shelf)
        self.workdir = self.tmp_dir('roles-workdir-')
        self.kernel = self.make_tools_kernel()
        self.acts = self.kernel.activities
        self.tools = self.kernel.tools
        load_modules(self.kernel, module_set(), self.TABLE)
        with as_module(TESTER):
            self.kernel.globals.kernel_global_set_atomic('working_dir', self.workdir)
        self.room_id, self.root = self.room(self.kernel)
        self._last, self._finished = {}, {}
        # Конвенцию ролей судит линтер ролей и навыков по файлам репозитория (решение владельца 04.11), не сборка.
        self._loud_allowed = set()
        self.subscribe(self.kernel, BEFORE_DELETE, self._keep_last, module='stand-last')
        self.subscribe(self.kernel, TOOL_FINISHED, self._keep_finished, module='stand-finished')

    async def asyncTearDown(self):
        """Тишина (ТЗ 2.5 §7, general-coding §13.5): WARNING и громче — только те коды, что тест вызвал нарочно."""
        self.assert_no_warnings(self.kernel, tuple(self._loud_allowed))
        await super().asyncTearDown()

    def allow_loud(self, *codes):
        """Тест вызывает эти оповещения нарочно: тишина их не считает."""
        self._loud_allowed.update(codes)

    def _keep_last(self, payload):
        if payload.last_message is not None:
            self._last[payload.activity_id] = payload.last_message
        return None

    def _keep_finished(self, payload):
        self._finished[payload.activity_id] = payload
        return None

    async def tool(self, emitter_id, name, arguments=()):
        """Запустить тул от имени «распознавателя» и дождаться смерти → `Outcome` (ответ — последнее сообщение)."""
        activity_id = self.launch(self.kernel, emitter_id, name, tuple(arguments))
        await self.wait_gone(self.kernel, activity_id)
        payload = self._finished[activity_id]
        message = self._last.get(activity_id)
        text = ''.join(chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text')) if message else ''
        return Outcome(activity_id, payload.outcome, payload.error_text, text, message)

    @staticmethod
    def code(name):
        """Модуль кода ролей из той же копии, что загрузил стенд (`modules.roles.<name>`)."""
        return importlib.import_module(f'modules.{MODULE}.{name}')

    @staticmethod
    def shelf_code():
        """Код модуля-полки той копии, что загрузил стенд (`modules.role_shelf.main`)."""
        return importlib.import_module(f'modules.{SHELF}.main')

    @staticmethod
    def inference_code():
        """Код поддельного модуля инференса стенда (`modules.inference.main`)."""
        return importlib.import_module(f'modules.{INFERENCE}.main')

    def put_role(self, file_name, text, *, folder=None):
        """Положить файл роли на полку (или в `.roles` рабочей папки) — путь файла."""
        folder = folder or self.shelf
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, file_name)
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write(text)
        return path

    def put_workdir_role(self, file_name, text):
        return self.put_role(file_name, text, folder=os.path.join(self.workdir, '.roles'))

    def call_atomic(self, function, *args):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_atomic(MODULE, function, *args)

    async def call_async(self, function, *args):
        with as_module(TESTER):
            return await self.kernel.modules.kernel_call_module_function_async(MODULE, function, *args)

    def check(self, tree_text, value):
        """Проверить строку деревом утверждений (YAML) — как распознаватель проверяет аргумент."""
        tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(tree_text, 'yaml', strict=True)
        return tree.check(value)
