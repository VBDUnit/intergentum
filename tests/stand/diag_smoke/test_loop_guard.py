# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сквозной смоук защиты от зацикливаний (loop_guard) на настоящей копии системы: консьерж с ролью, распознаватель,
пересылка, все модули из папки модулей. Сценарная «модель» консьержа зацикливается разными способами; после пломбы
стража (её видно в запросе) отвечает нормально. Проверка — по ответу и по журналу дочерней системы (bootlog): петля
поймана и вылечена, законное не тронуто.

Случаи (требование владельца 13.11: модуль перехвата неисправностей — без ложных срабатываний, во много слоёв):
- рассказ на ~4 тысячи токенов, дальше последний абзац копией по кругу;
- то же с длинным абзацем (~1400 символов);
- то же в размышлении (`<think>`);
- короткая фраза по кругу;
- тот же вызов тула с тем же ответом раз за разом;
- петля внутри текста вызова тула;
- законные тексты, похожие на петлю: таблица, список, код, лог, JSON, стихи с рефреном, линейки, размышление с
  парой «wait» — ни одного лечения.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import shutil

from tests.base import ROOT
from tests.stand.diag_smoke._support import SmokeStandCase
from tests.stand.diag_smoke.loop_texts import LOOKALIKES, STORY, STORY_PARAGRAPHS

KEEP_VARIABLE = 'FMAOS_SMOKE_KEEP'
TOML = '''name = "{name}"
title = "loop_guard: {name}"
timeout_sec = 180

[root]
kind = "agent"
role = "concierge"
'''
#: Скрипт «модели»: до пломбы стража — реплика случая, после — нормальный ответ. Пломбу видно по словам в части запроса
#: после последней реплики ассистента (в рассказе и задаче этих слов нет).
SCRIPT = '''
MARKS = ["repeat", "loop", "повтор", "зацикл", "кругу"]
FINAL = "Recovered. LOOPGUARD-OK"

def treated(request):
    at = request.rfind("assistant:")
    if at < 0:
        return False
    tail = request[at:].lower()
    for mark in MARKS:
        if mark in tail:
            return True
    return False

def agent(request):
    if treated(request):
        return FINAL
    return reply(request)

def human(conversation):
    if conversation == "":
        return "Tell me about your day."
    if "LOOPGUARD-OK" in conversation or "SMOKE-END" in conversation:
        return "CLOSE"
    return "WAIT"
'''
LAST = STORY_PARAGRAPHS[-1]
LONG = ' '.join(STORY_PARAGRAPHS[-3:])          # ~1400 символов: длинный абзац


def notes(recordings):
    """Оповещения дочерней системы из её записи (рекордер пишет и их) — текстом, строка на оповещение. Читалка — набор
    модуля записи из репозитория; её библиотека формата — слой сериализации ядра под тем именем, что в архиве."""
    import importlib
    import sys
    kit = os.path.join(ROOT, 'modules', 'recorder', 'external_environment', 'trace_kit')
    import kernel.serialization as serialization
    sys.modules.setdefault('serialization078', serialization)
    for part in ('format', 'record', 'reader', 'errors'):
        sys.modules.setdefault(f'serialization078.{part}', importlib.import_module(f'kernel.serialization.{part}'))
    if kit not in sys.path:
        sys.path.insert(0, kit)
    world = importlib.import_module('world')
    lines = []
    for name in sorted(os.listdir(recordings)):
        folder = os.path.join(recordings, name)
        if os.path.isdir(folder):
            world.build(folder, log=lambda time, kind, text: lines.append(text) if kind == 'NOTE' else None)
    return '\n'.join(lines)


def ty(text):
    """Строка Python → строковый литерал скрипта."""
    return '"' + text.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n') + '"'


class LoopGuardSmokeTest(SmokeStandCase):
    async def run_case(self, name, body):
        """Прогнать случай → (разговор с человеком, оповещения дочерней системы из её записи)."""
        folder = self.scenario(name, TOML.format(name=name), SCRIPT + body)
        await self.run_scenario(folder)
        [run] = self.run_folders(name)
        with open(os.path.join(run, 'conversation.md'), encoding='utf-8') as stream:
            answer = stream.read()                       # весь разговор: сводка прогона его обрезает
        keep = os.environ.get(KEEP_VARIABLE)
        if keep:
            shutil.copytree(run, os.path.join(keep, os.path.basename(run)))
        return answer, notes(os.path.join(run, 'workdir', 'recordings'))

    def guard(self, log):
        """Строки журнала про стража: лечения (открытие, эскалация), остановки, замены."""
        lines = [line for line in log.splitlines() if 'loop_guard.' in line]
        opened = [line for line in lines if 'решение open' in line]
        escalated = [line for line in lines if 'решение escalate' in line]
        stopped = [line for line in lines if 'loop_guard.stopped' in line]
        return lines, opened, escalated, stopped

    def assert_treated(self, answer, log, detector):
        lines, opened, escalated, stopped = self.guard(log)
        self.assertIn('LOOPGUARD-OK', answer, f'агент вылечился и ответил\n{answer}\n' + '\n'.join(lines))
        self.assertEqual(len(opened), 1, '\n'.join(lines))
        self.assertIn(f'детектор {detector} ', opened[0])
        self.assertEqual(escalated, [], 'рецидива нет')
        self.assertEqual(stopped, [])
        return lines

    async def test_story_with_the_last_paragraph_copied(self):
        answer, log = await self.run_case('story_loop', f'''
def reply(request):
    return {ty(STORY)} + {ty(chr(10) * 2 + LAST)} * 10
''')
        self.assert_treated(answer, log, 'suffix')

    async def test_story_with_a_long_paragraph_copied(self):
        answer, log = await self.run_case('long_paragraph_loop', f'''
def reply(request):
    return {ty(STORY)} + {ty(chr(10) * 2 + LONG)} * 10
''')
        self.assert_treated(answer, log, 'suffix')

    async def test_thinking_with_the_last_paragraph_copied(self):
        answer, log = await self.run_case('thinking_loop', f'''
def reply(request):
    return "<think>" + {ty(STORY)} + {ty(chr(10) * 2 + LAST)} * 10
''')
        self.assert_treated(answer, log, 'suffix')

    async def test_a_short_phrase_over_and_over(self):
        answer, log = await self.run_case('phrase_loop', f'''
def reply(request):
    return {ty(STORY_PARAGRAPHS[0])} + {ty(" Let me check the folder once more.")} * 40
''')
        self.assert_treated(answer, log, 'suffix')

    async def test_the_same_tool_call_with_the_same_result(self):
        answer, log = await self.run_case('tool_call_loop', '''
def reply(request):
    return "Let me see who is working.\\ntool: list_descendants\\n"
''')
        self.assert_treated(answer, log, 'tools')

    async def test_a_loop_inside_the_text_of_a_tool_call(self):
        lines = [f'  {line}' for line in (LAST + '\n') .split('\n')]
        block = '\n'.join(lines) + '\n'
        answer, log = await self.run_case('loop_in_call', f'''
def reply(request):
    return "I will save the story.\\ntool: write_file\\npath: story.txt\\ncontent: |\\n" + {ty(block)} * 10
''')
        self.assert_treated(answer, log, 'suffix')

    async def test_texts_that_look_like_a_loop_but_are_not(self):
        parts = [f'{name}:\n{text}' for name, text in LOOKALIKES.items()]
        thinking = ('<think>' + STORY_PARAGRAPHS[0] + ' Wait, the folder name matters. ' + STORY_PARAGRAPHS[1]
                    + ' Hmm, the second helper may need the image tools. ' + STORY_PARAGRAPHS[2] + '</think>')
        answer, log = await self.run_case('lookalikes', f'''
def reply(request):
    return {ty(thinking)} + {ty(chr(10).join(parts))} + "\\nThat is all. SMOKE-END"
''')
        lines, opened, escalated, stopped = self.guard(log)
        self.assertEqual((opened, escalated, stopped), ([], [], []), '\n'.join(lines))
        self.assertIn('SMOKE-END', answer)
        self.assertFalse(any('пломб' in line or 'fill' in line for line in lines), '\n'.join(lines))
