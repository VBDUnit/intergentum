#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Охрана канона и сторож ядра: два правила репозитория, принуждаемые кодом.

1. **Канон неприкосновенен.** Файлы `docs_ru/canon/**` меняются только вердиктом архитектора. Механика —
   манифест хешей `docs_ru/canon/CANON_MANIFEST.toml`: путь → md5. `check` пересчитывает и сравнивает;
   расхождение — отказ с перечнем файлов. `seal` перезаписывает манифест, но ТОЛЬКО с `--verdict "<id>"`,
   и пишет строку в историю печатей. Так правка канона остаётся возможной, но не молчаливой: у каждой
   есть имя вердикта и дата.

   md5 — детектор случайных расхождений, тот же выбор, что у табеля модулей в `060`; это не защита от
   атакующего, и защищаться тут не от кого: репозиторий и так подписан коммитами.

2. **Ядро read-only для заходов модулей.** Сессия объявляет свою область в `docs_ru/dev/TZ/CURRENT.toml`
   (`area = "kernel" | "modules" | "tools"`), а `guard` смотрит фактический диф. Область — по маркеру
   захода, а не по имени ветки или автору коммита: ветки и авторы врут, маркер ставится по ТЗ.
   Судится КАЖДЫЙ коммит ветки (от базы до HEAD, без слияний) — областью маркера, действующего в этом
   коммите: заход из частей разных областей на одной ветке (ядро, затем модули) — это смена маркера между
   частями, и история маркера сама перечисляет части; одна область на весь диф ветки сочла бы часть ядра
   «чужой областью».

Запуск: `python tools/canon_guard.py check|seal|guard [--verdict "<id>"] [--base <ref>]`.
"""
import hashlib
import os
import subprocess
import sys
import tomllib
from collections import namedtuple
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CANON_DIR = os.path.join('docs_ru', 'canon')
MANIFEST = os.path.join(CANON_DIR, 'CANON_MANIFEST.toml')
CURRENT = os.path.join('docs_ru', 'dev', 'TZ', 'CURRENT.toml')
#: Сам манифест в себя не входит: он меняется при каждой печати по определению.
MANIFEST_NAME = 'CANON_MANIFEST.toml'
#: База сравнения дифа по умолчанию: ветка, в которую заход в итоге вливается.
DEFAULT_BASE = 'origin/main'

#: Что область захода трогать НЕ вправе. Ядро — read-only для модулей (плашка п.3); модули — для ядра;
#: линтеры — для обеих (правила канона не правятся заходом, который под них не подходит). Дамми-модули тестов
#: (`tests/_dummies/`) — испытуемые менеджера модулей, их правит и заход ядра: они лежат в `tests/`, запрет на них
#: не распространяется (исключение «кроме дамми» было недостижимо — под `modules/` их нет — и снято).
FORBIDDEN_BY_AREA = {
    'modules': (('kernel/', 'sync/', 'tools/lint/'), ()),
    'kernel': (('modules/',), ()),
    'tools': ((), ()),
}

USAGE = 'использование: python tools/canon_guard.py check|seal|guard [--verdict "<id>"] [--base <ref>]'


def _digest(data):
    """Хеш СОДЕРЖИМОГО, а не байтов на диске: переводы строк приводятся к одному виду.

    Канон — текст, и его смысл не зависит от того, чем кончается строка. Git на Windows штатно
    разворачивает файлы в CRLF, на Linux оставляет LF; хеш сырых байтов у одного и того же файла
    получается разный, и печать, сделанная на Windows, никогда не сошлась бы с проверкой в CI.
    Это не «подгонка под платформу», а определение того, что мы вообще хешируем: текст канона.
    """
    return hashlib.md5(data.replace(b'\r\n', b'\n')).hexdigest()


def scan(root=ROOT):
    """Хеши всех файлов канона: путь от корня репозитория → хеш содержимого."""
    out = {}
    base = os.path.join(root, CANON_DIR)
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if not d.startswith('.')]
        for name in sorted(filenames):
            if name == MANIFEST_NAME:
                continue
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, root).replace(os.sep, '/')
            with open(path, 'rb') as f:
                out[rel] = _digest(f.read())
    return out


def load_manifest(root=ROOT):
    """Запечатанное состояние канона; нет манифеста — пустой словарь (первая печать ещё не делалась)."""
    path = os.path.join(root, MANIFEST)
    if not os.path.exists(path):
        return {}, []
    with open(path, 'rb') as f:
        data = tomllib.load(f)
    return dict(data.get('files', {})), list(data.get('history', []))


def compare(sealed, actual):
    """Три списка: изменённые, добавленные без печати, исчезнувшие. Порядок — стабильный."""
    changed = sorted(p for p in sealed if p in actual and sealed[p] != actual[p])
    added = sorted(p for p in actual if p not in sealed)
    removed = sorted(p for p in sealed if p not in actual)
    return changed, added, removed


def _toml_string(value):
    return '"' + str(value).replace('\\', '\\\\').replace('"', '\\"') + '"'


def _license_lines(root=ROOT):
    """Две строки заголовка лицензии — из того же конфига, что у фиксера: источник правды один.

    Манифест печатается кодом, и печатать его без заголовка значит оставлять после каждой печати
    невидимый долг: нулевой слой прогона требует заголовок у каждого файла кода.
    """
    with open(os.path.join(root, 'tools', 'license_header.toml'), 'rb') as f:
        conf = tomllib.load(f)
    return [f'# SPDX-License-Identifier: {conf["license"]}',
            f'# Copyright (c) {conf.get("year", 2026)} {conf["author"]}']


def write_manifest(actual, history, root=ROOT):
    """Перезаписать манифест: файлы и история печатей. Пишется только из `seal`."""
    lines = _license_lines(root) + [
        '# Манифест канона (печатается `tools/canon_guard.py seal --verdict "<id>"`; руками не править).',
        '# Расхождение хеша — отказ прогона: канон меняется вердиктом архитектора, а не по дороге.', '',
        '[files]',
    ]
    lines += [f'{_toml_string(path)} = {_toml_string(digest)}' for path, digest in sorted(actual.items())]
    for entry in history:
        lines += ['', '[[history]]',
                  f'date = {_toml_string(entry["date"])}',
                  f'verdict = {_toml_string(entry["verdict"])}',
                  f'files = {int(entry["files"])}']
    path = os.path.join(root, MANIFEST)
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    return path


#: Коммит ветки, как его видит сторож: область и ТЗ — из маркера В ЭТОМ коммите, пути — изменённые им.
CommitChange = namedtuple('CommitChange', 'sha area tz paths')
#: Нарушение: путь чужой области, либо `path=None` — коммит без маркера или с неизвестной областью.
Violation = namedtuple('Violation', 'sha area tz path')


def marker_from_text(data):
    """Область и ТЗ из байтов маркера (с диска или из коммита); `None` — маркера нет, область не объявлена."""
    if data is None:
        return None, None
    session = tomllib.loads(data.decode('utf-8')).get('session', {})
    return session.get('area'), session.get('tz')


def current_area(root=ROOT):
    """Область текущего захода из маркера `CURRENT.toml`; нет маркера — область не объявлена."""
    path = os.path.join(root, CURRENT)
    if not os.path.exists(path):
        return None, None
    with open(path, 'rb') as f:
        return marker_from_text(f.read())


def forbidden_changes(area, paths):
    """Какие из изменённых путей область захода трогать не вправе. Чистая функция — её и тестируем."""
    if area not in FORBIDDEN_BY_AREA:
        return []
    forbidden, exceptions = FORBIDDEN_BY_AREA[area]
    out = []
    for path in sorted(paths):
        if not path.startswith(forbidden):
            continue
        if exceptions and path.startswith(exceptions):
            continue
        out.append(path)
    return out


def commit_violations(commits):
    """Нарушения по коммитам: каждый судится своей областью. Чистая функция — её и тестируем."""
    out = []
    for commit in commits:
        if commit.area not in FORBIDDEN_BY_AREA:
            out.append(Violation(commit.sha, commit.area, commit.tz, None))
            continue
        out.extend(Violation(commit.sha, commit.area, commit.tz, path)
                   for path in forbidden_changes(commit.area, commit.paths))
    return out


def _git(root, *args):
    """Вывод git байтами; `None` — команда не удалась (нет ревизии, нет git)."""
    try:
        result = subprocess.run(['git', *args], cwd=root, capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def branch_commits(base=DEFAULT_BASE, root=ROOT):
    """Коммиты ветки от базы до HEAD (старые первыми, без слияний) с маркером каждого и его путями.
    `None` — базу определить не удалось (честно, не ноль)."""
    listing = _git(root, 'rev-list', '--reverse', '--no-merges', f'{base}..HEAD')
    if listing is None:
        return None
    marker = CURRENT.replace(os.sep, '/')
    commits = []
    for sha in listing.decode('ascii').split():
        paths = _git(root, 'diff-tree', '--no-commit-id', '--name-only', '-r', sha)
        if paths is None:
            return None
        area, tz = marker_from_text(_git(root, 'show', f'{sha}:{marker}'))
        commits.append(CommitChange(sha, area, tz, tuple(line for line in paths.decode('utf-8').splitlines()
                                                         if line.strip())))
    return commits


def cmd_check(root=ROOT):
    sealed, _ = load_manifest(root)
    actual = scan(root)
    if not sealed:
        print('[ОТКАЗ] манифест канона не запечатан: python tools/canon_guard.py seal --verdict "<id>"')
        return 1
    changed, added, removed = compare(sealed, actual)
    for title, paths in (('изменён без вердикта', changed), ('добавлен без печати', added),
                         ('исчез из репозитория', removed)):
        for path in paths:
            print(f'[ОТКАЗ] канон {title}: {path}')
    if changed or added or removed:
        print(f'канон: расхождений {len(changed) + len(added) + len(removed)} из {len(sealed)} файлов; '
              f'правка канона — вердиктом архитектора, затем seal --verdict')
        return 1
    print(f'канон: {len(sealed)} файлов, все совпадают с печатью')
    return 0


def cmd_seal(verdict, root=ROOT):
    if not verdict:
        print('[ОТКАЗ] seal без вердикта не бывает: правка канона существует только вместе с его id')
        print('   пример: python tools/canon_guard.py seal --verdict "v26.53-me: initial seal"')
        return 2
    actual = scan(root)
    _, history = load_manifest(root)
    history.append({'date': date.today().isoformat(), 'verdict': verdict, 'files': len(actual)})
    path = write_manifest(actual, history, root)
    print(f'канон запечатан: {len(actual)} файлов, вердикт «{verdict}» -> {os.path.relpath(path, root)}')
    return 0


#: Разделитель частей в перечне областей. Только ASCII: строка печатается в консоль кодировки оператора
#: (Windows — `cp1251`), и печатается именно тогда, когда ветка чиста, — умереть на рамочном знаке там, где
#: сторожа не к чему придраться, значит валить ступень прогона тестов ложной причиной.
AREA_SEPARATOR = ' -> '


def parts_summary(commits):
    """Части ветки по маркерам: «kernel (1) -> modules (1)»; нет коммитов — «коммитов нет»."""
    parts = []
    for commit in commits:
        if not parts or parts[-1][0] != commit.area:
            parts.append([commit.area, 0])
        parts[-1][1] += 1
    return AREA_SEPARATOR.join(f'{name} ({count})' for name, count in parts) or 'коммитов нет'


def cmd_guard(base=None, root=ROOT):
    area, tz = current_area(root)
    base = base or DEFAULT_BASE
    if area is None:
        print(f'[ОТКАЗ] нет маркера захода {CURRENT}: область сессии не объявлена, сторожить нечего')
        return 1
    if area not in FORBIDDEN_BY_AREA:
        print(f'[ОТКАЗ] неизвестная область захода «{area}»; допустимые: {", ".join(FORBIDDEN_BY_AREA)}')
        return 1
    commits = branch_commits(base, root)
    if commits is None:
        print(f'сторож: базу «{base}» сравнить не удалось (нет ветки или git недоступен) — диф не проверен')
        return 0
    bad = commit_violations(commits)
    for v in bad:
        if v.path is None:
            print(f'[ОТКАЗ] коммит {v.sha[:7]}: область «{v.area}» в маркере не объявлена или неизвестна; '
                  f'допустимые: {", ".join(FORBIDDEN_BY_AREA)}')
        else:
            print(f'[ОТКАЗ] коммит {v.sha[:7]}: заход области «{v.area}» ({v.tz}) меняет чужую область: {v.path}')
    if bad:
        return 1
    print(f'сторож: коммитов от «{base}» — {len(commits)}, части по маркеру: {parts_summary(commits)}; '
          f'чужих областей не тронуто; текущий заход — «{area}» ({tz})')
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ('-h', '--help'):
        print(USAGE)
        return 0 if argv else 2
    command = argv.pop(0)
    verdict, base = None, None
    while argv:
        flag = argv.pop(0)
        if flag == '--verdict' and argv:
            verdict = argv.pop(0)
        elif flag == '--base' and argv:
            base = argv.pop(0)
        else:
            print('неизвестный аргумент:', flag)
            print(USAGE)
            return 2
    if command == 'check':
        return cmd_check()
    if command == 'seal':
        return cmd_seal(verdict)
    if command == 'guard':
        return cmd_guard(base)
    print('неизвестная команда:', command)
    print(USAGE)
    return 2


if __name__ == '__main__':
    sys.exit(main())
