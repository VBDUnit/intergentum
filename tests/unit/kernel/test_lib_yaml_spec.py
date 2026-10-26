# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""YAML ядра (ТЗ «полный YAML в ядре» §6): примеры спецификации YAML 1.2.2 — гл. 2 целиком и примеры глав 5–9,
переписанные вручную парами «текст → ожидаемое значение» (сторонних наборов в репозитории нет)."""

import datetime

from kernel.lib import yaml
from kernel.lib.yaml import Tagged
from tests.base import FmaosTestCase

_UTC = datetime.timezone.utc

#: Гл. 2: (имя, текст, ожидаемые документы в ядерной схеме).
CHAPTER_2 = (
    ('2.1', '- Mark McGwire\n- Sammy Sosa\n- Ken Griffey\n', [['Mark McGwire', 'Sammy Sosa', 'Ken Griffey']]),
    ('2.2', 'hr:  65    # Home runs\navg: 0.278 # Batting average\nrbi: 147   # Runs Batted In\n',
     [{'hr': 65, 'avg': 0.278, 'rbi': 147}]),
    ('2.3', 'american:\n- Boston Red Sox\n- Detroit Tigers\n- New York Yankees\nnational:\n- New York Mets\n'
            '- Chicago Cubs\n- Atlanta Braves\n',
     [{'american': ['Boston Red Sox', 'Detroit Tigers', 'New York Yankees'],
       'national': ['New York Mets', 'Chicago Cubs', 'Atlanta Braves']}]),
    ('2.4', '-\n  name: Mark McGwire\n  hr:   65\n  avg:  0.278\n-\n  name: Sammy Sosa\n  hr:   63\n  avg:  0.288\n',
     [[{'name': 'Mark McGwire', 'hr': 65, 'avg': 0.278}, {'name': 'Sammy Sosa', 'hr': 63, 'avg': 0.288}]]),
    ('2.5', '- [name        , hr, avg  ]\n- [Mark McGwire, 65, 0.278]\n- [Sammy Sosa  , 63, 0.288]\n',
     [[['name', 'hr', 'avg'], ['Mark McGwire', 65, 0.278], ['Sammy Sosa', 63, 0.288]]]),
    ('2.6', 'Mark McGwire: {hr: 65, avg: 0.278}\nSammy Sosa: {\n    hr: 63,\n    avg: 0.288\n  }\n',
     [{'Mark McGwire': {'hr': 65, 'avg': 0.278}, 'Sammy Sosa': {'hr': 63, 'avg': 0.288}}]),
    ('2.7', '# Ranking of 1998 home runs\n---\n- Mark McGwire\n- Sammy Sosa\n- Ken Griffey\n\n# Team ranking\n---\n'
            '- Chicago Cubs\n- St Louis Cardinals\n',
     [['Mark McGwire', 'Sammy Sosa', 'Ken Griffey'], ['Chicago Cubs', 'St Louis Cardinals']]),
    ('2.8', '---\ntime: 20:03:20\nplayer: Sammy Sosa\naction: strike (miss)\n...\n---\ntime: 20:03:47\n'
            'player: Sammy Sosa\naction: grand slam\n...\n',
     [{'time': '20:03:20', 'player': 'Sammy Sosa', 'action': 'strike (miss)'},
      {'time': '20:03:47', 'player': 'Sammy Sosa', 'action': 'grand slam'}]),
    ('2.9', '---\nhr: # 1998 hr ranking\n- Mark McGwire\n- Sammy Sosa\n# 1998 rbi ranking\nrbi:\n- Sammy Sosa\n'
            '- Ken Griffey\n',
     [{'hr': ['Mark McGwire', 'Sammy Sosa'], 'rbi': ['Sammy Sosa', 'Ken Griffey']}]),
    ('2.10', '---\nhr:\n- Mark McGwire\n# Following node labeled SS\n- &SS Sammy Sosa\nrbi:\n'
             '- *SS # Subsequent occurrence\n- Ken Griffey\n',
     [{'hr': ['Mark McGwire', 'Sammy Sosa'], 'rbi': ['Sammy Sosa', 'Ken Griffey']}]),
    ('2.11', '? - Detroit Tigers\n  - Chicago cubs\n: - 2001-07-23\n\n? [ New York Yankees,\n    Atlanta Braves ]\n'
             ': [ 2001-07-02, 2001-08-12,\n    2001-08-14 ]\n',
     [{('Detroit Tigers', 'Chicago cubs'): ['2001-07-23'],
       ('New York Yankees', 'Atlanta Braves'): ['2001-07-02', '2001-08-12', '2001-08-14']}]),
    ('2.12', '---\n# Products purchased\n- item    : Super Hoop\n  quantity: 1\n- item    : Basketball\n'
             '  quantity: 4\n- item    : Big Shoes\n  quantity: 1\n',
     [[{'item': 'Super Hoop', 'quantity': 1}, {'item': 'Basketball', 'quantity': 4},
       {'item': 'Big Shoes', 'quantity': 1}]]),
    ('2.13', '# ASCII Art\n--- |\n  \\//||\\/||\n  // ||  ||__\n', ['\\//||\\/||\n// ||  ||__\n']),
    ('2.14', '--- >\n  Mark McGwire\'s\n  year was crippled\n  by a knee injury.\n',
     ["Mark McGwire's year was crippled by a knee injury.\n"]),
    ('2.15', '--- >\n Sammy Sosa completed another\n fine season with great stats.\n\n   63 Home Runs\n'
             '   0.288 Batting Average\n\n What a year!\n',
     ['Sammy Sosa completed another fine season with great stats.\n\n  63 Home Runs\n  0.288 Batting Average\n\n'
      'What a year!\n']),
    ('2.16', 'name: Mark McGwire\naccomplishment: >\n  Mark set a major league\n  home run record in 1998.\n'
             'stats: |\n  65 Home Runs\n  0.278 Batting Average\n',
     [{'name': 'Mark McGwire', 'accomplishment': 'Mark set a major league home run record in 1998.\n',
       'stats': '65 Home Runs\n0.278 Batting Average\n'}]),
    ('2.17', 'unicode: "Sosa did fine.\\u263A"\ncontrol: "\\b1998\\t1999\\t2000\\n"\nhex esc: "\\x0d\\x0a is \\r\\n"\n\n'
             'single: \'"Howdy!" he cried.\'\nquoted: \' # Not a \'\'comment\'\'.\'\ntie-fighter: \'|\\-*-/|\'\n',
     [{'unicode': 'Sosa did fine.\u263a', 'control': '\b1998\t1999\t2000\n', 'hex esc': '\r\n is \r\n',
       'single': '"Howdy!" he cried.', 'quoted': " # Not a 'comment'.", 'tie-fighter': '|\\-*-/|'}]),
    ('2.18', 'plain:\n  This unquoted scalar\n  spans many lines.\n\nquoted: "So does this\n  quoted scalar.\\n"\n',
     [{'plain': 'This unquoted scalar spans many lines.', 'quoted': 'So does this quoted scalar.\n'}]),
    ('2.19', 'canonical: 12345\ndecimal: +12345\noctal: 0o14\nhexadecimal: 0xC\n',
     [{'canonical': 12345, 'decimal': 12345, 'octal': 12, 'hexadecimal': 12}]),
    ('2.21', 'null:\nbooleans: [ true, false ]\nstring: \'012345\'\n',
     [{None: None, 'booleans': [True, False], 'string': '012345'}]),
    ('2.22', 'canonical: 2001-12-15T02:59:43.1Z\niso8601: 2001-12-14t21:59:43.10-05:00\n'
             'spaced: 2001-12-14 21:59:43.10 -5\ndate: 2002-12-14\n',
     [{'canonical': '2001-12-15T02:59:43.1Z', 'iso8601': '2001-12-14t21:59:43.10-05:00',
       'spaced': '2001-12-14 21:59:43.10 -5', 'date': '2002-12-14'}]),
    ('2.25', '# Sets are represented as a\n# Mapping where each key is\n# associated with a null value\n--- !!set\n'
             '? Mark McGwire\n? Sammy Sosa\n? Ken Griffey\n', [{'Mark McGwire', 'Sammy Sosa', 'Ken Griffey'}]),
    ('2.26', '# Ordered maps are represented as\n# A sequence of mappings, with\n# each mapping having one key\n'
             '--- !!omap\n- Mark McGwire: 65\n- Sammy Sosa: 63\n- Ken Griffey: 58\n',
     [{'Mark McGwire': 65, 'Sammy Sosa': 63, 'Ken Griffey': 58}]),
    ('2.28', '---\nTime: 2001-11-23 15:01:42 -5\nUser: ed\nWarning:\n  This is an error message\n  for the log file\n'
             '---\nTime: 2001-11-23 15:02:31 -5\nUser: ed\nWarning:\n  A slightly different error\n  message.\n'
             '---\nDate: 2001-11-23 15:03:17 -5\nUser: ed\nFatal:\n  Unknown variable "bar"\nStack:\n'
             '- file: TopClass.py\n  line: 23\n  code: |\n    x = MoreObject("345\\n")\n- file: MoreClass.py\n'
             '  line: 58\n  code: |-\n    foo = bar\n',
     [{'Time': '2001-11-23 15:01:42 -5', 'User': 'ed', 'Warning': 'This is an error message for the log file'},
      {'Time': '2001-11-23 15:02:31 -5', 'User': 'ed', 'Warning': 'A slightly different error message.'},
      {'Date': '2001-11-23 15:03:17 -5', 'User': 'ed', 'Fatal': 'Unknown variable "bar"',
       'Stack': [{'file': 'TopClass.py', 'line': 23, 'code': 'x = MoreObject("345\\n")\n'},
                 {'file': 'MoreClass.py', 'line': 58, 'code': 'foo = bar'}]}]),
)

#: Примеры глав 5–9.
CHAPTERS_5_9 = (
    ('5.13 экранирования', '"Fun with \\\\\n\\" \\a \\b \\e \\f \\\n\\n \\r \\t \\v \\0 \\\n\\  \\_ \\N \\L \\P \\\n'
                           '\\x41 \\u0041 \\U00000041"\n',
     ['Fun with \\ " \x07 \x08 \x1b \x0c \n \r \t \x0b \x00   \xa0 \x85 \u2028 \u2029 A A A']),
    ('6.1 отступы', '  # Leading comment line spaces are\n   # neither content nor indentation.\n    \n'
                   'Not indented:\n By one space: |\n    By four\n      spaces\n Flow style: [    # Leading spaces\n'
                   '   By two,        # in flow style\n  Also by two,    # are neither\n  \tStill by two   # content '
                   'nor\n    ]             # indentation.\n',
     [{'Not indented': {'By one space': 'By four\n  spaces\n',
                        'Flow style': ['By two', 'Also by two', 'Still by two']}}]),
    ('6.4 префиксы строк', 'plain: text\n  lines\nquoted: "text\n  \tlines"\nblock: |\n  text\n   \tlines\n',
     [{'plain': 'text lines', 'quoted': 'text lines', 'block': 'text\n \tlines\n'}]),
    ('6.5 пустые строки', 'Folding:\n  "Empty line\n   \t\n  as a line feed"\nChomping: |\n  Clipped empty lines\n \n',
     [{'Folding': 'Empty line\nas a line feed', 'Chomping': 'Clipped empty lines\n'}]),
    ('6.8 свёртка в кавычках', '"\n  foo \n \n  \t bar\n\n  baz\n"\n', [' foo\nbar\nbaz ']),
    ('6.12 разделители', '{ first: Sammy, last: Sosa }:\n# Statistics:\n  hr:  # Home runs\n     65\n'
                        '  avg: # Average\n   0.278\n', None),
    ('6.28 неспецифичный тег', '# Assuming conventional resolution:\n- "12"\n- 12\n- ! 12\n', [['12', 12, '12']]),
    ('7.4 двойные кавычки — неявные ключи', '"implicit block key" : [\n  "implicit flow key" : value,\n ]\n',
     [{'implicit block key': [{'implicit flow key': 'value'}]}]),
    ('7.7 одинарные кавычки', "'here''s to \"quotes\"'\n", ['here\'s to "quotes"']),
    ('7.14 flow-список', '[\n"double\n quoted", \'single\n           quoted\',\nplain\n text, [ nested ],\n'
                        'single: pair,\n]\n',
     [['double quoted', 'single quoted', 'plain text', ['nested'], {'single': 'pair'}]]),
    ('7.15 flow-отображения', '- { one : two , three: four , }\n- {five: six,seven : eight}\n',
     [[{'one': 'two', 'three': 'four'}, {'five': 'six', 'seven': 'eight'}]]),
    ('7.16 записи flow-отображения', '{\n? explicit: entry,\nimplicit: entry,\n?\n}\n',
     [{'explicit': 'entry', 'implicit': 'entry', None: None}]),
    ('7.17 разделённые значения', '{\nunquoted : "separate",\nhttp://foo.com,\nomitted value:,\n: omitted key,\n}\n',
     [{'unquoted': 'separate', 'http://foo.com': None, 'omitted value': None, None: 'omitted key'}]),
    ('7.18 смежные значения', '{\n"adjacent":value,\n"readable": value,\n"empty":\n}\n',
     [{'adjacent': 'value', 'readable': 'value', 'empty': None}]),
    ('7.19 пары во flow-списке', '[\nfoo: bar\n]\n', [[{'foo': 'bar'}]]),
    ('7.21 неявные пары', '- [ YAML : separate ]\n- [ : empty key entry ]\n', [[[{'YAML': 'separate'}],
                                                                             [{None: 'empty key entry'}]]]),
    ('8.1 заголовки блоков', '- | # Empty header\n literal\n- >1 # Indentation indicator\n  folded\n'
                            '- |+ # Chomping indicator\n keep\n\n- >1- # Both indicators\n  strip\n',
     [['literal\n', ' folded\n', 'keep\n\n', ' strip']]),
    ('8.2 индикатор отступа', '- |\n detected\n- >\n \n  \n  # detected\n- |1\n  explicit\n- >\n \t\n detected\n',
     [['detected\n', '\n\n# detected\n', ' explicit\n', '\t\ndetected\n']]),
    ('8.4–8.6 хвост', 'strip: |-\n  text\nclip: |\n  text\nkeep: |+\n  text\n',
     [{'strip': 'text', 'clip': 'text\n', 'keep': 'text\n'}]),
    ('8.6 пустой скаляр', 'strip: >-\n\nclip: >\n\nkeep: |+\n\n', [{'strip': '', 'clip': '', 'keep': '\n'}]),
    ('8.10 свёрнутые строки', '>\n\n folded\n line\n\n next\n line\n   * bullet\n\n   * list\n   * lines\n\n last\n'
                             ' line\n\n# Comment\n',
     ['\nfolded line\nnext line\n  * bullet\n\n  * list\n  * lines\n\nlast line\n']),
    ('8.14 блочный список', 'block sequence:\n  - one\n  - two : three\n', [{'block sequence': ['one',
                                                                                          {'two': 'three'}]}]),
    ('8.15 записи блочного списка', '- # Empty\n- |\n block node\n- - one # Compact\n  - two # sequence\n'
                                   '- one: two # Compact mapping\n',
     [[None, 'block node\n', ['one', 'two'], {'one': 'two'}]]),
    ('8.17 явные ключи', '? explicit key # Empty value\n? |\n  block key\n: - one # Explicit compact\n'
                        '  - two # block value\n',
     [{'explicit key': None, 'block key\n': ['one', 'two']}]),
    ('8.18 неявные ключи', 'plain key: in-line value\n: # Both empty\n"quoted key":\n- entry\n',
     [{'plain key': 'in-line value', None: None, 'quoted key': ['entry']}]),
    ('8.19 компактные отображения', '- sun: yellow\n- ? earth: blue\n  : moon: white\n', None),
    ('8.22 блочные коллекции', 'sequence: !!seq\n- entry\n- !!seq\n - nested\nmapping: !!map\n foo: bar\n',
     [{'sequence': ['entry', ['nested']], 'mapping': {'foo': 'bar'}}]),
    ('9.2 маркеры документа', '%YAML 1.2\n---\nDocument\n... # Suffix\n', ['Document']),
    ('9.3 голые документы', 'Bare\ndocument\n...\n# No document\n...\n|\n%!PS-Adobe-2.0 # Not the first line\n',
     None),
    ('9.4 явные документы', '---\n{ matches\n% : 20 }\n...\n---\n# Empty\n...\n',
     [{'matches %': 20}, None]),
    ('9.6 поток', 'Document\n---\n# Empty\n...\n%YAML 1.2\n---\nmatches %: 20\n', ['Document', None,
                                                                                  {'matches %': 20}]),
)


class SpecChapter2Test(FmaosTestCase):
    def test_examples(self):
        for name, text, expected in CHAPTER_2:
            with self.subTest(example=name):
                self.assertEqual(list(yaml.load_all(text)), expected)

    def test_floats(self):
        value = yaml.load('canonical: 1.23015e+3\nexponential: 12.3015e+02\nfixed: 1230.15\n'
                          'negative infinity: -.inf\nnot a number: .nan\n')
        self.assertEqual({key: value[key] for key in ('canonical', 'exponential', 'fixed')},
                         {'canonical': 1230.15, 'exponential': 1230.15, 'fixed': 1230.15})
        self.assertEqual(value['negative infinity'], float('-inf'))
        self.assertNotEqual(value['not a number'], value['not a number'])

    def test_timestamps_in_yaml11(self):
        value = yaml.load('canonical: 2001-12-15T02:59:43.1Z\niso8601: 2001-12-14t21:59:43.10-05:00\n'
                          'spaced: 2001-12-14 21:59:43.10 -5\ndate: 2002-12-14\n', schema='yaml11')
        minus5 = datetime.timezone(datetime.timedelta(hours=-5))
        self.assertEqual(value, {'canonical': datetime.datetime(2001, 12, 15, 2, 59, 43, 100000, tzinfo=_UTC),
                                 'iso8601': datetime.datetime(2001, 12, 14, 21, 59, 43, 100000, tzinfo=minus5),
                                 'spaced': datetime.datetime(2001, 12, 14, 21, 59, 43, 100000, tzinfo=minus5),
                                 'date': datetime.date(2002, 12, 14)})

    def test_explicit_tags(self):
        value = yaml.load('---\nnot-date: !!str 2002-04-28\n\npicture: !!binary |\n R0lGODlhDAAMAIQAAP//9/X\n'
                          ' 17unp5WZmZgAAAOfn515eXv\n Pz7Y6OjuDg4J+fn5OTk6enp\n 56enmleECcgggoBADs=\n\n'
                          'application specific tag: !something |\n The semantics of the tag\n above may be different '
                          'for\n different documents.\n')
        self.assertEqual(value['not-date'], '2002-04-28')
        self.assertEqual(value['picture'][:6], b'GIF89a')
        self.assertEqual(value['application specific tag'],
                         Tagged('!something', 'The semantics of the tag\nabove may be different for\ndifferent '
                                              'documents.\n'))

    def test_global_tags(self):
        value = yaml.load('%TAG ! tag:clarkevans.com,2002:\n--- !shape\n  # Use the ! handle for presenting\n'
                          '  # tag:clarkevans.com,2002:circle\n- !circle\n  center: &ORIGIN {x: 73, y: 129}\n'
                          '  radius: 7\n- !line\n  start: *ORIGIN\n  finish: { x: 89, y: 102 }\n- !label\n'
                          '  start: *ORIGIN\n  color: 0xFFEEBB\n  text: Pretty vector drawing.\n')
        prefix = 'tag:clarkevans.com,2002:'
        origin = {'x': 73, 'y': 129}
        self.assertEqual(value, Tagged(prefix + 'shape', [
            Tagged(prefix + 'circle', {'center': origin, 'radius': 7}),
            Tagged(prefix + 'line', {'start': origin, 'finish': {'x': 89, 'y': 102}}),
            Tagged(prefix + 'label', {'start': origin, 'color': 0xFFEEBB, 'text': 'Pretty vector drawing.'})]))

    def test_invoice(self):
        value = yaml.load('--- !<tag:clarkevans.com,2002:invoice>\ninvoice: 34843\ndate   : 2001-01-23\n'
                          'bill-to: &id001\n    given  : Chris\n    family : Dumars\n    address:\n        lines: |\n'
                          '            458 Walkman Dr.\n            Suite #292\n        city    : Royal Oak\n'
                          '        state   : MI\n        postal  : 48046\nship-to: *id001\nproduct:\n'
                          '    - sku         : BL394D\n      quantity    : 4\n      description : Basketball\n'
                          '      price       : 450.00\n    - sku         : BL4438H\n      quantity    : 1\n'
                          '      description : Super Hoop\n      price       : 2392.00\ntax  : 251.42\n'
                          'total: 4443.52\ncomments:\n    Late afternoon is best.\n    Backup contact is Nancy\n'
                          '    Billsmer @ 338-4338.\n')
        self.assertEqual(value.tag, 'tag:clarkevans.com,2002:invoice')
        invoice = value.value
        self.assertIs(invoice['bill-to'], invoice['ship-to'])
        self.assertEqual(invoice['bill-to']['address']['lines'], '458 Walkman Dr.\nSuite #292\n')
        self.assertEqual(invoice['product'][1], {'sku': 'BL4438H', 'quantity': 1, 'description': 'Super Hoop',
                                                 'price': 2392.0})
        self.assertEqual(invoice['comments'], 'Late afternoon is best. Backup contact is Nancy Billsmer @ 338-4338.')
        self.assertEqual(invoice['date'], '2001-01-23')


class SpecChapters5To9Test(FmaosTestCase):
    def test_examples(self):
        for name, text, expected in CHAPTERS_5_9:
            if expected is None:
                continue
            with self.subTest(example=name):
                self.assertEqual(list(yaml.load_all(text)), expected)

    def test_flow_mapping_as_a_key_is_a_diagnosed_error(self):
        """Пример 6.12: ключ — отображение; в Python ключом не бывает — ошибка конструктора с местом."""
        with self.assertRaises(yaml.YamlError) as caught:
            yaml.load(dict(CHAPTERS_5_9_BY_NAME)['6.12 разделители'])
        self.assertEqual((caught.exception.kind, caught.exception.line), ('construct', 1))

    def test_compact_mappings_with_mapping_keys(self):
        """Пример 8.19: `? earth: blue` — ключ-отображение: ошибка конструктора, разбор (события) — цел."""
        with self.assertRaises(yaml.YamlError) as caught:
            yaml.load(dict(CHAPTERS_5_9_BY_NAME)['8.19 компактные отображения'])
        self.assertEqual(caught.exception.kind, 'construct')

    def test_bare_documents(self):
        """Пример 9.3: корневой блок с содержимым с нулевой колонки (`%!PS…`) спека пускает, libyaml и мы — нет:
        содержимое корневого блока — с отступом не меньше 1 (иначе комментарий с нулевой колонки стал бы
        содержимым); с отступом — как в спеке: два документа, «...» без документа между ними — не документ."""
        text = 'Bare\ndocument\n...\n# No document\n...\n|\n  %!PS-Adobe-2.0 # Not the first line\n'
        self.assertEqual(list(yaml.load_all(text)), ['Bare document', '%!PS-Adobe-2.0 # Not the first line\n'])


CHAPTERS_5_9_BY_NAME = tuple((name, text) for name, text, _ in CHAPTERS_5_9)
