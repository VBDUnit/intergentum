# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля gui: настоящее ядро с менеджером тулов и снимками, настоящий модуль `modules/gui` и подставной
модуль `net` (`tests/_dummies/gui_stand/net`) и модуль-пробник со своей папкой `.gui` (`gui_probe`) в одном наборе — копия папок одна на процесс тестов (пакет
`modules.gui` живёт в процессе один раз, правило менеджера модулей).

Тест играет браузер: `request` шлёт запрос на порт «проводом» подставного `net` и ждёт ответ. Фронтенда в модуле пока
нет (перенос — этап Э10): в копию модуля кладётся папка `frontend/` стенда — страница, скрипт и большой файл.
Системный браузер — внешний мир: `webbrowser.open` в процессе тестов подменён записью вызовов.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile
import unittest.mock

from kernel.launch_config import LaunchConfiguration
from tests._support.module_packages import load_modules
from tests._support.frames import as_module
from tests.base import ROOT
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase

__all__ = ('GuiStandCase', 'MODULE', 'NET', 'PROBE', 'INDEX', 'SCRIPT', 'BIG', 'as_module')

MODULE = 'gui'
NET = 'net'
SOURCE_DIR = os.path.join(ROOT, 'modules', MODULE)
NET_DIR = os.path.join(ROOT, 'tests', '_dummies', 'gui_stand', NET)
PROBE = 'gui_probe'
ROLES = 'roles'
#: Настоящие модули трассы действий человека (ТЗ §17 Э5): распознаватель, пересылка, базовые тулы, роли.
REAL = ('recognizer', 'forwarding', 'basic_tools', ROLES)
PROBE_DIR = os.path.join(ROOT, 'tests', '_dummies', 'gui_stand', PROBE)
#: Файлы фронтенда стенда.
INDEX = b'<!doctype html><title>gui stand</title>'
SCRIPT = b'console.log("gui stand");\n'
BIG = bytes(range(256)) * 600                       # 150 КиБ — больше окна чтения: ответ несколькими порциями
CLOCK_PERIOD_MS = 50
FILES = 'files'
GRAPHS = 'graphs'
_SET = {}


def module_set(with_files=False, with_graphs=False, recorder_http=False, with_position_reader=False,
               with_inference=False, with_universal_access=False):
    """Папка набора: копия модуля gui (с фронтендом стенда) и подставной `net` — одна на процесс тестов; `with_files` —
    отдельный набор ещё и с настоящим модулем файлов (рабочая папка — свой временный каталог `workspace` набора);
    `with_graphs` — с модулем графов; `recorder_http` — с настоящим `net`, рекордером и архивами."""
    key = (with_files, with_graphs, recorder_http, with_position_reader, with_inference, with_universal_access)
    if key not in _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='gui-stand-')
        atexit.register(shutil.rmtree, folder, True)
        ignore = shutil.ignore_patterns('__pycache__', 'tests')
        shutil.copytree(SOURCE_DIR, os.path.join(folder, MODULE), ignore=ignore)
        shutil.copytree(os.path.join(ROOT, 'modules', NET) if recorder_http else NET_DIR,
                        os.path.join(folder, NET), ignore=ignore)
        recording_modules = ('recorder',) if recorder_http or with_position_reader else ()
        if recorder_http:
            recording_modules += ('archives',)
        for name in recording_modules:
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name), ignore=ignore)
        shutil.copytree(PROBE_DIR, os.path.join(folder, PROBE), ignore=ignore)
        for name in REAL + ((FILES,) if with_files else ()) + ((GRAPHS,) if with_graphs else ()):
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name), ignore=ignore)
        if with_universal_access:
            shutil.copytree(os.path.join(ROOT, 'modules', 'universal_access'),
                            os.path.join(folder, 'universal_access'), ignore=ignore)
        if with_inference:
            from tests.stand.inference._support import settings_text
            inference = os.path.join(folder, 'inference')
            shutil.copytree(os.path.join(ROOT, 'modules', 'inference'), inference, ignore=ignore)
            with open(os.path.join(inference, 'settings.toml'), 'w', encoding='utf-8') as stream:
                stream.write(settings_text(([{'content': 'ok'}],)))
        if with_files:
            workspace = os.path.join(folder, 'workspace')
            os.makedirs(workspace)
            settings = os.path.join(folder, FILES, 'settings.toml')
            with open(settings, encoding='utf-8') as handle:
                text = handle.read()
            with open(settings, 'w', encoding='utf-8') as handle:
                handle.write(text.replace('override = ""', f'override = {workspace!r}', 1))
        frontend = os.path.join(folder, MODULE, 'frontend')
        os.makedirs(os.path.join(frontend, 'js'), exist_ok=True)
        for name, data in (('index.html', INDEX), (os.path.join('js', 'app.js'), SCRIPT), ('big.bin', BIG)):
            with open(os.path.join(frontend, name), 'wb') as stream:
                stream.write(data)
        _SET[key] = folder
    return _SET[key]


class Response:
    def __init__(self, exchange, status, headers, body):
        self.exchange = exchange
        self.status = status
        self.headers = headers
        self.body = body


class GuiStandCase(SnapshotsAsyncContractCase):
    def bodies(self, kernel, activity_id):
        """Тексты ленты, у писем почтового тула — без строки «от:» и вариантов (решение архитектора 27.10)."""
        from modules.basic_tools.public.api import basic_tools_read_letter
        out = []
        for message in kernel.activities.kernel_get_feed_snapshot_non_atomic(activity_id).messages:
            letter = basic_tools_read_letter(message)
            out.append(letter['text'] if letter is not None else
                       ''.join(chunk.text for chunk in message.chunks if hasattr(chunk, 'text')))
        return out

    #: Табель: оба критические, как в поставке (арх gui §3, арх net §3).
    TABLE = {MODULE: {'critical': True}, NET: {'critical': True}, PROBE: {'critical': False}, ROLES: {'critical': False},
             FILES: {'critical': False}, GRAPHS: {'critical': False}, **{name: {'critical': True} for name in REAL}}
    #: Набор с настоящим модулем файлов (окно файлов: просмотр, правка, папка).
    WITH_FILES = False
    WITH_INFERENCE = False
    WITH_UNIVERSAL_ACCESS = False
    #: Набор с модулем графов (тулы связей окна).
    WITH_GRAPHS = False
    WITH_POSITION_READER = False
    #: Что отвечает «системный браузер» на `webbrowser.open`.
    BROWSER_OPENS = True

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.browser_calls = []
        patcher = unittest.mock.patch('webbrowser.open', side_effect=self._browser_open)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.settings_dir = self.tmp_dir('settings-')
        self.kernel = self.make_snapshot_kernel(kernel_clock_period_ms=CLOCK_PERIOD_MS,
                                                launch=LaunchConfiguration(settings_dir=self.settings_dir))
        folder = module_set(self.WITH_FILES, self.WITH_GRAPHS, with_position_reader=self.WITH_POSITION_READER,
                            with_inference=self.WITH_INFERENCE, with_universal_access=self.WITH_UNIVERSAL_ACCESS)
        self.report = load_modules(self.kernel, folder, self.TABLE)
        self.wire = importlib.import_module('modules.net.wire')
        self.state = importlib.import_module('modules.gui.state')
        self.room_id, self.root = self.room(self.kernel)
        self.assertTrue(await self.wait_for(lambda: self.state.CONTRIBUTIONS is not None), 'скан .gui не прошёл')

    #: Пробник нарочно несёт битый файл `.gui` — это его ожидаемое предупреждение.
    EXPECTED = ('gui.gui_file_invalid', 'gui.viewer_manifest_invalid')

    def assert_no_warnings(self, kernel, allowed=()):
        super().assert_no_warnings(kernel, tuple(allowed) + self.EXPECTED)

    def _browser_open(self, url, *args, **kwargs):
        self.browser_calls.append(url)
        return self.BROWSER_OPENS

    # --- тул ---

    def start_gui(self, *arguments):
        """Запустить `launch_gui` от имени «распознавателя» → id GUI-активности."""
        return self.launch(self.kernel, self.root, 'launch_gui', tuple(arguments))

    def start_gui_room(self, *arguments):
        """Поднять GUI корнем своей комнаты (как старт системы поднимает главную) → (id комнаты, id GUI-активности)."""
        from kernel.entities.activity import ToolLaunchParams
        with as_module('tester'):
            room = self.kernel.activities.kernel_create_tool_room_atomic(
                self.root, ToolLaunchParams('launch_gui', tuple(arguments)))
            info = self.kernel.activities.kernel_get_activity_info_atomic(room)
        return room, info.root_activity_id

    async def gui_up(self, *arguments, port=8080, root=False):
        """Запустить и дождаться слушателя на порту и ссылки в ленте → (id активности, текст ссылки). `root` — GUI
        корнем своей комнаты (агенты стенда тогда живут в ней: `self.gui_room`)."""
        if root:
            self.gui_room, activity_id = self.start_gui_room(('port', str(port)), *arguments)
        else:
            activity_id = self.start_gui(('port', str(port)), *arguments)
        ok = await self.wait_for(lambda: port in self.wire.LISTENERS and len(self.texts(self.kernel, activity_id)) > 1)
        self.assertTrue(ok, f'интерфейс не поднялся: {self.texts(self.kernel, activity_id)}')
        return activity_id, self.texts(self.kernel, activity_id)[-1]

    def token_of(self, activity_id):
        found, server = self.state.SERVERS.try_get(activity_id)
        self.assertTrue(found, 'сервера исполнения нет')
        return server.config.auto_token

    # --- браузер ---

    def send(self, method, path, headers=None, body=b'', *, parts=None, port=8080, client=('127.0.0.1', 50000)):
        return self.wire.connect(port, method, path, headers, body, parts=parts, client=client)

    async def request(self, method, path, headers=None, body=b'', *, parts=None, port=8080,
                      client=('127.0.0.1', 50000)):
        """Запрос → ответ целиком (`Response`)."""
        exchange = self.send(method, path, headers, body, parts=parts, port=port, client=client)
        ok = await self.wait_for(lambda: exchange.finished.is_set())
        self.assertTrue(ok, f'нет ответа на {method} {path}')
        return Response(exchange, exchange.status, dict(exchange.response_headers or {}), bytes(exchange.body))
