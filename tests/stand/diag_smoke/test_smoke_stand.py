# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тул `run_smoke_scenario` на стенде (ТЗ `TZ_module_smoke` §12): настоящая копия системы (`python -m launch.main` над
настоящей папкой модулей), сценарная модель в копии и «человек» здесь — оба на настоящем TyphonLight.

Эхо-сценарий: консьерж отвечает человеку фразой, человек на неё закрывает разговор → `passed`, папка прогона со всем,
что обещано. Срок кончился → «не дождались», процесса нет. Сломанный «человек» → отказ до папки прогона. Режим `user` —
файлы пользователя едут, кроме модулей смоука и защищённых настроек. Отмена тула посреди разговора — процесса нет."""
import os
import tomllib

from tests._support.processes import process_alive
from tests.base import ROOT
from tests.stand.diag_smoke._support import RUN_DEADLINE, SmokeStandCase, TESTER, as_module

ECHO_TOML = 'name = "echo"\ntitle = "Echo"\ntimeout_sec = 180\n[expect]\nlast_answer_contains = "1992"\n'
#: Консьерж отвечает одной фразой; человек ждёт, пока она придёт, и закрывает разговор. Стартовая лента корня (права,
#: проза роли) приходит раньше — на неё человек отвечает WAIT.
ECHO_SCRIPT = '''def agent(request):
    return "Hello, human! The answer is 1992."

def human(conversation):
    if conversation == "":
        return "Say hello"
    if "Hello, human!" in conversation:
        return "CLOSE"
    return "WAIT"
'''


class EchoTest(SmokeStandCase):
    async def test_the_echo_example_passes_and_leaves_a_run_folder(self):
        """Пример сценария из поставки (`modules/diag_smoke/examples/echo`) — как есть."""
        example = os.path.join(ROOT, 'modules', 'diag_smoke', 'examples', 'echo')
        with open(os.path.join(example, 'scenario.toml'), encoding='utf-8') as stream:
            toml = stream.read()
        with open(os.path.join(example, 'script.ty'), encoding='utf-8') as stream:
            script = stream.read()
        answer = await self.run_scenario(self.scenario('echo', toml, script))
        self.assertIn('passed', answer)
        self.assertIn('Hello, human! The answer is 1992.', answer, 'ответ консьержа — в разговоре сводки')
        [folder] = self.run_folders('echo')
        for part in ('settings/kernel/settings.toml', 'settings/modules/inference/settings.toml',
                     'settings/modules/gui/settings.toml', 'modules_table.toml', 'bootlog.txt', 'summary.md',
                     'workdir/recordings', 'scenario/scenario.toml', 'scenario/script.ty'):
            self.assertTrue(os.path.exists(os.path.join(folder, part)), part)
        with open(os.path.join(folder, 'settings', 'modules', 'diag_smoke', 'settings.toml'), 'rb') as stream:
            self.assertTrue(tomllib.load(stream)['module']['disabled'], 'смоук внутри смоука выключен')
        with open(os.path.join(folder, 'settings', 'modules', 'inference', 'settings.toml'), 'rb') as stream:
            script = tomllib.load(stream)['providers']['scenario']['extra']['script']
        self.assertEqual(script, os.path.join(folder, 'scenario', 'script.ty'), 'копия читает скрипт из папки прогона')
        self.assertIn('the new run takes', answer)
        with open(os.path.join(folder, 'modules_table.toml'), 'rb') as stream:
            self.assertFalse(tomllib.load(stream)['gui']['critical'])
        with open(os.path.join(folder, 'summary.md'), encoding='utf-8', newline='') as stream:
            self.assertEqual(stream.read(), answer)
        self.assertLess(len(answer), 8000, 'стартовая лента корня — в conversation.md, не в сводке')
        with open(os.path.join(folder, 'conversation.md'), encoding='utf-8', newline='') as stream:
            whole = stream.read()
        self.assertIn('Say hello', whole)
        self.assertIn('# Role', whole, 'весь разговор — со стартовой лентой корня')


class TimeoutTest(SmokeStandCase):
    async def test_a_scenario_that_never_closes_is_not_waited_for(self):
        script = 'def agent(request):\n    return "ok"\n\ndef human(conversation):\n' \
                 '    if conversation == "":\n        return "Say hello"\n    return "WAIT"\n'
        answer = await self.run_scenario(self.scenario('slow', 'name = "slow"\ntimeout_sec = 3\n', script))
        self.assertIn('timed out', answer)
        self.assertTrue(self.notifications(self.kernel, code='diag_smoke.run_timed_out'))
        started = self.notifications(self.kernel, code='diag_smoke.run_started')
        pid = started[-1].payload['pid']
        self.assertFalse(process_alive(pid), 'копия снесена')


class BrokenHumanTest(SmokeStandCase):
    async def test_a_human_that_fails_is_refused_before_the_run_folder(self):
        script = 'def agent(request):\n    return "ok"\n\ndef human(conversation):\n    return 1 / 0\n'
        answer = await self.run_scenario(self.scenario('broken', 'name = "broken"\n', script))
        self.assertIn('scenario error', answer)
        self.assertEqual(self.run_folders('broken'), [], 'копия не запускалась — папки прогона нет')
        self.assertTrue(self.notifications(self.kernel, code='diag_smoke.scenario_failed'))

    async def test_a_scenario_without_the_agent_entry_is_refused(self):
        answer = await self.run_scenario(self.scenario('noagent', 'name = "noagent"\n',
                                              'def human(conversation):\n    return "CLOSE"\n'))
        self.assertIn('agent(request)', answer)
        self.assertEqual(self.run_folders('noagent'), [])


class UserSettingsTest(SmokeStandCase):
    async def test_user_files_travel_except_the_managed_ones_and_the_protected_settings(self):
        for module, text in (('compress', '[x]\ny = 1992\n'), ('inference', 'default_provider = "mine"\n')):
            os.makedirs(os.path.join(self.user_dir, 'modules', module))
            with open(os.path.join(self.user_dir, 'modules', module, 'settings.toml'), 'w', encoding='utf-8') as out:
                out.write(text)
        with open(os.path.join(self.user_dir, 'modules', 'compress', 'settings.bin'), 'wb') as out:
            out.write(b'\x09\x05')
        answer = await self.run_scenario(self.scenario('user', ECHO_TOML.replace('"echo"', '"user"'), ECHO_SCRIPT), 'user')
        [folder] = self.run_folders('user')
        modules = os.path.join(folder, 'settings', 'modules')
        with open(os.path.join(modules, 'compress', 'settings.toml'), encoding='utf-8') as stream:
            self.assertEqual(stream.read(), '[x]\ny = 1992\n', 'файл пользователя — как есть')
        self.assertFalse(os.path.exists(os.path.join(modules, 'compress', 'settings.bin')))
        with open(os.path.join(modules, 'inference', 'settings.toml'), 'rb') as stream:
            self.assertEqual(tomllib.load(stream)['default_provider'], 'scenario', 'у модулей смоука — его файл')
        self.assertIn('passed', answer)


class ParallelTest(SmokeStandCase):
    async def test_a_third_run_at_once_is_refused(self):
        script = 'def agent(request):\n    return "ok"\n\ndef human(conversation):\n' \
                 '    if conversation == "":\n        return "Say hello"\n    return "WAIT"\n'
        folders = [self.scenario(f'p{index}', f'name = "p{index}"\ntimeout_sec = 20\n', script) for index in range(3)]
        launched = [self.start(folder) for folder in folders]
        for activity_id in launched:
            await self.wait_gone(self.kernel, activity_id, RUN_DEADLINE)
        answers = [self.answer_of(activity_id) for activity_id in launched]
        refused = [answer for answer in answers if 'smoke runs are going on already' in answer]
        self.assertEqual(len(refused), 1, answers)
        self.assertEqual(sum('timed out' in answer for answer in answers), 2)


class CancelTest(SmokeStandCase):
    async def test_cancelling_the_tool_mid_run_demolishes_the_copy(self):
        script = 'def agent(request):\n    return "ok"\n\ndef human(conversation):\n' \
                 '    if conversation == "":\n        return "Say hello"\n    return "WAIT"\n'
        activity_id = self.start(self.scenario('cancel', 'name = "cancel"\n', script))
        self.assertTrue(await self.wait_for(lambda: self.notifications(self.kernel, code='diag_smoke.run_started'),
                                            RUN_DEADLINE))
        pid = self.notifications(self.kernel, code='diag_smoke.run_started')[-1].payload['pid']
        with as_module(TESTER):
            self.kernel.activities.kernel_delete_activity_atomic(activity_id)
        self.assertTrue(await self.wait_for(lambda: not process_alive(pid), RUN_DEADLINE), 'копия снесена отменой')
