#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Рассказы модулей о себе для GUI в одном файле: `python tools/gui_stories.py collect|scatter [...]`.

Рассказ модуля о себе живёт в самом модуле (арх gui, справочный блок «Папка `.gui`», v26.69): `.gui/about.toml` —
`title` и `summary` на обязательных языках, `.gui/subtitles/<имя>.toml` — фразы `[[line]]` для субтитров режиссёра
GUI. Модулей много, и править их по одному неудобно; инструмент собирает рассказы всех модулей в один Markdown и
раскладывает правленый Markdown обратно. Только явным вызовом: в реестры и прогон тестов не встроен — источник истины
остаётся в модулях, файл-сводка — рабочая копия на время правки.

Команды:
  collect [--out <путь>]               собрать `modules/*/.gui/about.toml` и `subtitles/*.toml` в Markdown
                                       (по умолчанию `docs_ru/dev/GUI_STORIES.md`); модуль без рассказа — пустая
                                       заготовка, её можно заполнить;
  scatter [--in <путь>] [--dry-run] [--prune]
                                       разложить Markdown по модулям: пишутся только изменившиеся файлы; пустой
                                       рассказ не пишется; `--prune` — удалить файлы, которых в Markdown больше нет
                                       (`about.toml` с пустыми полями, исчезнувший раздел субтитров).

Формат Markdown (его же пишет `collect`):

    ## <модуль>
    ### about
    - title.ru: Модуль работы с файлами
    - title.en: Files
    - summary.ru: Одна-три фразы: что модуль делает.
    - summary.en: One to three sentences: what the module does.
    ### subtitles: <имя файла без .toml>
    1. ru: Фраза до ~100 знаков, законченная мысль.
       en: A phrase of up to ~100 characters, a complete thought.

Языки — `ru` и `en`, оба обязательны у каждой фразы и у каждого непустого поля `about` (иначе отказ с номером строки).
Фраза длиннее 100 знаков — предупреждение, не отказ (в каноне «до ~100»)."""
import argparse
import os
import re
import sys
import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODULES_DIR = 'modules'
GUI_DIR = '.gui'
ABOUT_FILE = 'about.toml'
SUBTITLES_DIR = 'subtitles'
DEFAULT_MD = os.path.join('docs_ru', 'dev', 'GUI_STORIES.md')
LANGUAGES = ('ru', 'en')
ABOUT_FIELDS = ('title', 'summary')
LINE_LIMIT = 100
HEADER_CONFIG = os.path.join('tools', 'license_header.toml')

_MODULE = re.compile(r'^## (\S+)\s*$')
_ABOUT = re.compile(r'^### about\s*$')
_SUBTITLES = re.compile(r'^### subtitles:\s*(\S+)\s*$')
_FIELD = re.compile(r'^- (title|summary)\.(ru|en):(.*)$')
_LINE_FIRST = re.compile(r'^\d+\.\s+(ru|en):(.*)$')
_LINE_NEXT = re.compile(r'^\s+(ru|en):(.*)$')
_SUBTITLE_NAME = re.compile(r'^[A-Za-z0-9_\-]+$')


class StoriesError(Exception):
    """Отказ инструмента: что не так и где."""


# --- модель ---

def _empty_about():
    return {field: {language: '' for language in LANGUAGES} for field in ABOUT_FIELDS}


def _about_empty(about):
    return all(not about[field][language] for field in ABOUT_FIELDS for language in LANGUAGES)


def _modules(root):
    """Папки модулей (с `main.py`) по имени."""
    folder = os.path.join(root, MODULES_DIR)
    return sorted(name for name in os.listdir(folder)
                  if not name.startswith('.') and os.path.isfile(os.path.join(folder, name, 'main.py')))


def _gui(root, module):
    return os.path.join(root, MODULES_DIR, module, GUI_DIR)


def _read_toml(path):
    with open(path, 'rb') as handle:
        return tomllib.load(handle)


def _text(value, language, where):
    """Текст поля на языке: строка — одна на все языки, таблица — по языкам."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        text = value.get(language, '')
        if not isinstance(text, str):
            raise StoriesError(f'{where}: {language} — не строка')
        return text
    raise StoriesError(f'{where}: ожидается строка или таблица языков')


def read_module(root, module):
    """Рассказ модуля из его `.gui`: `(about, {имя субтитров: [{ru, en}, …]})`."""
    gui = _gui(root, module)
    about = _empty_about()
    path = os.path.join(gui, ABOUT_FILE)
    if os.path.isfile(path):
        data = _read_toml(path)
        for field in ABOUT_FIELDS:
            if field in data:
                for language in LANGUAGES:
                    about[field][language] = _text(data[field], language, f'{path}: {field}')
    subtitles = {}
    folder = os.path.join(gui, SUBTITLES_DIR)
    if os.path.isdir(folder):
        for name in sorted(os.listdir(folder)):
            if not name.endswith('.toml'):
                continue
            file_path = os.path.join(folder, name)
            lines = []
            for index, line in enumerate(_read_toml(file_path).get('line', ()), 1):
                if not isinstance(line, dict):
                    raise StoriesError(f'{file_path}: [[line]] №{index} — не таблица')
                lines.append({language: _text(line.get(language, ''), language, f'{file_path}: [[line]] №{index}')
                              for language in LANGUAGES})
            subtitles[name[:-len('.toml')]] = lines
    return about, subtitles


# --- Markdown ---

def _one_line(text):
    return ' '.join(text.split())


def render_markdown(stories, header):
    out = list(header)
    out += ['# Рассказы модулей о себе (GUI)', '',
            'Сводка `.gui/about.toml` и `.gui/subtitles/*.toml` всех модулей — рабочая копия для правки в одном месте. '
            'Источник истины — файлы в модулях: собрать — `python tools/gui_stories.py collect`, разложить правку '
            'обратно — `python tools/gui_stories.py scatter` (сначала можно `--dry-run`). Языки — `ru` и `en`, оба '
            'обязательны; фраза субтитров — до ~100 знаков, законченная мысль, спокойным языком; только то, что верно '
            'для системы с этим модулем, не реклама и не инструкция (арх gui, «Папка `.gui`»). Новый файл субтитров — '
            'новый раздел `### subtitles: <имя>`.', '']
    for module, (about, subtitles) in stories.items():
        out += [f'## {module}', '', '### about']
        for field in ABOUT_FIELDS:
            for language in LANGUAGES:
                out.append(f'- {field}.{language}: {_one_line(about[field][language])}'.rstrip())
        out.append('')
        for name, lines in (subtitles or {'main': []}).items():
            out.append(f'### subtitles: {name}')
            for number, line in enumerate(lines, 1):
                out.append(f'{number}. ru: {_one_line(line["ru"])}'.rstrip())
                out.append(f'   en: {_one_line(line["en"])}'.rstrip())
            out.append('')
    return '\n'.join(out).rstrip('\n') + '\n'


def parse_markdown(text):
    """Markdown → `{модуль: (about, {имя: [{ru, en}, …]})}`; ошибки — с номером строки."""
    stories = {}
    module = None
    section = None
    pending = None              # фраза, у которой ещё нет второго языка: (номер строки, словарь)
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.rstrip()
        match = _MODULE.match(line)
        if match:
            _close(pending)
            pending = None
            module = match.group(1)
            if module in stories:
                raise StoriesError(f'строка {number}: модуль «{module}» уже был')
            stories[module] = (_empty_about(), {})
            section = None
            continue
        if module is None or not line.strip():
            continue                # шапка до первого модуля и пустые строки
        if _ABOUT.match(line):
            _close(pending)
            pending, section = None, 'about'
            continue
        match = _SUBTITLES.match(line)
        if match:
            _close(pending)
            pending = None
            name = match.group(1)
            if not _SUBTITLE_NAME.match(name):
                raise StoriesError(f'строка {number}: имя субтитров «{name}» — латиница, цифры, «_», «-»')
            if name in stories[module][1]:
                raise StoriesError(f'строка {number}: субтитры «{name}» у «{module}» уже были')
            stories[module][1][name] = []
            section = name
            continue
        if section == 'about':
            match = _FIELD.match(line)
            if not match:
                raise StoriesError(f'строка {number}: в разделе about ожидается «- title.ru: …» и т.п., а не {line!r}')
            stories[module][0][match.group(1)][match.group(2)] = match.group(3).strip()
            continue
        if section is not None:
            match = _LINE_FIRST.match(line)
            if match:
                _close(pending)
                pending = (number, {match.group(1): match.group(2).strip()})
                stories[module][1][section].append(pending[1])
                continue
            match = _LINE_NEXT.match(line)
            if match and pending is not None:
                language = match.group(1)
                if language in pending[1]:
                    raise StoriesError(f'строка {number}: у фразы {language} уже есть')
                pending[1][language] = match.group(2).strip()
                continue
        raise StoriesError(f'строка {number}: не понял {line!r}')
    _close(pending)
    return stories


def _close(pending):
    if pending is None:
        return
    number, phrase = pending
    for language in LANGUAGES:
        if not phrase.get(language):
            raise StoriesError(f'строка {number}: у фразы нет текста «{language}»')


# --- TOML модулей ---

def _toml_string(text):
    out = ['"']
    for char in text:
        if char == '"':
            out.append('\\"')
        elif char == '\\':
            out.append('\\\\')
        elif char == '\n':
            out.append('\\n')
        elif char == '\t':
            out.append('\\t')
        elif ord(char) < 32 or char == '\x7f':
            out.append(f'\\u{ord(char):04x}')
        else:
            out.append(char)
    out.append('"')
    return ''.join(out)


def _languages_table(values):
    return '{ ' + ', '.join(f'{language} = {_toml_string(values[language])}' for language in LANGUAGES) + ' }'


def render_about(about, header):
    lines = list(header) + ['# Рассказ модуля о себе для GUI (арх gui, «Папка `.gui`»); правка в одном месте — '
                            '`python tools/gui_stories.py`.']
    for field in ABOUT_FIELDS:
        lines.append(f'{field} = {_languages_table(about[field])}')
    return '\n'.join(lines) + '\n'


def render_subtitles(lines_of_phrases, header):
    lines = list(header) + ['# Фразы о модуле для субтитров режиссёра GUI (арх gui, «Папка `.gui`»); правка в одном '
                            'месте — `python tools/gui_stories.py`.']
    for phrase in lines_of_phrases:
        lines += ['', '[[line]]'] + [f'{language} = {_toml_string(phrase[language])}' for language in LANGUAGES]
    return '\n'.join(lines) + '\n'


def _check(module, about, subtitles, warnings):
    if not _about_empty(about):
        for field in ABOUT_FIELDS:
            for language in LANGUAGES:
                if not about[field][language]:
                    raise StoriesError(f'{module}: about.{field}.{language} пусто, а рассказ не пустой')
    for name, phrases in subtitles.items():
        for index, phrase in enumerate(phrases, 1):
            for language in LANGUAGES:
                if len(phrase[language]) > LINE_LIMIT:
                    warnings.append(f'{module}: subtitles/{name} №{index} {language} — {len(phrase[language])} знаков '
                                    f'(больше {LINE_LIMIT})')


# --- команды ---

def _headers(root):
    config = _read_toml(os.path.join(root, HEADER_CONFIG))
    copyright_line = f'Copyright (c) {config["year"]} {config["author"]}'
    toml = (f'# SPDX-License-Identifier: {config["license"]}', f'# {copyright_line}')
    markdown = (f'<!-- SPDX-License-Identifier: {config["license_docs"]} -->', f'<!-- {copyright_line} -->')
    return toml, markdown


def collect(root=ROOT, out=DEFAULT_MD):
    _toml_header, md_header = _headers(root)
    stories = {module: read_module(root, module) for module in _modules(root)}
    path = os.path.join(root, out)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='\n') as handle:
        handle.write(render_markdown(stories, md_header))
    filled = sum(1 for about, subtitles in stories.values()
                 if not _about_empty(about) or any(subtitles.values()))
    return path, len(stories), filled


def _write_if_changed(path, text, dry_run, changes):
    old = None
    if os.path.isfile(path):
        with open(path, encoding='utf-8') as handle:
            old = handle.read()
    if old == text:
        return
    changes.append(('создать' if old is None else 'обновить', path))
    if not dry_run:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8', newline='\n') as handle:
            handle.write(text)


def _remove(path, dry_run, changes):
    changes.append(('удалить', path))
    if not dry_run:
        os.remove(path)


def scatter(root=ROOT, source=DEFAULT_MD, dry_run=False, prune=False):
    """Разложить Markdown по модулям → `(изменения, предупреждения, оставленные без --prune)`."""
    toml_header, _md_header = _headers(root)
    with open(os.path.join(root, source), encoding='utf-8') as handle:
        stories = parse_markdown(handle.read())
    known = set(_modules(root))
    unknown = sorted(set(stories) - known)
    if unknown:
        raise StoriesError(f'в Markdown модули, которых нет в {MODULES_DIR}/: {", ".join(unknown)}')
    warnings, changes, kept = [], [], []
    for module, (about, subtitles) in stories.items():
        _check(module, about, subtitles, warnings)
    for module, (about, subtitles) in stories.items():
        gui = _gui(root, module)
        about_path = os.path.join(gui, ABOUT_FILE)
        if not _about_empty(about):
            _write_if_changed(about_path, render_about(about, toml_header), dry_run, changes)
        elif os.path.isfile(about_path):
            (_remove(about_path, dry_run, changes) if prune else kept.append(about_path))
        folder = os.path.join(gui, SUBTITLES_DIR)
        for name, phrases in subtitles.items():
            path = os.path.join(folder, name + '.toml')
            if phrases:
                _write_if_changed(path, render_subtitles(phrases, toml_header), dry_run, changes)
            elif os.path.isfile(path):
                (_remove(path, dry_run, changes) if prune else kept.append(path))
        if os.path.isdir(folder):
            for file_name in sorted(os.listdir(folder)):
                if file_name.endswith('.toml') and file_name[:-len('.toml')] not in subtitles:
                    path = os.path.join(folder, file_name)
                    (_remove(path, dry_run, changes) if prune else kept.append(path))
    return changes, warnings, kept


def _relative(path, root):
    return os.path.relpath(path, root)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Рассказы модулей о себе для GUI: собрать в один Markdown и '
                                                 'разложить обратно.')
    commands = parser.add_subparsers(dest='command', required=True)
    collect_parser = commands.add_parser('collect', help='собрать рассказы всех модулей в Markdown')
    collect_parser.add_argument('--out', default=DEFAULT_MD, help=f'путь от корня репозитория (по умолчанию {DEFAULT_MD})')
    scatter_parser = commands.add_parser('scatter', help='разложить Markdown по модулям')
    scatter_parser.add_argument('--in', dest='source', default=DEFAULT_MD, help=f'путь от корня (по умолчанию {DEFAULT_MD})')
    scatter_parser.add_argument('--dry-run', action='store_true', help='только показать, что изменится')
    scatter_parser.add_argument('--prune', action='store_true', help='удалить файлы, которых в Markdown больше нет')
    args = parser.parse_args(argv)
    try:
        if args.command == 'collect':
            path, total, filled = collect(ROOT, args.out)
            print(f'собрано: {_relative(path, ROOT)} — модулей {total}, с рассказом {filled}')
            return 0
        changes, warnings, kept = scatter(ROOT, args.source, args.dry_run, args.prune)
    except (StoriesError, OSError, tomllib.TOMLDecodeError) as error:
        print(f'[ОТКАЗ] {error}', file=sys.stderr)
        return 1
    for action, path in changes:
        print(f'{"(проба) " if args.dry_run else ""}{action}: {_relative(path, ROOT)}')
    for path in kept:
        print(f'оставлен (в Markdown его нет; удалить — --prune): {_relative(path, ROOT)}')
    for warning in warnings:
        print(f'[предупреждение] {warning}')
    if not changes:
        print('изменений нет')
    return 0


if __name__ == '__main__':
    sys.exit(main())
