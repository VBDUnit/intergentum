# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Права тулов модуля видео и звука — настоящие ограничения (решение владельца 02.11: «безобидных аргументов не
бывает»; генератор раздела `tools:` — `tools/rights_trees/video_audio.py`, потолки — `modules/video_audio/limits.py`).
В блоки `tool-grants` навыков `video-audio-*` их переносит генератор навыков (сверка — `tools/rights_trees/skills.py
--check`); ролей модуль не держит (роли-операторы сняты 06.11).

Стенд — настоящее ядро с модулем файлов (утверждения `path.*`) и модулем видео и звука (утверждения `audio.*`,
`video.*`), без подмен:
- `const.true` нет; права — ровно на тулы, которые есть в системе,
  и ровно на их аргументы (ни одного без ограничения, ни одного лишнего);
- каждое ограничение загружается строго (как его загрузит распознаватель);
- по каждому аргументу — не меньше пяти легитимных значений проходят, не меньше пяти нелегитимных отвергаются (у закрытых
  перечней короче пяти — весь перечень), краевые — по своей стороне границы;
- умолчание необязательного аргумента тула проходит ограничение (проверяется то, что получит тул).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import struct
import sys
import tempfile

from kernel.entities.activity import AgentActivityParams
from kernel.entities.chunks import TextChunk
from kernel.launch_config import LaunchConfiguration
from kernel.lib.strict_yaml import loads
from kernel.rules import CheckContext
from tests._support.frames import as_activity, as_module
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase
from tests.stand.video_audio._support import GOLDEN

MODULE = 'video_audio'
COPIES = (MODULE, 'files')
HEAD = 4096
CONVENTION = ('get_alive_parent_id', 'send_message', 'finish_task')
_SET = []


def module_set():
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-video-audio-rights-')
        atexit.register(shutil.rmtree, folder, True)
        for name in COPIES:
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        workspace = os.path.join(folder, 'workspace')
        os.makedirs(os.path.join(workspace, 'sub'))
        settings = os.path.join(folder, 'files', 'settings.toml')
        with open(settings, encoding='utf-8') as handle:
            text = handle.read()
        with open(settings, 'w', encoding='utf-8') as handle:
            handle.write(text.replace('override = ""', f'override = {workspace!r}', 1))
        _SET.append(folder)
    return _SET[0]


def generator():
    folder = os.path.join(ROOT, 'tools', 'rights_trees')
    if folder not in sys.path:
        sys.path.insert(0, folder)
    return importlib.import_module('video_audio')


def role_rights():
    """Права тулов модуля — вывод генератора."""
    text = generator().section()
    return text, loads(text)[0]['tools']


LONG = 'x' * 4400
P = '/mnt/attachments_in_feed_as_files/agent_fixture/temp'
TIME_ACCEPT = ['', '0', '1.5', '12:30', '0:02:03.5', '1:00:00', '0:00.250', '3600', '59:59.999']
TIME_REJECT = ['-1', 'nan', 'inf', '1e3', '+5', '1:60', '1:2:3:4', '1.5:30', '12:', ':30', '1:30.', '١٢', '1_0',
               ' 5', '5s', '12:30:00:00']

#: Вид аргумента → (пропускает, отвергает); строки «@…» — заглушки, которые стенд подставляет (чанки, рабочая папка).
CASES = {
    'crop': (['', '1x1', '640x360', '960x540+1301+801', '3840x2160+0+0', '16X16+1+3'],
             ['0x1', '3x0', '10x10+-1+0', '10x10+1', '1.5x1', ' 2x2', '200000x2', '١x١', '10x10+1+2+3']),
    'audio': (['@wav', '@mp3', '@flac', '@aac', '@ogg', '@mp3_cover', '@wav_hour'],
              ['@video', '@text', '@png', '@wav_long', '@wav_pair', '@none', '@empty_binary']),
    'audios': (['@wav_pair', '@mixed_pair', '@wav8', '@aac_ogg_wav', '@cover_pair'],
               ['@wav', '@wav9', '@wav_video', '@wav_text', '@none', '@wav_11min_pair']),
    'video': (['@video', '@mkv', '@ts', '@video_tuple1', '@video'],
              ['@wav', '@text', '@png', '@video_pair', '@none', '@empty_binary']),
    'path': (['', 'a.wav', '@workdir/a.wav', 'sub/clip.mp4', f'{P}/x.wav', '/mnt/attachments_in_feed_as_files/agent_fixture/voice.flac', 'файл с пробелом.mp3',
              '@workdir'],
             ['/etc/passwd', ' /etc', '/etc ', 'a\r/etc', '../outside', 'a\n/etc', 'a b', 'x' * 4097,
              '@workdir/../x.wav', '\x00a']),
    'paths': (['', 'a.wav\nb.wav', 'a.wav\nb.wav\n', f'{P}/x.wav\n@workdir/y.mp3', '\n'.join(['a.wav'] * 8),
               'a.wav\n\nb.wav'],
              ['a.wav', '\n'.join(['a.wav'] * 9), 'a.wav\n/etc/passwd', 'a.wav\r\nb.wav', ' a.wav\nb.wav',
               'a.wav\n  \nb.wav', 'a.wav b.wav', '../a.wav\nb.wav']),
    'dest_audio': (['', 'out.wav', '@workdir/out.mp3', f'{P}/x.wav', 'sub/out.WAV', 'a.wave'],
                   ['out.txt', '/etc/x.wav', ' out.wav', 'out', '../x.wav', 'a\nb.wav', 'out.png', 'out.wav ']),
    'dest_wav': (['', 'out.wav', '@workdir/tone.wav', f'{P}/x.wav', 'sub/out.WAVE'],
                 ['out.mp3', '/etc/x.wav', ' out.wav', 'out', '../x.wav', 'a\nb.wav', 'x.sh']),
    'dest_track': (['', 'out.wav', 'sound.aac', '@workdir/a.mp3', f'{P}/x.opus', 'sub/A.FLAC', 'a.ogg'],
                   ['out.txt', '/etc/x.aac', ' a.aac', 'out', '../x.flac', 'a\nb.mp3', 'x.png', 'a.m4a']),
    'extract_format': (['wav', 'copy'], ['WAV', '', 'mp3', ' copy', 'copy ']),
    'dest_png': (['', 'frame.png', '@workdir/f.png', f'{P}/x.png', 'sub/F.PNG'],
                 ['frame.jpg', '/etc/x.png', ' f.png', 'frame', '../x.png', 'a\rb.png', 'x.py']),
    'audio_time': ([t for t in TIME_ACCEPT if t], TIME_REJECT + ['', '3600.5', '1:00:01', '2:00:00', '1:02:03.5']),
    'audio_time_opt': (TIME_ACCEPT, TIME_REJECT + ['3600.5', '2:00:00', '1:00:00.5']),
    'video_time': (['0', '1.5', '12:30', '23:59:59.9', '86400', '0:00.250', '24:00:00', '1:02:03.5'],
                   TIME_REJECT + ['', '86400.5', '25:00:00', '24:00:01', '24:01:00']),
    'video_time_opt': (['', '0', '1.5', '12:30', '23:59:59.9', '86400', '1:02:03.5'],
                       TIME_REJECT + ['86400.5', '25:00:00', '24:00:00.5']),
    'gap': (['0', '0.5', '1:00', '60', '0:30.5'], ['61', '-1', 'nan', '1:01', '1:00:00', '', '1e1', '+1']),
    'format': (['wav', 'mp3'], ['WAV', 'flac', 'ogg', '', ' wav', 'mp3 ', 'wav;mp3']),
    'sample_rate': (['', '8000', '16000', '44100', '48000', '192000'],
                    ['7999', '44100.0', '12345', '384000', 'inf', '+44100', '44 100', '0']),
    'channels': (['', '1', '2'], ['0', '3', '8', '1.0', '01', 'mono', ' 1']),
    'bitrate': (['', '32', '128', '192', '320', '64'], ['31', '100', '321', '1e2', '128k', '+128', '-128', '128.0']),
    'gain_db': (['0', '-6', '+3', '30', '-60', '1.5', '-0.5'],
                ['31', '-61', 'nan', 'inf', '1e1', '', '--3', '3dB', '+-3']),
    'kind': (['lowpass', 'highpass', 'bandpass', 'notch', 'eq'], ['LOWPASS', 'peak', '', ' eq', 'eq ', 'low pass']),
    'frequency': (['', '1000', '20.5', '96000', '100:3, 1000:-2.5', '60:+6,120:-3,', '1000:0'],
                  ['0', '96001', 'nan', '1000:41', '1000:-41', '1000:3:4', 'a:b', ',', '1000;3', '1e3',
                   ','.join(['100:1'] * 32)]),
    'q': (['', '0.1', '0.7071', '1', '100'], ['0.09', '101', '0', 'nan', '-1', '1e1', ' 1']),
    'threshold_db': (['-45.0', '-90', '0', '-60.5', '-1'], ['1', '-91', 'nan', '', '-inf', '-1e1', '45']),
    'min_seconds': (['0.5', '0.05', '10', '1', '2.25'], ['0.04', '11', '0', '-1', 'nan', '', '1e0']),
    'as': (['png', 'text'], ['PNG', 'jpg', '', ' text', 'txt', 'svg']),
    'flag': (['true', 'false', 'TRUE', 'False', 'fAlSe'], ['yes', '1', 'да', ' true', 'truee', '', 'on']),
    'wave': (['sine', 'square', 'triangle', 'sawtooth'], ['Sine', 'noise', '', 'saw', ' sine', 'sine ']),
    'tone_hz': (['440', '1', '24000', '1000.5', '50'], ['0', '24001', 'nan', 'inf', '1e3', '', '-440']),
    'tone_seconds': (['1', '0.01', '600', '2.5', '60'], ['0', '0.009', '601', 'nan', '', '-1', '1:00']),
    'tone_db': (['-6', '0', '-60', '-12.5', '+0'], ['1', '-61', 'nan', '', '-inf', '6', '-1e1']),
    'times': (['', '1', '1, 2, 3', '0:10,0:20.5', '1,2,', ','.join(str(i) for i in range(32)), '1:00:00'],
              [',', '1,,a', '1;2', ','.join(str(i) for i in range(33)), '-1', 'nan', '1, 25:00:00', '1:60', LONG]),
    'step': (['', '0.1', '1', '2.5', '3600'], ['0.09', '0', '3601', 'nan', '-1', '1e1', '1:00']),
    'count': (['16', '1', '64', '8', '032'], ['0', '65', '-1', '1.5', '', 'inf', '1e1', ' 8']),
    'track': (['', '0', '1', '99', 'eng', 'rus', 'en-US', 'zh-Hans-CN'],
              ['100', '-1', '1.5', 'e', '-en', 'en-', 'en US', 'x' * 17, '0x1', 'eng\n']),
    'text': (['Готово.', 'а\nб\nв', 'x' * 19000, '?', 'x' * 19920], ['', 'x' * 19921, 'x' * 199205, LONG * 10, 'y' * 92050]),
    'chunks': (['@wav', '@wav_pair', '@chunks16', '@text', '@png'], ['@chunks17', '@chunks92', '', 'abc', '@none']),
    'variants': (['да\nнет', '\n'.join('abcdefghi'), 'x' * 205, 'A\nB\nC', 'один вариант'],
                 ['\n'.join('abcdefghij'), 'x' * 206, '', 'a\n' * 1992, 'x' * 2000]),
    'what': (['summary', 'loudness, envelope', 'stereo,pitch,partials', 'summary,loudness,envelope,stereo,pitch,partials',
              'pitch,', 'partials , loudness'],
             ['colour', '', ',', 'summary;loudness', 'Summary', ','.join(['pitch'] * 7), 'loudness\nenvelope', 'x' * 65,
              'loud ness']),
    'measure_channel': (['', '0', '1', '7', '07'], ['8', '-1', '1.5', 'left', ' 1', '10', '1e0']),
    'band': (['', '5000-7000', '800-1200', '1-96000', '20.5-200.5'],
             ['5000', '-5000', '5000-', '0-100', '100-96001', '1-2-3', '5000 - 7000', 'a-b', '1e3-2e3']),
    'align': (['onset', 'start', '0.05', '-0.02', '20', '-20', '+1'],
              ['Onset', '', '21', '-20.5', 'nan', 'later', '1e1', '1:00']),
    'profile': (['auto', 'music', 'short'], ['AUTO', '', 'long', ' short', 'music ']),
    'bands_per_octave': (['', '1', '4', '12', '48', '024'], ['0', '49', '1.5', '-1', 'inf', ' 4', '1e1']),
    'audio_pair': (['@wav_pair', '@mixed_pair', '@cover_pair', '@aac_ogg_pair', '@wav_mp3_pair', '@wav_20s_pair'],
                   ['@wav', '@wav8', '@wav_video', '@wav_text', '@none', '@wav_21s_pair', '@wav_hour_pair']),
    'audio_set': (['@wav_pair', '@mixed_pair', '@aac_ogg_wav', '@cover_pair', '@wav16', '@wav_20s_pair'],
                  ['@wav', '@wav17', '@wav_video', '@wav_text', '@none', '@wav_21s_pair']),
    'paths_pair': (['', 'a.wav\nb.wav', 'a.wav\nb.wav\n', f'{P}/x.wav\n@workdir/y.mp3', 'a.wav\n\nb.wav'],
                   ['a.wav', 'a.wav\nb.wav\nc.wav', 'a.wav\n/etc/passwd', 'a.wav\r\nb.wav', ' a.wav\nb.wav',
                    '../a.wav\nb.wav']),
    'paths_set': (['', 'a.wav\nb.wav', '\n'.join(['a.wav'] * 16), f'{P}/x.wav\n@workdir/y.mp3', 'a.wav\n\nb.wav'],
                  ['a.wav', '\n'.join(['a.wav'] * 17), 'a.wav\n/etc/passwd', 'a.wav\r\nb.wav', ' a.wav\nb.wav',
                   '../a.wav\nb.wav']),
    'short_time_opt': (['', '0', '0.012', '1.5', '20', '0:05', '0:00.250'],
                       TIME_REJECT + ['20.5', '0:21', '1:00']),
    'answer': (['Готово: файл out.wav', 'x' * 50000, 'x' * 92050, 'STATUS: done', 'Done.'],
               ['', 'x' * 92051, 'x' * 199205, LONG * 30, 'y' * 100000]),
}
#: Закрытые перечни, где законных значений меньше пяти по построению: пропускаются все — список целиком.
CLOSED = {'format', 'channels', 'as', 'wave', 'profile', 'extract_format'}
#: (тул, аргумент) → вид; нет — вид по имени аргумента.
KIND = {('finish_task', 'attachments'): 'chunks', ('audio_concat', 'audio'): 'audios', ('audio_merge', 'audio'): 'audios', ('audio_concat', 'path'): 'paths',
        ('audio_merge', 'path'): 'paths', ('audio_delete_fragment', 'from'): 'audio_time',
        ('audio_delete_fragment', 'length'): 'audio_time_opt', ('video_frame', 'at'): 'video_time',
        ('audio_gain', 'db'): 'gain_db', ('audio_generate', 'db'): 'tone_db', ('audio_generate', 'frequency'): 'tone_hz',
        ('audio_generate', 'seconds'): 'tone_seconds', ('audio_spectrogram', 'musical'): 'flag',
        ('audio_spectrogram', 'axes'): 'flag',
        ('video_audio_text', 'musical'): 'flag', ('video_frame', 'exact'): 'flag', ('get_alive_parent_id', 'agents'): 'flag',
        ('get_alive_parent_id', 'tools'): 'flag', ('audio_concat', 'gap'): 'gap', ('finish_task', 'answer'): 'answer',
        ('audio_spectrogram', 'pitch_events'): 'flag', ('audio_measure', 'channel'): 'measure_channel',
        ('audio_compare', 'audio'): 'audio_pair', ('audio_summarize', 'audio'): 'audio_set',
        ('audio_compare', 'path'): 'paths_pair', ('audio_summarize', 'path'): 'paths_set',
        ('audio_compare', 'from'): 'short_time_opt', ('audio_compare', 'to'): 'short_time_opt',
        ('video_extract_audio', 'format'): 'extract_format', ('video_extract_audio', 'dest'): 'dest_track'}
#: Уже ограниченные до разбора: проверяются своими тестами модуля ролей.
OWN_TESTS = {('send_message', 'target_activity_id')}
WAV_OUT = {'audio_generate'}
PNG_OUT = {'audio_spectrogram', 'video_frame', 'video_storyboard'}


def kind_of(tool, argument):
    if (tool, argument) in KIND:
        return KIND[(tool, argument)]
    if argument == 'dest':
        return 'dest_wav' if tool in WAV_OUT else 'dest_png' if tool in PNG_OUT else 'dest_audio'
    if argument in ('from', 'to'):
        return 'video_time_opt' if tool.startswith('video_') else 'audio_time_opt'
    return argument


class RightsStand(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        # Шапка блока — как в боевом ядре (`kernel/settings.toml`: 4 КиБ): синхронные утверждения звука и видео
        # читают шапку чанка из памяти; у стенда ядра по умолчанию она — 64 байта.
        self.kernel = self.make_tools_kernel(launch=LaunchConfiguration(settings_dir=self.tmp_dir('va-rights-')),
                                             block_header_size=HEAD, block_always_cold_threshold=1 << 30)
        load_modules(self.kernel, module_set(), {name: {'critical': True} for name in COPIES})
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async)
        self.workdir = importlib.import_module('modules.files.public.api').working_dir()
        self.audio = importlib.import_module(f'modules.{MODULE}.lib.microaudio')
        with as_module('tester'):
            self.room_id = self.kernel.activities.kernel_create_agent_room_atomic(None, AgentActivityParams())
            self.root = self.kernel.activities.kernel_get_activity_info_atomic(self.room_id).root_activity_id
        with as_activity('tester', self.root, self.room_id):
            created = self.kernel.activities.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams())
        self.caller = getattr(created, 'id', created)
        self.table = self._chunks()

    async def asyncTearDown(self):
        await self.kernel.multimodal.shutdown_pool_async(emergency=True)
        await super().asyncTearDown()

    # --- данные ---

    def chunk(self, data, hint=None):
        with as_module('tester'):
            return self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint=hint)

    def golden(self, name):
        with open(os.path.join(GOLDEN, name), 'rb') as stream:
            return stream.read()

    def wav_bytes(self, seconds=0.5, rate=8000):
        track = self.audio.synth('sine', 440.0, int(seconds * rate), rate, 's16', 0.5)
        return self.audio.encode(self.audio.Sound([track]), 'wav')

    def claimed_wav(self, seconds):
        """WAV, шапка которого объявляет `seconds` секунд (8 кГц моно s16), а отсчётов в теле — полсекунды: утверждение
        длительности читает шапку."""
        data = bytearray(self.wav_bytes())
        at = data.find(b'data')
        size = int(seconds * 8000) * 2
        struct.pack_into('<I', data, at + 4, size)
        struct.pack_into('<I', data, 4, size + at + 8 - 8)
        return bytes(data)

    def _chunks(self):
        mp3 = self.golden('lecture.mp3')
        body = b'APIC' + (20000).to_bytes(4, 'big') + b'\0\0' + b'\0' * 20000
        size = len(body)
        tag = b'ID3\x04\x00\x00' + bytes(((size >> 21) & 127, (size >> 14) & 127, (size >> 7) & 127, size & 127)) + body
        wav = self.chunk(self.wav_bytes(), 'audio/wav')
        video = self.chunk(self.golden('video.mp4'))
        text = TextChunk('RIFF')
        cover = self.chunk(tag + mp3)
        aac, ogg = self.chunk(self.golden('clip.aac')), self.chunk(self.golden('clip.ogg'))
        return {
            '@wav': wav, '@mp3': self.chunk(mp3), '@flac': self.chunk(self.golden('voice.flac')), '@aac': aac,
            '@ogg': ogg, '@mp3_cover': cover, '@wav_hour': self.chunk(self.claimed_wav(3599)),
            '@video': video, '@mkv': self.chunk(self.golden('video.mkv')), '@ts': self.chunk(self.golden('video.ts')),
            '@video_tuple1': (video,), '@video_pair': (video, video), '@text': text,
            '@png': self.chunk(b'\x89PNG\r\n\x1a\n' + b'0' * 92), '@wav_long': self.chunk(self.claimed_wav(3601)),
            '@wav_pair': (wav, wav), '@none': (), '@empty_binary': self.chunk(b''),
            '@mixed_pair': (self.chunk(mp3), self.chunk(self.golden('voice.flac'))), '@wav8': (wav,) * 8,
            '@wav9': (wav,) * 9, '@aac_ogg_wav': (aac, ogg, wav), '@cover_pair': (cover, wav),
            '@wav_video': (wav, video), '@wav_text': (wav, text),
            '@wav_11min_pair': (wav, self.chunk(self.claimed_wav(660))),
            '@aac_ogg_pair': (aac, ogg), '@wav_mp3_pair': (wav, self.chunk(mp3)), '@wav16': (wav,) * 16,
            '@wav17': (wav,) * 17, '@wav_21s_pair': (wav, self.chunk(self.claimed_wav(21))),
            '@wav_20s_pair': (wav, self.chunk(self.claimed_wav(20))),
            '@wav_hour_pair': (wav, self.chunk(self.claimed_wav(3599))),
            '@chunks16': (text,) * 16, '@chunks17': (text,) * 17, '@chunks92': (text,) * 92,
        }

    def value(self, sample):
        if not isinstance(sample, str) or not sample.startswith('@'):
            return sample
        if sample.startswith('@workdir'):
            return self.workdir + sample[len('@workdir'):]
        return self.table[sample]

    async def check(self, tree, value):
        with as_module('tester'):
            return await self.kernel.rules.kernel_check_assertion_tree_async(tree, value,
                                                                              CheckContext(caller=self.caller))

    def parse(self, text, where):
        with as_module('tester'):
            tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(text, 'yaml', name=where, strict=True)
        self.assertEqual(tuple(tree.issues), (), where)
        return tree

    def tool(self, name):
        with as_module('tester'):
            found = self.kernel.tools.kernel_find_tool_atomic(name, False)
        return found[0] if found else None

    # --- тесты ---

    async def test_generator_output_is_sane(self):
        text, rights = role_rights()
        self.assertNotIn('const.true', text)
        self.assertEqual(len(rights), 27)

    async def test_rights_cover_exactly_the_registered_tools_and_arguments(self):
        _text, rights = role_rights()
        problems = []
        for right in rights:
            info = self.tool(right['tool'])
            if info is None:
                if right['tool'] not in CONVENTION:
                    problems.append(f'право на тул «{right["tool"]}», которого нет в системе')
                continue
            declared = {argument.name for argument in info.arguments}
            given = set(right['arguments'])
            if declared != given:
                problems.append(f'{right["tool"]}: аргументы тула {sorted(declared)}, права {sorted(given)}')
        registered = {name for name, _ in ((d['name'], b) for d, b in
                                           importlib.import_module(f'modules.{MODULE}.tools').all_tools(
                                               importlib.import_module(f'modules.{MODULE}.state').SETTINGS))}
        self.assertEqual(registered, {right['tool'] for right in rights} - set(CONVENTION))
        self.assertEqual(problems, [], '\n'.join(problems))

    async def test_every_right_is_a_real_constraint(self):
        _text, rights = role_rights()
        problems = []
        checked = 0
        for right in rights:
            info = self.tool(right['tool'])
            defaults = {argument.name: argument.default for argument in info.arguments} if info else {}
            for argument, spec in right['arguments'].items():
                where = f'{right["tool"]}.{argument}'
                tree = self.parse(spec['constraint'], where)
                if (right['tool'], argument) in OWN_TESTS:
                    continue
                kind = kind_of(right['tool'], argument)
                self.assertIn(kind, CASES, f'нет примеров для {where} (вид {kind})')
                accept, reject = CASES[kind]
                if kind not in CLOSED:
                    self.assertGreaterEqual(len(accept), 5, where)
                self.assertGreaterEqual(len(reject), 5, where)
                for sample, want in [(s, True) for s in accept] + [(s, False) for s in reject]:
                    try:
                        got = await self.check(tree, self.value(sample))
                    except Exception as error:      # ошибка проверки — тоже отказ, но с законным значением — провал
                        got = f'ошибка проверки: {type(error).__name__}: {error}'
                    checked += 1
                    if (got is True) != want:
                        problems.append(f'{where}: {str(sample)[:40]!r} → {"пропущено" if got is True else got}')
                if defaults.get(argument) is not None:
                    got = await self.check(tree, defaults[argument])
                    if got is not True:
                        problems.append(f'{where}: умолчание {defaults[argument]!r} не проходит: {got}')
        self.assertEqual(problems, [], '\n'.join(problems))
        self.assertGreater(checked, 1000, 'проверок слишком мало — примеры не подставились')

    async def test_bodies_refuse_non_finite_numbers(self):
        """Вторая линия: тело само отказывает в `nan` и `inf` (`nan` проходил любые сравнения диапазона)."""
        common = importlib.import_module(f'modules.{MODULE}.tools.common')
        for value in ('nan', 'inf', '-inf', 'NaN'):
            with self.assertRaises(ValueError, msg=value):
                common.number(value, 'db', -60, 30)
            with self.assertRaises(ValueError, msg=value):
                common.seconds(value, 'from')
        self.assertEqual(common.number('-6', 'db', -60, 30), -6.0)
        self.assertEqual(common.seconds('1:02:03.5', 'from'), 3723.5)
