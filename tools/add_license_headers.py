#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Заголовки лицензии во всём репозитории. Запуск без параметров делает всё как надо:
    python tools/add_license_headers.py            — обойти репозиторий рекурсивно и привести заголовки к конфигу
    python tools/add_license_headers.py --check    — только отчёт, ничего не менять (код 1, если есть что менять)

Конфиг — tools/license_header.toml: author, year, license (код), license_docs (документы .md).
Код с блочными комментариями (.css — `/* … */`, .html — `<!-- … -->`) — та же лицензия кода; .html — после строки
`<!doctype …>`, если она первая.
Логика на файл:
  1. Нет SPDX-заголовка -> вставить две строки: код — после shebang/кодировочной строки; .md — после YAML-frontmatter
     (блок между первой строкой `---` и следующей `---`; так frontmatter навыков остаётся первым — Claude Code его читает).
  2. Есть и совпадает с конфигом -> ничего (идемпотентно).
  3. Есть и отличается (автор/год/лицензия) -> заменить ТОЛЬКО эти две строки; остальное байт в байт.
Заголовок = две соседние строки-комментария SPDX + Copyright в первых 25 строках (для .md — html-комментарии).
Запись — во временный файл + атомарное переименование; кодировка и переводы строк сохраняются; результат, не
отличающийся от исходного, не пишется. Не UTF-8 — пропуск с сообщением.
Обходятся все папки репозитория, кроме скрытых (на точку; исключения — .claude, .github и служебные подпапки модулей
`modules/<модуль>/.<имя>/`: `.safe_shell`, `.facades`, `.gui`, `.roles`, `.skills` … — это наш код и тексты), .git,
__pycache__, node_modules и путей из tools/license_exclude.txt (glob-шаблоны относительно корня: LICENSE, NOTICE,
CITATION.cff, либы с иной лицензией). В `modules/<модуль>/lib/` обходятся только свои библиотеки (папка с паспортом
`LIB.toml`, признак — tools/own_libs.py); чужие не трогаются (решение владельца 27.10).
Роли (`modules/<модуль>/.roles/*.md`) и навыки агентов (`modules/<модуль>/.skills/<навык>/SKILL.md`): заголовок —
YAML-комментарием `#` внутри шапки, сразу за первой `---`: всё, что ниже шапки, уходит агенту в ленту (проза роли, тело
навыка по `load_skill`), и заголовок лицензии там не печатается (решение владельца 27.10). Заголовок html-комментарием
под шапкой у такого файла переносится в шапку.
"""
import os, sys, fnmatch, tomllib, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from tools.own_libs import is_own_library_dir  # noqa: E402
CODE = {'.py': '#', '.sh': '#', '.toml': '#', '.js': '//', '.mjs': '//', '.ts': '//', '.rs': '//', '.c': '//', '.h': '//',
        '.cpp': '//'}
#: Код с блочными комментариями: расширение → (начало, конец) комментария одной строки заголовка.
BLOCK = {'.css': ('/*', ' */'), '.html': ('<!--', ' -->')}
DOCS = {'.md'}
ROLE = 'role'               # роль, навык агента: документ (лицензия документов), заголовок — YAML-комментарием в шапке
SKIP_DIRS = {'.git', '__pycache__', 'node_modules'}
KEEP_HIDDEN = {'.claude', '.github'}   # скрытые каталоги корня, которые обходятся

def load_conf():
    with open(os.path.join(ROOT, 'tools', 'license_header.toml'), 'rb') as f:
        c = tomllib.load(f)
    return c['author'], str(c.get('year', 2026)), c['license'], c.get('license_docs', c['license'])

def load_excludes():
    p = os.path.join(ROOT, 'tools', 'license_exclude.txt')
    if not os.path.exists(p):
        return []
    with open(p, encoding='utf-8') as f:
        return [l.strip() for l in f if l.strip() and not l.startswith('#')]

def _walk_into(dirpath, name):
    """Идти ли в подпапку `name` папки `dirpath`."""
    if name in SKIP_DIRS:
        return False
    parts = os.path.relpath(os.path.join(dirpath, name), ROOT).replace(os.sep, '/').split('/')
    if name.startswith('.'):
        return name in KEEP_HIDDEN or (len(parts) == 3 and parts[0] == 'modules')   # служебная подпапка модуля
    if len(parts) == 4 and parts[0] == 'modules' and parts[2] == 'lib':
        return is_own_library_dir(os.path.join(dirpath, name))                       # чужую либу не трогаем
    return True

def is_role(rel):
    """Документ, тело которого уходит агенту в ленту: роль модуля или `SKILL.md` навыка модуля."""
    parts = rel.split('/')
    if len(parts) == 4 and parts[0] == 'modules' and parts[2] == '.roles' and rel.endswith('.md'):
        return True
    return len(parts) == 5 and parts[0] == 'modules' and parts[2] == '.skills' and parts[4] == 'SKILL.md'

def wanted_files(excludes):
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if _walk_into(dirpath, d)]
        for fn in filenames:
            ext = os.path.splitext(fn)[1]
            if ext not in CODE and ext not in BLOCK and ext not in DOCS:
                continue
            path = os.path.join(dirpath, fn)
            rel = os.path.relpath(path, ROOT).replace(os.sep, '/')
            if any(fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(os.path.basename(rel), pat) for pat in excludes):
                continue
            yield path, rel, (ROLE if is_role(rel) else ext)

def header_lines(ext, license_id, author, year, nl):
    if ext == ROLE:
        return [f"# SPDX-License-Identifier: {license_id}{nl}", f"# Copyright (c) {year} {author}{nl}"]
    if ext in DOCS:
        return [f"<!-- SPDX-License-Identifier: {license_id} -->{nl}", f"<!-- Copyright (c) {year} {author} -->{nl}"]
    if ext in BLOCK:
        a, b = BLOCK[ext]
        return [f"{a} SPDX-License-Identifier: {license_id}{b}{nl}", f"{a} Copyright (c) {year} {author}{b}{nl}"]
    c = CODE[ext]
    return [f"{c} SPDX-License-Identifier: {license_id}{nl}", f"{c} Copyright (c) {year} {author}{nl}"]

def is_comment(line, ext):
    s = line.lstrip()
    if ext == ROLE:
        return s.startswith('#')
    if ext in DOCS:
        return s.startswith('<!--')
    return s.startswith(BLOCK[ext][0]) if ext in BLOCK else s.startswith(CODE[ext])

def find_header(lines, ext):
    for i, l in enumerate(lines[:25]):
        if is_comment(l, ext) and 'SPDX-License-Identifier' in l and i + 1 < len(lines):
            if is_comment(lines[i + 1], ext) and 'Copyright' in lines[i + 1]:
                return i
    return None

def insert_at(lines, ext):
    if ext == ROLE:
        return 1 if lines and lines[0].strip() == '---' else 0
    if ext in DOCS:
        if lines and lines[0].strip() == '---':
            for j in range(1, len(lines)):
                if lines[j].strip() == '---':
                    return j + 1
        return 0
    if ext == '.html':
        return 1 if lines and lines[0].lstrip().lower().startswith('<!doctype') else 0
    i = 0
    while i < len(lines) and i < 2 and (lines[i].startswith('#!') or ('coding' in lines[i] and lines[i].lstrip().startswith('#'))):
        i += 1
    return i

def process(text, ext, conf):
    author, year, lic_code, lic_docs = conf
    nl = '\r\n' if '\r\n' in text else '\n'
    lines = text.splitlines(keepends=True)
    want = header_lines(ext, lic_docs if ext in DOCS or ext == ROLE else lic_code, author, year, nl)
    moved = False
    if ext == ROLE:
        old = find_header(lines, '.md')
        if old is not None:                       # html-заголовок под шапкой ушёл бы агенту в ленту — в шапку
            del lines[old:old + 2]
            if old < len(lines) and old > 0 and not lines[old].strip() and not lines[old - 1].strip():
                del lines[old]
            moved = True
    i = find_header(lines, ext)
    if i is None:
        p = insert_at(lines, ext)
        return ''.join(lines[:p] + want + lines[p:]), 'added'
    if [x.rstrip('\r\n') for x in lines[i:i + 2]] == [x.rstrip('\r\n') for x in want]:
        return (''.join(lines), 'updated') if moved else (None, 'ok')
    return ''.join(lines[:i] + want + lines[i + 2:]), 'updated'

def atomic_write(path, text):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix='.lic_', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='') as f:
            f.write(text)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise

def main():
    check = '--check' in sys.argv
    conf = load_conf(); excludes = load_excludes(); changes = []
    for path, rel, ext in wanted_files(excludes):
        try:
            with open(path, encoding='utf-8', newline='') as f:
                text = f.read()
        except UnicodeDecodeError:
            print('[skip: не UTF-8] ' + rel); continue
        new, action = process(text, ext, conf)
        if new is None:
            continue
        changes.append((rel, action))
        if not check:
            atomic_write(path, new)
    for rel, action in changes:
        print(f"[{('would-' if check else '') + action}] {rel}")
    print(f"{len(changes)} файлов " + ('требуют изменения' if check else 'изменено'))
    return 1 if (check and changes) else 0

if __name__ == '__main__':
    sys.exit(main())
