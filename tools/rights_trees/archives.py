#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Генератор прав ролей модуля архивов (`modules/archives/.roles/*.md`): ограничение каждого аргумента каждого тула —
настоящее дерево утверждений (решение владельца 02.11: «безобидных аргументов не бывает»). Оснастка разработки, не
код системы.

`python tools/rights_trees/archives.py` — переписать блок `tools:` обеих ролей; `--check` — сверить, что роли
совпадают с генератором (ненулевой код — расходятся). Шапка и проза ролей не трогаются; руками блок `tools:` не
правится — правится здесь.

Потолки модуля (одни на модуль; права ссылаются на них, а не изобретают число на месте):

| что | потолок | довод |
|---|---|---|
| архив-вложение | 8 байт … 4 ГиБ | меньше 8 байт сигнатуру не узнать (пустой `ar` — ровно 8); таймаут тулов 600 с (`common.DEFAULT_TIMEOUT`), оглавление tar/сжатых tar и `archive_test` — проход с распаковкой потока: больше 4 ГиБ за таймаут честно не пройти |
| распакованное у `archive_extract` | 8 ГиБ на архив | «вынуть нужное», а не залить диск; бомба по заголовкам отсекается до распаковки |
| членов при распаковке на диск | 1 … 20 000 | «распаковать проект»; больше — нагрузка на диск, не задача агента (в ленту тело само режет на 50) |
| вложений у `archive_create` | 1 … 64, каждое ≤ 512 МиБ | архив собирается в памяти воркера целиком: память организма либы — 512 МБ; больше файлов — папкой через `paths` |
| путей `paths` | ≤ 64 строк | парно к вложениям; папка идёт со всем содержимым |
| имён `names` | ≤ 128 строк, имя ≤ 1024, часть ≤ 255 | 64 вложения + 64 пути; 255 — NAME_MAX файловых систем |
| масок `members` | ≤ 64 строк, маска ≤ 4096 | выбор нужного; 4096 — PATH_MAX Linux |
| путь (`dest`, строка `paths`) | ≤ 4096 | PATH_MAX Linux; только рабочая папка или виртуальный диск (арх §7) |
| пароль | 1 … 256 символов без управляющих | пустой — «без пароля», его не передают; длиннее паролей архивов не бывает |
| `max_depth` | 1 … 64 | глубже путей в архивах осмысленно не бывает |
"""
import argparse
import os
import sys
import textwrap

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROLES = ('modules/archives/.roles/viewer.md', 'modules/archives/.roles/operator.md')

# --- потолки ---
ARCHIVE_MIN, ARCHIVE_MAX = 8, 4 * 2 ** 30
UNPACKED_MAX = 8 * 2 ** 30
DISK_MEMBERS_MAX = 20000
PACK_FILES_MAX, PACK_FILE_MAX = 64, 512 * 2 ** 20
PATHS_MAX, NAMES_MAX, NAME_MAX, PART_MAX = 64, 128, 1024, 255
MASKS_MAX, MASK_MAX = 64, 4096
PATH_MAX = 4096
PASSWORD_MAX = 256
DEPTH_MAX = 64

# --- наборы символов (текст для YAML в двойных кавычках: ядро разбирает `\xNN`, `\uNNNN`) ---
_C0 = ''.join(f'\\x{code:02x}' for code in range(0x20))
_C0_NO_LF = ''.join(f'\\x{code:02x}' for code in range(0x20) if code != 0x0a)
_SPACES = (r'\x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u200b\u200c\u200d'
           r'\u200e\u200f\u2028\u2029\u202a\u202b\u202c\u202d\u202e\u202f\u205f\u2060\u2066\u2067\u2068\u2069'
           r'\u3000\ufeff')
_BIDI = r'\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069'
#: Однострочное значение (путь): управляющие (с переводом строки), DEL, невидимые и иные пробельные, bidi, BOM.
NS1 = _C0 + r'\x7f' + _SPACES
#: Многострочное значение «по одному на строку»: то же без перевода строки — иначе разделители строк, которые режет
#: `splitlines()` тела (`\r`, `\x0b`, `\x0c`, `\x1c`…`\x1e`, `\x85`, `\u2028`, `\u2029`), разошлись бы с `"\n"` права.
NS = _C0_NO_LF + r'\x7f' + _SPACES
#: Маски членов: управляющие без перевода строки, DEL, разделители строк, bidi; неразрывный пробел законен — он бывает
#: в именах членов чужих архивов.
NM = _C0_NO_LF + r'\x7f\x85\u2028\u2029' + _BIDI
#: Пароль: управляющие и DEL.
C0 = _C0 + r'\x7f'
#: Имена членов: многострочный набор плюс запрещённое `scan_name` либы (`<>:"|?*\`; обратная косая — тело привело бы
#: её к `/`, и `a\..\b` стал бы обходом).
ZI = NS + r'<>:\"|?*\\'
#: Зарезервированные имена устройств Windows (`scan_name` отвергает их с расширением и без, без регистра).
RESERVED = ('con, prn, aux, nul, com1, com2, com3, com4, com5, com6, com7, com8, com9, lpt1, lpt2, lpt3, lpt4, lpt5, '
            'lpt6, lpt7, lpt8, lpt9')
FORMATS = 'zip, tar, tar.gz, tar.bz2, tar.xz, gz, bz2, xz'
ARCHIVE_EXTENSIONS = 'zip;tar;gz;tgz;bz2;tbz2;tbz;xz;txz'


def ind(text, n):
    return textwrap.indent(text.strip('\n'), ' ' * n)


def item(text, n):
    """Дерево элементом списка `inners` с отступом `n`: `- assert: …`."""
    return ' ' * n + '- ' + ind(text, n + 2).lstrip()


def inner(text, n):
    return ind(text, n)


def all_of(*trees):
    return 'assert: bool.all\ninners:\n' + '\n'.join(item(tree, 2) for tree in trees) + '\n'


def any_of(*trees):
    return 'assert: bool.at_least_n\nn: 1\ninners:\n' + '\n'.join(item(tree, 2) for tree in trees) + '\n'


def not_(tree):
    return 'assert: bool.not\ninner:\n' + inner(tree, 2) + '\n'


def length(lo, hi):
    return f'assert: str.length_in_range\nmin: {lo}\nmax: {hi}\n'


EMPTY = length(0, 0)


def none_of(chars):
    return f'assert: str.contains_none_of_chars\nchars: "{chars}"\n'


def lines_at_most(n):
    return not_(f'assert: str.split_at_least_n\nseparators: ["\\n"]\nn: {n + 1}\ninner:\n  assert: any.is_provided\n')


def lines_at_least_one_not_empty():
    return 'assert: str.split_at_least_n\nseparators: ["\\n"]\nn: 1\ninner:\n' + inner(length(1, PATH_MAX), 2) + '\n'


def each_line(tree):
    return 'assert: str.split_each\nseparators: ["\\n"]\ninner:\n' + inner(tree, 2) + '\n'


def or_empty(tree):
    """Пусто (умолчание тула: «не задано») или `tree`."""
    return any_of(EMPTY, tree)


# --- шаблоны модуля ---

FLAG = 'assert: str.value_in\nvalues: ["true", "false"]\ncase_sensitive: false\n'


def INT(lo, hi):
    return all_of(length(1, len(str(hi))), 'assert: str.chars_only_from\nchars: "0123456789"\n',
                  'assert: str.as_number\ninner:\n' + inner(f'assert: num.in_range\nmin: {lo}\nmax: {hi}\n', 2) + '\n')


def TEXT(lo, hi):
    return length(lo, hi)


def CHUNKS(n, low, high, at_least=1, kind=None):
    """Вложения одним узлом ядра `chunk.each_asserts`: число и для каждого — размер (и вид, если задан)."""
    each = f'assert: chunk.size_in_range\nmin: {low}\nmax: {high}\n'
    if kind is not None:
        each = all_of(f'assert: chunk.is_binary_with_size_in_range\nmin: {low}\nmax: {high}\n', *kind)
    return f'assert: chunk.each_asserts\nmin: {at_least}\nmax: {n}\ninner:\n' + inner(each, 2) + '\n'


def VARIANTS(n, size):
    return all_of(length(1, n * (size + 1)), each_line(length(0, size)), lines_at_most(n))


#: Путь без места: длина, без невидимых и управляющих, без пробела по краям (тело делает `strip()`, право — нет).
PATH_FORM = (length(1, PATH_MAX), none_of(NS1), not_('assert: str.starts_with\nprefix: " "\n'),
             not_('assert: str.ends_with\nsuffix: " "\n'))
#: Место пути — рабочая папка или виртуальный диск (асинхронные узлы модуля файлов — последними).
PLACE = any_of('assert: path.inside\ndir: "{{global.working_dir}}"\n', 'assert: path.on_virtual\n')
PATH = all_of(*PATH_FORM, PLACE)

#: Архив-вложение: ровно одно, бинарное, по шапке — архив поддерживаемого формата (синхронно). Асинхронных
#: `archive.*` у смотрящих тулов нет: их опасность — только чтение архива, а асинхронный узел читает его ещё раз; к
#: тому же над битым архивом он даёт ошибку проверки, и `archive_test` перестал бы работать ровно там, где нужен.
ARCHIVE = CHUNKS(1, ARCHIVE_MIN, ARCHIVE_MAX, kind=('assert: archive.is_supported\n',))
#: Архив для распаковки: плюс предел распакованного объёма по оглавлению; архив, чьё оглавление без распаковки не
#: видно (скрытые заголовки, битое оглавление), проходит по второй ветке — иначе его нельзя было бы распаковать даже
#: с паролем (Дыра А4 черновика: стережёт организм либы).
UNPACKED = any_of('assert: archive.total_size_matches\ndepth: recursive\ninner:\n'
                  + inner(f'assert: num.in_range\nmin: 0\nmax: {UNPACKED_MAX}\n', 2) + '\n',
                  not_('assert: archive.listable_without_extract\n'))
ARCHIVE_EXTRACT = CHUNKS(1, ARCHIVE_MIN, ARCHIVE_MAX, kind=('assert: archive.is_supported\n', UNPACKED))

PASSWORD = all_of(length(1, PASSWORD_MAX), none_of(C0))
MAX_DEPTH = or_empty(INT(1, DEPTH_MAX))

#: Маски членов по одной на строку; пустые строки законны (тело их выбрасывает), хотя бы одна непустая — нужна.
MEMBERS = or_empty(all_of(length(1, MASKS_MAX * (MASK_MAX + 1)), none_of(NM), lines_at_least_one_not_empty(),
                          lines_at_most(MASKS_MAX), each_line(length(0, MASK_MAX))))

#: Распаковка на диск: папка (новая или существующая — решение владельца 03.11) в рабочей папке или на виртуальном
#: диске, но не существующий файл (тело создаёт папку `dest`, на месте файла это ошибка ОС, а не отказ текстом); при
#: ней — предел числа членов архива (корень — словарь `{value, archive_path}`). Существующие файлы внутри тело не
#: затирает без `overwrite=true` (пропускает и называет). Пусто — в ленту, там предел держит тело (50 файлов за вызов).
EXTRACT_DEST = any_of(
    'assert: dict.value_asserts\nkey: value\ninner:\n' + inner(EMPTY, 2) + '\n',
    all_of('assert: dict.value_asserts\nkey: value\ninner:\n'
           + inner(all_of(*PATH_FORM, PLACE, not_('assert: path.is_file\n')), 2) + '\n',
           'assert: dict.value_asserts\nkey: archive_path\ninner:\n'
           + inner(any_of(f'assert: archive.member_count_in_range\nmin: 1\nmax: {DISK_MEMBERS_MAX}\ndepth: recursive\n',
                          not_('assert: archive.listable_without_extract\n')), 2) + '\n'))

FILES = CHUNKS(PACK_FILES_MAX, 0, PACK_FILE_MAX)

#: Пути по одному на строку, каждый — путь в рабочей папке или на виртуальном диске; пустые строки законны.
PATHS = or_empty(all_of(length(1, PATHS_MAX * (PATH_MAX + 1)), none_of(NS), lines_at_least_one_not_empty(),
                        lines_at_most(PATHS_MAX),
                        each_line(any_of(EMPTY, all_of(length(1, PATH_MAX),
                                                       not_('assert: str.starts_with\nprefix: " "\n'),
                                                       not_('assert: str.ends_with\nsuffix: " "\n'), PLACE)))))

#: Часть имени члена — как `scan_name` либы: 1…255 символов, без точки и пробела в конце (`.`, `..`, хвосты
#: Windows), не имя устройства — ни целиком, ни до первой точки.
_PART = all_of(length(1, PART_MAX), not_('assert: str.ends_with\nsuffix: "."\n'),
               not_('assert: str.ends_with\nsuffix: " "\n'),
               not_(f'assert: str.value_in\nvalues: [{RESERVED}]\ncase_sensitive: false\n'),
               not_(f'assert: str.prefix_until_in\nmarker: "."\nvalues: [{RESERVED}]\ncase_sensitive: false\n'))
#: Имена членов по одному на строку; пустых строк нет — тело выбросило бы пустую молча, и имена сдвинулись бы
#: относительно файлов. Часть 1…255 закрывает и абсолютный путь, и `a//b`, и хвостовой `/`.
NAMES = or_empty(all_of(length(1, NAMES_MAX * (NAME_MAX + 1)), none_of(ZI), lines_at_most(NAMES_MAX),
                        each_line(all_of(length(1, NAME_MAX),
                                         'assert: str.split_each\nseparators: ["/"]\ninner:\n' + inner(_PART, 2)
                                         + '\n'))))

FORMAT = f'assert: str.value_in\nvalues: [{FORMATS}]\ncase_sensitive: false\n'
#: Файл архива: путь в рабочей папке или на виртуальном диске с расширением архива (тул пишет архивы, не `.bashrc`).
CREATE_DEST = or_empty(all_of(*PATH_FORM, f'assert: path.ext_in\nlist: "{ARCHIVE_EXTENSIONS}"\n', PLACE))

#: Общие тулы ролей — те же деревья, что у стоковых ролей (`modules/roles/.roles/skill_author.md`).
MSG = {'target_activity_id': 'assert: activity.is_ancestor_of_caller\n', 'text': TEXT(1, 19920),
       'chunks': CHUNKS(16, 0, 2147483647), 'variants': VARIANTS(9, 205)}
PARENT = {'agents': FLAG, 'tools': FLAG}
FINISH = {'answer': TEXT(1, 92050), 'attachments': CHUNKS(16, 0, ARCHIVE_MAX, at_least=1)}

LOOK = (
    ('archive_list', {'archive_path': ARCHIVE, 'password': PASSWORD, 'recursive': FLAG}),
    ('archive_tree', {'archive_path': ARCHIVE, 'password': PASSWORD, 'max_depth': MAX_DEPTH, 'dirs_only': FLAG,
                      'recursive': FLAG}),
    ('archive_test', {'archive_path': ARCHIVE, 'password': PASSWORD}),
)
CHANGE = (
    ('archive_extract', {'archive_path': ARCHIVE_EXTRACT, 'members': MEMBERS, 'dest': EXTRACT_DEST,
                         'password': PASSWORD, 'overwrite': FLAG}),
    ('archive_create', {'files': FILES, 'paths': PATHS, 'names': NAMES, 'format': FORMAT, 'dest': CREATE_DEST,
                        'overwrite': FLAG}),
)
COMMON = (('get_alive_parent_id', PARENT), ('send_message', MSG), ('finish_task', FINISH))
#: Доп-переменные (`uses`): аргумент → другие аргументы вызова в корне проверки.
USES = {('archive_extract', 'dest'): ('archive_path',)}

#: Файл роли → права (тул, {аргумент: дерево}).
TREES = {
    'modules/archives/.roles/viewer.md': LOOK + COMMON,
    'modules/archives/.roles/operator.md': LOOK + CHANGE + COMMON,
}


def render(rights):
    out = ['tools:']
    for tool, arguments in rights:
        out += [f'  - tool: {tool}', '    arguments:']
        for name, tree in arguments.items():
            out.append(f'      {name}:')
            uses = USES.get((tool, name))
            if uses:
                out.append('        uses:')
                out += [f'          - {used}' for used in uses]
            out.append('        constraint: |')
            out.append(ind(tree, 10))
    return '\n'.join(out) + '\n'


def rebuilt(rel):
    """Текст роли с блоком `tools:` из генератора: шапка до `tools:` и всё после закрывающего `---` — как были."""
    with open(os.path.join(ROOT, rel), encoding='utf-8') as stream:
        text = stream.read()
    start = text.index('\ntools:\n') + 1
    end = text.index('\n---\n', start) + 1
    return text[:start] + render(TREES[rel]) + text[end:], text


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.split('\n', 1)[0])
    parser.add_argument('--check', action='store_true', help='only compare the roles with the generator')
    check = parser.parse_args(argv).check
    stale = []
    for rel in ROLES:
        new, old = rebuilt(rel)
        if new == old:
            continue
        stale.append(rel)
        if not check:
            with open(os.path.join(ROOT, rel), 'w', encoding='utf-8') as stream:
                stream.write(new)
    for rel in stale:
        print(('stale: ' if check else 'written: ') + rel)
    return 1 if check and stale else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
