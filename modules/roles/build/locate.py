# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Найти и прочитать файл роли по аргументу «роль» (ТЗ 2.5 §2.5): имя без учёта регистра (или `модуль:имя`) — поиском
`catalog.py` заново; абсолютный путь — прямо файл (арх модуля: путь легален; ограничения прав по именам путь отсекают
сами). Не нашлось — `RoleNotFoundError` и ERROR `roles.role_not_found`."""
import os

from kernel.acts import names as act_names
from kernel.notifications import SEVERITY_ERROR
from modules.roles import catalog, rolefile
from modules.roles.build.errors import RoleBuildError, RoleNotFoundError

NOT_FOUND = 'roles.role_not_found'
_READ = act_names.async_twin(act_names.FS_FILE_READ_ACT_NAME)


def _missing(ctx, role, reason):
    ctx.kernel_notify_atomic(SEVERITY_ERROR, NOT_FOUND, {'text': f'роль {role!r} не найдена: {reason}', 'role': role})
    return RoleNotFoundError(f'there is no role {role!r}: {reason}')


async def _read(ctx, role, path):
    try:
        raw = (await ctx.kernel_get_act_atomic(_READ).run_async(path)).value
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
        raise _missing(ctx, role, f'no file {path}') from None
    try:
        return rolefile.parse(ctx, raw.decode('utf-8'))
    except UnicodeDecodeError:
        raise RoleBuildError(f'the file {path} is not UTF-8 text') from None
    except rolefile.RoleFileError as error:
        raise RoleBuildError(f'the file {path} is not a role: {error}') from None


async def locate_async(ctx, role):
    """Аргумент «роль» → `(абсолютный путь, RoleFile)`."""
    if not isinstance(role, str) or not role:
        raise RoleBuildError('the role is a name or an absolute path to a role file')
    if os.path.isabs(role):
        path = os.path.normpath(role)
        return path, await _read(ctx, role, path)
    found = await catalog.scan_async(ctx, True)
    entry = found.find(role)
    if entry is None:
        addresses = found.ambiguous(role)
        if addresses:
            raise _missing(ctx, role, f'several roles have this name, name one of: {", ".join(addresses)}')
        raise _missing(ctx, role, 'no role with this name')
    return entry.path, await _read(ctx, role, entry.path)
