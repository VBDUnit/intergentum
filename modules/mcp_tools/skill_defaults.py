# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Исходные ограничения для динамического навыка MCP. Путь проверяет утверждение модуля файлов."""
import re
from textwrap import indent

from modules.mcp_tools.assertions.json_value import NAME as JSON_ASSERTS
from modules.mcp_tools.lib.mcpwire.schema import allowed_types

ANY_VALUE = 'assert: const.true\n'
WORKSPACE_PATH = ('assert: bool.all\ninners:\n'
                  '  - assert: str.is_absolute_path\n'
                  '  - assert: path.inside\n'
                  '    dir: "{{global.working_dir}}"\n')
WORKSPACE_PATHS = f'assert: {JSON_ASSERTS}\ninner:\n  assert: list.each\n  inner:\n' + indent(WORKSPACE_PATH, '    ')

# Отдельные слова учитывают snake_case, дефисы и CamelCase. «profile» само по себе не файловый тул.
WORD = re.compile(r'[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+')
FILE_WORDS = frozenset(('file', 'files', 'dir', 'dirs', 'directory', 'directories', 'folder', 'folders'))
PATH_NAMES = FILE_WORDS | frozenset(('path', 'paths', 'filename', 'filenames', 'filepath', 'filepaths', 'dirpath',
                                    'dirpaths', 'directorypath', 'directorypaths', 'folderpath', 'folderpaths',
                                    'sourcepath', 'destinationpath', 'srcpath', 'dstpath', 'oldpath', 'newpath'))
TRANSFER_WORDS = frozenset(('copy', 'move', 'rename'))
TRANSFER_NAMES = frozenset(('source', 'destination', 'src', 'dst'))


def constraint_for(avatar, argument):
    """Выбрать дерево по исходным именам MCP и типу аргумента на проводе."""
    spec = avatar.spec_of(argument)
    words = {word.casefold() for word in WORD.findall(avatar.plan.mcp_name)}
    name = ''.join(WORD.findall(spec.name)).casefold()
    if spec.binary or not (words & FILE_WORDS):
        return ANY_VALUE
    if name not in PATH_NAMES and not (name in TRANSFER_NAMES and words & TRANSFER_WORDS):
        return ANY_VALUE

    root = avatar.plan.descriptor.input_schema
    kinds = allowed_types(spec.schema, root)
    if kinds == {'string'}:
        return WORKSPACE_PATH
    shape = spec.resolved_schema
    if kinds == {'array'} and isinstance(shape, dict) and not shape.get('prefixItems'):
        if allowed_types(shape.get('items'), root) == {'string'}:
            return WORKSPACE_PATHS
    return ANY_VALUE
