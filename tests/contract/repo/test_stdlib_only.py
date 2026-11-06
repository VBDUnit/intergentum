# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейт канона: в репозитории нет сторонних зависимостей — ни в коде, ни в dev-контуре.

Источник: плашка дисциплины п.5 («только stdlib — своё, не чужое»; «pip install» не существует),
`reglament_dev_00_general` §3, `architecture_stack_overview` («ТОЛЬКО stdlib и НАШИ либы»),
§13.7 (доктрина распространяется на тесты: клонировавший репозиторий запускает тесты, ничего не ставя).

Вердикт архитектора (сессия фазы 0, заход 01): ноль зависимостей — ключевая фича системы, а не цель
«по возможности». Ни одного пакета: ни в ядре, ни в модулях, ни в dev-контуре. Либы для изображений,
звука, видео, 3D, документов, архивов и FAT32 написаны с нуля на stdlib специально под эту систему —
на них всё и строится.

Проверка по AST, а не по тексту: `from asyncio import Lock as L` регуляркой не ловится, а комментарий
со словом `import` — ловится (навык `linters` §1, догма 4). Это гейт состояния репозитория; полный
набор правил импортов по областям — линтер 5.2 следующего захода фазы 0.
"""
import ast
import os
import sys
import tomllib
import unittest

from tests._support import world
from tests.base import ROOT, FmaosTestCase
from tools.lint.core import FIXTURES_PREFIX
from tools.lint.rules_imports import WORKER_MODULES, in_service_folder

#: Области кода репозитория (`CLAUDE.md`, «Где что лежит»).
CODE_AREAS = ('sync', 'kernel', 'modules', 'tools', 'tests', 'launch')
#: Пакеты самого репозитория: импорт из них — не сторонний.
REPO_PACKAGES = frozenset(CODE_AREAS)
#: Копии наших пакетов, которые модуль собирает из репозитория при упаковке под другим именем: код внешней среды рядом
#: с копией импортирует её по этому имени. Имя → файл, где упаковщик его объявляет (гейт проверяет, что объявляет, —
#: исключение не переживёт переименования). `serialization078` — базовый слой 078 ядра (`kernel/serialization`) в
#: читалке записи модуля записи и перемотки (`pack.SERIALIZATION_PACKAGE`).
PACKED_COPIES = {'serialization078': 'modules/recorder/pack.py'}
#: Файлы менеджеров пакетов и лок-файлы: их существование означало бы, что зависимости появились.
#: Вердикт архитектора (сессия фазы 0, заход 01): у системы РОВНО НОЛЬ зависимостей — ни рантайм, ни
#: dev; `pip` не существует; лок-файлу нечего фиксировать, поэтому его нет. Строки про лок-файл и
#: `uv sync` в `architecture_stack_overview` — привычка, подлежат снятию рукой архитектора.
FORBIDDEN_FILES = (
    'requirements.txt', 'requirements-dev.txt', 'Pipfile', 'Pipfile.lock',
    'poetry.lock', 'uv.lock', 'pdm.lock', 'setup.py', 'setup.cfg',
)
#: Сторонние раннеры и плагины, которых в dev-контуре не существует (§13.7).
FORBIDDEN_NAMES = ('pytest', 'nose', 'hypothesis', 'mock', 'ruff', 'flake8', 'black')


def _python_files():
    for area in CODE_AREAS:
        area_dir = os.path.join(ROOT, area)
        for dirpath, dirnames, filenames in world.walk(area_dir):
            dirnames[:] = [d for d in dirnames if d != '__pycache__']
            for name in filenames:
                if not name.endswith('.py'):
                    continue
                path = os.path.join(dirpath, name)
                rel = os.path.relpath(path, ROOT).replace(os.sep, '/')
                # Фикстуры правил линтера (`tests/lint/<id>/bad.py`) — намеренно грязные ДАННЫЕ тестов:
                # сторонний импорт там и есть предмет проверки. Одна и та же граница, что и у линтера.
                if rel.startswith(FIXTURES_PREFIX):
                    continue
                yield path, rel


def _own_external_names():
    """Имена собственных модулей либ модулей и кода внешней среды (`modules/<модуль>/lib/**`,
    `modules/<модуль>/**/external_environment/**`): процесс внешней среды кладёт их папки в `sys.path` и импортирует
    по голому имени (`import milieu_fs`, `from fs_rules import …`). Это файлы репозитория, не сторонние пакеты."""
    names = set()
    for path, rel in _python_files():
        parts = rel.split('/')
        if parts[0] != 'modules' or not (parts[2:3] == ['lib'] or 'external_environment' in parts[:-1]):
            continue
        names.add(parts[-1][:-3])
        if parts[2] == 'lib' and len(parts) >= 5:
            names.add(parts[3])                 # пакет либы целиком
    names.discard('__init__')
    for name, declared_in in PACKED_COPIES.items():
        if f"'{name}'" in world.read_text(os.path.join(ROOT, declared_in)):
            names.add(name)
    return names


def _imported_roots(tree):
    """Корневые имена всех импортов файла; относительные импорты — свои по определению."""
    roots = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots += [alias.name.split('.')[0] for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                continue
            roots.append((node.module or '').split('.')[0])
    return [r for r in roots if r]


class StdlibOnlyTest(FmaosTestCase):
    """Сторонних зависимостей в репозитории нет."""

    def test_every_import_is_stdlib_or_repo(self):
        """Каждый импорт в областях кода — из stdlib или из пакета репозитория."""
        stdlib = set(sys.stdlib_module_names)
        own = _own_external_names()
        offences = []
        for path, rel in _python_files():
            tree = ast.parse(world.read_text(path), filename=rel)
            for root in _imported_roots(tree):
                if root in WORKER_MODULES and in_service_folder(rel):
                    continue                    # рождён строкой запуска нашего воркера (правило линтера — одно)
                if root not in stdlib and root not in REPO_PACKAGES and root not in own:
                    offences.append(f'{rel}: сторонний импорт `{root}`')
        self.assertEqual(offences, [], 'плашка п.5: сторонних библиотек не существует')

    def test_no_package_manager_files(self):
        """Нет файлов менеджеров пакетов: устанавливать нечего, потому что зависимостей нет."""
        found = [name for name in FORBIDDEN_FILES if world.exists(os.path.join(ROOT, name))]
        self.assertEqual(found, [], 'зависимостей у системы нет — файлам менеджеров пакетов взяться неоткуда')

    def test_pyproject_declares_no_dependencies(self):
        """`pyproject.toml`, если он есть, — конфигурация сборки без единой зависимости (доктрина)."""
        path = os.path.join(ROOT, 'pyproject.toml')
        if not world.exists(path):
            return
        conf = world.read_toml(path)
        project = conf.get('project', {})
        self.assertEqual(project.get('dependencies', []), [], 'зависимостей у системы нет')
        self.assertEqual(project.get('optional-dependencies', {}), {}, 'опциональных зависимостей тоже нет')

    def test_no_third_party_test_runner_mentioned(self):
        """Ни один файл кода не поминает сторонний раннер или линтер: раннер — `unittest` из stdlib (§13.7)."""
        offences = []
        for path, rel in _python_files():
            tree = ast.parse(world.read_text(path), filename=rel)
            for root in _imported_roots(tree):
                if root in FORBIDDEN_NAMES:
                    offences.append(f'{rel}: `{root}`')
        self.assertEqual(offences, [], '§13.7: раннер — unittest + asyncio, сторонних нет')

    def test_no_conftest(self):
        """`conftest.py` и фикстуры pytest-стиля в системе не существуют — есть базовый класс `unittest`."""
        found = [rel for _, rel in _python_files() if os.path.basename(rel) == 'conftest.py']
        self.assertEqual(found, [], '§13.7: conftest.py — сущность pytest, которого нет')


if __name__ == '__main__':
    unittest.main()
