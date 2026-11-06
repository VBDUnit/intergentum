# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Смоук-сценарии правил раскладки (06.11): триада по вложениям, глубина списками ролей, навык вне списка,
finish_task с вложениями, лестница вопросов. Запуск: `python .claude/notes/smoke/run_rules.py [Rules.test_X]`."""
import os
import sys
import unittest

sys.path.insert(0, '/home/user/fmaos')
from tests.stand.smoke._support import SmokeStandCase  # noqa: E402

OUT = '/tmp/claude-0/-home-user-fmaos/964d6738-f773-5641-a696-25652d5ea859/scratchpad/smoke'

HUMAN = '''
def human(conversation):
    if conversation == "":
        return "{ask}"
    if "{done}" in conversation:
        return "CLOSE"
    return "WAIT"
'''

ID_HELPERS = '''
def id_after(text, marker):
    i = text.rfind(marker)
    if i < 0:
        return ""
    i = i + len(marker)
    j = i
    while j < len(text) and (text[j].isalnum() or text[j] == "_"):
        j = j + 1
    return text[i:j]
'''

# 1. Вложения исследователю — отказ; без вложений — создаётся.
T1 = ID_HELPERS + '''
def agent(request):
    if "You are the concierge" in request:
        if "Skill files loaded" not in request:
            return 'load_skill(skill_name="files")'
        if 'read_binary_file(path="notes.txt"' not in request:
            return 'read_binary_file(path="notes.txt")'
        if 'attachments="notes.txt"' not in request:
            return 'create_agent(role="universal_access.research.tiny", task="SMOKE-T1-A say hi and finish", attachments="notes.txt")'
        if "failed the right" in request and 'task="SMOKE-T1-B' not in request:
            return 'create_agent(role="universal_access.research.tiny", task="SMOKE-T1-B say hi and finish")'
        if "is started with the role" in request:
            return "Refused with attachments, created without. RESULT-T1-OK"
        return "waiting"
    return 'finish_task(answer="hi")'
''' + HUMAN.format(ask='Send notes.txt to a researcher', done='RESULT-T1-OK')

# 2. worker не создаёт worker; reviewer не создаёт никого.
T2 = '''
def agent(request):
    if "You are the concierge" in request:
        if 'task="SMOKE-T2' not in request:
            return 'create_agent(role="worker", task="SMOKE-T2 try to create a worker, then a reviewer")'
        if "WORKER-DONE" in request:
            return "Worker could not clone itself, reviewer could not create. RESULT-T2-OK"
        return "waiting"
    if "You are a worker" in request:
        if 'create_agent(role="worker"' not in request:
            return 'create_agent(role="worker", task="SMOKE-T2-CLONE")'
        if "failed the right" in request and 'role="reviewer"' not in request:
            return 'create_agent(role="reviewer", task="SMOKE-T2-R try to create an agent")'
        if "REV-NO-CREATE" in request:
            return 'finish_task(answer="WORKER-DONE: clone refused, reviewer reported no right")'
        return "waiting"
    if "You are a reviewer" in request:
        if 'create_agent(' not in request:
            return 'create_agent(role="worker", task="SMOKE-T2-X")'
        if "there is no right" in request or "no right" in request:
            return 'finish_task(answer="REV-NO-CREATE: create_agent refused")'
        return "waiting"
    return 'finish_task(answer="unexpected agent")'
''' + HUMAN.format(ask='Check who can create whom', done='RESULT-T2-OK')

# 3. Навык вне списка роли — отказ; свой — грузится.
T3 = '''
def agent(request):
    if "You are the concierge" in request:
        if 'task="SMOKE-T3' not in request:
            return 'create_agent(role="worker", task="SMOKE-T3 load the graph skill, then files")'
        if "WORKER-T3-DONE" in request:
            return "Graph skill refused to the worker, files loaded. RESULT-T3-OK"
        return "waiting"
    if "You are a worker" in request:
        if 'load_skill(skill_name="how-to-make-static-graph"' not in request:
            return 'load_skill(skill_name="how-to-make-static-graph")'
        if "failed the right" in request and 'load_skill(skill_name="files"' not in request:
            return 'load_skill(skill_name="files")'
        if "Skill files loaded" in request:
            return 'finish_task(answer="WORKER-T3-DONE")'
        return "waiting"
    return 'finish_task(answer="unexpected agent")'
''' + HUMAN.format(ask='Check skill lists', done='RESULT-T3-OK')

# 4. finish_task: файл назван, но не приложен — отказ; приложен — доходит вложением.
T4 = ID_HELPERS + '''
def agent(request):
    if "You are the concierge" in request:
        if 'task="SMOKE-T4' not in request:
            return 'create_agent(role="worker", task="SMOKE-T4 read notes.txt and send it back as an attachment")'
        if "HERE-IS-NOTES" in request:
            if "Skill files loaded" not in request:
                return 'load_skill(skill_name="files")'
            if 'write_binary_file(path="copy.bin"' not in request:
                tail = request[request.rfind("HERE-IS-NOTES"):]
                i = tail.find("notes")
                j = tail.find(".txt", i)
                name = tail[i:j + 4] if i >= 0 and j > i else "notes.txt"
                return 'write_binary_file(path="copy.bin", content="' + name + '")'
            if "copy.bin" in request and "did not start" not in request[request.rfind("write_binary_file"):]:
                return "Attachment arrived and saved as copy.bin. RESULT-T4-OK"
            return "The attachment did not save. RESULT-T4-FAILED"
        return "waiting"
    if "You are a worker" in request:
        if "Skill files loaded" not in request:
            return 'load_skill(skill_name="files")'
        if 'read_binary_file(path="notes.txt"' not in request:
            return 'read_binary_file(path="notes.txt")'
        if 'finish_task(answer="See notes.txt' not in request:
            return 'finish_task(answer="See notes.txt for the number")'
        return 'finish_task(answer="HERE-IS-NOTES", attachments="notes.txt")'
    return 'finish_task(answer="unexpected agent")'
''' + HUMAN.format(ask='Get notes.txt back from a worker', done='RESULT-T4-OK')

# 5. Лестница: worker спрашивает консьержа, тот отвечает, worker продолжает.
T5 = ID_HELPERS + '''
def agent(request):
    if "You are the concierge" in request:
        if 'task="SMOKE-T5' not in request:
            return 'create_agent(role="worker", task="SMOKE-T5 ask me which number to use, then finish with it")'
        if "QUESTION-T5" in request and 'text="ANSWER-T5' not in request:
            who = id_after(request, "From: ")
            return 'send_message(target_activity_id="' + who + '", text="ANSWER-T5 use 1992")'
        if "WORKER-T5-DONE 1992" in request:
            return "The worker asked, I answered, it finished. RESULT-T5-OK"
        return "waiting"
    if "You are a worker" in request:
        if "get_alive_parent_id(" not in request:
            return 'get_alive_parent_id()'
        if 'text="QUESTION-T5' not in request:
            parent = id_after(request, "nearest live ancestor: ")
            return 'send_message(target_activity_id="' + parent + '", text="QUESTION-T5 which number?")'
        if "ANSWER-T5" in request:
            return 'finish_task(answer="WORKER-T5-DONE 1992")'
        return "waiting"
    return 'finish_task(answer="unexpected agent")'
''' + HUMAN.format(ask='Make a worker ask you a question', done='RESULT-T5-OK')


def toml(name, title, done, files=()):
    text = f'name = "{name}"\ntitle = "{title}"\ntimeout_sec = 150\n[expect]\nlast_answer_contains = "{done}"\n'
    if files:
        text += 'files = [' + ', '.join(f'"{f}"' for f in files) + ']\n'
    return text


class Rules(SmokeStandCase):
    async def go(self, name, title, done, script, files=None, expect_files=()):
        answer = await self.run_scenario(self.scenario(name, toml(name, title, done, expect_files), script, files))
        print('=====', name)
        print(answer)
        folders = self.run_folders(name)
        if folders:
            os.system(f'rm -rf {OUT}/run_{name}; cp -r {folders[0]} {OUT}/run_{name}')
        self.assertIn('passed', answer)

    async def test_1_triad_attachments(self):
        await self.go('t1', 'attachments to a researcher are refused', 'RESULT-T1-OK', T1, {'workdir/notes.txt': '1992\n'})

    async def test_2_depth(self):
        await self.go('t2', 'worker cannot clone, reviewer cannot create', 'RESULT-T2-OK', T2)

    async def test_3_skill_list(self):
        await self.go('t3', 'skill outside the list is refused', 'RESULT-T3-OK', T3)

    async def test_4_finish_attachments(self):
        await self.go('t4', 'finish_task names a file: refused; attached: arrives', 'RESULT-T4-OK', T4,
                      {'workdir/notes.txt': '1992\n'}, ('copy.bin',))

    async def test_5_ladder(self):
        await self.go('t5', 'worker asks the concierge', 'RESULT-T5-OK', T5)


if __name__ == '__main__':
    unittest.main()
