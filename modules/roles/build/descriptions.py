# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Описание в праве — готовая проза. Оглавление зависит от прав читателя в момент запроса."""
from kernel.notifications import SEVERITY_INFO

RESOLVER_MISSING = 'roles.description_resolver_missing'


def render(ctx, info, language, argument_name, trees, missing_owners, *, lod=1.0, counts=None):
    known = info.owner in missing_owners
    text = ctx.kernel_render_tool_description_non_atomic(info, language, argument=argument_name, constraints=trees,
                                                         missing_owners=missing_owners, lod=lod, counts=counts)
    if not known and info.owner in missing_owners:
        ctx.kernel_notify_atomic(SEVERITY_INFO, RESOLVER_MISSING,
                                 {'text': f'у модуля {info.owner} нет функции подстановки для тула {info.name}',
                                  'owner': info.owner, 'tool': info.name})
    return text
