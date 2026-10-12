# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Раскладка дамми-модуля соответствует протоколу модуля (навык `modules` §3–§4).

Дамми-модуль — образец формата и первый испытуемый менеджера модулей (заход 1.13); если его раскладка
поедет, поедет и образец, по которому пишут настоящие модули. Проверяется без импорта `main.py`:
файл разбирается в AST — исполнять код модуля вне ядра нечем и незачем (`ctx` даёт ядро).
"""
import ast
import os
import tomllib

from tests.base import ROOT, FmaosTestCase

MODULE_DIR = os.path.join(ROOT, 'tests', '_dummies', 'dummy_module')

#: Восемь функций протокола с точными именами параметров (`modules` §4): ядро находит их по имени
#: и зовёт напрямую; расхождение имени или набора параметров — ошибка загрузки модуля.
PROTOCOL = {
    'init': ['ctx'],
    'unload': ['ctx'],
    'get_i_state': ['ctx', 'capture', 'tool_activities'],
    'get_p_state': ['ctx', 'capture', 'tool_activities', 'prev_i', 'prev_p_list'],
    'restore_state': ['ctx', 'i_state', 'p_state_list', 'load_params'],
    'get_tool_i_state': ['ctx', 'capture', 'tool_activity'],
    'get_tool_p_state': ['ctx', 'capture', 'tool_activity', 'prev_i', 'prev_p_list'],
    'restore_tool_state': ['ctx', 'tool_activity', 'i_state', 'p_states', 'load_params'],
}

#: Подпапки тел сущностей, которые образец обязан показывать (`modules` §3).
BODY_DIRS = ('tools', 'acts', 'handlers')


def _main_tree():
    with open(os.path.join(MODULE_DIR, 'main.py'), encoding='utf-8') as f:
        return ast.parse(f.read())


class DummyModuleLayoutTest(FmaosTestCase):
    """Формат папки дамми-модуля."""

    def test_settings_has_valid_module_section(self):
        """`settings.toml` читается `tomllib` и несёт секцию `[module]` с каноническим именем (060)."""
        path = os.path.join(MODULE_DIR, 'settings.toml')
        self.assertTrue(os.path.exists(path), 'у модуля нет settings.toml')
        with open(path, 'rb') as f:
            conf = tomllib.load(f)
        self.assertIn('module', conf, 'в settings.toml нет секции [module]')
        section = conf['module']
        self.assertEqual(section.get('name'), 'dummy')
        self.assertIsInstance(section.get('priority'), int)
        self.assertEqual(section.get('requires_modules'), [])
        self.assertIs(section.get('disabled'), False)

    def test_eight_protocol_functions_present(self):
        """В `main.py` — ровно восемь функций протокола, с теми именами параметров, что ждёт ядро."""
        defs = {n.name: n for n in _main_tree().body if isinstance(n, ast.FunctionDef)}
        self.assertEqual(set(defs), set(PROTOCOL), 'набор функций уровня модуля в main.py — не протокол')
        for name, params in PROTOCOL.items():
            node = defs[name]
            actual = [a.arg for a in node.args.args]
            self.assertEqual(actual, params, f'параметры {name} расходятся с протоколом')
            self.assertEqual(node.args.defaults, [], f'{name}: у функций протокола нет значений по умолчанию')

    def test_protocol_functions_are_synchronous(self):
        """Все восемь — синхронные (`modules` §4); асинхронной среди них не бывает."""
        for node in _main_tree().body:
            self.assertNotIsInstance(
                node, ast.AsyncFunctionDef, 'функция протокола не может быть async — их зовёт ядро синхронно'
            )

    def test_main_holds_no_bodies(self):
        """`main.py` — только протокол и регистрации: ни классов, ни лишних функций уровня модуля (§3)."""
        for node in _main_tree().body:
            self.assertNotIsInstance(node, ast.ClassDef, 'класса в main.py модуля не существует (modules §3, п.1)')

    def test_body_directories_exist(self):
        """Подпапки тел сущностей на месте — образец показывает, куда кладутся тела (§3)."""
        for name in BODY_DIRS:
            path = os.path.join(MODULE_DIR, name)
            self.assertTrue(os.path.isdir(path), f'нет подпапки {name}/')
            self.assertTrue(
                os.path.exists(os.path.join(path, '__init__.py')), f'{name}/ не является пакетом (нет __init__.py)'
            )

    def test_dummy_does_nothing(self):
        """Дамми ничего не делает: каждая из восьми функций — только docstring и `return None` (§3, аттрактор)."""
        for node in _main_tree().body:
            if not isinstance(node, ast.FunctionDef):
                continue
            body = [s for s in node.body if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))]
            self.assertEqual(len(body), 1, f'{node.name}: тело дамми — одна инструкция')
            self.assertIsInstance(body[0], ast.Return, f'{node.name}: тело дамми — только return')
            self.assertIsNone(
                getattr(body[0].value, 'value', 'not-none'), f'{node.name}: дамми возвращает None'
            )
