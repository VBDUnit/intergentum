#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Генератор ожиданий golden-деревьев движка правил (`tests/golden/rules_engine/<имя>.expect.toml`).

Деревья — исходники `tests/golden/rules_engine/<имя>.toml` (данные). Исходы проверок — ЗДЕСЬ, таблицей, руками:
это намерение автора дерева, а не снимок реализации. Генератор загружает дерево эталонной реализацией ядра,
СВЕРЯЕТ исходы с таблицей (расхождение — ошибка, файл не пишется) и записывает каноническую сериализацию,
прозы и число узлов. После заморозки перегенерация — только вердиктом архитектора (README слоя golden).
Запуск: `python tools/golden_rules_engine.py [--check]` — `--check` не пишет, а сверяет файлы с реализацией.
"""
import datetime
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kernel.kernel import Kernel  # noqa: E402
from kernel.lib import toml_writer  # noqa: E402
from kernel.rules import CheckContext  # noqa: E402

GOLDEN = os.path.join(ROOT, 'tests', 'golden', 'rules_engine')
UTC = datetime.timezone.utc
#: Заголовок лицензии эталонов (как его ставит tools/add_license_headers.py).
HEADER = '# SPDX-License-Identifier: Apache-2.0\n# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)\n'


def _at(hour, minute):
    return datetime.datetime(2026, 9, 26, hour, minute, tzinfo=UTC)


#: имя → (глобальные переменные, [(аргумент, пройдено, now)]).
TREES = {
    'tool_rights_path': ({'working_dir': '/home/user/work'}, [
        ('/home/user/work/notes.md', True, None),
        ('/home/user/work/README.TOML', True, None),
        ('/home/user/work/a/../../etc/passwd.txt', False, None),
        ('/home/user/work/run.exe', False, None),
        ('/tmp/x.md', False, None)]),
    'schedule_1530': ({}, [
        ('любой', True, _at(15, 30)), ('любой', False, _at(15, 29)), ('любой', True, _at(16, 5)),
        ('любой', False, _at(9, 0)), ('любой', True, _at(23, 59))]),
    'nested_negations': ({}, [('abc!', True, None), ('abzzc!', False, None), ('abc', False, None),
                              ('xbc!', False, None)]),
    'numbers_in_text': ({}, [('a1 b2 c3', True, None), ('нет чисел', False, None), ('1 2 3 4 5 6', False, None),
                             ('x -50 y 10', False, None), ('v 99.5', True, None)]),
    'words_and_normalizers': ({}, [('обычный текст', True, None), ('мой ПАРОЛЬ', False, None),
                                   ('мой пaрoль', False, None), ('tokenы', True, None)]),
}


def build(kernel):
    rules = kernel.rules
    set_act = kernel.acts.kernel_get_act_atomic('global.var.set')
    out = {}
    for name, (variables, checks) in TREES.items():
        for variable, value in variables.items():
            set_act.run(variable, value)
        with open(os.path.join(GOLDEN, f'{name}.toml'), encoding='utf-8') as handle:
            tree = rules.kernel_parse_assertion_tree_non_atomic(handle.read(), format='toml', strict=True)
        rows = []
        for argument, passes, now in checks:
            result = tree.check(argument, CheckContext(now=now))
            if (result is True) != passes:
                raise SystemExit(f'{name}: {argument!r} → {result!r}, по таблице ожидалось «пройдено={passes}»')
            row = {'argument': argument, 'passes': passes}
            if now is not None:
                row['now'] = now
            rows.append(row)
        expect = {'canonical': rules.kernel_serialize_assertion_tree_non_atomic(tree, format='toml'),
                  'prose': {'ru': tree.prose('ru'), 'en': tree.prose('en')}, 'node_count': tree.node_count}
        if variables:
            expect['globals'] = dict(variables)
        expect['checks'] = rows
        out[name] = HEADER + '# Ожидания golden-дерева: генерирует tools/golden_rules_engine.py (эталон — данные).\n' + \
            toml_writer.dumps(expect)
    return out


def main(argv):
    check = '--check' in argv
    kernel = Kernel()
    try:
        files = build(kernel)
    finally:
        kernel.shutdown()
    differs = []
    for name, text in files.items():
        path = os.path.join(GOLDEN, f'{name}.expect.toml')
        if check:
            try:
                with open(path, encoding='utf-8') as handle:
                    if handle.read() != text:
                        differs.append(name)
            except FileNotFoundError:
                differs.append(name)
        else:
            with open(path, 'w', encoding='utf-8') as handle:
                handle.write(text)
    if differs:
        print('расходятся с реализацией:', ', '.join(differs))
        return 1
    print('проверено' if check else 'записано', len(files))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
