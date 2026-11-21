# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля записи и перемотки (ТЗ `TZ_module_recorder` §13): настоящее ядро с менеджером тулов и
снимками, настоящий модуль `modules/recorder` из набора одного модуля (копия папки — одна на процесс тестов).
Рабочая папка — глобальная `working_dir` во временной папке теста (её обычно ведёт модуль файлов; здесь его нет).
Публичные функции модуля тест зовёт дверями ядра, как это делает gui (`context` — словарь окна).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import shutil
import tempfile

from tests._support.frames import as_module
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import A, ToolsAsyncContractCase, as_activity

__all__ = ('RecorderStandCase', 'MODULE', 'as_module', 'as_activity', 'A')

MODULE = 'recorder'
SOURCE_DIR = os.path.join(ROOT, 'modules', MODULE)
_SET = []


def module_set():
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-recorder-')
        atexit.register(shutil.rmtree, folder, True)
        shutil.copytree(SOURCE_DIR, os.path.join(folder, MODULE), ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SET.append(folder)
    return _SET[0]


class RecorderStandCase(ToolsAsyncContractCase):
    #: Текст текущего файла настроек модуля в папке настроек стенда (`None` — без папки настроек, умолчания).
    SETTINGS_TEXT = None

    async def asyncSetUp(self):
        await super().asyncSetUp()
        if self.SETTINGS_TEXT is None:
            self.kernel = self.make_tools_kernel()
        else:
            from kernel.launch_config import LaunchConfiguration
            from tests._support.settings import current_settings_path
            settings_dir = self.tmp_dir('settings-')
            path = current_settings_path(settings_dir, MODULE)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as f:
                f.write(self.SETTINGS_TEXT)
            self.kernel = self.make_tools_kernel(launch=LaunchConfiguration(settings_dir=settings_dir))
        self.acts = self.kernel.activities
        self.work = self.tmp_dir()
        with as_module('files'):
            self.kernel.globals.kernel_global_set_atomic('working_dir', self.work)
        self.report = self.load_recording_modules()
        self.room_id, self.root = self.room(self.kernel)
        self.state = self.module('state')
        self.window = {'gui': 'gui_test', 'session': 'window-1', 'language': 'ru'}
        model = self.module('model')
        self.assertTrue(await self.wait_for(lambda: model.get(model.STORAGE) is not None, 5), 'скан записей не прошёл')

    def load_recording_modules(self):
        return load_modules(self.kernel, module_set(), {MODULE: {'critical': True}})

    async def asyncTearDown(self):
        """Штатное завершение — с `unload` модуля: после него ни одной регистрации, снятой ядром за модуль."""
        if self.kernel.is_alive():
            if self.state.RECORDING.get() is not None:
                await self.call('recorder_stop_recording')
            if self.paused():
                self.resume()
            await self.kernel.kernel_shutdown_async()
            self.assertFalse(self.notifications(self.kernel, code='modules.registration_auto_removed'))
        await super().asyncTearDown()

    @staticmethod
    def module(name):
        import importlib
        return importlib.import_module(f'modules.{MODULE}.{name}')

    @property
    def root_dir(self):
        return os.path.join(self.work, 'recordings')

    async def call(self, function, *args):
        """Публичная функция модуля дверью ядра по классу из реестра (как обязательная процедура соседа)."""
        from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC
        modules = self.kernel.modules
        with as_module('tester'):
            info = next(item for item in modules.kernel_get_module_public_functions_atomic(MODULE)
                        if item.name == function)
            if info.function_class == FUNCTION_ASYNC:
                return await modules.kernel_call_module_function_async(MODULE, function, *args)
            if info.function_class == FUNCTION_ATOMIC:
                return modules.kernel_call_module_function_atomic(MODULE, function, *args)
            return modules.kernel_call_module_function_non_atomic(MODULE, function, *args)

    async def tab(self, op, args=None, window=None):
        return await self.call('gui_custom_tab_call', 'timeline', op, args, window or self.window)

    def say(self, text, activity_id=None, author=None):
        return self.add(self.kernel, activity_id or self.root, text, author=author)

    def paused(self):
        with as_module('tester'):
            return self.kernel.globals.kernel_is_world_paused_atomic()

    def resume(self):
        with as_module('tester'):
            self.kernel.globals.kernel_resume_world_atomic()

    def files(self, recording):
        folder = os.path.join(self.root_dir, recording)
        return sorted(name for name in os.listdir(folder) if name.endswith('.frame'))

    async def record_some(self, texts=('раз', 'два', 'три')):
        """Запись с изменениями мира между кадрами → id записи (остановлена)."""
        recording = await self.call('recorder_start_recording')
        session = self.state.RECORDING.get()
        for text in texts:
            await self.wait_for(lambda: False, 0.35)     # тишина: пустые кадры между изменениями (пропуски номеров)
            before = session.frames
            self.say(text)
            self.assertTrue(await self.wait_for(lambda: session.frames > before, 5), 'кадр с изменением не записан')
        await self.call('recorder_stop_recording')
        return recording
