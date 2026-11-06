# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Чистые части модуля смоук-прогонов (ТЗ `TZ_module_smoke` §12, слой без ядра): разбор `scenario.toml` и проверки
до запуска (§2), файлы копии по шаблону и табель (§4.3, §5), разговор и ответ «человека» (§7), исход и сводка (§9)."""
import tomllib
import unittest

from kernel.entities.chunks import TextChunk
from modules.diag_smoke import human, state, summary, templates
from modules.diag_smoke.scenario import (FileArgument, ROOT_AGENT, ROOT_TOOL, ScenarioError, check_script, inside,
                                    parse)

FOLDER = '/scenarios/echo'


def _parse(text, timeout=1800):
    return parse(FOLDER, text.encode('utf-8'), timeout)


class ScenarioParseTest(unittest.TestCase):
    def test_minimal_scenario_has_the_concierge_at_the_root_and_the_default_deadline(self):
        scenario = _parse('name = "echo"\n')
        self.assertEqual((scenario.root.kind, scenario.root.role), (ROOT_AGENT, 'concierge'))
        self.assertEqual(scenario.timeout_sec, 1800)
        self.assertEqual(scenario.title, 'echo')
        self.assertEqual(scenario.script_path, '/scenarios/echo/script.ty')

    def test_a_tool_root_takes_its_arguments_and_files_from_the_scenario_folder(self):
        scenario = _parse('name = "g"\n[root]\nkind = "tool"\nname = "graph_io"\n[root.args]\n'
                          'graph = { file = "graph.yaml" }\nmode = "x"\n')
        self.assertEqual(scenario.root.kind, ROOT_TOOL)
        self.assertEqual(scenario.root.args, (('graph', FileArgument('/scenarios/echo/graph.yaml')), ('mode', 'x')))

    def test_expectations_are_read(self):
        scenario = _parse('name = "e"\n[expect]\nfiles = ["a/b.txt"]\nlast_answer_contains = "готово"\n')
        self.assertEqual((scenario.expect_files, scenario.expect_phrase), (('a/b.txt',), 'готово'))

    def test_every_broken_scenario_is_refused_with_a_reason(self):
        for text in ('', 'name = 5\n', 'name = "эхо"\n', 'name = "a"\nextra = 1\n', 'name = "a"\ntimeout_sec = 0\n',
                     'name = "a"\n[root]\nkind = "room"\n', 'name = "a"\n[root]\nkind = "agent"\nrole = ""\n',
                     'name = "a"\n[root]\nkind = "tool"\n', 'name = "a"\n[root]\nkind = "agent"\nname = "x"\n',
                     'name = "a"\n[root]\nkind = "tool"\nname = "t"\n[root.args]\ng = { file = "../x" }\n',
                     'name = "a"\n[expect]\nfiles = ["../../etc/passwd"]\n', 'name = "a"\n[expect]\nwhat = 1\n',
                     'name = "a" = b'):
            with self.subTest(text=text), self.assertRaises(ScenarioError):
                _parse(text)

    def test_a_file_outside_the_scenario_folder_is_refused(self):
        self.assertEqual(inside(FOLDER, 'a/b'), '/scenarios/echo/a/b')
        for path in ('/etc/passwd', '../echo2/x', ''):
            with self.subTest(path=path), self.assertRaises(ScenarioError):
                inside(FOLDER, path)

    def test_a_script_without_the_agent_entry_is_refused(self):
        check_script('def agent(request):\n    return "x"\n')
        with self.assertRaises(ScenarioError):
            check_script('def human(conversation):\n    return "CLOSE"\n')


class TemplatesTest(unittest.TestCase):
    def test_inference_has_only_the_scenario_provider_enabled(self):
        parsed = tomllib.loads(templates.inference('/s/script.ty', ('lmstudio', 'openrouter')))
        self.assertEqual(parsed['default_provider'], 'scenario')
        self.assertEqual(parsed['providers']['scenario']['extra'], {'script': '/s/script.ty'})
        self.assertEqual(parsed['providers']['lmstudio'], {'enabled': False})
        self.assertEqual(parsed['providers']['openrouter'], {'enabled': False})

    def test_bootstrap_root_agent_and_tool_with_a_file_argument(self):
        agent = _parse('name = "a"\n[root]\nrole = "analyst"\n').root
        self.assertEqual(tomllib.loads(templates.bootstrap(agent, {}))['root'],
                         {'kind': 'agent', 'role': 'analyst', 'task': ''})
        tool = _parse('name = "g"\n[root]\nkind = "tool"\nname = "graph_io"\n[root.args]\n'
                      'graph = { file = "graph.yaml" }\n').root
        text = 'nodes:\n  - name: a\n    role: analyst\n'
        root = tomllib.loads(templates.bootstrap(tool, {'/scenarios/echo/graph.yaml': text}))['root']
        self.assertEqual(root, {'kind': 'tool', 'name': 'graph_io', 'task': '', 'args': {'graph': text}})

    def test_a_value_that_cannot_be_a_literal_is_refused(self):
        with self.assertRaises(templates.TemplateError):
            templates.files("/home/o'neil/run/workdir")
        tool = _parse('name = "g"\n[root]\nkind = "tool"\nname = "t"\n[root.args]\ng = { file = "g.yaml" }\n').root
        with self.assertRaises(templates.TemplateError):
            templates.bootstrap(tool, {'/scenarios/echo/g.yaml': "a\n'''b\n"})

    def test_the_small_files_parse_into_what_they_mean(self):
        self.assertEqual(tomllib.loads(templates.files('/r/workdir')), {'working_dir': {'override': '/r/workdir'}})
        self.assertEqual(tomllib.loads(templates.roles()), {'scan': {'include_working_dir': True}})
        self.assertEqual(tomllib.loads(templates.recorder()), {'record': {'autostart': True}})
        self.assertEqual(tomllib.loads(templates.disabled_module()), {'module': {'disabled': True}})
        self.assertEqual(tomllib.loads(templates.kernel('/r/swap', '/r/local.bin')),
                         {'block_swap_dir': '/r/swap', 'protected_settings_key_path': '/r/local.bin'})

    def test_the_module_table_switches_only_gui_criticality(self):
        table = '[files]\ncritical = true\n\n[gui]\ncritical = true\n\n[gui.files]\n"a.py" = "1992"\n'
        result = tomllib.loads(templates.modules_table(table))
        self.assertFalse(result['gui']['critical'])
        self.assertTrue(result['files']['critical'])
        self.assertEqual(result['gui']['files'], {'a.py': '1992'})
        for broken in ('[files]\ncritical = true\n', table + '[gui]\ncritical = true\n'):
            with self.subTest(broken=broken), self.assertRaises(templates.TemplateError):
                templates.modules_table(broken)


class ParallelTest(unittest.TestCase):
    def test_runs_take_places_up_to_the_limit_and_give_them_back(self):
        state.reset()
        self.addCleanup(state.reset)
        self.assertTrue(state.enter_run(2))
        self.assertTrue(state.enter_run(2))
        self.assertFalse(state.enter_run(2), 'третий при пределе 2 — отказ')
        state.leave_run()
        self.assertTrue(state.enter_run(2), 'место вернулось')


class HumanTest(unittest.TestCase):
    def test_conversation_is_blocks_in_order_and_empty_at_start(self):
        self.assertEqual(human.conversation([]), '')
        self.assertEqual(human.conversation([('human', 'привет'), ('system', 'Ответ:\nготово')]),
                         'human:\nпривет\n\nsystem:\nОтвет:\nготово\n\n')

    def test_a_reply_is_one_line(self):
        self.assertEqual(human.reply_of(TextChunk('сделай отчёт')), 'сделай отчёт')
        self.assertEqual(human.reply_of([TextChunk('WAIT')]), human.WAIT)
        for result in (TextChunk(''), TextChunk('a\nb'), [TextChunk('a'), TextChunk('b')], []):
            with self.subTest(result=result), self.assertRaises(ScenarioError):
                human.reply_of(result)


class SummaryTest(unittest.TestCase):
    def test_bootlog_warnings_are_the_loud_lines(self):
        text = ('18:03:06.534 | kernel | INFO | kernel.boot | создан lock\n'
                '18:03:06.535 | kernel | WARNING | kernel.x | что-то\n'
                '--:--:--.--- | kernel | ERROR | kernel.y | плохо\n')
        self.assertEqual(len(summary.bootlog_warnings(text, 10)), 2)
        self.assertEqual(len(summary.bootlog_warnings(text, 1)), 1)

    def test_the_summary_shows_the_human_the_answered_lines_and_the_last_line(self):
        turns = [('human', 'задача'), ('system', 'права'), ('system', 'проза роли'), ('system', 'вопрос'),
                 ('human', 'ответ'), ('system', 'итог')]
        self.assertEqual(summary.shown(turns, {3}), frozenset({0, 3, 4, 5}))
        text = summary.render(summary.Facts('E', 'f', 't', turns=turns, shown=summary.shown(turns, {3})), 'en', 80)
        self.assertNotIn('права', text)
        self.assertIn('in conversation.md: 2', text)
        self.assertIn('## human\n\nзадача', summary.conversation_text(turns, 'en'))

    def test_the_summary_tells_the_disk_space_of_the_runs(self):
        facts = summary.Facts('E', '/w/smoke_runs/e_1', 't', run_bytes=3 * 1048576, all_bytes=92 * 1048576,
                              runs_dir='/w/smoke_runs')
        self.assertIn('the new run takes 3.0 MB; all runs in `/w/smoke_runs` together take 92.0 MB',
                      summary.render(facts, 'en', 80))

    def test_outcome_by_exit_code_and_expectations(self):
        scenario = _parse('name = "e"\n[expect]\nfiles = ["r.txt"]\nlast_answer_contains = "1992"\n')
        met = summary.expectations(scenario, {'r.txt'}, 'ответ 1992')
        self.assertEqual(summary.outcome_of(0, met), summary.PASSED)
        self.assertEqual(summary.outcome_of(1, met), summary.FAILED)
        missed = summary.expectations(scenario, set(), 'ответ')
        self.assertEqual([done for _kind, _what, done in missed], [False, False])
        self.assertEqual(summary.outcome_of(0, missed), summary.FAILED)

    def test_the_summary_names_the_outcome_the_conversation_and_the_paths(self):
        turns = [('human', 'привет'), ('system', 'x' * 50)]
        facts = summary.Facts('Эхо', '/w/smoke_runs/echo_1', '/w/smoke_runs/echo_1/workdir/recordings',
                              outcome=summary.PASSED, exit_code=0, turns=turns, shown=summary.shown(turns, ()),
                              files=(('r.txt', 5),))
        text = summary.render(facts, 'ru', 80)
        self.assertIn('прошёл', text)
        self.assertIn('**человек:** привет', text)
        self.assertIn('`r.txt` — 5', text)
        self.assertIn('/w/smoke_runs/echo_1/workdir/recordings', text)
        long_line = summary.Facts('E', 'f', 't', turns=[('system', 'y' * 200)], shown=frozenset({0}))
        self.assertIn('… (cut)', summary.render(long_line, 'en', 80), 'длинная реплика обрезается с пометкой')


if __name__ == '__main__':
    unittest.main()
