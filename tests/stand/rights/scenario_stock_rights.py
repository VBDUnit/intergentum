# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Права стоковых ролей и прав окон GUI своих модулей — настоящие ограничения (решение владельца 02.11: «безобидных
аргументов не бывает»; разбор прав — рабочий файл `rights_constraints.md`, шаблоны части В).

Стенд грузит все модули (кроме видео-аудио — его права пишет его модуль) и проверяет каждое право каждого файла:
- `const.true` нет нигде, каждое ограничение загружается строго (как его загрузит распознаватель);
- по каждому аргументу — не меньше пяти легитимных значений проходят, не меньше пяти нелегитимных отвергаются, краевые
  значения — по своей стороне границы;
- умолчание необязательного аргумента тула проходит ограничение (иначе право отвергнет вызов без аргумента —
  проверяется то значение, которое получит тул).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import io
import json
import os
import shutil
import tempfile
import zipfile
from types import SimpleNamespace
from unittest.mock import patch

from kernel.entities.activity import AgentActivityParams, RoomActivity, ToolLaunchParams
from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.message import Message, ServiceAuthor
from kernel.launch_config import LaunchConfiguration
from kernel.lib.strict_yaml import loads
from kernel.rules import CheckContext
from tests._support import world
from tests._support.frames import as_activity, as_module
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase

#: Файлы прав ролей своих модулей (от `modules/`): каждое ограничение — настоящее.
FILES = ('roles/.roles/concierge.md', 'roles/.roles/skill_author.md', 'roles/.roles/worker.md',
         'roles/.roles/reviewer.md')
#: Права окна интерфейса своих модулей: человеку в окне можно всё (решение владельца 03.11) — `const.true` везде.
WINDOW_FILES = ('roles/.gui/rights/roles.yaml', 'skills/.gui/rights/skills.yaml', 'compress/.gui/rights/compress.yaml',
                'basic_tools/.gui/rights/settings.yaml', 'files/.gui/rights/files.yaml')
#: Утверждение «вызов разрешил человек» (модуль gui).
CONFIRM = 'gui.user_confirmed'

LONG = 'x' * 4400



def _graph(nodes, links):
    """Описание статичного графа: узлы и связи — строки YAML."""
    return 'nodes:\n' + ''.join(nodes) + 'links:\n' + ''.join(links)


def _agent(name, role=None, extra=None):
    text = f'  - name: {name}\n' + (f'    role: {role}\n' if role else '    prompt: "Do the step."\n')
    return text + (f'    additional_roles: [{extra}]\n' if extra else '')


def _program(name, tool='script_node_python_simple'):
    return f'  - name: {name}\n    node: {tool}\n    script: "message.upper()"\n'


def _link(first, second, direction='both'):
    return f'  - between: ["{first}", "{second}"]\n    direction: {direction}\n    description: work\n'


SELF = '{{self}}'
GRAPHS_OK = [
    _graph([_agent('writer', 'worker'), _agent('check', 'reviewer')], [_link(SELF, 'writer'), _link('writer', 'check')]),
    _graph([_agent('writer'), _program('length')], [_link(SELF, 'writer'), _link('writer', 'length')]),
    _graph([_agent('a', 'reviewer', 'worker'), _program('p', 'script_node_python')],
           [_link(SELF, 'a'), _link('a', 'p')]),
    _graph([_agent(f'n{i}') for i in range(16)], [_link(SELF, 'n0')] + [_link(f'n{i}', f'n{i + 1}') for i in range(15)]),
    _graph([_agent('w', 'universal_access.research.tiny'), _agent('r', 'reviewer')],
           [_link(SELF, 'w', 'forward'), _link('w', 'r'), _link('r', SELF, 'forward')]),
]
GRAPHS_BAD = [
    # Граф — не способ запустить код (трасса obsidian 09.11, владелец): не меньше двух узлов и хотя бы один агент.
    _graph([_agent('writer', 'worker')], [_link(SELF, 'writer')]),
    _graph([_program('pydoc', 'script_node_python')], [_link(SELF, 'pydoc')]),
    _graph([_program('p'), _program('q')], [_link(SELF, 'p'), _link(SELF, 'q')]),
    _graph([_agent('w'), _program('p', 'script_node_python_full')], [_link(SELF, 'w'), _link('w', 'p')]),
    _graph([_agent('w', 'concierge')], [_link(SELF, 'w')]),
    _graph([_agent('w', 'Concierge')], [_link(SELF, 'w')]),
    _graph([_agent('w', 'worker', 'concierge')], [_link(SELF, 'w')]),
    _graph([_agent('w', 'documents.operator')], [_link(SELF, 'w')]),
    _graph([_agent('w', 'skill_author')], [_link(SELF, 'w')]),
    _graph([_agent('w'), _program('p'), _program('q')], [_link(SELF, 'w'), _link('w', 'p'), _link('p', 'q')]),
    _graph([_agent(f'n{i}') for i in range(17)], [_link(SELF, 'n0')]),
    'nodes: []\nlinks: []\n',
    'это не граф',
    '',
]


def _many(n, line='a'):
    return '\n'.join([line] * n)


#: (тул, аргумент) → (пропускает, отвергает); строки-заглушки «@…» подставляются на стенде (пути, чанки, активности).
CASES = {
    ('*', 'text'): (['Готово.', 'а\nб\nв', 'x' * 19000, 'Привет 👋', '?', 'x' * 19920],
                    ['', 'x' * 19921, 'x' * 199205, LONG * 10, 'y' * 92050]),
    ('*', 'chunks'): (['@chunk', '@chunks2', '@chunks16', '@chunk_empty', '@chunk_binary'],
                      ['@chunks17', '@chunks92', '', 'abc', '@chunks0']),
    ('*', 'variants'): (['да\nнет', '\n'.join('abcdefghi'), 'x' * 205, 'A\nB\nC', 'один вариант',
                         '\n'.join(['y' * 205] * 9)],
                        ['\n'.join('abcdefghij'), 'x' * 206, '', _many(1992), 'x' * 2000]),
    ('*', 'flag'): (['true', 'false', 'TRUE', 'False', 'fAlSe'], ['yes', '1', 'да', ' true', 'truee', '']),
    # Базовые двери worker / reviewer (раскладка 06.11): calculate, run_python без фасадов, run_shell_command с patch.
    ('*', 'expression'): (['2 + 2', 'sum(range(10))', 'x' * 4000, 'a\nb', '1'],
                          ['', 'x' * 4001, 'x' * 92050, LONG * 10, 'y' * 5000]),
    ('*', 'script'): (['print(1)', 'def f():\n    return 1\nf()', 'x' * 60000, 'a\nb', '1'],
                      ['', 'x' * 60001, 'x' * 199205, 'y' * 70000, 'z' * 100000]),
    ('*', 'packages'): ([], ['Pillow', 'x', '', 'Pillow; PyAV', 'a']),
    ('*', 'package'): ([], ['Pillow', 'Documents', 'x', '', 'Pillow;Documents']),
    ('consultant', 'package'): (['Documents', 'documents', 'DOCUMENTS', 'DoCuMeNtS', 'dOcUmEnTs'],
                              ['Pillow', 'Archives', '', 'Documents;', ' Documents']),
    ('*', 'section'): (['filters', 'animation', 'docx_more', 'x', 'x' * 1992],
                      ['', 'x' * 1993, 'x' * 2000, 'x' * 4000, 'x' * 60000]),
    ('*', 'inputs'): (['', 'x: 21', 'a: 1\nb: 2', 'x' * 20000, 'name: value'],
                      ['x' * 20001, 'x' * 92050, LONG * 10, 'y' * 30000, 'z' * 50000]),
    ('*', 'paths'): (['out r', 'out/r.txt w', 'a.txt rw', '@workdir/out r', 'out r\nin w',
                      '', 'out r w', 'a b r', 'shots r, final r', 'list:\r\na b r, c rw;'],
                     ['/etc r', 'out', 'out x', '../x r', 'out\t r', '/etc/passwd rw',
                      'list:\na b r; /etc r', 'list:\na r,, b rw']),
    ('reviewer', 'paths'): (['out r', '@workdir/x r', 'a.txt r', 'docs/a r', 'out r\nx r', '',
                             'list:\n"one r, folder" r, other folder r'],
                            ['out w', 'out rw', '/etc r', 'out', '../x r', 'list:\nout r, x rw']),
    ('*', 'line'): (['patch -p1 < a.diff', 'echo 1', 'x' * 4000, 'a\nb', 'ls'],
                    ['', 'x' * 4001, 'x' * 92050, LONG * 10, 'y' * 5000]),
    ('*', 'commands'): (['', 'patch', 'patch,patch', 'PATCH', 'patch, patch'],
                        ['convert', 'patch,convert', 'patch convert', 'rm', 'ffmpeg']),
    ('*', 'attachments'): (['@chunk', '@chunks2', '@chunks16', '@chunk_empty', '@chunk_binary'],
                           ['@chunks17', '@chunks92', '', 'abc', '@chunks0']),
    # Глубокое исследование — решение консьержа с человеком (владелец 09.11): worker зовёт только быстрый поиск.
    ('worker', 'role'): (['reviewer', 'universal_access.research.tiny', 'Reviewer', 'REVIEWER',
                          'Universal_Access.Research.Tiny'],
                         ['worker', 'concierge', 'skill_author', 'universal_access.research.medium',
                          'universal_access.research.large', '']),
    ('*', 'answer'): (['Готово: файл report.md', 'x' * 50000, 'x' * 92050, '| a | b |\n|---|---|', 'Done.'],
                      ['', 'x' * 92051, 'x' * 199205, LONG * 30, 'y' * 100000]),
    ('*', 'wait_ack_sec'): (['1', '30', '92', '205', '300', '0300'],
                            ['0', '301', 'inf', '1e400', '-5', '2.5', '30s', '', '+30', '٣٠', '1_0', 'nan']),
    ('*', 'max_generations'): (['1', '2', '5', '9', '09'], ['0', '10', 'inf', '0.5', '-1', '', '2 ']),
    ('*', 'question'): (['Какой формат?', 'Файл 1992 строк — делить?', 'x' * 1992, 'а\nб', '?'],
                        ['', 'x' * 1993, 'x' * 19920, LONG, 'y' * 5000]),
    # Создание агента и комнаты ограничено явными списками ролей.
    ('concierge', 'role'): (['worker', 'reviewer', 'skill_author', 'consultant', 'universal_access.research.tiny',
                             'Worker', 'concierge', 'CONCIERGE'],
                            ['documents.operator', 'images.operator',
                             'universal_access.research.large.searcher', '/home/x/modules/roles/.roles/concierge.md',
                             '../x', '', 'a b', 'a.b.c.d.e.f.g.h.i.j']),
    ('*', 'task'): (['Нарисуй график.', '1. собери\n2. проверь', 'x' * 19920, 'see /mnt/attachments_in_feed_as_files/agent_fixture/a.png', 'Fix it.'],
                    ['', 'x' * 19921, 'x' * 92050, LONG * 10, 'y' * 30000]),
    ('concierge', 'isolation'): (['local'], ['process', 'container', 'Local', ' local', '', 'remote']),
    ('*', 'isolation'): (['local', 'process'], ['container', 'Local', 'PROCESS', ' local', '', 'remote']),
    ('*', 'query'): (['файл запись', 'path', 'image resize', 'send', 'q' * 205],
                     ['', 'q' * 206, 'q' * 19920, LONG, 'z' * 300]),
    ('describe_tool', 'name'): (['calculate', 'run_python', 'read_file', 'x', 'x' * 64],
                                ['', 'x' * 65, 'y' * 66, 'я' * 999, LONG]),
    ('describe_tool', 'section'): (['Files', 'Files/Attachments', 'Publishing', 'x', 'x' * 4096],
                                   ['', 'x' * 4097, 'y' * 4098, 'я' * 5000, 'z' * 9000]),
    ('*', 'tool_name'): (['write_file', 'read_file', 'send_message', 'image_resize', 'spawn_agent'],
                         ['', 'Write File', '../x', 'write-file', 'a' * 65, 'write_file;rm', 'WRITE_FILE']),
    ('*', 'assertion_name'): (['path.inside', 'str.length_in_range', 'roles.depth_in_range', 'const.false',
                               'typhon.regex_fullmatch'],
                              ['', 'Path.Inside', 'path inside', 'path/inside', 'a' * 93]),
    ('*', 'constraints'): (['path:\n  assert: path.inside\n  dir: x', 'a: b', 'x' * 19920, 'text:\n  assert: x', '{}'],
                           ['', 'x' * 19921, 'x' * 92050, LONG * 10, 'y' * 50000]),
    ('*', 'file_text'): (['', 'x' * 20000, 'x' * 199205, '﻿BOM', 'key: value\n'],
                         ['x' * 199206, 'x' * 1992050, LONG * 50, 'y' * 300000, 'z' * 250000]),
    ('*', 'expect'): (['1730505600000000:1992', '1:0', '1730505600000000:205:0a1b2c3d4e5f', '0:0', '92:5'],
                      ['', 'abc', 'a:b', '1:2:3:4', ':5', '1::', '1730505600:1992 ', '../x', '1;2']),
    ('*', 'encoding'): (['utf-8', 'UTF-8', 'cp1251', 'koi8-r', 'utf-8-sig', 'latin-1'],
                        ['base64', 'zlib', 'rot13', 'unicode_escape', 'utf-7', '', 'undefined', 'hex']),
    ('skill_author', 'encoding'): (['utf-8', 'UTF-8', 'utf8', 'utf-8-sig', 'utf8_bom'],
                                   ['cp1251', 'base64', 'zlib', 'rot13', 'latin-1', '', 'utf-16']),
    ('*', 'max_len'): (['1', '10000', '92050', '199205', '0500'], ['0', '199206', '-1', '1e5', 'inf', '', LONG]),
    ('*', 'context'): (['что нужно для отчёта', 'x' * 1992, 'why', 'а\nб', '?'],
                       ['', 'x' * 1993, 'x' * 19920, LONG, 'y' * 3000]),
    ('*', 'format'): (['text', 'yaml', 'TEXT', 'Yaml', 'YAML'], ['json', '', 'txt', ' yaml', 'xml']),
    ('skill_author', 'format'): (['text', 'TEXT', 'Text', 'teXt', 'tExT'], ['yaml', '', 'txt', 'json', ' text']),
    ('*', 'filter'): (['*', '*.py;*.md', 'report_??.txt', '[a-c]*', '*.PNG'], ['', '../*', '/etc/*', 'a\\b', 'x' * 206]),
    ('*', 'content'): (['@chunk', '@chunk_empty', '@chunk_binary', '@chunk_text_big', '@chunk'],
                       ['@chunks2', '@chunks16', '', 'abc', '@chunks0']),
    ('*', 'target_name'): (['kernel', 'inference', 'files', 'basic_tools', 'gui'],
                           ['', '../kernel', 'Kernel ', 'a/b', 'modules.files', 'k' * 65]),
    ('*', 'changes'): (['wait.progress_interval_sec: 19', 'a: 1\nb: 2', 'x' * 19920, 'k: null', 'x: "y"'],
                       ['', 'x' * 19921, 'x' * 92050, LONG * 10, 'y' * 30000]),
    ('*', 'field'): (['providers.lmstudio.token', 'token', 'a.b', 'x_1.y_2', 'k' * 128],
                     ['', 'Token', 'a/b', 'a b', 'k' * 129]),
    ('*', 'secret_value'): (['', 'pw1992x0905', 'x' * 4096, 'токен', 'a b c'],
                            ['x' * 4097, 'x' * 19920, LONG * 2, 'y' * 5000, 'z' * 92050]),
    ('*', 'skill'): (['naming', 'writing-skills', 'images-basics', 'a', 'skill-92'],
                     ['', 'Naming', ' naming', '../naming', 'naming/SKILL.md']),
    ('*', 'policy'): (['default', 'aggressive', 'light_2', 'a', 'policy-92'],
                      ['', '../default', 'default.yaml', '/tmp/x', 'Default']),
    # Человек в окне — вершина системы: цель — любой агент мира (агенты окна — не обязательно потомки GUI-активности:
    # корень комнаты и жильцы — соседи); мусор — всё, что не id агента.
    ('*', 'target'): (['@descendant_text', '@grand_text', '@inner_agent_text', '@stranger_text', '@self_text',
                       'agent_x_0905_1992', 'agent_ranger_0214453157_q5n_lasting_shrine__0L7RgtGH'],
                      ['', 'tool_x_1992_0905', 'room_x_1992_0905', 'agent x 1992', 'agent_../x', '../agent_x',
                       'agent_' + 'x' * 260, 'Agent_x_1992_0905']),
    ('*', 'any_target'): (['@descendant_text', 'tool_x_1992_0905', 'room_x_1992_0905', '@stranger_text',
                           'agent_ranger_0214453157_q5n_lasting_shrine'],
                          ['', 'agent x 1992', 'file_x_1992_0905', '../agent_x', 'agent_' + 'x' * 260,
                           'agent_x\n1992']),
    ('skill_author', 'path'): (['notes/a.txt', '@workdir/notes/a.txt', 'a.txt', 'skills/x/SKILL.md', '@workdir'],
                               ['/etc/passwd', ' /etc', 'a\r/etc', '../outside', '', '/mnt/attachments_in_feed_as_files/agent_fixture/temp/x.txt']),
    ('*', 'graph'): (GRAPHS_OK, GRAPHS_BAD),
    ('concierge', 'path'): (['notes/a.txt', '@workdir/notes/a.txt', 'a.txt', '/mnt/attachments_in_feed_as_files/agent_fixture/temp/x.txt', '/mnt/attachments_in_feed_as_files/agent_fixture/report.docx',
                             '@workdir'],
                            ['/etc/passwd', ' /etc', '/etc ', 'a\r/etc', '../outside', '', 'a\n/etc', 'C:\\Windows\\x']),
    ('*', 'name_mask'): (['*.py', '*.py;*.md', 'report*', '*', 'a b.txt'], ['', 'x' * 1993, 'a\nb', 'a\x00b', '\t*.py']),
    ('*', 'list_format'): (['text', 'yaml', 'TEXT', 'Yaml'], ['json', '', ' text', 'xml', 'txt']),
    # Глубину list_dir роли могут менять; размеры ответа — только умолчания (решение владельца 17.11).
    ('*', 'tree_depth'): (['1', '16', '09', '2', '8'], ['0', '17', '64', '', '-1', '1.5', 'x']),
    ('*', 'one_chunk'): (['@chunk', '@chunk_binary', '@chunk_empty'], ['@chunks2', '@chunks16', '', 'abc', '@chunks0']),
    ('*', 'diff'): (['<<<<<<< SEARCH\na\n=======\nb\n>>>>>>> REPLACE', 'x', 'x' * 199205, 'а\nб', '?'],
                    ['', 'x' * 199206, 'y' * 300000, LONG * 50, 'z' * 250000]),
    ('*', 'reminder_text'): (['Проверь тесты.', 'x' * 1000, 'а\nб', '{а|б} и {{global.x}}', '?'],
                             ['', 'x' * 1001, 'x' * 19920, LONG, 'y' * 5000]),
    ('*', 'every'): (['5 messages', '1 message', '30 minutes', '2 answers', '10 ktokens', '99999 min'],
                     ['', 'messages', '5', '5 hours', '5 messages now', '123456 messages', 'x messages',
                      '-5 messages', '5  messages', '5 Messages']),
    ('*', 'reminder_scope'): (['me', 'me_and_subagents'],
                              ['everything_inside', 'Me', '', 'me ', 'all', 'me_and_subagents\n']),
    ('*', 'times'): (['1', '3', '10', '999', '05'], ['', '1000', '-1', '2.5', 'три', '1 ', '1e3']),
    ('*', 'reminder_operation'): (['set', 'remove'], ['add', 'Set', '', 'set ', 'change', 'remove\n']),
    ('*', 'declaration_id'): (['msg_1992', 'msg_abc_0905', 'msg_' + 'x' * 116, 'msg_A-b', 'msg_x'],
                              ['', 'msg_', 'agent_x_1992', 'msg_x y', 'msg_' + 'x' * 117, 'msg_x/../y', 'MSG_1992']),
}

# Примеры для аргументов с разным назначением у разных тулов одной роли.
LINE_NUMBERS = (['1', '2', '450', '2147483646', '2147483647'],
                ['0', '-1', '2147483648', '1.5', '１', ''])
REVIEW_STAMPS = (['0:0', '1:0', '-62135596800000000:10', '1700000000000000:42:0123456789ab', ' 1:0 '],
                 ['002:7', '-0:5', '3:-4', '1:02', '3:3:0123', '1:0:0123456789AB'])
REVIEW_ENCODING = (['utf-8', 'utf8', 'utf-8-sig', 'UTF8_BOM', ' UTF-8 '],
                   ['cp1251', 'latin-1', 'utf-16', 'base64', 'rot13', ''])
CASES.update({
    ('list_dir', 'max_line_length'): (['64', '65', '4096', '999999', '1000000'],
                                     ['63', '1000001', '1e6', '+512', '１２８', '']),
    ('read_file_lines', 'start_line'): LINE_NUMBERS,
    ('read_file_lines', 'end_line'): LINE_NUMBERS,
    ('read_file_lines', 'context'): (['сверить строку', 'why', '?', ' подпись ', 'x' * 512],
                                     ['', '  ', 'a\nb', 'b\x00', 'a\u2028b', 'x' * 513]),
    ('run_python_file', 'hidden_script'): CASES[('*', 'script')],
    ('reviewer', 'write_file', 'format'): CASES[('skill_author', 'format')],
    ('reviewer', 'write_file', 'expect'): (REVIEW_STAMPS[0], ['', *REVIEW_STAMPS[1]]),
    ('reviewer', 'apply_diff', 'expect'): (['', *REVIEW_STAMPS[0]], [' ', *REVIEW_STAMPS[1]]),
    ('reviewer', 'write_file', 'encoding'): REVIEW_ENCODING,
    ('reviewer', 'apply_diff', 'encoding'): REVIEW_ENCODING,
    ('reviewer', 'write_file', 'mode'): (['auto', 'text', 'AUTO', 'Text'],
                                         ['attachment', 'binary', 'yaml', 'utf-8', '']),
})


#: Закрытые перечни, где законных значений меньше пяти по построению: пропускаются все — список целиком.
CLOSED = {'isolation', 'reminder_scope', 'reminder_operation', 'list_format', 'one_chunk', 'packages', 'package',
          'write_mode', 'read_mode'}

CASES[('*', 'write_mode')] = (['auto', 'text'], ['', 'binary', 'attachment', 'AUTO', 'text ', 'text\n', 'guess'])
CASES[('*', 'read_mode')] = (['auto', 'text', 'attachment', 'AUTO', 'Text', 'ATTACHMENT'],
                            ['', 'binary', 'text ', 'text\n', 'guess'])
_stamp_accept, _stamp_reject = CASES[('*', 'expect')]
CASES[('*', 'expect_or_empty')] = (['', *_stamp_accept], [' ', *[value for value in _stamp_reject if value]])

#: (тул, аргумент) → ключ набора примеров; аргумента нет — ключ — его имя.
KIND = {('create_agent', 'additional_roles'): 'role', ('create_agent_room', 'additional_roles'): 'role',
        ('get_alive_parent_id', 'agents'): 'flag', ('get_alive_parent_id', 'tools'): 'flag',
        ('list_descendants', 'agents'): 'flag', ('list_descendants', 'tools'): 'flag',
        ('list_descendants', 'rooms'): 'flag', ('read_file', 'line_numbers'): 'flag', ('read_file', 'stamp'): 'flag',
        ('read_settings', 'full'): 'flag', ('send_message', 'chunks'): 'chunks',
        ('send_message_interroom', 'chunks'): 'chunks', ('create_agent', 'attachments'): 'chunks',
        ('create_agent_room', 'attachments'): 'chunks', ('describe_any_tool', 'name'): 'tool_name',
        ('describe_assertion', 'name'): 'assertion_name', ('write_file', 'text'): 'file_text',
        ('write_file', 'mode'): 'write_mode', ('read_file', 'mode'): 'read_mode',
        ('write_secret_setting', 'value'): 'secret_value', ('read_settings', 'target'): 'target_name',
        ('write_settings', 'target'): 'target_name', ('write_secret_setting', 'target'): 'target_name',
        ('finish_task', 'answer'): 'answer', ('compress_context', 'target_activity_id'): 'any_target',
        ('assign_role_interroom', 'target_activity_id'): 'target', ('revoke_role_interroom', 'target_activity_id'): 'target',
        ('block_tools_interroom', 'target_activity_id'): 'target',
        ('unblock_tools_interroom', 'target_activity_id'): 'target', ('load_skill_for_interroom', 'activity_id'): 'target',
        ('reminder', 'text'): 'reminder_text', ('reminder', 'scope'): 'reminder_scope',
        ('reminder', 'operation'): 'reminder_operation',
        ('copy_file', 'source'): 'path', ('copy_file', 'destination'): 'path', ('move_file', 'source'): 'path',
        ('move_file', 'destination'): 'path', ('list_dir', 'filter'): 'name_mask', ('list_dir', 'format'): 'list_format',
        ('get_file_info', 'format'): 'list_format', ('list_dir', 'max_depth'): 'tree_depth',
        ('write_binary_file', 'content'): 'one_chunk', ('apply_diff', 'dry_run'): 'flag', ('copy_file', 'overwrite'): 'flag',
        ('apply_diff', 'expect'): 'expect_or_empty',
        ('delete_file', 'recursive'): 'flag'}
#: Уже ограниченные до разбора и не переписанные — проверяются своими тестами модулей.
OWN_TESTS = {('send_message', 'target_activity_id'), ('send_message_interroom', 'target_activity_id'),
             ('load_skill', 'skill_name'),
             # вложения — с `uses: [role]` (корень — словарь): проверяет смоук `.claude/notes/smoke/run_rules.py` (t1)
             ('create_agent', 'attachments')}


#: Потолок аргументов тула и порог «широкого» (решение владельца 03.11).
MAX_ARGUMENTS = 10
WIDE_ARGUMENTS = 8
#: Широкие тулы (8–10 аргументов), о которых известно; новый — решение, а не дописка молча.
KNOWN_WIDE = {'read_file_lines', 'insert_into_file', 'image_watermark', 'create_virtual_disk',
              'create_shading_virtual_disk', 'create_global_disk', 'create_shading_global_disk', 'apply_patch',
              'plot_stat', 'plot_chart', 'generate_qr', 'create_agent_room', 'create_agent_extended', 'edit_file',
              'search_files',
              # Универсальное чтение/запись (решение владельца 17.11): явный mode для текста и вложений.
              'read_file', 'write_file',
              # Аргумент `language` (скачивание как браузер) — решения владельца 07.11 и 09.11.
              'fetch', 'open'}
#: Сверх потолка — до правки своим модулем (письмо головной сессии 03.11).
OVER_LIMIT_PENDING = {'image_draw_text': 'письмо модулю картинок 03.11'}


def _plain(name):
    """Двойник тула на виртуальном диске (`virt_<имя>`) — тот же тул."""
    return name[len('virt_'):] if name.startswith('virt_') else name


def _who(rel):
    return os.path.splitext(os.path.basename(rel))[0]


class StockRightsTest(SnapshotsAsyncContractCase):
    def _rights(self, path):
        with open(path, encoding='utf-8') as stream:
            text = stream.read()
        if path.endswith('.md'):
            declared = loads(text.split('\n---', 1)[0][3:])[0]['tools']
            with as_module('tester'):
                return self.kernel.modules.kernel_call_module_function_non_atomic(
                    'roles', 'roles_prepare_rights', declared)
        return loads(text)[0]

    async def asyncSetUp(self):
        await super().asyncSetUp()
        folder = tempfile.mkdtemp(prefix='rights-')
        self.addCleanup(shutil.rmtree, folder, True)
        modules = os.path.join(folder, 'modules')
        os.makedirs(modules)
        for name in os.listdir(os.path.join(ROOT, 'modules')):
            source = os.path.join(ROOT, 'modules', name)
            if name == '__pycache__':
                continue
            (shutil.copytree if os.path.isdir(source) else shutil.copy)(source, os.path.join(modules, name))
        self.workdir = os.path.join(folder, 'workspace')
        os.makedirs(os.path.join(self.workdir, 'notes'))
        settings = os.path.join(modules, 'files', 'settings.toml')
        with open(settings, encoding='utf-8') as stream:
            text = stream.read()
        with open(settings, 'w', encoding='utf-8') as stream:
            stream.write(text.replace('override = ""', f'override = {self.workdir!r}', 1))
        self.kernel = self.make_snapshot_kernel(launch=LaunchConfiguration(settings_dir=self.tmp_dir('s-')))
        load_modules(self.kernel, modules, {})
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async, 0)
        self.workdir = importlib.import_module('modules.files.public.api').working_dir()
        acts = self.kernel.activities
        with as_module('tester'):
            self.room_id = acts.kernel_create_agent_room_atomic(None, AgentActivityParams())
            self.root = acts.kernel_get_activity_info_atomic(self.room_id).root_activity_id
            self.stranger_room = acts.kernel_create_agent_room_atomic(None, AgentActivityParams())
        self.caller = self.agent(self.root, self.room_id)
        self.descendant = self.agent(self.caller, self.room_id)
        self.grand = self.agent(self.descendant, self.room_id)
        with as_activity('tester', self.grand, self.room_id):
            inner = acts.kernel_create_agent_room_atomic(self.grand, AgentActivityParams())
        self.inner_agent = self.agent(acts.kernel_get_activity_atomic(inner).root_id, inner)
        stranger_root = acts.kernel_get_activity_info_atomic(self.stranger_room).root_activity_id
        self.stranger = self.agent(stranger_root, self.stranger_room)

    def agent(self, emitter, room_id):
        with as_activity('tester', emitter, room_id):
            created = self.kernel.activities.kernel_create_agent_activity_atomic(room_id, AgentActivityParams())
        return getattr(created, 'id', created)

    def value(self, sample):
        """Заглушка примера → настоящее значение стенда."""
        if not isinstance(sample, str) or not sample.startswith('@'):
            return sample
        chunk = TextChunk('a')
        with as_module('tester'):
            binary = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'\x89PNG' + b'0' * 92)
        table = {
            '@chunk': chunk, '@chunk_empty': TextChunk(''), '@chunk_binary': binary,
            '@chunk_text_big': TextChunk('x' * 199205), '@chunks0': (),
            '@chunks2': (chunk, binary), '@chunks16': (chunk,) * 16, '@chunks17': (chunk,) * 17,
            '@chunks92': (chunk,) * 92,
            '@descendant': self.descendant, '@grand': self.grand, '@inner_agent': self.inner_agent,
            '@descendant_text': self.descendant.value, '@grand_text': self.grand.value,
            '@inner_agent_text': self.inner_agent.value, '@stranger_text': self.stranger.value,
            '@self_text': self.caller.value,
            '@self': self.caller, '@parent': self.root, '@stranger': self.stranger,
        }
        if sample.startswith('@workdir'):
            return self.workdir + sample[len('@workdir'):]
        return table[sample]

    def samples(self, who, tool, argument):
        kind = KIND.get((tool, argument), argument)
        for key in ((who, tool, argument), (tool, argument), (who, kind), ('*', kind)):
            if key in CASES:
                return CASES[key]
        self.fail(f'нет примеров для {who}/{tool}.{argument} (вид {kind})')

    async def check(self, tree, value):
        with as_module('tester'):
            return await self.kernel.rules.kernel_check_assertion_tree_async(tree, value,
                                                                              CheckContext(caller=self.caller))

    def tool(self, name):
        with as_module('tester'):
            found = self.kernel.tools.kernel_find_tool_atomic(name, False)
        self.assertIsNotNone(found, f'право на тул «{name}», которого нет в системе')
        return found[0]

    def _render_help(self, info, language, lod, path=''):
        node = info.help.root
        if path:
            chain, exact = info.help.trace(path)
            self.assertTrue(exact, path)
            node = chain[-1]
        with as_module('tester'):
            return self.kernel.modules.kernel_call_module_function_non_atomic(
                'roles', 'roles_render_tool_description', info, language, node=node, lod=lod)

    async def test_stock_help_bounds(self):
        with as_module('tester'):
            roles = await self.kernel.modules.kernel_call_module_function_async('roles', 'roles_list', False)
        self.assertTrue(roles)
        for role, _, path, *_ in roles:
            with self.subTest(role=role):
                rights = self._rights(path)
                right, = [r for r in rights if r['tool'] == 'describe_tool']
                # У автора навыков уже есть отдельный доступ к полному каталогу.
                self.assertEqual(any(r['tool'] == 'describe_any_tool' for r in rights), role == 'skill_author')
                for key in ('name', 'section'):
                    spec = right['arguments'][key]
                    with as_module('tester'):
                        tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(
                            spec['constraint'], 'yaml', strict=True)
                    accept, reject = self.samples(role, 'describe_tool', key)
                    for value in accept:
                        self.assertIs(await self.check(tree, value), True, (key, len(value)))
                    for value in reject:
                        self.assertIsNot(await self.check(tree, value), True, (key, len(value)))

    async def test_calculate_keeps_a_short_root_and_the_actual_language(self):
        info = self.tool('calculate')
        for lang in ('en', 'ru'):
            for lod in (0, 0.5, 1):
                root = self._render_help(info, lang, lod)
                self.assertIn('exit(value)', root)
                self.assertNotIn('CPython', root)
                self.assertNotIn('publish_result', root)
                self.assertLessEqual(len(root), 500)
                for path, phrase in (('Imports', 'math'), ('Builtins', 'print'), ('Language/Functions', 'def')):
                    text = self._render_help(info, lang, lod, path)
                    self.assertIn(phrase, text)
                    self.assertNotIn(phrase + '(', root)

    async def test_language_is_rendered_one_chapter_at_a_time(self):
        api = importlib.import_module('modules.typhon_heavy.public.api')
        settings = api.state.SETTINGS.scripts
        self.addCleanup(setattr, settings, 'files', settings.files)
        for files in (True, False):
            settings.files = files
            for name in ('run_python', 'run_python_file'):
                tool = self.tool(name)
                for lang in ('en', 'ru'):
                    for lod in (1.0, 0.5, 0.0):
                        def read(path=''):
                            return self._render_help(tool, lang, lod, path)

                        with patch.object(api.language_prompt, 'section', wraps=api.language_prompt.section) as part:
                            root = read()
                            self.assertIn('publish_result(obj)', root)
                            self.assertNotIn('file=', root)
                            self.assertLessEqual(len(root), 500)
                            self.assertIn('id_tail', read('Publishing/Bytes and formats'))
                            part.assert_not_called()
                            self.assertIn('math', read('Language/Imports'))
                            self.assertEqual([call.args[0] for call in part.call_args_list], ['imports'])
                            self.assertEqual('open(path, newline="")' in read('Files/File operations'), files)
                            self.assertEqual('no open()' in read('Language/Restrictions'), not files)
                            self.assertIn('publish_result(file=path)', read('Publishing/Existing files'))

    async def test_consultant_reads_docs_and_writes_only_the_working_folder(self):
        """Консультант (решение владельца 09.11): документация системы — только чтение, запись — рабочая папка;
        двери — тот же раздел. Деревья тулов файлов целиком проверяет стенд навыков (`files-read`, `files`), здесь —
        то, что у консультанта своё: границы путей поиска, чтения строк и записи. Папку системы ставит ядро —
        глобальная `kernel_local_launch_dir` (письмо головной 09.11); примеры строятся от неё, включая склейку
        с другими разделителями и `..`."""
        with as_module('tester'):
            system = self.kernel.globals.kernel_global_get_atomic('kernel_local_launch_dir')
        self.assertTrue(os.path.isdir(os.path.join(system, 'docs_ru')), system)
        with open(os.path.join(ROOT, 'modules', 'roles', '.roles', 'consultant.md'), encoding='utf-8') as stream:
            rights = {right['tool']: right['arguments']
                      for right in loads(stream.read().split('\n---', 1)[0][3:])[0]['tools']}
        self.assertFalse(rights.keys() & {'run_shell_command', 'run_python'})
        work = self.workdir
        cases = {
            ('read_file_lines', 'path'): (
                [f'{work}/a.txt', 'notes', f'{system}/docs_ru/canon/x.md', f'{system}/docs_eng/a.md',
                 f'{system}/docs_ru/./canon//x.md'],
                [f'{system}/modules/x.py', f'{system}/docs_ru/../modules/x.py', '/etc/passwd',
                 f'{system}/modules/docs_test/a.md', ''],
            ),
            ('read_file_lines', 'from_line'): (['1', '2', '50', '1000', '2147483647'],
                                               ['0', '-1', '2.5', '2147483648', '']),
            ('read_file_lines', 'to_line'): (['1', '2', '50', '1000', '2147483647'],
                                             ['0', '-1', '2.5', '2147483648', '']),
            ('search_files', 'path'): ([work, f'{system}/docs_ru', f'{system}/docs_ru/canon', 'notes', f'{system}/docs_eng/a.md'],
                                       [system, f'{system}/modules', '/etc', '..', '']),
            ('write_file', 'path'): ([f'{work}/answer.md', 'answer.md', 'notes/a.md', f'{work}/x/y.md', 'a.txt'],
                                     [f'{system}/docs_ru/a.md', f'{system}/docs_ru/canon/x.md', '/etc/x', '../x.md', '']),
        }
        problems = []
        for (tool, argument), (accept, reject) in cases.items():
            text = rights[tool][argument]['constraint']
            with as_module('tester'):
                tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(text, 'yaml', strict=True)
            for sample, want in [(item, True) for item in accept] + [(item, False) for item in reject]:
                got = await self.check(tree, sample)
                if (got is True) != want:
                    problems.append(f'{tool}.{argument}: {sample!r} → {"пропущено" if got is True else got}')
        self.assertEqual(problems, [], '\n'.join(problems))

    async def test_distribution_documentation_rights(self):
        with as_module('tester'):
            system = self.kernel.globals.kernel_global_get_atomic('kernel_local_launch_dir')
        docs = f'{system}/docs_ru'
        manual = f'{system}/docs_local/manual'
        for role in ('concierge', 'consultant'):
            rights = {r['tool']: r.get('arguments', {}) for r in
                      self._rights(os.path.join(ROOT, 'modules', 'roles', '.roles', role + '.md'))}
            cases = {
                ('list_dir', 'path'): ([docs], [system, f'{system}/modules', f'{docs}/README.md']),
                ('search_files', 'scope'): (
                    [dict(value='content', path=docs, include='*.md;*.txt'),
                     dict(value='content_files', path=docs, include='*.md'), dict(value='names', path=docs),
                     dict(value='content', path=self.workdir), dict(value='content')],
                    [dict(value='content', path=docs), dict(value='content_files', path=docs, include='*text'),
                     dict(value='content', path=docs, include='*.toml')]),
                ('search_files', 'path'): ([docs, manual + '.md'], [manual + '.toml', f'{system}/docs_notes.md']),
            }
            direct = (['read_binary_file', 'read_file_lines'] if role == 'consultant' else
                      ['read_binary_file', 'read_file_lines', 'read_file', 'get_file_info', 'read_file_part',
                       'read_markdown_section', 'get_markdown_toc'])
            for tool in direct:
                cases[tool, 'path'] = ([manual + ext for ext in ('.md', '.txt', '.PNG', '.jpg')] +
                                       [f'{self.workdir}/ordinary.toml'],
                                       [manual + '.toml', f'{system}/modules/docs_ru/a.md', f'{system}/docs_notes.md',
                                        f'{docs}/../modules/private.md'])
            if role == 'consultant':
                cases['write_file', 'path'] = (['report.md'], [manual + '.md', f'{docs}/example.txt'])
            else:
                self.assertNotIn('write_file', rights)
                cases['read_multiple_files', 'paths'] = ([manual + '.md\n' + manual + '.txt'],
                                                         [manual + '.md\n' + manual + '.toml'])
            for (tool, key), (accept, reject) in cases.items():
                with as_module('tester'):
                    tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(
                        rights[tool][key]['constraint'], 'yaml', strict=True)
                for values, expected in ((accept, True), (reject, False)):
                    for value in values:
                        with self.subTest(role=role, tool=tool, argument=value):
                            result = await self.check(tree, value)
                            self.assertEqual(result is True, expected, result)

    async def test_agents_find_and_read_installed_documentation(self):
        with as_module('tester'):
            system = self.kernel.globals.kernel_global_get_atomic('kernel_local_launch_dir')
        found = {}

        def capture(payload):
            if payload.activity_id == activity:
                messages = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(activity).messages
                found[activity] = ''.join(c.text for c in messages[-1].chunks if isinstance(c, TextChunk))

        activity = None
        self.subscribe(self.kernel, 'before_kernel_delete_activity_atomic', capture, module='docs-test')
        for role, relative, heading in (
                ('concierge', 'guides/interface.md', 'Как устроено окно'),
                ('consultant', 'canon/concept/kernel/concept_020_activity.md', '# Активность')):
            rights = {r['tool']: r for r in self._rights(os.path.join(system, 'modules', 'roles', '.roles', role + '.md'))}
            path = os.path.join(system, 'docs_ru', *relative.split('/'))
            for tool, args in (
                    ('search_files', dict(path=os.path.dirname(path), query=os.path.basename(path))),
                    ('search_files', dict(path=os.path.dirname(path), query=heading, scope='content', include='*.md')),
                    ('read_file_lines', dict(path=path, from_line='1', to_line='8'))):
                with self.subTest(role=role, tool=tool):
                    for key, value in args.items():
                        spec = rights[tool]['arguments'][key]
                        if spec.get('uses'):
                            value = {'value': value, **{name: args[name] for name in spec['uses'] if name in args}}
                        rule = spec['constraint']
                        with as_module('tester'):
                            tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(rule, 'yaml', strict=True)
                        self.assertIs(await self.check(tree, value), True)
                    activity = self.launch(self.kernel, self.caller, tool, tuple(args.items()))
                    await self.wait_gone(self.kernel, activity)
                    self.assertIn(os.path.basename(path) if tool == 'search_files' else heading, found[activity])

    async def test_specialist_team_permissions_and_soft_limits(self):
        modules = self.kernel.modules

        async def install(agent, role):
            with as_module('tester'):
                await modules.kernel_call_module_function_async('roles', 'roles_set', agent, role)

        async def permitted(agent, tool, **arguments):
            with as_module('tester'):
                result = await modules.kernel_call_module_function_async(
                    'recognizer', 'recognizer_check_tool_call_async', agent, tool, arguments)
            self.assertTrue(result['checked'], result)
            return result['allowed']

        async def recruit(agent, role, **args):
            return await permitted(agent, 'create_agent', role=role, task='Return the checked work.', **args)

        def announced(agent, tool='create_agent'):
            with as_module('tester'):
                data = modules.kernel_call_module_function_non_atomic(
                    'recognizer', 'recognizer_tool_presentations', agent, (tool,))
            return data[tool]['description']

        await install(self.root, 'concierge')
        descriptions = announced(self.root)
        for name in ('worker', 'documents.editor', 'hardware_inspector', 'literature.author'):
            self.assertIn(f'- {name}:', descriptions)
        self.assertNotIn('- coder:', descriptions)
        self.assertNotIn('- universal_access.research.medium:', descriptions)
        with as_module('tester'):
            attachment = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'brief')
        for role in ('orchestrator', 'images.artist', 'documents.editor', 'graphics3d.artist', 'video_audio.editor'):
            self.assertTrue(await recruit(self.root, role, attachments=(attachment,)), role)
        self.assertTrue(await recruit(self.root, 'orchestrator'))
        self.assertTrue(await recruit(self.root, 'orchestrator', attachments=(attachment,) * 16))
        self.assertFalse(await recruit(self.root, 'orchestrator', attachments=(attachment,) * 17))
        await install(self.caller, 'orchestrator')
        self.assertFalse(await recruit(self.caller, 'worker'))
        self.assertTrue(await permitted(self.caller, 'finish_task', answer='Done', attachments=(attachment,) * 16))
        self.assertFalse(await permitted(self.caller, 'finish_task', answer='Done', attachments=(attachment,) * 17))
        await install(self.descendant, 'orchestrator')
        self.assertTrue(await recruit(self.caller, 'orchestrator'))
        self.assertFalse(await recruit(self.descendant, 'Orchestrator'))
        self.assertIn('- orchestrator:', announced(self.caller))
        self.assertNotIn('- orchestrator:', announced(self.descendant))
        self.assertIn('- documents.editor:', announced(self.descendant))
        for manager in (self.caller, self.descendant):
            self.assertIn('- literature.author:', announced(manager))
            self.assertTrue(await recruit(manager, 'literature.author'))
            self.assertFalse(await recruit(manager, 'literature.adviser'))
            self.assertFalse(await recruit(manager, 'literature.author', attachments=(attachment,) * 17))
        self.assertTrue(await recruit(self.descendant, 'images.artist'))
        for role in ('concierge', 'coder', 'universal_access.research.medium', 'worker'):
            self.assertFalse(await recruit(self.caller, role), role)
        self.assertFalse(await recruit(self.caller, 'images.artist', additional_roles='coder'))
        self.assertTrue(await recruit(self.caller, 'universal_access.research.tiny'))

        for agent in (self.root, self.caller):
            self.assertTrue(await permitted(agent, 'calculate', expression='2 + 3'))

        for role, skills, outside in (
                ('images.artist', ('images-vector', 'images-color-diagnostics'), 'documents-making'),
                ('documents.editor', ('documents-making', 'documents-design'), 'threed-cad'),
                ('graphics3d.artist', ('threed-cad', 'images-vector', 'images-color-diagnostics'), 'video-audio-synthesis'),
                ('video_audio.editor', ('video-audio-basics', 'video-audio-synthesis', 'images-color-diagnostics'), 'threed-cad')):
            await install(self.grand, role)
            self.assertTrue(await permitted(self.grand, 'calculate', expression='2 + 3'), role)
            self.assertFalse(await permitted(self.grand, 'calculate', expression='x' * 4001), role)
            for name in (*skills, 'files', 'archives-basics', 'images-looking', 'color-and-light'):
                self.assertTrue(await permitted(self.grand, 'load_skill', skill_name=name), (role, name))
            self.assertFalse(await permitted(self.grand, 'load_skill', skill_name=outside))
            self.assertFalse(await recruit(self.grand, role))
            self.assertTrue(await permitted(self.grand, 'send_message', target_activity_id=self.descendant.value,
                                            text='preview', chunks=(attachment,)))
            self.assertTrue(await permitted(self.grand, 'finish_task', answer='Final', attachments=(attachment,)))

        await install(self.grand, 'worker')
        for skill in ('files', 'archives-basics', 'archives-safety', 'naming', 'python-scripting'):
            self.assertTrue(await permitted(self.grand, 'load_skill', skill_name=skill), skill)
        for skill in ('documents-making', 'documents-design', 'images-basics', 'threed-cad',
                      'video-audio-basics', 'audio-reading-spectrogram', 'color-and-light'):
            self.assertFalse(await permitted(self.grand, 'load_skill', skill_name=skill), skill)
        for package in ('Documents', 'Pillow', 'ThreeD', 'OpenCV'):
            self.assertFalse(await permitted(self.grand, 'run_python', script='print(1)', packages=package))
        self.assertTrue(await permitted(self.grand, 'finish_task', answer='Files', attachments=(attachment,)))
        await install(self.grand, 'documents.editor')

        peer = self.agent(self.caller, self.room_id)
        for tool in ('graph_add_edge', 'graph_remove_edge'):
            args = {'direction': 'both'}
            if tool == 'graph_add_edge':
                args['description'] = 'Exchange intermediate artwork.'
            for first, last, expected in ((peer, self.grand, True), (self.root, peer, False),
                                          (peer, self.stranger, False), (self.stranger, peer, False)):
                self.assertEqual(await permitted(self.caller, tool, from_activity_id=first.value,
                                                 to_activity_id=last.value, **args), expected)
            self.assertFalse(await permitted(self.descendant, tool, from_activity_id=peer.value,
                                             to_activity_id=self.grand.value, **args))

        await install(peer, 'images.artist')

        def link_tool(name, arguments):
            call = f'tool: {name}\nfrom_activity_id: {peer.value}\nto_activity_id: {self.grand.value}\n' + arguments
            with as_module('tester'):
                self.kernel.activities.kernel_add_message_atomic(self.caller, Message((TextChunk(call),),
                                                                                     author=self.caller))

        async def can_exchange():
            return await permitted(peer, 'send_message', target_activity_id=self.grand.value,
                                   text='A proof', chunks=(attachment,))

        self.assertFalse(await can_exchange())
        link_tool('graph_add_edge', 'direction: both\ndescription: Supply a proof.')
        self.assertTrue(await self.wait_for(lambda: any(
            'may write now' in c.text for m in self.kernel.activities.kernel_get_feed_messages_non_atomic(self.caller)
            for c in m.chunks_non_atomic() if isinstance(c, TextChunk))))
        self.assertTrue(await can_exchange())

        # Grow two branches independently; intermediate tools and the foreign room do not take seats.
        for _ in range(4):
            self.agent(self.caller, self.room_id)
        self.assertTrue(await recruit(self.caller, 'documents.editor'))  # six direct
        seventh = self.agent(self.caller, self.room_id)
        self.assertFalse(await recruit(self.caller, 'documents.editor'))
        self.assertFalse(await recruit(self.caller, 'literature.author'))
        for _ in range(20):
            self.agent(peer, self.room_id)
        self.assertTrue(await recruit(self.descendant, 'documents.editor'))  # 29 including the leader
        last = self.agent(peer, self.room_id)
        self.assertFalse(await recruit(self.descendant, 'documents.editor'))
        self.assertFalse(await recruit(self.descendant, 'literature.author'))
        frame = self.snapshot_i(self.kernel)
        await self.load_world(self.kernel, frame)
        self.assertTrue(await can_exchange())
        self.assertFalse(await recruit(self.descendant, 'documents.editor'))
        self.assertNotIn('- documents.editor:', announced(self.descendant))
        link_tool('graph_remove_edge', 'direction: both')
        self.assertTrue(await self.wait_for(lambda: any(
            'may not write any' in c.text for m in self.kernel.activities.kernel_get_feed_messages_non_atomic(self.caller)
            for c in m.chunks_non_atomic() if isinstance(c, TextChunk))))
        self.assertFalse(await can_exchange())
        self.assertTrue(await permitted(peer, 'send_message', target_activity_id=self.caller.value,
                                        text='Still in contact with my manager', chunks=(attachment,)))
        with as_module('tester'):
            self.kernel.activities.kernel_delete_activity_atomic(last)
        self.assertTrue(await recruit(self.descendant, 'documents.editor'))
        self.assertFalse(await recruit(self.caller, 'documents.editor'))
        with as_module('tester'):
            self.kernel.activities.kernel_delete_activity_atomic(seventh)
        self.assertTrue(await recruit(self.caller, 'documents.editor'))
        self.assertIn('- documents.editor:', announced(self.caller))
        await install(self.stranger, 'worker')
        skills = announced(self.stranger, 'load_skill')
        for skill in ('files', 'archives-basics', 'python-scripting', 'mcp'):
            self.assertIn(skill, skills)
        self.assertNotIn('documents-making', skills)

    def _post_call(self, agent, call):
        with as_module('tester'):
            self.kernel.activities.kernel_add_message_atomic(agent, Message((TextChunk(call),), author=agent))

    def _received(self, agent, chunk):
        return any(chunk in message.chunks_non_atomic()
                   for message in self.kernel.activities.kernel_get_feed_messages_non_atomic(agent))

    async def _delegate(self, manager, role, source, task):
        acts = self.kernel.activities
        before = set(acts.kernel_get_descendants_atomic(self.room_id))
        self._post_call(manager, f'tool: create_agent\nrole: {role}\ntask: {task}\n'
                                 f'attachments: {source.attachment_reference}')

        def new_agents():
            return [aid for aid in acts.kernel_get_descendants_atomic(self.room_id) if aid not in before
                    and acts.kernel_get_activity_info_atomic(aid).kind == 'agent' and self._received(aid, source)]

        self.assertTrue(await self.wait_for(new_agents), role)
        child, = new_agents()
        return child

    def _check_help_in_requests(self, agent, chapter_text):
        """Собрать обе формы запроса без обращения к модели. Старые ответы могут оставаться в диалоге."""
        state = importlib.import_module('modules.inference.state')
        build = importlib.import_module('modules.inference.build.request').build
        quirks = importlib.import_module('modules.inference.providers.knowledge').DialectQuirks('dummy')
        provider = SimpleNamespace(family='DUMMY', stamp=lambda model: 'dummy/' + model)
        messages = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(agent).messages
        with as_module('inference'):
            for mode in ('field', 'system_text'):
                request, error, _ = build(state.CTX, messages, agent, provider, 'dummy', quirks,
                                          SimpleNamespace(tools_placement=mode), state.SETTINGS)
                self.assertIsNone(error)
                if mode == 'field':
                    root, = [t['description'] for t in request['tools'] if t['name'] == 'calculate']
                else:
                    self.assertNotIn('tools', request)
                    root = request['system']
                self.assertIn('# Results', root)
                self.assertNotIn(chapter_text, root)

    async def test_stock_concierge_and_lead_keep_packaging_after_restore_and_compression(self):
        acts = self.kernel.activities
        modules = self.kernel.modules
        with as_module('tester'):
            await modules.kernel_call_module_function_async('roles', 'roles_set', self.caller, 'concierge')
            source = acts.kernel_create_binary_chunk_from_bytes_atomic(b'approved', extension='md', id_tail='brief')
            acts.kernel_add_message_atomic(self.caller, Message((source,), author=self.root))
        lead = await self._delegate(self.caller, 'orchestrator', source, 'Package only the approved edition.')
        ref = source.attachment_reference
        with as_module('tester'):
            stale = acts.kernel_create_binary_chunk_from_bytes_atomic(b'obsolete', extension='md', id_tail='brief')
            for agent in (self.caller, lead):
                acts.kernel_add_message_atomic(agent, Message((stale,), author=self.root))
        self.assertNotEqual(ref, stale.attachment_reference)
        for agent in (self.caller, lead):
            self.assertTrue(self._feed_contains(agent, 'archives-packaging'))
            self._post_call(agent, 'tool: load_skill\nskill_name: archives-packaging')
            self.assertTrue(await self.wait_for(lambda: self._feed_contains(agent, 'Skill archives-packaging loaded.')))

        async def verify():
            for agent in (self.caller, lead):
                briefs = [c for m in acts.kernel_get_feed_messages_non_atomic(agent) for c in m.chunks_non_atomic()
                          if isinstance(c, BinaryChunk) and c.visible_name == 'brief.md']
                self.assertEqual([c.attachment_reference for c in briefs], [ref, stale.attachment_reference])
                self.assertEqual([await c.read_all_async() for c in briefs], [b'approved', b'obsolete'])
                with as_module('tester'):
                    for tool, args, expected in (
                            ('describe_tool', dict(name='calculate', section='Results'), True),
                            ('archive_create', dict(files=(briefs[0],), names='brief.md', format='zip'), True),
                            ('archive_create', dict(files=(briefs[0],), dest='out.zip'), False),
                            ('archive_extract', dict(archive_path=(briefs[0],), dest='out'), False),
                            ('finish_task', dict(answer='Done'), agent == lead)):
                        result = await modules.kernel_call_module_function_async(
                            'recognizer', 'recognizer_check_tool_call_async', agent, tool, args)
                        self.assertEqual(result['allowed'], expected, (agent, tool, result))
                chapter = 'A tuple returns its items'
                self._check_help_in_requests(agent, chapter)
                seen = {message.id for message in acts.kernel_get_feed_messages_non_atomic(agent)}
                self._post_call(agent, 'tool: describe_tool\nname: calculate\nsection: Results')

                def fresh_answer():
                    return any(isinstance(c, TextChunk) and chapter in c.text
                               for m in acts.kernel_get_feed_messages_non_atomic(agent)
                               if m.id not in seen for c in m.chunks_non_atomic())

                self.assertTrue(await self.wait_for(fresh_answer))

        await verify()
        frame = self.snapshot_i(self.kernel)
        await self.load_world(self.kernel, frame)
        await verify()
        # Real text shortening, without inference. Include the role and skill grants in the compressed range.
        text = {'assert': 'chunk.is_text_with_length_in_range', 'min': 2000, 'max': 2147483647}
        policy = {'meta': {'name': 'handoff'},
                  'targets': [{'chunk_assertion': text, 'analyzer': 'analyzer_text_length',
                               'aggregator': {'kind': 'SUM'}, 'target_value': 1000}],
                  'phases': [{'max_iterations': 3, 'max_useless_iterations': 1, 'actions': [{
                      'kind': 'REPLACE_EACH', 'chunk_assertion': text, 'effector': 'processor_text_truncate',
                      'parameters': {'percent': 90, 'mode': 'middle', 'placeholder': '[shortened]'},
                      'batch_limits': [{'analyzer': 'analyzer_any_constant', 'parameters': {'value': 1},
                                        'aggregator': {'kind': 'SUM'},
                                        'overflow_assertion': {'assert': 'num.greater_than', 'value': 1000}}]}]}]}
        for agent in (lead, self.caller):
            with as_module('tester'):
                acts.kernel_add_message_atomic(agent, Message((TextChunk('discussion ' * 600),), author=self.root))
                report = await modules.kernel_call_module_function_async(
                    'compress', 'compress_feed', agent, None, None, policy)
            self.assertTrue(report['success'], report)
            self.assertTrue(self._feed_contains(agent, '[shortened]'))
        await verify()
        for agent in (lead, self.caller):
            self._post_call(agent, 'tool: archive_create\nfiles: ' + ref + '\nnames: brief.md\nformat: zip')
            self.assertTrue(await self.wait_for(lambda: self._feed_contains(agent, 'zip archive built')))
            archive, = [c for m in acts.kernel_get_feed_messages_non_atomic(agent) for c in m.chunks_non_atomic()
                        if isinstance(c, BinaryChunk) and c.visible_name.endswith('.zip')]
            with zipfile.ZipFile(io.BytesIO(await archive.read_all_async())) as pack:
                self.assertEqual(pack.namelist(), ['brief.md'])
                self.assertEqual(pack.read('brief.md'), b'approved')

    async def test_direct_human_revision_in_editor_feed(self):
        # The smoke copy routes stdin to the root. Exercise a human posting straight to the child as well.
        acts = self.kernel.activities
        with as_module('tester'):
            await self.kernel.modules.kernel_call_module_function_async('roles', 'roles_set', self.caller, 'orchestrator')
            brief = acts.kernel_create_binary_chunk_from_bytes_atomic(b'Harbour guide', extension='txt')
            acts.kernel_add_message_atomic(self.caller, Message((brief,), author=self.root))
        editor = await self._delegate(self.caller, 'documents.editor', brief, 'Make a slide titled Harbour guide.')
        self._post_call(editor, 'tool: load_skill\nskill_name: documents-making')
        self.assertTrue(await self.wait_for(lambda: self._feed_contains(editor, 'Skill documents-making loaded.')))
        with as_module('tester'):
            acts.kernel_add_message_atomic(editor, Message((TextChunk('Use the title Harbour at dusk'),),
                                                          author=ServiceAuthor.STDIN))
        change, = [c.text for m in acts.kernel_get_feed_messages_non_atomic(editor) if m.author == ServiceAuthor.STDIN
                   for c in m.chunks_non_atomic() if isinstance(c, TextChunk) and c.text.startswith('Use the title ')]
        title = change.removeprefix('Use the title ')
        self._post_call(editor, 'tool: create_document\nformat: pptx\n'
                                f'content: <presentation><slide><p>{title}</p></slide></presentation>')

        def slides(agent):
            return [c for m in acts.kernel_get_feed_messages_non_atomic(agent) for c in m.chunks_non_atomic()
                    if isinstance(c, BinaryChunk) and c.extension == 'pptx']

        self.assertTrue(await self.wait_for(lambda: slides(editor)))
        edition, = slides(editor)
        self._post_call(editor, f'tool: finish_task\nanswer: The human requested {title}. Title changed.\n'
                                f'attachments: {edition.attachment_reference}')
        await self.wait_gone(self.kernel, editor)
        received, = slides(self.caller)
        self.assertEqual(edition.id, received.id)
        self.assertTrue(self._feed_contains(self.caller, 'The human requested Harbour at dusk. Title changed.'))
        with zipfile.ZipFile(io.BytesIO(await received.read_all_async())) as book:
            slide = book.read('ppt/slides/slide1.xml')
            self.assertIn(b'Harbour at dusk', slide)
            self.assertNotIn(b'Harbour guide', slide)

    async def test_specialist_escalates_to_either_manager_and_returns_the_human_change(self):
        acts = self.kernel.activities

        with as_module('tester'):
            await self.kernel.modules.kernel_call_module_function_async('roles', 'roles_set', self.caller, 'concierge')
            original = acts.kernel_create_binary_chunk_from_bytes_atomic(b'approved draft')
            acts.kernel_add_message_atomic(self.caller, Message((original,), author=self.root))

        async def escalate(editor, manager, revision):
            with as_module('tester'):
                acts.kernel_add_message_atomic(editor, Message((TextChunk('Please add an illustration.'),),
                                                              author=ServiceAuthor.STDIN))
                draft = acts.kernel_create_binary_chunk_from_bytes_atomic(revision)
                acts.kernel_add_message_atomic(editor, Message((draft,), author=self.root))
            self._post_call(editor, f'tool: send_message\ntarget_activity_id: {manager.value}\n'
                                    'text: The human requested an illustration. This part needs an artist.\n'
                                    f'chunks: {draft.attachment_reference}')
            self.assertTrue(await self.wait_for(lambda: self._received(manager, draft)))
            self._post_call(editor, 'tool: finish_task\nanswer: Partial. Human requested art outstanding.')
            await self.wait_gone(self.kernel, editor)
            return draft

        task = 'Complete the revised edition.'
        direct = await self._delegate(self.caller, 'documents.editor', original, task)
        partial = await escalate(direct, self.caller, b'first revision')
        coordinator = await self._delegate(self.caller, 'orchestrator', partial, task)
        editor = await self._delegate(coordinator, 'documents.editor', partial, task)
        revised = await escalate(editor, coordinator, b'second revision')
        artist = await self._delegate(coordinator, 'images.artist', revised, task)
        with as_module('tester'):
            result = acts.kernel_create_binary_chunk_from_bytes_atomic(b'requested artwork')
            acts.kernel_add_message_atomic(artist, Message((result,), author=self.root))
        for sender, parent in ((artist, coordinator), (coordinator, self.caller)):
            self._post_call(sender, 'tool: finish_task\nanswer: Included the art requested by the human.\n'
                                    f'attachments: {result.attachment_reference}')
            self.assertTrue(await self.wait_for(lambda: self._received(parent, result)))
            await self.wait_gone(self.kernel, sender)
            self.assertTrue(any('requested by the human' in c.text
                                for message in acts.kernel_get_feed_messages_non_atomic(parent)
                                for c in message.chunks_non_atomic() if isinstance(c, TextChunk)))

    async def test_literature_handoff_with_a_manuscript(self):
        acts = self.kernel.activities
        with as_module('tester'):
            await self.kernel.modules.kernel_call_module_function_async('roles', 'roles_set', self.caller, 'concierge')
            manuscript = acts.kernel_create_binary_chunk_from_bytes_atomic(b'chapter one')
            acts.kernel_add_message_atomic(self.caller, Message((manuscript,), author=self.root))

        async def allowed(agent, tool, **arguments):
            with as_module('tester'):
                verdict = await self.kernel.modules.kernel_call_module_function_async(
                    'recognizer', 'recognizer_check_tool_call_async', agent, tool, arguments)
            self.assertTrue(verdict['checked'], verdict)
            return verdict['allowed']

        self.assertFalse(await allowed(self.caller, 'finish_task', answer='placeholder'))
        for name in ('create_agent', 'finish_task'):
            descriptor = self.tool(name)
            self.assertIn('attachments', dict(descriptor.meta)['roles.required_grant_constraints'])
            self.assertTrue(next(arg.optional for arg in descriptor.arguments if arg.name == 'attachments'))
        self.assertTrue(await allowed(self.caller, 'create_agent', role='literature.author', task='Write.'))
        self.assertFalse(await allowed(self.caller, 'create_agent', role='hardware_inspector', task='Inspect.',
                                       attachments=(manuscript,)))
        self.assertFalse(await allowed(self.caller, 'create_agent', role='literature.author', task='Read.',
                                       attachments=(manuscript,) * 17))

        task = 'Read the manuscript.'
        coordinator = await self._delegate(self.caller, 'orchestrator', manuscript, task)
        await self._delegate(coordinator, 'images.artist', manuscript, task)
        await self._delegate(coordinator, 'documents.editor', manuscript, task)
        await self._delegate(coordinator, 'reviewer', manuscript, task)
        team_author = await self._delegate(coordinator, 'literature.author', manuscript, task)
        with as_module('tester'):
            story = acts.kernel_create_binary_chunk_from_bytes_atomic(b'revised chapter', extension='txt')
            acts.kernel_add_message_atomic(team_author, Message((story,), author=self.root))
        self._post_call(team_author, f'tool: finish_task\nanswer: Revised.\nattachments: {story.attachment_reference}')
        self.assertTrue(await self.wait_for(lambda: self._received(coordinator, story)))
        await self.wait_gone(self.kernel, team_author)
        author = await self._delegate(self.caller, 'literature.author', manuscript, task)
        await self._delegate(author, 'documents.editor', manuscript, task)
        adviser = await self._delegate(author, 'literature.adviser', manuscript, task)
        self.assertTrue(await allowed(adviser, 'finish_task', answer='Finished.'))
        with as_module('tester'):
            review = acts.kernel_create_binary_chunk_from_bytes_atomic(b'review notes')
            acts.kernel_add_message_atomic(adviser, Message((review,), author=self.root))
        self._post_call(adviser, f'tool: finish_task\nanswer: Review attached.\nattachments: {review.attachment_reference}')
        self.assertTrue(await self.wait_for(lambda: self._received(author, review)))
        await self.wait_gone(self.kernel, adviser)
        self._post_call(author, f'tool: finish_task\nanswer: Manuscript reviewed.\nattachments: {review.attachment_reference}')
        self.assertTrue(await self.wait_for(lambda: self._received(self.caller, review)))
        await self.wait_gone(self.kernel, author)

    async def test_concierge_checks_decoded_ask_user_choices(self):
        role = self._rights(os.path.join(ROOT, 'modules', 'roles/.roles/concierge.md'))
        right = next(r for r in role if r['tool'] == 'ask_user')
        with as_module('tester'):
            tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(
                right['arguments']['variants']['constraint'], 'yaml', strict=True)
        for lengths, allowed in (([233, 152, 62, 109], False), ([104, 109, 55, 73], True),
                                 ([97, 81, 48, 63], True), ([205] * 9, True), ([1] * 10, False)):
            labels = ['я' * length for length in lengths]
            self.assertEqual(await self.check(tree, json.dumps(labels, ensure_ascii=False)) is True, allowed)
        for invalid in ('["unfinished"', '[1, 2]', 'options = [1]', '[""]', '[["nested"]]',
                        '<choices><option>x</choices>', '<!DOCTYPE options><options/>'):
            self.assertIsNot(await self.check(tree, invalid), True, invalid)

    async def test_concierge_asks_the_human(self):
        """Запуск `research.medium` / `.large` и создание `coder` требуют разрешения человека
        (`gui.user_confirmed`). Окна на стенде нет: такие вызовы отвергаются («спросить некого»), а дешёвые роли
        проходят без вопроса — ветка с вопросом в «или» не вычисляется."""
        rights = {right['tool']: right.get('arguments') or {}
                  for right in self._rights(os.path.join(ROOT, 'modules', 'roles/.roles/concierge.md'))}
        self.assertNotIn('finish_task', rights)
        for tool in ('create_agent', 'create_agent_room'):
            role = rights[tool]['role']['constraint']
            self.assertIn(CONFIRM, role)
            with as_module('tester'):
                role_tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(role, 'yaml', strict=True)
            for name in ('worker', 'reviewer', 'skill_author', 'consultant', 'universal_access.research.tiny', 'Worker',
                         'literature.author', 'concierge', 'orchestrator', 'documents.editor', 'images.artist',
                         'graphics3d.artist', 'video_audio.editor'):
                self.assertIs(await self.check(role_tree, {'value': name}), True, (tool, name))
            for name in ('universal_access.research.medium', 'universal_access.research.large',
                         'universal_access.research.large.searcher', 'literature.chapter_author', 'literature.line_editor',
                         'it_cto', 'it_coder', 'coder', 'CODER', ''):
                value = {'value': name, 'task': 'Implement the requested game feature.'}
                self.assertIsNot(await self.check(role_tree, value), True, (tool, name))

    async def test_concierge_room_grants(self):
        with as_module('tester'):
            await self.kernel.modules.kernel_call_module_function_async('roles', 'roles_set', self.caller, 'concierge')
            brief = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'brief')

        async def allowed(role='concierge', **arguments):
            with as_module('tester'):
                result = await self.kernel.modules.kernel_call_module_function_async(
                    'recognizer', 'recognizer_check_tool_call_async', self.caller, 'create_agent_room',
                    dict(role=role, **arguments))
            self.assertTrue(result['checked'], result)
            return result['allowed']

        self.assertTrue(await allowed())
        self.assertTrue(await allowed('documents.editor', isolation='local', task='Read.', attachments=(brief,)))
        self.assertTrue(await allowed(attachments=(brief,) * 16))
        self.assertFalse(await allowed(attachments=(brief,) * 17))
        self.assertFalse(await allowed('hardware_inspector', task='Inspect.'))
        self.assertFalse(await allowed('coder'))
        for isolation in ('process', 'container', 'Local', 'remote'):
            self.assertFalse(await allowed(isolation=isolation), isolation)
        for key in ('additional_roles', 'model', 'provider', 'generation_params'):
            self.assertFalse(await allowed(**{key: 'coder'}), key)

    def _feed_contains(self, agent, text):
        return any(text in chunk.text for msg in self.kernel.activities.kernel_get_feed_messages_non_atomic(agent)
                   for chunk in msg.chunks_non_atomic() if isinstance(chunk, TextChunk))

    async def _open_background_room(self, role, **arguments):
        acts = self.kernel.activities

        def rooms():
            return {aid for aid in acts.kernel_get_descendants_atomic(self.room_id)
                    if isinstance(acts.kernel_find_activity_atomic(aid), RoomActivity)}

        before = rooms()
        payload = ToolLaunchParams('create_agent_room', (('role', role), ('isolation', 'local'), *arguments.items()))
        call = self.kernel.kernel_generate_tool_call_text_atomic('run_in_background', (), payload=payload)
        self._post_call(self.caller, call)
        self.assertTrue(await self.wait_for(lambda: rooms() - before), call)
        room, = rooms() - before
        self.assertTrue(await self.wait_for(lambda: self._feed_contains(self.caller, room.value)))
        return acts.kernel_get_activity_info_atomic(room).root_activity_id

    async def test_concierge_starts_three_background_rooms_and_an_agent_here(self):
        acts = self.kernel.activities
        with as_module('tester'):
            await self.kernel.modules.kernel_call_module_function_async('roles', 'roles_set', self.caller, 'concierge')
            brief = acts.kernel_create_binary_chunk_from_bytes_atomic(b'only for the third room')
            acts.kernel_add_message_atomic(self.caller, Message((brief,), author=self.root))

        empty = await self._open_background_room('concierge')
        travel = await self._open_background_room('concierge', task='Plan a trip.')
        project = await self._open_background_room('concierge', task='Read the attached brief.', attachments=(brief,))
        self.assertTrue(await self.wait_for(lambda: self._received(project, brief)))
        self.assertTrue(self._feed_contains(travel, 'Plan a trip.'))
        self.assertFalse(any(self._received(root, brief) for root in (empty, travel)))
        local = await self._delegate(self.caller, 'concierge', brief, 'Discuss this brief here.')
        self.assertEqual(acts.kernel_get_activity_info_atomic(local).room_id, self.room_id)
        for agent in (empty, travel, project, local):
            with as_module('tester'):
                role = self.kernel.modules.kernel_call_module_function_atomic('roles', 'roles_identify', agent)
            self.assertIsNotNone(role)
            self.assertEqual(role[0], 'concierge')
        self.assertFalse(any(msg.meta.find_visible('roles.task')[0]
                             for msg in acts.kernel_get_feed_messages_non_atomic(empty)))
        ids = {acts.kernel_get_activity_info_atomic(root).room_id for root in (empty, travel, project, local)}
        self.assertEqual(len(ids), 4)

    async def test_background_specialist_returns_report_and_attachment(self):
        acts = self.kernel.activities
        with as_module('tester'):
            await self.kernel.modules.kernel_call_module_function_async('roles', 'roles_set', self.caller, 'concierge')
        editor = await self._open_background_room('documents.editor', task='Prepare the reading list.')
        self.assertTrue(await self.wait_for(lambda: self._feed_contains(editor, 'Prepare the reading list.')))
        with as_module('tester'):
            result = acts.kernel_create_binary_chunk_from_bytes_atomic(b'reading list')
            acts.kernel_add_message_atomic(editor, Message((result,), author=self.root))
        self._post_call(editor, f'tool: finish_task\nanswer: Delivered the list.\nattachments: {result.attachment_reference}')
        self.assertTrue(await self.wait_for(lambda: self._received(self.caller, result)))
        self.assertTrue(self._feed_contains(self.caller, 'Delivered the list.'))
        self.assertFalse(acts.kernel_activity_exists_atomic(editor))

    async def test_coder_execution_rights(self):
        role = os.path.join(ROOT, 'modules', 'roles', '.roles', 'coder.md')
        rights = {right['tool']: right for right in self._rights(role)}
        shell = 'run_shell_command_full'
        python = 'run_python_full'
        self.assertEqual(set(rights[shell]['arguments']), {'command', 'working_directory', 'context'})
        self.assertEqual(set(rights[python]['arguments']), {'script', 'context', 'inputs', 'attachments'})
        self.assertNotIn('additional_roles', rights['create_agent']['arguments'])
        self.assertTrue(all(dict(self.tool(name).meta)['only_direct_resolution'] for name in (shell, python)))
        with as_module('tester'):
            issues = self.kernel.modules.kernel_call_module_function_non_atomic(
                'roles', 'roles_check_rights', list(rights.values()), ())
        self.assertEqual(issues, ())

        cases = (
            ('create_agent', 'role', ('hardware_inspector',), ('coder', 'worker', 'concierge')),
            (shell, 'command',
             ('git status --short', 'python3 -m unittest', 'py -m pytest', 'dotnet test',
              'npm run build', 'cmake -G "Ninja" -S . -B build', 'clang -g example.c'),
             ('', 'sudo example', 'git clean -fdx', 'git push', 'npm publish', 'npm install -g example',
              'python -c "print(1)"', 'npm test && git status', 'npm test\ngit status', 'npm run %SCRIPT%',
              'git status ' + 'x' * 4000)),
            (python, 'script',
             ('print(1)', 'from pathlib import Path\nprint(Path.cwd())', 'import unittest\nunittest.main()',
              'import os\nprint(os.getcwd())', 'x = 1\n' + '# x\n' * 4800),
             ('', '   ', 'print(1)\x00', 'shutil.rmtree(project)', 'os . system(command)',
              'subprocess.run(args)', 'exec(source)', 'x' * 20001)),
            (shell, 'working_directory',
             (self.workdir, os.path.join(self.workdir, 'notes'), 'notes'),
             ('..', '../modules', '/etc', '')),
        )
        for tool, argument, accepted, rejected in cases:
            with as_module('tester'):
                tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(
                    rights[tool]['arguments'][argument]['constraint'], 'yaml', strict=True)
            for values, expected in ((accepted, True), (rejected, False)):
                for value in values:
                    with self.subTest(tool=tool, argument=argument, value=value[:75]):
                        check = await self.check(tree, value)
                        self.assertEqual(check is True, expected, check)

    async def test_searcher_can_send_evidence_only_to_its_parent(self):
        modules = self.kernel.modules
        with as_module('tester'):
            await modules.kernel_call_module_function_async('roles', 'roles_set', self.caller,
                                                            'universal_access.research.large.searcher')
            chunk = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'control image')
            for target, chunks, allowed in ((self.root, (chunk,), True), (self.descendant, (chunk,), False),
                                            (self.descendant, (), True), (self.root, (chunk,) * 5, False)):
                args = {'target_activity_id': target.value, 'text': 'Source found.', 'chunks': chunks}
                verdict = await modules.kernel_call_module_function_async(
                    'recognizer', 'recognizer_check_tool_call_async', self.caller, 'send_message', args)
                self.assertTrue(verdict['checked'], verdict)
                self.assertEqual(verdict['allowed'], allowed, verdict)

    async def test_coder_delivers_via_the_working_folder(self):
        # Only synthetic data in the stand's temporary workspace. Cross the default 1 MiB I/O window.
        acts = self.kernel.activities
        agent = self.caller
        data = bytes(range(256)) * 4297 + b'\x00\r\n\xff'
        with as_module('tester'):
            await self.kernel.modules.kernel_call_module_function_async('roles', 'roles_set', agent, 'coder')
            source = acts.kernel_create_binary_chunk_from_bytes_atomic(data, extension='bin', id_tail='original')
            acts.kernel_add_message_atomic(agent, Message((source,), author=self.root))

        self._post_call(agent, 'tool: load_skill\nskill_name: files')
        self.assertTrue(await self.wait_for(lambda: self._feed_contains(agent, 'Skill files loaded.')))
        original, script, result = [os.path.join(self.workdir, name) for name in
                                    ('original.bin', 'convert.py', 'result.bin')]
        self._post_call(agent, 'tool: write_file\npath: original.bin\nmode: attachment\n'
                               f'content: {source.attachment_reference}')
        # A file is visible after the first window. Wait for write_file to finish.
        self.assertTrue(await self.wait_for(lambda: self._feed_contains(agent, f'{len(data)} bytes written')))
        self.assertEqual(world.read_bytes(original), data)
        world.write_text(script, 'from pathlib import Path\n'
                                 f'Path({result!r}).write_bytes(Path({original!r}).read_bytes()[::-1])\n'
                                 'print("Converted the workspace sample")\n')
        self._post_call(agent, 'tool: run_python_file_full\npath: convert.py\ncontext: Convert the example')
        self.assertTrue(await self.wait_for(lambda: self._feed_contains(agent, 'Converted the workspace sample')))
        self.assertEqual(world.read_bytes(result), data[::-1])

        def received_files():
            return [c for m in acts.kernel_get_feed_messages_non_atomic(agent) for c in m.chunks_non_atomic()
                    if isinstance(c, BinaryChunk) and c.visible_name == 'result.bin']

        self._post_call(agent, 'tool: read_binary_file\npath: result.bin')
        self.assertTrue(await self.wait_for(received_files))
        attachment, = received_files()
        self.assertNotEqual(source.id, attachment.id)
        self._post_call(agent, f'tool: finish_task\nanswer: Delivered\nattachments: {attachment.attachment_reference}')
        await self.wait_gone(self.kernel, agent)
        self.assertTrue(self._received(self.root, attachment))
        self.assertEqual(await attachment.read_all_async(), data[::-1])

    async def test_coder_publishes_from_saved_python_without_disk_data_files(self):
        acts = self.kernel.activities
        agent = self.caller
        with as_module('tester'):
            await self.kernel.modules.kernel_call_module_function_async('roles', 'roles_set', agent, 'coder')
            source = acts.kernel_create_binary_chunk_from_bytes_atomic(b'a\x00b', extension='bin', id_tail='original')
            acts.kernel_add_message_atomic(agent, Message((source,), author=self.root))
        self._post_call(agent, 'tool: load_skill\nskill_name: files')
        self.assertTrue(await self.wait_for(lambda: self._feed_contains(agent, 'Skill files loaded.')))
        world.write_text(os.path.join(self.workdir, 'memory.py'),
                         'data = sfs.read_bytes(feed_attachments_dir + "/original.bin")\n'
                         'publish_result(data[::-1], id_tail="Result", extension="dat")\n'
                         'publish_result(data, id_tail="Result", extension="dat")\n'
                         'raise ValueError("after both")\n')
        self._post_call(agent, 'tool: run_python_file_full\npath: memory.py\ncontext: Check selected input\n'
                               f'attachments: {source.attachment_reference}')
        self.assertTrue(await self.wait_for(lambda: self._feed_contains(agent, 'after both'), seconds=60),
                        [c.text[-250:] for m in acts.kernel_get_feed_messages_non_atomic(agent)[-2:]
                         for c in m.chunks_non_atomic() if isinstance(c, TextChunk)])
        results = [c for m in acts.kernel_get_feed_messages_non_atomic(agent) for c in m.chunks_non_atomic()
                   if isinstance(c, BinaryChunk) and c.visible_name == 'Result.dat']
        self.assertEqual([bytes(await c.read_all_async()) for c in results], [b'b\0a', b'a\0b'])
        self.assertNotEqual(results[0].id, results[1].id)
        self._post_call(agent, f'tool: finish_task\nanswer: Delivered\nattachments: {results[0].attachment_reference}')
        await self.wait_gone(self.kernel, agent)
        self.assertTrue(self._received(self.root, results[0]))
        self.assertFalse(self._received(self.root, results[1]))

    async def test_name_list_help_and_full_runners_with_a_test_grant(self):
        # The stock coder omits packages. Only this test agent receives a grant for the three test imports.
        modules = self.kernel.modules
        agent = self.caller
        state = importlib.import_module('modules.python_scripts.state')
        self.assertTrue(await self.wait_for(lambda: state.CATALOG is not None, seconds=60))
        for tool in ('run_python', 'run_python_file', 'run_python_full', 'run_python_file_full', 'run_shell_command'):
            info = self.tool(tool)
            shell = tool == 'run_shell_command'
            field = 'commands' if shell else 'packages'
            for lang, words in (('en', ('comma', 'semicolon')), ('ru', ('запят', 'точк'))):
                with self.subTest(tool=tool, lang=lang), as_module('tester'):
                    argument = modules.kernel_call_module_function_non_atomic(
                        'roles', 'roles_render_tool_description', info, lang, argument=field)
                    for text in (self._render_help(info, lang, 0), argument):
                        for word in words:
                            self.assertIn(word, text)
            chapter = 'Commands' if shell else 'Environment/Packages' if tool.endswith('_full') else 'Packages'
            self.assertIn('mix', self._render_help(info, 'en', 1, chapter))

        source = 'import Documents, Matplotlib, Codes\npublish_result("|".join(p.__name__ for p in (Documents, Matplotlib, Codes)))'
        world.write_text(os.path.join(self.workdir, 'names.py'), source)
        allow = {'constraint': 'assert: const.true'}
        names = 'Documents, Matplotlib; Codes'
        for tool, fields in (('read_file', ('path', 'max_len', 'mode', 'format')),
                             ('run_python_full', ('script', 'packages')), ('run_python_file_full', ('path', 'packages'))):
            args = dict.fromkeys(fields, allow)
            if 'packages' in args:
                args['packages'] = {'constraint': f'assert: str.value_in\nvalues: ["{names}"]'}
            with as_module('tester'):
                await modules.kernel_call_module_function_async(
                    'roles', 'roles_set_tool_grant', agent, tool, dict(tool=tool, arguments=args), 'add')
        for index, (tool, field) in enumerate((('run_python_full', ('script', source)),
                                               ('run_python_file_full', ('path', 'names.py'))), 1):
            with as_module('tester'):
                call = self.kernel.kernel_generate_tool_call_text_atomic(tool, (field, ('packages', names)))
            self._post_call(agent, call)

            def received():
                messages = self.kernel.activities.kernel_get_feed_messages_non_atomic(agent)
                return sum('Documents|Matplotlib|Codes' in chunk.text for msg in messages
                           for chunk in msg.chunks_non_atomic() if isinstance(chunk, TextChunk)) == index

            self.assertTrue(await self.wait_for(received, seconds=30), tool)

    async def test_coder_script_inputs_inline_and_from_file(self):
        role = os.path.join(ROOT, 'modules', 'roles', '.roles', 'coder.md')
        arguments = {right['tool']: right['arguments'] for right in self._rights(role) if 'arguments' in right}
        expected = {'run_python_full': {'script', 'context', 'inputs', 'attachments'},
                    'run_python_file_full': {'path', 'context', 'hidden_script', 'inputs', 'attachments'}}
        for name, fields in expected.items():
            self.assertEqual(set(arguments[name]), fields)
            with as_module('tester'):
                tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(
                    arguments[name]['inputs']['constraint'], 'yaml', strict=True)
            for value in ('count: 2', 'label: test', 'enabled: true'):
                self.assertIs(await self.check(tree, value), True, (name, value))
            for value in ('[]', '{}', 'class: x', 'feed_attachments_dir: x', 'publish_result: x', 'sfs: x', 'arg: [nested]'):
                self.assertIsNot(await self.check(tree, value), True, (name, value))

    async def test_coder_web_denials_override_skill_grants(self):
        tools = ('web_search', 'open', 'fetch', 'download', 'download_async', 'download_inline',
                 'get_info', 'get_size', 'get_type', 'get_creation_date', 'get_change_date', 'get_hash')
        constraint = 'assert: str.length_in_range\nmin: 1\nmax: 2048\n'
        grants = [
            {'tool': name, 'arguments': {argument.name: {'constraint': constraint}
                                         for argument in self.tool(name).arguments if not argument.optional}}
            for name in tools
        ]
        modules = self.kernel.modules
        with as_module('tester'):
            await modules.kernel_call_module_function_async('roles', 'roles_set', self.caller, 'coder')
            generation = self.kernel.activities.kernel_get_feed_generation_atomic(self.caller)
        with as_module('skills'):
            await modules.kernel_call_module_function_async('roles', 'roles_replace_skill_grants', self.caller,
                                                             'test-web', grants, (), generation)
        with as_module('tester'):
            for name in (*tools, 'run_python_full', 'run_shell_command_full'):
                with self.subTest(tool=name):
                    verdict = modules.kernel_call_module_function_atomic('recognizer', 'recognizer_is_tool_allowed',
                                                                        self.caller, name)
                    if name in tools:
                        self.assertEqual(verdict, {'allowed': False, 'reason': 'denied'})
                    else:
                        self.assertTrue(verdict['allowed'], verdict)

    async def test_concierge_graph_rejects_coder_roles(self):
        role = os.path.join(ROOT, 'modules', 'roles', '.roles', 'concierge.md')
        right = next(right for right in self._rights(role) if right['tool'] == 'static_graph')
        with as_module('tester'):
            graph = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(
                right['arguments']['graph']['constraint'], 'yaml', strict=True)
        text = self._render_help(self.tool('static_graph'), 'en', 1.0, 'Example')
        example = text.split('```yaml\n', 1)[1].split('\n```', 1)[0]
        self.assertIs(await self.check(graph, example), True)
        links = [_link(SELF, 'w'), _link('w', 'p')]
        program = _program('p', 'script_node_python')
        self.assertIs(await self.check(graph, _graph([_agent('w', 'worker', 'reviewer'), program], links)), True)
        for profile in ('documents.editor', 'images.artist', 'graphics3d.artist', 'video_audio.editor'):
            self.assertIs(await self.check(graph, _graph([_agent('w', profile), program], links)), True)
            self.assertIsNot(await self.check(graph, _graph([_agent('w', 'worker', profile), program], links)), True)
        for name in ('coder', 'CODER'):
            for node in (_agent('w', name), _agent('w', 'worker', name)):
                self.assertIsNot(await self.check(graph, _graph([node, program], links)), True, node)

    async def test_tools_have_few_arguments(self):
        """Решение владельца 03.11: у тула не больше 10 аргументов (модель путается в длинных схемах, а каждому
        аргументу в праве нужно своё настоящее ограничение); от 8 — только по перечню известных: новый широкий тул —
        решение, а не молчание. Двойники `virt_*` модуля файлов считаются как их оригиналы."""
        with as_module('tester'):
            tools = self.kernel.tools.kernel_get_tools_atomic()
        counts = {info.name: len(info.arguments) for info in tools}
        too_many = sorted(f'{name}: {n}' for name, n in counts.items() if n > MAX_ARGUMENTS
                          and _plain(name) not in OVER_LIMIT_PENDING)
        self.assertEqual(too_many, [], f'больше {MAX_ARGUMENTS} аргументов')
        wide = sorted({_plain(name) for name, n in counts.items() if WIDE_ARGUMENTS <= n <= MAX_ARGUMENTS})
        self.assertEqual(sorted(set(wide) - KNOWN_WIDE), [], f'новый тул с {WIDE_ARGUMENTS}+ аргументами — решение')
        self.assertEqual(sorted(KNOWN_WIDE - set(wide)), [], 'перечень известных устарел — убрать лишнее')

    async def test_the_interface_window_may_do_everything(self):
        problems = []
        for rel in WINDOW_FILES:
            for right in self._rights(os.path.join(ROOT, 'modules', rel)):
                info = self.tool(right['tool'])
                arguments = right.get('arguments') or {}
                missing = [argument.name for argument in info.arguments if argument.name not in arguments]
                if missing:
                    problems.append(f'{rel}: {right["tool"]} — без права на {", ".join(missing)}')
                for argument, spec in arguments.items():
                    where = f'{rel}: {right["tool"]}.{argument}'
                    if spec['constraint'].split() != ['assert:', 'const.true']:
                        problems.append(f'{where} — ограничено: {spec["constraint"]!r}')
                        continue
                    with as_module('tester'):
                        tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(spec['constraint'], 'yaml',
                                                                                         name=where, strict=True)
                    if await self.check(tree, 'x' * 1992) is not True:
                        problems.append(f'{where} — не пропускает')
        self.assertEqual(problems, [], '\n'.join(problems))

    async def test_every_right_is_a_real_constraint(self):
        problems = []
        checked = 0
        for rel in FILES:
            who = _who(rel)
            for right in self._rights(os.path.join(ROOT, 'modules', rel)):
                info = self.tool(right['tool'])
                defaults = {argument.name: argument.default for argument in info.arguments}
                for argument, spec in (right.get('arguments') or {}).items():
                    where = f'{rel}: {right["tool"]}.{argument}'
                    text = spec['constraint']
                    self.assertNotIn('const.true', text, where)
                    with as_module('tester'):
                        tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(text, 'yaml', name=where,
                                                                                         strict=True)
                    if (right['tool'], argument) in OWN_TESTS or spec.get('uses'):
                        continue  # с `uses` корень — словарь; такие деревья проверяет смоук (`.claude/notes/smoke`)
                    if CONFIRM in text:
                        continue  # спрашивает человека — свой тест ниже (`test_concierge_asks_the_human`)
                    accept, reject = self.samples(who, right['tool'], argument)
                    if KIND.get((right['tool'], argument), argument) not in CLOSED:
                        self.assertGreaterEqual(len(accept), 5, where)
                    self.assertGreaterEqual(len(reject), 5, where)
                    for sample, want in [(s, True) for s in accept] + [(s, False) for s in reject]:
                        got = await self.check(tree, self.value(sample))
                        checked += 1
                        if (got is True) != want:
                            problems.append(f'{where}: {str(sample)[:40]!r} → {"пропущено" if got is True else got}')
                    if defaults.get(argument) is not None:
                        got = await self.check(tree, defaults[argument])
                        if got is not True:
                            problems.append(f'{where}: умолчание {defaults[argument]!r} не проходит: {got}')
        self.assertEqual(problems, [], '\n'.join(problems))
        self.assertGreater(checked, 700, 'проверок слишком мало — примеры не подставились')
