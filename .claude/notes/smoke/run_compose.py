# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Смоук композиции навыков (06.11): сценарии статьи как частные случаи раскладки.
c1 — архив → договоры → таблица по ГОСТу (files + archives-basics + documents-reading + documents-making);
c2 — жанр по спектрограмме → обрезать тишину (files + video-audio-basics).
Запуск: `python .claude/notes/smoke/run_compose.py [Compose.test_c1]`."""
import io
import math
import os
import struct
import sys
import unittest
import wave
import zipfile

sys.path.insert(0, '/home/user/fmaos')
from tests.stand.smoke._support import SmokeStandCase  # noqa: E402

OUT = '/tmp/claude-0/-home-user-fmaos/964d6738-f773-5641-a696-25652d5ea859/scratchpad/smoke'

HELPERS = '''
def name_after(text, marker, ext):
    i = text.rfind(marker)
    if i < 0:
        return ""
    j = text.find(ext, i)
    if j < 0:
        return ""
    k = j
    while k > i and text[k - 1] not in " \\"'(),[]\\n":
        k = k - 1
    return text[k:j + len(ext)]

def human(conversation):
    if conversation == "":
        return "ASK"
    if "DONE" in conversation:
        return "CLOSE"
    return "WAIT"
'''

C1 = HELPERS.replace('"ASK"', '"In contracts.zip find the contracts with Vasya and make a GOST table of their deadlines"'
                     ).replace('"DONE"', '"RESULT-C1-OK"') + '''
def agent(request):
    if "You are the concierge" in request:
        if 'task="SMOKE-C1' not in request:
            return 'create_agent(role="worker", task="SMOKE-C1 contracts.zip in the working folder: extract, find the contracts with Vasya, make a GOST report with a table of deadlines, send the docx back")'
        if "WORKER-C1-DONE" in request:
            return "The report is ready and attached. RESULT-C1-OK"
        return "waiting"
    if "You are a worker" in request:
        if "Skill files loaded" not in request:
            return 'load_skill(skill_name="files")'
        if "Skill archives-basics loaded" not in request:
            return 'load_skill(skill_name="archives-basics")'
        if "Skill documents-reading loaded" not in request:
            return 'load_skill(skill_name="documents-reading")'
        if "Skill documents-making loaded" not in request:
            return 'load_skill(skill_name="documents-making")'
        if 'read_binary_file(path="contracts.zip"' not in request:
            return 'read_binary_file(path="contracts.zip")'
        if "archive_list(" not in request:
            return 'archive_list(archive_path="contracts.zip")'
        if "archive_extract(" not in request:
            return 'archive_extract(archive_path="contracts.zip", members="*.txt")'
        if "read_document(" not in request:
            return 'read_document(file_path="vasya_2026.txt")'
        if "create_document_gost" not in request[request.rfind("Skill documents-making loaded"):]:
            return """tool: create_document_gost
standard: gost-7.32
content: |
  # Contracts with Vasya SMOKE-GOST-CALL

  | contract | deadline |
  |---|---|
  | vasya_2026 | 2026-12-31 |
"""
        docx = name_after(request, "tool: create_document_gost", ".pdf")
        if docx == "":
            return "waiting for the document"
        return 'finish_task(answer="WORKER-C1-DONE", attachments="' + docx + '")'
    return 'finish_task(answer="unexpected agent")'
'''

C2 = HELPERS.replace('"ASK"', '"What genre is song.wav and trim the silence"').replace('"DONE"', '"RESULT-C2-OK"') + '''
def agent(request):
    if "You are the concierge" in request:
        if 'task="SMOKE-C2' not in request:
            return 'create_agent(role="worker", task="SMOKE-C2 song.wav in the working folder: say what genre it is by its spectrogram and send back a copy with the silence trimmed")'
        if "WORKER-C2-DONE" in request:
            return "Genre guessed, trimmed copy attached. RESULT-C2-OK"
        return "waiting"
    if "You are a worker" in request:
        if "Skill files loaded" not in request:
            return 'load_skill(skill_name="files")'
        if "Skill video-audio-basics loaded" not in request:
            return 'load_skill(skill_name="video-audio-basics")'
        if 'read_binary_file(path="song.wav"' not in request:
            return 'read_binary_file(path="song.wav")'
        if "tool: audio_spectrogram" not in request:
            return """tool: audio_spectrogram
audio: song.wav
as: text"""
        if "audio_strip_silence(" not in request:
            return 'audio_strip_silence(audio="song.wav")'
        trimmed = name_after(request, "audio_strip_silence(", ".wav")
        if trimmed == "" or trimmed == "song.wav":
            return "DEBUG-TAIL: " + request[len(request) - 700:]
        return 'finish_task(answer="WORKER-C2-DONE: a steady tone, likely a test signal", attachments="' + trimmed + '")'
    return 'finish_task(answer="unexpected agent")'
'''


def make_zip():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr('vasya_2026.txt', 'Contract with Vasya. Deadline: 2026-12-31.\n')
        archive.writestr('petya_2025.txt', 'Contract with Petya. Deadline: 2025-01-01.\n')
    return buffer.getvalue()


def make_wav():
    rate = 8000
    buffer = io.BytesIO()
    with wave.open(buffer, 'wb') as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(rate)
        frames = [0] * rate  # 1 s of silence
        frames += [int(12000 * math.sin(2 * math.pi * 440 * i / rate)) for i in range(2 * rate)]  # 2 s of tone
        frames += [0] * rate
        stream.writeframes(struct.pack('<%dh' % len(frames), *frames))
    return buffer.getvalue()


class Compose(SmokeStandCase):
    async def go(self, name, title, done, script, binaries):
        folder = self.scenario(name, f'name = "{name}"\ntitle = "{title}"\ntimeout_sec = 150\n[expect]\n'
                                     f'last_answer_contains = "{done}"\n', script)
        for rel, data in binaries.items():
            path = os.path.join(folder, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'wb') as stream:
                stream.write(data)
        answer = await self.run_scenario(folder)
        print('=====', name)
        print(answer)
        folders = self.run_folders(name)
        if folders:
            os.system(f'rm -rf {OUT}/run_{name}; cp -r {folders[0]} {OUT}/run_{name}')
        self.assertIn('passed', answer)

    async def test_c1_archive_to_gost(self):
        await self.go('c1', 'archive -> contracts -> GOST table', 'RESULT-C1-OK', C1,
                      {'workdir/contracts.zip': make_zip()})

    async def test_c2_genre_and_silence(self):
        await self.go('c2', 'genre by spectrogram -> trim silence', 'RESULT-C2-OK', C2,
                      {'workdir/song.wav': make_wav()})


if __name__ == '__main__':
    unittest.main()
