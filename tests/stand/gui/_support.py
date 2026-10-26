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
_SET = []


def module_set():
    """Папка набора: копия модуля gui (с фронтендом стенда) и подставной `net` — одна на процесс тестов."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='gui-stand-')
        atexit.register(shutil.rmtree, folder, True)
        ignore = shutil.ignore_patterns('__pycache__', 'tests')
        shutil.copytree(SOURCE_DIR, os.path.join(folder, MODULE), ignore=ignore)
        shutil.copytree(NET_DIR, os.path.join(folder, NET), ignore=ignore)
        shutil.copytree(PROBE_DIR, os.path.join(folder, PROBE), ignore=ignore)
        for name in REAL:
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name), ignore=ignore)
        frontend = os.path.join(folder, MODULE, 'frontend')
        os.makedirs(os.path.join(frontend, 'js'), exist_ok=True)
        for name, data in (('index.html', INDEX), (os.path.join('js', 'app.js'), SCRIPT), ('big.bin', BIG)):
            with open(os.path.join(frontend, name), 'wb') as stream:
                stream.write(data)
        _SET.append(folder)
    return _SET[0]


def release_packages():
    """Отпустить пакеты `modules.<имя>`, загруженные из папки набора стенда: правило ядра «одна папка на процесс» иначе
    не даст соседним стендам (распознавателя, пересылки, базовых тулов, ролей, `net`) загрузить те же модули из своих
    папок в том же процессе тестов. Следующий тест стенда gui загрузит их заново из своей папки."""
    import sys
    if not _SET:
        return
    folder = os.path.realpath(_SET[0]) + os.sep
    root = sys.modules.get('modules')
    # Сначала решить по всем (место — из спецификации модуля, без обращения к пути пакета), потом убрать.
    doomed = []
    for name, module in list(sys.modules.items()):
        if not name.startswith('modules.'):
            continue
        spec = getattr(module, '__spec__', None)
        places = list((spec.submodule_search_locations or ()) if spec is not None and
                      spec.submodule_search_locations is not None else ())
        places.append(getattr(spec, 'origin', None) or '')
        if any(place and os.path.realpath(place).startswith(folder) for place in places):
            doomed.append((name, module))
    for name, module in doomed:
        sys.modules.pop(name, None)
        if name.count('.') == 1 and root is not None and getattr(root, name.split('.')[1], None) is module:
            delattr(root, name.split('.')[1])


class Response:
    def __init__(self, exchange, status, headers, body):
        self.exchange = exchange
        self.status = status
        self.headers = headers
        self.body = body


class GuiStandCase(SnapshotsAsyncContractCase):
    #: Табель: оба критические, как в поставке (арх gui §3, арх net §3).
    TABLE = {MODULE: {'critical': True}, NET: {'critical': True}, PROBE: {'critical': False}, ROLES: {'critical': False},
             **{name: {'critical': True} for name in REAL}}
    #: Что отвечает «системный браузер» на `webbrowser.open`.
    BROWSER_OPENS = True

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.browser_calls = []
        patcher = unittest.mock.patch('webbrowser.open', side_effect=self._browser_open)
        patcher.start()
        self.addCleanup(patcher.stop)
        # Первой — значит, последней из уборок: после остановки ядра (выгрузка модулей ещё зовёт их код).
        self.addCleanup(release_packages)
        self.kernel = self.make_snapshot_kernel(kernel_clock_period_ms=CLOCK_PERIOD_MS)
        self.report = self.kernel.modules.kernel_load_modules_non_atomic(module_set(), self.TABLE)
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
