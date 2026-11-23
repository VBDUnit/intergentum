# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Права тулов модуля изображений, наборы `look` и `change` — настоящие ограничения (решение владельца 02.11:
«безобидных аргументов не бывает»; числа — таблица потолков `modules/images/limits.py`, деревья — генератор
`tools/rights_trees/images.py`). В блоки `tool-grants` навыков `images-*` их переносит генератор навыков (сверка —
`tools/rights_trees/skills.py --check`); ролей модуль не держит (роли-операторы сняты 06.11).

Стенд грузит модули, чьи тулы и утверждения стоят в правах (images, basic_tools, inference, roles), и проверяет:
- права только на тулы, которые есть в системе (снятый `send_to_parent` — ложь модели);
- `const.true` нет нигде, каждое ограничение загружается строго (как его загрузит распознаватель);
- по каждому аргументу — не меньше пяти легитимных значений проходят, не меньше пяти нелегитимных отвергаются (закрытый
  перечень короче пяти — весь), края — по своей стороне границы;
- умолчание необязательного аргумента тула проходит ограничение (проверяется то, что получит тул);

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import struct
import tempfile
import zlib

from kernel.entities.activity import AgentActivityParams
from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.launch_config import LaunchConfiguration
from kernel.lib.strict_yaml import loads
from kernel.rules import CheckContext
from tests._support.frames import as_activity, as_module
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase

MODULES = ('images', 'basic_tools', 'inference', 'roles')
ROLES = ('look', 'change', 'diagnostics')

NAN_INF = ['nan', 'inf', '-inf', '1e400', 'NaN']
SVG_TEXT = '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="20"><rect width="40" height="20"/></svg>'


def _many(n, line='a'):
    return '\n'.join([line] * n)


#: Вид примеров → (пропускает, отвергает). Строки «@…» — заглушки, стенд подставляет чанки и активности.
CASES = {
    # --- вложения ---
    'raster': (['@png', '@jpeg_exif', '@gif3', '@raw', '@png_tuple', '@png_16384x1'],
               ['@svg', '@text_bytes', '@png_pair', '@text_chunk', '@png_20000x100', '@gif1001', '@none', '']),
    'raster_batch': (['@png', '@jpeg_exif', '@gif3', '@raw', '@png_tuple', '@png_pair', '@png_x8'],
                     ['@svg', '@text_bytes', '@png_text', '@png_20000x100', '@gif1001', '@none', '@png_x9']),
    'raster_saturate': (['@png', '@jpeg_exif', '@gif3', '@raw', '@png_4096x1'],
                        ['@png_5000x10', '@gif101', '@svg', '@png_pair', '@text_bytes']),
    'raster_split': (['@png', '@jpeg_exif', '@gif3', '@raw', '@png_4096x1', '@gif256'],
                     ['@gif257', '@png_5000x10', '@svg', '@png_pair', '@text_bytes']),
    'mark': (['@png_64x32', '@png_32x32', '@jpeg_exif', '@gif3_64', '@png_4096x32'],
             ['@png', '@png_16x300', '@png_5000x100', '@svg', '@png_pair', '@text_bytes']),
    'info': (['@png', '@jpeg_exif', '@gif3', '@svg', '@raw', '@png_pair', '@png_x8'],
             ['@text_bytes', '@png_x9', '@text_chunk', '@png_text', '@zip', '@none', '@svg_huge']),
    'vector': (['@svg', '@svg_tuple', '@svg_viewbox', '@svg_decl', '@emf'],
               ['@png', '@jpeg_exif', '@text_bytes', '@svg_pair', '@svg_huge', '@text_chunk']),
    'frames': (['@png', '@png_pair', '@gif3', '@png_x3', '@png_jpeg', '@png_x256'],
               ['@gif3_png', '@none', '@png_x257', '@svg', '@text_chunk', '@png_1100x10']),
    'images_out': (['@png', '@png_pair', '@gif3', '@svg', '@png_x16'],
                   ['@png_x17', '@text_bytes', '@text_chunk', '@none', '']),
    # --- числа ---
    'degrees': (['90', '-90', '1.5', '180', '359.99', '-0.5', '0', '360'],
                NAN_INF + ['1e3', '720', '-361', '90°', ' 90', '', '90deg', '1_0', '+90', '.', '1.2.3']),
    'brightness': (['0', '1', '1.2', '0.8', '4'], NAN_INF + ['-0.1', '4.01', '1e0', '120%', '']),
    'contrast': (['0', '1', '1.5', '0.5', '2'], NAN_INF + ['-1', '2.5', '', '1,5']),
    'saturation': (['0', '1', '1.5', '-1', '4', '-0.5'], NAN_INF + ['5', '-2', '1e1', '', 'x']),
    'temperature': (['-1', '0', '0.3', '-0.25', '1'], NAN_INF + ['2', '-1.5', 'warm', '+0.5']),
    'line_width': (['0.1', '1', '2.5', '10', '256'], NAN_INF + ['0', '0.05', '257', '-1', '1e2']),
    'text_size': (['4', '16', '12.5', '200', '2048'], NAN_INF + ['3', '0', '2049', '1e4', '16px']),
    'stroke_width': (['0', '1', '2', '8', '64'], NAN_INF + ['-1', '65', '1.5', '2px', '']),
    'bg_pad': (['0', '4', '2.5', '20', '512'], NAN_INF + ['-1', '513', '4px']),
    'opacity': (['0', '1', '0.3', '0.75', '.5', '1.0'], NAN_INF + ['-0.1', '1.01', '2', '50%', '', '0,5', '1e-1']),
    'gap': (['0', '10', '50', '200', '4096'], NAN_INF + ['-5', '4097', '10.5', '1e3', '']),
    'wobble': (['0', '0.1', '0.5', '1', '.25'], NAN_INF + ['1.5', '-0.1', '5']),
    'loop': (['0', '1', '3', '100', '65535', '00010'],
             NAN_INF + ['', '-1', '65536', '1.5', '1e3', ' 1', '٣', '+1', '99999']),
    'duration': (['10', '40', '100', '1000', '60000'], NAN_INF + ['9', '0', '60001', '100.5', '1e9', '100ms', '']),
    'aa_samples': (['1', '2', '4', '8', '16'], NAN_INF + ['0', '17', '4.5', '1000', '']),
    'canvas_side': (['1', '20', '400', '8192', '0300'],
                    NAN_INF + ['0', '8193', '1.5', '-5', '', ' 300', '300px', '+300', '1e3', '٣']),
    # --- перечни ---
    'filter': (['lanczos', 'box'], ['Lanczos', 'nearest', 'bicubic', ' box', '', 'lanczos3']),
    'type': (['rectangle', 'ellipse', 'line', 'polygon', 'arc'], ['Rectangle', 'circle', 'rect', '', ' line', 'arc ']),
    'align': (['left', 'center', 'right'], ['middle', 'Left', 'centre', '', ' right']),
    'valign': (['top', 'middle', 'baseline', 'bottom'], ['center', 'Top', '', 'base', 'bottom ']),
    'mode': (['single', 'tile'], ['Single', 'tiles', 'grid', '', 'tile ']),
    'position': (['bottom', 'top'], ['Bottom', 'auto', 'side', '', 'top ']),
    'direction': (['forward', 'pingpong'], ['Forward', 'reverse', 'ping-pong', '', 'forward ']),
    'flag': (['true', 'false', 'TRUE', 'False', 'fAlSe'], ['yes', '1', 'да', ' true', 'truee', '']),
    'scope_frame': (['0', '1', '42', '099', '999'], ['-1', '1000', '1.5', '1e2', '０', '']),
    # --- тексты ---
    'draw_text': (['Привет', 'A', 'x' * 1992, 'a\nb', '© 2026'], ['', 'x' * 1993, 'x' * 19920, 'y' * 5000, 'z' * 2000]),
    'caption': (['Рис. 3. Схема', 'A', 'x' * 920, 'a\nb', 'Figure 1'], ['', 'x' * 921, 'x' * 1992, 'y' * 19920, 'z' * 1000]),
    'mark_text': (['© ACME', 'DRAFT', 'x' * 205, 'Черновик 2026', 'a b'], ['', ' ', '\n', ' \t ', 'x' * 206]),
    'text': (['Готово.', 'а\nб\nв', 'x' * 19000, 'Привет 👋', '?', 'x' * 19920],
             ['', 'x' * 19921, 'x' * 199205, 'y' * 30000, 'z' * 92050]),
    'svg': (['<svg/>', SVG_TEXT, '<?xml version="1.0"?>\n' + SVG_TEXT, '<SVG viewBox="0 0 1 1"></SVG>',
             '<x:svg xmlns:x="http://www.w3.org/2000/svg"/>',
             SVG_TEXT[:-6] + ' ' * (256 * 1024 - len(SVG_TEXT)) + '</svg>'],
            ['', '<svg', 'a drawing of a cat', '<html><body/></html>', 'x' * 300,
             SVG_TEXT[:-6] + ' ' * (256 * 1024) + '</svg>']),
    'answer': (['Готово: файл a.png', 'x' * 50000, 'x' * 92050, 'RESULT: 3 кота', 'Done.'],
               ['', 'x' * 92051, 'x' * 199205, 'y' * 100000, 'z' * 92060]),
    'variants': (['да\nнет', '\n'.join('abcdefghi'), 'x' * 205, 'A\nB\nC', 'один вариант'],
                 ['\n'.join('abcdefghij'), 'x' * 206, '', _many(1992), 'x' * 2000]),
    'ancestor': (['@root', '@a1', '@a2', '@a3', '@a4'],
                 ['@descendant', '@stranger', '@self', '@sibling', '', 'agent_x_1992_0905']),
    # --- цвета ---
    'color': (['red', 'RED', 'transparent', 'darkgrey', '#fff', '#FFFA', '#ff0000', '#ff000080', 'rgb(255,0,0)',
               'rgba(255, 0, 0, 0.5)', 'rgb(100%,0%,0%)', 'none'],
              ['redd', 'rgb(inf,0,0)', 'rgb(nan,0,0)', 'rgb(1e3,0,0)', 'rgb(-5,0,0)', 'rgb(1,2)', 'rgb(256,0,0)',
               '#ff', '#fffff', '##fff', '#ff#f', '#fff#fff', '#ggg', 'hsl(0,0%,0%)', ' red', '', 'rgb(rgb(1,2,3))',
               'rgb(,1,2,3)', 'rgb(1,2,3,4,5)', 'linear:red,blue']),
    'color3': (['red', 'white', 'Navy', '#000', '#00ff00', 'rgb(0,0,0)'],
               ['transparent', 'none', '#0008', '#00000080', 'rgba(0,0,0,0.5)', 'rgb(0,0,0,1)', 'rgb(inf,0,0)', '']),
    # --- геометрия ---
    'rect': (['200x100+10+20', '10x10', '1x1+0+0', '16384x16384+0+0', '0200x0100+010+020', '50x50+5'],
             ['200x100+-10+20', '200x100-10+20', '0x100+0+0', '200x0', '200x100+0+0+5', '1e3x10', '200x100x5+0+0',
              '10+10x5', '200 x 100', '16385x1+0+0', 'x100+0+0', '200X100+0+0', '10.5x10+0+0', '', 'inf x 1']),
    'rects': (['100x100+0+0', '100x100+0+0@2', '100x100+0+0@2x; 50x50+10+10', '10x10;20x20+5+5\n30x30+1+1',
               '64x64+0+0@0.5;', ';'.join(['10x10+0+0'] * 64), '10x10+0+0@8'],
              ['', ';', '@0', '100x100+0+0@9', '100x100+0+0@inf', '100x100+0+0@@2', '10x10@2@3',
               ';'.join(['10x10+0+0'] * 65), 'abc', '10x10@-1', '100x100-5+0', '10x10+0+0@0']),
    'size_change': (['50%', '800x600', '800x600!', '800x600>', '800x600<', '800x600^', 'x100', '200x', '1600%',
                       '8192x8192'],
                      ['', '200', '0x600', '800x0', '0%', '1601%', '50.5%', 'inf%', '1e9%', '100000x100000!',
                       '8193x10', '800x600!!', '!800x600', '8!00x600', '800x600x5', '%50', '50%%', 'x', '800X600',
                       '800 x 600', '-1x100', 'nan%']),
    'size_look': (['50%', '2048x', 'x1024', '4096x4096', '1600%', '1024x768>'],
                    ['4097x10', 'x5000', '8192x8192', '1601%', '200', 'inf%', '']),
    'vector_size': (['800x600', '512x', 'x512', '8192x8192', '1x1'],
                    ['500', '0x600', '800x600!', 'inf x 1', '9000x10', 'x', '', '800x600x1', 'nanx1']),
    'sample_points': (['0.5,0.5', '10,20; 30,40', '0,0;1,1;', '100 200', '0.1, 0.9 ; 0.2,0.2',
                       ';'.join(['1,1'] * 256)],
                      ['', ';', '1', '1,2,3', '1,2;3', '-1,0', 'nan,0', 'inf,0', '1e3,0', ';'.join(['1,1'] * 257),
                       '20000,0']),
    'curve': (['0,0;0.5,0.6;1,1', '0,0.1; 0.25,0.3; 1,0.9', '0,0;1,1', '0.5,0.5', '0,1;1,0'],
              ['0,0;256,0', '0,0; 128,140; 255,255', ';'.join(['0.5,0.5'] * 17), 'nan,1', '0,0;-1,1', '', '1.5,1']),
    'text_xy': (['10,20', '0 0', '-5,10', '100.5,20', '16384,16384', '-16384,0'],
                ['10', '10,20,30', 'inf,0', 'nan,0', '', '16385,0', '1e3,0', 'a,b']),
    'paste_xy': (['10,20', '-5,0', '0 0', '100;200', '16384,16384'],
                 ['10', '10,20,30', '1.5,2', 'inf,0', '', '16385,0', '10,abc']),
    # --- описания ---
    'chart': (['type: bar\nx: [Q1, Q2]\nseries:\n  - name: A\n    values: [3, 5]\n',
               '{"type": "line", "series": [{"name": "A", "values": [1, 2, 3]}], "width_px": 300}',
               'type: pie\nlabels: [a, b]\nseries:\n  - values: [1, 2]\n',
               'series:\n  - name: A\n    values: [' + ', '.join(['1.5'] * 2000) + ']\n',
               'title: Продажи\nseries:\n  - name: Год\n    values: [1, 2]\nfont_size: 20\nbackground: "#fafafa"\n'],
              ['', 'title: no series here', 'series:\n  - name: a\n    values: [.nan]\n', 'series:\n  - values: [.Inf]\n',
               'series:\n  - values: [1]\nwidth_px: 100000\n', 'series:\n  - values: [1]\nfont_size: 0\n',
               'series:\n  - values: [1]\nunknown: 1\n', 'series:\n  - values: [1]\ntype: radar\n',
               'series: [1, 2, 3]\n', 'series:\n  - values: [1]\n' + 'x' * 19920, 'series:\n  - values: []\n',
               'series:\n  - values: [1]\nbackground: rgb(inf,0,0)\n']),
    'diagram': (['nodes: [a, b]\nedges:\n  - from: a\n    to: b\n',
                 'nodes:\n  - id: a\n    label: Начало\n  - id: b\nedges:\n  - {from: a, to: b, label: да}\n',
                 'nodes: [a, b]\ndirection: LR\n', 'nodes: [' + ', '.join(f'n{i}' for i in range(500)) + ']\n',
                 'nodes: [Узел, Другой]\nfont_size: 12\n'],
                ['', 'edges: []\n', 'nodes: [a]\nfont_size: .inf\n', 'nodes: [a]\ndirection: UP\n',
                 'nodes: [a]\nedges: [a]\n', 'nodes:\n  - label: no id\n', 'nodes: [a]\nextra: 1\n',
                 'nodes: [' + ', '.join(f'n{i}' for i in range(513)) + ']\n', 'nodes: [a]\n' + '#' * 19920]),
}

#: Закрытые перечни, где законных значений меньше пяти по построению: пропускаются все — список целиком.
CLOSED = {'filter', 'align', 'valign', 'mode', 'position', 'direction', 'scope_choice'}

SCOPE_ARGUMENTS = {'image': 'raster', 'frame': 'scope_frame', 'scales': 'flag', 'captions': 'flag',
                   'width': 'canvas_side', 'height': 'canvas_side'}

#: (роль, тул, аргумент) → вид примеров; роль `*` — любая.
KIND = {
    ('*', 'image_info', 'image'): 'info',
    ('*', 'image_resize', 'image'): 'raster_batch',
    ('*', 'image_adjust_color', 'image'): 'raster_saturate',
    ('*', 'image_frames', 'image'): 'raster_split',
    ('*', 'image_render_vector', 'image'): 'vector',
    ('*', 'image_watermark', 'mark'): 'mark',
    ('*', 'image_watermark', 'text'): 'mark_text',
    ('*', 'image_watermark', 'color'): 'color3',
    ('*', 'image_watermark', 'gap_x'): 'gap',
    ('*', 'image_watermark', 'gap_y'): 'gap',
    ('*', 'image_caption', 'text'): 'caption',
    ('*', 'image_caption', 'bg_color'): 'color3',
    ('*', 'image_caption', 'text_color'): 'color3',
    ('*', 'image_caption', 'wrap'): 'flag',
    ('*', 'image_draw_text', 'text'): 'draw_text',
    ('*', 'image_draw_text', 'xy'): 'text_xy',
    ('*', 'image_draw_text', 'size'): 'text_size',
    ('*', 'image_draw_text', 'bg_opacity'): 'opacity',
    ('*', 'image_draw_text', 'fill'): 'color',
    ('*', 'image_draw_text', 'stroke_fill'): 'color',
    ('*', 'image_draw_text', 'bg'): 'color',
    ('*', 'image_draw_shape', 'width'): 'line_width',
    ('*', 'image_draw_shape', 'outline'): 'color',
    ('*', 'image_paste', 'xy'): 'paste_xy',
    ('*', 'image_paste', 'src_rect'): 'rect',
    ('*', 'image_rotate', 'background'): 'color',
    ('*', 'image_sample_colors', 'points'): 'sample_points',
    ('*', 'image_sample_colors', 'absolute'): 'flag',
    ('*', 'image_render_vector', 'size'): 'vector_size',
    ('*', 'image_create_canvas', 'width'): 'canvas_side',
    ('*', 'image_create_canvas', 'height'): 'canvas_side',
    ('*', 'image_render_vector', 'antialias'): 'flag',
    ('*', 'image_render_chart', 'spec'): 'chart',
    ('*', 'image_render_diagram', 'spec'): 'diagram',
    ('*', 'image_animate', 'frames'): 'frames',
    ('*', 'get_alive_parent_id', 'agents'): 'flag',
    ('*', 'get_alive_parent_id', 'tools'): 'flag',
    ('*', 'send_message', 'target_activity_id'): 'ancestor',
    ('*', 'send_message', 'chunks'): 'images_out',
    ('*', 'finish_task', 'attachments'): 'images_out',
    ('look', 'image_resize', 'size'): 'size_look',
    ('change', 'image_resize', 'size'): 'size_change',
    **{('*', 'image_curves', channel): 'curve' for channel in 'rgb'},
    **{('*', tool, 'image'): 'raster' for tool in ('image_crop', 'image_crop_multi', 'image_rotate',
                                                     'image_sample_colors', 'image_curves', 'image_draw_shape',
                                                     'image_draw_text', 'image_watermark', 'image_caption')},
    **{('*', 'image_paste', name): 'raster' for name in ('base', 'overlay', 'mask')},
    ('*', 'image_watermark', 'opacity'): 'opacity',
    ('*', 'image_paste', 'opacity'): 'opacity',
}

#: Аргументы с `uses: [type]` у `image_draw_shape`: корень — словарь `{value, type}`; (пропускает, отвергает) парами.
SHAPE_CASES = {
    'xy': ([('0,0,10,10', 'rectangle'), ('5,5,3,3,0,90', 'arc'), ('0,0,10,10,20,0', 'polygon'), ('0,0,5,5', 'line'),
            ('1,1,9,9', 'ellipse'), (','.join(['1'] * 512), 'line'), ('-5,-5,16384,16384', 'rectangle')],
           [('0,0,10,10,1,1', 'rectangle'), ('0,0,1,1', 'arc'), ('0,0,10,10', 'polygon'), ('0,0', 'line'),
            ('0,0,1,1', 'circle'), ('nan,0,1,1', 'ellipse'), (','.join(['1'] * 514), 'line'),
            ('0,0,16385,1', 'rectangle'), ('', 'line')]),
    'fill': ([('red', 'arc'), ('linear:red,blue', 'rectangle'), ('#00ff0080', 'line'),
              ('corner:red,green,blue,white', 'polygon'), ('rgb(1,2,3)', 'ellipse'),
              ('radial:#fff, #000', 'ellipse')],
             [('linear:red,blue', 'arc'), ('radial:red,blue', 'line'), ('redd', 'rectangle'), ('red', 'circle'),
              ('rgb(inf,0,0)', 'polygon'), ('linear:rgb(1,2,3),red', 'rectangle'),
              ('linear:' + ','.join(['red'] * 17), 'rectangle'), ('linear:red', 'rectangle')]),
}


def _rights(text):
    return loads(text)[0]['tools']


def _png_header(width, height):
    """Шапка png без пикселей — для отвергаемых по размеру (кодировать 20 000 px ради отказа незачем)."""
    def chunk(kind, body):
        return struct.pack('>I', len(body)) + kind + body + struct.pack('>I', zlib.crc32(kind + body) & 0xffffffff)
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0)) + \
        chunk(b'IEND', b'')


class ImagesRightsTest(SnapshotsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        folder = tempfile.mkdtemp(prefix='images-rights-')
        self.addCleanup(shutil.rmtree, folder, True)
        modules = os.path.join(folder, 'modules')
        os.makedirs(modules)
        for name in MODULES:
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(modules, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        self.kernel = self.make_snapshot_kernel(launch=LaunchConfiguration(settings_dir=self.tmp_dir('s-')))
        load_modules(self.kernel, modules, {})
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async, 0)
        self.addAsyncCleanup(self.kernel.multimodal.shutdown_pool_async, emergency=True)
        self.lib = importlib.import_module('modules.images.lib.microimg')
        acts = self.kernel.activities
        with as_module('tester'):
            self.room_id = acts.kernel_create_agent_room_atomic(None, AgentActivityParams())
            root = acts.kernel_get_activity_info_atomic(self.room_id).root_activity_id
            stranger_room = acts.kernel_create_agent_room_atomic(None, AgentActivityParams())
        chain = [root]
        for _ in range(5):
            chain.append(self.agent(chain[-1], self.room_id))
        self.caller = chain[-1]
        self.ids = {'@root': root, '@a1': chain[1], '@a2': chain[2], '@a3': chain[3], '@a4': chain[4],
                    '@self': self.caller, '@descendant': self.agent(self.caller, self.room_id),
                    '@sibling': self.agent(chain[-2], self.room_id),
                    '@stranger': self.agent(acts.kernel_get_activity_info_atomic(stranger_room).root_activity_id,
                                            stranger_room)}
        self.made = {}
        # Генератор берёт числа из `modules.images.limits` — импорт после загрузки, чтобы пакет был копией стенда.
        self.generator = importlib.import_module('tools.rights_trees.images')

    def agent(self, emitter, room_id):
        with as_activity('tester', emitter, room_id):
            created = self.kernel.activities.kernel_create_agent_activity_atomic(room_id, AgentActivityParams())
        return getattr(created, 'id', created)

    # --- образцы ---

    def chunk(self, data, hint=None, extension='bin'):
        with as_module('tester'):
            return self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint=hint,
                                                                                       extension=extension)

    def frame(self, width, height, color=(200, 20, 10, 255)):
        r, g, b, a = color
        return self.lib.make_frame(width, height, 'bgra8', bytes((b, g, r, a)) * (width * height))

    def png(self, width=40, height=30):
        return self.chunk(self.lib.encode_png(self.frame(width, height)), 'image/png', 'png')

    def gif(self, frames, width=4, height=3):
        animation = self.lib.build_animation([self.frame(width, height, (i % 256, 0, 0, 255)) for i in range(frames)])
        return self.chunk(self.lib.encode_gif(animation), 'image/gif', 'gif')

    def jpeg_exif(self, width=64, height=48):
        """jpeg с EXIF 10 КиБ перед размерами: шапка длиннее первых килобайт — стороны дочитываются асинхронно."""
        data = self.lib.encode_jpeg(self.frame(width, height))
        payload = b'Exif\x00\x00' + b'\x00' * 10240
        return self.chunk(data[:2] + b'\xff\xe1' + struct.pack('>H', len(payload) + 2) + payload + data[2:],
                          'image/jpeg', 'jpg')

    def build(self, token):
        svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="40" height="20"><rect width="40" height="20"/></svg>'
        png = lambda: self.made_once('@png')                                       # noqa: E731
        table = {
            '@png': lambda: self.png(),
            '@png_tuple': lambda: (png(),),
            '@png_pair': lambda: (png(), self.png(8, 6)),
            '@png_x3': lambda: (png(),) * 3,
            '@png_x8': lambda: (png(),) * 8,
            '@png_x9': lambda: (png(),) * 9,
            '@png_text': lambda: (png(), self.made_once('@text_chunk')),
            '@png_x16': lambda: (png(),) * 16,
            '@png_x17': lambda: (png(),) * 17,
            '@png_x256': lambda: (png(),) * 256,
            '@png_x257': lambda: (png(),) * 257,
            '@png_jpeg': lambda: (png(), self.made_once('@jpeg_exif')),
            '@png_16384x1': lambda: self.png(16384, 1),
            '@png_4096x1': lambda: self.png(4096, 1),
            '@png_4096x32': lambda: self.png(4096, 32),
            '@png_64x32': lambda: self.png(64, 32),
            '@png_32x32': lambda: self.png(32, 32),
            '@png_16x300': lambda: self.png(16, 300),
            '@png_1100x10': lambda: self.png(1100, 10),
            '@png_20000x100': lambda: self.chunk(_png_header(20000, 100), 'image/png', 'png'),
            '@png_5000x10': lambda: self.chunk(_png_header(5000, 10), 'image/png', 'png'),
            '@png_5000x100': lambda: self.chunk(_png_header(5000, 100), 'image/png', 'png'),
            '@jpeg_exif': lambda: self.jpeg_exif(),
            '@gif3': lambda: self.gif(3),
            '@gif3_64': lambda: self.gif(3, 64, 40),
            '@gif3_png': lambda: (self.made_once('@gif3'), png()),
            '@gif101': lambda: self.gif(101),
            '@gif256': lambda: self.gif(256),
            '@gif257': lambda: self.gif(257),
            '@gif1001': lambda: self.gif(1001, 1, 1),
            '@raw': lambda: self.raw(),
            '@svg': lambda: self.chunk(svg, 'image/svg+xml', 'svg'),
            '@svg_tuple': lambda: (self.made_once('@svg'),),
            '@svg_pair': lambda: (self.made_once('@svg'),) * 2,
            '@svg_viewbox': lambda: self.chunk(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"/>'),
            '@svg_decl': lambda: self.chunk(b'<?xml version="1.0"?>\n' + svg, None, 'svg'),
            '@svg_huge': lambda: self.chunk(svg[:-6] + b' ' * (16 * 1024 * 1024) + b'</svg>', 'image/svg+xml'),
            '@emf': lambda: self.chunk(b'\x01\x00\x00\x00' + b'\x00' * 36 + b' EMF' + b'\x00' * 48, 'image/emf', 'emf'),
            '@text_bytes': lambda: self.chunk(b'plain text, not a picture', None, 'txt'),
            '@text_chunk': lambda: TextChunk('a picture, honestly'),
            '@zip': lambda: self.chunk(b'PK\x03\x04' + b'\x00' * 60, None, 'zip'),
            '@none': lambda: (),
        }
        return table[token]()

    def raw(self):
        """Сырой чанк конвейера — как его делает модуль (`tools/common.raw_chunk`): байты и мета сырья."""
        raw = importlib.import_module('modules.images.raw')
        detached = raw.to_chunk(self.lib.still_animation(self.frame(8, 6)))
        chunk = self.chunk(bytes(detached.try_read(0, detached.size)), detached.type_hint, 'raw')
        for key in (raw.RAW_KEY, raw.BOUNDS_KEY):
            _found, value = detached.meta.find_visible(key)
            chunk.meta.set(AREA_SEMILOCAL, key, value)
        return chunk

    def made_once(self, token):
        if token not in self.made:
            self.made[token] = self.build(token)
        return self.made[token]

    def value(self, sample):
        if not isinstance(sample, str) or not sample.startswith('@') or not sample[1:2].isalpha():
            return sample                                   # «@0» у прямоугольников — значение, не заглушка
        if sample in self.ids:
            return self.ids[sample].value
        return self.made_once(sample)

    # --- проверка ---

    async def check(self, tree, value):
        with as_module('tester'):
            return await self.kernel.rules.kernel_check_assertion_tree_async(tree, value,
                                                                              CheckContext(caller=self.caller))

    def samples(self, role, tool, argument):
        kind = KIND.get((role, tool, argument)) or KIND.get(('*', tool, argument)) or argument
        if role == 'diagnostics':
            layouts = self.generator.COLOR_SCOPE_LAYOUTS
            if argument == 'preset':
                family = next(family for family, name in self.generator.SCOPE_TOOLS.items() if name == tool)
                presets = self.generator.COLOR_SCOPE_PRESETS
                allowed = presets[family]
                return 'scope_choice', (allowed, ['auto', 'RGB', 'auto ', '', 'x'] +
                                        [other[0] for name, other in presets.items() if name != family])
            if argument == 'sampling' or argument in layouts:
                allowed = ('fast', 'full') if argument == 'sampling' else layouts[argument]
                return 'scope_choice', (allowed, ['auto', 'RGB', 'auto ', '', 'x'])
            kind = SCOPE_ARGUMENTS.get(argument, kind)
        self.assertIn(kind, CASES, f'нет примеров для {role}/{tool}.{argument}')
        return kind, CASES[kind]

    def tool(self, name):
        with as_module('tester'):
            found = self.kernel.tools.kernel_find_tool_atomic(name, False)
        self.assertIsNotNone(found, f'право на тул «{name}», которого нет в системе')
        return found[0]

    async def test_no_removed_tools(self):
        for name in ROLES:
            self.assertNotIn('send_to_parent', self.generator.section(name), name)

    async def test_every_right_is_a_real_constraint(self):
        problems, checked = [], 0
        for role in ROLES:
            for right in _rights(self.generator.section(role)):
                info = self.tool(right['tool'])
                declared = {argument.name: argument for argument in info.arguments}
                defaults = {name: argument.default for name, argument in declared.items()}
                for name in declared:
                    self.assertIn(name, right.get('arguments') or {}, f'{role}: {right["tool"]}.{name} без права')
                for argument, spec in (right.get('arguments') or {}).items():
                    where = f'{role}: {right["tool"]}.{argument}'
                    self.assertIn(argument, declared, f'{where}: у тула нет такого аргумента')
                    text = spec['constraint']
                    self.assertNotIn('const.true', text, where)
                    with as_module('tester'):
                        tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(text, 'yaml', name=where,
                                                                                         strict=True)
                    if spec.get('uses'):
                        accept, reject = SHAPE_CASES[argument]
                        pairs = [((v, t), True) for v, t in accept] + [((v, t), False) for v, t in reject]
                        for (value, kind), want in pairs:
                            got = await self.check(tree, {'value': value, 'type': kind})
                            checked += 1
                            if (got is True) != want:
                                problems.append(f'{where}: {value[:40]!r} ({kind}) → '
                                                f'{"пропущено" if got is True else got}')
                        continue
                    kind, (accept, reject) = self.samples(role, right['tool'], argument)
                    if kind not in CLOSED:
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
        self.assertGreater(checked, 1400, 'проверок слишком мало — примеры не подставились')
