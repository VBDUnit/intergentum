# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Права тулов модуля документов — настоящие ограничения (решение владельца 02.11: «безобидных аргументов не
бывает»; навык `tool-rights`; образец — `tests/stand/rights/scenario_stock_rights.py`). Права — вывод генератора
`tools/rights_trees/documents.py`; в блоки `tool-grants` навыков `documents-*` их переносит генератор навыков (сверка —
`tools/rights_trees/skills.py --check`). Ролей модуль не держит (роли-операторы сняты 06.11).

Стенд грузит настоящий модуль документов (его утверждения `document.*` нужны деревьям) и проверяет права:
- `const.true` нет; каждое ограничение загружается строго — так, как его загрузит распознаватель;
- права — ровно на тулы модуля и на тулы конвенции ролей (узнать родителя, написать ему, вернуть итог);
- у каждого аргумента каждого тула модуля есть ограничение; по каждому — не меньше пяти легитимных значений проходят и
  не меньше пяти нелегитимных отвергаются (закрытый перечень короче пяти — весь), края — по своей стороне;
- умолчание необязательного аргумента тула проходит ограничение (проверяется то, что получит тул).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import unittest

from kernel.entities.activity import AgentActivityParams
from kernel.entities.chunks import TextChunk
from kernel.lib.strict_yaml import loads
from kernel.rules import CheckContext
from tests._support.frames import as_activity, as_module
from tests.stand.documents._support import DocumentsStandCase
from tests.stand.documents.test_module import TOOLS

CONVENTION = ('get_alive_parent_id', 'send_message', 'finish_task')
LONG = 'x' * 4400
PNG = b'\x89PNG\r\n\x1a\n'
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>'


def many(count, item='1'):
    return ','.join([item] * count)


#: Вид аргумента → (пропускает, отвергает); «@…» — заглушки чанков и активностей, подставляются стендом.
CASES = {
    'document': (['@docx', '@pdf', '@pptx', '@xlsx', '@pdf_gost', '@docx_set'],
                 ['@two_docs', '@png', '@text', '@text_pdf', '@empty_binary', '@zip', '@empty_set', '@svg']),
    'editable': (['@docx', '@pptx', '@xlsx', '@docx_set', '@xlsx_set'],
                 ['@pdf', '@png', '@text', '@two_docs', '@empty_binary', '@zip', '@empty_set']),
    'pdf': (['@pdf', '@pdf_gost', '@pdf_set', '@pdf', '@pdf_gost'],
            ['@docx', '@two_pdfs', '@png', '@text', '@text_pdf', '@empty_set']),
    'result_files': (['@docx', '@pdf', '@png', '@two_docs', '@zip'], ['@text', '@empty_binary', '@empty_set', '', 'abc']),
    'pdfs': (['@pdf', '@pdf_set', '@two_pdfs', '@pdfs16', '@pdf_twice'],
             ['@pdfs17', '@pdf_docx', '@docx', '@text', '@empty_set', '@png']),
    'convert_source': (['@docx', '@pdf', '@xlsx', '@markdown_text', '@markdown_binary', '@html_binary',
                        '@markdown_untyped', '@html_untyped', '@markdown_octet', '@text_250k'],
                       ['@png', '@zip', '@two_docs', '@empty_text', '@text_250k1', '@markdown_big', '@octet_text',
                        '@markdown_binary_noise', '@markdown_bad_encoding', '@empty_set']),
    'pictures': (['@png', '@jpeg', '@gif', '@bmp', '@svg', '@pngs16', '@png_32m', '@two_pictures'],
                 ['@text', '@pdf', '@svg_text', '@zip', '@pngs17', '@png_32m1', '@empty_binary', '@empty_set']),
    'photo': (['@png', '@jpeg', '@gif', '@bmp', '@tiff', '@webp'],
              ['@pdf', '@svg', '@text', '@two_pictures', '@empty_binary', '@zip', '@empty_set']),
    'pages_a': (['', '1', '1-3,5', 'ALL', 'all', '-3', '10-', '2, 4, 6', '1-3,5,7-9,12', '99999'],
                ['0', '0-5', '1.5', 'z', 'r2', '1--3', '1-2-3', ',,,', '-', '1;3', '٣', 'x' * 206, ' all', 'all,1']),
    'pages_merge': (['', '1-3', 'z', 'r2', '1-z', '9-3', '1-3;;2', '1,3,5-7;Z', 'R1-r3', ';'.join(['1'] * 16)],
                    ['0', 'r0', '1.5', 'x', 'rr2', 'zr', '1--3', '-3', '3-', 'all', many(41), 'x' * 206, 'r',
                     ';'.join(['1'] * 17), '1:3']),
    'pages_split': (['', '1-3; 4-z', '2,5', 'z', 'r3-r1', ';'.join(['1'] * 40)],
                    ['0', '1-', 'all', many(41), ';'.join(['1'] * 41), '1/2', 'r', 'rr1']),
    'read_format': (['markdown', 'html', 'HTML', 'Markdown', 'mArKdOwN'], ['md', 'text', 'pdf', ' html', '', 'markdown;html']),
    # `extract` в стоковой роли нет (решение владельца 03.11): режим есть в коде — для отдельной роли.
    'hidden': (['ignore', 'report', 'IGNORE', 'Report', 'rEpOrT'],
               ['extract', 'EXTRACT', 'show', 'all', 'true', ' extract', '', 'extract,report']),
    'dir': (['.', 'subdir', 'Мои отчёты', 'dir; name', 'a/b'],
            ['', '/etc', '../outside', '../../elsewhere', '/var']),
    'extensions': (['', 'pdf', '.txt, md', 'DOCX,pptx', 'a-b,c_1'],
                   ['*', 'a/b', '%txt', 'a;b', 'x' * 257]),
    'table_format': (['markdown', 'csv', 'CSV', 'Markdown', 'cSv'], ['xlsx', 'html', 'tsv', '', 'csv ', 'json']),
    'sheet': (['', 'Report', 'Сводка', '2026', 'Month 1', 'x' * 31],
              ['x' * 32, 'line\nbreak', 'carriage\rreturn', '\x00', '\x01', 'tab\tname']),
    'context': (['', 'срок действия договора', 'Какие штрафы предусмотрены?', 'What is the term?', 'x' * 1992, '?'],
                ['x' * 1993, 'x' * 19920, 'x' * 199205, LONG, 'y' * 5000]),
    'query': (['неустойка', 'срок поставки', 'Article 5', 'ё', 'q' * 205, 'е'],
              ['', '   ', '\n', '  ', 'q' * 206, 'q' * 19920]),
    'snippet': (['0', '80', '160', '500', '1000', '0000'], ['1001', '1000000000', '-5', '1e3', '160 ', '', 'сто']),
    'matches': (['1', '10', '50', '99', '100'], ['0', '-1', '101', '100000', 'inf', '5.5', '']),
    'images': (['1', '5', '50', '99', '100'], ['0', '-1', '101', '1000', '1e2', '', 'all']),
    'content': (['# Отчёт\n\nТекст.', '<presentation><slide><h1>A</h1></slide></presentation>',
                 '| a | b |\n|---|---|\n| 1 | 2 |', 'ж' * 100000, 'x' * 250000],
                ['', '   \n', 'x' * 250001, 'x' * 1000000, 'x' * 1992050]),
    'create_format': (['docx', 'pptx', 'xlsx', 'pdf', 'PDF'], ['doc', 'odt', 'markdown', 'html', '', 'docx ']),
    'gost': (['gost-7.32', 'gost-2.105-eskd', 'gost-r-7.0.97', 'GOST-7.32', 'Gost-R-7.0.97'],
             ['7.32', 'gost 7.32', 'гост-7.32', 'gost-7.32-2017', '', 'eskd']),
    'gost_format': (['pdf', 'docx', 'PDF', 'DOCX', 'Docx'], ['pptx', 'xlsx', 'odt', 'doc', '', 'pdf ']),
    'convert_standard': (['', 'gost-7.32', 'gost-2.105-eskd', 'gost-r-7.0.97', 'GOST-7.32'],
                         ['7.32', 'gost 7.32', 'гост-7.32', 'gost-7.32-2017', 'eskd', ' gost-7.32']),
    'convert_to': (['pdf', 'docx', 'markdown', 'html', 'XLSX', 'pptx'], ['md', 'txt', 'odt', 'png', '', 'pdf/a']),
    'at': (['text:ООО «Ромашка»', 'paragraph:3', 'Slide:2', 'B7', 'Лист1!C12', 'append', 'Data!append', 'row:5',
            'XFD1048576', 'Sheet 1!row:2', 'Sheet 1!clear-row:2', 'D' * 31 + '!clear-row:1048576', 'TEXT:a', 'after-heading:Итоги', 'after-paragraph:12',
            'header:1:first', 'footer:3:even', 'footer:2:default', 'page-number:header:1:first',
            'paragraph-border:3'],
           ['', 'text:', 'paragraph:0', 'paragraph:-1', 'paragraph:3:4', 'slide:abc', 'A1B2', '1A', 'AAAA1', 'A0',
            'A1048577', 'B7.5', 'Лист[1]!A1', 'a!b!C1', 'row:0', 'clear-row:0', 'clear-row:1048577', 'cell:A1', ' B7', 'x' * 1993,
            'after-heading: ', 'after-paragraph:0', 'header:0:default', 'footer:1:odd',
            'page-number:body:1:default', 'page-number:footer:2', 'paragraph-border:٣']),
    # Формулу режет тело (режим `formulas` и белый список функций модуля), не право: право держит объём.
    'edit_content': (['', '12500', '=SUM(A1:A10)', '=Лист2!B3*2', 'Новый абзац текста.', 'Иванов;Петров;300', 'to:3',
                      'see hyperlink docs', 'a|b', 'x' * 19920],
                     ['x' * 19921, 'x' * 20000, 'x' * 92050, LONG * 5, 'y' * 199205]),
    'chart_type': (['bar', 'line', 'pie', 'BAR', 'Pie'], ['area', 'column', 'scatter', '', 'bar ', 'donut']),
    'series': (['Выручка: [1, 2, 3]', '"A": {"Q1": 5, "Q2": 7}', 'A: [1]\nB: [2]', 'x' * 65536, 'Rating*: [1]'],
               ['', '   ', '\n\n', 'x' * 65537, 'x' * 1000000]),
    'chart_format': (['docx', 'pptx', 'xlsx', 'XLSX', 'Docx'], ['pdf', 'png', 'csv', '', 'xls']),
    'title': (['', 'Выручка по кварталам', 'Q1–Q4 2026', 'Sales', 'x' * 205, '%'],
              ['x' * 206, 'x' * 1992, 'x' * 19920, LONG, 'y' * 300]),
    'legend': (['', 'none', 'top', 'bottom', 'left', 'right', 'TOP'], ['bogus', 't', 'center', 'top ', 'hidden', ' ']),
    'flag': (['true', 'false', 'TRUE', 'False', 'fAlSe'], ['yes', '1', 'да', ' true', 'truee', '']),
    'shape': (['rect', 'roundRect', 'ellipse', 'flowChartDecision', 'star5', 'wedgeRoundRectCallout', 'rightArrow'],
              ['a" foo="x', 'bogusName', 'Rect', 'rectangle', ' rect', '', 'star3', 'upArrow', 'rect"/><x a="']),
    'shape_format': (['pptx', 'docx', 'PPTX', 'Docx', 'pPtX'], ['xlsx', 'pdf', 'ppt', '', 'pptx ']),
    'shape_text': (['', 'Старт', 'Решение?', 'Step 1', '<b>', 'x' * 1992],
                   ['x' * 1993, 'x' * 19920, 'x' * 92050, 'x' * 199205, LONG]),
    'style': (['', 'background:#2A9D8F', 'border:1.5pt dashed #264653; color:white', 'font-size:14pt;',
               'background:linear-gradient(90deg, #ff0000 0%, #0000ff 100%)', 'opacity:0.5', 'text-align:left'],
              ['width:5000cm;height:5000cm', 'left:-100cm', 'color:red"/><evil', 'background:url(http://x)',
               'foo:bar', 'x' * 206, 'color:red\nwidth:1cm']),
    'page': (['1', '2', '15', '250', '99999'], ['0', '-1', '1.5', 'first', '100000', '', '٣']),
    'dpi_one': (['36', '72', '150', '300', '600'], ['10', '35', '601', '1200', '150dpi', '', '00150']),
    'dpi_many': (['36', '72', '100', '150', '300'], ['301', '600', '1200', '35', '', '150.0']),
    'single_render_format': (['png', 'bmp', 'svg', 'layout', 'LAYOUT'], ['jpeg', 'pdf', 'gif', '', 'layout ']),
    'render_format': (['png', 'bmp', 'svg', 'PNG', 'Svg'], ['jpg', 'jpeg', 'pdf', 'gif', 'layout', '', 'png ']),
    'glyphs': (['text', 'curves', 'TEXT', 'Curves', 'cUrVeS'], ['paths', 'outline', 'glyph', '', ' text']),
    'background': (['', 'white', 'transparent', '#FFFFFF', '#00000080', '#1d3a63', 'BLACK'],
                   ['red', '#fff', '#ffff', '#fffffff', '#gggggg', '##fffff', 'ffffff', ' white']),
    'columns': (['0', '1', '4', '6', '10'], ['11', '50', '-1', 'auto', '', '3.5']),
    'thumb_width': (['32', '100', '160', '240', '320'], ['31', '321', '1024', '0', '160px', '']),
    'plot_data': (['[1, 2, 3]', 'x: [1, 2]\ny: [3, 4]', 'series:\n  - name: A\n    y: [1, 2]', 'x' * 262144,
                   'labels: ["5*", "Б"]'],
                  ['', ' ', '\n', 'x' * 262145, 'x' * 1000000]),
    'plot_2d': (['plot', 'bar', 'heatmap', 'fill_between', 'SCATTER'], ['line', 'area', 'surface', '', 'bar ', 'fill-between']),
    'projection_2d': (['rect', 'log', 'polar', 'LOG', 'Polar'], ['cartesian', 'loglog', '3d', '', 'rect ']),
    'plot_format': (['png', 'svg', 'PNG', 'Svg', 'sVg'], ['jpg', 'pdf', 'bmp', '', 'png ']),
    'theme': (['clean', 'default', 'fivethirtyeight', 'ggplot', 'GGPLOT'], ['dark', 'seaborn', '', 'ggplot2', '538', ' clean']),
    'plot_3d': (['surface', 'wireframe', 'scatter3d', 'bar3d', 'PLOT3D'], ['scatter', 'mesh', '3d', '', 'surface ']),
    'projection_3d': (['cartesian', 'spherical', 'CARTESIAN', 'Spherical', 'sPhErIcAl'],
                      ['polar', 'rect', 'cylindrical', '', 'cartesian ']),
    'plot_stat': (['line', 'bar', 'hist', 'kde', 'SCATTER'], ['box', 'violin', 'pie', '', 'kde ']),
    'column': (['', 'month', 'Выручка', 'group_1', 'Доля, %', 'x' * 128], ['a\nb', 'x' * 129, 'x' * 1992, 'a: 1\nb: 2', 'a\rb']),
    'ci': (['', '95', '99', '68', '90.5', '100', '1'], ['0', '150', '-5', 'nan', '95%', '0.95e2', '1.2.3', '0.95', 'inf']),
    'formula': (['E=mc^2', '\\frac{a}{b}', '\\int_0^{\\infty} e^{-x^2}\\,dx', '\\begin{pmatrix}1&2\\\\3&4\\end{pmatrix}',
                 'x' * 4096],
                ['', '  ', 'x' * 4097, 'x' * 19920, 'x' * 250000]),
    'formula_dpi': (['36', '100', '200', '300', '600'], ['35', '601', '1200', '200dpi', '', '00200']),
    'qr_data': (['https://example.org/doc?id=92', 'WIFI:S:office;T:WPA;P:secret;;', 'Привет', '7' * 7089,
                 'HELLO WORLD ' * 358, 'a' * 2953],
                ['', 'a' * 2954, '7' * 7090, 'x' * 8000, 'A' * 4297]),
    'ecc': (['L', 'M', 'Q', 'H', 'h'], ['low', 'X', '', 'M ', '30%']),
    'qr_version': (['', '1', '5', '10', '25', '40'], ['0', '41', '-1', 'auto', '7.0', ' 5']),
    'module_shape': (['square', 'rounded', 'dot', 'connected'], ['hex', 'Square', 'circle', '', 'dots', 'round']),
    'eye_shape': (['', 'square', 'rounded', 'circle'], ['dot', 'Circle', 'round', 'diamond', 'square ']),
    'gradient': (['', 'ocean', 'dusk', 'Aurora', 'AMBERBLUE', 'graphite'], ['rainbow', '#000000', 'ocean,dusk', 'amber-blue', ' ']),
    'logo': (['', '0.1', '0.2', '0.25', '0.39', '.2', '0.010'], ['0', '0.4', '0.5', '1', 'logo.png', 'nan', '-0.1', '20%', '0.0.1']),
    'frame': (['', 'navy', '#000080', '#008', 'Black', 'darkslategray'],
              ['square', 'rounded', 'circle', '#00008080', '#zzz', 'chartreuse', '#0000', ' navy']),
    'barcode_data': (['4600000000003', 'ABC-12345', '0123456', 'SN:92/2026', 'x' * 80],
                     ['', 'Привет', 'x' * 81, 'x' * 5000, 'a\tb', '№5']),
    'barcode_type': (['code128', 'ean13', 'ean8', 'upca', 'EAN13'], ['ean-13', 'upc', 'qr', 'code39', '']),
    'region': (['', '0,0,1,1', '0.5,0.5,0.5,0.5', '0.1,0.2,0.3,0.4', '.25,.25,.5,.5', '0,0,0.25,1'],
               ['0,0,1', '0,0,1,1,1', '0,0,2,1', '0,0,0,1', 'nan,0,1,1', '0, 0, 1, 1', '-0.1,0,1,1', '1e-1,0,1,1',
                '0..5,0,1,1']),
    'max_pixels': (['10000', '250000', '1000000', '4000000', '16000000'], ['9999', '16000001', '1000000000', '1e6', '', '1 000 000']),
    'max_version': (['1', '10', '20', '33', '40'], ['0', '41', '-1', '', '20.0']),
    # конвенция ролей
    'target': (['@parent_text', '@root_text'], ['@self_text', '@child_text', '@stranger_text', 'agent x', '']),
    'message': (['Готово.', 'а\nб\nв', 'x' * 19000, 'Привет 👋', 'x' * 19920], ['', 'x' * 19921, 'x' * 199205, LONG * 10, 'y' * 92050]),
    'chunks': (['@pdf', '@two_docs', '@pngs16', '@text', '@empty_binary'], ['@pngs17', '@empty_set', '', 'abc', '@chunks92']),
    'variants': (['да\nнет', '\n'.join('abcdefghi'), 'x' * 205, 'A\nB\nC', 'один вариант'],
                 ['\n'.join('abcdefghij'), 'x' * 206, '', '\n'.join(['a'] * 1992), 'x' * 2000]),
    'answer': (['Готово: файл report.docx', 'x' * 50000, 'x' * 92050, '| a | b |\n|---|---|', 'Done.'],
               ['', 'x' * 92051, 'x' * 199205, LONG * 30, 'y' * 100000]),
}
#: Закрытые перечни, где законных значений меньше пяти по построению: пропускаются все — список целиком.
CLOSED = {'module_shape', 'eye_shape', 'ecc', 'target'}

#: (тул, аргумент) → вид примеров; не названо — вид по имени аргумента.
KIND = {
    ('read_document', 'format'): 'read_format', ('extract_tables', 'format'): 'table_format',
    ('create_document', 'format'): 'create_format', ('create_document', 'objects'): 'pictures',
    ('create_document_gost', 'standard'): 'gost', ('convert_document', 'file_path'): 'convert_source',
    ('create_document_gost', 'format'): 'gost_format', ('convert_document', 'standard'): 'convert_standard',
    ('convert_document', 'to'): 'convert_to', ('edit_document', 'file_path'): 'editable',
    ('edit_document', 'content'): 'edit_content', ('add_office_chart', 'type'): 'chart_type',
    ('edit_document', 'objects'): 'pictures',
    ('create_document', 'formulas'): 'flag', ('convert_document', 'formulas'): 'flag',
    ('edit_document', 'formulas'): 'flag',
    ('add_office_chart', 'format'): 'chart_format', ('add_office_chart', 'stacked'): 'flag',
    ('add_office_shape', 'format'): 'shape_format', ('add_office_shape', 'text'): 'shape_text',
    ('render_page', 'dpi'): 'dpi_one', ('render_pages', 'dpi'): 'dpi_many', ('render_page', 'format'): 'single_render_format',
    ('render_pages', 'format'): 'render_format', ('plot_chart', 'data'): 'plot_data', ('plot_3d', 'data'): 'plot_data',
    ('plot_stat', 'data'): 'plot_data', ('plot_chart', 'type'): 'plot_2d', ('plot_3d', 'type'): 'plot_3d',
    ('plot_stat', 'kind'): 'plot_stat', ('plot_chart', 'projection'): 'projection_2d',
    ('plot_3d', 'projection'): 'projection_3d', ('plot_chart', 'format'): 'plot_format',
    ('plot_3d', 'format'): 'plot_format', ('plot_stat', 'format'): 'plot_format',
    ('render_formula', 'format'): 'plot_format', ('render_formula', 'dpi'): 'formula_dpi',
    ('plot_chart', 'xlabel'): 'title', ('plot_chart', 'ylabel'): 'title', ('plot_stat', 'x'): 'column',
    ('plot_stat', 'y'): 'column', ('plot_stat', 'hue'): 'column', ('generate_qr', 'data'): 'qr_data',
    ('generate_qr', 'error_correction'): 'ecc', ('generate_qr', 'version'): 'qr_version',
    ('generate_barcode', 'data'): 'barcode_data', ('generate_barcode', 'type'): 'barcode_type',
    ('read_qr', 'image'): 'photo', ('read_qr', 'all'): 'flag', ('merge_pdf', 'inputs'): 'pdfs',
    ('merge_pdf', 'pages'): 'pages_merge', ('split_pdf', 'file_path'): 'pdf', ('split_pdf', 'pages'): 'pages_split',
    ('search_document', 'limit'): 'matches', ('extract_images', 'limit'): 'images',
    ('find_documents', 'whole_word'): 'flag', ('find_documents', 'match_case'): 'flag',
    ('find_documents', 'fold_yo'): 'flag', ('find_documents', 'regex'): 'flag',
    ('get_alive_parent_id', 'agents'): 'flag', ('get_alive_parent_id', 'tools'): 'flag',
    ('send_message', 'target_activity_id'): 'target', ('send_message', 'text'): 'message',
    ('create_document', 'content'): 'content', ('create_document_gost', 'content'): 'content',
    ('finish_task', 'attachments'): 'result_files',
}
PAGES_A = {'read_document', 'extract_tables', 'search_document', 'extract_images', 'render_pages', 'render_pages_overview'}
DOCUMENT = PAGES_A | {'get_metadata', 'extract_images', 'render_page'}


def kind_of(tool, argument):
    if (tool, argument) in KIND:
        return KIND[(tool, argument)]
    if argument == 'pages' and tool in PAGES_A:
        return 'pages_a'
    if argument == 'file_path' and tool in DOCUMENT:
        return 'document'
    return argument


def role_rights():
    """Права тулов модуля — вывод генератора (его же блок навыков `documents-*` пишет генератор навыков)."""
    text = importlib.import_module('tools.rights_trees.documents').block()
    return text, loads(text)[0]['tools']


class RightsStand(DocumentsStandCase):
    WITH_FILES = True

    async def asyncSetUp(self):
        await super().asyncSetUp()
        acts = self.kernel.activities
        self.parent = self.agent(self.root)
        self.caller = self.agent(self.parent)
        self.child = self.agent(self.caller)
        with as_module('tester'):
            stranger_room = acts.kernel_create_agent_room_atomic(None, AgentActivityParams())
            self.stranger = acts.kernel_get_activity_info_atomic(stranger_room).root_activity_id
        self.stubs = {}

    def agent(self, emitter):
        with as_activity('tester', emitter, self.room_id):
            made = self.kernel.activities.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams())
        return getattr(made, 'id', made)

    def binary(self, data, hint=None, extension='bin'):
        with as_module('tester'):
            return self.chunk(data, hint, extension)

    def stub(self, name):
        if name not in self.stubs:
            self.stubs[name] = self.make(name)
        return self.stubs[name]

    def make(self, name):
        made = {
            'docx': self.docx, 'pdf': self.pdf, 'pptx': self.pptx, 'xlsx': self.xlsx,
            'pdf_gost': lambda: self.pdf('# ГОСТ\n\nТекст.', profile='gost-2.105-eskd'),
            'png': lambda: self.binary(PNG + b'0' * 92, 'image/png', 'png'),
            'jpeg': lambda: self.binary(b'\xff\xd8\xff\xe0' + b'0' * 92, 'image/jpeg', 'jpg'),
            'gif': lambda: self.binary(b'GIF89a' + b'0' * 92, 'image/gif', 'gif'),
            'bmp': lambda: self.binary(b'BM' + b'0' * 92, 'image/bmp', 'bmp'),
            'tiff': lambda: self.binary(b'II*\x00' + b'0' * 92, 'image/tiff', 'tif'),
            'webp': lambda: self.binary(b'RIFF\x10\x00\x00\x00WEBPVP8 ' + b'0' * 92, 'image/webp', 'webp'),
            'svg': lambda: self.binary(SVG, 'image/svg+xml', 'svg'),
            'svg_text': lambda: TextChunk(SVG.decode()),
            'text': lambda: TextChunk('секрет: пароль'),
            'empty_text': lambda: TextChunk(''),
            'text_pdf': lambda: TextChunk('%PDF-1.7 not a binary'),
            'empty_binary': lambda: self.binary(b''),
            'zip': lambda: self.binary(b'PK\x03\x04' + b'\0' * 200, 'application/zip', 'zip'),
            'png_32m': lambda: self.binary(PNG.ljust(32 * 1024 * 1024, b'0'), 'image/png', 'png'),
            'png_32m1': lambda: self.binary(PNG.ljust(32 * 1024 * 1024 + 1, b'0'), 'image/png', 'png'),
            'markdown_text': lambda: TextChunk('# Заголовок\n\nТекст.', type_hint='text/markdown'),
            'markdown_binary': lambda: self.binary('# Заголовок'.encode(), 'text/markdown', 'md'),
            'html_binary': lambda: self.binary(b'<p>a</p>', 'text/html', 'html'),
            'markdown_untyped': lambda: self.binary('# Заголовок'.encode('utf-8-sig'), extension='md'),
            'html_untyped': lambda: self.binary('<p>Текст</p>'.encode('utf-16'), extension='html'),
            'markdown_octet': lambda: self.binary(b'# Exported', 'application/octet-stream', 'md'),
            'markdown_big': lambda: self.binary(b'x' * 1000001, 'text/plain', 'txt'),
            'markdown_binary_noise': lambda: self.binary(b'# markdown\x00binary', 'text/plain', 'md'),
            'markdown_bad_encoding': lambda: self.binary(b'\xef\xbb\xbf\xff', extension='md'),
            'octet_text': lambda: self.binary(b'# not a doc', 'application/octet-stream', 'bin'),
            'text_250k': lambda: TextChunk('x' * 250000),
            'text_250k1': lambda: TextChunk('x' * 250001),
        }
        if name in made:
            return made[name]()
        sets = {
            'docx_set': ('docx',), 'xlsx_set': ('xlsx',), 'pdf_set': ('pdf',), 'two_docs': ('docx', 'pdf'),
            'two_pdfs': ('pdf', 'pdf_gost'), 'pdf_twice': ('pdf', 'pdf'), 'pdf_docx': ('pdf', 'docx'),
            'two_pictures': ('png', 'jpeg'), 'pngs16': ('png',) * 16, 'pngs17': ('png',) * 17,
            'pdfs16': ('pdf',) * 16, 'pdfs17': ('pdf',) * 17, 'chunks92': ('text',) * 92, 'empty_set': (),
        }
        return tuple(self.stub(item) for item in sets[name])

    def value(self, sample):
        if not isinstance(sample, str) or not sample.startswith('@'):
            return sample
        name = sample[1:]
        activities = {'parent_text': self.parent, 'root_text': self.root, 'self_text': self.caller,
                      'child_text': self.child, 'stranger_text': self.stranger}
        if name in activities:
            return activities[name].value
        return self.stub(name)

    async def check(self, tree, value):
        with as_module('tester'):
            return await self.kernel.rules.kernel_check_assertion_tree_async(tree, value,
                                                                              CheckContext(caller=self.caller))

    def test_shape_list_is_the_library_list(self):
        """Перечень автофигур тела (и права) — ровно имена с геометрией в библиотеке рисования."""
        microviz = importlib.import_module('modules.documents.lib.microviz')
        self.assertEqual(self.engine.SHAPES, tuple(microviz.shape_names()))

    async def test_rights_cannot_extract_hidden_text_and_the_default_passes(self):
        """Решение владельца 03.11: `hidden=extract` в коде есть, в правах навыков — нет; умолчание тула право проходит."""
        _text, rights = role_rights()
        spec = [right for right in rights if right['tool'] == 'read_document'][0]['arguments']['hidden']
        with as_module('tester'):
            tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(spec['constraint'], 'yaml',
                                                                             name='read_document.hidden', strict=True)
            info = self.kernel.tools.kernel_find_tool_atomic('read_document', False)[0]
        default = [argument.default for argument in info.arguments if argument.name == 'hidden'][0]
        self.assertIs(await self.check(tree, default), True)
        for mode in ('extract', 'Extract'):
            self.assertIsNot(await self.check(tree, mode), True, mode)

    async def test_documents_reading_can_export_markdown_but_not_create_office_files(self):
        generator = importlib.import_module('tools.rights_trees.skills')
        rights = loads(generator.skill_block('documents-reading'))[0]['tools']
        grant = next(right for right in rights if right['tool'] == 'convert_document')
        samples = {
            'file_path': (('@pdf', '@docx', '@xlsx', '@pptx'), ('@markdown_binary', '@text', '@two_docs')),
            'to': (('markdown', 'html'), ('pdf', 'docx', 'xlsx', 'pptx')),
            'formulas': (('false',), ('true',)),
            'standard': (('',), ('gost-7.32', 'gost-2.105-eskd', 'gost-r-7.0.97')),
        }
        for argument, (allowed, refused) in samples.items():
            spec = grant['arguments'][argument]['constraint']
            with as_module('tester'):
                tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(spec, 'yaml', strict=True)
            for value in allowed:
                self.assertIs(await self.check(tree, self.value(value)), True, (argument, value))
            for value in refused:
                self.assertIsNot(await self.check(tree, self.value(value)), True, (argument, value))

    async def test_every_argument_has_a_real_constraint(self):
        _text, rights = role_rights()
        self.assertEqual([right['tool'] for right in rights], list(TOOLS) + list(CONVENTION))
        problems, checked = [], 0
        for right in rights:
            tool = right['tool']
            arguments = right.get('arguments') or {}
            defaults = {}
            if tool in TOOLS:
                with as_module('tester'):
                    info = self.kernel.tools.kernel_find_tool_atomic(tool, False)[0]
                self.assertEqual(set(arguments), {argument.name for argument in info.arguments}, tool)
                defaults = {argument.name: argument.default for argument in info.arguments}
            for argument, spec in arguments.items():
                where = f'{tool}.{argument}'
                self.assertNotIn('const.true', spec['constraint'], where)
                with as_module('tester'):
                    tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(spec['constraint'], 'yaml',
                                                                                     name=where, strict=True)
                kind = kind_of(tool, argument)
                self.assertIn(kind, CASES, f'нет примеров для {where} (вид {kind})')
                accept, reject = CASES[kind]
                if kind not in CLOSED:
                    self.assertGreaterEqual(len(accept), 5, where)
                self.assertGreaterEqual(len(reject), 5, where)
                for sample, want in [(item, True) for item in accept] + [(item, False) for item in reject]:
                    got = await self.check(tree, self.value(sample))
                    checked += 1
                    if (got is True) != want:
                        problems.append(f'{where}: {str(sample)[:48]!r} → {"пропущено" if got is True else got}')
                if defaults.get(argument) is not None:
                    got = await self.check(tree, defaults[argument])
                    if got is not True:
                        problems.append(f'{where}: умолчание {defaults[argument]!r} не проходит: {got}')
        self.assertEqual(problems, [], '\n'.join(problems))
        self.assertGreater(checked, 900, 'проверок слишком мало — примеры не подставились')


if __name__ == '__main__':
    unittest.main()
